import pandas as pd
from pathlib import Path
import json
from typing import List, Tuple
import traceback
from api_client import scrap_data, get_sun_forecast
import time
from filelock import FileLock
import os
import math
from config import db_connect, device_settings, fetch_device_id, price_cache_path, to_ms

from graph import graph_plot
from algo import optimize_energy



# Ocena: 1000 W/m² pomeni polno razpoložljivo moč polnjenja.
SOLAR_REFERENCE_W_M2 = 1000.0

def fetch_solar_parameters(unique_id):
    """Vrne trenutno nazivno moč; ničlo ob communication.error nadomesti s 100 kW."""
    solar = device_settings(unique_id).get('solar')
    if not solar:
        raise ValueError(f'Manjka povezava sončne za hranilnik {unique_id!r} v devices.json.')
    solar_name, key = solar['device'], solar.get('rated_power', 'rated_power[kW]')
    solar_id = fetch_device_id(solar_name)
    conn = db_connect(readonly=True)
    try:
        with conn.cursor() as cur:
            cur.execute('SELECT t.dbl_v, t.long_v FROM ts_kv_latest t '
                        'JOIN key_dictionary kd ON kd.key_id=t."key" '
                        'WHERE t.entity_id=%s AND kd.key=%s LIMIT 1',
                        (solar_id, key))
            row = cur.fetchone()
    finally:
        conn.close()
    value = (row[0] if row[0] is not None else row[1]) if row else None
    if value is None or isinstance(value, bool):
        raise ValueError(f'Manjka veljaven {key} za {solar_name}.')
    try:
        value = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f'Manjka veljaven {key} za {solar_name}.') from exc
    if not math.isfinite(value) or value < 0:
        raise ValueError(f'Manjka veljaven {key} za {solar_name}.')
    if value == 0:
        value = 100.0
        print(f'{key} za {solar_name} je 0; uporabljam nadomestno moč 100 kW.', flush=True)
    return dict(device_id=str(solar_id), name=solar_name, rated_power_kw=value)


def fetch_consumption_forecast(device_id, timestamps):
    if not timestamps:
        return []
    expected = [to_ms(timestamp) for timestamp in timestamps]
    conn = db_connect(readonly=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout = '60s'")
            cur.execute(
                'SELECT t.ts, t.dbl_v, t.long_v FROM ts_kv t '
                'JOIN key_dictionary kd ON kd.key_id=t."key" '
                'WHERE t.entity_id=%s AND kd.key=%s AND t.ts >= %s AND t.ts <= %s',
                (device_id, "forecast_consumption[kW]", min(expected), max(expected)),
            )
            values = {
                int(ts): dbl if dbl is not None else lng
                for ts, dbl, lng in cur.fetchall()
            }
    finally:
        conn.close()

    result = []
    for timestamp in expected:
        value = values.get(timestamp)
        if (isinstance(value, bool) or not isinstance(value, (float, int))
                or not math.isfinite(value)):
            readable = pd.Timestamp(timestamp, unit="ms", tz="UTC").isoformat()
            raise ValueError(
                f"Manjka veljaven forecast_consumption[kW] za {readable}."
            )
        result.append(max(0.0, float(value)))
    return result


def solar_percentages(forecast, timestamps):
    radiation = pd.to_numeric(forecast["shortwave_radiation"], errors="coerce")
    # Open-Meteo podaja povprečje PRETEKLE ure; 13:00 velja za 12:00–13:00.
    hour_starts = pd.to_datetime(forecast["time"]) - pd.Timedelta(hours=1)
    hourly = pd.Series(radiation.to_numpy(), index=hour_starts)
    values = hourly.reindex(pd.DatetimeIndex(timestamps).floor("h"))
    if values.isna().any():
        raise ValueError("Sončna napoved ne vsebuje veljavnega obsevanja za vse intervale.")
    return (values.clip(lower=0, upper=SOLAR_REFERENCE_W_M2)
            / SOLAR_REFERENCE_W_M2 * 100).round().astype(int).tolist()


def load_price_data(filename: str, start: pd.Timestamp, end: pd.Timestamp) -> List[Tuple[pd.Timestamp, float]]:
    filepath = Path(filename)
    lock_path = filename + ".lock"

    if not filepath.exists():
        scrap_data(filename, start, end)

    with FileLock(lock_path, timeout=60):
        df = pd.read_excel(filename)
        df["time"] = pd.to_datetime(df["time"])

    start_local = start.tz_localize(None)
    end_local = end.tz_localize(None)
    df = df[(df["time"] >= start_local) & (df["time"] < end_local)]

    return [(row["time"], float(row["price"])) for _, row in df.iterrows()]


def validate_inputs(capacity, power, minimum_profit, soc, min_soc, max_soc,
                    margin, use_sun_data, use_consumption):
    """Preveri vhodne podatke in vrne številke kot float (soc omejen na [min_soc, max_soc])."""
    if not isinstance(use_consumption, bool):
        raise ValueError('use_consumption mora biti boolean.')
    if isinstance(margin, bool) or not isinstance(margin, (int, float)) or not 0 <= margin <= 1:
        raise ValueError("margin mora biti število med 0 in 1 (0.1 = 10 %).")
    if not isinstance(use_sun_data, bool):
        raise ValueError("use_sun_data mora biti boolean.")
    if isinstance(min_soc, bool) or isinstance(max_soc, bool):
        raise ValueError("min_soc in max_soc morata biti števili med 0 in 1.")

    values = [float(v) for v in (capacity, power, minimum_profit, soc, min_soc, max_soc)]
    capacity, power, minimum_profit, soc, min_soc, max_soc = values
    if not all(math.isfinite(value) for value in values):
        raise ValueError("Številčni parametri morajo biti končne vrednosti.")
    if capacity <= 0 or power <= 0 or not 0 <= soc <= 1:
        raise ValueError("Kapaciteta in moč morata biti pozitivni, SOC pa med 0 in 1.")
    if not 0 <= min_soc <= max_soc <= 1:
        raise ValueError("Veljati mora 0 <= min_soc <= max_soc <= 1.")
    soc = min(max(soc, min_soc), max_soc)
    return capacity, power, minimum_profit, soc, min_soc, max_soc


def load_prices(day, include_next_day, progress):
    """Vrne (cene, število današnjih intervalov, ali so jutrišnje cene)."""
    tomorrow = day + pd.DateOffset(days=1)
    progress("Pridobivam današnje cene ...")
    data_today = load_price_data(price_cache_path(day), day, tomorrow)
    progress(f"Današnje cene pripravljene ({len(data_today)} intervalov).")

    data_tomorrow = []
    if include_next_day:
        progress("Pridobivam jutrišnje cene ...")
        try:
            data_tomorrow = load_price_data(price_cache_path(tomorrow), tomorrow,
                                            day + pd.DateOffset(days=2))
        except Exception:
            data_tomorrow = []
        progress(f"Jutrišnje cene: {'na voljo' if data_tomorrow else 'niso na voljo'}.")
    return data_today + data_tomorrow, len(data_today), bool(data_tomorrow)


def load_solar(unique_id, lat, lng, day, have_tomorrow, timestamps, progress):
    """Vrne (podatki elektrarne, sonce v % za vsak interval)."""
    progress("Berem povezavo in nazivno moč sončne ...")
    solar = fetch_solar_parameters(unique_id)
    progress(f"Sončna pripravljena: {solar['name']}.")
    forecast_end = day + pd.DateOffset(days=2 if have_tomorrow else 1)
    progress("Pridobivam vremensko napoved ...")
    forecast = get_sun_forecast(lat, lng, day.strftime("%Y-%m-%d"), forecast_end.strftime("%Y-%m-%d"))
    progress("Vremenska napoved prejeta; pretvarjam v 15-minutne intervale ...")
    sun_percent = solar_percentages(forecast, timestamps)
    progress("Sončna napoved pripravljena.")
    return solar, sun_percent


def load_consumption(unique_id, timestamps, active, progress):
    """Napoved porabe [kW] za aktivne intervale, 0 za ostale."""
    if not unique_id:
        raise ValueError('Pri use_consumption=true manjka unique_id naprave.')
    progress("Iščem napravo in berem napoved porabe ...")
    device_id = fetch_device_id(unique_id)
    active_times = [ts for ts, is_active in zip(timestamps, active) if is_active]
    values = iter(fetch_consumption_forecast(device_id, active_times))
    progress(f"Napoved porabe pripravljena ({len(active_times)} aktivnih intervalov).")
    return [next(values) if is_active else 0. for is_active in active]


def schedule_operation(order):
    """Tip intervala: praznjenje brez izvoza v omrežje (samo za porabo) je self_consumption."""
    if order["order"] == "buy":
        return "charging"
    if order["order"] == "sell":
        return "self_consumption" if order.get("grid_export_kw", 0.) <= 1e-6 else "discharging"
    return "idle"


def build_schedule(orders, from_dt):
    """Urnik za bazo od from_dt naprej: +delež polnjenje, −delež praznjenje, 0 mirovanje."""
    sign = {"buy": 1, "sell": -1}
    return [
        {"timestamp": order["time"],
         "value": sign[order["order"]] * order["energy_fraction"] if order["order"] in sign else 0,
         "operation": schedule_operation(order)}
        for order in orders
        if pd.Timestamp(order["time"], tz="Europe/Ljubljana") >= from_dt
    ]


def main(capacity, power, minimum_profit, date, lat, lng, from_time, soc, include_next_day: bool = True, use_sun_data: bool = False, *, margin: float, sun_factor: float = 1.2, min_soc: float = 0, max_soc: float = 1, use_consumption=False, unique_id=None, graph_parameters=None, manual_schedule=None, render_graph=True):
    # sun_factor ostane samo zaradi združljivosti s client_params.py; ne uporablja se.
    started = time.perf_counter()
    def progress(message):
        print(f"[prepare_data +{time.perf_counter() - started:.2f}s] {message}", flush=True)

    progress("Preverjam vhodne podatke ...")
    capacity, power, minimum_profit, soc, min_soc, max_soc = validate_inputs(
        capacity, power, minimum_profit, soc, min_soc, max_soc,
        margin, use_sun_data, use_consumption)

    from_hour, from_minute = from_time.split(":")
    from_t = int(from_hour) * 4 + int(from_minute) // 15
    day = pd.Timestamp(date, tz="Europe/Ljubljana")

    combined, n_today, have_tomorrow = load_prices(day, include_next_day, progress)
    timestamps = [ts for ts, _ in combined]
    prices_all = [price for _, price in combined]
    trade_mask = [i >= n_today or ts.hour * 4 + ts.minute // 15 >= from_t
                  for i, ts in enumerate(timestamps)]

    solar, sun_percent = None, [0] * len(combined)
    if use_sun_data:
        solar, sun_percent = load_solar(unique_id, lat, lng, day, have_tomorrow, timestamps, progress)
    solar_kw = [solar['rated_power_kw'] * percent / 100 if solar else 0. for percent in sun_percent]

    loads = (load_consumption(unique_id, timestamps, trade_mask, progress)
             if use_consumption else [0.] * len(combined))
    if not combined:
        raise ValueError('Manjkajo podatki cen.')

    # Ročni urnik: deleži baterije po Unix času v ms.
    manual = ([manual_schedule.get(to_ms(ts), 0.) for ts in timestamps]
              if manual_schedule is not None else None)
    progress("Začenjam optimizacijo baterije ...")
    trade_data = [{"time": ts.isoformat(), "price": price} for ts, price in combined]
    orders = optimize_energy(trade_data, capacity, power, soc, min_soc, max_soc,
                             solar_kw, loads, margin, minimum_profit, active=trade_mask,
                             manual=manual)
    progress("Optimizacija baterije končana.")
    for order, percent in zip(orders, sun_percent):
        order['sun_percent'] = percent

    database_data = build_schedule(orders, pd.Timestamp(f"{date} {from_time}", tz="Europe/Ljubljana"))
    result = {
        'energy_balance': [o for o, active in zip(orders, trade_mask) if active],
        'solar_device': solar,
    }

    if render_graph:
        progress("Rišem graf ...")
        intervals_needed = capacity / power * 4
        tomorrow = day + pd.DateOffset(days=1) if have_tomorrow else None
        filename_png = (f"graph_imgs/intervals_{intervals_needed}_minprofit_{minimum_profit}"
                        f"_date_{day:%Y-%m-%d}{'_2day' if have_tomorrow else ''}"
                        f"{'_sun' if use_sun_data else ''}.png")
        os.makedirs(Path(filename_png).parent, exist_ok=True)
        graph_plot(
            timestamps, prices_all, orders, day, filename_png,
            day_boundary=n_today if have_tomorrow else None,
            end_date=tomorrow, tomorrow_date=tomorrow,
            capacity=capacity, power=power, intervals_needed=intervals_needed,
            minimum_profit=minimum_profit, soc=soc, initial_position=intervals_needed * soc,
            from_time=from_time, include_next_day=include_next_day, use_sun_data=use_sun_data,
            min_soc=min_soc, max_soc=max_soc,
            parameters={
                "device": unique_id, "capacity[kWh]": capacity, "power[kW]": power,
                "soc[%]": soc * 100, "min_soc[%]": min_soc * 100, "max_soc[%]": max_soc * 100,
                "date": date, "start_time": from_time, "next_day": include_next_day,
                "latitude": lat, "longitude": lng, "minimum_profit": minimum_profit,
                "margin": margin, "use_consumption": use_consumption,
                "use_sun_data": use_sun_data, "solar": solar,
                **(graph_parameters or {}),
            },
        )
        progress("Graf končan.")

    progress("Priprava podatkov končana.")
    return result, database_data


if __name__ == "__main__":

    try:
        
        result = main(capacity=10, power=5, minimum_profit=10, date="2026-05-14", lat=46.8894, lng=15.458, from_time="00:00", soc="0.0", include_next_day=False, margin=0.1)
        print("uspelo")
    except Exception as e:
        print("neuspelo")
        print(traceback.format_exc())
