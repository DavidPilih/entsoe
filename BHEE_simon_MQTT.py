"""BHEE_simon_MQTT – vsakih 15 min pošlje aktualni urnik (auto_operation, grid_setpoint_kw) na MQTT.

Ločen program: ne računa urnika in ne deli logike z no_mqtt_server.py.
Iz config.py vzame samo nastavitve povezave (baza, MQTT host/port, .env).
"""
import json
import os
import time

import paho.mqtt.client as mqtt

from config import MQTT_HOST, MQTT_PORT, db_connect, device_settings

DEVICE_NAME = "Marsigroup"
TOPIC = f"controllers/IQFleks/Entsoe/energy_prices/no_params/res/{DEVICE_NAME}"
SLOT_MS = 15 * 60 * 1000  # 15-minutni interval
SEND_DELAY_SECONDS = 5  # pošlji nekaj sekund po začetku intervala
MIN_SOC_PERCENT = 5.  # enako kot min_soc v client.parse_request

MQTT_USER = os.getenv("USER_MQTT")
MQTT_PASS = os.getenv("PASSWORD_MQTT")


def current_slot_ms():
    """Začetek trenutnega 15-min intervala v Unix ms (zamik Ljubljane je cela ura, zato velja tudi lokalno)."""
    return int(time.time() * 1000) // SLOT_MS * SLOT_MS


def read_current(slot_ms):
    """(auto_operation, grid_setpoint_kw) za trenutni interval; None, če vrstice ni."""
    conn = db_connect(readonly=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                'SELECT s.auto_operation, s.grid_setpoint_kw FROM device_energy_schedule s '
                'JOIN device d ON d.id = s.device_id '
                'WHERE d.name = %s AND s."timestamp" = %s AND s.auto_operation IS NOT NULL',
                (DEVICE_NAME, slot_ms),
            )
            row = cur.fetchone()
    finally:
        conn.close()
    return None if row is None else (row[0], None if row[1] is None else float(row[1]))


def read_manual(slot_ms):
    """Ročni urnik (stolpec manual, setpoint na pragu 0–186 kW) za trenutni interval; None, če ga ni."""
    conn = db_connect(readonly=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                'SELECT s.manual FROM device_energy_schedule s JOIN device d ON d.id = s.device_id '
                'WHERE d.name = %s AND s."timestamp" = %s AND s.manual IS NOT NULL',
                (DEVICE_NAME, slot_ms),
            )
            row = cur.fetchone()
    finally:
        conn.close()
    return None if row is None or row[0] is None else float(row[0])


def manual_command(value, net_kw, fixed):
    """Ročni ukaz iz widgeta "Ročni urnik" → (operation, setpoint na števcu). Čista funkcija.

    value: želen odjem iz omrežja na pragu [kW], 0–186 (enako kot power_setpoint).
    - value ≥ idle_setpoint_kw (186) → idle 186 (baterija miruje, polna).
    - value nad izmerjenim neto odjemom (poraba − sonce) → charging (baterija polni razliko), največ
      charge_grid_limit_kw (185).
    - sicer → self_consumption z value (baterija pokrije porabo nad value; 0 = vse, brez oddaje).
    Brez meritve neto odjema: value > 0 → charging, 0 → self_consumption.
    """
    value = max(0., float(value))
    idle = float(fixed.get("idle_setpoint_kw", 186))
    grid_limit = float(fixed.get("charge_grid_limit_kw", 185))
    if value >= idle - 1e-6:
        return "idle", idle
    net = 0. if net_kw is None else max(0., net_kw)
    if value > net + 1e-6:
        return "charging", round(min(value, grid_limit), 1)
    return "self_consumption", round(value, 1)

def read_soc(key):
    """Dejanski SOC [%] iz ts_kv_latest; None, če ga ni."""
    conn = db_connect(readonly=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                'SELECT coalesce(t.dbl_v, t.long_v) FROM ts_kv_latest t '
                'JOIN key_dictionary kd ON kd.key_id = t."key" JOIN device d ON d.id = t.entity_id '
                'WHERE d.name = %s AND kd.key = %s', (DEVICE_NAME, key))
            row = cur.fetchone()
    finally:
        conn.close()
    return None if row is None or row[0] is None else float(row[0])


def read_averages(keys, minutes):
    """Povprečja ključev [kW] zadnjih minut iz ts_kv: {ključ: vrednost} (ključev brez meritev ni v slovarju)."""
    end_ms = int(time.time() * 1000)
    conn = db_connect(readonly=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                'SELECT kd.key, avg(coalesce(t.dbl_v, t.long_v)) FROM ts_kv t '
                'JOIN key_dictionary kd ON kd.key_id = t."key" JOIN device d ON d.id = t.entity_id '
                'WHERE d.name = %s AND kd.key = ANY(%s) AND t.ts >= %s AND t.ts < %s GROUP BY kd.key',
                (DEVICE_NAME, list(keys), end_ms - minutes * 60 * 1000, end_ms))
            return {key: float(value) for key, value in cur.fetchall() if value is not None}
    finally:
        conn.close()


def read_net_load(load_key, solar_key, minutes=15):
    """Izmerjeni neto odjem [kW] = poraba − sonce, povprečje zadnjih minut; None, če meritev ni."""
    values = read_averages([load_key, solar_key], minutes)
    if load_key not in values:
        return None
    return values[load_key] - values.get(solar_key, 0.)


def hours_until(now, hhmm):
    """Ure od now (lokalni pd.Timestamp) do naslednjega časa hh:mm (danes ali jutri)."""
    import pandas as pd
    hour, minute = map(int, hhmm.split(":"))
    target = now.normalize() + pd.Timedelta(hours=hour, minutes=minute)
    if target <= now:
        target += pd.Timedelta(days=1)
    return (target - now).total_seconds() / 3600


def realtime_command(now, soc_pct, capacity_kwh, net_kw, fixed, power_kw, workday):
    """Krmiljenje v realnem času, samo iz meritev (brez napovedi porabe in sonca). Čista funkcija.

    now: lokalni pd.Timestamp; soc_pct: dejanski SOC [%]; net_kw: izmerjena poraba − sonce zadnjih minut.
    - delavnik high_from–discharge_until: baterija daje P = (SOC − min) × kapaciteta / čas do discharge_until,
      setpoint = neto − P (0..grid_limit), self_consumption. Prazna → self_consumption 0.
    - noč charge_from–charge_until (če je noč dovoljena): baterija polni P = manjkajoča energija / čas do
      charge_until, setpoint = neto + P (≤ grid_limit), charging. Polna → None (velja urnik iz baze).
    - sicer None (velja urnik iz baze).
    """
    rt = fixed.get("realtime") or {}
    if not rt.get("enabled") or soc_pct is None or capacity_kwh is None or net_kw is None:
        return None
    min_soc = fixed.get("min_soc_pct", MIN_SOC_PERCENT)
    grid_limit = float(fixed.get("charge_grid_limit_kw", 185))
    minutes = now.hour * 60 + now.minute
    to_min = lambda hhmm: int(hhmm.split(":")[0]) * 60 + int(hhmm.split(":")[1])
    discharge_until = rt.get("discharge_until", "14:45")
    # Od late_from (npr. 13:00) je cilj praznjenja late_discharge_until (npr. 15:15), praznjenje teče do takrat.
    if rt.get("late_from") and rt.get("late_discharge_until") and minutes >= to_min(rt["late_from"]):
        discharge_until = rt["late_discharge_until"]
    if workday and fixed["high_from"] * 60 <= minutes < to_min(discharge_until):
        if soc_pct <= min_soc:
            return "self_consumption", 0.0
        energy = (soc_pct - min_soc) / 100 * capacity_kwh
        battery = min(power_kw, energy / max(hours_until(now, discharge_until), 1 / 30))
        return "self_consumption", round(min(grid_limit, max(0., net_kw - battery)), 1)
    charge_until = rt.get("charge_until", "05:00")
    night = minutes >= fixed["charge_from"] * 60 or minutes < to_min(charge_until)
    if night:
        from algo_marsi import charge_night_allowed
        if not charge_night_allowed(now.tz_localize(None), fixed):
            return None
        missing = (100 - soc_pct) / 100 * capacity_kwh
        if missing < 1:
            return None
        battery = min(power_kw * fixed.get("charge_power_frac", 1.),
                      missing / max(hours_until(now, charge_until), 1 / 30))
        return "charging", round(min(grid_limit, max(0., net_kw) + battery), 1)
    return None


FALLBACK = "fallback"  # flat_command: napovedi ni → uporabi staro logiko (realtime_command)


def flat_window(now, fixed, workday):
    """("day", konec) med praznjenjem, ("night", konec) v nočnem oknu, sicer (None, None). now: lokalni čas."""
    import pandas as pd
    rt = fixed.get("realtime") or {}
    minutes = now.hour * 60 + now.minute
    to_min = lambda hhmm: int(hhmm.split(":")[0]) * 60 + int(hhmm.split(":")[1])
    discharge_until = rt.get("discharge_until", "14:45")
    if rt.get("late_from") and rt.get("late_discharge_until") and minutes >= to_min(rt["late_from"]):
        discharge_until = rt["late_discharge_until"]
    if workday and fixed["high_from"] * 60 <= minutes < to_min(discharge_until):
        return "day", now + pd.Timedelta(hours=hours_until(now, discharge_until))
    charge_until = rt.get("charge_until", "05:00")
    if minutes >= fixed["charge_from"] * 60 or minutes < to_min(charge_until):
        return "night", now + pd.Timedelta(hours=hours_until(now, charge_until))
    return None, None


def flat_command(now, soc_pct, capacity_kwh, fixed, power_kw, workday, profile_for, measured_net=None, info=None):
    """Krmiljenje z ravnim nivojem omrežja (flat grid). Čista funkcija (podatke da profile_for).

    profile_for(konec) → (ure po intervalih, profil neto porabe kW, podatki) ali None (ni napovedi).
    - podnevi (delavnik high_from–discharge_until): energija = (SOC − min) × kapaciteta × safety,
      setpoint = flat_grid_level(profil) → self_consumption (prazna baterija → 0).
    - ponoči (charge_from–charge_until, če je noč dovoljena): manjka = (100 − SOC) × kapaciteta,
      setpoint = flat_charge_level(profil, moč × charge_power_frac, charge_grid_limit_kw) → charging;
      manjka < 1 kWh ali noč prepovedana → None (velja urnik iz baze).
    Setpoint se omeji na trenutni izmerjeni neto (measured_net): podnevi ne nad njim (sicer bi baterija
    polnila), ponoči ne pod njim (sicer bi praznila); in na moč baterije. Vrne FALLBACK, če napovedi ni.
    """
    from flat_grid import flat_charge_level, flat_grid_level
    info = {} if info is None else info
    rt = fixed.get("realtime") or {}
    if soc_pct is None or capacity_kwh is None:
        return FALLBACK
    min_soc = fixed.get("min_soc_pct", MIN_SOC_PERCENT)
    grid_limit = float(fixed.get("charge_grid_limit_kw", 185))
    kind, end = flat_window(now, fixed, workday)
    info["window"], info["end"] = kind, end
    if kind == "day":
        if soc_pct <= min_soc:
            return "self_consumption", 0.0
        profile = profile_for(end)
        if profile is None:
            return FALLBACK
        hours, load, details = profile
        info.update(details)
        energy = (soc_pct - min_soc) / 100 * capacity_kwh * float(rt.get("safety", 0.95))
        level = flat_grid_level(load, energy, power_kw, hours)
        current = max(0., measured_net if measured_net is not None else load[0])
        info.update(energy_kwh=energy, level_kw=level, current_net_kw=current)
        setpoint = min(level, current, grid_limit)
        setpoint = max(setpoint, current - power_kw)
        return "self_consumption", round(max(0., setpoint), 1)
    if kind == "night":
        from algo_marsi import charge_night_allowed
        if not charge_night_allowed(now.tz_localize(None), fixed):
            return None
        missing = (100 - soc_pct) / 100 * capacity_kwh
        if missing < 1:
            return None
        profile = profile_for(end)
        if profile is None:
            return FALLBACK
        hours, load, details = profile
        info.update(details)
        p_charge = power_kw * fixed.get("charge_power_frac", 1.)
        level = flat_charge_level(load, missing, p_charge, grid_limit, hours)
        current = max(0., measured_net if measured_net is not None else load[0])
        info.update(energy_kwh=missing, level_kw=level, current_net_kw=current)
        setpoint = min(max(level, current), current + p_charge, grid_limit)
        return "charging", round(setpoint, 1)
    return None


def flat_profile(settings, fixed, now, end, kind, log=print):
    """(ure po intervalih, profil kW, podatki) od trenutnega 15-min intervala do end; None, če napovedi ni.

    profil_t = k × napoved porabe_t − sonce_t. k = izmerjeni P_objekt_kW / napoved, povprečje zadnjih
    k_window_min minut, omejeno na [k_min, k_max]. Sonce: tekoči interval izmerjeni P_SE_kW, naprej
    Open-Meteo × nazivna moč × solar_factor (ponoči 0; če napovedi ni, 0 in izpis).
    """
    import pandas as pd
    from config import fetch_device_id
    from prepare_data import fetch_consumption_forecast, load_solar
    rt = fixed.get("realtime") or {}
    slot = now.floor("15min")
    starts = list(pd.date_range(slot, end, freq="15min", inclusive="left"))
    if not starts:
        return None
    step = pd.Timedelta(minutes=15)
    hours = [(min(s + step, end) - max(s, now)).total_seconds() / 3600 for s in starts]
    local = [s.tz_localize(None) for s in starts]
    device_id = fetch_device_id(DEVICE_NAME)
    try:
        forecast = fetch_consumption_forecast(device_id, local)
    except ValueError as exc:
        log(f"Flat: ni napovedi porabe ({exc}).")
        return None

    # k = izmerjeno / napovedano v zadnjih k_window_min minutah.
    window = int(rt.get("k_window_min", 60))
    load_key = fixed.get("measured_load_key", "P_objekt_kW")
    solar_key = settings.get("solar", {}).get("actual_power", "P_SE_kW")
    measured = read_averages([load_key], window)
    past = [s.tz_localize(None) for s in
            pd.date_range((now - pd.Timedelta(minutes=window)).floor("15min"), now, freq="15min", inclusive="left")]
    k, k_raw, past_mean = 1., None, None
    try:
        past_values = fetch_consumption_forecast(device_id, past)
        past_mean = sum(past_values) / len(past_values) if past_values else None
    except ValueError as exc:
        log(f"Flat: ni napovedi za zadnjih {window} min ({exc}); k = 1.")
    # k_max: null = brez zgornje meje (brez ključa velja 1.3). Zaščita: pri zelo majhni napovedi
    # (pod k_min_forecast_kw, npr. ponoči ali vikend) razmerje ni zanesljivo → k = 1.
    if past_mean and past_mean >= float(rt.get("k_min_forecast_kw", 20)) and load_key in measured:
        k_raw = measured[load_key] / past_mean
        k = max(float(rt.get("k_min", 0.8)), k_raw)
        if rt.get("k_max", 1.3) is not None:
            k = min(float(rt.get("k_max", 1.3)), k)

    # Sonce.
    solar_now = read_averages([solar_key], int(rt.get("avg_minutes", 30))).get(solar_key, 0.)
    solar, solar_source = [0.] * len(local), "noč (0)"
    if kind == "day":
        try:
            info, percent = load_solar(DEVICE_NAME, settings["latitude"], settings["longitude"],
                                       slot.normalize(), True, local, lambda *_: None)
            factor = float(settings.get("solar_factor", 1.))
            solar = [info["rated_power_kw"] * p / 100 * factor for p in percent]
            solar_source = "Open-Meteo"
        except Exception as exc:
            solar_source = f"ni napovedi ({type(exc).__name__}) → 0"
            log(f"Flat: napovedi sonca ni ({type(exc).__name__}: {exc}); prihodnji intervali sonce 0.")
    solar[0] = solar_now  # tekoči interval: izmerjeno
    profile = [k * f - s for f, s in zip(forecast, solar)]
    details = {"k": k, "k_raw": k_raw, "measured_load_kw": measured.get(load_key), "forecast_past_kw": past_mean,
               "solar_source": solar_source, "timestamps": local, "forecast_kw": forecast, "solar_kw": solar,
               "profile_kw": profile}
    return hours, profile, details


def read_latest(key):
    """Zadnja vrednost ključa za napravo iz ts_kv_latest; None, če je ni."""
    return read_soc(key)


def realtime(settings, fixed, info=None):
    """Prebere meritve in vrne ukaz (ali None). realtime.mode "flat" → flat_command (raven nivo omrežja
    po napovedi porabe); če napovedi ni ali pri drugem mode → stara logika realtime_command."""
    import pandas as pd
    from client import is_slovenian_holiday
    rt = fixed.get("realtime") or {}
    if not rt.get("enabled"):
        return None
    now = pd.Timestamp.now(tz="Europe/Ljubljana")
    keys = settings.get("keys", {})
    soc = read_soc(keys.get("soc", "SOC[%]"))
    capacity = settings.get("capacity_kwh") or read_latest(keys.get("capacity", "total_capacity[kWh]"))
    net = read_net_load(fixed.get("measured_load_key", "P_objekt_kW"),
                        settings.get("solar", {}).get("actual_power", "P_SE_kW"),
                        minutes=rt.get("avg_minutes", rt.get("interval_min", 2)))  # povprečje = mirnejši setpoint
    workday = now.weekday() < 5 and not is_slovenian_holiday(now.date())
    power = float(settings.get("power_kw", 200))
    if rt.get("mode") == "flat":
        info = {} if info is None else info
        try:
            command = flat_command(now, soc, capacity, fixed, power, workday,
                                   lambda end: flat_profile(settings, fixed, now, end, info.get("window")),
                                   net, info)
        except Exception as exc:
            print(f"Flat krmiljenje ni uspelo ({type(exc).__name__}: {exc}); stara logika.")
            command = FALLBACK
        if command != FALLBACK:
            return command
        print("Flat: napovedi ni, uporabljam staro logiko.")
    return realtime_command(now, soc, capacity, net, fixed, power, workday)


def active_override(fixed, now_ms=None):
    """Ročna prednost iz devices.json fixed_marsi "override": {"until": "YYYY-MM-DD HH:MM",
    "operation": ..., "setpoint": ...}. Velja do "until" (lokalni čas); potem se ignorira. None, če ne velja."""
    override = fixed.get("override")
    if not override:
        return None
    import pandas as pd
    until_ms = int(pd.Timestamp(override["until"], tz="Europe/Ljubljana").timestamp() * 1000)
    if (now_ms if now_ms is not None else int(time.time() * 1000)) >= until_ms:
        return None
    setpoint = override.get("setpoint")
    return override.get("operation", "self_consumption"), None if setpoint is None else float(setpoint)


def leave_setpoint(fixed, solar_key="P_SE_kW"):
    """Odjem na pragu med dopustom: leave_setpoint_kw (npr. 2), a nikoli nad izmerjenim neto odjemom
    (poraba − sonce), da baterija ne polni iz omrežja. Ob višku sonca ali brez meritve 0."""
    target = float(fixed.get("leave_setpoint_kw", 0.))
    if target <= 0:
        return 0.
    try:
        net = read_net_load(fixed.get("measured_load_key", "P_objekt_kW"), solar_key)
    except Exception as exc:
        print(f"Neto odjema ni bilo mogoče prebrati ({type(exc).__name__}: {exc}); med dopustom setpoint 0.")
        return 0.
    return 0. if net is None else round(min(target, max(0., net)), 1)


def leave_command(slot_ms, fixed, solar_key="P_SE_kW"):
    """Kolektivni dopust (widget Režimi, TB atribut device_energy_protocol) → self_consumption leave_setpoint;
    sicer None. Baterija pokriva porabo in polni samo iz sonca, ponoči ne polni iz omrežja (client.is_leave)."""
    import pandas as pd
    from client import is_leave, load_regimes
    now = pd.Timestamp(slot_ms, unit="ms", tz="UTC").tz_convert("Europe/Ljubljana")
    if is_leave(load_regimes(DEVICE_NAME), now, fixed.get("charge_from", 22)):
        return "self_consumption", leave_setpoint(fixed, solar_key)
    return None


def apply_guards(operation, setpoint, fixed, soc=None, net_load=None):
    """Varovalke (vsaka velja samo, če je v devices.json fixed_marsi vklopljena). Čista funkcija.

    - empty_zero_setpoint: dejanski SOC ≤ 5 % in ne polni → self_consumption 0 (BMS ne prazni).
    - idle_setpoint_kw: idle brez setpointa (None) → idle s tem številom (krmilnik ob None obdrži zadnjo vrednost).
    - cap_self_consumption_to_load: setpoint pri self_consumption ni nikoli višji od izmerjenega neto odjema
      (poraba − sonce), sicer bi baterija podnevi polnila iz omrežja (npr. obrat ne dela: plan 52 kW, poraba 5 kW).
      Enako pri idle z delno polno baterijo (setpoint pod idle_setpoint_kw): setpoint = izmerjeni neto odjem,
      da baterija miruje. Polnjenje (charging) in idle polne baterije ostaneta.
    """
    if fixed.get("empty_zero_setpoint") and operation != "charging" and soc is not None and soc <= MIN_SOC_PERCENT:
        return "self_consumption", 0.0
    idle_setpoint = fixed.get("idle_setpoint_kw")
    if operation == "idle" and setpoint is None and idle_setpoint is not None:
        return "idle", float(idle_setpoint)
    if fixed.get("cap_self_consumption_to_load") and net_load is not None and setpoint is not None:
        net = max(net_load, 0.)
        if operation == "self_consumption":
            return operation, round(min(setpoint, net), 3)
        if operation == "idle" and idle_setpoint is not None and setpoint < float(idle_setpoint):
            return operation, round(net, 3)
    return operation, setpoint


def guard(operation, setpoint):
    """Prebere SOC in izmerjeni neto odjem (samo, če ju vklopljene varovalke rabijo) in uporabi apply_guards."""
    settings = device_settings(DEVICE_NAME)
    fixed = settings.get("fixed_marsi", {})
    override = active_override(fixed)
    if override is not None:
        return override  # ročna prednost (npr. ves dan setpoint 0)
    soc = net_load = None
    if fixed.get("empty_zero_setpoint") and operation != "charging":
        soc = read_soc(settings.get("keys", {}).get("soc", "SOC[%]"))
    if fixed.get("cap_self_consumption_to_load") and operation in ("self_consumption", "idle"):
        net_load = read_net_load(fixed.get("measured_load_key", "P_objekt_kW"),
                                 settings.get("solar", {}).get("actual_power", "P_SE_kW"))
    return apply_guards(operation, setpoint, fixed, soc, net_load)


def build_payload():
    """power_setpoint[kW] = moč na števcu omrežje–objekt (+ odjem, − oddaja, None pri idle)."""
    slot_ms = current_slot_ms()
    try:
        override = active_override(device_settings(DEVICE_NAME).get("fixed_marsi", {}))
    except Exception as exc:
        override = None
        print(f"Ročne prednosti ni bilo mogoče prebrati ({type(exc).__name__}: {exc}).")
    if override is not None:
        # Ročna prednost iz devices.json: baze sploh ne beremo, pošljemo samo to.
        operation, setpoint = override
        return {"success": True, "unique_id": DEVICE_NAME, "timestamp": slot_ms,
                "power_setpoint[kW]": setpoint, "operation": operation}
    try:
        manual = read_manual(slot_ms)
    except Exception as exc:
        manual = None
        print(f"Ročnega urnika ni bilo mogoče prebrati ({type(exc).__name__}: {exc}).")
    if manual is not None:
        # Ročni urnik (widget) ima prednost pred avtomatiko; setpoint iz meritev.
        try:
            settings = device_settings(DEVICE_NAME)
            fixed = settings.get("fixed_marsi", {})
            net = read_net_load(fixed.get("measured_load_key", "P_objekt_kW"),
                                settings.get("solar", {}).get("actual_power", "P_SE_kW"))
            operation, setpoint = manual_command(manual, net, fixed)
            print(f"Ročni urnik: {manual:.1f} kW (neto {net}) → {operation} {setpoint}")
            return {"success": True, "unique_id": DEVICE_NAME, "timestamp": slot_ms,
                    "power_setpoint[kW]": setpoint, "operation": operation}
        except Exception as exc:
            print(f"Ročni urnik ni uspel ({type(exc).__name__}: {exc}); avtomatika.")
    # Prednost: override > ročni urnik > kolektivni dopust > avtomatika.
    try:
        settings = device_settings(DEVICE_NAME)
        leave = leave_command(slot_ms, settings.get("fixed_marsi", {}),
                              settings.get("solar", {}).get("actual_power", "P_SE_kW"))
    except Exception as exc:
        leave = None
        print(f"NAPAKA: režima ni bilo mogoče upoštevati ({type(exc).__name__}: {exc}); avtomatika.")
    if leave is not None:
        operation, setpoint = leave
        print(f"Kolektivni dopust: samooskrba, setpoint {setpoint}.")
        return {"success": True, "unique_id": DEVICE_NAME, "timestamp": slot_ms,
                "power_setpoint[kW]": setpoint, "operation": operation}
    try:
        settings = device_settings(DEVICE_NAME)
        command = realtime(settings, settings.get("fixed_marsi", {}))
    except Exception as exc:
        command = None
        print(f"Krmiljenje v realnem času ni uspelo ({type(exc).__name__}: {exc}); pošiljam urnik iz baze.")
    if command is not None:
        operation, setpoint = command
        return {"success": True, "unique_id": DEVICE_NAME, "timestamp": slot_ms,
                "power_setpoint[kW]": setpoint, "operation": operation}
    failed = {"success": False, "unique_id": DEVICE_NAME, "timestamp": slot_ms,
              "power_setpoint[kW]": None, "operation": None}
    try:
        current = read_current(slot_ms)
    except Exception as exc:
        return {**failed, "message": f"{type(exc).__name__}: {exc}"}
    if current is None:
        return {**failed, "message": "Za trenutni interval ni urnika v bazi."}
    operation, setpoint = current
    try:
        operation, setpoint = guard(operation, setpoint)
    except Exception as exc:
        print(f"Varovalka ni uspela ({type(exc).__name__}: {exc}); pošiljam urnik iz baze.")
    return {"success": True, "unique_id": DEVICE_NAME, "timestamp": slot_ms,
            "power_setpoint[kW]": setpoint, "operation": operation}


def publish(client):
    payload = build_payload()
    info = client.publish(TOPIC, json.dumps(payload, ensure_ascii=False), retain=False)
    if info.rc != mqtt.MQTT_ERR_SUCCESS:
        print("NAPAKA pri objavi:", mqtt.error_string(info.rc))
    else:
        print("Poslano:", payload)


def seconds_to_next_slot():
    """Do naslednjega pošiljanja: vsakih realtime.interval_min minut (če je vklopljeno), sicer 15 min."""
    try:
        rt = device_settings(DEVICE_NAME).get("fixed_marsi", {}).get("realtime") or {}
        step_ms = int(rt.get("interval_min", 2)) * 60 * 1000 if rt.get("enabled") else SLOT_MS
    except Exception:
        step_ms = SLOT_MS
    now_ms = int(time.time() * 1000)
    return (step_ms - now_ms % step_ms) / 1000 + SEND_DELAY_SECONDS


def main():
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    client.username_pw_set(MQTT_USER, MQTT_PASS)
    client.connect(MQTT_HOST, MQTT_PORT, 60)
    client.loop_start()  # paho se ob izpadu sam ponovno poveže
    try:
        publish(client)  # takoj ob zagonu, nato na vsakih 15 min
        while True:
            time.sleep(seconds_to_next_slot())
            publish(client)
    except KeyboardInterrupt:
        print("Ustavljanje BHEE_simon_MQTT...")
    finally:
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()
