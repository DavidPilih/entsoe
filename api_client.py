from entsoe import EntsoePandasClient
import requests
import pandas as pd
import os
import tempfile
import time
from filelock import FileLock

import config  # naloži .env


def entsoe_client():
    """ENTSO-E se uporabi samo, če Energy-Charts ne uspe, zato ključ preverimo šele tukaj."""
    api_key = os.getenv("ENTSOE_API_KEY")
    if not api_key:
        raise ValueError("ENTSOE_API_KEY ni nastavljen v .env")
    return EntsoePandasClient(api_key=api_key)


def scrap_data(filename, start, end):
    lock_path = filename + ".lock"
    os.makedirs(os.path.dirname(filename), exist_ok=True)

    with FileLock(lock_path, timeout=120):

        if os.path.exists(filename):
            print("Podatki že obstajajo (pridobil drug worker):", filename)
            return

        df = None

        try:
            print("Pridobivam cene iz Energy-Charts..." + str(start))

            start_str = pd.Timestamp(start).strftime("%Y-%m-%d")
            end_str = pd.Timestamp(end).strftime("%Y-%m-%d")

            url = "https://api.energy-charts.info/v2/price"
            params = {
                "bzn": "SI",
                "start": start_str,
                "end": end_str
            }

            response = requests.get(url, params=params, timeout=30)
            response.raise_for_status()
            data = response.json()

            records = []
            for item in data.get("data", []):
                ts = item["timestamp"]
                price = item["values"].get("day_ahead_price")
                records.append({"time": ts, "price": price})

            if not records:
                raise ValueError("Energy-Charts ni vrnil nobenih podatkov.")

            df = pd.DataFrame(records)
            df["time"] = pd.to_datetime(df["time"]).dt.tz_localize(None)

            print("Število cen (Energy-Charts):", len(df))

        except Exception as e:
            print(f"Energy-Charts ni uspel ({e}), poskušam ENTSO-E...")

            #ENTSO-E
            print("Pridobivam cene iz ENTSO-E..." + str(start))
            country_code = "SI"
            prices = entsoe_client().query_day_ahead_prices(country_code, start, end)

            print("Število cen (ENTSO-E):", len(prices))

            if prices.empty:
                raise ValueError("Niti Energy-Charts niti ENTSO-E nista vrnila podatkov.")

            df = prices.reset_index()
            df.columns = ["time", "price"]
            df["time"] = df["time"].dt.tz_localize(None)

        # Shranjevanje
        target_dir = os.path.dirname(os.path.abspath(filename))
        fd, tmp_path = tempfile.mkstemp(dir=target_dir, suffix=".xlsx")
        os.close(fd)
        try:
            df.to_excel(tmp_path, index=False, engine="openpyxl")
            os.replace(tmp_path, filename)
        except Exception:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
            raise

        print("Cene shranjene v:", filename)




def get_sun_forecast(lat, lng, date_start, date_end):
    url = "https://api.open-meteo.com/v1/forecast"
    params = {
        "latitude": lat,
        "longitude": lng,
        "start_date": date_start,
        "end_date": date_end,
        "hourly": "cloud_cover,shortwave_radiation,sunshine_duration",
        "timezone": "Europe/Ljubljana",
    }
    retry_delays = (5, 15, 30)
    retryable_statuses = {429, 500, 502, 503, 504}

    for attempt in range(len(retry_delays) + 1):
        try:
            response = requests.get(url, params=params, timeout=30)
            response.raise_for_status()
            df = pd.DataFrame(response.json()["hourly"])
            df["time"] = pd.to_datetime(df["time"])
            df["sunshine_minutes"] = df["sunshine_duration"] / 60
            return df
        except requests.HTTPError as exc:
            error = exc
            status_code = exc.response.status_code if exc.response is not None else None
            retryable = status_code in retryable_statuses
        except (requests.Timeout, requests.ConnectionError) as exc:
            error = exc
            retryable = True

        if not retryable or attempt == len(retry_delays):
            raise error

        delay = retry_delays[attempt]
        print(
            f"Open-Meteo začasno ni dosegljiv ({type(error).__name__}: {error}). "
            f"Ponovni poskus čez {delay} s."
        )
        time.sleep(delay)
