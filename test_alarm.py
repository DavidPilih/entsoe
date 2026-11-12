import unittest

import pandas as pd

from alarm import DEFAULTS, Notifier, check

S = DEFAULTS
T = lambda s: pd.Timestamp(s, tz="Europe/Ljubljana")
OK = {"success": True, "power_setpoint[kW]": 107.4, "operation": "self_consumption"}


class AlarmTests(unittest.TestCase):
    def run_check(self, now="2026-11-11 11:00", setpoint="2026-11-11 10:59", watchdog="2026-11-11 10:59:50",
                  payload=OK, grid=(100, 100, 100, 100), battery=(20, 20, 20, 20), soc=40., workday=True):
        return check(T(now), S, T(setpoint) if setpoint else None, T(watchdog) if watchdog else None,
                     payload, list(grid), list(battery), soc, workday)

    def test_all_ok(self):
        self.assertEqual(self.run_check(), {})

    def test_timeouts(self):
        self.assertIn("setpoint", self.run_check(setpoint="2026-11-11 10:54"))
        self.assertIn("watchdog", self.run_check(watchdog="2026-11-11 10:58"))
        self.assertIn("setpoint", self.run_check(setpoint=None))

    def test_payload(self):
        self.assertIn("payload", self.run_check(payload={"success": True, "power_setpoint[kW]": None}))
        self.assertIn("payload", self.run_check(payload={"success": False, "power_setpoint[kW]": 0}))

    def test_grid_limit_needs_3_minutes(self):
        self.assertNotIn("grid", self.run_check(grid=(100, 190, 190)))
        self.assertIn("grid", self.run_check(grid=(190, 190, 190)))

    def test_day_charging(self):
        self.assertIn("charge", self.run_check(battery=(-10, -10, -10)))
        self.assertNotIn("charge", self.run_check(now="2026-11-11 23:00", setpoint="2026-11-11 22:59",
                                                  watchdog="2026-11-11 22:59:50", battery=(-50, -50, -50)))

    def test_empty_early(self):
        self.assertIn("empty", self.run_check(soc=5.))
        self.assertNotIn("empty", self.run_check(now="2026-11-11 14:30", setpoint="2026-11-11 14:29",
                                                 watchdog="2026-11-11 14:29:50", soc=5.))
        self.assertNotIn("empty", self.run_check(soc=5., workday=False))

    def test_notifier_dedup_and_ok(self):
        sent = []
        n = Notifier(lambda text, priority: sent.append((text, priority)))
        n.update(T("2026-11-11 11:00"), {"grid": "x"}, 30)
        n.update(T("2026-11-11 11:10"), {"grid": "x"}, 30)   # še ne ponovi
        n.update(T("2026-11-11 11:31"), {"grid": "x"}, 30)   # po 30 min ponovi
        n.update(T("2026-11-11 11:32"), {}, 30)              # spet OK
        self.assertEqual(len(sent), 3)
        self.assertEqual(sent[0][1], "urgent")          # odjem nad mejo zvoni
        self.assertEqual(sent[-1][1], "default")
        self.assertIn("OK", sent[-1][0])


if __name__ == "__main__":
    unittest.main()
