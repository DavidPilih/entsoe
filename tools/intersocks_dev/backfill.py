"""Zgodovina za napravo Intersocks-dev: 1-min povprečja agregatov 07 → isti ključi kot izračunano polje.
Zapiše samo pred prvim zapisom izračunanega polja (ne prepisuje novih podatkov).

  python tools/intersocks_dev/backfill.py
"""
import os, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.dirname(HERE)); sys.path.insert(0, ROOT); import config_nopandas  # noqa: F401
from thingsboard_send_data import _request

ZAPISI = True
DNI = 7
DEV = "26580d20-02a9-11f2-aa09-21dd16aeebab"               # Intersocks-dev
SRC = {  # izhodni ključ: (naprava, ključ)
    "P_SE_kW": ("a4164af0-d825-11f1-8165-e3dbcd05613a", "active_power_total[kW]"),
    "P_HEE_kW": ("a52f0df0-d825-11f1-8165-e3dbcd05613a", "active_power_total[kW]"),
    "HEE_SOC": ("a52f0df0-d825-11f1-8165-e3dbcd05613a", "SOC[%]"),
    "P_prag_kW": ("a5b04be0-d825-11f1-8165-e3dbcd05613a", "power_active_total[kW]"),
}
MIN = 60_000
KOS = 600 * MIN                                            # TB: največ 700 intervalov na poizvedbo


def series(dev, key, start, end):
    out = {}
    t = start
    while t < end:
        e = min(t + KOS, end)
        r = _request("GET", f"/api/plugins/telemetry/DEVICE/{dev}/values/timeseries",
                     params={"keys": key, "startTs": t, "endTs": e, "interval": MIN, "agg": "AVG",
                             "limit": 100000}).json()
        for p in r.get(key, []):
            out[p["ts"] // MIN * MIN] = float(p["value"])
        t = e
    return out


def main():
    first = _request("GET", f"/api/plugins/telemetry/DEVICE/{DEV}/values/timeseries",
                     params={"keys": "P_SE_kW", "startTs": 0, "endTs": int(time.time() * 1000),
                             "limit": 1, "orderBy": "ASC"}).json()
    end = int(first["P_SE_kW"][0]["ts"]) // MIN * MIN if first.get("P_SE_kW") else int(time.time() * 1000) // MIN * MIN
    start = end - DNI * 86400_000
    data = {k: series(d, key, start, end) for k, (d, key) in SRC.items()}
    rows = []
    for ts in sorted(set().union(*[set(v) for v in data.values()])):
        vals = {k: round(data[k][ts], 3) for k in data if ts in data[k]}
        if all(k in vals for k in ("P_SE_kW", "P_HEE_kW", "P_prag_kW")):
            vals["P_objekt_kW"] = round(vals["P_prag_kW"] + vals["P_SE_kW"] + vals["P_HEE_kW"], 2)
        rows.append({"ts": ts, "values": vals})
    print("od", time.strftime("%d.%m. %H:%M", time.localtime(start / 1000)),
          "do", time.strftime("%d.%m. %H:%M", time.localtime(end / 1000)), "vrstic", len(rows),
          {k: len(v) for k, v in data.items()})
    if not ZAPISI:
        return
    for i in range(0, len(rows), 500):
        _request("POST", f"/api/plugins/telemetry/DEVICE/{DEV}/timeseries/ANY", json=rows[i:i + 500])
    print("zapisano")


if __name__ == "__main__":
    main()
