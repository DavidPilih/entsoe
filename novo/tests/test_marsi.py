"""Testi za Marsigroup z izmišljenimi podatki (brez baze, MQTT, interneta).
Zagon iz mape novo/:  python -m unittest discover tests
"""
import unittest

import pandas as pd

from algorithms.water_level import Battery, Interval, flat_level, plan
from config import MarsiConfig
from devices import marsi
from devices.schedule import database_rows, operation, telemetry
from devices.workdays import is_holiday, is_workday

CFG = MarsiConfig(peak_to=14, solar_factor=0.8)  # izmišljene nastavitve, neodvisne od devices.json


def day_times(start, periods):
    return list(pd.date_range(start, periods=periods, freq="15min"))


class WaterLevelTests(unittest.TestCase):
    def test_flat_level(self):
        self.assertAlmostEqual(flat_level([100.] * 4, 50., 200.), 50.)     # 4 × 0,25 h × 50 kW = 50 kWh
        self.assertEqual(flat_level([10.] * 4, 50., 200.), 0.)             # dovolj energije: odjem 0
        self.assertAlmostEqual(flat_level([300.] * 4, 100., 200.), 200.)   # 4 × 0,25 h × 100 kW = 100 kWh

    def test_charge_until_full_with_limits(self):
        intervals = [Interval(t, 80., 0., 75., "charge") for t in day_times("2026-11-04 22:00", 32)]
        steps = plan(intervals, Battery(430., 200., .05), 120., 185.)
        self.assertEqual(steps[0].battery_kw, 110.)                          # 185 − 75
        self.assertTrue(all(s.grid_kw <= 185 + 1e-9 for s in steps))
        self.assertAlmostEqual(steps[-1].soc, 1.)
        self.assertEqual(steps[-1].battery_kw, 0.)                           # polna: čaka

    def test_discharge_flat_no_export(self):
        times = day_times("2026-11-05 06:00", 32)
        intervals = [Interval(t, 140., 60. if 10 <= t.hour < 13 else 0., 100., "discharge") for t in times]
        steps = plan(intervals, Battery(430., 200., 1.), 120., 185.)
        grid = [s.grid_kw for s in steps]
        self.assertAlmostEqual(max(grid) - min(grid), 0., places=6)
        self.assertTrue(all(g >= -1e-9 for g in grid))
        self.assertAlmostEqual(steps[-1].soc, .05)


class MarsiTests(unittest.TestCase):
    def test_modes_and_prices(self):
        thu, sat = pd.Timestamp("2026-11-05 07:00"), pd.Timestamp("2026-11-07 07:00")
        self.assertEqual(marsi.mode(thu, CFG), "discharge")
        self.assertEqual(marsi.mode(pd.Timestamp("2026-11-05 15:00"), CFG), "idle")
        self.assertEqual(marsi.mode(pd.Timestamp("2026-11-05 23:00"), CFG), "charge")
        self.assertEqual(marsi.mode(sat, CFG), "idle")                       # vikend čez dan miruje
        self.assertEqual(marsi.price(thu, CFG), 140.)
        self.assertEqual(marsi.price(sat, CFG), 80.)
        self.assertTrue(is_holiday(pd.Timestamp("2026-10-31").date()))
        self.assertFalse(is_workday(pd.Timestamp("2026-11-01").date()))

    def test_window_and_factor_from_settings(self):
        cfg = MarsiConfig(peak_to=15)
        self.assertEqual(marsi.mode(pd.Timestamp("2026-11-05 14:30"), cfg), "discharge")
        self.assertEqual(marsi.mode(pd.Timestamp("2026-11-05 15:00"), cfg), "idle")
        self.assertAlmostEqual(marsi.solar_kw(200., 1000., MarsiConfig(solar_factor=0.7).solar_factor), 140.)

    def test_net_ratio(self):
        self.assertAlmostEqual(marsi.net_ratio(90., 80.), 1.125)
        self.assertEqual(marsi.net_ratio(200., 80.), 1.5)
        self.assertEqual(marsi.net_ratio(None, 80.), 1.)
        self.assertEqual(marsi.net_ratio(50., 5.), 1.)

    def test_solar_kw(self):
        self.assertAlmostEqual(marsi.solar_kw(204., 500., .8), 81.6)
        self.assertEqual(marsi.solar_kw(204., -5., .8), 0.)

    def plan_at(self, slot, measured_load):
        slot = pd.Timestamp(slot)
        times = marsi.timeline(slot)
        solar = [20.] * len(times)
        load = [100.] * len(times)                   # napovedan neto 80 kW
        battery = Battery(430., 200., .4)
        return marsi.make_plan(slot, battery, CFG, times, solar, load, measured_load, 20.)

    def test_correction_and_pessimism(self):
        steps, info = self.plan_at("2026-11-05 10:00", 120.)  # izmerjen neto 100 → razmerje 1,25
        self.assertAlmostEqual(info.ratio, 1.25)
        self.assertAlmostEqual(info.factor, 1.25 * 1.05)
        self.assertEqual(steps[0].time, pd.Timestamp("2026-11-05 10:00"))
        today = [s for s in steps if s.time.day == 5 and s.time.hour < 14]
        grid = [s.grid_kw for s in today]
        self.assertAlmostEqual(max(grid) - min(grid), 0., places=6)          # raven odjem do 14h
        self.assertAlmostEqual(today[-1].soc, .05)

    def test_last_hour_without_pessimism(self):
        _, info = self.plan_at("2026-11-05 13:15", 100.)     # razmerje 1, zadnja ura okna
        self.assertEqual(info.factor, 1.)

    def test_database_rows_and_telemetry(self):
        steps, _ = self.plan_at("2026-11-05 13:00", 100.)
        rows = database_rows(steps, 200.)
        self.assertEqual(rows[0][2], "self_consumption")
        self.assertEqual(operation(steps[4]), ("idle", None))                # 14:00
        points = telemetry(steps, steps[0].time, Battery(430., 200., .4))
        self.assertIn("forecast_grid[kW]", points[1]["values"])
        self.assertNotIn("forecast_consumption[kW]", points[1]["values"])


if __name__ == "__main__":
    unittest.main()
