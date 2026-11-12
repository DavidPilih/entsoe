"""Marsigroup – vsakih 15 min: meritve → urnik → baza + ThingsBoard → setpoint na MQTT.

Zagon (iz mape novo/):  python -m services.marsi_service
Nadomesti BHEE_simon_MQTT.py. Stari no_mqtt_server.py naj Marsigroup preskoči
("own_service": true v devices.json), sicer bi vsako uro prepisal ta urnik.
"""
import time

import pandas as pd

from algorithms.water_level import Battery
from config import MQTT_RESPONSE_TOPIC, TZ, MarsiConfig, to_ms
from connectors import weather
from connectors.database import Database
from connectors.mqtt import Mqtt, setpoint_payload
from connectors.thingsboard import ThingsBoard
from devices import marsi
from devices.schedule import database_rows, operation, telemetry

SLOT_SECONDS = 15 * 60
DELAY_SECONDS = 5        # izračun nekaj sekund po začetku intervala
SEND_TO_TB = True


def run_once(cfg, db, tb, mqtt, device_id):
    now = pd.Timestamp.now(tz=TZ)
    slot = now.floor("15min").tz_localize(None)          # lokalni čas brez cone

    # 1) Baterija in meritve zadnje ure (baza)
    values = db.latest(device_id, [cfg.soc_key, cfg.capacity_key, *cfg.power_keys])
    battery = Battery(capacity_kwh=values[cfg.capacity_key],
                      power_kw=min(values[k] for k in cfg.power_keys),
                      soc=values[cfg.soc_key] / 100, min_soc=cfg.min_soc, max_soc=cfg.max_soc)
    measured = db.averages(device_id, [cfg.measured_load_key, cfg.measured_solar_key],
                           slot - pd.Timedelta(hours=1), slot)

    # 2) Napovedi: sonce (Open-Meteo × nazivna × faktor), poraba (baza)
    times = marsi.timeline(slot)
    rated = db.latest(db.device_id(cfg.solar_device), [cfg.solar_rated_key])[cfg.solar_rated_key]
    rad = weather.at(weather.radiation(cfg.latitude, cfg.longitude, times[0].date(), times[-1].date()), times)
    solar = [marsi.solar_kw(rated, r, cfg.solar_factor) for r in rad]
    load = db.series(device_id, cfg.load_forecast_key, times)

    # 3) Izračun (brez IO)
    steps, info = marsi.make_plan(slot, battery, cfg, times, solar, load,
                                  measured.get(cfg.measured_load_key), measured.get(cfg.measured_solar_key))

    # 4) Zapis in pošiljanje
    options = {"empty_soc": cfg.min_soc if cfg.empty_zero_setpoint else None,
               "idle_setpoint": cfg.idle_setpoint_kw, "full_soc": cfg.max_soc}
    db.write_schedule(device_id, database_rows(steps, battery.power_kw, **options))
    if SEND_TO_TB:
        tb.send(device_id, telemetry(steps, slot, battery))
    op, setpoint = operation(steps[0], **options)
    if cfg.empty_zero_setpoint and battery.soc <= cfg.min_soc and op != "charging":
        op, setpoint = "self_consumption", 0.   # varovalka: dejansko prazna, BMS ne prazni
    mqtt.publish(MQTT_RESPONSE_TOPIC.format(name=cfg.name), setpoint_payload(cfg.name, to_ms(slot), op, setpoint))

    fmt = lambda v: "–" if v is None else f"{v:.1f}"
    print(f"{slot:%d.%m. %H:%M} SOC {battery.soc:.0%} | neto zadnje ure {fmt(info.measured_net)} / "
          f"napoved {fmt(info.forecast_net)} kW → ×{info.factor:.2f} | {op} {setpoint}", flush=True)


def fallback(cfg, db, mqtt, device_id, exc):
    """Izračun ni uspel: pošlji že shranjeni setpoint za ta interval (kot BHEE_simon_MQTT)."""
    slot_ms = to_ms(pd.Timestamp.now(tz=TZ).floor("15min"))
    stored = db.stored_setpoint(device_id, slot_ms) or (None, None)
    payload = setpoint_payload(cfg.name, slot_ms, *stored, f"Nov izračun ni uspel: {type(exc).__name__}: {exc}")
    print("Poslano iz shranjenega urnika:", mqtt.publish(MQTT_RESPONSE_TOPIC.format(name=cfg.name), payload))


def main():
    db, tb, mqtt = Database(), ThingsBoard(), Mqtt()
    mqtt.connect()
    cfg, device_id = MarsiConfig(), None
    try:
        while True:
            try:
                cfg = MarsiConfig.load()      # devices.json se bere vsakič (sprememba brez ponovnega zagona)
                device_id = db.device_id(cfg.name)
                run_once(cfg, db, tb, mqtt, device_id)
            except Exception as exc:
                print(f"NAPAKA: {type(exc).__name__}: {exc}", flush=True)
                try:
                    if device_id is not None:
                        fallback(cfg, db, mqtt, device_id, exc)
                except Exception as fallback_exc:
                    print(f"NAPAKA tudi pri rezervi: {type(fallback_exc).__name__}: {fallback_exc}", flush=True)
            time.sleep(SLOT_SECONDS - time.time() % SLOT_SECONDS + DELAY_SECONDS)
    except KeyboardInterrupt:
        print("Ustavljanje marsi_service ...")
    finally:
        mqtt.close()


if __name__ == "__main__":
    main()
