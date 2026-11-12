import unittest

from flat_grid import flat_charge_level, flat_grid_level


class FlatGridLevelTest(unittest.TestCase):
    def test_level_uses_exact_energy(self):
        load = [100., 120., 80., 140.]
        g = flat_grid_level(load, 30., 200.)
        used = sum(max(0., l - g) for l in load) * 0.25
        self.assertAlmostEqual(used, 30., places=4)
        self.assertAlmostEqual(g, 80., places=4)  # (20+40+0+60)/4 = 30

    def test_enough_energy_gives_zero(self):
        self.assertEqual(flat_grid_level([50., 60.], 100., 200.), 0.)

    def test_no_energy_gives_max_load(self):
        self.assertEqual(flat_grid_level([50., 90., 70.], 0., 200.), 90.)

    def test_power_limit(self):
        g = flat_grid_level([300., 300.], 100., 100.)  # max 100 kW × 0.5 h = 50 kWh < 100
        self.assertEqual(g, 0.)
        g = flat_grid_level([300., 300.], 40., 100.)
        self.assertAlmostEqual(sum(min(100., 300. - g) for _ in range(2)) * 0.25, 40., places=4)

    def test_variable_slot_hours(self):
        g = flat_grid_level([100., 100.], 15., 200., slot_h=[0.1, 0.25])
        self.assertAlmostEqual((100. - g) * 0.35, 15., places=4)


class FlatChargeLevelTest(unittest.TestCase):
    def test_level_charges_exact_energy(self):
        load = [10., 20., 10., 20.]
        g = flat_charge_level(load, 50., 120., 185.)
        charged = sum(min(120., max(0., g - l)) for l in load) * 0.25
        self.assertAlmostEqual(charged, 50., places=4)
        self.assertAlmostEqual(g, 65., places=4)

    def test_cannot_fill_gives_grid_limit(self):
        self.assertEqual(flat_charge_level([10.] * 4, 1000., 120., 185.), 185.)

    def test_power_limit_respected(self):
        g = flat_charge_level([0.] * 8, 200., 120., 185.)  # 120 kW × 2 h = 240 ≥ 200
        self.assertAlmostEqual(sum(min(120., g) for _ in range(8)) * 0.25, 200., places=4)
        self.assertAlmostEqual(g, 100., places=4)

    def test_nothing_needed(self):
        self.assertEqual(flat_charge_level([30., 10.], 0., 120., 185.), 10.)


class FlatCommandTest(unittest.TestCase):
    FIXED = {"high_from": 6, "charge_from": 22, "charge_grid_limit_kw": 185, "charge_power_frac": 0.6,
             "realtime": {"discharge_until": "14:45", "late_from": "13:00", "late_discharge_until": "15:15",
                          "charge_until": "05:00", "safety": 1.0}}

    def now(self, text):
        import pandas as pd
        return pd.Timestamp(text, tz="Europe/Ljubljana")

    def test_day_flat_level(self):
        from BHEE_simon_MQTT import flat_command
        profile = lambda end: ([0.25] * 4, [100., 120., 80., 140.], {})
        cmd = flat_command(self.now("2026-11-12 10:00"), 15., 300., self.FIXED, 200., True, profile, 130.)
        # energija = 10 % × 300 = 30 kWh → nivo 80 kW
        self.assertEqual(cmd, ("self_consumption", 80.0))

    def test_day_not_above_measured_net(self):
        from BHEE_simon_MQTT import flat_command
        profile = lambda end: ([0.25] * 4, [100., 120., 80., 140.], {})
        cmd = flat_command(self.now("2026-11-12 10:00"), 15., 300., self.FIXED, 200., True, profile, 50.)
        self.assertEqual(cmd, ("self_consumption", 50.0))

    def test_no_forecast_fallback(self):
        from BHEE_simon_MQTT import FALLBACK, flat_command
        cmd = flat_command(self.now("2026-11-12 10:00"), 50., 300., self.FIXED, 200., True, lambda end: None, 50.)
        self.assertEqual(cmd, FALLBACK)

    def test_night_charge(self):
        from BHEE_simon_MQTT import flat_command
        profile = lambda end: ([0.25] * 4, [10., 20., 10., 20.], {})
        cmd = flat_command(self.now("2026-11-11 23:00"), 50., 100., self.FIXED, 200., True, profile, 10.)
        # manjka 50 kWh, moč 120 → nivo 65 kW
        self.assertEqual(cmd, ("charging", 65.0))

    def test_night_full_none(self):
        from BHEE_simon_MQTT import flat_command
        cmd = flat_command(self.now("2026-11-11 23:00"), 99.9, 100., self.FIXED, 200., True,
                           lambda end: ([0.25], [10.], {}), 10.)
        self.assertIsNone(cmd)


if __name__ == "__main__":
    unittest.main()
