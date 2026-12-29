import json
import math
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import paho.mqtt.client as mqtt
import client as request_client
from consumption_fallback import run_with_fallback
from config import MQTT_HOST, MQTT_PORT, db_connect, load_devices, message_unique_id, setpoint_topic_name, to_ms

MQTT_USER = os.getenv("USER_MQTT")
MQTT_PASS = os.getenv("PASSWORD_MQTT")
topic_inp = "controllers/IQFleks/Entsoe/energy_prices/no_params/req"
topic_res = "controllers/IQFleks/Entsoe/energy_prices/no_params/res"
topic_real_time = "controllers/IQFleks/Entsoe/energy_prices/no_params/real_time"  # urna osvežitev
topic_status = "controllers/IQFleks/Entsoe/energy_prices/no_params/res/status"
WATCHDOG_INTERVAL_SECONDS = 10

_device_locks = {}
_locks_guard = threading.Lock()
_refresh_status = {"successful": [], "unsuccessful": []}
_refresh_status_lock = threading.Lock()
_device_status = {}  # zadnji izračun urnika po napravi (urna osvežitev ali MQTT zahtevek)
_device_status_lock = threading.Lock()
_manual_status = {}
_manual_status_lock = threading.Lock()


def report_manual_status(mqtt_client, device_name, success, message):
    device_name = message_unique_id(device_name)
    status = {
        "unique_id": device_name,
        "success": success,
        "timestamp": int(pd.Timestamp.now(tz="UTC").timestamp() * 1000),
    }
    with _manual_status_lock:
        _manual_status[device_name] = status
    print(f"{'OK' if success else 'NAPAKA'} ročni urnik {device_name}: {message}")
    try:
        info = mqtt_client.publish(topic_status, json.dumps({
            "event": "manual_schedule", "manual_schedule": {device_name: status},
        }, ensure_ascii=False), retain=False)
        if info.rc != mqtt.MQTT_ERR_SUCCESS:
            print("NAPAKA pri objavi statusa ročnega urnika:", mqtt.error_string(info.rc))
    except Exception as exc:
        print("NAPAKA pri objavi statusa ročnega urnika:", exc)


def public_status(payload):
    """Status z imeni naprav za MQTT (devices.json "mqtt_unique_id", npr. Intersocks-dev -> Intersocks)."""
    result = dict(payload)
    for key in ("successful", "unsuccessful"):
        result[key] = [message_unique_id(name) for name in payload[key]]
    for key in ("devices", "watchdogs"):
        result[key] = {message_unique_id(name): value for name, value in payload[key].items()}
    return result


def device_lock(name):
    with _locks_guard:
        return _device_locks.setdefault(name, threading.Lock())


def set_refresh_status(successful, unsuccessful):
    with _refresh_status_lock:
        _refresh_status["successful"] = list(successful)
        _refresh_status["unsuccessful"] = list(unsuccessful)


def record_device_status(name, success, message="ok"):
    with _device_status_lock:
        _device_status[name] = {
            "success": success,
            "timestamp": int(pd.Timestamp.now(tz="UTC").timestamp() * 1000),
            "message": message,
        }


def get_devices_status():
    """Status za vse naprave iz devices.json; naprava brez izračuna ima success=None."""
    with _device_status_lock:
        statuses = dict(_device_status)
    return {
        name: statuses.get(name, {"success": None, "timestamp": None, "message": "Urnik še ni izračunan."})
        for name in fetch_device_names()
    }


def get_refresh_status():
    with _refresh_status_lock:
        return {
            "successful": list(_refresh_status["successful"]),
            "unsuccessful": list(_refresh_status["unsuccessful"]),
        }


def resolve_parameters(name, device_id):
    try:
        return request_client.fetch_device_parameters(device_id, name)
    except ValueError as exc:
        raise ValueError(f"Naprava {name!r} nima veljavnih parametrov: {exc}") from exc


def fetch_device_names():
    """Naprave za urno osvežitev = naprave iz devices.json brez "own_service" (npr. marsi_service.py)."""
    return sorted(name for name, settings in load_devices().items() if not settings.get("own_service"))


def wait_for_writes(writer_thread):
    pending = request_client.db_queue
    with pending.all_tasks_done:
        while pending.unfinished_tasks:
            if not writer_thread.is_alive():
                raise RuntimeError("Zapisovalna nit baze ne deluje.")
            pending.all_tasks_done.wait(timeout=0.5)


def update_device(name, device_id, writer_thread, payload=None):
    started = time.perf_counter()
    print(f"[server {name} +0.00s] Berem parametre hranilnika ...", flush=True)
    if not writer_thread.is_alive():
        raise RuntimeError("Zapisovalna nit baze ne deluje.")
    capacity, power, soc = resolve_parameters(name, device_id)
    print(f"[server {name} +{time.perf_counter() - started:.2f}s] Parametri prebrani.", flush=True)
    request = dict(payload or {})
    request["unique_id"] = name
    request.setdefault("capacity", capacity)
    request.setdefault("power", power)
    request.setdefault("soc", soc)
    try:
        print(f"[server {name} +{time.perf_counter() - started:.2f}s] Začenjam pripravo in izračun ...", flush=True)
        # Manjka napoved porabe → požene consumption/consumption2.py in izračun ponovi (consumption_fallback.py).
        result = run_with_fallback(name, lambda: request_client.process_request(request))
        print(f"[server {name} +{time.perf_counter() - started:.2f}s] Izračun in objava končana.", flush=True)
        return result
    finally:
        print(f"[server {name} +{time.perf_counter() - started:.2f}s] Čakam SQL vrsto ...", flush=True)
        wait_for_writes(writer_thread)
        print(f"[server {name} +{time.perf_counter() - started:.2f}s] Zahtevek zaključen.", flush=True)


def refresh_all_devices(mqtt_client, writer_thread, stopping):
    started = time.perf_counter()
    print("[server +0.00s] Iščem naprave za urno osvežitev ...", flush=True)
    device_names = fetch_device_names()
    print(f"[server +{time.perf_counter() - started:.2f}s] Najdene naprave: {device_names}", flush=True)
    successful = []
    unsuccessful = []
    if not device_names:
        set_refresh_status(successful, unsuccessful)
        return
    for name in device_names:
        if stopping.is_set():
            break
        try:
            with device_lock(name):
                device_id = request_client.fetch_device_id(name)
                result = update_device(name, device_id, writer_thread)
                send_response(mqtt_client, result, base_topic=topic_real_time)
                successful.append(name)
                record_device_status(name, True)
        except Exception as exc:
            print(f"NAPAKA pri urni osvežitvi {name!r}: {type(exc).__name__}: {exc}")
            record_device_status(name, False, f"{type(exc).__name__}: {exc}")
            send_response(mqtt_client, {
                "success": False,
                "unique_id": name,
                "error": type(exc).__name__,
                "message": str(exc),
            }, base_topic=topic_real_time)
            unsuccessful.append(name)
    set_refresh_status(successful, unsuccessful)


# Osvežitev vsakih 15 min, 5 min pred vsako četrturo (BHEE_simon_MQTT pošilja ob :00, :15, :30, :45).
REFRESH_MINUTES = (10, 25, 40, 55)


def seconds_until_next_refresh(now=None):
    """Sekunde do naslednje minute iz REFRESH_MINUTES (po celi minuti)."""
    now = now if now is not None else pd.Timestamp.now(tz="UTC")
    hour = now.floor("h")
    candidates = [hour + pd.Timedelta(minutes=m) for m in REFRESH_MINUTES]
    candidates += [hour + pd.Timedelta(hours=1, minutes=m) for m in REFRESH_MINUTES]
    return min((c - now).total_seconds() for c in candidates if c > now)


def hourly_loop(mqtt_client, writer_thread, stopping):
    while not stopping.is_set():
        try:
            refresh_all_devices(mqtt_client, writer_thread, stopping)
        except Exception as exc:
            print(f"NAPAKA pri urni osvežitvi: {type(exc).__name__}: {exc}")
            set_refresh_status([], [])
        stopping.wait(seconds_until_next_refresh())


def get_device_response(payload, writer_thread):
    unique_id = None
    try:
        if not isinstance(payload, dict):
            raise ValueError("Zahtevek mora biti JSON objekt z unique_id.")
        unique_id = payload.get("unique_id")
        if not isinstance(unique_id, str) or not unique_id.strip():
            raise ValueError("unique_id mora biti neprazno ime naprave.")
        with device_lock(unique_id):
            device_id = request_client.fetch_device_id(unique_id)
            result = update_device(unique_id, device_id, writer_thread, payload)
            record_device_status(unique_id, True)
            return result
    except Exception as exc:
        print(f"NAPAKA za {unique_id!r}: {type(exc).__name__}: {exc}")
        if isinstance(unique_id, str) and unique_id.strip():
            record_device_status(unique_id, False, f"{type(exc).__name__}: {exc}")
        return {"success": False, "unique_id": unique_id,
                "error": type(exc).__name__, "message": str(exc)}


MANUAL_TELEMETRY_KEY = "schedule_manual[kW]"
MANUAL_SLOT_MS = 15 * 60 * 1000


def manual_telemetry(device_id, entries):
    """Ročni urnik še v TB telemetrijo (schedule_manual[kW]), da ga widget vidi v živo.
    Vrednost = zapiši točko; None (avtomatika) = izbriši točko v tem intervalu."""
    from thingsboard_send_data import _request, send_tb_device
    points = [{"ts": ts, "values": {MANUAL_TELEMETRY_KEY: value}} for ts, value in entries if value is not None]
    if points:
        send_tb_device(points, device_id)
    ranges = []  # zaporedni intervali brez vrednosti -> en DELETE
    for ts in sorted(ts for ts, value in entries if value is None):
        if ranges and ts == ranges[-1][1]:
            ranges[-1][1] = ts + MANUAL_SLOT_MS
        else:
            ranges.append([ts, ts + MANUAL_SLOT_MS])
    for start, end in ranges:
        _request("DELETE", f"/api/plugins/telemetry/DEVICE/{device_id}/timeseries/delete", params={
            "keys": MANUAL_TELEMETRY_KEY, "deleteAllDataForKeys": "false",
            "startTs": start, "endTs": end - 1, "rewriteLatestIfDeleted": "true"})


def publish_manual_schedule(mqtt_client, device_name, device_id, entries):
    """Oblikuje shranjene ročne intervale in jih pošlje brez izračuna urnika."""
    try:
        manual_telemetry(device_id, entries)
    except Exception as exc:
        print(f"NAPAKA pri zapisu {MANUAL_TELEMETRY_KEY} v TB: {type(exc).__name__}: {exc}", flush=True)
    try:
        capacity, power, soc = request_client.fetch_device_parameters(device_id, device_name)
        today = pd.Timestamp.now(tz="Europe/Ljubljana").normalize()
        tomorrow_ms = to_ms(today + pd.DateOffset(days=1))
        manual_end = max((pd.Timestamp(ts, unit='ms', tz='UTC').tz_convert('Europe/Ljubljana').normalize()
                          + pd.DateOffset(days=1) for ts, _ in entries), default=today + pd.DateOffset(days=1))
        result = request_client.process_request({
            "unique_id": device_name, "capacity": capacity, "power": power, "soc": soc,
            "next_day": any(ts >= tomorrow_ms for ts, _ in entries),
        }, manual_end=manual_end)
        data = result["data"]
        send_response(mqtt_client, result, raise_on_error=True)
    except Exception as exc:
        report_manual_status(mqtt_client, device_name, False, f"{type(exc).__name__}: {exc}")
        return
    report_manual_status(mqtt_client, device_name, True,
                         f"Urnik shranjen; MQTT je sprejel objavo {len(data)} intervalov.")


def send_response(client, result, *, raise_on_error=False, base_topic=topic_res):
    try:
        unique_id = result.get("unique_id") if isinstance(result, dict) else None
        group = unique_id.split("-", 1)[0].strip() if isinstance(unique_id, str) else ""
        response_topic = f"{base_topic}/{group or 'unknown'}"
        if isinstance(unique_id, str):
            result = {**result, "unique_id": message_unique_id(unique_id)}
        info = client.publish(response_topic, json.dumps(result, ensure_ascii=False), retain=False)
        if info.rc != mqtt.MQTT_ERR_SUCCESS:
            raise RuntimeError(mqtt.error_string(info.rc))
    except Exception as exc:
        if raise_on_error:
            raise
        print("NAPAKA pri pošiljanju:", exc)


# Watchdog po napravah: "watchdogs": {"Marsigroup": 0/1, "Deplast": 0/1} v istem sporočilu kot globalni.
# Vrednost naprave se izmenjuje (0/1) samo, dokler je naprava zdrava, sicer obstane (krmilnik vidi izpad):
# - v zadnjih SETPOINT_TIMEOUT_MIN minutah (oz. realtime.interval_min, če je daljši: Marsigroup 15) je prišel setpoint na no_params/res/<naprava> s "success": true
#   (BHEE_simon_MQTT za Marsigroup, deplast_service za Deplast),
# - zadnji izračun urnika za napravo ni bil neuspešen.
SETPOINT_TIMEOUT_MIN = 5
SETPOINT_GRACE_SECONDS = 30  # dovoljena zamuda ukaza, da vrednost ob menjavi četrture ne obstane
_setpoint_seen = {}  # naprava -> (čas v s, success)
_setpoint_lock = threading.Lock()


def watched_devices():
    """Naprave z vklopljenim realtime (fixed_marsi ali control) v devices.json."""
    names = []
    for name, settings in load_devices().items():
        for section in ("fixed_marsi", "control"):
            if ((settings.get(section) or {}).get("realtime") or {}).get("enabled"):
                names.append(name)
                break
    return sorted(names)


def setpoint_timeout_seconds(name):
    """Koliko časa po zadnjem ukazu naprava še velja za zdravo: najmanj 5 min oz. njen interval pošiljanja."""
    settings = load_devices().get(name) or {}
    intervals = [((settings.get(section) or {}).get("realtime") or {}).get("interval_min", 0)
                 for section in ("fixed_marsi", "control")]
    return max(SETPOINT_TIMEOUT_MIN, *intervals) * 60 + SETPOINT_GRACE_SECONDS


def device_healthy(name, now=None):
    now = time.time() if now is None else now
    with _setpoint_lock:
        seen = _setpoint_seen.get(setpoint_topic_name(name))
    if seen is None or not seen[1] or now - seen[0] > setpoint_timeout_seconds(name):
        return False
    with _device_status_lock:
        status = _device_status.get(name)
    return not (status and status.get("success") is False)


def watchdog_loop(client, stopping):
    watchdog = True
    device_watchdogs = {}
    while not stopping.is_set():
        try:
            refresh_status = get_refresh_status()
            with _manual_status_lock:
                manual_status = dict(_manual_status)
            payload = {
                "watchdog": int(watchdog),
                "successful": refresh_status["successful"],
                "unsuccessful": refresh_status["unsuccessful"],
                "manual_schedule": manual_status,
                "devices": get_devices_status(),
            }
            for name in watched_devices():
                value = device_watchdogs.get(name, True)
                if device_healthy(name):
                    value = not value  # izmenjuje se samo, ko je naprava zdrava
                device_watchdogs[name] = value
            payload["watchdogs"] = {name: int(device_watchdogs[name]) for name in watched_devices()}
            client.publish(topic_status, json.dumps(public_status(payload), ensure_ascii=False), retain=False)
        except Exception as exc:
            print("NAPAKA watchdog:", exc)
        watchdog = not watchdog
        if stopping.wait(WATCHDOG_INTERVAL_SECONDS):
            break


def process_message(client, writer_thread, payload):
    send_response(client, get_device_response(payload, writer_thread))


def on_connect(client, userdata, flags, reason_code, properties=None):
    if reason_code == 0:
        client.subscribe(topic_inp)
        client.subscribe(topic_status)
        for name in watched_devices():
            client.subscribe(f"{topic_res}/{setpoint_topic_name(name)}")  # setpointi za watchdog po napravah
        print("Poslušam:", topic_inp)
    else:
        print("NAPAKA povezave MQTT:", reason_code)


def on_message(client, userdata, msg):
    if userdata["stopping"].is_set():
        return
    try:
        payload = json.loads(msg.payload.decode("utf-8"))
        if msg.topic == topic_status:
            if isinstance(payload, dict) and payload.get("event") == "manual_schedule":
                statuses = payload.get("manual_schedule", {})
                if isinstance(statuses, dict):
                    for name, status in statuses.items():
                        if isinstance(status, dict) and status.get("unique_id") == name:
                            with _manual_status_lock:
                                _manual_status[name] = status
                            print(f"Ročni urnik {name}: {status.get('message', '')}")
            return
        if msg.topic.startswith(topic_res + "/"):
            # setpoint naprave (BHEE_simon_MQTT / deplast_service) – samo za watchdog, ni zahtevek
            name = msg.topic[len(topic_res) + 1:]
            ok = isinstance(payload, dict) and bool(payload.get("success"))
            with _setpoint_lock:
                _setpoint_seen[name] = (time.time(), ok)
            return
        userdata["executor"].submit(process_message, client, userdata["writer"], payload)
    except Exception as exc:
        send_response(client, {"success": False, "unique_id": None,
                               "error": type(exc).__name__, "message": str(exc)})


def main():
    stopping = threading.Event()
    executor = ThreadPoolExecutor(max_workers=20)
    writer = None
    scheduler = None
    watchdog = None
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    try:
        db_connect().close()  # preveri povezavo na bazo ob zagonu
        writer = threading.Thread(target=request_client.db_writer_loop, daemon=True)
        writer.start()
        client.username_pw_set(MQTT_USER, MQTT_PASS)
        client.user_data_set({"executor": executor, "writer": writer, "stopping": stopping})
        client.on_connect = on_connect
        client.on_message = on_message
        client.connect(MQTT_HOST, MQTT_PORT, 60)
        client.loop_start()
        scheduler = threading.Thread(target=hourly_loop, args=(client, writer, stopping))
        scheduler.start()
        watchdog = threading.Thread(target=watchdog_loop, args=(client, stopping))
        watchdog.start()
        while not stopping.wait(1):
            if not writer.is_alive():
                raise RuntimeError("Zapisovalna nit baze se je ustavila.")
    except KeyboardInterrupt:
        print("Ustavljanje strežnika...")
    except Exception as exc:
        print(f"NAPAKA strežnika: {type(exc).__name__}: {exc}")
    finally:
        stopping.set()
        if scheduler is not None:
            scheduler.join()
        if watchdog is not None:
            watchdog.join()
        executor.shutdown(wait=True)
        if writer is not None and writer.is_alive():
            request_client.db_queue.put(None)
            writer.join()
        client.disconnect()
        client.loop_stop()


if __name__ == "__main__":
    main()
