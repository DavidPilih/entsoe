import sys

import pandas as pd
import psycopg2

from config import db_connect, db_device_name, fetch_device_id, to_ms
from thingsboard_send_data import send_tb_device

TZ = "Europe/Ljubljana"
GROUP = "03"
# Poraba = omrežje + baterija + sonce (consumption2.py zamenja vire za Marsigroup).
SOURCES = {
    "grid_power": (f"{GROUP}-eastron", "power_active_total[kW]"),
    "battery_power": (f"{GROUP}-enerArk", "active_power_total[kW]"),
    "solar_power": (f"{GROUP}-deyeString", "power_active_total[kW]"),
}
BUCKET_MS = 15 * 60 * 1000
DAYS = 7  # dni napovedi
HISTORY_DAYS = 30  # dni zgodovine
TB_DEVICE = "03-enerArkAgg"  # kam se pošlje napoved (consumption2.py nastavi Marsigroup)


def fetch_history(start, end):
    """15-minutna povprečja vseh virov in njihova vsota (consumption_kw)."""
    conn = db_connect(readonly=True, options="-c statement_timeout=60000")
    columns = {}
    try:
        with conn.cursor() as cur:
            for label, (device, key) in SOURCES.items():
                cur.execute(
                    'SELECT t.ts / %s * %s AS bucket, AVG(COALESCE(t.dbl_v, t.long_v)) '
                    'FROM ts_kv t JOIN device d ON d.id = t.entity_id '
                    'JOIN key_dictionary kd ON kd.key_id = t."key" '
                    'WHERE d.name = %s AND kd.key = %s AND t.ts >= %s AND t.ts < %s '
                    'GROUP BY bucket',
                    (BUCKET_MS, BUCKET_MS, db_device_name(device), key, to_ms(start), to_ms(end)),
                )
                columns[label] = {bucket: power for bucket, power in cur.fetchall()}
    finally:
        conn.close()
    history = pd.DataFrame(columns, dtype=float)
    history.index = pd.to_datetime(history.index, unit="ms", utc=True).tz_convert(TZ)
    # Interval šteje samo, če imajo podatek vsi trije viri.
    return history.sum(axis=1, min_count=len(SOURCES)).dropna().sort_index().rename("consumption_kw")


def slot_keys(index):
    return [index.dayofweek >= 5, index.hour * 4 + index.minute // 15]


def build_forecast(history, start, days):
    if history.empty:
        raise ValueError("Ni zgodovine porabe za vse tri vire.")
    last_week = history[history.index >= history.index.max() - pd.Timedelta(days=7)]
    mean = history.groupby(slot_keys(history.index)).mean()
    lower = last_week.groupby(slot_keys(last_week.index)).min()
    upper = last_week.groupby(slot_keys(last_week.index)).max()

    index = pd.date_range(start, start + pd.DateOffset(days=days), freq="15min", inclusive="left")
    keys = pd.MultiIndex.from_arrays(slot_keys(index))
    forecast = pd.DataFrame({
        "forecast_consumption[kW]": mean.reindex(keys).to_numpy(),
        "forecast_consumption_lower[kW]": lower.reindex(keys).to_numpy(),
        "forecast_consumption_upper[kW]": upper.reindex(keys).to_numpy(),
    }, index=index)

    # Nova naprava (npr. Deplast) še nima zgodovine za vikend ali delavnik: manjkajoče intervale
    # zapolni povprečje istega 15-min intervala čez vse dni (namesto napake).
    missing = forecast["forecast_consumption[kW]"].isna()
    if missing.any():
        any_day = history.groupby(history.index.hour * 4 + history.index.minute // 15).mean()
        fill = pd.Series(any_day.reindex(index.hour * 4 + index.minute // 15).to_numpy(), index=index)
        for column in forecast.columns:
            forecast[column] = forecast[column].fillna(fill)
        print(f"OPOZORILO: za {int(missing.sum())} intervalov ni zgodovine iste vrste dneva "
              f"(vikend/delavnik); uporabim povprečje vseh dni.")
    mean_col = forecast["forecast_consumption[kW]"]
    forecast["forecast_consumption_lower[kW]"] = forecast["forecast_consumption_lower[kW]"].fillna(mean_col).clip(upper=mean_col)
    forecast["forecast_consumption_upper[kW]"] = forecast["forecast_consumption_upper[kW]"].fillna(mean_col).clip(lower=mean_col)
    if forecast.isna().any().any():
        missing = forecast.index[forecast.isna().any(axis=1)]
        raise ValueError(f"Ni zgodovine za {len(missing)} intervalov napovedi (npr. {missing[0]}).")
    return forecast


def main():
    now = pd.Timestamp.now(tz=TZ)
    end = now.floor("15min")
    history = fetch_history(end - pd.Timedelta(days=HISTORY_DAYS), end)
    forecast = build_forecast(history, now.ceil("15min"), DAYS)
    print(f"Zgodovina: {len(history)} intervalov. Napoved: {len(forecast)} intervalov, prvih 8:")
    print(forecast.head(8).round(2).to_string())
    points = [{"ts": to_ms(ts), "values": row.to_dict()} for ts, row in forecast.iterrows()]
    send_tb_device(points, fetch_device_id(TB_DEVICE))
    print(f"Poslano na {TB_DEVICE}.")


if __name__ == "__main__":
    try:
        main()
    except (psycopg2.Error, ValueError) as exc:
        print(f"NAPAKA: {exc}", file=sys.stderr)
        sys.exit(1)
