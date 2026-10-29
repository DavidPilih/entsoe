"""Dnevne skripte: napoved porabe (consumption, consumption2) ter cene in sonce v TB (tb_entsoe_data_daily).

Teče kot ločen kontejner (Dockerfile.daily): ob zagonu in nato vsak dan ob DAILY_TIME.
"""
import os
import subprocess
import sys
import threading

import pandas as pd

DAILY_TIME = "13:30"  # po ~13:00 so na voljo jutrišnje cene
DAILY_SCRIPTS = [
    ["consumption.py"],
    ["consumption2.py"],  # napoved porabe za Marsigroup
    ["tb_entsoe_data_daily.py"],
]
DAILY_TIMEOUT_SECONDS = 30 * 60


def seconds_until_daily_run():
    now = pd.Timestamp.now(tz="Europe/Ljubljana")
    run = pd.Timestamp(f"{now:%Y-%m-%d} {DAILY_TIME}", tz="Europe/Ljubljana")
    if run <= now:
        run = pd.Timestamp(f"{now + pd.Timedelta(days=1):%Y-%m-%d} {DAILY_TIME}", tz="Europe/Ljubljana")
    return (run - now).total_seconds()


def run_daily_scripts(stopping):
    folder = os.path.dirname(os.path.abspath(__file__))
    for script in DAILY_SCRIPTS:
        if stopping.is_set():
            return
        print(f"[dnevno] Zaganjam {' '.join(script)} ...", flush=True)
        try:
            # Ločen proces: napaka ali sprememba globalnih spremenljivk (consumption2) ne vpliva na ostale skripte.
            done = subprocess.run([sys.executable, "-u", *script], cwd=folder,
                                  timeout=DAILY_TIMEOUT_SECONDS)
            print(f"[dnevno] {script[0]} končan (koda {done.returncode}).", flush=True)
        except Exception as exc:
            print(f"NAPAKA [dnevno] {script[0]}: {type(exc).__name__}: {exc}", flush=True)


def main():
    stopping = threading.Event()
    try:
        while True:
            run_daily_scripts(stopping)
            wait = seconds_until_daily_run()
            print(f"[dnevno] Naslednji zagon čez {wait / 3600:.1f} h.", flush=True)
            if stopping.wait(wait):
                break
    except KeyboardInterrupt:
        print("Ustavljanje dnevnih skript ...")


if __name__ == "__main__":
    main()
