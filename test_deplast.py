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
        self.assertEqual(realtime_command(T0, s, 60., 645., 0., CONTROL, 300., False), ("discharging", -150.0))
        full = [(t, "discharging", -1., -175.) for t, *_ in s[:2]]
        self.assertEqual(realtime_command(T0, full, 90., 645., 0., CONTROL, 300., False), ("discharging", -175.0))

    def test_discharge_limited_by_soc(self):
        # SOC 6 %: 6,45 kWh do 5 % v 0,5 h → 12,9 kW
        self.assertEqual(realtime_command(T0, slots("d", "d"), 6., 645., 100., CONTROL, 300., True),
                         ("self_consumption", 87.1))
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
