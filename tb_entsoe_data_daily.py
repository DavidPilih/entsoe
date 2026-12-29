import os
import json
import time
import pandas as pd
from api_client import scrap_data, get_sun_forecast
import thingsboard_send_data
from config import price_cache_path
from prepare_data import solar_percentages

ASSET_ID = "62720200-a29d-11f1-b7f5-15bc125d53d2"
# Cene za jutri so objavljene okoli 13:00, pred 12:00 jih nikoli ni.
TOMORROW_CHECK_HOUR = 12
# Ob vsakem zagonu preveri še zadnjih toliko dni in dopolni manjkajoče (luknje se zapolnijo same).
BACKFILL_DAYS = 7


def get_prices_json(start, end):

    filename = price_cache_path(start)

    if not os.path.exists(filename):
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

    # Napoved do `end` (naslednja polnoč), ker je obsevanje povprečje predhodne ure.
    forecast = get_sun_forecast(
        lat, lng, start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d")
    )
    timestamps = pd.to_datetime([point["ts"] for point in price_points], unit="ms", utc=True)
    local_times = timestamps.tz_convert("Europe/Ljubljana").tz_localize(None)
    percentages = solar_percentages(forecast, local_times)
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
        os.remove(price_cache_path(start))
        print(f"Cene za {start.date()} so nepopolne, poskusim kasneje.")
        return None

    return data


def points_in_tb(start, end):
    """Najmanjše število točk med price in sun_percent na assetu v [start, end)."""
    r = thingsboard_send_data._request(
        "GET", f"/api/plugins/telemetry/ASSET/{ASSET_ID}/values/timeseries",
        params={"keys": "price,sun_percent", "startTs": int(start.timestamp() * 1000),
                "endTs": int(end.timestamp() * 1000) - 1, "limit": 1000, "agg": "NONE"}).json()
    return min(len(r.get("price", [])), len(r.get("sun_percent", [])))


def send_if_missing(start, lat, lng, tomorrow=False):
    """Pošlje dan, če v TB nima vseh 15-min točk (price in sun_percent). Vrne True, ko je dan popoln."""
    end = start + pd.DateOffset(days=1)  # koledarski dan (23/25 h ob premiku ure)
    n_slots = int((end - start).total_seconds() // 900)  # 92/96/100 (premik ure)
    have = points_in_tb(start, end)
    if have >= n_slots:
        print(f"{start.date()}: v TB že {have}/{n_slots}.")
        return True
    print(f"{start.date()}: v TB {have}/{n_slots}, pošiljam.")
    try:
        data = get_tomorrow_prices_json(start, end) if tomorrow else get_prices_json(start, end)
    except Exception as e:
        print(f"NAPAKA {start.date()}: cen ni mogoče dobiti: {e}")
        return False
    if data is None:
        return False
    try:
        send_day(start, end, lat, lng, data)
    except Exception as e:  # sonce za pretekle dni morda ni na voljo – cene vseeno pošlji
        print(f"NAPAKA {start.date()}: send_day ({e}), pošiljam samo cene.")
        thingsboard_send_data.send_tb_asset(to_data_points(data), ASSET_ID)
    time.sleep(1)  # TB shrani asinhrono
    have = points_in_tb(start, end)
    print(f"{start.date()}: zdaj v TB {have}/{n_slots}.")
    return have >= n_slots


def main(lat=46.0569, lng=14.5058, backfill_days=BACKFILL_DAYS):
    """Dopolni zadnjih `backfill_days` dni, pošlje današnje in (po 12:00) jutrišnje cene.

    Vrne True, ko so vsi dnevi (tudi jutrišnji, če je že po 12:00) v TB popolni.
    """
    now = pd.Timestamp.now(tz="Europe/Ljubljana")
    today = now.normalize()
    ok = True
    for i in range(backfill_days, -1, -1):  # ... predvčerajšnjim, včeraj, danes
        ok &= send_if_missing((today - pd.Timedelta(days=i)).normalize(), lat, lng)

    if now.hour < TOMORROW_CHECK_HOUR:
        print(f"Pred {TOMORROW_CHECK_HOUR}:00 cene za jutri še niso objavljene.")
        return ok
    ok &= send_if_missing((today + pd.Timedelta(days=1)).normalize(), lat, lng, tomorrow=True)
    return ok


if __name__ == "__main__":
    # Izhodna koda 1, ko kak dan ni popoln (daily_jobs takrat poskusi znova).
    raise SystemExit(0 if main() else 1)


#Optimize-VHD -Path "D:...\data_disk.vhdx" -Mode Full