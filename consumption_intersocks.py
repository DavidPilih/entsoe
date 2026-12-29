"""Napoved porabe in sonca za Intersocks-dev (7 dni, 15 min) na iste ključe kot Deplast:
  forecast_consumption[kW], forecast_consumption_lower[kW], forecast_consumption_upper[kW], forecast_solar[kW]
Ključev P_SE_kW, P_HEE_kW, HEE_SOC, P_prag_kW, P_objekt_kW NE pošilja (piše jih izračunano polje).

Poraba = omrežje P3 + baterija + sonce (naprave 07-*, 15-min povprečja iz ThingsBoarda):
  - običajni dnevi: povprečje istega dneva v tednu in intervala, zadnjih HISTORY_DAYS dni brez zaprtja;
  - zaprtje (CLOSED_FROM–CLOSED_UNTIL): povprečje istega intervala, izmerjeno od začetka zaprtja.
  Meji sta najmanjša in največja izmerjena vrednost istega intervala.
Sonce = nazivna moč × obsevanje Open-Meteo / 1000 × faktor po urah (izmerjeno / idealno, od SOLAR_FROM).

  python consumption_intersocks.py      # POSLJI = False → samo izpis
"""
from concurrent.futures import ThreadPoolExecutor

import pandas as pd

from api_client import get_sun_forecast
from config import TZ, to_ms
from thingsboard_send_data import _request, send_tb_device

POSLJI = True
DEV = "26580d20-02a9-11f2-aa09-21dd16aeebab"      # Intersocks-dev
DAYS = 7
HISTORY_DAYS = 30
SOURCES = {
    "grid": ("a5b04be0-d825-11f1-8165-e3dbcd05613a", "power_active_total[kW]"),      # 07-dlmsMeterP3
    "battery": ("a52f0df0-d825-11f1-8165-e3dbcd05613a", "active_power_total[kW]"),   # 07-enerArkAgg
    "solar": ("a4164af0-d825-11f1-8165-e3dbcd05613a", "active_power_total[kW]"),     # 07-solarEdgeAgg
}
BUCKET_MS = 15 * 60 * 1000
CHUNK_MS = 5 * 86400_000                          # TB: največ 700 intervalov na poizvedbo
# Praznično zaprtje: začetek je viden v meritvah, KONEC JE PREDPOSTAVKA (običajen zagon v nedeljo zvečer).
CLOSED_FROM = pd.Timestamp("2026-12-24 15:00", tz=TZ)
CLOSED_UNTIL = pd.Timestamp("2027-01-03 20:00", tz=TZ)
LATITUDE, LONGITUDE = 45.6430, 14.8630            # Kočevje (z meritvami se ujema bolje kot Domžale)
RATED_KW = 399.6                                  # 07-solarEdgeAgg inverters_rated_power[kW]
SOLAR_FROM = pd.Timestamp("2026-12-11", tz=TZ)    # 26. 11.–9. 12. elektrarna ni delala
MIN_RADIATION = 50.                               # W/m²; šibkejše ure ne štejejo v faktor


def fetch_chunk(job):
    label, start, end = job
    device, key = SOURCES[label]
    data = _request("GET", f"/api/plugins/telemetry/DEVICE/{device}/values/timeseries",
                    params={"keys": key, "startTs": start, "endTs": end, "interval": BUCKET_MS,
                            "agg": "AVG", "limit": 1000}).json()
    return label, {p["ts"] // BUCKET_MS * BUCKET_MS: float(p["value"]) for p in data.get(key, [])}


def fetch_history(start, end):
    """15-min povprečja omrežja, baterije in sonca; ostanejo samo intervali z vsemi tremi viri."""
    start, end = to_ms(start), to_ms(end)
    jobs = [(label, t, min(t + CHUNK_MS, end)) for label in SOURCES for t in range(start, end, CHUNK_MS)]
    columns = {label: {} for label in SOURCES}
    columns[jobs[0][0]].update(fetch_chunk(jobs[0])[1])   # prvi klic sam: prijava in token
    with ThreadPoolExecutor(4) as pool:
        for label, values in pool.map(fetch_chunk, jobs[1:]):
            columns[label].update(values)
    data = pd.DataFrame(columns).dropna().sort_index()
    data.index = pd.to_datetime(data.index, unit="ms", utc=True).tz_convert(TZ)
    return data[data.index < pd.Timestamp(end, unit="ms", tz="UTC")]


def slot(index):
    return index.hour * 4 + index.minute // 15


def load_forecast(index, data):
    data = data.sum(axis=1)
    is_closed = (data.index >= CLOSED_FROM) & (data.index < CLOSED_UNTIL)
    normal, closed = data[~is_closed], data[is_closed]
    by_day = normal.groupby([normal.index.dayofweek, slot(normal.index)]).agg(["mean", "min", "max"])
    by_slot = closed.groupby(slot(closed.index)).agg(["mean", "min", "max"])
    rows = [by_slot.loc[slot(ts)] if CLOSED_FROM <= ts < CLOSED_UNTIL else by_day.loc[(ts.dayofweek, slot(ts))]
            for ts in index]
    return pd.DataFrame([row.to_numpy() for row in rows], index=index,
                        columns=["forecast_consumption[kW]", "forecast_consumption_lower[kW]",
                                 "forecast_consumption_upper[kW]"])


def solar_forecast(index, data):
    weather = get_sun_forecast(LATITUDE, LONGITUDE, SOLAR_FROM.strftime("%Y-%m-%d"), (index[-1] + pd.Timedelta(days=1)).strftime("%Y-%m-%d"))
    # Open-Meteo podaja povprečje PRETEKLE ure: 13:00 velja za 12:00–13:00.
    hours = (weather["time"] - pd.Timedelta(hours=1)).dt.tz_localize(TZ, ambiguous="NaT", nonexistent="NaT")
    ideal = pd.Series(RATED_KW * weather["shortwave_radiation"].to_numpy(dtype=float) / 1000, index=hours)
    measured = data.loc[data.index >= SOLAR_FROM, "solar"].resample("h").mean()
    both = pd.DataFrame({"measured": measured, "ideal": ideal}).dropna()
    both = both[both["ideal"] > RATED_KW * MIN_RADIATION / 1000]
    overall = both["measured"].sum() / both["ideal"].sum()
    sums = both.groupby(both.index.hour).sum()
    factor = sums["measured"] / sums["ideal"]
    print(f"Faktor sonca: skupaj {overall:.2f}, po urah {factor.round(2).to_dict()}")
    return [ideal[ts.floor("h")] * factor.get(ts.hour, overall) for ts in index]


def main():
    now = pd.Timestamp.now(tz=TZ)
    start = now.floor("15min")
    index = pd.date_range(start, start + pd.DateOffset(days=DAYS), freq="15min", inclusive="left")
    history_start = start - pd.Timedelta(days=HISTORY_DAYS)
    if history_start < CLOSED_UNTIL:   # zaprtje ne šteje v HISTORY_DAYS običajnih dni
        history_start = min(history_start, CLOSED_FROM) - (min(start, CLOSED_UNTIL) - max(history_start, CLOSED_FROM))
    data = fetch_history(history_start, start)
    print(f"Zgodovina: {len(data)} intervalov od {data.index[0]} do {data.index[-1]}")
    forecast = load_forecast(index, data)
    forecast["forecast_solar[kW]"] = solar_forecast(index, data)
    if forecast.isna().any().any():
        raise ValueError("Napoved ima manjkajoče vrednosti.")
    forecast = forecast.round(2)
    print(f"{len(forecast)} intervalov, {index[0]} – {index[-1]}; dnevna energija [kWh]:")
    print((forecast.resample("D").sum() / 4).round().to_string())
    if not POSLJI:
        print("POSLJI = False – nič ni poslano.")
        return
    send_tb_device([{"ts": to_ms(ts), "values": row.to_dict()} for ts, row in forecast.iterrows()], DEV)


if __name__ == "__main__":
    main()
