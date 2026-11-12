import unittest

from BHEE_simon_MQTT import apply_guards

FIXED = {"empty_zero_setpoint": True, "idle_setpoint_kw": 186, "cap_self_consumption_to_load": True}


class GuardTests(unittest.TestCase):
    def test_cap_self_consumption_to_load(self):
        # Obrat ne dela: plan 51,9 kW, izmerjeni neto 5 kW → 5 (baterija ne polni iz omrežja).
        self.assertEqual(apply_guards("self_consumption", 51.9, FIXED, 60., 5.), ("self_consumption", 5.))
        # Poraba višja od plana: plan ostane (baterija prazni do plana).
        self.assertEqual(apply_guards("self_consumption", 35., FIXED, 60., 110.), ("self_consumption", 35.))
        # Brez meritve: plan.
        self.assertEqual(apply_guards("self_consumption", 35., FIXED, 60., None), ("self_consumption", 35.))

    def test_charging_and_full_idle_unchanged(self):
        self.assertEqual(apply_guards("charging", 72., FIXED, 40., 5.), ("charging", 72.))
        self.assertEqual(apply_guards("idle", 186., FIXED, 100., 5.), ("idle", 186.))

    def test_partial_idle_follows_load(self):
        self.assertEqual(apply_guards("idle", 90., FIXED, 40., 12.), ("idle", 12.))

    def test_empty_and_none(self):
        self.assertEqual(apply_guards("self_consumption", 51.9, FIXED, 5., 80.), ("self_consumption", 0.))
        self.assertEqual(apply_guards("idle", None, FIXED, 100., None), ("idle", 186.))

    def test_override_until(self):
        from BHEE_simon_MQTT import active_override
        fixed = {"override": {"until": "2026-11-06 22:00", "operation": "self_consumption", "setpoint": 0}}
        self.assertEqual(active_override(fixed, 1793947500000), ("self_consumption", 0.))   # 6.11. 7:45
        self.assertIsNone(active_override(fixed, 1793998800000))                           # 6.11. 22:00
        self.assertIsNone(active_override({}, 1793947500000))

    def test_realtime_discharge(self):
        import pandas as pd
        from BHEE_simon_MQTT import realtime_command
        fixed = {"high_from": 6, "charge_from": 22, "charge_grid_limit_kw": 185, "charge_power_frac": 0.6,
                 "realtime": {"enabled": True, "discharge_until": "14:45", "charge_until": "05:00"}}
        now = pd.Timestamp("2026-11-11 11:00", tz="Europe/Ljubljana")
        # SOC 25 %: 86 kWh do 5 %, 3,75 h do 14:45 → baterija 22,9 kW; neto 150 → setpoint 127,1
        self.assertEqual(realtime_command(now, 25., 430., 150., fixed, 200., True), ("self_consumption", 127.1))
        self.assertEqual(realtime_command(now, 5., 430., 150., fixed, 200., True), ("self_consumption", 0.))
        self.assertEqual(realtime_command(now, 25., 430., 10., fixed, 200., True), ("self_consumption", 0.))   # nikoli < 0
        self.assertIsNone(realtime_command(now, 25., 430., 150., fixed, 200., False))                         # vikend
        self.assertIsNone(realtime_command(now, 25., 430., 150., {**fixed, "realtime": {}}, 200., True))      # izklopljeno

    def test_realtime_late_target(self):
        import pandas as pd
        from BHEE_simon_MQTT import realtime_command
        rt = {"enabled": True, "discharge_until": "14:45", "late_from": "13:00", "late_discharge_until": "15:15"}
        fixed = {"high_from": 6, "charge_from": 22, "charge_grid_limit_kw": 185, "realtime": rt}
        at = lambda s: pd.Timestamp(f"2026-11-11 {s}", tz="Europe/Ljubljana")
        # 12:45: cilj 14:45 (2 h) → 43 kWh / 2 = 21,5 kW; 13:00: cilj 15:15 (2,25 h) → 19,1 kW
        self.assertEqual(realtime_command(at("12:45"), 15., 430., 120., fixed, 200., True), ("self_consumption", 98.5))
        self.assertEqual(realtime_command(at("13:00"), 15., 430., 120., fixed, 200., True), ("self_consumption", 100.9))
        self.assertEqual(realtime_command(at("15:00"), 7., 430., 120., fixed, 200., True)[0], "self_consumption")  # teče do 15:15
        self.assertIsNone(realtime_command(at("15:15"), 7., 430., 120., fixed, 200., True))

    def test_realtime_charge(self):
        import pandas as pd
        from BHEE_simon_MQTT import realtime_command
        fixed = {"high_from": 6, "charge_from": 22, "charge_grid_limit_kw": 185, "charge_power_frac": 0.6,
                 "realtime": {"enabled": True, "discharge_until": "14:45", "charge_until": "05:00"}}
        now = pd.Timestamp("2026-11-10 23:00", tz="Europe/Ljubljana")   # torek zvečer
        # SOC 30 %: manjka 301 kWh, 6 h do 5:00 → 50,2 kW; neto 20 → setpoint 70,2
        self.assertEqual(realtime_command(now, 30., 430., 20., fixed, 200., True), ("charging", 70.2))
        self.assertIsNone(realtime_command(now, 100., 430., 20., fixed, 200., True))                         # polna
        fri = pd.Timestamp("2026-11-06 23:00", tz="Europe/Ljubljana")
        self.assertIsNone(realtime_command(fri, 30., 430., 20., {**fixed, "no_charge_nights": ["fri"]}, 200., True))

    def test_manual_command(self):
        from BHEE_simon_MQTT import manual_command
        fixed = {"charge_grid_limit_kw": 185, "idle_setpoint_kw": 186}
        self.assertEqual(manual_command(186, 50., fixed), ("idle", 186.))
        self.assertEqual(manual_command(120, 50., fixed), ("charging", 120.))            # polni 70 kW
        self.assertEqual(manual_command(185.5, 50., fixed), ("charging", 185.))          # meja 185
        self.assertEqual(manual_command(30, 130., fixed), ("self_consumption", 30.))     # prazni 100 kW
        self.assertEqual(manual_command(0, 130., fixed), ("self_consumption", 0.))
        self.assertEqual(manual_command(40, None, fixed), ("charging", 40.))

    def test_disabled(self):
        self.assertEqual(apply_guards("self_consumption", 51.9, {}, 5., 5.), ("self_consumption", 51.9))


if __name__ == "__main__":
    unittest.main()
