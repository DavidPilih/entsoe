"""Kolektivni dopust (TB atribut device_energy_protocol, zacasno) pri Marsigroup. Brez baze in MQTT."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pandas as pd

import BHEE_simon_MQTT as bhee
import client
from algo_marsi import optimize_marsi
from prepare_data import grid_setpoint

WEEK = {day: "samooskrba" for day in ("pon", "tor", "sre", "cet", "pet", "sob", "ned", "prazniki")}
DAYS = [f"2026-12-{d}" for d in (28, 29, 30, 31)] + [f"2027-01-0{d}" for d in (1, 2, 3)]
# Enako kot shrani widget: "stalno" je VEDNO samooskrba (zaklenjen teden) in ne pomeni dopusta.
REGIMES = {"schema_version": 2, "stalno": WEEK,
           "zacasno": [{"naziv": "Kolektivni dopust", "datum": d, "rezim": "samooskrba"} for d in DAYS]}
FIXED = {"high": 140, "low": 80, "high_from": 6, "high_to": 22, "peak_to": 15, "charge_from": 22,
         "charge_grid_limit_kw": 185, "charge_power_frac": 0.6, "charge_full_by": 5}
AUTO = ("charging", 77.0)


def at(text):
    return pd.Timestamp(text, tz="Europe/Ljubljana")


class LeaveTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cache = Path(folder.name) / "regimes"
        for patch in (mock.patch.object(client, "REGIMES_CACHE_DIR", self.cache),
                      mock.patch.object(client, "fetch_device_id", return_value="id")):
            patch.start()
            self.addCleanup(patch.stop)

    def send(self, when, regimes=REGIMES, manual=None, fixed=FIXED, net=10.):
        """build_payload za čas when; avtomatika je nadomeščena z AUTO. regimes: slovar ali izjema."""
        fetch = {"side_effect": regimes} if isinstance(regimes, Exception) else {"return_value": regimes}
        read = {"side_effect": net} if isinstance(net, Exception) else {"return_value": net}
        with mock.patch.object(client, "fetch_device_regimes", **fetch), \
                mock.patch.object(bhee, "current_slot_ms", return_value=int(at(when).timestamp() * 1000)), \
                mock.patch.object(bhee, "device_settings", return_value={"fixed_marsi": fixed}), \
                mock.patch.object(bhee, "read_manual", return_value=manual), \
                mock.patch.object(bhee, "read_net_load", **read), \
                mock.patch.object(bhee, "realtime", return_value=AUTO):
            payload = bhee.build_payload()
        self.assertTrue(payload["success"])
        return payload["operation"], payload["power_setpoint[kW]"]

    def test_leave_times(self):
        for when in ("2026-12-28 10:00", "2026-12-28 22:00", "2027-01-02 23:00", "2027-01-03 03:00", "2027-01-03 21:45"):
            self.assertEqual(self.send(when), ("self_consumption", 0.), when)

    def test_normal_after_leave(self):
        # 3. 1. ob 22h se začne polnjenje za ponedeljek; "stalno: samooskrba" tega ne sme preprečiti.
        for when in ("2027-01-03 22:00", "2027-01-04 03:00", "2027-01-04 06:00", "2027-01-04 22:00"):
            self.assertEqual(self.send(when), AUTO, when)

    def test_night_before_leave(self):
        self.assertEqual(self.send("2026-12-27 21:45"), AUTO)
        self.assertEqual(self.send("2026-12-27 22:00"), ("self_consumption", 0.))

    def test_override_and_manual_have_priority(self):
        self.assertEqual(self.send("2026-12-28 10:00", manual=100.), ("charging", 100.))
        override = {"until": "2026-12-28 12:00", "operation": "idle", "setpoint": 186}
        with mock.patch.object(bhee.time, "time", return_value=at("2026-12-28 10:00").timestamp()):
            self.assertEqual(self.send("2026-12-28 10:00", manual=100., fixed=dict(FIXED, override=override)),
                             ("idle", 186.))

    def test_leave_setpoint(self):
        # 2 kW namesto 0, a nikoli nad neto odjemom (sicer bi baterija polnila iz omrežja); brez meritve 0.
        fixed = dict(FIXED, leave_setpoint_kw=2)
        for net, expected in ((10., 2.), (1.26, 1.3), (0., 0.), (-30., 0.), (None, 0.), (RuntimeError("baza"), 0.)):
            self.assertEqual(self.send("2026-12-28 23:00", fixed=fixed, net=net), ("self_consumption", expected), net)
        self.assertEqual(self.send("2027-01-04 10:00", fixed=fixed), AUTO)        # po dopustu nespremenjeno

    def test_read_failure(self):
        error = RuntimeError("ni baze")
        self.assertEqual(self.send("2026-12-28 22:00", error), AUTO)                      # cache še ni
        self.assertEqual(self.send("2026-12-28 22:00"), ("self_consumption", 0.))         # uspe, shrani
        self.assertEqual(self.send("2026-12-28 22:15", error), ("self_consumption", 0.))  # iz cache
        self.assertEqual(self.send("2027-01-03 22:00", error), AUTO)                      # tudi iz cache se konča
        next(self.cache.glob("*.json")).write_text("{pokvarjeno", encoding="utf-8")
        self.assertEqual(self.send("2026-12-28 22:15", error), AUTO)

    def test_cache_write_failure_does_not_stop(self):
        with mock.patch.object(client.os, "replace", side_effect=OSError("disk")):
            self.assertEqual(self.send("2026-12-28 10:00"), ("self_consumption", 0.))

    def test_no_attribute_clears_cache(self):
        self.send("2026-12-28 10:00")
        self.assertEqual(self.send("2026-12-28 10:00", client.NoRegimesError("ni")), AUTO)
        self.assertEqual(json.loads(next(self.cache.glob("*.json")).read_text(encoding="utf-8")), {})

    def test_other_regimes_unchanged(self):
        for name in ("bsp", "rezanje_konic", "nekaj"):
            regimes = {"stalno": WEEK, "zacasno": [{"datum": "2026-12-28", "rezim": name}]}
            self.assertEqual(self.send("2026-12-28 10:00", regimes), AUTO, name)
        self.assertEqual(self.send("2026-12-28 10:00", {"stalno": WEEK, "zacasno": []}), AUTO)

    def test_schedule(self):
        # 3. 1. 12:00 → 4. 1. 6:00: do 22h samo iz sonca, nato običajno polnjenje iz omrežja.
        times = list(pd.date_range("2027-01-03 12:00", periods=72, freq="15min", tz="Europe/Ljubljana"))
        solar = [40. if ts.hour < 14 and ts.day == 3 else 0. for ts in times]
        data = [{"time": ts.isoformat(), "price": 80.} for ts in times]
        leave = [client.is_leave(REGIMES, ts) for ts in times]
        rows = optimize_marsi(data, times, 430., 200., .5, .05, 1., solar, [10.] * 72, .1, .8, [True] * 72, 0.,
                              [80.] * 72, FIXED, leave)
        for ts, row in zip(times, rows):
            if ts < at("2027-01-03 22:00"):
                self.assertAlmostEqual(row["grid_kw"], 0.)
                self.assertEqual(grid_setpoint(row, .05, 186.), ("self_consumption", 0.))
        self.assertAlmostEqual(rows[0]["battery_kw"], 30.)
        self.assertGreater(rows[40]["battery_kw"], 1.)
        self.assertEqual(grid_setpoint(rows[40], .05, 186.)[0], "charging")
        self.assertAlmostEqual(rows[-1]["soc"], 1.)

    def test_schedule_limits(self):
        # Prazna: poraba gre iz omrežja; polna: presežek sonca gre v omrežje. SOC ostane v mejah.
        times = list(pd.date_range("2026-12-29 10:00", periods=2, freq="15min", tz="Europe/Ljubljana"))
        data = [{"time": ts.isoformat(), "price": 80.} for ts in times]
        for soc, solar, load, grid in ((.05, 0., 10., 10.), (1., 40., 10., -30.)):
            rows = optimize_marsi(data, times, 430., 200., soc, .05, 1., [solar] * 2, [load] * 2, .1, .8,
                                  [True] * 2, 0., [80.] * 2, FIXED, [True] * 2)
            self.assertAlmostEqual(rows[1]["grid_kw"], grid)
            self.assertAlmostEqual(rows[1]["soc"], soc)
            self.assertEqual(grid_setpoint(rows[1], .05, 186.), ("self_consumption", 0.))


if __name__ == "__main__":
    unittest.main()
