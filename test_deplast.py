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
               "regime_periods": [{"from": "2026-12-28", "to": "2027-01-10", "regime": "trgovanje_s_prevzemom"}],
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


class DeplastRegimeTests(unittest.TestCase):
    """Režimi (widget ali devices.json), rezerva za sonce ob izgubni oddaji in ravnanje servisa."""
    S, B, N = "trgovanje_s_prevzemom", "trgovanje_brez_prevzema", "navadni"
    CONTROL = {**DeplastSpreadTests.CONTROL, "grid_charge_cost_eur_mwh": 26, "charge_grid_limit_kw": 165,
               "charge_power_frac": 0.6, "solar_reserve_pct_per_hour": 3}

    def widget(self, week=None, periods=()):
        keys = ("pon", "tor", "sre", "cet", "pet", "sob", "ned", "prazniki")
        return {"schema_version": 2, "stalno": {key: week for key in keys},
                "zacasno": [{"datum": day, "rezim": regime} for day, regime in periods]}

    def plan(self, start, prices, solar, load=0., soc=0.05, regime=None, control=None, regimes=None):
        """Cel prepare_data.main z umetnimi urnimi cenami in soncem; vrne bilanco od start naprej."""
        import contextlib
        import io
        from unittest import mock
        import client
        import prepare_data
        start = pd.Timestamp(start)
        times = list(pd.date_range(start.normalize(), start + pd.Timedelta(hours=len(prices)), freq="15min",
                                   inclusive="left"))
        hour = [int((t - start).total_seconds() // 3600) for t in times]
        price = [(t, float(prices[h]) if h >= 0 else 0.) for t, h in zip(times, hour)]
        sun = [solar[h] if h >= 0 else 0. for h in hour]
        today = sum(t.date() == start.date() for t in times)
        control = dict(control or self.CONTROL)
        if regime:
            control["regime_periods"] = [{"from": "2000-01-01", "to": "2099-01-01", "regime": regime}]
        self.log = io.StringIO()
        with contextlib.redirect_stdout(self.log), \
             mock.patch.object(prepare_data, "device_settings", return_value={"control": control}), \
             mock.patch.object(prepare_data, "load_prices", return_value=(price, today, len(times) > today)), \
             mock.patch.object(prepare_data, "load_solar", return_value=({"rated_power_kw": 100.}, sun)), \
             mock.patch.object(prepare_data, "load_consumption", return_value=[load] * len(times)), \
             mock.patch.object(prepare_data, "fetch_leave_net", side_effect=RuntimeError("baza")), \
             mock.patch.object(client, "load_regimes", return_value=regimes or {}):
            result, _ = prepare_data.main(645., 300., 0., start.strftime("%Y-%m-%d"), 46., 15.,
                                          start.strftime("%H:%M"), soc, True, True, margin=0., min_soc=0.05,
                                          use_consumption=True, unique_id="Deplast", render_graph=False, sell_margin=0.)
        return result["energy_balance"]

    def test_regime_source(self):
        from client import trading_regime
        day = lambda d: pd.Timestamp(d).date()
        pick = lambda regimes, d: trading_regime(self.CONTROL, regimes, day(d))
        self.assertEqual([pick({}, d) for d in ("2026-12-27", "2026-12-28", "2027-01-10", "2027-01-11")],
                         [self.N, self.S, self.S, self.N])                       # brez widgeta: devices.json
        self.assertEqual(pick(self.widget(), "2026-12-29"), self.N)              # widget shranjen, nič izbrano
        self.assertEqual(pick(self.widget(self.B), "2027-02-01"), self.B)
        shut = self.widget(None, [("2026-12-29", self.B)])
        self.assertEqual([pick(shut, d) for d in ("2026-12-29", "2026-12-30")], [self.B, self.N])

    def test_unknown_regime_uses_devices_json(self):
        import contextlib
        import io
        from client import trading_regime
        day = pd.Timestamp("2026-12-29").date()
        for bad in (self.widget("bsp"), {"nekaj": 1}, ["x"], self.widget(7)):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(trading_regime(self.CONTROL, bad, day), self.S)
            self.assertIn("OPOZORILO", out.getvalue())

    def test_three_regimes(self):
        # torek: poceni, nato drago; poraba 50, sonce 80 v prvih urah
        prices, solar = [60.] * 3 + [200.] * 3, [80.] * 3 + [0.] * 3
        result = {r: self.plan("2027-02-02 09:00", prices, solar, 50., regime=r) for r in (self.N, self.S, self.B)}
        bought = {r: sum(o["grid_to_battery_kw"] for o in rows) / 4 for r, rows in result.items()}
        sold = {r: sum(o["grid_export_kw"] for o in rows if o["battery_kw"] < 0) / 4 for r, rows in result.items()}
        self.assertLess(sold[self.N], 1e-6)                  # navadni: med delavniki brez oddaje iz baterije
        self.assertGreater(bought[self.N], 10)               # za lastno porabo sme kupiti
        self.assertGreater(sold[self.S], 100)
        self.assertGreater(bought[self.S], 100)
        self.assertGreater(sum(o["solar_to_battery_kw"] for o in result[self.B]) / 4, 75)
        self.assertLess(max(o["grid_to_battery_kw"] for o in result[self.B]), 1e-6)

    def test_solar_only_never_buys_even_at_negative_price(self):
        for load in (0., 50.):
            rows = self.plan("2027-02-02 09:00", [-200.] * 3 + [300.] * 3, [40.] * 6, load, regime=self.B)
            self.assertLess(max(o["grid_to_battery_kw"] for o in rows), 1e-6)

    def test_davids_example(self):
        # -100, -10, -10, 20, sonce 10 kWh/h: po prvi uri ostane 2 × 3 % + 20 kWh prostora.
        rows = self.plan("2026-12-29 10:00", [-100., -10., -10., 20.], [10.] * 4, soc=0.75, regime=self.S)
        room = (1 - rows[3]["soc"]) * 645
        self.assertGreaterEqual(room, 2 * 0.03 * 645 + 20 - 1e-6)
        self.assertLess(room, 2 * 0.03 * 645 + 20 + 3)                      # sicer napolni do konca
        self.assertLess(sum(o["grid_export_kw"] for o in rows[:12]) / 4, 3.1)   # sonce v baterijo (korak urnika 0,75 kWh)
        self.assertTrue(all(o["battery_kw"] >= -1e-9 for o in rows[:12]))
        self.assertGreaterEqual((1 - rows[11]["soc"]) * 645, 2 * 0.03 * 645 - 1e-6)  # 6 % ostane za napako napovedi
        none = self.plan("2026-12-29 10:00", [-100., -10., -10., 20.], [10.] * 4, soc=0.75, regime=self.S,
                         control={**self.CONTROL, "solar_reserve_pct_per_hour": 0})
        self.assertAlmostEqual((1 - none[3]["soc"]) * 645, 20., delta=3)

    def test_no_reserve_without_sun(self):
        rows = self.plan("2027-02-02 00:00", [-100., -10., -10., 200.], [0.] * 4, soc=0.75, regime=self.S)
        self.assertGreater(max(o["soc"] for o in rows), 0.995)
        self.assertNotIn("Oddaja v izgubi", self.log.getvalue())

    def test_reserve_when_window_is_ahead(self):
        # ponoči poceni nakup, opoldne tri izgubne ure s 30 kW sonca: pred njimi ostane 3 × (30 + 19,35) kWh
        rows = self.plan("2027-02-02 02:00", [-50.] * 4 + [50.] * 4 + [5.] * 3 + [150.] * 3,
                         [0.] * 8 + [30.] * 3 + [0.] * 3, regime=self.S)
        self.assertGreaterEqual((1 - rows[31]["soc"]) * 645, 3 * (30 + 0.03 * 645) - 1e-6)

    def test_inside_window_full_battery_is_not_dumped(self):
        rows = self.plan("2027-02-02 11:00", [5.] * 3 + [150.] * 2, [30.] * 3 + [0.] * 2, soc=0.97, regime=self.S)
        self.assertTrue(all(o["battery_kw"] >= -1e-9 for o in rows[:12]))
        self.assertGreater(rows[11]["soc"], 0.99)            # še vedno pobere sonce, dokler je prostor

    def test_loss_limit_follows_sell_fee(self):
        # BSP 30: 2026 zaslužek +16, 2027 −15
        for start, loss in (("2026-12-29 10:00", False), ("2027-01-05 10:00", True)):
            rows = self.plan(start, [30.] * 3, [50.] * 3)
            self.assertEqual(rows[0]["sell_price"] < 0, loss)
            self.assertEqual("Oddaja v izgubi" in self.log.getvalue(), loss)

    def test_no_battery_export_at_loss(self):
        # Polna baterija, zelo negativna cena pozneje: ne prazni v omrežje v izgubi, da bi spet kupila.
        rows = self.plan("2027-02-02 10:00", [0.] * 2 + [-400.] * 2, [0.] * 4, soc=1., regime=self.S)
        self.assertTrue(all(o["battery_kw"] >= -1e-9 for o in rows))

    def test_end_of_trading_in_january(self):
        # nedelja 10. 1. proda; ponedeljek 11. 1. (navadni) iz baterije ne oddaja
        rows = self.plan("2027-01-10 20:00", [100.] * 4 + [300.] * 4, [0.] * 8, soc=1.)
        self.assertGreater(sum(o["grid_export_kw"] for o in rows[:16]), 10)
        self.assertLess(sum(o["grid_export_kw"] for o in rows[16:]), 1e-6)

    def test_widget_leave_uses_measured_load(self):
        from unittest import mock
        import client
        import prepare_data
        times = [pd.Timestamp("2027-04-30 12:00"), pd.Timestamp("2027-05-03 12:00")]
        with mock.patch.object(client, "load_regimes", return_value=self.widget(None, [("2027-04-30", self.B)])):
            self.assertEqual(prepare_data.control_regimes("Deplast", times, self.CONTROL),
                             ([self.B, self.N], [True, False]))

    # --- servis
    def test_service_stores_surplus_at_loss(self):
        idle = slots("i", "i")
        run = lambda net, market, s=idle, soc=60., only=False: realtime_command(
            T0, s, soc, 645., net, CONTROL, 300., False, only, market)
        self.assertEqual(run(-40., {T0: (-5., -40.)}), ("self_consumption", 0.0))
        self.assertEqual(run(-40., {T0: (5., -40.)}), ("self_consumption", -40.0))     # oddaja se splača: po urniku
        self.assertEqual(run(-40., {}), ("self_consumption", -40.0))                    # ni cene: kot prej
        self.assertEqual(run(-40., {T0: (-5., -40.)}, soc=100.), ("self_consumption", -40.0))
        self.assertEqual(run(12., {T0: (-5., 12.)}), ("self_consumption", 12.0))        # brez viška: mirovanje
        # urnik hrani prostor za cenejšo uro: načrtovanih 30 odda, nepričakovanih 10 shrani
        later = [idle[0], (T0 + Q, "self_consumption", 0.1, 0.)]
        self.assertEqual(run(-40., {T0: (-5., -30.), T0 + Q: (-90., 0.)}, later), ("self_consumption", -30.0))
        self.assertEqual(run(-40., {T0: (-5., -30.), T0 + Q: (-2., 0.)}, later), ("self_consumption", 0.0))
        # polnjenje iz sonca nad načrtom in star ukaz za prodajo
        self.assertEqual(run(-80., {T0: (-5., 0.)}, [(T0, "self_consumption", 0.1, 0.)]), ("self_consumption", 0.0))
        self.assertEqual(run(5., {T0: (-5., -100.)}, [(T0, "discharging", -0.5, -145.)]), ("self_consumption", 0.0))

    def test_service_solar_only_never_buys(self):
        for net, expected in ((40., 40.0), (-30., 0.0)):
            self.assertEqual(realtime_command(T0, slots("c", "c"), 30., 645., net, CONTROL, 300., False, True),
                             ("self_consumption", expected))
        self.assertEqual(clamp_schedule("charging", 150., CONTROL, False, True), ("self_consumption", 0.0))

    def test_service_reads_regime(self):
        from unittest import mock
        import client
        import deplast_service as service
        now_ms = int(pd.Timestamp("2027-02-02 10:00", tz="Europe/Ljubljana").timestamp() * 1000)
        sale, buy = [(now_ms, "discharging", -0.6, -175.)], [(now_ms, "charging", 0.5, 155.)]
        cases = ((self.S, sale, -175.), (self.B, sale, -175.), (None, sale, 0.), (self.S, buy, 155.), (self.B, buy, 5.))
        for regime, plan, expected in cases:
            for market in ({now_ms: (100., -175.)}, RuntimeError("baza")):
                read = dict(side_effect=market) if isinstance(market, Exception) else dict(return_value=market)
                with mock.patch.object(service, "device_settings", return_value={
                        "control": {**self.CONTROL, "realtime": {"enabled": True}}, "capacity_kwh": 645}), \
                     mock.patch.object(client, "load_regimes", return_value=self.widget(regime)), \
                     mock.patch.object(service, "read_slots", return_value=plan), \
                     mock.patch.object(service, "read_market", **read), \
                     mock.patch.object(service, "read_latest", return_value=90. if plan is sale else 50.), \
                     mock.patch.object(service, "read_net_load", return_value=5.), \
                     mock.patch.object(service.time, "time", return_value=now_ms / 1000):
                    self.assertEqual(service.build_payload()["power_setpoint[kW]"], expected, (regime, plan))

    def test_export_only_above_min_price(self):
        """Intersocks: prodaja samo v četrturah z BSP ≥ 250, najprej v najdražjih; sicer samo lastna raba."""
        from client import EXPORT_ALLOWED_KEY, balance_data_points
        control = {**self.CONTROL, "export_min_price_eur_mwh": 250}
        prices = [30.] * 6 + [100.] * 6 + [249.] * 2 + [250.] + [100.] * 3 + [400.] + [100.] * 5   # sobota
        rows = self.plan("2026-12-19 00:00", prices, [0.] * 24, load=20., regime=self.S, control=control)
        for row in rows:
            if row["price"] < 250:
                self.assertGreaterEqual(row["grid_kw"], -1e-6)
            self.assertEqual(row["export_allowed"], row["price"] >= 250)
        exported = lambda price: sum(r["grid_export_kw"] for r in rows if r["price"] == price) / 4
        self.assertAlmostEqual(exported(400.), 175., delta=8.)            # najdražja ura do meje oddaje
        self.assertGreater(exported(250.), 100.)                            # meja 250 je vključena
        self.assertTrue(any(r["battery_kw"] < -1. for r in rows if r["price"] == 249.))   # lastna raba ostane
        self.assertEqual([balance_data_points([r])[0]["values"][EXPORT_ALLOWED_KEY] for r in (rows[0], rows[56])], [0, 1])
        # brez nastavitve (Deplast) velja kot prej: prodaja tudi pod 250
        rows = self.plan("2026-12-19 00:00", [30.] * 6 + [249.] * 18, [0.] * 24, load=20., regime=self.S)
        self.assertLess(min(r["grid_kw"] for r in rows), -100.)
        self.assertNotIn("export_allowed", rows[0])

    def test_setpoint_topic(self):
        from config import setpoint_topic_name
        self.assertEqual([setpoint_topic_name(n) for n in ("Intersocks-dev", "Deplast", "Marsigroup")],
                         ["Intersocks", "Deplast", "Marsigroup"])

    def test_message_unique_id(self):
        from config import message_unique_id
        self.assertEqual([message_unique_id(n) for n in ("Intersocks-dev", "Deplast")], ["Intersocks", "Deplast"])

    def test_mqtt_messages_use_public_name(self):
        from unittest import mock
        import json
        import no_mqtt_server as server
        status = server.public_status({"watchdog": 1, "successful": ["Deplast", "Intersocks-dev"], "unsuccessful": [],
                                       "manual_schedule": {}, "devices": {"Intersocks-dev": {"success": True}},
                                       "watchdogs": {"Intersocks-dev": 1, "Marsigroup": 0}})
        self.assertNotIn("Intersocks-dev", json.dumps(status))
        self.assertEqual(status["watchdogs"], {"Intersocks": 1, "Marsigroup": 0})
        self.assertEqual(status["successful"], ["Deplast", "Intersocks"])
        for name, topic, public in (("Intersocks-dev", "Intersocks", "Intersocks"), ("Marsigroup", "Marsigroup", "Marsigroup"),
                                    ("03-enerArkAgg", "03", "03-enerArkAgg")):
            client = mock.Mock()
            client.publish.return_value.rc = 0
            result = {"success": True, "unique_id": name, "data": []}
            server.send_response(client, result, base_topic="t")
            self.assertEqual(client.publish.call_args[0][0], f"t/{topic}")
            self.assertEqual(json.loads(client.publish.call_args[0][1])["unique_id"], public)
            self.assertEqual(result["unique_id"], name)   # notranje ime ostane

    def test_watchdog_timeout_follows_interval(self):
        """Marsigroup dobi ukaz na 15 min, Deplast in Intersocks na 2 min (meja ostane 5 min)."""
        from unittest import mock
        import no_mqtt_server as server
        seen = {name: (1000., True) for name in ("Marsigroup", "Deplast", "Intersocks")}
        with mock.patch.object(server, "_setpoint_seen", seen), mock.patch.object(server, "_device_status", {}):
            for name, minutes, healthy in (("Marsigroup", 14.9, True), ("Marsigroup", 15.2, True), ("Marsigroup", 16, False),
                                           ("Deplast", 5, True), ("Deplast", 6, False),
                                           ("Intersocks-dev", 5, True), ("Intersocks-dev", 6, False)):
                self.assertEqual(server.device_healthy(name, 1000. + minutes * 60), healthy, (name, minutes))
            seen["Marsigroup"] = (1000., False)
            self.assertFalse(server.device_healthy("Marsigroup", 1060.))

    def test_service_export_permission(self):
        from unittest import mock
        import client
        import deplast_service as service
        now_ms = int(pd.Timestamp("2027-02-06 10:00", tz="Europe/Ljubljana").timestamp() * 1000)   # sobota
        control = {**self.CONTROL, "export_min_price_eur_mwh": 250, "realtime": {"enabled": True}}
        plan = [(now_ms, "discharging", -0.6, -175.)]
        for allowed, enabled, expected in ((True, True, -175.), (False, True, 0.), (RuntimeError("baza"), True, 0.),
                                           (True, False, -175.), (False, False, 0.)):
            read = dict(side_effect=allowed) if isinstance(allowed, Exception) else dict(return_value=allowed)
            current = {**control, "realtime": {"enabled": enabled}}
            with mock.patch.object(service, "device_settings", return_value={"control": current, "capacity_kwh": 645}), \
                 mock.patch.object(client, "load_regimes", return_value=self.widget(self.S)), \
                 mock.patch.object(service, "read_slots", return_value=plan), \
                 mock.patch.object(service, "read_market", return_value={}), \
                 mock.patch.object(service, "read_trading_day", return_value=True), \
                 mock.patch.object(service, "read_export_allowed", **read), \
                 mock.patch.object(service, "read_latest", return_value=90.), \
                 mock.patch.object(service, "read_net_load", return_value=5.), \
                 mock.patch.object(service.time, "time", return_value=now_ms / 1000):
                payload = service.build_payload()
                self.assertEqual((payload["operation"], payload["power_setpoint[kW]"]), ("trading", expected),
                                 (allowed, enabled))

    def test_service_day_below_min_price(self):
        """Dan brez BSP ≥ 250 (ali brez podatka): vedno self_consumption 0; ročna prednost še velja."""
        from unittest import mock
        import client
        import deplast_service as service
        now_ms = int(pd.Timestamp("2027-02-06 10:00", tz="Europe/Ljubljana").timestamp() * 1000)
        control = {**self.CONTROL, "export_min_price_eur_mwh": 250, "realtime": {"enabled": True}}
        override = {"until": "2027-02-06 11:00", "operation": "charging", "setpoint": 20}
        for read, extra, expected in (
                (dict(return_value=False), {}, ("self_consumption", 0.0)),
                (dict(side_effect=RuntimeError("baza")), {}, ("self_consumption", 0.0)),
                (dict(return_value=True), {"override": override}, ("charging", 20.0))):
            with mock.patch.object(service, "device_settings", return_value={"control": {**control, **extra}}), \
                 mock.patch.object(client, "load_regimes", return_value=self.widget(self.B)), \
                 mock.patch.object(service, "read_slots", return_value=[(now_ms, "discharging", -0.6, -175.)]), \
                 mock.patch.object(service, "read_trading_day", **read), \
                 mock.patch.object(service, "hold_for_tomorrow", return_value=False), \
                 mock.patch.object(service.time, "time", return_value=now_ms / 1000):
                payload = service.build_payload()
                self.assertEqual((payload["operation"], payload["power_setpoint[kW]"]), expected)

    def test_fills_before_sale(self):
        from deplast_service import fills_before_sale
        tomorrow = T0 + 4 * Q   # danes 4 četrture, jutri od 5. naprej
        def run(nets, soc=50., cap=100., sale=8, **kw):
            rows = [(T0 + i * Q, net, i >= sale) for i, net in enumerate(nets)]
            return fills_before_sale(soc, cap, 180., 5., kw.get("rows", rows), tomorrow)
        self.assertTrue(run([0.] * 4 + [-50.] * 4 + [0.]))              # jutri +50 kWh → polna
        self.assertFalse(run([0.] * 4 + [-40.] * 4 + [0.]))             # +40 → 90 %
        self.assertFalse(run([40.] * 4 + [-50.] * 4 + [0.]))            # danes porabi 40 → 60 %
        self.assertTrue(run([0.] * 4 + [-50.] * 4 + [20.] * 2, sale=9)) # jutri pred prodajo ne prazni
        self.assertTrue(run([400.] * 4 + [-95.] * 4 + [0.]))            # prazni največ do 5 %
        self.assertFalse(run([0.] * 4 + [-400.] + [0.] * 4, cap=1000.)) # moč polnjenja 180 kW
        self.assertIsNone(run([0.] * 9, soc=None))
        self.assertIsNone(run([0.] * 8))                                 # prodaje ni v napovedi
        self.assertIsNone(run([], rows=[(T0, 0., False), (T0 + 2 * Q, 0., False)]))   # luknja

    def test_service_holds_before_trading_day(self):
        from unittest import mock
        import client
        import deplast_service as service
        now = pd.Timestamp("2027-02-05 18:00", tz="Europe/Ljubljana")
        now_ms = int(now.timestamp() * 1000)
        midnight = int(pd.Timestamp("2027-02-06", tz="Europe/Ljubljana").timestamp() * 1000)
        control = {**self.CONTROL, "export_min_price_eur_mwh": 250, "realtime": {"enabled": True}}
        def rows(solar):   # poraba 30 kW, jutri 8–16 h višek, prodaja od 17 h
            return [(ts, -solar if midnight + 8 * 4 * Q <= ts < midnight + 16 * 4 * Q else 30., ts >= midnight + 17 * 4 * Q)
                    for ts in range(now_ms, midnight + 96 * Q, Q)]
        idle = [(now_ms, "idle", 0., None)]
        cases = ((True, rows(20.), idle, 30.), (True, rows(150.), idle, 0.), (False, rows(20.), idle, 0.),
                 (True, [], idle, 0.), (True, RuntimeError("baza"), idle, 0.),
                 (True, rows(20.), [(now_ms, "discharging", -0.6, -175.)], 0.))   # nikoli oddaja
        for tomorrow, forecast, plan, expected in cases:
            read = dict(side_effect=forecast) if isinstance(forecast, Exception) else dict(return_value=forecast)
            with mock.patch.object(service, "device_settings", return_value={"control": control, "capacity_kwh": 645}), \
                 mock.patch.object(client, "load_regimes", return_value=self.widget(self.B)), \
                 mock.patch.object(service, "read_trading_day", side_effect=lambda ms: tomorrow and ms >= midnight), \
                 mock.patch.object(service, "read_forecast_rows", **read), \
                 mock.patch.object(service, "read_slots", return_value=plan), \
                 mock.patch.object(service, "read_market", return_value={}), \
                 mock.patch.object(service, "read_latest", return_value=60.), \
                 mock.patch.object(service, "read_net_load", return_value=30.), \
                 mock.patch.object(service.time, "time", return_value=now_ms / 1000):
                payload = service.build_payload()
                self.assertEqual((payload["operation"], payload["power_setpoint[kW]"]), ("self_consumption", expected),
                                 (tomorrow, plan))

    def test_trading_day_reads_whole_local_day(self):
        from unittest import mock
        import deplast_service as service
        now = pd.Timestamp("2027-02-06 22:00", tz="Europe/Ljubljana")
        for value, expected in ((1, True), (0, False), (None, False)):
            conn = mock.MagicMock()
            cur = conn.cursor.return_value.__enter__.return_value
            cur.fetchone.return_value = (value,)
            with mock.patch.object(service, "db_connect", return_value=conn):
                self.assertEqual(service.read_trading_day(int(now.timestamp() * 1000)), expected)
            bounds = cur.execute.call_args[0][1][2:]
            self.assertEqual(bounds, tuple(int(pd.Timestamp(d, tz="Europe/Ljubljana").timestamp() * 1000)
                                           for d in ("2027-02-06", "2027-02-07")))

    def test_sell_price_telemetry_only_with_control(self):
        from client import SELL_PRICE_KEY, balance_data_points
        rows = self.plan("2026-12-29 10:00", [30.], [0.])
        self.assertEqual(balance_data_points(rows)[0]["values"][SELL_PRICE_KEY], 16.)
        del rows[0]["sell_price"]
        self.assertNotIn(SELL_PRICE_KEY, balance_data_points(rows[:1])[0]["values"])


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


if __name__ == "__main__":
    unittest.main()
