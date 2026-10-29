"""BHEE_simon_MQTT – vsakih 15 min pošlje aktualno vrednost urnika (stolpca auto, auto_operation) na MQTT.

Ločen program: ne računa urnika in ne deli logike z no_mqtt_server.py.
Iz config.py vzame samo nastavitve povezave (baza, MQTT host/port, .env) in devices.json.
"""
import json
import math
import os
import time

import paho.mqtt.client as mqtt

from config import MQTT_HOST, MQTT_PORT, db_connect, device_settings

DEVICE_NAME = "Marsigroup"
TOPIC = f"controllers/IQFleks/Entsoe/energy_prices/no_params/res/{DEVICE_NAME}"
SLOT_MS = 15 * 60 * 1000  # 15-minutni interval
SEND_DELAY_SECONDS = 5  # pošlji nekaj sekund po začetku intervala
DEFAULT_POWER_KEY = "available_charge_power[kW]"

MQTT_USER = os.getenv("USER_MQTT")
MQTT_PASS = os.getenv("PASSWORD_MQTT")


def current_slot_ms():
    """Začetek trenutnega 15-min intervala v Unix ms (zamik Ljubljane je cela ura, zato velja tudi lokalno)."""
    return int(time.time() * 1000) // SLOT_MS * SLOT_MS


def power_keys():
    """Ključi moči iz devices.json (seznam = najmanjša vrednost), kot pri urni osvežitvi."""
    key = device_settings(DEVICE_NAME).get("keys", {}).get("power", DEFAULT_POWER_KEY)
    return [key] if isinstance(key, str) else list(key)


def read_current(slot_ms):
    """(auto, auto_operation, moč kW) za trenutni interval; None, če vrednosti auto v bazi ni."""
    keys = power_keys()
    conn = db_connect(readonly=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                'SELECT s.auto, s.auto_operation FROM device_energy_schedule s '
                'JOIN device d ON d.id = s.device_id '
                'WHERE d.name = %s AND s."timestamp" = %s',
                (DEVICE_NAME, slot_ms),
            )
            row = cur.fetchone()
            if row is None or row[0] is None:
                return None
            cur.execute(
                'SELECT DISTINCT ON (kd.key) kd.key, tkl.long_v, tkl.dbl_v '
                'FROM ts_kv_latest tkl JOIN key_dictionary kd ON kd.key_id = tkl."key" '
                'JOIN device d ON d.id = tkl.entity_id '
                'WHERE d.name = %s AND kd.key = ANY(%s) '
                'ORDER BY kd.key, tkl.ts DESC',
                (DEVICE_NAME, keys),
            )
            values = {key: long_v if long_v is not None else dbl_v for key, long_v, dbl_v in cur.fetchall()}
    finally:
        conn.close()
    powers = [values.get(key) for key in keys]
    if any(p is None or not math.isfinite(p) or p <= 0 for p in powers):
        raise ValueError(f"Neveljavna moč {dict(zip(keys, powers))}.")
    return float(row[0]), row[1], float(min(powers))


def build_payload():
    slot_ms = current_slot_ms()
    failed = {"success": False, "unique_id": DEVICE_NAME, "timestamp": slot_ms,
              "power_setpoint[kW]": None, "operation": None}
    try:
        current = read_current(slot_ms)
    except Exception as exc:
        return {**failed, "message": f"{type(exc).__name__}: {exc}"}
    if current is None:
        return {**failed, "message": "Za trenutni interval ni vrednosti auto v bazi."}
    value, operation, power = current
    power_setpoint = round(value * power, 3) or 0.0  # enako kot v client.format_schedule_point
    return {"success": True, "unique_id": DEVICE_NAME, "timestamp": slot_ms,
            "power_setpoint[kW]": power_setpoint, "operation": operation}


def publish(client):
    payload = build_payload()
    info = client.publish(TOPIC, json.dumps(payload, ensure_ascii=False), retain=False)
    if info.rc != mqtt.MQTT_ERR_SUCCESS:
        print("NAPAKA pri objavi:", mqtt.error_string(info.rc))
    else:
        print("Poslano:", payload)


def seconds_to_next_slot():
    now_ms = int(time.time() * 1000)
    return (SLOT_MS - now_ms % SLOT_MS) / 1000 + SEND_DELAY_SECONDS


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
