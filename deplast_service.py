"""deplast_service – krmiljenje baterije Deplast v realnem času (enak način kot Marsigroup v BHEE_simon_MQTT.py).

Ločen program, Marsigroup ne uporablja. Vsake realtime.interval_min (2) minute:
1) iz baze prebere urnik (device_energy_schedule, izračuna ga no_mqtt_server z DP po spot cenah),
2) prebere dejanski SOC in izmerjeni NETO odjem = P_prag_kW + P_HEE_kW (povprečje avg_minutes = 10 min),
   (meritev sonca ne deluje; neto = poraba − sonce je iz praga in baterije vseeno pravilen),
3) izračuna setpoint na pragu in ga pošlje na no_params/res/Deplast (enak format kot Marsigroup).

Urnik pove, KAJ baterija dela in DO KDAJ (blok polnjenja/praznjenja), realtime pa KOLIKO:
- praznjenje: P = moč trenutne četrture iz urnika (najdražje ure), omejena z dejanskim SOC,
  setpoint = neto − P; prodaja samo, kjer jo urnik načrtuje, sicer pokriva porabo; med delavniki nikoli pod 0 (zero export), ob vikendih ne pod −export_limit_kw (175),
- polnjenje iz omrežja: P = manjkajoča energija bloka / čas do konca bloka, setpoint = neto + P ≤ charge_grid_limit_kw;
  polnjenje iz sonca nikoli ne kupuje iz omrežja,
- mirovanje: setpoint = neto (baterija ne dela), a najmanj 0 med delavniki (presežek sonca gre v baterijo)
  oziroma −export_limit_kw ob vikendih,
- režim (widget Režimi, rezerva devices.json "regime_periods"): "trgovanje_s_prevzemom" in "trgovanje_brez_prevzema"
  veljata kot vikend, oddaja je dovoljena vsak dan; brez prevzema se baterija nikoli ne polni iz omrežja,
- oddaja v izgubi (BSP − strošek < 0, forecast_sell_price iz izračuna): višek sonca gre v baterijo, dokler je
  prostor, baterija ne prazni v omrežje; prostor, ki ga urnik hrani za še cenejše ure, ostane prost,
- prazna baterija (SOC ≤ min) in ne polni: self_consumption 0.
Če realtime ne uspe (ni meritev), pošlje setpoint iz urnika, omejen z istimi mejami.

- "export_min_price_eur_mwh" (Intersocks): v četrturi z BSP pod mejo baterija nikoli ne oddaja (kot zero export);
  podatek je forecast_export_allowed iz izračuna, brez njega oddaja ni dovoljena.
  Dan brez take četrture: ves dan operation "self_consumption" in setpoint 0. Dan z vsaj eno tako četrturo:
  ves dan operation "trading", setpoint po urniku/realtime.
  Izjema: jutri je tak dan in sonce baterije do prve prodaje ne bo napolnilo → danes self_consumption po urniku
  (urnik hrani energijo za jutri) namesto 0.

Nastavitve: devices.json "Deplast" → "control". Zagon (iz mape Weintek): py .\\deplast_service.py
Druga naprava z enako regulacijo: okoljska spremenljivka REALTIME_DEVICE (npr. Intersocks-dev), svoj proces.
"""
import json
import os
import time

import paho.mqtt.client as mqtt

from config import MQTT_HOST, MQTT_PORT, db_connect, db_device_name, device_settings, measure_device_name, message_unique_id, setpoint_topic_name

DEVICE_NAME = os.getenv("REALTIME_DEVICE", "Deplast")
TOPIC = f"controllers/IQFleks/Entsoe/energy_prices/no_params/res/{setpoint_topic_name(DEVICE_NAME)}"
TZ = "Europe/Ljubljana"
SLOT_MS = 15 * 60 * 1000
SEND_DELAY_SECONDS = 5
MIN_SOC_PERCENT = 5.
LOOKAHEAD_HOURS = 36  # koliko urnika naprej beremo (blok se lahko nadaljuje čez polnoč)

MQTT_USER = os.getenv("USER_MQTT")
MQTT_PASS = os.getenv("PASSWORD_MQTT")


# ---------------------------------------------------------------- čiste funkcije (testi: test_deplast.py)

def slot_kind(operation, auto):
    """Vrsta intervala iz urnika: "charge" (polnjenje), "discharge" (praznjenje) ali "idle"."""
    auto = auto or 0.
    if auto > 1e-3:
        return "charge"
    if auto < -1e-3:
        return "discharge"
    return "idle"


def current_block(slots, now_ms):
    """(vrsta, konec bloka v ms, načrtovana energija bloka od zdaj naprej v kWh – brez predznaka).

    slots: [(timestamp_ms, operation, auto, setpoint)] urejeni po času, prvi = trenutni interval.
    power_kw se ne rabi: auto je delež moči, energija = |auto| × moč × 0,25 h → vrnemo vsoto |auto| × čas [h],
    klicatelj pomnoži z močjo. Delež trenutnega intervala se šteje samo za preostanek intervala.
    """
    if not slots:
        return None
    kind = slot_kind(slots[0][1], slots[0][2])
    end_ms = slots[0][0] + SLOT_MS
    share_hours = abs(slots[0][2] or 0.) * max(0., end_ms - now_ms) / 3_600_000
    previous = slots[0][0]
    for ts, operation, auto, _ in slots[1:]:
        if ts != previous + SLOT_MS or slot_kind(operation, auto) != kind:
            break
        share_hours += abs(auto or 0.) * SLOT_MS / 3_600_000
        end_ms = ts + SLOT_MS
        previous = ts
    return kind, end_ms, share_hours


def floor_setpoint(control, workday):
    """Najnižji dovoljen setpoint na pragu: 0 med delavniki (zero export), sicer −export_limit_kw."""
    if workday and control.get("workday_no_export", True):
        return 0.
    return -float(control.get("export_limit_kw", 175))


def loss_setpoint(slots, net_kw, market):
    """Najnižji setpoint, ko je oddaja v izgubi; None, če ni v izgubi ali cene ni.

    market: {timestamp_ms: (zaslužek oddaje EUR/MWh, načrtovan prag kW)}. Višek sonca gre v baterijo (0). Izjema:
    če urnik polni pozneje v še cenejši uri, odda načrtovani del viška, nepričakovani del pa vseeno shrani."""
    sell, planned_grid = (market or {}).get(slots[0][0], (None, None))
    if sell is None or sell >= 0:
        return None
    if net_kw >= 0:
        return 0.
    later = [market[ts][0] for ts, operation, auto, _ in slots[1:]
             if slot_kind(operation, auto) == "charge" and ts in market and market[ts][0] is not None]
    if planned_grid is not None and later and min(later) < sell - 1e-6:
        return max(net_kw, min(0., planned_grid))
    return 0.


def realtime_command(now_ms, slots, soc_pct, capacity_kwh, net_kw, control, power_kw, workday,
                     solar_only=False, market=None):
    """(operation, setpoint [kW] na pragu: + odjem, − oddaja) ali None, če ni podatkov. Čista funkcija.

    workday: zero export (navadni režim med delavniki). solar_only: baterija se ne polni iz omrežja.
    market: zaslužek oddaje in načrtovan prag po intervalih (loss_setpoint); brez njega dela kot prej."""
    if soc_pct is None or capacity_kwh is None or net_kw is None or not slots:
        return None
    floor = floor_setpoint(control, workday)
    loss = loss_setpoint(slots, net_kw, market)
    if loss is not None and (soc_pct < 100 or net_kw >= 0):
        floor = max(floor, loss)
    grid_limit = float(control.get("charge_grid_limit_kw", 400))
    min_soc = float(control.get("min_soc_pct", MIN_SOC_PERCENT))
    kind, end_ms, share_hours = current_block(slots, now_ms)
    hours = max((end_ms - now_ms) / 3_600_000, 1 / 30)  # najmanj 2 min
    _, planned_operation, auto, _ = slots[0]
    planned = abs(auto or 0.) * power_kw                       # moč baterije v tej četrturi po urniku
    slot_hours = max((slots[0][0] + SLOT_MS - now_ms) / 3_600_000, 1 / 30)
    operation, setpoint = "self_consumption", net_kw           # mirovanje: baterija ne dela
    if kind == "charge" and soc_pct < 100:
        missing = (100 - soc_pct) / 100 * capacity_kwh
        if planned_operation == "charging" and not solar_only:  # iz omrežja: energija bloka enakomerno
            energy = min(missing, share_hours * power_kw)
            battery = min(power_kw * float(control.get("charge_power_frac", 1.)), energy / hours)
            operation, setpoint = "charging", net_kw + battery
        else:                                                  # samo iz viška sonca, brez nakupa iz omrežja
            setpoint = min(max(net_kw, 0.), net_kw + min(planned, missing / slot_hours))
    elif soc_pct <= min_soc:
        return "self_consumption", 0.0
    elif kind == "discharge":
        available = (soc_pct - min_soc) / 100 * capacity_kwh
        battery = min(planned, available / slot_hours)
        if planned_operation == "discharging":                 # načrtovana prodaja
            setpoint = max(floor, net_kw - battery)
            return ("discharging" if setpoint < 0 else "self_consumption"), round(min(grid_limit, setpoint), 1)
        setpoint = max(min(net_kw, 0.), net_kw - battery)      # samo za lastno porabo, brez prodaje
    return operation, round(min(grid_limit, max(floor, setpoint)), 1)


def fills_before_sale(soc_pct, capacity_kwh, charge_kw, min_soc_pct, rows, tomorrow_ms):
    """Ali bo baterija do prve jutrišnje prodaje polna, če danes ne hrani energije? None, če podatki manjkajo.

    rows: [(timestamp_ms, neto odjem kW, prodaja dovoljena)] po času od trenutnega intervala. Danes baterija pokriva
    porabo in shranjuje višek (setpoint 0), jutri do prodaje se samo polni iz viška sonca."""
    if soc_pct is None or not capacity_kwh or not rows:
        return None
    low = min_soc_pct / 100 * capacity_kwh
    energy, previous = soc_pct / 100 * capacity_kwh, None
    for ts, net_kw, allowed in rows:
        if previous is not None and ts != previous + SLOT_MS:
            return None
        if ts >= tomorrow_ms and allowed:
            return energy >= 0.99 * capacity_kwh
        change = min(-net_kw, charge_kw) * SLOT_MS / 3_600_000
        if change > 0:
            energy = min(capacity_kwh, energy + change)
        elif ts < tomorrow_ms:
            energy = max(min(energy, low), energy + change)
        previous = ts
    return None


def clamp_schedule(operation, setpoint, control, workday, solar_only=False):
    """Setpoint iz urnika (rezerva) omejen na iste meje kot realtime."""
    if solar_only and operation == "charging":
        return "self_consumption", 0.0   # brez prevzema: brez polnjenja iz omrežja
    if setpoint is None:
        return operation, None
    floor = floor_setpoint(control, workday)
    setpoint = max(floor, min(float(control.get("charge_grid_limit_kw", 400)), float(setpoint)))
    if operation == "discharging" and setpoint >= 0:
        operation = "self_consumption"
    return operation, round(setpoint, 1)


def active_override(control, now_ms):
    """Ročna prednost "override": {"until": "YYYY-MM-DD HH:MM", "operation": ..., "setpoint": ...}."""
    override = control.get("override")
    if not override:
        return None
    import pandas as pd
    until_ms = int(pd.Timestamp(override["until"], tz=TZ).timestamp() * 1000)
    if now_ms >= until_ms:
        return None
    setpoint = override.get("setpoint")
    return override.get("operation", "self_consumption"), None if setpoint is None else float(setpoint)


# ---------------------------------------------------------------- branje iz baze

def read_slots(slot_ms):
    """Urnik od trenutnega intervala naprej: [(ts_ms, operation, auto, grid_setpoint_kw)]."""
    conn = db_connect(readonly=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                'SELECT s."timestamp", s.auto_operation, s.auto, s.grid_setpoint_kw FROM device_energy_schedule s '
                'JOIN device d ON d.id = s.device_id '
                'WHERE d.name = %s AND s."timestamp" >= %s AND s."timestamp" < %s AND s.auto_operation IS NOT NULL '
                'ORDER BY s."timestamp"',
                (db_device_name(DEVICE_NAME), slot_ms, slot_ms + LOOKAHEAD_HOURS * 3_600_000))
            rows = cur.fetchall()
    finally:
        conn.close()
    slots = [(int(ts), op, None if auto is None else float(auto), None if sp is None else float(sp))
             for ts, op, auto, sp in rows]
    return slots if slots and slots[0][0] == slot_ms else []


def read_market(slot_ms):
    """{timestamp_ms: (zaslužek oddaje EUR/MWh, načrtovan prag kW)} iz zadnjega urnega izračuna (telemetrija)."""
    from client import SELL_PRICE_KEY
    keys = [SELL_PRICE_KEY, "forecast_grid[kW]"]
    conn = db_connect(readonly=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                'SELECT t.ts, kd.key, coalesce(t.dbl_v, t.long_v) FROM ts_kv t '
                'JOIN key_dictionary kd ON kd.key_id = t."key" JOIN device d ON d.id = t.entity_id '
                'WHERE d.name = %s AND kd.key = ANY(%s) AND t.ts >= %s AND t.ts < %s',
                (db_device_name(DEVICE_NAME), keys, slot_ms, slot_ms + LOOKAHEAD_HOURS * 3_600_000))
            rows = cur.fetchall()
    finally:
        conn.close()
    values = {}
    for ts, key, value in rows:
        if value is not None:
            values.setdefault(int(ts), {})[key] = float(value)
    return {ts: (item.get(keys[0]), item.get(keys[1])) for ts, item in values.items()}


def read_export_allowed(slot_ms):
    """Ali sme baterija v tem intervalu oddajati (telemetrija zadnjega izračuna). Brez podatka False (varno)."""
    from client import EXPORT_ALLOWED_KEY
    conn = db_connect(readonly=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                'SELECT coalesce(t.dbl_v, t.long_v) FROM ts_kv t '
                'JOIN key_dictionary kd ON kd.key_id = t."key" JOIN device d ON d.id = t.entity_id '
                'WHERE d.name = %s AND kd.key = %s AND t.ts = %s',
                (db_device_name(DEVICE_NAME), EXPORT_ALLOWED_KEY, slot_ms))
            row = cur.fetchone()
    finally:
        conn.close()
    return row is not None and row[0] is not None and float(row[0]) > 0


def read_trading_day(slot_ms):
    """True, če je v koledarskem dnevu vsaj ena četrtura z dovoljeno oddajo (BSP ≥ meja), tudi če je že mimo."""
    import pandas as pd
    from client import EXPORT_ALLOWED_KEY
    day = pd.Timestamp(slot_ms, unit="ms", tz="UTC").tz_convert(TZ).normalize()
    start_ms, end_ms = (int(t.timestamp() * 1000) for t in (day, day + pd.DateOffset(days=1)))
    conn = db_connect(readonly=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                'SELECT max(coalesce(t.dbl_v, t.long_v)) FROM ts_kv t '
                'JOIN key_dictionary kd ON kd.key_id = t."key" JOIN device d ON d.id = t.entity_id '
                'WHERE d.name = %s AND kd.key = %s AND t.ts >= %s AND t.ts < %s',
                (db_device_name(DEVICE_NAME), EXPORT_ALLOWED_KEY, start_ms, end_ms))
            row = cur.fetchone()
    finally:
        conn.close()
    return row is not None and row[0] is not None and float(row[0]) > 0


def read_forecast_rows(slot_ms, end_ms):
    """[(timestamp_ms, napovedan neto odjem kW, prodaja dovoljena)] v [slot_ms, end_ms); vrstice brez napovedi izpusti."""
    from client import EXPORT_ALLOWED_KEY
    load, solar = "forecast_consumption[kW]", "forecast_solar[kW]"
    conn = db_connect(readonly=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                'SELECT t.ts, kd.key, coalesce(t.dbl_v, t.long_v) FROM ts_kv t '
                'JOIN key_dictionary kd ON kd.key_id = t."key" JOIN device d ON d.id = t.entity_id '
                'WHERE d.name = %s AND kd.key = ANY(%s) AND t.ts >= %s AND t.ts < %s',
                (db_device_name(DEVICE_NAME), [load, solar, EXPORT_ALLOWED_KEY], slot_ms, end_ms))
            found = cur.fetchall()
    finally:
        conn.close()
    values = {}
    for ts, key, value in found:
        if value is not None:
            values.setdefault(int(ts), {})[key] = float(value)
    return [(ts, item[load] - item[solar], item.get(EXPORT_ALLOWED_KEY, 0) > 0)
            for ts, item in sorted(values.items()) if load in item and solar in item]


def hold_for_tomorrow(slot_ms, settings, control):
    """True, če je jutri dan trgovanja in sonce baterije do prve prodaje ne bo napolnilo (energijo hranimo že danes)."""
    import pandas as pd
    today = pd.Timestamp(slot_ms, unit="ms", tz="UTC").tz_convert(TZ).normalize()
    tomorrow_ms, end_ms = (int((today + pd.DateOffset(days=d)).timestamp() * 1000) for d in (1, 2))
    if not read_trading_day(tomorrow_ms):
        return False
    keys = settings.get("keys", {})
    capacity = settings.get("capacity_kwh") or read_latest(keys.get("capacity", "HEE_kWh_nazivna"))
    full = fills_before_sale(read_latest(keys.get("soc", "HEE_SOC")), capacity,
                             float(settings.get("power_kw", 300)) * float(control.get("charge_power_frac", 1.)),
                             float(control.get("min_soc_pct", MIN_SOC_PERCENT)),
                             read_forecast_rows(slot_ms, end_ms), tomorrow_ms)
    if full is None:
        print("Jutri je dan trgovanja, a manjka SOC ali napoved; danes setpoint 0.", flush=True)
    return full is False


def read_latest(key):
    conn = db_connect(readonly=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                'SELECT coalesce(t.dbl_v, t.long_v) FROM ts_kv_latest t '
                'JOIN key_dictionary kd ON kd.key_id = t."key" JOIN device d ON d.id = t.entity_id '
                'WHERE d.name = %s AND kd.key = %s', (measure_device_name(DEVICE_NAME), key))
            row = cur.fetchone()
    finally:
        conn.close()
    return None if row is None or row[0] is None else float(row[0])


def read_net_load(keys, minutes):
    """Neto odjem [kW] = vsota povprečij ključev (P_prag_kW + P_HEE_kW) zadnjih minut; None, če kak manjka."""
    end_ms = int(time.time() * 1000)
    conn = db_connect(readonly=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                'SELECT kd.key, avg(coalesce(t.dbl_v, t.long_v)) FROM ts_kv t '
                'JOIN key_dictionary kd ON kd.key_id = t."key" JOIN device d ON d.id = t.entity_id '
                'WHERE d.name = %s AND kd.key = ANY(%s) AND t.ts >= %s AND t.ts < %s GROUP BY kd.key',
                (measure_device_name(DEVICE_NAME), list(keys), end_ms - minutes * 60_000, end_ms))
            values = {key: float(value) for key, value in cur.fetchall() if value is not None}
    finally:
        conn.close()
    if any(key not in values for key in keys):
        return None
    return sum(values[key] for key in keys)


# ---------------------------------------------------------------- en korak

def build_payload():
    import pandas as pd
    from client import NORMAL_REGIME, TRADE_SOLAR_REGIME, is_slovenian_holiday, load_regimes, trading_regime
    now_ms = int(time.time() * 1000)
    slot_ms = now_ms // SLOT_MS * SLOT_MS
    settings = device_settings(DEVICE_NAME)
    unique_id = message_unique_id(DEVICE_NAME)
    control = settings.get("control") or {}
    trading_day = False
    def ok(operation, setpoint, source):
        if trading_day and source != "override":
            operation = "trading"
        print(f"[{source}] {regime} {operation} {setpoint}", flush=True)  # vir: realtime / schedule / override
        return {"success": True, "unique_id": unique_id, "timestamp": slot_ms,
                "power_setpoint[kW]": setpoint, "operation": operation}
    regime = ""
    override = active_override(control, now_ms)
    if override is not None:
        return ok(*override, "override")
    now = pd.Timestamp(now_ms, unit="ms", tz="UTC").tz_convert(TZ)
    regime = trading_regime(control, load_regimes(DEVICE_NAME), now.date())
    workday = now.weekday() < 5 and not is_slovenian_holiday(now.date()) and regime == NORMAL_REGIME
    solar_only = regime == TRADE_SOLAR_REGIME
    if control.get("export_min_price_eur_mwh") is not None:
        try:
            trading_day = read_trading_day(slot_ms)
        except Exception as exc:
            print(f"Dneva trgovanja ni bilo mogoče prebrati ({type(exc).__name__}); samo lastna raba.", flush=True)
        hold = False
        if not trading_day:
            try:
                hold = hold_for_tomorrow(slot_ms, settings, control)
            except Exception as exc:
                print(f"Jutrišnjega dne ni bilo mogoče preveriti ({type(exc).__name__}); danes setpoint 0.", flush=True)
            if not hold:
                return ok("self_consumption", 0.0, "dan pod mejo cene")
            print("Jutri je dan trgovanja in sonce baterije ne bo napolnilo: hranim energijo po urniku.", flush=True)
        try:
            allowed = trading_day and read_export_allowed(slot_ms)
        except Exception as exc:
            allowed = False
            print(f"Dovoljenja za oddajo ni bilo mogoče prebrati ({type(exc).__name__}); brez oddaje.", flush=True)
        workday = workday or not allowed   # brez oddaje = enake meje kot delavnik (zero export)
    try:
        slots = read_slots(slot_ms)
    except Exception as exc:
        return {"success": False, "unique_id": unique_id, "timestamp": slot_ms, "power_setpoint[kW]": None,
                "operation": None, "message": f"{type(exc).__name__}: {exc}"}
    if not slots:
        return {"success": False, "unique_id": unique_id, "timestamp": slot_ms, "power_setpoint[kW]": None,
                "operation": None, "message": "Za trenutni interval ni urnika v bazi."}
    rt = control.get("realtime") or {}
    if rt.get("enabled"):
        try:
            keys = settings.get("keys", {})
            soc = read_latest(keys.get("soc", "HEE_SOC"))
            capacity = settings.get("capacity_kwh") or read_latest(keys.get("capacity", "HEE_kWh_nazivna"))
            net = read_net_load(control.get("net_load_keys", ["P_prag_kW", "P_HEE_kW"]),
                                rt.get("avg_minutes", 10))
            try:
                market = read_market(slot_ms)
            except Exception as exc:
                market = {}
                print(f"Cene oddaje ni bilo mogoče prebrati ({type(exc).__name__}).", flush=True)
            if market.get(slot_ms, (None,))[0] is None:
                print("Cene oddaje za ta interval ni; višek sonca po urniku.", flush=True)
            command = realtime_command(now_ms, slots, soc, capacity, net, control,
                                       float(settings.get("power_kw", 300)), workday, solar_only, market)
            if command is not None:
                return ok(*command, "realtime")
            print("Realtime: manjka SOC, kapaciteta ali meritev neto odjema; pošiljam urnik iz baze.", flush=True)
        except Exception as exc:
            print(f"Realtime ni uspel ({type(exc).__name__}: {exc}); pošiljam urnik iz baze.", flush=True)
    _, operation, _, setpoint = slots[0]
    return ok(*clamp_schedule(operation, setpoint, control, workday, solar_only), "schedule")


def publish(client):
    payload = build_payload()
    if (device_settings(DEVICE_NAME).get("control") or {}).get("dry_run"):
        print("SUHI TEK (ne pošiljam):", payload, flush=True)
        return
    info = client.publish(TOPIC, json.dumps(payload, ensure_ascii=False), retain=False)
    if info.rc != mqtt.MQTT_ERR_SUCCESS:
        print("NAPAKA pri objavi:", mqtt.error_string(info.rc), flush=True)
    else:
        print("Poslano:", payload, flush=True)


def seconds_to_next_send():
    try:
        rt = (device_settings(DEVICE_NAME).get("control") or {}).get("realtime") or {}
        step_ms = int(rt.get("interval_min", 2)) * 60_000 if rt.get("enabled") else SLOT_MS
    except Exception:
        step_ms = SLOT_MS
    now_ms = int(time.time() * 1000)
    return (step_ms - now_ms % step_ms) / 1000 + SEND_DELAY_SECONDS


def main():
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    client.username_pw_set(MQTT_USER, MQTT_PASS)
    client.connect(MQTT_HOST, MQTT_PORT, 60)
    client.loop_start()
    try:
        while True:
            try:
                publish(client)
            except Exception as exc:
                print(f"NAPAKA: {type(exc).__name__}: {exc}", flush=True)
            time.sleep(seconds_to_next_send())
    except KeyboardInterrupt:
        print("Ustavljanje deplast_service ...")
    finally:
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()
