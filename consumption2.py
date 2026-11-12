"""Napoved porabe (consumption.py) za naprave z enim virom meritev (Weintek): Marsigroup in Deplast.

Poraba = vsota virov. Deplast nima delujoče meritve sonca: neto odjem (omrežje + baterija = poraba − sonce)
se zato dopolni z OCENO sonca iz preteklega obsevanja (Open-Meteo × nazivna moč × solar_factor, enako kot
napoved sonca v prepare_data) → bruto poraba. Urnik nato odšteje napoved sonca za jutri in tako upošteva vreme.
"""
import sys

import consumption

# naprava (ime iz devices.json, kamor gre napoved): viri (oznaka -> ključ). Zgodovina se bere z iste naprave,
# razen če je v SOURCE_DEVICE druga.
DEVICES = {
    "Marsigroup": {"grid_power": "P_prag_kW", "battery_power": "P_HEE_kW", "solar_power": "P_SE_kW"},
    "Deplast": {"grid_power": "podatki-d-P_prag_kW", "battery_power": "podatki-d-P_HEE_kW"},  # ključi v TB imajo predpono
}
# ZAČASNO: Deplast zgodovina iz surove MQTT naprave, napoved pa na Weintek-Deplast (devices.json db_name).
# Ko ima Weintek-Deplast dovolj zgodovine, to vrstico izbriši (in ključe v DEVICES uskladi z Weintek-Deplast).
SOURCE_DEVICE = {"Deplast": "controllers/IQFleks/Weintek/14/Deplast"}


# Naprave brez meritve sonca: sonce v zgodovini ocenimo iz obsevanja.
ESTIMATE_SOLAR = {"Deplast"}


def estimated_solar(device, index):
    """Ocena moči sonca [kW] za 15-min intervale index (lokalni čas) iz preteklega obsevanja Open-Meteo."""
    import pandas as pd
    from api_client import get_sun_forecast
    from config import device_settings
    from prepare_data import fetch_solar_parameters, solar_percentages
    settings = device_settings(device)
    rated = fetch_solar_parameters(device)["rated_power_kw"]
    factor = float(settings.get("solar_factor", 1.))
    end = index.max() + pd.Timedelta(days=1)
    weather = get_sun_forecast(settings["latitude"], settings["longitude"],
                               index.min().strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d"))
    percent = solar_percentages(weather, [ts.tz_localize(None) for ts in index])
    print(f"Ocena sonca {device}: {rated} kW × {factor}, povprečje {rated * factor * sum(percent) / 100 / len(percent):.1f} kW.")
    return pd.Series([rated * factor * p / 100 for p in percent], index=index)


def run(device, keys):
    source = SOURCE_DEVICE.get(device, device)
    if device in ESTIMATE_SOLAR:
        fetch = consumption.fetch_history.__wrapped__ if hasattr(consumption.fetch_history, "__wrapped__") \
            else consumption.fetch_history

        def fetch_with_solar(start, end):
            net = fetch(start, end)
            return (net + estimated_solar(device, net.index)).rename("consumption_kw")
        fetch_with_solar.__wrapped__ = fetch
        consumption.fetch_history = fetch_with_solar
    else:
        consumption.fetch_history = getattr(consumption.fetch_history, "__wrapped__", consumption.fetch_history)
    consumption.SOURCES = {label: (source, key) for label, key in keys.items()}
    consumption.TB_DEVICE = device  # fetch_device_id upošteva devices.json db_name
    consumption.main()


def main():
    failed = []
    for device, keys in DEVICES.items():
        try:
            run(device, keys)
        except (consumption.psycopg2.Error, ValueError) as exc:
            print(f"NAPAKA {device}: {exc}", file=sys.stderr)
            failed.append(device)
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
