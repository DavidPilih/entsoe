"""Edino mesto za borzne cene (Energy-Charts, rezerva ENTSO-E) z dnevnim cache v Excelu.

En dan = ena datoteka: cache/prices_data/prices_YYYY-MM-DD.xlsx (ista kot pri stari kodi).
"""
import os
import tempfile

import pandas as pd
import requests
from filelock import FileLock

from config import PRICES_DIR


def download(day):
    """Cene za en dan [EUR/MWh] kot DataFrame (time lokalni brez cone, price)."""
    start, end = pd.Timestamp(day, tz="Europe/Ljubljana"), pd.Timestamp(day, tz="Europe/Ljubljana") + pd.DateOffset(days=1)
    try:
        resp = requests.get("https://api.energy-charts.info/v2/price", timeout=30,
                            params={"bzn": "SI", "start": f"{start:%Y-%m-%d}", "end": f"{end:%Y-%m-%d}"})
        resp.raise_for_status()
        rows = [{"time": item["timestamp"], "price": item["values"].get("day_ahead_price")}
                for item in resp.json().get("data", [])]
        if not rows:
            raise ValueError("Energy-Charts ni vrnil podatkov.")
        df = pd.DataFrame(rows)
        df["time"] = pd.to_datetime(df["time"]).dt.tz_localize(None)
    except Exception as exc:
        print(f"Energy-Charts ni uspel ({exc}), poskušam ENTSO-E ...")
        from entsoe import EntsoePandasClient  # samo, ko je res potreben
        prices = EntsoePandasClient(api_key=os.getenv("ENTSOE_API_KEY")).query_day_ahead_prices("SI", start, end)
        if prices.empty:
            raise ValueError("Niti Energy-Charts niti ENTSO-E nista vrnila cen.")
        df = prices.reset_index()
        df.columns = ["time", "price"]
        df["time"] = df["time"].dt.tz_localize(None)
    return df


def day_prices(day):
    """[(čas, cena)] za en dan; najprej iz cache, sicer prenese in shrani."""
    day = pd.Timestamp(day).normalize()
    path = os.path.join(PRICES_DIR, f"prices_{day:%Y-%m-%d}.xlsx")
    os.makedirs(PRICES_DIR, exist_ok=True)
    with FileLock(path + ".lock", timeout=120):
        if not os.path.exists(path):
            df = download(day)
            fd, tmp = tempfile.mkstemp(dir=PRICES_DIR, suffix=".xlsx")
            os.close(fd)
            df.to_excel(tmp, index=False, engine="openpyxl")
            os.replace(tmp, path)
        df = pd.read_excel(path)
    df["time"] = pd.to_datetime(df["time"])
    df = df[(df["time"] >= day) & (df["time"] < day + pd.DateOffset(days=1))]
    return [(row.time, float(row.price)) for row in df.itertuples()]
