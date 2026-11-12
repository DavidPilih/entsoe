"""Počasno nočno polnjenje in setpointi pri mirovanju (izmišljeni podatki, brez omrežja)."""
import unittest

import pandas as pd

from algorithms.water_level import Battery, Interval, Step, plan
from config import MarsiConfig
from devices import marsi
from devices.schedule import operation

CFG = MarsiConfig(charge_full_by=5, idle_setpoint_kw=186., empty_zero_setpoint=True)


def night(start, periods, load=75.):
    times = pd.date_range(start, periods=periods, freq="15min")
    return [Interval(t, 80., 0., load, marsi.mode(t, CFG)) for t in times]


class SlowChargeTests(unittest.TestCase):
    def test_modes(self):
        self.assertEqual(marsi.mode(pd.Timestamp("2026-11-05 23:00"), CFG), "charge_slow")
        self.assertEqual(marsi.mode(pd.Timestamp("2026-11-06 04:45"), CFG), "charge_slow")
        self.assertEqual(marsi.mode(pd.Timestamp("2026-11-06 05:00"), CFG), "charge")

    def test_even_until_5_then_waits(self):
        steps = plan(night("2026-11-05 22:00", 32), Battery(430., 200., .05), 120., 185.)
        charging = [s.battery_kw for s in steps[:28]]                       # 22:00–4:45
        self.assertAlmostEqual(max(charging) - min(charging), 0., places=6)  # enakomerno
        self.assertAlmostEqual(charging[0], 430 * .95 / 7, places=3)         # 408,5 kWh / 7 h ≈ 58,4 kW
        self.assertAlmostEqual(steps[27].soc, 1.)                            # polna ob 5h
        self.assertTrue(all(s.battery_kw == 0 for s in steps[28:]))         # 5–6h čaka
        self.assertTrue(all(s.grid_kw <= 185 + 1e-9 for s in steps))
        self.assertEqual(operation(steps[0], **{"idle_setpoint": 186.})[0], "charging")
        self.assertAlmostEqual(operation(steps[0])[1], 75 + charging[0], places=3)  # setpoint = poraba + polnjenje

    def test_late_low_soc_uses_limit(self):
        steps = plan(night("2026-11-06 04:00", 8), Battery(430., 200., .2), 120., 185.)
        self.assertEqual(steps[0].battery_kw, 110.)   # 185 − 75 < 120
        self.assertEqual(steps[4].battery_kw, 110.)   # 5–6h: še ni polna → s polno dovoljeno močjo


class IdleSetpointTests(unittest.TestCase):
    def step(self, soc, grid=90.):
        return Step(pd.Timestamp("2026-11-06 05:30"), 80., 0., grid, 0., grid, soc)

    def test_rules(self):
        options = {"empty_soc": .05, "idle_setpoint": 186., "full_soc": 1.}
        self.assertEqual(operation(self.step(1.), **options), ("idle", 186.))             # polna čaka
        self.assertEqual(operation(self.step(.05), **options), ("self_consumption", 0.))  # prazna
        self.assertEqual(operation(self.step(.4), **options), ("idle", 90.))              # delno: ne polni
        self.assertEqual(operation(self.step(1.)), ("idle", None))                        # brez nastavitev


if __name__ == "__main__":
    unittest.main()
