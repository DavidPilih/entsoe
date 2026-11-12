import unittest

import pandas as pd

from solar_calibration import factor_from


class SolarCalibrationTests(unittest.TestCase):
    def table(self, actual, ideal):
        index = pd.date_range('2026-11-01 08:00', periods=len(actual), freq='h', tz='Europe/Ljubljana')
        return pd.DataFrame({'dejansko': actual, 'idealno': ideal}, index=index)

    def test_ratio_of_sums(self):
        # 80 % idealne proizvodnje → faktor 0,8 (vsota, ne povprečje razmerij).
        self.assertAlmostEqual(factor_from(self.table([8.] * 6 + [80.] * 6, [10.] * 6 + [100.] * 6)), .8)

    def test_limits_and_too_few_hours(self):
        self.assertEqual(factor_from(self.table([300.] * 12, [100.] * 12)), 1.1)
        self.assertEqual(factor_from(self.table([1.] * 12, [100.] * 12)), .4)
        self.assertIsNone(factor_from(self.table([80.] * 5, [100.] * 5)))


if __name__ == '__main__':
    unittest.main()
