"""Marsigroup – ločen program: vsakih 15 min izračuna urnik in pošlje setpoint.

Vsak 15-min interval (nekaj sekund po začetku):
1) baza: dejanski SOC, kapaciteta, moč + povprečje meritev zadnje ure (poraba, sonce)
2) MarsiPlanner: urnik za danes in jutri (popravek z zadnjo uro, pesimizem, algo_marsi)
3) baza: zapis urnika (device_energy_schedule), TB: napoved (forecast_*, forecasted_soc)
4) MQTT: setpoint za trenutni interval (enako kot BHEE_simon_MQTT.py)

Ko teče ta program, BHEE_simon_MQTT.py ni potreben, no_mqtt_server.py pa Marsigroup
preskoči, če je v devices.json "own_service": true.
"""
import time

import pandas as pd

from client import balance_data_points, to_data_points
from config import to_ms
from marsi.database import MarsiDatabase
from marsi.mqtt_client import MarsiMqtt
from marsi.planner import MEASURED_LOAD, MEASURED_SOLAR, MIN_SOC, MAX_SOC, TZ, MarsiPlanner
from thingsboard_send_data import send_tb_device

DEVICE = "Marsigroup"
LATITUDE, LONGITUDE = 45.87, 15.66   # Slovenska vas 4K, Jesenice na Dolenjskem
SLOT_SECONDS = 15 * 60
SEND_DELAY_SECONDS = 5               # izračun nekaj sekund po začetku intervala
SEND_TO_TB = True


def telemetry(rows, orders, slot, soc, capacity, power):
    """Iste TB točke kot client.build_telemetry (widget jih že pozna)."""
    points = to_data_points(rows) + balance_data_points(orders)
    points.append({"ts": to_ms(slot), "values": {"forecasted_soc[%]": soc * 100}})
    points += [{"ts": to_ms(o["time"]) + SLOT_SECONDS * 1000, "values": {"forecasted_soc[%]": o["soc"] * 100}}
               for o in orders]
    points.append({"ts": to_ms(slot), "values": {
        "battery_model_power[kW]": float(power), "battery_model_capacity[kWh]": float(capacity),
        "battery_model_min_soc[%]": MIN_SOC * 100, "battery_model_max_soc[%]": MAX_SOC * 100}})
    return points


def run_once(db, planner, mqtt):
    now = pd.Timestamp.now(tz=TZ)
    slot = now.floor("15min")
    capacity, power, soc = db.battery()
    measured = db.average([MEASURED_LOAD, MEASURED_SOLAR], slot - pd.Timedelta(hours=1), slot)
    orders, rows, info = planner.plan(now, capacity, power, soc, measured)
    written = db.write_schedule(rows)
    if SEND_TO_TB:
        send_tb_device(telemetry(rows, orders, slot, soc, capacity, power), db.device_id)
    current = rows[0] if rows else {}
    payload = mqtt.publish(to_ms(slot), current.get("operation"), current.get("grid_setpoint_kw"))
    print(f"{slot:%d.%m. %H:%M} SOC {soc:.0%} | zadnja ura neto: izmerjeno "
          f"{info['measured_net'] if info['measured_net'] is None else round(info['measured_net'], 1)} / "
          f"napoved {info['forecast_net'] if info['forecast_net'] is None else round(info['forecast_net'], 1)} kW "
          f"→ razmerje {info['ratio']:.2f}, faktor {info['factor']:.2f} | {written} vrstic v bazo | "
          f"MQTT {payload['operation']} {payload['power_setpoint[kW]']}", flush=True)


def seconds_to_next_slot():
    return SLOT_SECONDS - time.time() % SLOT_SECONDS + SEND_DELAY_SECONDS


def main():
    db = MarsiDatabase(DEVICE)
    planner = MarsiPlanner(DEVICE, LATITUDE, LONGITUDE, log=lambda message: None)
    mqtt = MarsiMqtt(DEVICE)
    mqtt.connect()
    try:
        while True:
            try:
                run_once(db, planner, mqtt)
            except Exception as exc:
                # Izračun ni uspel: pošljemo zadnji shranjeni urnik za ta interval (kot BHEE_simon_MQTT).
                print(f"NAPAKA: {type(exc).__name__}: {exc}", flush=True)
                slot_ms = to_ms(pd.Timestamp.now(tz=TZ).floor("15min"))
                try:
                    stored = db.stored_setpoint(slot_ms) or (None, None)
                    print("Poslano iz shranjenega urnika:",
                          mqtt.publish(slot_ms, *stored, f"Nov izračun ni uspel: {type(exc).__name__}: {exc}"))
                except Exception as fallback_exc:
                    print(f"NAPAKA tudi pri rezervi: {type(fallback_exc).__name__}: {fallback_exc}", flush=True)
            time.sleep(seconds_to_next_slot())
    except KeyboardInterrupt:
        print("Ustavljanje marsi_service ...")
    finally:
        mqtt.close()


if __name__ == "__main__":
    main()
