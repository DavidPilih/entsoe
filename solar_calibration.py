"""Samodejni faktor sončne elektrarne: koliko idealne proizvodnje elektrarna dejansko da.

Idealna proizvodnja = nazivna moč × obsevanje / 1000 W/m² (enako kot napoved v prepare_data).
Za zadnjih DAYS dni primerjamo po urah:
    dejansko = povprečje izmerjene moči (TB ključ iz devices.json "solar.actual_power", npr. P_SE_kW)
    idealno  = nazivna moč × obsevanje Open-Meteo za isto uro / 1000
faktor = vsota(dejansko) / vsota(idealno), samo za ure z obsevanjem nad MIN_RADIATION
(ponoči in ob šibkem soncu so razmerja nezanesljiva). Rezultat se kešira enkrat na dan.

Zagon za pregled (brez zapisov): python solar_calibration.py
"""
import json
import os

import pandas as pd

from api_client import get_sun_forecast
from config import device_settings, fetch_device_id

DAYS = 7                  # koliko preteklih dni upoštevamo
MIN_RADIATION = 100.      # W/m²; šibkejše ure izpustimo
MIN_HOURS = 10            # premalo ur → faktorja ne zaupamo
FACTOR_LIMITS = (0.4, 1.1)
CACHE_DIR = os.path.join("cache", "solar_factor")
TZ = "Europe/Ljubljana"


def measured_hourly(device_id, key, start, end):
    """Urna povprečja izmerjene moči [kW] iz TB."""
    from thingsboard_send_data import _request
    ms = lambda ts: int(ts.timestamp() * 1000)
    data = _request("GET", f"/api/plugins/telemetry/DEVICE/{device_id}/values/timeseries"
                           f"?keys={key}&startTs={ms(start)}&endTs={ms(end)}"
                           f"&interval=3600000&agg=AVG&limit=10000").json().get(key, [])
    # Zaokrožimo v UTC (lokalno bi ob prehodu na zimski čas 2:00 obstajala dvakrat).
    return pd.Series({pd.Timestamp(p['ts'], unit='ms', tz='UTC').floor('h').tz_convert(TZ): float(p['value'])
                      for p in data}, dtype=float)


def radiation_hourly(lat, lng, start, end):
    """Obsevanje [W/m²] po urah. Open-Meteo poda povprečje PRETEKLE ure (13:00 velja za 12–13)."""
    forecast = get_sun_forecast(lat, lng, start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d"))
    hour_starts = (pd.to_datetime(forecast["time"]) - pd.Timedelta(hours=1)).dt.tz_localize(
        TZ, ambiguous='NaT', nonexistent='NaT')
    return pd.Series(pd.to_numeric(forecast["shortwave_radiation"], errors="coerce").to_numpy(),
                     index=hour_starts).dropna()


def compare(unique_id, lat, lng, rated_kw, now=None):
    """Tabela po urah: dejansko, idealno, obsevanje (samo pretekle ure z dovolj sonca)."""
    solar = device_settings(unique_id)['solar']
    now = now or pd.Timestamp.now(tz=TZ)
    end = now.floor('h')
    start = (end - pd.Timedelta(days=DAYS)).normalize()
    device_id = fetch_device_id(solar['device'])
    df = pd.DataFrame({
        'dejansko': measured_hourly(device_id, solar['actual_power'], start, end),
        'obsevanje': radiation_hourly(lat, lng, start, end),
    })
    df = df[(df.index >= start) & (df.index < end)].dropna()
    df = df[df['obsevanje'] > MIN_RADIATION]
    df['idealno'] = rated_kw * df['obsevanje'] / 1000
    return df


def factor_from(df):
    """vsota(dejansko) / vsota(idealno), omejeno na FACTOR_LIMITS; None, če je premalo podatkov."""
    if len(df) < MIN_HOURS or df['idealno'].sum() <= 0:
        return None
    low, high = FACTOR_LIMITS
    return min(high, max(low, df['dejansko'].sum() / df['idealno'].sum()))


def solar_factor(unique_id, lat, lng, rated_kw, fallback):
    """Faktor za danes (kešira se v cache/solar_factor/<naprava>_<datum>.json).
    Ob napaki ali premalo podatkov vrne fallback (solar_factor iz devices.json)."""
    today = pd.Timestamp.now(tz=TZ).strftime("%Y-%m-%d")
    path = os.path.join(CACHE_DIR, f"{unique_id}_{today}.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)["factor"]
    try:
        factor = factor_from(compare(unique_id, lat, lng, rated_kw))
    except Exception as exc:
        print(f"Kalibracija sonca ni uspela ({type(exc).__name__}: {exc}); uporabim {fallback}.")
        return fallback
    if factor is None:
        return fallback
    os.makedirs(CACHE_DIR, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"factor": factor, "days": DAYS}, f)
    return factor


if __name__ == "__main__":
    from prepare_data import fetch_solar_parameters
    DEVICE, LAT, LNG = "Marsigroup", 45.87, 15.66
    rated = fetch_solar_parameters(DEVICE)['rated_power_kw']
    table = compare(DEVICE, LAT, LNG, rated)
    print(f"Nazivna moč {rated:.0f} kW, {len(table)} ur z obsevanjem > {MIN_RADIATION:.0f} W/m²")
    by_day = table.groupby(table.index.date)[['dejansko', 'idealno']].sum()
    by_day['faktor'] = by_day['dejansko'] / by_day['idealno']
    print(by_day.round(2).to_string())
    by_hour = table.groupby(table.index.hour)[['dejansko', 'idealno']].sum()
    by_hour['faktor'] = by_hour['dejansko'] / by_hour['idealno']
    print(by_hour.round(2).to_string())
    print(f"Faktor zadnjih {DAYS} dni: {factor_from(table):.3f}")
