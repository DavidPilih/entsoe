"""Testni izračun za Marsigroup: današnji dan od 00:00, baterija prazna.

Urnik se NE zapiše v bazo (device_energy_schedule), da ga BHEE_simon_MQTT.py ne pošlje
na baterijo. V ThingsBoard (naprava Marsigroup) gre samo napoved (schedule_auto, forecast_*).
"""
import pandas as pd

from client import fetch_device_id, fetch_device_parameters, process_request
from thingsboard_send_data import send_tb_device

DEVICE = "Marsigroup"
START_TIME = "12:00"
SOC = 0.45                    # prazna baterija
LATITUDE, LONGITUDE = 45.87, 15.66   # Slovenska vas 4K, Jesenice na Dolenjskem
SEND_TO_TB = True

today = pd.Timestamp.now(tz="Europe/Ljubljana").strftime("%Y-%m-%d")
device_id = fetch_device_id(DEVICE)
capacity, power, _ = fetch_device_parameters(device_id, DEVICE)
print(f"{DEVICE}: kapaciteta {capacity} kWh, moč {power} kW, SOC {SOC}")

result = process_request({
    "unique_id": DEVICE, "capacity": capacity, "power": power, "soc": SOC,
    "date": today, "start_time": START_TIME, "next_day": False,
    "latitude": LATITUDE, "longitude": LONGITUDE,
}, dry_run=True)

# Povzetek po urah: moč baterije in omrežja [kW], SOC, rezultat [EUR].
df = pd.DataFrame(result["energy_balance"])
df["time"] = pd.to_datetime(df["time"])
hourly = df.set_index("time").resample("1h").agg({
    "buy_price": "mean", "solar_kw": "mean", "consumption_kw": "mean",
    "battery_kw": "mean", "grid_kw": "mean", "soc": "last", "result_eur": "sum"})
pd.set_option("display.width", 160)
print(hourly.round(2).to_string())
print(f"Skupni rezultat dneva: {df['result_eur'].sum():.2f} EUR")

if SEND_TO_TB:
    send_tb_device(result["telemetry"], device_id)
    print(f"Poslano v ThingsBoard: {len(result['telemetry'])} točk.")

# Graf: moči [kW] in SOC [%] po 15 minutah, VT blok osenčen.
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
fig, ax = plt.subplots(figsize=(13, 6))
high = df["buy_price"] == df["buy_price"].max()
for t in df.loc[high, "time"]:
    ax.axvspan(t, t + pd.Timedelta(minutes=15), color="#f4c2c2", alpha=.35, lw=0)
ax.bar(df["time"], df["battery_kw"], width=pd.Timedelta(minutes=13), align="edge",
       color=["#2e8b57" if b > 0 else "#e67e22" for b in df["battery_kw"]], alpha=.7,
       label="baterija [kW] (+ polni, − prazni)")
ax.step(df["time"], df["grid_kw"], where="post", color="#c0392b", lw=2.2, label="omrežje [kW]")
ax.step(df["time"], df["consumption_kw"], where="post", color="#333", lw=1.3, ls="--", label="poraba [kW]")
ax.step(df["time"], df["solar_kw"], where="post", color="#f1c40f", lw=2, label="sonce [kW]")
ax.axhline(0, color="#888", lw=.8)
ax.set_ylabel("moč [kW]")
ax2 = ax.twinx()
ax2.plot(df["time"] + pd.Timedelta(minutes=15), df["soc"] * 100, color="#2980b9", lw=2, label="SOC [%]")
ax2.set_ylim(0, 105)
ax2.set_ylabel("SOC [%]")
h1, l1 = ax.get_legend_handles_labels()
h2, l2 = ax2.get_legend_handles_labels()
ax.legend(h1 + h2, l1 + l2, loc="upper left", fontsize=9)
peak_kw = df.loc[(df["time"].dt.hour >= 6) & (df["time"].dt.hour < 14), "grid_kw"].max()
ax.set_title(f"{DEVICE} {today} – start {START_TIME}, SOC {SOC:.0%} – strošek {-df['result_eur'].sum():.2f} € "
             f"– max odjem 6–14 {peak_kw:.0f} kW (rdeče ozadje = VT)")
fig.tight_layout()
png = f"graph_imgs/marsi_{today}.png"
fig.savefig(png, dpi=130)
print(f"Graf: {png}")
