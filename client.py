import math
import os
import queue
import json
import time
from datetime import date, timedelta
from pathlib import Path
import pandas as pd
from psycopg2.extras import execute_values
from config import db_connect, device_settings, fetch_device_id, to_ms
from thingsboard_send_data import send_tb_device
from prepare_data import main

db_queue = queue.Queue()


def fetch_manual_schedule(device_id, start, end):
    """Prebere tudi ročne ukaze pred from_time, saj določajo lastništvo dneva."""
    conn = db_connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                'SELECT "timestamp", manual FROM device_energy_schedule '
                'WHERE device_id = %s AND manual IS NOT NULL '
                'AND "timestamp" >= %s AND "timestamp" < %s '
                'ORDER BY "timestamp"',
                (device_id, to_ms(start), to_ms(end)),
            )
            return {int(ts): value for ts, value in cur.fetchall()}
    finally:
        conn.close()


class NoRegimesError(ValueError):
    """Naprava nima atributa z režimi (ni napaka pri branju)."""


def fetch_device_regimes(device_id):
    conn = db_connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                'SELECT a.json_v, a.str_v FROM attribute_kv a '
                'JOIN key_dictionary kd ON kd.key_id = a.attribute_key '
                'WHERE a.entity_id = %s AND a.attribute_type = %s '
                'AND kd.key = %s ORDER BY a.last_update_ts DESC LIMIT 1',
                (device_id, 3, "device_energy_protocol"),
            )
            row = cur.fetchone()
    finally:
        conn.close()

    if row is None:
        raise NoRegimesError("Naprava nima shared atributa device_energy_protocol.")
    value = row[0] if row[0] is not None else row[1]
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError as exc:
            raise ValueError("Atribut device_energy_protocol ni veljaven JSON.") from exc
    if not isinstance(value, dict):
        raise ValueError("Atribut device_energy_protocol mora biti JSON objekt.")
    return value


def easter_sunday(year):
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    length = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * length) // 451
    month = (h + length - 7 * m + 114) // 31
    day = (h + length - 7 * m + 114) % 31 + 1
    return date(year, month, day)


def is_slovenian_holiday(target_date):
    fixed_holidays = {
        (1, 1), (1, 2), (2, 8), (4, 27), (5, 1), (5, 2),
        (6, 25), (8, 15), (10, 31), (11, 1), (12, 25), (12, 26),
    }
    easter = easter_sunday(target_date.year)
    movable_holidays = {easter, easter + timedelta(days=1), easter + timedelta(days=49)}
    return (target_date.month, target_date.day) in fixed_holidays or target_date in movable_holidays


def temporary_regime(regimes, target_date):
    """Režim iz obdobij po datumih (zacasno = kolektivni dopust) za ta dan; None, če ga ni."""
    date_key = target_date.isoformat()
    temporary = regimes.get("zacasno", [])
    if isinstance(temporary, list):
        for item in temporary:
            if (isinstance(item, dict) and item.get("datum") == date_key
                    and isinstance(item.get("rezim"), str) and item["rezim"]):
                return item["rezim"]
    return None


LEAVE_REGIME = "samooskrba"
REGIMES_CACHE_DIR = Path(__file__).with_name("cache") / "regimes"


def is_leave(regimes, ts, charge_from=22):
    """Ali ob lokalnem času ts velja kolektivni dopust (samo iz sonca, setpoint 0).

    Šteje samo zacasno: v stalno je "samooskrba" zaklenjena oznaka OBIČAJNEGA tedna (widget rezimi_2_marsi),
    zato ne sme izklopiti nočnega polnjenja. Od charge_from (22h) velja režim naslednjega dne, ker se ponoči
    polni za naslednji dan: zadnji dan dopusta ob 22h se začne običajno polnjenje."""
    day = ts.date() + timedelta(days=1 if ts.hour >= charge_from else 0)
    return temporary_regime(regimes or {}, day) == LEAVE_REGIME


# Režimi Deplast (widget "rezimi 2 (Deplast)", isti atribut device_energy_protocol).
NORMAL_REGIME = "navadni"                       # ni izbran noben: med delavniki brez oddaje iz baterije
TRADE_GRID_REGIME = "trgovanje_s_prevzemom"      # prodaja vse dni, baterija se polni tudi iz omrežja
TRADE_SOLAR_REGIME = "trgovanje_brez_prevzema"   # enako, a baterija se polni samo iz viška sonca
TRADE_REGIMES = (TRADE_GRID_REGIME, TRADE_SOLAR_REGIME)


def configured_regime(control, target_date):
    """Režim iz devices.json control "regime_periods" [{"from", "to", "regime"}] (datuma vključno); sicer navadni."""
    day = target_date.isoformat()
    for period in control.get("regime_periods") or []:
        if period["from"] <= day <= period["to"]:
            if period.get("regime") in (*TRADE_REGIMES, NORMAL_REGIME):
                return period["regime"]
            print(f"OPOZORILO: neznan režim {period.get('regime')!r} v devices.json; velja navadni.", flush=True)
            return NORMAL_REGIME
    return NORMAL_REGIME


def trading_regime(control, regimes, target_date):
    """Režim Deplast za dan. Ko je v widgetu kaj shranjeno, velja widget (dan brez režima = navadni),
    sicer devices.json. Neznan režim ali neveljaven atribut → devices.json, z opozorilom v dnevniku."""
    if not regimes:
        return configured_regime(control, target_date)
    problem = None
    if not isinstance(regimes, dict) or not (isinstance(regimes.get("stalno"), dict)
                                             or isinstance(regimes.get("zacasno"), list)):
        problem = "atribut device_energy_protocol nima pričakovane oblike"
    else:
        value = regime_for_date(regimes, target_date)
        if not value:
            return NORMAL_REGIME
        if isinstance(value, str) and value in (*TRADE_REGIMES, NORMAL_REGIME):
            return value
        problem = f"neznan režim {value!r}"
    configured = configured_regime(control, target_date)
    print(f"OPOZORILO [režimi {target_date}]: {problem}; velja devices.json: {configured}.", flush=True)
    return configured


def load_regimes(name):
    """Režimi naprave iz TB atributa; ob izpadu branja zadnji uspešno prebrani (cache/regimes/<naprava>.json).

    Nikoli ne sproži napake. Naprava brez atributa → {}; branje ne uspe in cache ni → {}."""
    path = REGIMES_CACHE_DIR / f"{name.replace('/', '_')}.json"
    try:
        regimes = fetch_device_regimes(fetch_device_id(name))
    except NoRegimesError:
        regimes = {}
    except Exception as exc:
        print(f"NAPAKA [režimi {name}] branje ni uspelo ({type(exc).__name__}: {exc}); uporabim zadnje shranjene.",
              flush=True)
        try:
            cached = json.loads(path.read_text(encoding="utf-8"))
            return cached if isinstance(cached, dict) else {}
        except Exception as cache_exc:
            print(f"NAPAKA [režimi {name}] shranjenih režimov ni ({type(cache_exc).__name__}); brez dopusta.", flush=True)
            return {}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(f".{os.getpid()}.tmp")  # pišeta dva procesa (server in BHEE)
        temp.write_text(json.dumps(regimes, ensure_ascii=False), encoding="utf-8")
        os.replace(temp, path)
    except Exception as exc:
        print(f"NAPAKA [režimi {name}] shranjevanje v cache ni uspelo ({type(exc).__name__}: {exc}).", flush=True)
    return regimes


def regime_for_date(regimes, target_date):
    temporary = temporary_regime(regimes, target_date)
    if temporary:
        return temporary

    permanent = regimes.get("stalno")
    if not isinstance(permanent, dict):
        permanent = regimes
    if is_slovenian_holiday(target_date):
        return permanent.get("prazniki") or permanent.get("holidays")

    weekday_keys = (
        ("pon", "monday"),
        ("tor", "tuesday"),
        ("sre", "wednesday"),
        ("cet", "thursday"),
        ("pet", "friday"),
        ("sob", "saturday"),
        ("ned", "sunday"),
    )
    current_key, legacy_key = weekday_keys[target_date.weekday()]
    return permanent.get(current_key) or permanent.get(legacy_key)


def selected_device_regimes(regimes, next_day=False, today=None):
    if today is None:
        today = pd.Timestamp.now(tz="Europe/Ljubljana").date()
    dates = [today]
    if next_day:
        dates.append(today + timedelta(days=1))
    return {
        target_date.isoformat(): regime_for_date(regimes, target_date)
        for target_date in dates
    }

def db_writer_loop():
    conn = db_connect()
    conn.autocommit = False
    while True:
        item = db_queue.get()
        if item is None:
            db_queue.task_done()
            break
        device_id, database_data = item
        try:
            rows = [
                (device_id, to_ms(entry["timestamp"]),
                 None if entry.get("value") is None else float(entry["value"]),
                 entry.get("operation"), entry.get("grid_setpoint_kw"))
                for entry in database_data
            ]
            with conn.cursor() as cur:
                execute_values(cur, "INSERT INTO device_energy_schedule (device_id, timestamp, auto, auto_operation, grid_setpoint_kw) VALUES %s ON CONFLICT (device_id, timestamp) DO UPDATE SET auto = EXCLUDED.auto, auto_operation = EXCLUDED.auto_operation, grid_setpoint_kw = EXCLUDED.grid_setpoint_kw", rows)
            conn.commit()
            print(f"Shranjenih {len(rows)} vrstic v bazo za device_id={device_id}")
        except Exception as e:
            conn.rollback()
            print("NAPAKA pri shranjevanju v bazo:", type(e).__name__, "-", str(e))
        finally:
            db_queue.task_done()
    conn.close()

def save_result(device_id, database_data):
    """V SQL vrsto: auto (delež baterije), operation in setpoint na števcu (kot v MQTT odgovoru)."""
    if database_data:
        normalized = [
            {
                **entry,
                "value": None if entry.get("value") is None else float(entry["value"]),
                "grid_setpoint_kw": None if entry.get("grid_setpoint_kw") is None else float(entry["grid_setpoint_kw"]),
            }
            for entry in database_data
        ]
        db_queue.put((device_id, normalized))

def to_data_points(data):
    return [{"ts": to_ms(item["timestamp"]), "values": {"schedule_auto": item["value"]}} for item in data]


SELL_PRICE_KEY = "forecast_sell_price[EUR/MWh]"   # BSP − strošek oddaje
EXPORT_ALLOWED_KEY = "forecast_export_allowed"    # 1/0: ali sme baterija v tej četrturi oddajati (export_min_price_eur_mwh)


def balance_data_points(balance):
    return [{"ts": to_ms(item['time']), "values": {
        'forecast_solar[kW]': item['solar_kw'],
        'forecast_battery[kW]': item['battery_kw'],
        'forecast_grid[kW]': item['grid_kw'],
        'forecast_grid_import[kW]': item['grid_import_kw'],   # prejem iz omrežja
        'forecast_grid_export[kW]': item['grid_export_kw'],   # oddaja v omrežje
        'forecast_result[EUR]': item['result_eur'],
        'forecast_solar_to_battery[kW]': item['solar_to_battery_kw'],
        'forecast_grid_to_battery[kW]': item['grid_to_battery_kw'],
        # Samo naprave s "control" (Deplast): zaslužek oddaje; deplast_service iz njega vidi oddajo v izgubi.
        **({SELL_PRICE_KEY: item['sell_price']} if 'sell_price' in item else {}),
        **({EXPORT_ALLOWED_KEY: int(item['export_allowed'])} if 'export_allowed' in item else {}),
    }} for item in balance]


# Plan "dan prej": ob prvem izračunu za jutri (next_day, po 13:00) se jutrišnji plan enkrat zapiše še v te ključe.
# Urni izračuni jih ne prepisujejo (forecast_* se prepisujejo vsako uro). Vklop: devices.json "plan_day_ahead": true.
PLAN_DA_KEYS = {
    "battery_kw": "plan_da_battery[kW]",
    "grid_kw": "plan_da_grid[kW]",
    "solar_kw": "plan_da_solar[kW]",
    "consumption_kw": "plan_da_consumption[kW]",
}
PLAN_DA_SOC_KEY = "plan_da_soc[%]"


def day_ahead_points(energy_balance, day_start, day_end):
    """Telemetrija plan_da_* za intervale v [day_start, day_end); None, če plan ne pokrije celega dne
    (npr. cene za jutri še niso znane) – potem poskusi naslednji urni izračun.
    SOC ima kot forecasted_soc[%] ts = konec intervala."""
    start_ms, end_ms = to_ms(day_start), to_ms(day_end)
    items = [item for item in energy_balance if start_ms <= to_ms(item["time"]) < end_ms]
    if len({to_ms(item["time"]) for item in items}) < (end_ms - start_ms) // (15 * 60 * 1000):
        return None
    points = []
    for item in items:
        ts = to_ms(item["time"])
        points.append({"ts": ts, "values": {key: float(item[field]) for field, key in PLAN_DA_KEYS.items()}})
        points.append({"ts": ts + 15 * 60 * 1000, "values": {PLAN_DA_SOC_KEY: float(item["soc"]) * 100}})
    return points


def day_ahead_written(device_id, day_start):
    """Ali je plan_da za ta dan že zapisan (zadnja točka plan_da_battery je na ali po začetku dne)."""
    conn = db_connect(readonly=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT l.ts FROM ts_kv_latest l JOIN key_dictionary kd ON kd.key_id = l.key "
                "WHERE l.entity_id = %s AND kd.key = %s",
                (device_id, PLAN_DA_KEYS["battery_kw"]),
            )
            row = cur.fetchone()
    finally:
        conn.close()
    return row is not None and int(row[0]) >= to_ms(day_start)


def day_ahead_telemetry(device_id, energy_balance, day, req):
    """plan_da_* za jutri, če je vklopljeno, izračun vsebuje cel jutrišnji dan in še ni bil zapisan; sicer []."""
    if not req["next_day"] or not device_settings(req["unique_id"]).get("plan_day_ahead"):
        return []
    tomorrow = day + pd.DateOffset(days=1)
    points = day_ahead_points(energy_balance, tomorrow, tomorrow + pd.DateOffset(days=1))
    if points is None:
        print(f"Plan dan prej [{req['unique_id']}]: izračun še ne pokrije celega {tomorrow.date()} – poskusim ob naslednjem.")
        return []
    try:
        if day_ahead_written(device_id, tomorrow):
            return []
    except Exception as exc:  # brez baze raje ne zapišemo (da ne prepišemo že zapisanega plana)
        print(f"NAPAKA plan dan prej [{req['unique_id']}]: preverjanje ni uspelo ({exc}); preskočeno.")
        return []
    print(f"Plan dan prej [{req['unique_id']}]: zapisujem plan za {tomorrow.date()} ({len(points) // 2} intervalov).")
    return points


def format_schedule_point(timestamp, item):
    """power_setpoint[kW] je moč na števcu omrežje–objekt (prepare_data.grid_setpoint)."""
    return {
        "timestamp": int(timestamp),
        "power_setpoint[kW]": item["grid_setpoint_kw"],
        "operation": item["operation"],
    }


def parse_request(payload):
    if not isinstance(payload, dict):
        raise ValueError("Zahtevek mora biti slovar.")
    missing = [key for key in ("capacity", "power", "unique_id") if key not in payload]
    if missing:
        raise ValueError(f"Manjkajoči podatki: {', '.join(missing)}.")
    now = pd.Timestamp.now(tz="UTC").ceil("15min").tz_convert("Europe/Ljubljana")
    # Jutrišnji dan od 13h (borzne cene); fiksne tarife (fixed_marsi) ga ne rabijo, zato prej:
    # devices.json fixed_marsi "next_day_from_hour" (npr. 6).
    fixed = device_settings(payload["unique_id"]).get("fixed_marsi") or {}
    check_next_day = now.hour >= int(fixed.get("next_day_from_hour", 13))
    req = {
        "minimum_profit": 0.8,
        "latitude": 46.0569,
        "longitude": 14.5058,
        "soc": 0,
        "min_soc": 0.05,
        "max_soc": 1,
        "next_day": check_next_day,
        "use_sun_data": True,
        "power_factor": 1,
        "margin": 0.1,
        "use_regime": False,
        "use_consumption": True,
        "date": now.strftime("%Y-%m-%d"),
        "start_time": now.strftime("%H:%M"),
        # Marža pri oddaji iz devices.json (npr. pogodba Marsigroup); None = enaka kot margin.
        "sell_margin": device_settings(payload["unique_id"]).get("sell_margin"),
    }
    # Lokacija naprave iz devices.json ("latitude"/"longitude"), če je tam; zahtevek ima prednost.
    settings = device_settings(payload["unique_id"])
    for key in ("latitude", "longitude"):
        if key in settings:
            req[key] = settings[key]
    # Privzete vrednosti zahtevka iz devices.json "request" (npr. Deplast: use_sun_data false); zahtevek ima prednost.
    req.update(settings.get("request") or {})
    req.update(payload)

    req["power"] = req["power"] * req["power_factor"]
    return req


def plan_periods(day, start, end, manual_days, next_day):
    """Obdobja izračuna: brez ročnega urnika eno obdobje, sicer vsak dan posebej."""
    if not manual_days:
        return [(start, end, next_day)] if start < end else []
    periods = []
    for current in pd.date_range(day, end, freq="D", inclusive="left"):
        day_end = current + pd.DateOffset(days=1)
        if day_end > start:
            periods.append((max(start, current), day_end, False))
    return periods


def build_telemetry(auto_data, soc_forecast, energy_balance, start, req):
    telemetry = to_data_points(auto_data) + soc_forecast + balance_data_points(energy_balance)
    if energy_balance:
        telemetry.append({"ts": to_ms(start), "values": {
            "battery_model_power[kW]": float(req["power"]),
            "battery_model_capacity[kWh]": float(req["capacity"]),
            "battery_model_min_soc[%]": float(req["min_soc"]) * 100,
            "battery_model_max_soc[%]": float(req["max_soc"]) * 100,
        }})
    return telemetry


def process_request(payload, *, dry_run=False, manual_end=None):
    started = time.perf_counter()
    def progress(message):
        print(f"[client +{time.perf_counter() - started:.2f}s] {message}", flush=True)

    progress("Začetek obdelave zahtevka.")
    req = parse_request(payload)
    unique_id = req["unique_id"]
    soc, min_soc, max_soc = req["soc"], req["min_soc"], req["max_soc"]
    print(
        f"Začetni podatki [{unique_id}]: "
        f"capacity={req['capacity']} kWh, power={req['power']} kW (power_factor={req['power_factor']}), "
        f"soc={soc}, min_soc={min_soc}, max_soc={max_soc} (SOC v območju 0–1), "
        f"date={req['date']}, start_time={req['start_time']}, next_day={req['next_day']}, "
        f"latitude={req['latitude']}, longitude={req['longitude']}, minimum_profit={req['minimum_profit']}, "
        f"margin={req['margin']}, sell_margin={req['sell_margin']}, use_consumption={req['use_consumption']}, "
        f"use_sun_data={req['use_sun_data']}, use_regime={req['use_regime']}"
    )

    progress("Iščem ID hranilnika ...")
    device_id = fetch_device_id(unique_id)
    progress("ID hranilnika najden.")
    if req["use_regime"]:
        # Režimi se zaenkrat samo preberejo (napaka, če atributa ni); v izračunu se še ne uporabljajo.
        selected_device_regimes(fetch_device_regimes(device_id), req["next_day"])

    day = pd.Timestamp(req["date"], tz="Europe/Ljubljana").normalize()
    start = pd.Timestamp(f"{day.strftime('%Y-%m-%d')} {req['start_time']}", tz="Europe/Ljubljana")
    start = start.tz_convert("UTC").ceil("15min").tz_convert("Europe/Ljubljana")
    end = day + pd.DateOffset(days=2 if req["next_day"] else 1)
    if manual_end is not None:
        end = max(end, pd.Timestamp(manual_end))
    progress("Berem ročni urnik ...")
    manual = fetch_manual_schedule(device_id, day, end)
    progress(f"Ročni urnik prebran ({len(manual)} zapisov).")
    if (device_settings(unique_id).get("fixed_marsi") or {}).get("algo") == "marsi":
        # Marsigroup: ročni setpoint upošteva BHEE_simon_MQTT po intervalih; samodejni urnik se računa naprej.
        manual = {}
    manual_days = {
        pd.Timestamp(ts, unit="ms", tz="UTC").tz_convert("Europe/Ljubljana").date()
        for ts in manual
    }
    periods = plan_periods(day, start, end, manual_days, req["next_day"])

    auto_data = []       # samodejni urnik: v bazo in v TB (schedule_auto)
    response_data = []   # vse točke za MQTT odgovor (tudi dnevi z ročnim urnikom)
    energy_balance = []
    soc_forecast = [{
        "ts": to_ms(start),
        "values": {"forecasted_soc[%]": min(max(float(soc), float(min_soc)), float(max_soc)) * 100},
    }] if periods else []
    for period_start, period_end, include_next_day in periods:
        is_manual = period_start.date() in manual_days
        progress(f"Pripravljam obdobje {period_start}–{period_end} ...")
        calculation, calculated = main(
            req["capacity"], req["power"], req["minimum_profit"], period_start.strftime("%Y-%m-%d"),
            req["latitude"], req["longitude"], period_start.strftime("%H:%M"), soc, include_next_day,
            use_sun_data=req["use_sun_data"], margin=req["margin"], sell_margin=req["sell_margin"],
            min_soc=min_soc, max_soc=max_soc,
            use_consumption=req["use_consumption"], unique_id=unique_id,
            graph_parameters={"power_factor": req["power_factor"], "use_regime": req["use_regime"]},
            manual_schedule=manual if is_manual else None, render_graph=not dry_run,
        )
        progress(f"Obdobje izračunano ({len(calculated)} intervalov).")
        start_ms, end_ms = to_ms(period_start), to_ms(period_end)
        calculated = sorted(
            (item for item in calculated
             if start_ms <= to_ms(item["timestamp"]) < end_ms),
            key=lambda item: to_ms(item["timestamp"]),
        )
        # Ročni ukazi imajo prednost: za tak dan samodejnega urnika ne shranimo in ne objavimo.
        if not is_manual:
            auto_data.extend(calculated)
        response_data.extend(calculated)
        balance = [item for item in calculation["energy_balance"]
                   if start_ms <= to_ms(item["time"]) < end_ms]
        energy_balance.extend(balance)
        soc_forecast.extend({
            "ts": to_ms(item["time"]) + 15 * 60 * 1000,
            "values": {"forecasted_soc[%]": float(item["soc"]) * 100},
        } for item in balance)
        if balance:
            soc = balance[-1]["soc"]

    # MQTT odgovor vsebuje samo success, unique_id in data; bilanca gre v TB kot forecast_*.
    result = {
        "success": True,
        "unique_id": unique_id,
        "data": [format_schedule_point(to_ms(item["timestamp"]), item)
                 for item in response_data],
    }
    telemetry = build_telemetry(auto_data, soc_forecast, energy_balance, start, req)
    if dry_run:
        result['telemetry'] = telemetry
        result['energy_balance'] = energy_balance  # samo za teste (dry_run)
    else:
        progress("Predajam urnik SQL zapisovalniku ...")
        save_result(device_id, auto_data)
        progress("SQL korak končan.")
        telemetry = telemetry + day_ahead_telemetry(device_id, energy_balance, day, req)
        if telemetry:
            progress(f"Pošiljam {len(telemetry)} telemetrijskih točk v ThingsBoard ...")
            send_tb_device(telemetry, device_id)
            progress("ThingsBoard pošiljanje končano.")
    print(f"Končan zahtevek: {unique_id}")
    progress("Celoten zahtevek končan.")
    return result


DEFAULT_PARAMETER_KEYS = {
    "capacity": "total_capacity[kWh]",
    "power": "available_charge_power[kW]",
    "soc": "SOC[%]",
}


def fetch_device_parameters(device_id, name):
    """Vrne kapaciteto (kWh), moč (kW) in SOC kot delež 0–1.

    Ključe lahko za napravo zamenja devices.json ("keys"); seznam ključev za moč
    pomeni najmanjšo vrednost (npr. polnjenje/praznjenje). "capacity_kwh" je fiksna kapaciteta,
    "power_kw" fiksna nazivna moč (trenutna največja moč je 0, ko je baterija polna/prazna).
    Pri seznamu ključev za moč se vrednost 0 ignorira, če je vsaj ena druga > 0.
    """
    settings = device_settings(name)
    if settings.get("measure_db_name"):
        # Meritve so na drugi napravi kot urnik (npr. Deplast: surova MQTT naprava).
        device_id = fetch_device_id(settings["measure_db_name"])
    keys = {}
    for param, default_key in DEFAULT_PARAMETER_KEYS.items():
        key = settings.get("keys", {}).get(param, default_key)
        keys[param] = [key] if isinstance(key, str) else list(key)
    if "capacity_kwh" in settings:
        del keys["capacity"]
    if "power_kw" in settings:
        del keys["power"]
    wanted = [key for param_keys in keys.values() for key in param_keys]
    conn = db_connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                'SELECT DISTINCT ON (kd.key) kd.key, tkl.long_v, tkl.dbl_v '
                'FROM ts_kv_latest tkl JOIN key_dictionary kd ON kd.key_id = tkl."key" '
                'WHERE tkl.entity_id = %s AND kd.key = ANY(%s) '
                'ORDER BY kd.key, tkl.ts DESC',
                (device_id, wanted),
            )
            values = {key: long_v if long_v is not None else dbl_v
                      for key, long_v, dbl_v in cur.fetchall()}
    finally:
        conn.close()
    if "capacity_kwh" in settings:
        values["capacity_kwh (devices.json)"] = settings["capacity_kwh"]
        keys["capacity"] = ["capacity_kwh (devices.json)"]
    if "power_kw" in settings:
        values["power_kw (devices.json)"] = settings["power_kw"]
        keys["power"] = ["power_kw (devices.json)"]
    elif len(keys["power"]) > 1:
        # BMS javi 0 za polnjenje, ko je polna (in za praznjenje, ko je prazna): ta meja ni moč baterije.
        positive = [key for key in keys["power"]
                    if isinstance(values.get(key), (int, float)) and not isinstance(values.get(key), bool)
                    and values[key] > 0]
        if positive:
            keys["power"] = positive
    problems = []
    for param, param_keys in keys.items():
        for key in param_keys:
            value = values.get(key)
            if value is None:
                problems.append(f"{key}: podatek manjka ali je NULL")
            elif isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                problems.append(f"{key}: neveljavna številčna vrednost")
            elif param == "soc" and not 0 <= value <= 100:
                problems.append(f"{key}: mora biti med 0 in 100")
            elif param != "soc" and value <= 0:
                problems.append(f"{key}: mora biti večje od 0")
    if problems:
        raise ValueError("; ".join(problems))
    capacity, power, soc = (min(values[key] for key in keys[param])
                            for param in ("capacity", "power", "soc"))
    return capacity, power, float(soc) / 100
