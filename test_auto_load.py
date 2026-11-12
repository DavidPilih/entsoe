import unittest

import pandas as pd

from prepare_data import clip_ratio, replace_night_load


class AutoLoadTests(unittest.TestCase):
    def test_clip_ratio(self):
        self.assertAlmostEqual(clip_ratio(129., 100., .8, 1.5), 1.29)
        self.assertEqual(clip_ratio(200., 100., .8, 1.5), 1.5)
        self.assertEqual(clip_ratio(10., 100., .8, 1.5), .8)       # prost dan: navzdol
        self.assertIsNone(clip_ratio(None, 100., .8, 1.5))
        self.assertIsNone(clip_ratio(50., 0., .8, 1.5))

    def test_window_start(self):
        from prepare_data import auto_window_start
        at = lambda s: pd.Timestamp(s, tz='Europe/Ljubljana')
        auto = {"from_hour": 6, "window_hours": 1.5}
        self.assertEqual(auto_window_start(at('2026-11-11 10:45'), auto), at('2026-11-11 09:15'))
        self.assertEqual(auto_window_start(at('2026-11-11 07:00'), auto), at('2026-11-11 06:00'))   # ne pred 6h
        self.assertEqual(auto_window_start(at('2026-11-11 10:45'), {"from_hour": 6}), at('2026-11-11 06:00'))

    def test_night_load_identity_when_not_applied(self):
        # Izračun podnevi: vrne ISTI seznam (zato se izpis »Ponoči uporabim …« ne pokaže).
        times = list(pd.date_range('2026-11-11 08:45', periods=8, freq='15min'))
        loads = [100.] * 8
        fixed = {'charge_from': 22, 'high_from': 6}
        self.assertIs(replace_night_load(times, [True] * 8, loads, fixed, 150.), loads)

    def test_refresh_times(self):
        from no_mqtt_server import seconds_until_next_refresh
        at = lambda s: pd.Timestamp(s, tz='UTC')
        self.assertEqual(seconds_until_next_refresh(at('2026-11-11 08:00:00')), 600)   # → 08:10
        self.assertEqual(seconds_until_next_refresh(at('2026-11-11 08:10:00')), 900)   # → 08:25
        self.assertEqual(seconds_until_next_refresh(at('2026-11-11 08:56:00')), 840)   # → 09:10


if __name__ == '__main__':
    unittest.main()
