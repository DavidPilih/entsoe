"""Predogled urnika Intersocks-dev z istim izračunom kot strežnik (client.process_request, dry_run):
nič v SQL in nič na MQTT. POSLJI = True pošlje samo telemetrijo plana (forecast_*, schedule_auto ...) v ThingsBoard.

  python tools/intersocks_dev/trade.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
os.chdir(ROOT)   # cache/ je relativen na koren
import pandas as pd

import client
from config import TZ, fetch_device_id
from thingsboard_send_data import send_tb_device

POSLJI = False
DEVICE = "Intersocks-dev"


def main():
    device_id = fetch_device_id(DEVICE)
    capacity, power, soc = client.fetch_device_parameters(device_id, DEVICE)
    result = client.process_request({"unique_id": DEVICE, "capacity": capacity, "power": power, "soc": soc}, dry_run=True)
    table = pd.DataFrame(result["energy_balance"])
    table.index = pd.to_datetime(table["time"]).dt.tz_localize(TZ)
    columns = ["price", "consumption_kw", "solar_kw", "battery_kw", "grid_kw", "soc"]
    print(table[columns].resample("h").mean().round(2).to_string())
    print(f"Največji odjem {table['grid_kw'].max():.0f} kW, največja oddaja {-table['grid_kw'].min():.0f} kW, "
          f"oddaja dovoljena v {table.groupby(table.index.date)['export_allowed'].sum().to_dict()} četrtur")
    if POSLJI:
        send_tb_device(result["telemetry"], device_id)
    else:
        print("POSLJI = False – nič ni poslano.")


if __name__ == "__main__":
    main()
