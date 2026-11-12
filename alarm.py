"""alarm.py – opazuje naprave z "alarm" v devices.json (Marsigroup, Deplast) in javi, ko gre kaj narobe
(samo bere, krmilniku nič ne pošilja).

Posluša MQTT (setpoint za vsako napravo in watchdog no_mqtt_server) in vsako minuto bere meritve iz baze.
Alarmi (meje v devices.json <naprava> "alarm"; meja, nastavljena na null, alarm izklopi):
1) BHEE ne pošlje setpointa več kot setpoint_timeout_min (5) minut
2) watchdog (no_params/res/status) manjka več kot watchdog_timeout_min (1) minuto
3) odjem iz omrežja (P_prag_kW) nad grid_limit_kw (185) več kot grid_minutes (3) minute
4) podnevi (6–15h) baterija polni iz omrežja (P_HEE_kW < −charge_kw (5)) več kot charge_minutes (3) minute
5) SOC ≤ min_soc_pct (5 %) pred empty_before (14:00) na delavnik
6) setpoint None ali "success": false
7) oddaja na pragu (P_prag_kW < −export_limit_kw, npr. 175) več kot grid_minutes minute (samo, če je nastavljeno)
Isti alarm se ne ponovi prej kot čez repeat_min (30) minut. Ko se stanje popravi, pride »spet OK«.

Obvestilo: notify() – zaenkrat samo izpis (kanal "log"); "ntfy" ali "twilio" se doda, ko izbereš kanal.
Zagon (iz mape Weintek):  py .\\alarm.py
"""
import json
import os
import time

import paho.mqtt.client as mqtt
import pandas as pd

from config import MQTT_HOST, MQTT_PORT, db_connect, device_settings, fetch_device_id

from config import load_devices

TOPIC_SETPOINT = "controllers/IQFleks/Entsoe/energy_prices/no_params/res/{}"
TOPIC_STATUS = "controllers/IQFleks/Entsoe/energy_prices/no_params/res/status"
TZ = "Europe/Ljubljana"
CHECK_SECONDS = 60
URGENT = {"setpoint", "watchdog", "grid", "export"}  # BHEE/watchdog ne teče, odjem nad mejo → zvoni
DEFAULTS = {"setpoint_timeout_min": 5, "watchdog_timeout_min": 1, "grid_limit_kw": 185, "grid_minutes": 3,
            "charge_kw": 5, "charge_minutes": 3, "day_from": 6, "day_to": 15, "min_soc_pct": 5,
            "empty_before": "14:00", "repeat_min": 30, "channel": "log", "export_limit_kw": None,
            "grid_key": "P_prag_kW", "battery_key": "P_HEE_kW", "soc_key": "HEE_SOC"}


def alarm_devices():
    """Naprave z nastavitvijo "alarm" v devices.json (bere se vsakič)."""
    return [name for name, s in load_devices().items() if s.get("alarm")]


def settings(device):
    """Meje iz devices.json (bere se vsakič, sprememba brez ponovnega zagona)."""
    return {**DEFAULTS, **(device_settings(device).get("alarm") or {})}


def check(now, s, last_setpoint, last_watchdog, payload, grid, battery, soc, workday):
    """Čista funkcija: vrne {ime_alarma: besedilo} za vse alarme, ki zdaj veljajo.

    now: lokalni pd.Timestamp; last_*: čas zadnjega sporočila (ali None); payload: zadnji setpoint (dict);
    grid/battery: seznam (minutnih) vrednosti za zadnjih nekaj minut, najnovejša zadnja; soc: % ali None.
    """
    alarms = {}
    if last_setpoint is None or now - last_setpoint > pd.Timedelta(minutes=s["setpoint_timeout_min"]):
        alarms["setpoint"] = f"BHEE ne pošilja setpointa več kot {s['setpoint_timeout_min']} min."
    if last_watchdog is None or now - last_watchdog > pd.Timedelta(minutes=s["watchdog_timeout_min"]):
        alarms["watchdog"] = f"Watchdog no_mqtt_server manjka več kot {s['watchdog_timeout_min']} min."
    if payload is not None and (not payload.get("success") or payload.get("power_setpoint[kW]") is None):
        alarms["payload"] = f"Neveljaven setpoint: {payload}"
    recent = grid[-s["grid_minutes"]:]
    if s["grid_limit_kw"] is not None and len(recent) >= s["grid_minutes"] and min(recent) > s["grid_limit_kw"]:
        alarms["grid"] = f"Odjem iz omrežja {recent[-1]:.0f} kW > {s['grid_limit_kw']} kW že {s['grid_minutes']} min."
    limit = s.get("export_limit_kw")
    if limit is not None and len(recent) >= s["grid_minutes"] and max(recent) < -limit:
        alarms["export"] = f"Oddaja v omrežje {-recent[-1]:.0f} kW > {limit} kW že {s['grid_minutes']} min."
    charging = battery[-s["charge_minutes"]:]
    if (s["charge_kw"] is not None and s["day_from"] <= now.hour < s["day_to"]
            and len(charging) >= s["charge_minutes"] and max(charging) < -s["charge_kw"]):
        alarms["charge"] = f"Podnevi baterija polni iz omrežja ({-charging[-1]:.0f} kW) že {s['charge_minutes']} min."
    hour, minute = map(int, (s["empty_before"] or "00:00").split(":"))
    if (s["empty_before"] and workday and soc is not None and soc <= s["min_soc_pct"]
            and s["day_from"] <= now.hour and (now.hour, now.minute) < (hour, minute)):
        alarms["empty"] = f"Baterija je prazna (SOC {soc:.0f} %) že ob {now:%H:%M}."
    return alarms


class Notifier:
    """Pošlje vsak alarm enkrat, ponovno šele čez repeat_min; ob popravku pošlje »spet OK«."""

    def __init__(self, send, label="Marsi"):
        self.send = send
        self.label = label  # predpona v obvestilu (Marsi, Deplast)
        self.active = {}  # ime → čas zadnjega obvestila

    def update(self, now, alarms, repeat_min):
        for name, text in alarms.items():
            last = self.active.get(name)
            if last is None or now - last >= pd.Timedelta(minutes=repeat_min):
                self.send(f"{self.label} ALARM: {text}", "urgent" if name in URGENT else "high")
                self.active[name] = now
        for name in [n for n in self.active if n not in alarms]:
            self.send(f"{self.label} OK: {name} je spet v redu.", "default")
            del self.active[name]


def notify(text, channel="log", priority="default"):
    """Obvestilo: vedno izpis; pri kanalu "ntfy" še push na telefon (aplikacija ntfy, tema NTFY_TOPIC iz .env).
    priority: "urgent" (zvoni tudi v »ne moti«), "high" ali "default" (npr. »spet OK«)."""
    print(f"{pd.Timestamp.now(tz=TZ):%d.%m. %H:%M:%S} [{channel}] {text}", flush=True)
    if channel != "ntfy":
        return
    topic = os.getenv("NTFY_TOPIC")
    if not topic:
        print("NTFY_TOPIC manjka v .env, push ni poslan.", flush=True)
        return
    import requests
    try:
        requests.post(f"https://ntfy.sh/{topic}", data=text.encode("utf-8"), timeout=10, headers={
            "Title": ("Alarm: " + text.split(" ", 1)[0]) if priority != "default" else text.split(" ", 1)[0],
            "Priority": priority,
            "Tags": "rotating_light" if priority != "default" else "white_check_mark"})
    except Exception as exc:
        print(f"Push ni uspel: {type(exc).__name__}: {exc}", flush=True)


def minute_values(device_id, key, minutes):
    """Minutna povprečja ključa za zadnjih nekaj minut (najstarejše prvo)."""
    end_ms = int(time.time() * 1000)
    conn = db_connect(readonly=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                'SELECT floor(t.ts / 60000), avg(coalesce(t.dbl_v, t.long_v)) FROM ts_kv t '
                'JOIN key_dictionary kd ON kd.key_id = t."key" '
                'WHERE t.entity_id = %s AND kd.key = %s AND t.ts >= %s GROUP BY 1 ORDER BY 1',
                (device_id, key, end_ms - minutes * 60000))
            return [float(v) for _, v in cur.fetchall() if v is not None]
    finally:
        conn.close()


def label(device):
    """Predpona obvestil: Marsigroup → "Marsi" (kot doslej), sicer ime naprave."""
    return "Marsi" if device == "Marsigroup" else device


def check_device(device, device_id, now, s, state, last_watchdog, started):
    """Prebere meritve ene naprave in vrne veljavne alarme."""
    minutes = max(s["grid_minutes"], s["charge_minutes"] or 0) + 1
    grid = minute_values(device_id, s["grid_key"], minutes)
    battery = minute_values(device_id, s["battery_key"], minutes)
    soc_values = minute_values(device_id, s["soc_key"], 5)
    from client import is_slovenian_holiday
    workday = now.weekday() < 5 and not is_slovenian_holiday(now.date())
    # Ob zagonu počakamo, da prvo sporočilo sploh lahko pride.
    last_setpoint = state["setpoint"] or (started if now - started < pd.Timedelta(minutes=15) else None)
    alarms = check(now, s, last_setpoint, last_watchdog, state["payload"], grid, battery,
                   soc_values[-1] if soc_values else None, workday)
    if not grid and not soc_values:
        alarms["data"] = f"Iz baze ni meritev ({s['grid_key']}, {s['soc_key']})."
    return alarms


def main():
    devices = alarm_devices()
    states = {device: {"setpoint": None, "payload": None} for device in devices}
    watchdog = {"last": None}
    topics = {TOPIC_SETPOINT.format(device): device for device in devices}

    def on_message(client, userdata, message):
        now = pd.Timestamp.now(tz=TZ)
        if message.topic == TOPIC_STATUS:
            watchdog["last"] = now
            return
        state = states.get(topics.get(message.topic))
        if state is None:
            return
        state["setpoint"] = now
        try:
            state["payload"] = json.loads(message.payload.decode())
        except ValueError:
            state["payload"] = {"success": False, "raw": message.payload[:200]}

    def on_connect(c, u, f, rc, p=None):
        c.subscribe(TOPIC_STATUS)
        for topic in topics:
            c.subscribe(topic)

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    client.username_pw_set(os.getenv("USER_MQTT"), os.getenv("PASSWORD_MQTT"))
    client.on_message = on_message
    client.on_connect = on_connect
    client.connect(MQTT_HOST, MQTT_PORT, 60)
    client.loop_start()
    # meritve so lahko na drugi napravi (devices.json "measure_db_name")
    device_ids = {device: fetch_device_id(device_settings(device).get("measure_db_name") or device) for device in devices}
    started = pd.Timestamp.now(tz=TZ)
    notifiers = {device: Notifier(lambda text, priority, d=device: notify(text, settings(d)["channel"], priority),
                                  label(device)) for device in devices}
    for device in devices:
        notify(f"alarm.py zagnan ({device}).", settings(device)["channel"])
    try:
        while True:
            time.sleep(CHECK_SECONDS)
            now = pd.Timestamp.now(tz=TZ)
            last_watchdog = watchdog["last"] or (started if now - started < pd.Timedelta(minutes=1) else None)
            for device in devices:
                try:
                    s = settings(device)
                    alarms = check_device(device, device_ids[device], now, s, states[device], last_watchdog, started)
                    notifiers[device].update(now, alarms, s["repeat_min"])
                except Exception as exc:
                    notify(f"Napaka v alarm.py ({device}): {type(exc).__name__}: {exc}", "log")
    except KeyboardInterrupt:
        print("Ustavljanje alarm.py ...")
    finally:
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    import sys
    if "--test" in sys.argv:  # en testni push: py .larm.py --test
        for device in alarm_devices():
            notify(f"{label(device)} alarm: testno sporočilo (vse v redu).", settings(device)["channel"], "high")
    else:
        main()
