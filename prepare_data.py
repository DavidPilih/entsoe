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
from config import (db_connect, device_settings, fetch_device_id, leave_day, measure_device_name,
                    price_cache_path, to_ms)

from graph import graph_plot
from algo import optimize_energy



def in_workday_window(ts, start_hour, end_hour):
    """Ali je ts med delavnikom (ne vikend, ne praznik) od start_hour do end_hour."""
    from client import is_slovenian_holiday  # tu, da ni krožnega uvoza
    workday = ts.weekday() < 5 and not is_slovenian_holiday(ts.date())
    return workday and start_hour <= ts.hour < end_hour


def fixed_buy_prices(timestamps, fixed):
    """Fiksne cene [EUR/MWh]: high med delavniki od high_from do high_to, sicer low.

    Vikendi in prazniki so ves dan low. fixed = devices.json "fixed_marsi".
    """
    return [float(fixed['high'] if in_workday_window(ts, fixed['high_from'], fixed['high_to'])
                  else fixed['low']) for ts in timestamps]


def control_regimes(unique_id, timestamps, control):
    """(režim po intervalih, ali je dan dopust po intervalih) – widget Režimi, rezerva devices.json."""
    from client import load_regimes, temporary_regime, trading_regime  # tu, da ni krožnega uvoza
    regimes = load_regimes(unique_id) if unique_id else {}
    days = {ts.date() for ts in timestamps}
    regime = {day: trading_regime(control, regimes, day) for day in sorted(days)}
    # Obdobje iz dela widgeta "Kolektivni dopust" pomeni zaprt objekt, enako kot control "leave".
    leave = {day: leave_day(control, day) or temporary_regime(regimes, day) is not None for day in days}
    return [regime[ts.date()] for ts in timestamps], [leave[ts.date()] for ts in timestamps]


def solar_energy_limits(timestamps, sell_prices, solar_kw, loads, active, capacity, energy, min_energy,
                        max_energy, reserve_pct):
    """Največja energija baterije [kWh] ob začetku intervala, da ostane prostor za sonce, ko je oddaja v izgubi.

    Za vsak interval z zaslužkom oddaje < 0 in napovedanim viškom sonca: prostor = napovedan višek vseh takih
    intervalov do konca dneva + reserve_pct % kapacitete za vsako tako uro. Drugje None (ni omejitve).
    Če je izračun že znotraj teh ur, energije, ki je v bateriji, in napovedanega sonca ne štejemo kot prekoračitev.
    """
    limits = [None] * len(timestamps)
    hours = 0.25
    surplus = [max(0., s - l) for s, l in zip(solar_kw, loads)]
    windows = {}
    for i, ts in enumerate(timestamps):
        if active[i] and sell_prices[i] < 0 and surplus[i] > 0:
            windows.setdefault(ts.date(), []).append(i)
    first = next((i for i, a in enumerate(active) if a), None)
    for window in windows.values():
        room = 0.
        for i in reversed(window):
            room += surplus[i] * hours + reserve_pct / 100 * capacity * hours
            limits[i] = max(min_energy, max_energy - room)
        if window[0] == first:
            reached = energy
            for i in window:
                limits[i] = max(limits[i], min(max_energy, reached))
                reached += surplus[i] * hours
    return limits


def control_limits(timestamps, control, regimes=None):
    """Deplast-način (devices.json "control", spot cene): (no_export po intervalih, export_limit, sell_fee).

    workday_no_export: med delavniki zero export, ob vikendih in praznikih nakup/prodaja
    z oddajo na pragu največ export_limit_kw (npr. 175). V režimih trgovanja je oddaja dovoljena vsak dan.
    regimes: režim po intervalih (control_regimes); None = samo devices.json "regime_periods".
    sell_fee: seznam stroškov oddaje po intervalih (sell_fees).
    """
    if not control:
        return False, None, 0.
    from client import NORMAL_REGIME, configured_regime  # tu, da ni krožnega uvoza
    if regimes is None:
        regimes = [configured_regime(control, ts.date()) for ts in timestamps]
    no_export = ([in_workday_window(ts, 0, 24) and regime == NORMAL_REGIME
                  for ts, regime in zip(timestamps, regimes)]
                 if control.get('workday_no_export') else bool(control.get('no_export', False)))
    limit = control.get('export_limit_kw')
    return no_export, None if limit is None else float(limit), sell_fees(timestamps, control)


def export_allowed_mask(prices, control):
    """Ali sme baterija oddajati v omrežje, po intervalih (control "export_min_price_eur_mwh").

    Intersocks: prodaja samo v četrturah z BSP vsaj 250 EUR/MWh, sicer samo lastna raba.
    Brez nastavitve None = brez te omejitve (Deplast)."""
    threshold = (control or {}).get('export_min_price_eur_mwh')
    return None if threshold is None else [price >= float(threshold) for price in prices]


def sell_fees(timestamps, control):
    """Strošek oddaje [EUR/MWh] za vsak interval po njegovem datumu.

    control "sell_fee_periods": [{"from", "to", "fee"}] (datuma vključno, urejeno po času). Brez obdobij velja
    sell_fee_eur_mwh. Za datum po koncu zadnjega obdobja velja zadnji znani strošek, z opozorilom v dnevniku."""
    default = float(control.get('sell_fee_eur_mwh', 0.))
    periods = control.get('sell_fee_periods') or []
    fees, expired = [], set()
    for ts in timestamps:
        day = ts.date().isoformat()
        started = [p for p in periods if p.get('from', '') <= day]
        if started and day > started[-1].get('to', '9999'):
            expired.add(day)
        fees.append(float(started[-1]['fee']) if started else default)
    if expired:
        print(f"OPOZORILO: za {min(expired)} ni cene oddaje (sell_fee_periods v devices.json); "
              f"uporabljam zadnjo znano: BSP − {fees[-1]:g} EUR/MWh.", flush=True)
    return fees


# Ure brez sonca (pozimi): takrat je neto odjem = poraba objekta.
DARK_HOURS = (*range(18, 24), *range(0, 7))


def leave_base_load(hourly_net):
    """Poraba objekta med dopustom [kW] = mediana urnih povprečij neto odjema v temi.

    hourly_net: [(lokalna ura, neto odjem kW)]. None, če je manj kot 6 temnih ur meritev."""
    dark = [net for hour, net in hourly_net if hour in DARK_HOURS]
    return max(0., float(pd.Series(dark).median())) if len(dark) >= 6 else None


def fetch_leave_net(unique_id, control, start):
    """Urna povprečja neto odjema (P_prag + P_HEE) zadnjih leave_load_hours (24) pred start: [(ura, kW)]."""
    keys = control.get('net_load_keys', ['P_prag_kW', 'P_HEE_kW'])
    begin = start - pd.Timedelta(hours=float(control.get('leave_load_hours', 24)))
    conn = db_connect(readonly=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout = '60s'")
            cur.execute('SELECT floor(t.ts / 3600000), kd.key, avg(coalesce(t.dbl_v, t.long_v)) FROM ts_kv t '
                        'JOIN key_dictionary kd ON kd.key_id = t."key" JOIN device d ON d.id = t.entity_id '
                        'WHERE d.name = %s AND kd.key = ANY(%s) AND t.ts >= %s AND t.ts < %s GROUP BY 1, 2',
                        (measure_device_name(unique_id), list(keys), to_ms(begin), to_ms(start)))
            hours = {}
            for hour, key, value in cur.fetchall():
                if value is not None:
                    hours.setdefault(int(hour), {})[key] = float(value)
    finally:
        conn.close()
    return [(pd.Timestamp(hour * 3_600_000, unit='ms', tz='UTC').tz_convert('Europe/Ljubljana').hour, sum(v.values()))
            for hour, v in sorted(hours.items()) if len(v) == len(keys)]


def replace_leave_load(unique_id, timestamps, active, loads, control, progress, leave_days=None):
    """V intervalih dopusta napoved porabe (povprečje delovnih dni) zamenja z izmerjeno osnovno porabo."""
    if leave_days is None:
        leave_days = [leave_day(control, ts.date()) for ts in timestamps]
    leave = [is_active and is_leave for is_active, is_leave in zip(active, leave_days)]
    if not any(leave):
        return loads
    start = pd.Timestamp(timestamps[active.index(True)], tz='Europe/Ljubljana')
    try:
        base = leave_base_load(fetch_leave_net(unique_id, control, start))
    except Exception as exc:
        progress(f"Dopust: meritev porabe ni bilo mogoče prebrati ({type(exc).__name__}); uporabim napoved.")
        return loads
    if base is None:
        progress("Dopust: premalo meritev porabe; uporabim napoved.")
        return loads
    progress(f"Dopust: namesto napovedi uporabim izmerjeno osnovno porabo {base:.1f} kW.")
    return [base if is_leave else load for load, is_leave in zip(loads, leave)]


def peak_penalties(timestamps, fixed):
    """Kazen za odjem² med delavniki od peak_from do peak_to ("peak_penalty"), drugje 0."""
    penalty = float(fixed.get('peak_penalty', 0))
    return [penalty if in_workday_window(ts, fixed['peak_from'], fixed['peak_to']) else 0.
            for ts in timestamps]


def replace_night_load(timestamps, active, loads, fixed, measured_kw):
    """Ponoči (polnjenje) namesto napovedi porabe uporabi izmerjeno porabo zadnje ure.

    Velja samo za zaporedne aktivne nočne intervale od začetka izračuna naprej (to noč), in samo,
    če se izračun začne ponoči: podnevi izmerjena poraba ne pove nič o naslednji noči.
    Setpoint pri polnjenju = poraba + polnjenje, zato je s tem pravilen tudi, ko je napoved previsoka.
    """
    from algo_marsi import is_night
    first = next((i for i, a in enumerate(active) if a), None)
    if measured_kw is None or first is None or not is_night(timestamps[first], fixed):
        return loads
    result = list(loads)
    i = first
    while i < len(result) and active[i] and is_night(timestamps[i], fixed):
        result[i] = measured_kw
        i += 1
    return result


def fetch_measured_average(device_id, key, start, end):
    """Povprečje meritve [kW] med start in end (ts_kv); None, če ni podatkov."""
    conn = db_connect(readonly=True)
    try:
        with conn.cursor() as cur:
            cur.execute('SELECT avg(coalesce(t.dbl_v, t.long_v)) FROM ts_kv t '
                        'JOIN key_dictionary kd ON kd.key_id = t."key" '
                        'WHERE t.entity_id = %s AND kd.key = %s AND t.ts >= %s AND t.ts < %s',
                        (device_id, key, to_ms(start), to_ms(end)))
            row = cur.fetchone()
    finally:
        conn.close()
    return None if row is None or row[0] is None else max(0., float(row[0]))


def clip_ratio(measured_kw, forecast_kw, low, high):
    """Razmerje izmerjena ÷ napovedana poraba, omejeno na [low, high]; None, če ni podatkov."""
    if measured_kw is None or not forecast_kw or forecast_kw <= 0:
        return None
    return min(high, max(low, measured_kw / forecast_kw))


def auto_window_start(start, auto):
    """Začetek okna za razmerje: zadnjih window_hours (npr. 1,5 h, hitreje sledi spremembam),
    a ne pred from_hour (6h). Brez window_hours ali z manj kot 30 min v oknu: od from_hour."""
    day_start = start.normalize() + pd.Timedelta(hours=auto.get('from_hour', 6))
    window = auto.get('window_hours')
    if window:
        window_start = max(day_start, start - pd.Timedelta(hours=window))
        if start - window_start >= pd.Timedelta(minutes=30):
            return window_start
    return day_start


def auto_load_factor(unique_id, start, auto, progress):
    """Samodejni faktor porabe: povprečje izmerjene porabe danes od from_hour do start
    ÷ povprečje napovedi za iste 15-min intervale. None, če je prezgodaj (< 30 min podatkov)."""
    day_start = auto_window_start(start, auto)
    if start - day_start < pd.Timedelta(minutes=30):
        return None
    device_id = fetch_device_id(unique_id)
    past = list(pd.date_range(day_start, start, freq="15min", inclusive="left"))
    forecast = fetch_consumption_forecast(device_id, past)
    measured = fetch_measured_average(device_id, auto.get('measured_load_key', 'P_objekt_kW'), day_start, start)
    ratio = clip_ratio(measured, sum(forecast) / len(forecast), auto.get('min', 0.8), auto.get('max', 1.5))
    if ratio is not None:
        progress(f"Samodejni faktor porabe: izmerjeno {measured:.1f} / napoved {sum(forecast) / len(forecast):.1f} kW "
                 f"od {day_start:%H:%M} -> {ratio:.2f}.")
    return ratio


def early_charge_mask(timestamps, fixed):
    """Ponoči od charge_from (npr. 22h) do high_from (6h) naj pri enaki ceni polni čim prej."""
    start = fixed.get('charge_from')
    if start is None:
        return None
    return [ts.hour >= start or ts.hour < fixed['high_from'] for ts in timestamps]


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


def fixed_prices(day, include_next_day, fixed):
    """Kot load_prices, a s fiksnimi cenami VT/MT in brez prenosa BSP."""
    # Lokalni čas brez časovnega pasu, enako kot load_price_data (Excel cache).
    start = day.tz_localize(None)
    days = 2 if include_next_day else 1
    timestamps = list(pd.date_range(start, start + pd.DateOffset(days=days), freq="15min",
                                    inclusive="left"))
    n_today = 96
    return list(zip(timestamps, fixed_buy_prices(timestamps, fixed))), n_today, include_next_day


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


def grid_setpoint(order, empty_soc=None, idle_setpoint=None, full_soc=1.):
    """(operation, setpoint na števcu omrežje–objekt v kW; + odjem, − oddaja).

    idle: baterija miruje, števec ni reguliran (None).
    charging: polnjenje iz omrežja, setpoint = načrtovan odjem na števcu.
    discharging: praznjenje z oddajo, setpoint = načrtovana oddaja (negativno).
    self_consumption: vse ostalo – setpoint = načrtovan odjem (delno praznjenje, npr. +30 kW),
      0 samo, ko baterija pokrije vso porabo ali polni iz sonca. 0 pri delnem praznjenju bi bateriji
      ukazal pokriti vso porabo in jo prezgodaj izpraznil.
    empty_soc (neobvezno): baterija miruje in je prazna (SOC ≤ empty_soc) → self_consumption 0
      (BMS ne prazni, sončni presežek gre v baterijo).
    idle_setpoint (neobvezno): pri mirovanju POLNE baterije (SOC ≥ full_soc) pošlji to število namesto
      None (krmilnik ob None obdrži zadnjo vrednost); visok setpoint (npr. 186) polne baterije ne premakne.
      Delno polna baterija v mirovanju dobi napovedan odjem (baterija ~0), ker bi jo 186 polnil iz omrežja.
    """
    if order.get("self_use"):  # kolektivni dopust (algo_marsi, leave)
        return "self_consumption", 0.0
    battery, grid = order["battery_kw"], round(order["grid_kw"], 3)
    if abs(battery) <= 1e-6:
        if empty_soc is not None and order["soc"] <= empty_soc + 1e-3:
            return "self_consumption", 0.0
        if idle_setpoint is None:
            return "idle", None
        return "idle", float(idle_setpoint) if order["soc"] >= full_soc - 1e-3 else max(grid, 0.0)
    if battery > 0 and grid > 0:
        return "charging", grid
    if battery < 0 and grid < 0:
        return "discharging", grid
    return "self_consumption", max(grid, 0.0)


def build_schedule(orders, from_dt, empty_soc=None, idle_setpoint=None, full_soc=1.):
    """Urnik za bazo od from_dt naprej: +delež polnjenje, −delež praznjenje, 0 mirovanje."""
    sign = {"buy": 1, "sell": -1}
    return [
        {"timestamp": order["time"],
         "value": sign[order["order"]] * order["energy_fraction"] if order["order"] in sign else 0,
         **dict(zip(("operation", "grid_setpoint_kw"), grid_setpoint(order, empty_soc, idle_setpoint, full_soc)))}
        for order in orders
        if pd.Timestamp(order["time"], tz="Europe/Ljubljana") >= from_dt
    ]


def main(capacity, power, minimum_profit, date, lat, lng, from_time, soc, include_next_day: bool = True, use_sun_data: bool = False, *, margin: float, sun_factor: float = 1.2, min_soc: float = 0, max_soc: float = 1, use_consumption=False, unique_id=None, graph_parameters=None, manual_schedule=None, render_graph=True, sell_margin=None):
    # sun_factor ostane samo zaradi združljivosti s client_params.py; ne uporablja se.
    started = time.perf_counter()
    def progress(message):
        print(f"[prepare_data +{time.perf_counter() - started:.2f}s] {message}", flush=True)

    progress("Preverjam vhodne podatke ...")
    capacity, power, minimum_profit, soc, min_soc, max_soc = validate_inputs(
        capacity, power, minimum_profit, soc, min_soc, max_soc,
        margin, use_sun_data, use_consumption)
    if sell_margin is not None and (isinstance(sell_margin, bool) or not isinstance(sell_margin, (int, float))
                                    or not 0 <= sell_margin <= 1):
        raise ValueError("sell_margin mora biti število med 0 in 1.")

    from_hour, from_minute = from_time.split(":")
    from_t = int(from_hour) * 4 + int(from_minute) // 15
    day = pd.Timestamp(date, tz="Europe/Ljubljana")

    # Fiksne cene VT/MT (devices.json "fixed_marsi") za nakup in oddajo, brez marž;
    # takrat BSP (Energy-Charts/ENTSO-E) ni potreben, intervale ustvarimo sami.
    fixed = device_settings(unique_id).get('fixed_marsi') if unique_id else None
    if fixed:
        combined, n_today, have_tomorrow = fixed_prices(day, include_next_day, fixed)
        progress(f"Nakup in oddaja po fiksnih cenah: VT {fixed['high']} / MT {fixed['low']} EUR/MWh.")
        sell_margin = 0.
    else:
        combined, n_today, have_tomorrow = load_prices(day, include_next_day, progress)
    timestamps = [ts for ts, _ in combined]
    prices_all = [price for _, price in combined]
    trade_mask = [i >= n_today or ts.hour * 4 + ts.minute // 15 >= from_t
                  for i, ts in enumerate(timestamps)]

    solar, sun_percent = None, [0] * len(combined)
    if use_sun_data:
        solar, sun_percent = load_solar(unique_id, lat, lng, day, have_tomorrow, timestamps, progress)
    # solar_factor (devices.json): koliko napovedane idealne proizvodnje elektrarna dejansko da (npr. 0.8).
    settings = device_settings(unique_id) if unique_id else {}
    factor = float(settings.get('solar_factor', 1.))
    if solar and settings.get('solar_calibration'):
        # Samodejno iz meritev zadnjih dni (solar_calibration.py); solar_factor je rezerva.
        from solar_calibration import solar_factor
        factor = solar_factor(unique_id, lat, lng, solar['rated_power_kw'], factor)
        progress(f"Faktor sonca iz meritev: {factor:.2f}.")
    solar_kw = [solar['rated_power_kw'] * percent / 100 * factor if solar else 0. for percent in sun_percent]

    loads = (load_consumption(unique_id, timestamps, trade_mask, progress)
             if use_consumption else [0.] * len(combined))
    if fixed and fixed.get('night_use_measured_load') and use_consumption and any(trade_mask):
        # Ponoči: izmerjena poraba zadnje ure namesto napovedi (napoved je ponoči lahko močno previsoka).
        first = trade_mask.index(True)
        start = pd.Timestamp(timestamps[first], tz="Europe/Ljubljana")
        try:
            measured = fetch_measured_average(fetch_device_id(unique_id),
                                              fixed.get('measured_load_key', 'P_objekt_kW'),
                                              start - pd.Timedelta(hours=1), start)
        except Exception as exc:
            measured = None
            progress(f"Izmerjene porabe ni bilo mogoče prebrati ({type(exc).__name__}); uporabim napoved.")
        replaced = replace_night_load(timestamps, trade_mask, loads, fixed, measured)
        if replaced is not loads:  # izpis samo, ko je bila izmerjena poraba res uporabljena
            progress(f"Ponoči uporabim izmerjeno porabo zadnje ure: {measured:.1f} kW.")
        loads = replaced
    # Deplast (devices.json "control"): režim po dnevih (widget Režimi ali devices.json).
    control = None if fixed else settings.get('control')
    regimes, leave_days = control_regimes(unique_id, timestamps, control) if control else (None, None)
    if control and use_consumption:
        loads = replace_leave_load(unique_id, timestamps, trade_mask, loads, control, progress, leave_days)
    load_factor = float(fixed.get('load_factor', 1.)) if fixed else 1.
    if fixed and use_consumption:
        # load_factor (devices.json fixed_marsi): napoved porabe čez dan (high_from–peak_to) × faktor.
        # auto_load_factor: za danes samodejno razmerje izmerjeno/napovedano od from_hour (6h) do zdaj;
        # pred tem (ali brez podatkov) in za jutri velja fiksni load_factor.
        lo, hi = fixed.get('high_from', 6), fixed.get('peak_to', 15)
        today_factor = load_factor
        auto = fixed.get('auto_load_factor') or {}
        if auto.get('enabled') and any(trade_mask):
            start = pd.Timestamp(timestamps[trade_mask.index(True)], tz="Europe/Ljubljana")
            try:
                ratio = auto_load_factor(unique_id, start, auto, progress)
            except Exception as exc:
                ratio = None
                progress(f"Samodejnega faktorja porabe ni bilo mogoče izračunati ({type(exc).__name__}); "
                         f"uporabim {load_factor}.")
            if ratio is not None:
                today_factor = ratio
        today = pd.Timestamp(timestamps[0]).date()
        loads = [load * (today_factor if ts.date() == today else load_factor) if lo <= ts.hour < hi else load
                 for load, ts in zip(loads, timestamps)]
        if today_factor != 1. or load_factor != 1.:
            progress(f"Napoved porabe {lo}–{hi}h × {today_factor:.2f} danes, × {load_factor} jutri.")
    if not combined:
        raise ValueError('Manjkajo podatki cen.')

    # Ročni urnik: deleži baterije po Unix času v ms.
    manual = ([manual_schedule.get(to_ms(ts), 0.) for ts in timestamps]
              if manual_schedule is not None else None)
    if fixed and fixed.get('algo') == 'marsi':
        # Marsigroup: manual = setpoint na pragu [kW], upošteva ga BHEE_simon_MQTT; urnik ostane avtomatski.
        manual = None
    progress("Začenjam optimizacijo baterije ...")
    # Brez fixed_marsi: nakup = BSP × (1 + margin), oddaja = BSP s sell_margin.
    buy_prices = prices_all if fixed else None
    peak = peak_penalties(timestamps, fixed) if fixed else None
    charge_limit = fixed.get('charge_grid_limit_kw') if fixed else None
    # Polnjenje z delom nazivne moči (npr. 0.6 → 60 %), ponoči čim prej, nato čaka.
    frac = fixed.get('charge_power_frac') if fixed else None
    charge_power_limit = frac * power if frac is not None else None
    early = early_charge_mask(timestamps, fixed) if fixed else None
    no_export = bool(fixed.get('no_export')) if fixed else False
    # Deplast (devices.json "control"): spot cene, zero export med delavniki, meja oddaje ob vikendih.
    solar_only = energy_limits = sell_prices = export_allowed = None
    export_limit, sell_fee, grid_charge_cost = None, 0., 0.
    if control:
        no_export, export_limit, sell_fee = control_limits(timestamps, control, regimes)
        if control.get('charge_grid_limit_kw') is not None:
            charge_limit = float(control['charge_grid_limit_kw'])
        if control.get('charge_power_frac') is not None:
            charge_power_limit = float(control['charge_power_frac']) * power
        grid_charge_cost = float(control.get('grid_charge_cost_eur_mwh', 0.))
        progress(f"Režim control: zero export med delavniki={bool(control.get('workday_no_export'))}, "
                 f"meja oddaje {export_limit} kW, oddaja = BSP − {'/'.join(f'{fee:g}' for fee in sorted(set(sell_fee)))} EUR/MWh, "
                 f"polnjenje iz omrežja + {grid_charge_cost:g} EUR/MWh.")
        from client import TRADE_SOLAR_REGIME
        progress("Režim po dnevih: " + ", ".join(
            f"{day:%d.%m.} {regime}" for day, regime in dict(zip([ts.date() for ts in timestamps], regimes)).items()) + ".")
        solar_only = [regime == TRADE_SOLAR_REGIME for regime in regimes]
        sell_prices = [price - fee for price, fee in zip(prices_all, sell_fee)]
        # Ko je oddaja v izgubi: baterija ne prazni v omrežje, pred takimi sončnimi urami pusti prostor.
        blocked = no_export if isinstance(no_export, list) else [no_export] * len(timestamps)
        no_export = [stop or sell < 0 for stop, sell in zip(blocked, sell_prices)]
        export_allowed = export_allowed_mask(prices_all, control)
        if export_allowed is not None:
            no_export = [stop or not allowed for stop, allowed in zip(no_export, export_allowed)]
            progress(f"Oddaja iz baterije samo pri BSP ≥ {control['export_min_price_eur_mwh']:g} EUR/MWh: "
                     f"{sum(export_allowed)} od {len(export_allowed)} četrtur, sicer samo lastna raba.")
        reserve = float(control.get('solar_reserve_pct_per_hour', 0.))
        energy_limits = solar_energy_limits(timestamps, sell_prices, solar_kw, loads, trade_mask, capacity,
                                            soc * capacity, min_soc * capacity, max_soc * capacity, reserve)
        if any(limit is not None for limit in energy_limits):
            index = next(i for i, limit in enumerate(energy_limits) if limit is not None)
            progress(f"Oddaja v izgubi ob soncu od {timestamps[index]:%d.%m. %H:%M}: baterija naj ima takrat največ "
                     f"{energy_limits[index] / capacity * 100:.0f} % (višek sonca + {reserve:g} % na uro).")
    trade_data = [{"time": ts.isoformat(), "price": price} for ts, price in combined]
    if fixed and fixed.get('algo') == 'marsi' and manual is None:
        # Enostaven algoritem (algo_marsi.py): ponoči polni, 6–14 prazni z ravnim odjemom.
        from algo_marsi import optimize_marsi
        from client import is_leave, load_regimes  # tu, da ni krožnega uvoza
        regimes = load_regimes(unique_id) if unique_id else {}
        leave = [is_leave(regimes, ts, fixed.get('charge_from', 22)) for ts in timestamps]
        if any(leave):
            progress("Kolektivni dopust: samo iz sonca, brez nočnega polnjenja iz omrežja.")
        orders = optimize_marsi(trade_data, timestamps, capacity, power, soc, min_soc, max_soc,
                                solar_kw, loads, margin, minimum_profit, trade_mask,
                                sell_margin, buy_prices, fixed, leave)
    else:
        orders = optimize_energy(trade_data, capacity, power, soc, min_soc, max_soc,
                                 solar_kw, loads, margin, minimum_profit, active=trade_mask,
                                 manual=manual, sell_margin=sell_margin, buy_prices=buy_prices,
                                 peak_penalty=peak, charge_grid_limit=charge_limit,
                                 charge_power_limit=charge_power_limit, early_charge=early,
                                 no_export=no_export, export_limit=export_limit, sell_fee=sell_fee,
                                 grid_charge_cost=grid_charge_cost, solar_only=solar_only,
                                 energy_limits=energy_limits)
    progress("Optimizacija baterije končana.")
    for order, percent in zip(orders, sun_percent):
        order['sun_percent'] = percent
    if sell_prices:
        for order, sell in zip(orders, sell_prices):
            order['sell_price'] = float(sell)   # za deplast_service: < 0 pomeni oddajo v izgubi
    if export_allowed is not None:
        for order, allowed in zip(orders, export_allowed):
            order['export_allowed'] = allowed

    # Marsigroup (fixed_marsi): prazna → self_consumption 0, mirovanje → idle_setpoint_kw namesto None.
    empty_soc = min_soc if fixed and fixed.get('empty_zero_setpoint') else None
    idle_setpoint = fixed.get('idle_setpoint_kw') if fixed else None
    database_data = build_schedule(orders, pd.Timestamp(f"{date} {from_time}", tz="Europe/Ljubljana"),
                                   empty_soc, idle_setpoint, max_soc)
    result = {
        'energy_balance': [o for o, active in zip(orders, trade_mask) if active],
        'solar_device': solar,
    }

    if render_graph:
        progress("Rišem graf ...")
        intervals_needed = capacity / power * 4
        tomorrow = day + pd.DateOffset(days=1) if have_tomorrow else None
        # Ime naprave v imenu datoteke: Deplast in Marsigroup imata oba intervals_8.6 in bi se prepisovala.
        device_tag = f"{unique_id.replace('/', '_')}_" if unique_id else ""
        filename_png = (f"graph_imgs/{device_tag}intervals_{intervals_needed}_minprofit_{minimum_profit}"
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
                "margin": margin, "sell_margin": sell_margin, "fixed_marsi": fixed,
                "use_consumption": use_consumption,
                "use_sun_data": use_sun_data, "solar": solar,
                **(graph_parameters or {}),
            },
        )
        progress("Graf končan.")

    progress("Priprava podatkov končana.")
    return result, database_data


def bsp_cene_obdobje(od, do, datoteka):
    """BSP (SI) cene od 'od' do vključno 'do' z enim requestom, urna povprečja v CSV."""
    import requests
    url = "https://api.energy-charts.info/v2/price"
    r = requests.get(url, params={"bzn": "SI", "start": od, "end": do}, timeout=60)
    r.raise_for_status()
    data = r.json()

    cas = [d["timestamp"] for d in data["data"]]
    cena = [d["values"]["day_ahead_price"] for d in data["data"]]
    df = pd.DataFrame({"cas": pd.to_datetime(cas, utc=True), "cena": cena})
    print("Prenesenih cen:", len(df), "enota:", data.get("unit"), "resolucija:", data.get("resolution"))

    # urno povprečje po UTC urah, da ima 25. 10. uro 02:00 dvakrat
    df["ura_utc"] = df["cas"].dt.floor("h")
    urne = df.groupby("ura_utc").agg(cena=("cena", "mean"), n=("cena", "count")).reset_index()
    lokalno = urne["ura_utc"].dt.tz_convert("Europe/Ljubljana")
    urne["datum"] = lokalno.dt.strftime("%Y-%m-%d")
    urne["ura"] = lokalno.dt.strftime("%H:00")
    urne = urne[(urne["datum"] >= od) & (urne["datum"] <= do)]
    urne["cena"] = urne["cena"].round(2)
    urne[["datum", "ura", "cena", "n"]].to_csv(
        datoteka, sep=";", index=False, header=["datum", "ura", "cena (EUR/MWh)", "stevilo intervalov"])

    print("Shranjeno v", datoteka, "-", len(urne), "ur")
    print("Ure, ki nimajo 4 intervalov:", urne[urne["n"] != 4][["datum", "ura", "n"]].values.tolist())
    print("Prve ure:", urne[["datum", "ura", "cena"]].head(6).values.tolist())
    return urne


if __name__ == "__main__":

    try:

        bsp_cene_obdobje("2026-11-01", "2026-11-30", "cene_november.csv")
        raise SystemExit
        
        result = main(capacity=10, power=5, minimum_profit=10, date="2026-05-14", lat=46.8894, lng=15.458, from_time="00:00", soc="0.0", include_next_day=False, margin=0.1)
        print("uspelo")
    except Exception as e:
        print("neuspelo")
        print(traceback.format_exc())
