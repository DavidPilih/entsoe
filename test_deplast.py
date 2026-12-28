"""Testi za Deplast: realtime (deplast_service), DP z mejo oddaje in fiksnim stroškom oddaje (algo)."""
import unittest

import pandas as pd

from algo import optimize_energy, sell_price
from deplast_service import clamp_schedule, current_block, realtime_command

CONTROL = {"workday_no_export": True, "export_limit_kw": 175, "charge_grid_limit_kw": 400, "min_soc_pct": 5}
Q = 15 * 60 * 1000
T0 = int(pd.Timestamp("2026-11-11 08:00", tz="Europe/Ljubljana").timestamp() * 1000)


def slots(*kinds):
    """Urnik od T0: "d" praznjenje (auto −0,5), "c" polnjenje (+0,5), "i" mirovanje."""
    auto = {"d": -0.5, "c": 0.5, "i": 0.}
    op = {"d": "self_consumption", "c": "charging", "i": "idle"}
    return [(T0 + i * Q, op[k], auto[k], 50.) for i, k in enumerate(kinds)]


class DeplastRealtimeTests(unittest.TestCase):
    def test_block(self):
        kind, end, share = current_block(slots("d", "d", "i", "d"), T0)
        self.assertEqual((kind, end), ("discharge", T0 + 2 * Q))
        self.assertAlmostEqual(share, 0.5 * 0.5)          # 2 × 0,5 × 0,25 h

    def test_workday_discharge_never_exports(self):
        # 2 intervala × 0,5 × 300 kW × 0,25 h = 75 kWh v 0,5 h → 150 kW; neto 200 → setpoint 50
        s = slots("d", "d", "i")
        self.assertEqual(realtime_command(T0, s, 60., 645., 200., CONTROL, 300., True), ("self_consumption", 50.0))
        # neto 100 < 150 → 0 (zero export), nikoli negativno
        self.assertEqual(realtime_command(T0, s, 60., 645., 100., CONTROL, 300., True), ("self_consumption", 0.0))

    def test_weekend_discharge_export_limited(self):
        s = slots("d", "d", "i")
        self.assertEqual(realtime_command(T0, s, 60., 645., 0., CONTROL, 300., False), ("self_consumption", 0.0))
        sale = [(t, "discharging", a, -150.) for t, _, a, _ in s]
        self.assertEqual(realtime_command(T0, sale, 60., 645., 0., CONTROL, 300., False), ("discharging", -150.0))
        full = [(t, "discharging", -1., -175.) for t, *_ in s[:2]]
        self.assertEqual(realtime_command(T0, full, 90., 645., 0., CONTROL, 300., False), ("discharging", -175.0))

    def test_discharge_limited_by_soc(self):
        # SOC 6 %: 6,45 kWh do 5 % v tej četrturi (0,25 h) → 25,8 kW
        self.assertEqual(realtime_command(T0, slots("d", "d"), 6., 645., 100., CONTROL, 300., True),
                         ("self_consumption", 74.2))
        self.assertEqual(realtime_command(T0, slots("d"), 5., 645., 100., CONTROL, 300., True),
                         ("self_consumption", 0.0))

    def test_charge(self):
        # 75 kWh v 0,5 h → 150 kW; neto 40 → 190
        self.assertEqual(realtime_command(T0, slots("c", "c", "i"), 30., 645., 40., CONTROL, 300., True),
                         ("charging", 190.0))
        # meja odjema
        self.assertEqual(realtime_command(T0, slots("c", "c"), 30., 645., 300., CONTROL, 300., True),
                         ("charging", 400.0))
        # polna → mirovanje = neto
        self.assertEqual(realtime_command(T0, slots("c"), 100., 645., 40., CONTROL, 300., True),
                         ("self_consumption", 40.0))

    def test_idle_follows_net_and_absorbs_solar(self):
        s = slots("i", "d")
        self.assertEqual(realtime_command(T0, s, 50., 645., 60., CONTROL, 300., True), ("self_consumption", 60.0))
        # sonce: neto −80 → delavnik 0 (baterija pobere), vikend −80 (sme oddajati do 175)
        self.assertEqual(realtime_command(T0, s, 50., 645., -80., CONTROL, 300., True), ("self_consumption", 0.0))
        self.assertEqual(realtime_command(T0, s, 50., 645., -80., CONTROL, 300., False), ("self_consumption", -80.0))
        self.assertEqual(realtime_command(T0, s, 50., 645., -250., CONTROL, 300., False), ("self_consumption", -175.0))

    def test_discharge_follows_each_quarter(self):
        # Urnik: 60 kW, nato 175 kW v dražji četrturi – moč ni povprečje bloka.
        s = [(T0, "discharging", -0.2, -60.), (T0 + Q, "discharging", -175 / 300, -175.)]
        self.assertEqual(realtime_command(T0, s, 80., 645., 0., CONTROL, 300., False), ("discharging", -60.0))
        self.assertEqual(realtime_command(T0 + Q, s[1:], 80., 645., 0., CONTROL, 300., False), ("discharging", -175.0))
        # višek sonca 40 kW + baterija ne preseže meje 175; pri 5 % se praznjenje ustavi
        self.assertEqual(realtime_command(T0 + Q, s[1:], 80., 645., -40., CONTROL, 300., False), ("discharging", -175.0))
        self.assertEqual(realtime_command(T0 + Q, s[1:], 5., 645., 0., CONTROL, 300., False), ("self_consumption", 0.0))

    def test_own_use_quarter_does_not_sell(self):
        # Urnik pokriva 50 kW porabe, dejanska je 8 kW: setpoint 0, ne −42.
        s = [(T0, "self_consumption", -50 / 300, 0.)]
        self.assertEqual(realtime_command(T0, s, 60., 645., 8., CONTROL, 300., False), ("self_consumption", 0.0))

    def test_solar_charging_never_buys(self):
        s = [(T0, "self_consumption", 0.1, 0.), (T0 + Q, "idle", 0., None)]     # načrt: 30 kW iz sonca
        for workday in (True, False):
            self.assertEqual(realtime_command(T0, s, 60., 645., 5., CONTROL, 300., workday), ("self_consumption", 5.0))
        self.assertEqual(realtime_command(T0, s, 60., 645., -10., CONTROL, 300., False), ("self_consumption", 0.0))

    def test_missing_data(self):
        self.assertIsNone(realtime_command(T0, slots("d"), None, 645., 50., CONTROL, 300., True))
        self.assertIsNone(realtime_command(T0, [], 50., 645., 50., CONTROL, 300., True))

    def test_clamp_schedule(self):
        self.assertEqual(clamp_schedule("discharging", -50., CONTROL, True), ("self_consumption", 0.0))
        self.assertEqual(clamp_schedule("discharging", -250., CONTROL, False), ("discharging", -175.0))
        self.assertEqual(clamp_schedule("idle", None, CONTROL, True), ("idle", None))


class DeplastAlgoTests(unittest.TestCase):
    def test_sell_fee(self):
        self.assertAlmostEqual(sell_price(100., 0., 14.), 86.)
        self.assertAlmostEqual(sell_price(-10., 0., 14.), -24.)

    def run_dp(self, prices, no_export, export_limit=None, load=20.):
        data = [{"time": f"2026-11-14T{h:02d}:00", "price": p} for h, p in enumerate(prices)]
        n = len(prices)
        return optimize_energy(data, 645., 300., 0.05, 0.05, 1., [0.] * n, [load] * n, 0.1, 0.8,
                               sell_margin=0., no_export=no_export, export_limit=export_limit, sell_fee=14.)

    def test_weekend_export_limit(self):
        orders = self.run_dp([20.] * 4 + [300.] * 4, False, 175.)
        self.assertTrue(any(o["grid_kw"] < -100 for o in orders))
        self.assertTrue(all(o["grid_kw"] >= -175 - 1e-6 for o in orders))

    def test_workday_no_export_mask(self):
        orders = self.run_dp([20.] * 4 + [300.] * 4, [True] * 8, 175.)
        self.assertTrue(all(o["grid_kw"] >= -1e-6 for o in orders))
        self.assertTrue(any(o["battery_kw"] < 0 for o in orders))   # še vedno pokriva porabo


class DeplastSpreadTests(unittest.TestCase):
    """Najmanjša razlika BSP za omrežje → baterija → omrežje: 40 (prodaja 2026) oz. 71 (prodaja 2027)."""
    CONTROL = {"workday_no_export": True, "export_limit_kw": 175, "sell_fee_eur_mwh": 14,
               "sell_fee_periods": [{"from": "2026-01-01", "to": "2026-12-31", "fee": 14},
                                    {"from": "2027-01-01", "to": "2027-03-31", "fee": 45}],
               "leave": [{"from": "2026-12-28", "to": "2027-01-10"}]}

    def run_dp(self, start, buy, sell, load=0., solar=(0., 0.), soc=0.05):
        """4 intervali po ceni buy, 4 po ceni sell; meje in stroški po datumih iz control_limits."""
        from prepare_data import control_limits
        times = list(pd.date_range(start, periods=8, freq="15min"))
        no_export, limit, fee = control_limits(times, self.CONTROL)
        data = [{"time": t.isoformat(), "price": p} for t, p in zip(times, [buy] * 4 + [sell] * 4)]
        return optimize_energy(data, 645., 300., soc, 0.05, 1., [solar[0]] * 4 + [solar[1]] * 4, [load] * 8, 0., 0.,
                               sell_margin=0., no_export=no_export, export_limit=limit, sell_fee=fee,
                               grid_charge_cost=26., charge_grid_limit=165., charge_power_limit=180.)

    def trades(self, *args, **kwargs):
        orders = self.run_dp(*args, **kwargs)
        self.assertTrue(all(o["grid_kw"] >= -175 - 1e-6 for o in orders))
        return any(o["grid_to_battery_kw"] > 1 for o in orders), any(o["grid_kw"] < -1 for o in orders)

    def test_spread_2026(self):
        self.assertEqual(self.trades("2026-12-29 10:00", 60., 99.), (False, False))
        self.assertEqual(self.trades("2026-12-29 10:00", 60., 101.), (True, True))

    def test_spread_2027(self):
        self.assertEqual(self.trades("2027-01-05 10:00", 60., 130.), (False, False))
        self.assertEqual(self.trades("2027-01-05 10:00", 60., 132.), (True, True))

    def test_buy_2026_sell_2027_needs_71(self):
        self.assertEqual(self.trades("2026-12-31 23:00", 60., 130.), (False, False))
        self.assertEqual(self.trades("2026-12-31 23:00", 60., 132.), (True, True))

    def sold_by_hour(self, start, buy, sell_hours, soc=0.05):
        """4 ure nakupa po ceni buy, nato ure prodaje sell_hours; vrne (kupljeno kWh, [prodano kWh po urah])."""
        from prepare_data import control_limits
        times = list(pd.date_range(start, periods=16 + 4 * len(sell_hours), freq="15min"))
        no_export, limit, fee = control_limits(times, self.CONTROL)
        prices = [buy] * 16 + [p for p in sell_hours for _ in range(4)]
        data = [{"time": t.isoformat(), "price": p} for t, p in zip(times, prices)]
        n = len(times)
        orders = optimize_energy(data, 645., 300., soc, 0.05, 1., [0.] * n, [0.] * n, 0., 0., sell_margin=0.,
                                 no_export=no_export, export_limit=limit, sell_fee=fee, grid_charge_cost=26.,
                                 charge_grid_limit=165., charge_power_limit=180.)
        self.assertTrue(all(o["grid_kw"] >= -175 - 1e-6 for o in orders))
        sold = [sum(o["grid_export_kw"] for o in orders[i:i + 4]) / 4 for i in range(16, n, 4)]
        return sum(o["grid_to_battery_kw"] for o in orders) / 4, sold

    def test_spread_holds_for_each_extra_kwh(self):
        # 175 kW na prag → vsaka ura prodaje vzame ~175 kWh; pogoj razlike se preverja za vsako uro posebej.
        for start, extra in (("2026-12-29 08:00", 0.), ("2027-01-05 08:00", 31.)):   # 40 oz. 71
            hours = [124. + extra, 133. + extra, 126. + extra, 127. + extra]          # vrstni red ni po ceni
            bought, sold = self.sold_by_hour(start, 90., hours)     # samo 133 − 90 = 43 ≥ 40
            self.assertAlmostEqual(bought, 175., delta=6)
            self.assertAlmostEqual(sold[1], 175., delta=6)
            self.assertLess(sold[0] + sold[2] + sold[3], 1.)
            bought, sold = self.sold_by_hour(start, 80., hours)     # tudi 124 − 80 = 44: napolni do konca
            self.assertAlmostEqual(bought, 0.95 * 645., delta=6)
            for i in (1, 3, 2):
                self.assertAlmostEqual(sold[i], 175., delta=6)
            self.assertAlmostEqual(sold[0], 0.95 * 645. - 3 * 175., delta=10)   # ostanek v najcenejši od štirih

    def test_partly_full_battery_uses_dearest_hours(self):
        soc = 0.05 + 263. / 645.                                    # 263 kWh = 1,5 ure prodaje
        bought, sold = self.sold_by_hour("2026-12-29 08:00", 120., [124., 133., 126., 127.], soc)
        self.assertLess(bought, 1.)
        self.assertAlmostEqual(sold[1], 175., delta=6)
        self.assertAlmostEqual(sold[3], 88., delta=6)
        self.assertLess(sold[0] + sold[2], 1.)

    def test_own_use_needs_26(self):
        charged = [any(o["grid_to_battery_kw"] > 1 for o in self.run_dp("2026-12-29 10:00", 60., p, load=50.))
                   for p in (85., 87.)]
        self.assertEqual(charged, [False, True])

    def test_solar_surplus_has_no_grid_cost(self):
        # Višek 80 kW: razlika 5 zadošča za premik prodaje sonca; iz omrežja se pri tem ne polni.
        orders = self.run_dp("2026-12-29 10:00", 60., 65., solar=(80., 0.))
        self.assertAlmostEqual(sum(o["solar_to_battery_kw"] for o in orders) / 4, 80., delta=4)
        self.assertLess(max(o["grid_to_battery_kw"] for o in orders), 1e-6)

    def test_leave_ends_after_10_january(self):
        self.assertTrue(self.trades("2027-01-08 10:00", 60., 200.)[1])    # petek v dopustu
        self.assertFalse(self.trades("2027-01-11 10:00", 60., 200.)[1])   # ponedeljek, spet zero export
        from config import leave_day
        days = ["2026-12-27", "2026-12-28", "2027-01-10", "2027-01-11"]
        self.assertEqual([leave_day(self.CONTROL, pd.Timestamp(d).date()) for d in days], [False, True, True, False])
        self.assertFalse(leave_day({}, pd.Timestamp("2026-12-28").date()))

    def test_fee_after_last_period_warns(self):
        import contextlib
        import io
        from prepare_data import sell_fees
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            fees = sell_fees([pd.Timestamp(t) for t in ("2026-12-31 23:45", "2027-01-01", "2027-03-31", "2027-04-01")],
                             self.CONTROL)
        self.assertEqual(fees, [14., 45., 45., 45.])
        self.assertIn("OPOZORILO", out.getvalue())
        self.assertEqual(sell_fees([pd.Timestamp("2027-01-01")], {"sell_fee_eur_mwh": 14}), [14.])

    def test_energy_left_at_end_is_sold_at_any_positive_revenue(self):
        # Polna baterija, cena oddaje 20 − 14 = 6 EUR/MWh > 0: DP shranjeni energiji na koncu ne pripiše vrednosti.
        self.assertTrue(self.trades("2026-12-29 10:00", 20., 20., soc=1.)[1])
        self.assertFalse(self.trades("2026-12-29 10:00", 13., 13., soc=1.)[1])

    def test_leave_base_load(self):
        from prepare_data import leave_base_load
        self.assertEqual(leave_base_load([(h, 8.) for h in range(0, 7)] + [(12, -90.)]), 8.)
        self.assertIsNone(leave_base_load([(1, 8.)] * 5))

    def test_leave_load_only_inside_leave(self):
        from unittest import mock
        import prepare_data
        times = list(pd.to_datetime(["2027-01-10 23:30", "2027-01-10 23:45", "2027-01-11 00:00"]))
        args = ("Deplast", times, [False, True, True], [0., 50., 50.], self.CONTROL, lambda _: None)
        with mock.patch.object(prepare_data, "fetch_leave_net", return_value=[(1, 7.)] * 8):
            self.assertEqual(prepare_data.replace_leave_load(*args), [0., 7., 50.])
        with mock.patch.object(prepare_data, "fetch_leave_net", side_effect=RuntimeError("baza")):
            self.assertEqual(prepare_data.replace_leave_load(*args), [0., 50., 50.])

    def test_solar_is_counted_once(self):
        """Napoved (consumption2) = neto + ocena sonca; urnik odšteje isto oceno → spet neto, sonce šteto enkrat."""
        from unittest import mock
        import consumption
        import consumption2
        past = pd.date_range("2027-01-11", "2027-01-16", freq="15min", inclusive="left", tz="Europe/Ljubljana")
        sun = lambda index: pd.Series([40. if 10 <= t.hour < 14 else 0. for t in index], index=index)
        net = 60. - sun(past)                                             # bruto 60 kW, opoldne neto 20 kW
        sent = []
        with mock.patch.object(consumption, "fetch_history", lambda start, end: net), \
             mock.patch.object(consumption, "SOURCES", {}), mock.patch.object(consumption, "TB_DEVICE", ""), \
             mock.patch.object(consumption2, "estimated_solar", lambda device, index: sun(index)), \
             mock.patch.object(consumption, "fetch_device_id", return_value="id"), \
             mock.patch.object(consumption, "send_tb_device", lambda points, _: sent.extend(points)):
            consumption2.run("Deplast", consumption2.DEVICES["Deplast"])
        self.assertTrue(sent)
        for point in sent:
            ts = pd.Timestamp(point["ts"], unit="ms", tz="UTC").tz_convert("Europe/Ljubljana")
            load, solar = point["values"]["forecast_consumption[kW]"], sun([ts]).iloc[0]
            self.assertAlmostEqual(load, 60.)
            self.assertAlmostEqual(load - solar, 20. if 10 <= ts.hour < 14 else 60.)

    def test_dark_hours_have_no_sun_in_leave(self):
        # Osnovna poraba se meri samo v temi, zato v njej ni sonca: opoldanski neto je ne spremeni.
        from prepare_data import leave_base_load
        night = [(h, 8.) for h in (*range(18, 24), *range(0, 7))]
        self.assertEqual(leave_base_load(night + [(h, -100.) for h in range(7, 18)]), 8.)

    def test_service_exports_on_leave_workday(self):
        from unittest import mock
        import deplast_service as service
        for when, expected in (("2027-01-08 10:00", -175.), ("2027-01-11 10:00", 0.)):
            now_ms = int(pd.Timestamp(when, tz="Europe/Ljubljana").timestamp() * 1000)
            slots_ = [(now_ms, "discharging", -0.6, -175.)]
            with mock.patch.object(service, "device_settings", return_value={
                    "control": {**self.CONTROL, "realtime": {"enabled": True}}, "capacity_kwh": 645}), \
                 mock.patch.object(service, "read_slots", return_value=slots_), \
                 mock.patch.object(service, "read_latest", return_value=90.), \
                 mock.patch.object(service, "read_net_load", return_value=5.), \
                 mock.patch.object(service.time, "time", return_value=now_ms / 1000):
                self.assertEqual(service.build_payload()["power_setpoint[kW]"], expected)


if __name__ == "__main__":
    unittest.main()


class DayAheadPlanTests(unittest.TestCase):
    """client.day_ahead_points / day_ahead_telemetry: plan za jutri enkrat v plan_da_*."""

    def balance(self, start, n):
        t0 = pd.Timestamp(start, tz="Europe/Ljubljana")
        return [{"time": t0 + pd.Timedelta(minutes=15 * i), "battery_kw": 10., "grid_kw": 50., "solar_kw": 5.,
                 "consumption_kw": 45., "soc": 0.5} for i in range(n)]

    def test_full_day_points(self):
        from client import day_ahead_points
        day = pd.Timestamp("2026-11-27", tz="Europe/Ljubljana")
        bal = self.balance("2026-11-26 13:00", 11 * 4) + self.balance("2026-11-27 00:00", 96)
        pts = day_ahead_points(bal, day, day + pd.DateOffset(days=1))
        self.assertEqual(len(pts), 2 * 96)
        self.assertEqual(pts[0]["ts"], int(day.timestamp() * 1000))
        self.assertEqual(pts[0]["values"]["plan_da_battery[kW]"], 10.)
        self.assertEqual(pts[1], {"ts": int(day.timestamp() * 1000) + Q, "values": {"plan_da_soc[%]": 50.}})

    def test_partial_day_is_skipped(self):
        from client import day_ahead_points
        day = pd.Timestamp("2026-11-27", tz="Europe/Ljubljana")
        self.assertIsNone(day_ahead_points(self.balance("2026-11-27 00:00", 60), day, day + pd.DateOffset(days=1)))

    def test_dst_day_has_92_intervals(self):
        from client import day_ahead_points
        day = pd.Timestamp("2027-03-28", tz="Europe/Ljubljana")
        pts = day_ahead_points(self.balance("2027-03-28 00:00", 92), day, day + pd.DateOffset(days=1))
        self.assertEqual(len(pts), 2 * 92)

    def test_only_when_enabled_and_not_written(self):
        from unittest import mock
        import client
        day = pd.Timestamp("2026-11-26", tz="Europe/Ljubljana")
        bal = self.balance("2026-11-27 00:00", 96)
        req = {"next_day": True, "unique_id": "Deplast"}
        with mock.patch.object(client, "day_ahead_written", return_value=False):
            self.assertEqual(len(client.day_ahead_telemetry("id", bal, day, req)), 192)
            self.assertEqual(client.day_ahead_telemetry("id", bal, day, {**req, "next_day": False}), [])
            self.assertEqual(client.day_ahead_telemetry("id", bal, day, {**req, "unique_id": "Marsigroup"}), [])
        with mock.patch.object(client, "day_ahead_written", return_value=True):
            self.assertEqual(client.day_ahead_telemetry("id", bal, day, req), [])
        with mock.patch.object(client, "day_ahead_written", side_effect=RuntimeError("baza")):
            self.assertEqual(client.day_ahead_telemetry("id", bal, day, req), [])
