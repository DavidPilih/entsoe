import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import MagicMock
from unittest.mock import patch
import numpy as np
import pandas as pd
import prepare_data
import client
import config


class PipelineTests(unittest.TestCase):
    def test_zero_solar_power_uses_fast_100_kw_fallback(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.side_effect = [(0.0, None), (110.0, None)]
        output = StringIO()
        with patch.object(prepare_data, 'fetch_device_id', return_value='solar-id'), \
             patch.object(config.psycopg2, 'connect', return_value=connection), \
             redirect_stdout(output):
            fallback = prepare_data.fetch_solar_parameters('03-enerArkAgg')
            positive = prepare_data.fetch_solar_parameters('03-enerArkAgg')
        self.assertEqual(fallback['rated_power_kw'], 100.0)
        self.assertEqual(positive['rated_power_kw'], 110.0)
        self.assertIn('uporabljam nadomestno moč 100 kW', output.getvalue())
        sql = cursor.execute.call_args_list[0].args[0]
        self.assertIn('ts_kv_latest', sql)
        self.assertNotIn('ts_kv t ', sql)

    def test_sql_queue_receives_native_float(self):
        fake_queue = MagicMock()
        with patch.object(client, 'db_queue', fake_queue):
            client.save_result('battery-id', [
                {'timestamp': '2026-10-08 21:15', 'value': np.float64(-0.57),
                 'operation': 'discharging', 'grid_setpoint_kw': np.float64(-2.5)},
                {'timestamp': '2026-10-08 21:30', 'value': 0, 'operation': 'idle', 'grid_setpoint_kw': None},
            ])
        device_id, rows = fake_queue.put.call_args.args[0]
        self.assertEqual(device_id, 'battery-id')
        self.assertIs(type(rows[0]['value']), float)
        self.assertEqual(rows[0]['value'], -0.57)
        self.assertIs(type(rows[0]['grid_setpoint_kw']), float)
        self.assertEqual([r['grid_setpoint_kw'] for r in rows], [-2.5, None])

    def test_self_consumption_operation(self):
        day = pd.Timestamp('2026-10-08 12:00', tz='Europe/Ljubljana')
        base = dict(order='sell', energy_fraction=.3, battery_kw=-3., grid_kw=.5)
        times = [(day + pd.Timedelta(minutes=15 * i)).isoformat() for i in range(5)]
        orders = [dict(base, time=times[0]),  # delno praznjenje: 0.5 kW še iz omrežja → setpoint 0.5
                  dict(base, time=times[1], grid_kw=-2.),  # praznjenje z oddajo
                  dict(base, time=times[2], order='hold', energy_fraction=0., battery_kw=0.),
                  dict(base, time=times[3], order='buy', battery_kw=4., grid_kw=6.),  # polnjenje iz omrežja
                  dict(base, time=times[4], order='buy', battery_kw=4., grid_kw=-1.)]  # polnjenje iz sonca
        rows = prepare_data.build_schedule(orders, day)
        points = [client.format_schedule_point(0, r) for r in rows]
        self.assertEqual([p['operation'] for p in points],
                         ['self_consumption', 'discharging', 'idle', 'charging', 'self_consumption'])
        self.assertEqual([p['power_setpoint[kW]'] for p in points], [.5, -2., None, 6., 0.])

    def test_partial_discharge_keeps_planned_grid_import(self):
        # Marsi dopoldne: poraba 70 kW, baterija da 40 kW → števec mora ostati na +30 kW, ne 0.
        day = pd.Timestamp('2026-11-04 09:00', tz='Europe/Ljubljana')
        rows = prepare_data.build_schedule([dict(time=day.isoformat(), order='sell', energy_fraction=.2,
                                                 battery_kw=-40., grid_kw=30.)], day)
        self.assertEqual(client.format_schedule_point(0, rows[0]),
                         {'timestamp': 0, 'power_setpoint[kW]': 30., 'operation': 'self_consumption'})
        full = prepare_data.build_schedule([dict(time=day.isoformat(), order='sell', energy_fraction=.35,
                                                 battery_kw=-70., grid_kw=0.)], day)
        self.assertEqual(full[0]['grid_setpoint_kw'], 0.)

    def test_midnight_manual_and_telemetry_alignment(self):
        day = pd.Timestamp('2026-10-08', tz='Europe/Ljubljana')
        times = [day + pd.Timedelta(hours=23, minutes=45), day + pd.DateOffset(days=1)]
        manual = {config.to_ms(times[0]): 1., config.to_ms(times[1]): -1.}
        def prices(_file, start, end):
            return [(t.tz_localize(None), 100.) for t in times if start <= t < end]
        payload = dict(unique_id='03-enerArk', capacity=10., power=10., soc=.95,
                       date='2026-10-08', start_time='23:45', next_day=True,
                       use_sun_data=False, use_consumption=True, power_factor=.5)
        with patch.object(client, 'fetch_device_id', return_value='battery'), \
             patch.object(client, 'fetch_manual_schedule', return_value=manual), \
             patch.object(prepare_data, 'load_price_data', side_effect=prices), \
             patch.object(prepare_data, 'fetch_device_id', return_value='battery'), \
             patch.object(prepare_data, 'fetch_consumption_forecast', side_effect=lambda _, ts: [3.] * len(ts)), \
             patch.object(client, 'save_result') as save, patch.object(client, 'send_tb_device') as publish:
            result = client.process_request(payload, dry_run=True)
        save.assert_not_called()
        publish.assert_not_called()
        self.assertEqual(len(result['data']), 2)
        # Setpoint na števcu: +2 kW polnjenja + 3 kW porabe = 5 kW odjema; −5 kW pri porabi 3 kW = −2 kW oddaje.
        self.assertAlmostEqual(result['data'][0]['power_setpoint[kW]'], 5.)
        self.assertAlmostEqual(result['data'][1]['power_setpoint[kW]'], -2.)
        self.assertEqual([c['operation'] for c in result['data']], ['charging', 'discharging'])
        self.assertAlmostEqual(result['energy_balance'][0]['soc'], 1.)
        self.assertAlmostEqual(result['energy_balance'][1]['soc'], .875)
        for cmd, balance in zip(result['data'], result['energy_balance']):
            self.assertAlmostEqual(cmd['power_setpoint[kW]'], balance['grid_kw'])
            point = next(p for p in result['telemetry'] if p['ts'] == cmd['timestamp'] and 'forecast_battery[kW]' in p['values'])
            self.assertEqual(point['values']['forecast_battery[kW]'], balance['battery_kw'])
            soc_point = next(p for p in result['telemetry'] if p['ts'] == cmd['timestamp'] + 900000 and 'forecasted_soc[%]' in p['values'])
            self.assertAlmostEqual(soc_point['values']['forecasted_soc[%]'], balance['soc'] * 100)
        self.assertFalse(any('schedule_auto' in p['values'] for p in result['telemetry']))

    def test_solar_key_from_devices_json(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (203.98, None)
        with patch.object(prepare_data, 'fetch_device_id', return_value='solar-id'), \
             patch.object(config.psycopg2, 'connect', return_value=connection):
            solar = prepare_data.fetch_solar_parameters('Marsigroup')
        self.assertEqual(solar['rated_power_kw'], 203.98)
        self.assertEqual(cursor.execute.call_args.args[1], ('solar-id', 'P_nazivna_SE_kW'))

    def test_device_parameters_with_mapped_keys(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = [
            ('HEE_P_max_oddaja', 180, None), ('HEE_P_max_prejem', 200, None), ('HEE_SOC', 59, None),
            ('HEE_kWh_nazivna', 430, None)]
        with patch.object(config.psycopg2, 'connect', return_value=connection):
            capacity, power, soc = client.fetch_device_parameters('id', 'Marsigroup')
        self.assertEqual((capacity, power, soc), (430, 200, .59))   # "power_kw": 200 v devices.json
        self.assertNotIn('total_capacity[kWh]', cursor.execute.call_args.args[1][1])
        # Polna baterija: BMS javi prejem 0 → moč ostane nazivna, naprava ni neveljavna.
        cursor.fetchall.return_value = [
            ('HEE_P_max_oddaja', 180, None), ('HEE_P_max_prejem', 0, None), ('HEE_SOC', 100, None),
            ('HEE_kWh_nazivna', 430, None)]
        with patch.object(config.psycopg2, 'connect', return_value=connection):
            self.assertEqual(client.fetch_device_parameters('id', 'Marsigroup'), (430, 200, 1.))

    def test_power_zero_limit_ignored_without_power_kw(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        settings = {"keys": {"power": ["P_in", "P_out"], "soc": "S", "capacity": "C"}}
        cursor.fetchall.return_value = [('P_in', 0, None), ('P_out', 150, None), ('S', 100, None), ('C', 430, None)]
        with patch.object(client, 'device_settings', return_value=settings),              patch.object(config.psycopg2, 'connect', return_value=connection):
            self.assertEqual(client.fetch_device_parameters('id', 'x'), (430, 150, 1.))
        cursor.fetchall.return_value = [('P_in', 0, None), ('P_out', 0, None), ('S', 100, None), ('C', 430, None)]
        with patch.object(client, 'device_settings', return_value=settings),              patch.object(config.psycopg2, 'connect', return_value=connection),              self.assertRaisesRegex(ValueError, 'večje od 0'):
            client.fetch_device_parameters('id', 'x')

    def test_device_parameters_default_keys(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = [
            ('SOC[%]', 50, None), ('available_charge_power[kW]', None, 60.), ('total_capacity[kWh]', 100, None)]
        with patch.object(config.psycopg2, 'connect', return_value=connection):
            self.assertEqual(client.fetch_device_parameters('id', '03-enerArkAgg'), (100, 60., .5))
        cursor.fetchall.return_value = [('SOC[%]', 50, None)]
        with patch.object(config.psycopg2, 'connect', return_value=connection), \
             self.assertRaisesRegex(ValueError, 'total_capacity'):
            client.fetch_device_parameters('id', '03-enerArkAgg')

    def test_location_from_devices_json(self):
        with patch.object(client, 'device_settings', return_value={"latitude": 45.84, "longitude": 15.67}):
            req = client.parse_request({"unique_id": "x", "capacity": 1, "power": 1})
        self.assertEqual((req["latitude"], req["longitude"]), (45.84, 15.67))
        with patch.object(client, 'device_settings', return_value={}):
            req = client.parse_request({"unique_id": "x", "capacity": 1, "power": 1})
        self.assertEqual((req["latitude"], req["longitude"]), (46.0569, 14.5058))   # privzeto

    def test_missing_solar_mapping_fails_before_publish(self):
        with self.assertRaisesRegex(ValueError, 'povezava'):
            prepare_data.fetch_solar_parameters('unconfigured-battery')


if __name__ == '__main__':
    unittest.main()
