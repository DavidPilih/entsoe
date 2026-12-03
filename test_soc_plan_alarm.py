import unittest

import pandas as pd

from soc_plan_alarm import evaluate, next_action, plan_value


class SocPlanAlarmTest(unittest.TestCase):
    def test_plan_value_uses_current_quarter(self):
        plan = {"09:00": 50., "09:15": 48.}
        self.assertEqual(plan_value(plan, pd.Timestamp("2026-12-03 09:14", tz="Europe/Ljubljana")), 50.)
        self.assertEqual(plan_value(plan, pd.Timestamp("2026-12-03 09:15", tz="Europe/Ljubljana")), 48.)
        self.assertIsNone(plan_value(plan, pd.Timestamp("2026-12-03 10:00", tz="Europe/Ljubljana")))

    def test_evaluate_threshold(self):
        self.assertEqual(evaluate(39., 50.), (True, -11.))
        self.assertEqual(evaluate(41., 50.), (False, -9.))
        self.assertEqual(evaluate(None, 50.), (False, None))

    def test_next_action(self):
        self.assertEqual(next_action(False, None, True, 100), "alarm")
        self.assertIsNone(next_action(True, 100, True, 130))       # znotraj ponovitve
        self.assertEqual(next_action(True, 100, True, 160), "alarm")
        self.assertEqual(next_action(True, 100, False, 170), "ok")
        self.assertIsNone(next_action(False, None, False, 170))


if __name__ == "__main__":
    unittest.main()
