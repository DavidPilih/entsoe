"""Skupne nastavitve in pomožne funkcije (baza, čas, cache cen)."""
import json
import os
from pathlib import Path

import pandas as pd
import psycopg2
from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name(".env"))

TZ = "Europe/Ljubljana"

DB_HOST = "10.188.20.3"
DB_PORT = 5432
DB_NAME = "thingsboard"

MQTT_HOST = "10.188.20.3"
MQTT_PORT = 1884

TB_URL = "https://app.iqfleks.si"

PRICES_DIR = "cache/prices_data"

# Nastavitve hranilnikov (ključi parametrov, kapaciteta, sončna elektrarna).
DEVICES_PATH = Path(__file__).with_name("devices.json")


def load_devices():
    """Vse naprave iz devices.json; datoteka se bere ob vsakem klicu (sprememba brez ponovnega zagona)."""
    with DEVICES_PATH.open(encoding="utf-8") as stream:
        return json.load(stream)


def device_settings(name):
    """Nastavitve ene naprave; prazen slovar, če naprave ni v devices.json."""
    return load_devices().get(name, {})


def leave_day(control, day):
    """Ali je datum v dopustu: devices.json control "leave" = [{"from": "2026-12-28", "to": "2027-01-10"}] (oba vključno).

    Med dopustom je oddaja dovoljena tudi ob delavnikih (workday_no_export ne velja), po "to" samodejno spet velja."""
    key = day.isoformat()[:10]
    return any(item["from"] <= key <= item["to"] for item in (control or {}).get("leave") or [])


def db_connect(readonly=False, **options):
    """Odpre povezavo na ThingsBoard bazo; uporabnik in geslo sta v .env."""
    username = os.getenv("USER_DB")
    password = os.getenv("PASSWORD_DB")
    if not username or not password:
        raise RuntimeError("Manjkata USER_DB in/ali PASSWORD_DB.")
    conn = psycopg2.connect(
        host=DB_HOST, port=DB_PORT, dbname=DB_NAME,
        user=username, password=password, connect_timeout=10, **options,
    )
    if readonly:
        conn.set_session(readonly=True)
    return conn


def db_device_name(name):
    """Ime naprave v tabeli device: devices.json "db_name" (npr. Deplast = "controllers/IQFleks/Weintek/14/Deplast"),
    sicer kar ime iz devices.json."""
    return device_settings(name).get("db_name", name)


def measure_device_name(name):
    """Naprava z meritvami (SOC, P_prag ...): devices.json "measure_db_name" (npr. Deplast začasno surova MQTT
    naprava), sicer ista kot db_name."""
    return device_settings(name).get("measure_db_name") or db_device_name(name)


def setpoint_topic_name(name):
    """Zadnji del MQTT teme za setpointe (no_params/res/<ime>): devices.json "mqtt_topic_name", sicer ime naprave."""
    return device_settings(name).get("mqtt_topic_name", name)


def message_unique_id(name):
    """Ime naprave v vseh MQTT sporočilih (unique_id, status, watchdogs): devices.json "mqtt_unique_id", sicer ime naprave."""
    return device_settings(name).get("mqtt_unique_id", name)


def fetch_device_id(name):
    db_name = db_device_name(name)
    conn = db_connect(readonly=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM device WHERE name = %s", (db_name,))
            row = cur.fetchone()
    finally:
        conn.close()
    if row is None:
        raise ValueError(f"Naprava z imenom '{db_name}' ne obstaja v tabeli device.")
    return row[0]


def to_ms(timestamp):
    """Čas (niz ali Timestamp) → Unix ms; čas brez cone velja za Europe/Ljubljana."""
    ts = pd.Timestamp(timestamp)
    if ts.tzinfo is None:
        ts = ts.tz_localize(TZ)
    return int(ts.timestamp() * 1000)


def price_cache_path(day):
    """En dan = ena datoteka: cache/prices_data/prices_YYYY-MM-DD.xlsx."""
    return os.path.join(PRICES_DIR, f"prices_{day:%Y-%m-%d}.xlsx")
