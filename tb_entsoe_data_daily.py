import os
import json
import requests
import pandas as pd
from datetime import timedelta
from api_client import scrap_data, get_sun_forecast
import thingsboard_send_data

ASSET_ID = "62720200-a29d-11f1-b7f5-15bc125d53d2"
# Cene za jutri so objavljene okoli 13:00, pred 12:00 jih nikoli ni.
TOMORROW_CHECK_HOUR = 12


def build_filename(day, base_dir="cache/prices_data"):
    filename = f"prices_{day.year:04d}-{day.month:02d}-{day.day:02d}.xlsx"
    return os.path.join(base_dir, filename)


def get_prices_json(start, end, base_dir="cache/prices_data"):

    # En dan = ena datoteka (prices_YYYY-MM-DD.xlsx), tako kot v prepare_data.py.
    filename = build_filename(start, base_dir)

    if not os.path.exists(filename):
        print("error")
        scrap_data(filename, start, end)

    df = pd.read_excel(filename, engine="openpyxl")

    if "time" in df.columns:
        df["time"] = (
            pd.to_datetime(df["time"])
            .dt.tz_localize("Europe/Ljubljana", ambiguous="infer", nonexistent="shift_forward")
            .astype("int64") // 10**6
        )

    return json.loads(df.to_json(orient="records"))


def to_data_points(data):

    data_points = []
    for item in data:
        ts = int(item["time"])
        if ts < 10**12:  # manj kot 13 mest => verjetno sekunde, ne ms
            ts *= 1000
        data_points.append({"ts": ts, "values": {"price": item["price"]}})
    return data_points




def get_sun_data_points(price_points, start, end, lat, lng):
    if not price_points:
        return []

    # Tudi naslednja polnoč: obsevanje je povprečje predhodne ure.
    forecast = get_sun_forecast(
        lat, lng, start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d")
    )
    hour_starts = pd.to_datetime(forecast["time"]) - pd.Timedelta(hours=1)
    radiation = pd.to_numeric(forecast["shortwave_radiation"], errors="coerce")
    hourly = pd.Series(radiation.to_numpy(), index=hour_starts)
    timestamps = pd.to_datetime([point["ts"] for point in price_points], unit="ms", utc=True)
    local_hours = timestamps.tz_convert("Europe/Ljubljana").tz_localize(None).floor("h")
    values = hourly.reindex(local_hours)
    if values.isna().any():
        raise ValueError("Sončna napoved ne vsebuje obsevanja za vse časovne žige cen.")

    # Enaka ocena kot v prepare_data.py: 1000 W/m² = 100 %.
    percentages = (values.clip(lower=0, upper=1000) / 1000 * 100).round().astype(int)
    return [
        {"ts": point["ts"], "values": {"sun_percent": int(percent)}}
        for point, percent in zip(price_points, percentages)
    ]


def send_day(start, end, lat, lng, data):
    print(f"Prve 3 vrstice (data {start.date()}):", data[:3])

    data_points = to_data_points(data)
    print("Prve 3 data_points:", data_points[:3])
    thingsboard_send_data.send_tb_asset(data_points, ASSET_ID)

    sun_data_points = get_sun_data_points(data_points, start, end, lat, lng)
    print("Prve 3 sun_data_points:", sun_data_points[:3])
    thingsboard_send_data.send_tb_asset(sun_data_points, ASSET_ID)


def get_tomorrow_prices_json(start, end):
    """Vrne jutrišnje cene ali None, če še niso objavljene."""
    try:
        data = get_prices_json(start, end)
    except Exception as e:
        print(f"Cene za {start.date()} še niso na voljo: {e}")
        return None

    if not data or any(item.get("price") is None for item in data):
        # Nepopolne datoteke ne obdržimo, da jo naslednji zagon pridobi znova.
        os.remove(build_filename(start))
        print(f"Cene za {start.date()} so nepopolne, poskusim kasneje.")
        return None

    return data


def main(lat=46.0569, lng=14.5058):

    now = pd.Timestamp.now(tz="Europe/Ljubljana")
    today = now.normalize()
    tomorrow = today + pd.Timedelta(days=1)

    send_day(today, tomorrow, lat, lng, get_prices_json(today, tomorrow))

    if now.hour < TOMORROW_CHECK_HOUR:
        print(f"Pred {TOMORROW_CHECK_HOUR}:00 cene za jutri še niso objavljene.")
        return

    day_after = tomorrow + pd.Timedelta(days=1)
    tomorrow_data = get_tomorrow_prices_json(tomorrow, day_after)
    if tomorrow_data is not None:
        send_day(tomorrow, day_after, lat, lng, tomorrow_data)



if __name__ == "__main__":
    main()
