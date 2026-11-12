# Pregled naprave Marsigroup (samo branje): urna povprečja moči omrežja/baterije/sonca in SOC.
# Pretekle ure = meritve (ts_kv), prihodnje ure = napoved, ki jo je v TB zapisal izračun urnika.
#
# Uporaba (argumenti v poljubnem vrstnem redu):
#   python tools/marsistatus.py                    -> danes, samo omrežje
#   python tools/marsistatus.py vse                -> danes, omrežje + baterija + sonce + SOC
#   python tools/marsistatus.py napoved            -> od zdaj do konca dneva (napoved), vse stolpce
#   python tools/marsistatus.py jutri              -> obdobje: vceraj | danes | jutri | zdaj | YYYY-MM-DD
#   python tools/marsistatus.py vse zdaj-jutri     -> obdobje od-do (npr. danes-jutri, zdaj-jutri)
import os
import sys
import time
import datetime as dt

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config

DEVICE = "Marsigroup"
STATUS_TOPIC = "controllers/IQFleks/Entsoe/energy_prices/no_params/res/status"
WATCHDOG_WAIT_S = 12

# stolpec -> (ključ meritve, ključ napovedi, predznak napovedi)
# P_HEE_kW: − polnjenje, + praznjenje; forecast_battery: + polnjenje -> obrnemo predznak
COLUMNS = {
    "omr.": ("P_prag_kW", "forecast_grid[kW]", 1),
    "bat.": ("P_HEE_kW", "forecast_battery[kW]", -1),
    "sonce": ("P_SE_kW", "forecast_solar[kW]", 1),
    "SOC": ("HEE_SOC", "forecasted_soc[%]", 1),
}


def parse_day(word, now):
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    word = word.lower()
    if word == "vceraj":
        return today - dt.timedelta(days=1)
    if word == "danes":
        return today
    if word == "jutri":
        return today + dt.timedelta(days=1)
    if word == "zdaj":
        return now.replace(minute=0, second=0, microsecond=0)
    return dt.datetime.strptime(word, "%Y-%m-%d")


def parse_args(args, now):
    full = "vse" in args or "napoved" in args
    forecast = "napoved" in args
    rng = [a for a in args if a not in ("vse", "napoved")]
    if rng:
        parts = rng[0].split("-", 1) if not rng[0][:4].isdigit() else [rng[0]]
        if len(rng[0]) > 10 and rng[0][:4].isdigit():  # YYYY-MM-DD-YYYY-MM-DD
            parts = [rng[0][:10], rng[0][11:]]
        start = parse_day(parts[0], now)
        end_day = parse_day(parts[-1], now).replace(hour=0)
    else:
        this_hour = now.replace(minute=0, second=0, microsecond=0)
        if not forecast:  # brez obdobja: danes od polnoči do trenutne ure (samo meritve)
            return full, parse_day("danes", now), this_hour + dt.timedelta(hours=1)
        start = this_hour
        end_day = parse_day("danes", now)
    end = end_day + dt.timedelta(days=1)
    return full, start, end


def hourly(cur, dev, key, start, end, last=False):
    cur.execute(
        """select t.ts, coalesce(t.dbl_v, t.long_v) from ts_kv t
           join key_dictionary k on k.key_id = t.key
           where t.entity_id = %s and k.key = %s and t.ts >= %s and t.ts < %s order by t.ts""",
        (dev, key, config.to_ms(start), config.to_ms(end)))
    out = {}
    for ts, v in cur.fetchall():
        if v is not None:
            h = dt.datetime.fromtimestamp(ts / 1000).replace(minute=0, second=0, microsecond=0)
            out.setdefault(h, []).append(v)
    return {h: (v[-1] if last else sum(v) / len(v)) for h, v in out.items()}


def latest_soc(cur, dev):
    cur.execute(
        """select coalesce(l.dbl_v, l.long_v) from ts_kv_latest l
           join key_dictionary k on k.key_id = l.key where l.entity_id = %s and k.key = 'HEE_SOC'""", (dev,))
    row = cur.fetchone()
    return row[0] if row else None


def watchdog_alive():
    import paho.mqtt.client as mqtt
    got = []
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    if os.getenv("USER_MQTT"):
        c.username_pw_set(os.getenv("USER_MQTT"), os.getenv("PASSWORD_MQTT"))
    c.on_message = lambda cl, ud, m: got.append(b"watchdog" in m.payload)
    try:
        c.connect(config.MQTT_HOST, config.MQTT_PORT)
        c.subscribe(STATUS_TOPIC)
        c.loop_start()
        t0 = time.time()
        while not any(got) and time.time() - t0 < WATCHDOG_WAIT_S:
            time.sleep(0.2)
        c.loop_stop()
    except OSError:
        return False
    return any(got)


def main():
    now = dt.datetime.now()
    full, start, end = parse_args(sys.argv[1:], now)
    this_hour = now.replace(minute=0, second=0, microsecond=0)

    conn = config.db_connect(readonly=True)
    cur = conn.cursor()
    dev = config.fetch_device_id(DEVICE)

    cols = list(COLUMNS) if full else ["omr.", "SOC"]
    data = {}
    for col in cols:
        meas_key, fc_key, sign = COLUMNS[col]
        is_soc = col == "SOC"
        meas = hourly(cur, dev, meas_key, start, min(end, this_hour + dt.timedelta(hours=1)), last=is_soc)
        fc = hourly(cur, dev, fc_key, max(start, this_hour + dt.timedelta(hours=1)), end, last=is_soc)
        data[col] = {**meas, **{h: sign * v for h, v in fc.items()}}

    soc = latest_soc(cur, dev)
    wd = "watchdog teče" if watchdog_alive() else "watchdog NE teče"
    print(f"SOC {soc:.0f} % · {wd}" if soc is not None else f"SOC ? · {wd}")

    hours = []
    h = start
    while h < end:
        hours.append(h)
        h += dt.timedelta(hours=1)
    multi_day = (end - start) > dt.timedelta(days=1) or start.date() != now.date()

    if full:
        print("ura    " + "".join(f"{c:>6}" for c in cols))
    last_day = None
    for h in hours:
        if all(h not in data[c] for c in cols):
            continue
        if multi_day and h.date() != last_day:
            print(h.strftime("-- %d.%m.%Y"))
            last_day = h.date()
        if h == this_hour:
            note = "  (še teče)"
        elif h > this_hour:
            note = "  (napoved)"
        else:
            note = ""
        vals = [data[c].get(h) for c in cols]
        txt = ["-" if v is None else f"{round(v) + 0:d}" for v in vals]
        if full:
            print(h.strftime("%H:%M") + "  " + "".join(f"{t:>6}" for t in txt) + note)
        else:
            print(h.strftime("%H:%M") + f"  {txt[0]:>4} kW  {txt[1]:>3} %" + note)


if __name__ == "__main__":
    main()
