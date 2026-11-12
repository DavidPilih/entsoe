import unittest

import pandas as pd

from algorithms.water_level import Battery
from devices.enerark import make_plan


class EnerArkTests(unittest.TestCase):
    def test_buy_cheap_sell_expensive(self):
        times = list(pd.date_range("2026-11-05 00:00", periods=4, freq="15min"))
        steps = make_plan(times, [10., 10., 300., 300.], [0.] * 4, [0.] * 4, Battery(10., 10., 0., 0., 1.))
        self.assertGreater(steps[0].battery_kw, 0)    # poceni: polni
        self.assertLess(steps[2].battery_kw, 0)       # drago: prazni
        self.assertEqual(steps[0].time, times[0])


if __name__ == "__main__":
    unittest.main()
