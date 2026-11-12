import json
import os
import sys
from pathlib import Path

from concurrent.futures import ThreadPoolExecutor

import paho.mqtt.client as mqtt
import psycopg2
from psycopg2.extras import execute_values
from dotenv import load_dotenv

from ai_api import main as ai_main

load_dotenv()

sys.path.append(str(Path(__file__).resolve().parent.parent))  # mapa Weintek
from no_mqtt_server import publish_manual_schedule, report_manual_status

BROKER_HOST = "10.188.20.3"
BROKER_PORT = 1884
USERNAME = "iqfleks_mqtt"
PASSWORD = "iqfleks_pass"

TOPIC = "controllers/IQFleks/Entsoe/david/tb/api/+/+/req"

db_username = os.getenv("USER_DB")
db_password = os.getenv("PASSWORD_DB")

if not db_username or not db_password:
    sys.exit(
        "NAPAKA: manjkata USER_DB in/ali PASSWORD_DB.\n"
        "Preveri, da obstaja .env datoteka v isti mapi kot ta skript z vsebino:\n"
        "  USER_DB=ime_uporabnika\n"
        "  PASSWORD_DB=geslo"
    )

DB_CONFIG = {
    "host": "10.188.20.3",
    "port": 5432,
    "dbname": "thingsboard",
    "user": db_username,
    "password": db_password,
}
_key_dict_table_cache = None
_column_type_cache = {}


def get_key_dict_table_name(cur):
    global _key_dict_table_cache

    if _key_dict_table_cache is not None:
        return _key_dict_table_cache

    cur.execute(
        """
        SELECT table_name FROM information_schema.tables
        WHERE table_name IN ('ts_kv_dictionary', 'key_dictionary')
        """
    )
    rows = [r[0] for r in cur.fetchall()]

    if "ts_kv_dictionary" in rows:
        _key_dict_table_cache = "ts_kv_dictionary"
    elif "key_dictionary" in rows:
        _key_dict_table_cache = "key_dictionary"
    else:
        _key_dict_table_cache = None

    return _key_dict_table_cache


def get_column_type(cur, table, column):
    cache_key = (table, column)

    if cache_key in _column_type_cache:
        return _column_type_cache[cache_key]

    cur.execute(
        """
        SELECT data_type FROM information_schema.columns
        WHERE table_name = %s AND column_name = %s
        """,
        (table, column),
    )
    row = cur.fetchone()
    result = row[0] if row else None
    _column_type_cache[cache_key] = result

    return result


def _extract_value(bool_v, str_v, long_v, dbl_v, json_v):

    if bool_v is not None:
        return bool_v
    if str_v is not None:
        return str_v
    if long_v is not None:
        return long_v
    if dbl_v is not None:
        return dbl_v
    if json_v is not None:
        return json_v
    return None


def fetch_device_id(name):
    conn = psycopg2.connect(**DB_CONFIG)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM device WHERE name = %s", (name,))
            row = cur.fetchone()
    finally:
        conn.close()

    if row is None:
        raise ValueError(f"Naprava z imenom '{name}' ne obstaja v tabeli device.")

    return row[0]


def fetch_device_attributes(device_id):
    conn = psycopg2.connect(**DB_CONFIG)
    try:
        with conn.cursor() as cur:
            key_col_type = get_column_type(cur, "attribute_kv", "attribute_key")

            if key_col_type in ("integer", "bigint", "smallint"):
                dict_table = get_key_dict_table_name(cur)
                if not dict_table:
                    raise RuntimeError(
                        "attribute_key je numeričen, a slovarske tabele ključev ni bilo mogoče najti."
                    )

                cur.execute(
                    f"""
                    SELECT kd.key, a.bool_v, a.str_v, a.long_v, a.dbl_v, a.json_v
                    FROM attribute_kv a
                    JOIN {dict_table} kd ON a.attribute_key = kd.key_id
                    WHERE a.entity_id = %s
                    """,
                    (device_id,),
                )
            else:
                cur.execute(
                    """
                    SELECT a.attribute_key, a.bool_v, a.str_v, a.long_v, a.dbl_v, a.json_v
                    FROM attribute_kv a
                    WHERE a.entity_id = %s
                    """,
                    (device_id,),
                )

            rows = cur.fetchall()
    finally:
        conn.close()

    return {
        key: _extract_value(bool_v, str_v, long_v, dbl_v, json_v)
        for key, bool_v, str_v, long_v, dbl_v, json_v in rows
    }


def fetch_latest_telemetry(device_id):
    conn = psycopg2.connect(**DB_CONFIG)
    try:
        with conn.cursor() as cur:
            key_col_type = get_column_type(cur, "ts_kv_latest", "key")

            if key_col_type in ("integer", "bigint", "smallint"):
                dict_table = get_key_dict_table_name(cur)
                if not dict_table:
                    raise RuntimeError(
                        "key v ts_kv_latest je numeričen, a slovarske tabele ključev ni bilo mogoče najti."
                    )

                cur.execute(
                    f"""
                    SELECT kd.key, l.bool_v, l.str_v, l.long_v, l.dbl_v, l.json_v
                    FROM ts_kv_latest l
                    JOIN {dict_table} kd ON l.key = kd.key_id
                    WHERE l.entity_id = %s
                    """,
                    (device_id,),
                )
            else:
                cur.execute(
                    """
                    SELECT l.key, l.bool_v, l.str_v, l.long_v, l.dbl_v, l.json_v
                    FROM ts_kv_latest l
                    WHERE l.entity_id = %s
                    """,
                    (device_id,),
                )

            rows = cur.fetchall()
    finally:
        conn.close()

    return {
        key: _extract_value(bool_v, str_v, long_v, dbl_v, json_v)
        for key, bool_v, str_v, long_v, dbl_v, json_v in rows
    }


def build_metadata(device_name):
    metadata = {
        "context": "iqfleks_ai_assistant",
        "rules": "give short, fast responses",
        "device_name": device_name,
    }

    try:
        device_id = fetch_device_id(device_name)
        metadata["attributes"] = fetch_device_attributes(device_id)
        metadata["telemetry"] = fetch_latest_telemetry(device_id)
    except Exception as e:
        print(f"Napaka pri pridobivanju konteksta naprave '{device_name}': {type(e).__name__} - {e}")
        metadata["attributes"] = {}
        metadata["telemetry"] = {}

    return metadata


SLOT_MS = 15 * 60 * 1000
SLOTS_PER_DAY = 96


def upsert_schedule_day(cur, device_id, day_start_ts, protocol):
    """Nastavi protocol za vseh 96 intervalov dneva v eni poizvedbi."""
    execute_values(
        cur,
        'INSERT INTO device_energy_schedule (device_id, "timestamp", "protocol") VALUES %s '
        'ON CONFLICT (device_id, "timestamp") DO UPDATE SET "protocol" = EXCLUDED."protocol"',
        [(device_id, day_start_ts + i * SLOT_MS, protocol) for i in range(SLOTS_PER_DAY)],
    )


def handle_schedule(payload, device_name):
    if not isinstance(payload, dict):
        print(f"Neveljaven schedule payload: {payload}")
        return

    device_name = payload.get("deviceName", device_name)
    entries = payload.get("schedule")

    if not isinstance(entries, list):
        print(f"Payload ne vsebuje seznama 'schedule': {payload}")
        return

    try:
        device_id = fetch_device_id(device_name)
    except Exception as e:
        print(f"Napaka pri pridobivanju device_id za '{device_name}': {type(e).__name__} - {e}")
        return

    conn = psycopg2.connect(**DB_CONFIG)
    try:
        with conn.cursor() as cur:
            for entry in entries:
                if not isinstance(entry, dict):
                    print(f"Neveljaven vnos v schedule payloadu: {entry}")
                    continue

                ts = entry.get("ts")
                protocol = entry.get("protocol")

                if ts is None or protocol is None:
                    print(f"Manjka 'ts' ali 'protocol' v vnosu: {entry}")
                    continue

                try:
                    upsert_schedule_day(cur, device_id, ts, protocol)
                    print(f"Schedule posodobljen: device={device_name}, dan={ts}, protocol={protocol}")
                except Exception as e:
                    print(f"Napaka pri shranjevanju schedule vnosa (ts={ts}): {type(e).__name__} - {e}")

        conn.commit()
    finally:
        conn.close()


def handle_schedule_manual(payload, device_name, mqtt_client):
    if not isinstance(payload, dict):
        report_manual_status(mqtt_client, device_name, False, "Neveljaven payload: pričakovan je slovar.")
        return
    entries = payload.get("message")
    if not isinstance(entries, list) or not entries:
        report_manual_status(mqtt_client, device_name, False, "'message' mora biti neprazen seznam [ts, vrednost].")
        return
    # Marsigroup: setpoint na pragu 0–186 kW; ostale naprave: delež baterije −1..1. None = avtomatika.
    low, high = (0, 186) if device_name == "Marsigroup" else (-1, 1)
    for entry in entries:
        if (
            not isinstance(entry, list) or len(entry) != 2
            or type(entry[0]) is not int or entry[0] < 0
            or not (entry[1] is None or (type(entry[1]) in (int, float) and low <= entry[1] <= high))
        ):
            report_manual_status(mqtt_client, device_name, False, f"Neveljaven vnos {entry}; pričakovan [ts, {low}..{high} ali null].")
            return

    conn = None
    try:
        device_id = fetch_device_id(device_name)
        conn = psycopg2.connect(**DB_CONFIG)
        with conn.cursor() as cur:
            cur.executemany(
                'INSERT INTO device_energy_schedule (device_id, "timestamp", "manual") '
                'VALUES (%s, %s, %s) '
                'ON CONFLICT (device_id, "timestamp") '
                'DO UPDATE SET "manual" = EXCLUDED."manual"',
                [(device_id, ts, value) for ts, value in entries],
            )
        conn.commit()
        print(f"Ročni urnik shranjen: device={device_name}, vnosov={len(entries)}")
        try:
            publish_manual_schedule(mqtt_client, device_name, device_id, entries)
        except Exception as e:
            report_manual_status(mqtt_client, device_name, False, f"Pošiljanje: {type(e).__name__} - {e}")
    except Exception as e:
        if conn is not None:
            conn.rollback()
        report_manual_status(mqtt_client, device_name, False, f"Shranjevanje: {type(e).__name__} - {e}")
    finally:
        if conn is not None:
            conn.close()


def on_connect(client, userdata, flags, rc, properties=None):
    if rc == 0:
        print(f"Povezan na {BROKER_HOST}:{BROKER_PORT}")

        client.subscribe(TOPIC)

        print(f"Naročen na: {TOPIC}")
    else:
        print(f"Napaka pri povezavi, rc={rc}")


executor = ThreadPoolExecutor(max_workers=10)


def on_message(client, userdata, msg):
    # Obdelava (AI klic do 60 s) teče v ločeni niti, da MQTT zanka ne čaka.
    executor.submit(safe_process_message, client, msg)


def safe_process_message(client, msg):
    try:
        process_message(client, msg)
    except Exception as e:
        print(f"Napaka pri obdelavi sporočila {msg.topic}: {type(e).__name__} - {e}")


def process_message(client, msg):

    print(f"\nTopic: {msg.topic}")

    try:
        payload = json.loads(msg.payload.decode("utf-8"))
    except Exception as e:
        print(f"Napaka pri parsanju JSON payloada: {e}")
        return

    topic_parts = msg.topic.split("/")

    # controllers/IQFleks/Entsoe/david/tb/api/{service}/{device}/req
    service_name = topic_parts[6]
    device_name = topic_parts[7]

    print(f"Service: {service_name}")
    print(f"Naprava: {device_name}")

    if service_name == "chatbot":

        message_text = payload.get("message")

        if not message_text:
            print("Payload ne vsebuje ključa 'message'")
            return

        print(f"Sporočilo: {message_text}")

        metadata = build_metadata(device_name)
        metadata_str = json.dumps(
            metadata,
            ensure_ascii=False,
            default=str
        )

        print(metadata)

        try:
            response = ai_main(metadata_str, message_text)
        except Exception as e:
            print(f"Napaka pri AI: {e}")
            return

        print(f"AI odgovor: {response}")

        topic_parts[-1] = "res"
        response_topic = "/".join(topic_parts)

        response_payload = {
            "message": response
        }

        try:
            client.publish(
                response_topic,
                json.dumps(response_payload, ensure_ascii=False)
            )

            print(f"Odgovor poslan na: {response_topic}")
            print(
                f"Payload: "
                f"{json.dumps(response_payload, ensure_ascii=False)}"
            )

        except Exception as e:
            print(f"Napaka pri pošiljanju odgovora: {e}")

    elif service_name == "schedule":

        handle_schedule(payload, device_name)

    elif service_name == "schedule_manual":

        handle_schedule_manual(payload, device_name, client)

    else:

        print(f"Neznan group '{service_name}', preskačem.")


def on_disconnect(client, userdata, rc, properties=None):
    print(f"Povezava prekinjena, rc={rc}")


client = mqtt.Client(
    mqtt.CallbackAPIVersion.VERSION2,
    client_id="python-listener"
)

client.username_pw_set(USERNAME, PASSWORD)

client.on_connect = on_connect
client.on_message = on_message
client.on_disconnect = on_disconnect

client.connect(
    BROKER_HOST,
    BROKER_PORT,
    keepalive=60
)

print("Poslušam... (Ctrl+C za izhod)")

client.loop_forever()
