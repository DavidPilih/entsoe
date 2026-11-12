"""Opazuje porabo Marsigroup (P_objekt_kW) in se konča, ko 5-min povprečje preseže prag.

Samo bere bazo. Ko se konča, izpiše čas in vrednost (Claude potem pošlje obvestilo).
Konča se tudi ob END_HOUR, če poraba ne zraste.
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import pandas as pd

from config import db_connect, fetch_device_id

DEVICE = "Marsigroup"
KEY = "P_objekt_kW"
THRESHOLD_KW = 30.     # običajno ~5 kW, ko obrat stoji; ~100 kW, ko dela
WINDOW_MIN = 5
CHECK_SECONDS = 60
END_HOUR = 22          # do kdaj opazujemo (lokalni čas)


def average(device_id):
    now_ms = int(time.time() * 1000)
    conn = db_connect(readonly=True)
    try:
        with conn.cursor() as cur:
            cur.execute('SELECT avg(coalesce(t.dbl_v, t.long_v)) FROM ts_kv t '
                        'JOIN key_dictionary kd ON kd.key_id = t."key" '
                        'WHERE t.entity_id = %s AND kd.key = %s AND t.ts >= %s',
                        (device_id, KEY, now_ms - WINDOW_MIN * 60 * 1000))
            row = cur.fetchone()
    finally:
        conn.close()
    return None if row is None or row[0] is None else float(row[0])


def main():
    device_id = fetch_device_id(DEVICE)
    while True:
        now = pd.Timestamp.now(tz="Europe/Ljubljana")
        if now.hour >= END_HOUR:
            print(f"{now:%H:%M} KONEC brez porasta porabe.", flush=True)
            return
        try:
            value = average(device_id)
        except Exception as exc:
            value = None
            print(f"{now:%H:%M} napaka pri branju: {type(exc).__name__}: {exc}", flush=True)
        if value is not None and value > THRESHOLD_KW:
            print(f"{now:%H:%M} PORABA ZRASLA: {value:.1f} kW (povprečje {WINDOW_MIN} min, prag {THRESHOLD_KW:.0f} kW)",
                  flush=True)
            return
        time.sleep(CHECK_SECONDS)


if __name__ == "__main__":
    main()
