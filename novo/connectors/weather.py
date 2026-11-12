"""Edino mesto za vremensko napoved (Open-Meteo)."""
import pandas as pd
import requests

from config import TZ


def radiation(lat, lng, start_date, end_date):
    """Obsevanje [W/m²] po urah kot pd.Series, indeks = ZAČETEK ure (lokalni čas brez cone).

    Open-Meteo poda povprečje PRETEKLE ure (13:00 velja za 12–13), zato premaknemo za −1 h.
    Datumi lahko segajo tudi v preteklost (nekaj mesecev).
    """
    resp = requests.get("https://api.open-meteo.com/v1/forecast", timeout=30, params={
        "latitude": lat, "longitude": lng, "start_date": str(start_date), "end_date": str(end_date),
        "hourly": "shortwave_radiation", "timezone": TZ})
    resp.raise_for_status()
    hourly = resp.json()["hourly"]
    index = pd.to_datetime(hourly["time"]) - pd.Timedelta(hours=1)
    return pd.Series(pd.to_numeric(hourly["shortwave_radiation"], errors="coerce"), index=index).dropna()


def at(series, times):
    """Vrednost urne vrste za vsak 15-min čas (vsi intervali iste ure dobijo isto vrednost)."""
    values = series.reindex(pd.DatetimeIndex(times).floor("h"))
    if values.isna().any():
        raise ValueError("Vremenska napoved ne pokrije vseh intervalov.")
    return values.tolist()
