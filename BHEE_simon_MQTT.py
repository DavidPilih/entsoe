"""BHEE_simon_MQTT – vsakih 15 min pošlje aktualni urnik (auto_operation, grid_setpoint_kw) na MQTT.

Ločen program: ne računa urnika in ne deli logike z no_mqtt_server.py.
Iz config.py vzame samo nastavitve povezave (baza, MQTT host/port, .env).
"""
import json
import os
import time

import paho.mqtt.client as mqtt

from config import MQTT_HOST, MQTT_PORT, db_connect, device_settings

DEVICE_NAME = "Marsigroup"
TOPIC = f"controllers/IQFleks/Entsoe/energy_prices/no_params/res/{DEVICE_NAME}"
SLOT_MS = 15 * 60 * 1000  # 15-minutni interval
SEND_DELAY_SECONDS = 5  # pošlji nekaj sekund po začetku intervala
MIN_SOC_PERCENT = 5.  # enako kot min_soc v client.parse_request

MQTT_USER = os.getenv("USER_MQTT")
MQTT_PASS = os.getenv("PASSWORD_MQTT")


def current_slot_ms():
    """Začetek trenutnega 15-min intervala v Unix ms (zamik Ljubljane je cela ura, zato velja tudi lokalno)."""
    return int(time.time() * 1000) // SLOT_MS * SLOT_MS


def read_current(slot_ms):
    """(auto_operation, grid_setpoint_kw) za trenutni interval; None, če vrstice ni."""
    conn = db_connect(readonly=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                'SELECT s.auto_operation, s.grid_setpoint_kw FROM device_energy_schedule s '
                'JOIN device d ON d.id = s.device_id '
                'WHERE d.name = %s AND s."timestamp" = %s AND s.auto_operation IS NOT NULL',
                (DEVICE_NAME, slot_ms),
            )
            row = cur.fetchone()
    finally:
        conn.close()
    return None if row is None else (row[0], None if row[1] is None else float(row[1]))


def read_soc(key):
    """Dejanski SOC [%] iz ts_kv_latest; None, če ga ni."""
    conn = db_connect(readonly=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                'SELECT coalesce(t.dbl_v, t.long_v) FROM ts_kv_latest t '
                'JOIN key_dictionary kd ON kd.key_id = t."key" JOIN device d ON d.id = t.entity_id '
                'WHERE d.name = %s AND kd.key = %s', (DEVICE_NAME, key))
            row = cur.fetchone()
    finally:
        conn.close()
    return None if row is None or row[0] is None else float(row[0])


def read_net_load(load_key, solar_key, minutes=15):
    """Izmerjeni neto odjem [kW] = poraba − sonce, povprečje zadnjih minut; None, če meritev ni."""
    end_ms = int(time.time() * 1000)
    conn = db_connect(readonly=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                'SELECT kd.key, avg(coalesce(t.dbl_v, t.long_v)) FROM ts_kv t '
                'JOIN key_dictionary kd ON kd.key_id = t."key" JOIN device d ON d.id = t.entity_id '
                'WHERE d.name = %s AND kd.key = ANY(%s) AND t.ts >= %s AND t.ts < %s GROUP BY kd.key',
                (DEVICE_NAME, [load_key, solar_key], end_ms - minutes * 60 * 1000, end_ms))
            values = {key: float(value) for key, value in cur.fetchall() if value is not None}
    finally:
        conn.close()
    if load_key not in values:
        return None
    return values[load_key] - values.get(solar_key, 0.)


def hours_until(now, hhmm):
    """Ure od now (lokalni pd.Timestamp) do naslednjega časa hh:mm (danes ali jutri)."""
    import pandas as pd
    hour, minute = map(int, hhmm.split(":"))
    target = now.normalize() + pd.Timedelta(hours=hour, minutes=minute)
    if target <= now:
        target += pd.Timedelta(days=1)
    return (target - now).total_seconds() / 3600


def realtime_command(now, soc_pct, capacity_kwh, net_kw, fixed, power_kw, workday):
    """Krmiljenje v realnem času, samo iz meritev (brez napovedi porabe in sonca). Čista funkcija.

    now: lokalni pd.Timestamp; soc_pct: dejanski SOC [%]; net_kw: izmerjena poraba − sonce zadnjih minut.
    - delavnik high_from–discharge_until: baterija daje P = (SOC − min) × kapaciteta / čas do discharge_until,
      setpoint = neto − P (0..grid_limit), self_consumption. Prazna → self_consumption 0.
    - noč charge_from–charge_until (če je noč dovoljena): baterija polni P = manjkajoča energija / čas do
      charge_until, setpoint = neto + P (≤ grid_limit), charging. Polna → None (velja urnik iz baze).
    - sicer None (velja urnik iz baze).
    """
    rt = fixed.get("realtime") or {}
    if not rt.get("enabled") or soc_pct is None or capacity_kwh is None or net_kw is None:
        return None
    min_soc = fixed.get("min_soc_pct", MIN_SOC_PERCENT)
    grid_limit = float(fixed.get("charge_grid_limit_kw", 185))
    minutes = now.hour * 60 + now.minute
    to_min = lambda hhmm: int(hhmm.split(":")[0]) * 60 + int(hhmm.split(":")[1])
    discharge_until = rt.get("discharge_until", "14:45")
    # Od late_from (npr. 13:00) je cilj praznjenja late_discharge_until (npr. 15:15), praznjenje teče do takrat.
    if rt.get("late_from") and rt.get("late_discharge_until") and minutes >= to_min(rt["late_from"]):
        discharge_until = rt["late_discharge_until"]
    if workday and fixed["high_from"] * 60 <= minutes < to_min(discharge_until):
        if soc_pct <= min_soc:
            return "self_consumption", 0.0
        energy = (soc_pct - min_soc) / 100 * capacity_kwh
        battery = min(power_kw, energy / max(hours_until(now, discharge_until), 1 / 30))
        return "self_consumption", round(min(grid_limit, max(0., net_kw - battery)), 1)
    charge_until = rt.get("charge_until", "05:00")
    night = minutes >= fixed["charge_from"] * 60 or minutes < to_min(charge_until)
    if night:
        from algo_marsi import charge_night_allowed
        if not charge_night_allowed(now.tz_localize(None), fixed):
            return None
        missing = (100 - soc_pct) / 100 * capacity_kwh
        if missing < 1:
            return None
        battery = min(power_kw * fixed.get("charge_power_frac", 1.),
                      missing / max(hours_until(now, charge_until), 1 / 30))
        return "charging", round(min(grid_limit, max(0., net_kw) + battery), 1)
    return None


def read_latest(key):
    """Zadnja vrednost ključa za napravo iz ts_kv_latest; None, če je ni."""
    return read_soc(key)


def realtime(settings, fixed):
    """Prebere meritve in vrne realtime_command (ali None)."""
    import pandas as pd
    from client import is_slovenian_holiday
    rt = fixed.get("realtime") or {}
    if not rt.get("enabled"):
        return None
    now = pd.Timestamp.now(tz="Europe/Ljubljana")
    keys = settings.get("keys", {})
    soc = read_soc(keys.get("soc", "SOC[%]"))
    capacity = settings.get("capacity_kwh") or read_latest(keys.get("capacity", "total_capacity[kWh]"))
    net = read_net_load(fixed.get("measured_load_key", "P_objekt_kW"),
                        settings.get("solar", {}).get("actual_power", "P_SE_kW"),
                        minutes=rt.get("avg_minutes", rt.get("interval_min", 2)))  # povprečje = mirnejši setpoint
    workday = now.weekday() < 5 and not is_slovenian_holiday(now.date())
    return realtime_command(now, soc, capacity, net, fixed, float(settings.get("power_kw", 200)), workday)


def active_override(fixed, now_ms=None):
    """Ročna prednost iz devices.json fixed_marsi "override": {"until": "YYYY-MM-DD HH:MM",
    "operation": ..., "setpoint": ...}. Velja do "until" (lokalni čas); potem se ignorira. None, če ne velja."""
    override = fixed.get("override")
    if not override:
        return None
    import pandas as pd
    until_ms = int(pd.Timestamp(override["until"], tz="Europe/Ljubljana").timestamp() * 1000)
    if (now_ms if now_ms is not None else int(time.time() * 1000)) >= until_ms:
        return None
    setpoint = override.get("setpoint")
    return override.get("operation", "self_consumption"), None if setpoint is None else float(setpoint)


def apply_guards(operation, setpoint, fixed, soc=None, net_load=None):
    """Varovalke (vsaka velja samo, če je v devices.json fixed_marsi vklopljena). Čista funkcija.

    - empty_zero_setpoint: dejanski SOC ≤ 5 % in ne polni → self_consumption 0 (BMS ne prazni).
    - idle_setpoint_kw: idle brez setpointa (None) → idle s tem številom (krmilnik ob None obdrži zadnjo vrednost).
    - cap_self_consumption_to_load: setpoint pri self_consumption ni nikoli višji od izmerjenega neto odjema
      (poraba − sonce), sicer bi baterija podnevi polnila iz omrežja (npr. obrat ne dela: plan 52 kW, poraba 5 kW).
      Enako pri idle z delno polno baterijo (setpoint pod idle_setpoint_kw): setpoint = izmerjeni neto odjem,
      da baterija miruje. Polnjenje (charging) in idle polne baterije ostaneta.
    """
    if fixed.get("empty_zero_setpoint") and operation != "charging" and soc is not None and soc <= MIN_SOC_PERCENT:
        return "self_consumption", 0.0
    idle_setpoint = fixed.get("idle_setpoint_kw")
    if operation == "idle" and setpoint is None and idle_setpoint is not None:
        return "idle", float(idle_setpoint)
    if fixed.get("cap_self_consumption_to_load") and net_load is not None and setpoint is not None:
        net = max(net_load, 0.)
        if operation == "self_consumption":
            return operation, round(min(setpoint, net), 3)
        if operation == "idle" and idle_setpoint is not None and setpoint < float(idle_setpoint):
            return operation, round(net, 3)
    return operation, setpoint


def guard(operation, setpoint):
    """Prebere SOC in izmerjeni neto odjem (samo, če ju vklopljene varovalke rabijo) in uporabi apply_guards."""
    settings = device_settings(DEVICE_NAME)
    fixed = settings.get("fixed_marsi", {})
    override = active_override(fixed)
    if override is not None:
        return override  # ročna prednost (npr. ves dan setpoint 0)
    soc = net_load = None
    if fixed.get("empty_zero_setpoint") and operation != "charging":
        soc = read_soc(settings.get("keys", {}).get("soc", "SOC[%]"))
    if fixed.get("cap_self_consumption_to_load") and operation in ("self_consumption", "idle"):
        net_load = read_net_load(fixed.get("measured_load_key", "P_objekt_kW"),
                                 settings.get("solar", {}).get("actual_power", "P_SE_kW"))
    return apply_guards(operation, setpoint, fixed, soc, net_load)


def build_payload():
    """power_setpoint[kW] = moč na števcu omrežje–objekt (+ odjem, − oddaja, None pri idle)."""
    slot_ms = current_slot_ms()
    try:
        override = active_override(device_settings(DEVICE_NAME).get("fixed_marsi", {}))
    except Exception as exc:
        override = None
        print(f"Ročne prednosti ni bilo mogoče prebrati ({type(exc).__name__}: {exc}).")
    if override is not None:
        # Ročna prednost iz devices.json: baze sploh ne beremo, pošljemo samo to.
        operation, setpoint = override
        return {"success": True, "unique_id": DEVICE_NAME, "timestamp": slot_ms,
                "power_setpoint[kW]": setpoint, "operation": operation}
    try:
        settings = device_settings(DEVICE_NAME)
        command = realtime(settings, settings.get("fixed_marsi", {}))
    except Exception as exc:
        command = None
        print(f"Krmiljenje v realnem času ni uspelo ({type(exc).__name__}: {exc}); pošiljam urnik iz baze.")
    if command is not None:
        operation, setpoint = command
        return {"success": True, "unique_id": DEVICE_NAME, "timestamp": slot_ms,
                "power_setpoint[kW]": setpoint, "operation": operation}
    failed = {"success": False, "unique_id": DEVICE_NAME, "timestamp": slot_ms,
              "power_setpoint[kW]": None, "operation": None}
    try:
        current = read_current(slot_ms)
    except Exception as exc:
        return {**failed, "message": f"{type(exc).__name__}: {exc}"}
    if current is None:
        return {**failed, "message": "Za trenutni interval ni urnika v bazi."}
    operation, setpoint = current
    try:
        operation, setpoint = guard(operation, setpoint)
    except Exception as exc:
        print(f"Varovalka ni uspela ({type(exc).__name__}: {exc}); pošiljam urnik iz baze.")
    return {"success": True, "unique_id": DEVICE_NAME, "timestamp": slot_ms,
            "power_setpoint[kW]": setpoint, "operation": operation}


def publish(client):
    payload = build_payload()
    info = client.publish(TOPIC, json.dumps(payload, ensure_ascii=False), retain=False)
    if info.rc != mqtt.MQTT_ERR_SUCCESS:
        print("NAPAKA pri objavi:", mqtt.error_string(info.rc))
    else:
        print("Poslano:", payload)


def seconds_to_next_slot():
    """Do naslednjega pošiljanja: vsakih realtime.interval_min minut (če je vklopljeno), sicer 15 min."""
    try:
        rt = device_settings(DEVICE_NAME).get("fixed_marsi", {}).get("realtime") or {}
        step_ms = int(rt.get("interval_min", 2)) * 60 * 1000 if rt.get("enabled") else SLOT_MS
    except Exception:
        step_ms = SLOT_MS
    now_ms = int(time.time() * 1000)
    return (step_ms - now_ms % step_ms) / 1000 + SEND_DELAY_SECONDS


def main():
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    client.username_pw_set(MQTT_USER, MQTT_PASS)
    client.connect(MQTT_HOST, MQTT_PORT, 60)
    client.loop_start()  # paho se ob izpadu sam ponovno poveže
    try:
        publish(client)  # takoj ob zagonu, nato na vsakih 15 min
        while True:
            time.sleep(seconds_to_next_slot())
            publish(client)
    except KeyboardInterrupt:
        print("Ustavljanje BHEE_simon_MQTT...")
    finally:
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()
