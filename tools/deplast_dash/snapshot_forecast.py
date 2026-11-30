"""Posnetek trenutnega plana Deplast (samo branje): vsi forecast_* ključi za naslednje DNI dni
-> tools/deplast_dash/snapshots/<YYYYMMDD_HHMM>.json + .csv. Plan se v TB vsako uro prepiše, posnetek ostane.
Primerjava z dejanskim: compare_export.py."""
import csv, datetime as dt, json, os, time
from deplast_db import connect, slots, Q, DAY, label

DNI = 4
KEYS = ["forecast_grid[kW]", "forecast_battery[kW]", "forecast_consumption[kW]", "forecast_consumption_lower[kW]",
        "forecast_consumption_upper[kW]", "forecast_solar[kW]", "forecasted_soc[%]", "schedule_auto"]
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "snapshots")

if __name__ == "__main__":
    now = int(time.time() * 1000)
    conn = connect()
    try:
        with conn.cursor() as cur:
            data = slots(cur, KEYS, now // Q * Q, now + DNI * DAY)
    finally:
        conn.close()
    os.makedirs(OUT, exist_ok=True)
    name = dt.datetime.now().strftime("%Y%m%d_%H%M")
    json.dump({"taken": now, "data": data}, open(os.path.join(OUT, name + ".json"), "w"))
    times = sorted({s for m in data.values() for s in m})
    with open(os.path.join(OUT, name + ".csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["cas"] + KEYS)
        for s in times:
            w.writerow([label(s)] + ["" if data.get(k, {}).get(s) is None else round(data[k][s], 2) for k in KEYS])
    for k in KEYS:
        m = data.get(k, {})
        print("%-34s %s" % (k, "%s – %s (%d)" % (label(min(m)), label(max(m)), len(m)) if m else "ni podatkov"))
    print("posnetek:", os.path.join(OUT, name + ".json"))
