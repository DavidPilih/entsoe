"""Nastavitve: hosti, poti in nastavitve naprav iz devices.json (ena datoteka za vse številke).

.env in devices.json sta v nadrejeni mapi (Weintek/), da jih uporabljata stara in nova koda.
"""
import json
import os
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent      # mapa Weintek/
load_dotenv(ROOT / ".env")

TZ = "Europe/Ljubljana"
DB_HOST, DB_PORT, DB_NAME = "10.188.20.3", 5432, "thingsboard"
MQTT_HOST, MQTT_PORT = "10.188.20.3", 1884
TB_URL = "https://app.iqfleks.si"
DEVICES_PATH = ROOT / "devices.json"
PRICES_DIR = ROOT / "cache" / "prices_data"
MQTT_RESPONSE_TOPIC = "controllers/IQFleks/Entsoe/energy_prices/no_params/res/{name}"
INTERVAL_HOURS = 0.25


def load_devices():
    """Vse naprave iz devices.json (bere se ob vsakem klicu → sprememba brez ponovnega zagona)."""
    with DEVICES_PATH.open(encoding="utf-8") as stream:
        return json.load(stream)


def to_ms(timestamp):
    """Čas → Unix ms; čas brez cone velja za Europe/Ljubljana."""
    ts = pd.Timestamp(timestamp)
    if ts.tzinfo is None:
        ts = ts.tz_localize(TZ)
    return int(ts.timestamp() * 1000)


@dataclass
class MarsiConfig:
    """Vse nastavitve za Marsigroup (devices.json → "Marsigroup")."""
    name: str = "Marsigroup"
    latitude: float = 45.87          # Slovenska vas 4K, Jesenice na Dolenjskem
    longitude: float = 15.66
    high_price: float = 140.         # VT [EUR/MWh]
    low_price: float = 80.           # MT [EUR/MWh]
    high_from: int = 6               # VT in začetek praznjenja (delavnik)
    high_to: int = 22
    peak_to: int = 15                # konec praznjenja (privzeto; prava vrednost iz devices.json)
    charge_from: int = 22            # začetek nočnega polnjenja
    charge_power_frac: float = 0.6   # polnjenje ≤ delež × moč baterije
    charge_grid_limit_kw: float = 185.
    charge_full_by: int = None       # počasno polnjenje: polna ob tej uri (None = čim hitreje)
    idle_setpoint_kw: float = None   # mirovanje polne baterije: to število namesto None
    empty_zero_setpoint: bool = False  # prazna baterija: self_consumption 0
    pessimism: float = 1.05          # neto (poraba − sonce) × to, razen zadnjo uro okna
    solar_factor: float = 0.7        # napoved sonca × to (privzeto; prava vrednost iz devices.json)
    min_soc: float = 0.05
    max_soc: float = 1.0
    soc_key: str = "HEE_SOC"
    power_keys: list = field(default_factory=lambda: ["HEE_P_max_prejem", "HEE_P_max_oddaja"])
    capacity_key: str = "HEE_kWh_nazivna"
    solar_device: str = "Marsigroup"
    solar_rated_key: str = "P_nazivna_SE_kW"
    measured_load_key: str = "P_objekt_kW"
    measured_solar_key: str = "P_SE_kW"
    load_forecast_key: str = "forecast_consumption[kW]"

    @classmethod
    def load(cls, name="Marsigroup"):
        settings = load_devices()[name]
        fixed = settings["fixed_marsi"]
        keys = settings.get("keys", {})
        solar = settings.get("solar", {})
        power = keys.get("power", cls().power_keys)
        return cls(
            name=name, high_price=fixed["high"], low_price=fixed["low"],
            high_from=fixed["high_from"], high_to=fixed["high_to"], peak_to=fixed["peak_to"],
            charge_from=fixed.get("charge_from", 22),
            charge_power_frac=fixed.get("charge_power_frac", 1.),
            charge_grid_limit_kw=fixed.get("charge_grid_limit_kw", float("inf")),
            charge_full_by=fixed.get("charge_full_by"), idle_setpoint_kw=fixed.get("idle_setpoint_kw"),
            empty_zero_setpoint=bool(fixed.get("empty_zero_setpoint")),
            pessimism=fixed.get("pessimism", 1.), solar_factor=settings.get("solar_factor", 1.),
            soc_key=keys.get("soc", cls.soc_key),
            power_keys=[power] if isinstance(power, str) else list(power),
            capacity_key=keys.get("capacity", cls.capacity_key),
            solar_device=solar.get("device", name),
            solar_rated_key=solar.get("rated_power", cls.solar_rated_key),
            measured_solar_key=solar.get("actual_power", cls.measured_solar_key),
        )
