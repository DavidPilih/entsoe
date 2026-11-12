import unittest

import pandas as pd

from algo_marsi import optimize_marsi

FIXED = {'high': 140, 'low': 80, 'high_from': 6, 'high_to': 22, 'peak_to': 14,
         'charge_from': 22, 'charge_grid_limit_kw': 185, 'charge_power_frac': 0.6}


FIXED_NIGHT = dict(FIXED, high_from=6)


class AlgoMarsiTests(unittest.TestCase):
    def run_model(self, start, n, soc, load, solar=0., capacity=430., power=200.):
        times = list(pd.date_range(start, periods=n, freq='15min', tz='Europe/Ljubljana'))
        prices = [140. if 6 <= ts.hour < 22 else 80. for ts in times]
        data = [{'time': ts.isoformat(), 'price': p} for ts, p in zip(times, prices)]
        loads = load if isinstance(load, list) else [load] * n
        solars = solar if isinstance(solar, list) else [solar] * n
        rows = optimize_marsi(data, times, capacity, power, soc, .05, 1., solars, loads,
                              .1, .8, [True] * n, 0., prices, FIXED)
        return times, rows

    def test_charges_from_22_until_full_with_grid_limit(self):
        # Sreda 21:00 → četrtek 6:00, baterija prazna, poraba 75 kW.
        times, rows = self.run_model('2026-11-04 21:00', 36, .05, 75.)
        for ts, row in zip(times, rows):
            if ts.hour == 21:
                self.assertEqual(row['battery_kw'], 0)
            self.assertLessEqual(row['grid_kw'], 185 + 1e-9)
            self.assertLessEqual(row['battery_kw'], 120 + 1e-9)  # 60 % od 200 kW
        self.assertEqual(rows[4]['battery_kw'], 110)  # 22:00: 185 − 75
        self.assertAlmostEqual(rows[-1]['soc'], 1.)
        self.assertEqual(rows[-1]['battery_kw'], 0)  # polna: čaka

    def test_discharge_only_6_to_14_flat_and_no_export(self):
        # Četrtek 0:00–24:00, polna baterija, poraba 100 kW, sonce opoldne 60 kW.
        n = 96
        times = list(pd.date_range('2026-11-05', periods=n, freq='15min', tz='Europe/Ljubljana'))
        solar = [60. if 10 <= ts.hour < 13 else 0. for ts in times]
        times, rows = self.run_model('2026-11-05', n, 1., 100., solar)
        for ts, row in zip(times, rows):
            if not 6 <= ts.hour < 14:
                self.assertGreaterEqual(row['battery_kw'], 0)  # zunaj okna ne prazni
            self.assertGreaterEqual(row['grid_kw'], -1e-9)  # nikoli oddaja
        window = [r['grid_kw'] for ts, r in zip(times, rows) if 6 <= ts.hour < 14]
        self.assertAlmostEqual(max(window) - min(window), 0, places=6)  # raven odjem
        self.assertAlmostEqual(rows[56]['soc'], .05)  # ob 14:00 prazna do min SOC

    def test_start_mid_window_uses_rest(self):
        # Začetek ob 12:00 s SOC 24 %: prazni samo 12–14 in porabi vso energijo.
        times, rows = self.run_model('2026-11-04 12:00', 12, .24, 100.)
        self.assertTrue(all(r['battery_kw'] < 0 for r in rows[:8]))
        self.assertTrue(all(r['battery_kw'] == 0 for r in rows[8:]))
        self.assertAlmostEqual(rows[7]['soc'], .05)

    def test_same_keys_as_dp(self):
        # Vrstice morajo imeti iste ključe kot algo.optimize_energy (baza, TB, MQTT).
        from algo import optimize_energy
        times, rows = self.run_model('2026-11-05 05:00', 8, .5, 100.)
        data = [{'time': ts.isoformat(), 'price': 80.} for ts in times]
        dp = optimize_energy(data, 430., 200., .5, .05, 1., [0.] * 8, [100.] * 8, .1, .8)
        self.assertEqual(set(rows[0]), set(dp[0]))

    def test_slow_charge_until_5(self):
        # charge_full_by 5: enakomerno 22–5h, polna ob 5h, 5–6h čaka; odjem nikoli nad 185 kW.
        FIXED['charge_full_by'] = 5
        try:
            times, rows = self.run_model('2026-11-04 22:00', 32, .05, 75.)
        finally:
            del FIXED['charge_full_by']
        charging = [r['battery_kw'] for ts, r in zip(times, rows) if ts.hour >= 22 or ts.hour < 5]
        self.assertAlmostEqual(max(charging) - min(charging), 0, places=6)   # enakomerno
        self.assertAlmostEqual(charging[0], 430 * .95 / 7, places=3)          # 408,5 kWh / 7 h
        self.assertAlmostEqual(rows[27]['soc'], 1.)                           # 04:45 → polna ob 5h
        self.assertTrue(all(r['battery_kw'] == 0 for r in rows[28:]))         # 5–6h čaka
        self.assertTrue(all(r['grid_kw'] <= 185 + 1e-9 for r in rows))

    def test_slow_charge_late_low_soc_uses_limit(self):
        # Ob 4h šele 20 %: preostane 1 h → polni na meji (185 − 75 = 110 kW < 60 % × 200).
        FIXED['charge_full_by'] = 5
        try:
            times, rows = self.run_model('2026-11-05 04:00', 8, .2, 75.)
        finally:
            del FIXED['charge_full_by']
        self.assertEqual(rows[0]['battery_kw'], 110)
        self.assertEqual(rows[4]['battery_kw'], 110)                          # 5–6h: še ni polna → naprej

    def test_idle_and_empty_setpoints(self):
        from prepare_data import grid_setpoint
        full = {'battery_kw': 0., 'grid_kw': 70., 'soc': 1.}
        empty = {'battery_kw': 0., 'grid_kw': 110., 'soc': .05}
        partial = {'battery_kw': 0., 'grid_kw': 90., 'soc': .4}
        self.assertEqual(grid_setpoint(full), ('idle', None))                 # brez nastavitev kot prej
        self.assertEqual(grid_setpoint(full, .05, 186), ('idle', 186.))
        self.assertEqual(grid_setpoint(empty, .05, 186), ('self_consumption', 0.))
        self.assertEqual(grid_setpoint(partial, .05, 186), ('idle', 90.))     # delno: ne 186 (bi polnil)

    def test_replace_night_load(self):
        from prepare_data import replace_night_load
        times = list(pd.date_range('2026-11-05 22:00', periods=36, freq='15min'))   # 22:00–6:45
        active = [True] * 36
        loads = [75.] * 36
        out = replace_night_load(times, active, loads, FIXED_NIGHT, 12.)
        self.assertEqual(out[:32], [12.] * 32)          # 22:00–5:45 (noč) → izmerjeno
        self.assertEqual(out[32:], [75.] * 4)           # od 6:00 napoved
        self.assertEqual(replace_night_load(times, active, loads, FIXED_NIGHT, None), loads)
        day = list(pd.date_range('2026-11-05 14:00', periods=40, freq='15min'))
        self.assertEqual(replace_night_load(day, [True] * 40, [100.] * 40, FIXED_NIGHT, 12.),
                         [100.] * 40)                   # izračun podnevi: nespremenjeno

    def test_no_charge_nights(self):
        from algo_marsi import charge_night_allowed
        fixed = dict(FIXED, high_from=6, no_charge_nights=["fri", "sat", "before_holiday"])
        ok = lambda s: charge_night_allowed(pd.Timestamp(s), fixed)
        self.assertTrue(ok('2026-11-05 23:00'))     # čet zvečer
        self.assertFalse(ok('2026-11-06 23:00'))    # pet zvečer
        self.assertFalse(ok('2026-11-07 02:00'))    # še petkova noč
        self.assertFalse(ok('2026-11-07 22:00'))    # sob zvečer
        self.assertTrue(ok('2026-11-08 22:00'))     # ned zvečer (pred ponedeljkom)
        self.assertFalse(ok('2026-12-24 23:00'))    # pred božičem
        self.assertTrue(charge_night_allowed(pd.Timestamp('2026-11-06 23:00'), FIXED_NIGHT))  # brez nastavitve

    def test_friday_night_no_charging(self):
        FIXED['no_charge_nights'] = ['fri']
        try:
            times, rows = self.run_model('2026-11-06 22:00', 32, .05, 75.)
        finally:
            del FIXED['no_charge_nights']
        self.assertTrue(all(r['battery_kw'] == 0 for r in rows))

    def test_weekend_no_discharge(self):
        # Sobota (ves dan MT, brez kazni): baterija čez dan miruje.
        times, rows = self.run_model('2026-11-07 06:00', 32, 1., 100.)
        self.assertTrue(all(r['battery_kw'] == 0 for r in rows))


if __name__ == '__main__':
    unittest.main()
