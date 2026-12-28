"""Backtest Deplast za en pretekli dan (samo bere, nič ne pošilja in nič ne zapiše).

Koraki:
1) napoved porabe za DAY iz 30 dni zgodovine PRED tem dnem (neto P_prag + P_HEE + ocena sonca, kot consumption2.py),
   napoved sonca = Open-Meteo obsevanje × nazivna × solar_factor (za pretekli dan je to že "izmerjeno" vreme,
   zato je backtest pri soncu malo preveč optimističen),
2) DP (algo.py) z istimi mejami kot v devices.json "control" → načrt baterije,
3) načrt izvede na DEJANSKEM neto odjemu tistega dne (meje: zero export med delavniki, −175 ob vikendih,
   odjem ≤ charge_grid_limit, SOC); ko baterija po načrtu miruje, med delavniki pobere presežek sonca (kot realtime),
4) € brez baterije, z baterijo in "popolno" (DP, ki bi vnaprej poznal dejanski odjem) = zgornja meja.

Zagon (iz mape Weintek): py .\\backtest_deplast.py
"""
import pandas as pd

import consumption
import consumption2
from algo import INTERVAL_HOURS as H, optimize_energy, sell_price
from config import device_settings
from prepare_data import control_limits, load_prices

DEVICE = "Deplast"
DAY = None  # npr. "2026-11-10"; None = včeraj
TZ = "Europe/Ljubljana"
HISTORY_DAYS = 30
MINIMUM_PROFIT = 0.8  # kot client.parse_request
MARGIN = 0.1          # nakup = BSP × (1 + margin), kot client.parse_request
MIN_SOC = 0.05


def history(start, end):
    """15-min neto odjem (P_prag + P_HEE) za Deplast, kot v consumption2 (brez ocene sonca)."""
    keys = consumption2.DEVICES[DEVICE]
    source = consumption2.SOURCE_DEVICE.get(DEVICE, DEVICE)
    consumption.SOURCES = {label: (source, key) for label, key in keys.items()}
    return consumption.fetch_history(start, end)


def soc_at(start):
    """Dejanski SOC [%] v prvih 15 min dneva (zgodovina iz istega vira kot poraba)."""
    keys = consumption2.DEVICES[DEVICE]
    source = consumption2.SOURCE_DEVICE.get(DEVICE, DEVICE)
    soc_key = keys["grid_power"].replace("P_prag_kW", "HEE_SOC")
    consumption.SOURCES = {"soc": (source, soc_key)}
    values = consumption.fetch_history(start, start + pd.Timedelta(minutes=15))
    if values.empty:
        raise ValueError(f"Ni SOC ({soc_key}) ob {start}.")
    return float(values.iloc[0])


def execute(plan_kw, net_kw, soc, capacity, power, workday_mask, control):
    """Izvede načrt baterije na dejanskem neto odjemu. Vrne (baterija [kW] po intervalih, SOC po intervalih)."""
    grid_limit = float(control.get("charge_grid_limit_kw", 1e9))
    export_limit = float(control.get("export_limit_kw", 1e9))
    energy, low, high = soc * capacity, MIN_SOC * capacity, capacity
    done, socs = [], []
    for plan, net, workday in zip(plan_kw, net_kw, workday_mask):
        floor = 0. if workday and control.get("workday_no_export") else -export_limit
        if plan > 1e-6:      # polnjenje
            battery = min(plan, grid_limit - net)
        elif plan < -1e-6:   # praznjenje, a ne čez mejo oddaje
            battery = max(plan, floor - net)
            battery = min(battery, 0.)
        else:                # miruje; med delavniki pobere presežek sonca
            battery = max(0., floor - net) if net < floor else 0.
        battery = max(-power, min(power, battery, (high - energy) / H))
        battery = max(battery, -(energy - low) / H)
        energy += battery * H
        done.append(battery)
        socs.append(energy / capacity)
    return done, socs


def cost_eur(grid_kw, prices, sell_fee):
    """Strošek [EUR]: nakup BSP × (1 + margin), prodaja BSP − sell_fee (seznam po intervalih)."""
    total = 0.
    for grid, price, fee in zip(grid_kw, prices, sell_fee):
        buy = price * (1 + MARGIN)
        total += (buy * max(grid, 0.) - sell_price(price, 0., fee) * max(-grid, 0.)) * H / 1000
    return total


def plan(prices, timestamps, load, solar, soc, capacity, power, control):
    no_export, export_limit, sell_fee = control_limits(timestamps, control)
    data = [{"time": ts.isoformat(), "price": p} for ts, p in zip(timestamps, prices)]
    orders = optimize_energy(data, capacity, power, soc, MIN_SOC, 1., solar, load, MARGIN, MINIMUM_PROFIT,
                             sell_margin=0., no_export=no_export, export_limit=export_limit, sell_fee=sell_fee,
                             charge_grid_limit=control.get("charge_grid_limit_kw"),
                             charge_power_limit=(control["charge_power_frac"] * power
                                                 if control.get("charge_power_frac") else None))
    return [o["battery_kw"] for o in orders]


def main():
    settings = device_settings(DEVICE)
    control = settings.get("control") or {}
    capacity, power = 645., float(settings.get("power_kw", 300))
    day = (pd.Timestamp(DAY, tz=TZ) if DAY else pd.Timestamp.now(tz=TZ).normalize() - pd.Timedelta(days=1))
    end = day + pd.Timedelta(days=1)
    index = pd.date_range(day, end, freq="15min", inclusive="left")

    # 1) napoved iz zgodovine pred DAY
    past = history(day - pd.Timedelta(days=HISTORY_DAYS), day)
    gross_past = past + consumption2.estimated_solar(DEVICE, past.index)
    load_fc = consumption.build_forecast(gross_past, day, 1)["forecast_consumption[kW]"].clip(lower=0).tolist()
    solar_fc = consumption2.estimated_solar(DEVICE, index).tolist()

    # dejanski neto odjem tistega dne
    actual = history(day, end).reindex(index)
    if actual.isna().sum() > 8:
        raise ValueError(f"Za {day:%d.%m.} manjka {int(actual.isna().sum())} intervalov meritev.")
    actual = actual.interpolate().bfill().ffill()
    net = actual.tolist()

    combined, _, _ = load_prices(day, False, print)
    prices = [p for _, p in combined][:96]
    timestamps = [ts for ts, _ in combined][:96]
    if len(prices) != 96:
        raise ValueError("Cene za ta dan niso popolne.")
    soc = soc_at(day) / 100
    workday = control_limits(timestamps, {**control, "workday_no_export": True})[0]
    _, _, sell_fee = control_limits(timestamps, control)

    # 2) DP na napovedi, 3) izvedba na dejanskem odjemu
    planned = plan(prices, timestamps, load_fc, solar_fc, soc, capacity, power, control)
    done, socs = execute(planned, net, soc, capacity, power, workday, control)
    # 4) popolna napoved (zgornja meja)
    perfect_plan = plan(prices, timestamps, [max(n, 0.) for n in net], [max(-n, 0.) for n in net],
                        soc, capacity, power, control)
    perfect, perfect_socs = execute(perfect_plan, net, soc, capacity, power, workday, control)

    mean_buy = sum(prices) / len(prices) * (1 + MARGIN)
    def total(battery, socs_):
        grid = [n + b for n, b in zip(net, battery)]
        # razlika v energiji na koncu dneva ovrednotena po povprečni nakupni ceni (pošteno do "brez baterije")
        return cost_eur(grid, prices, sell_fee) - (socs_[-1] - soc) * capacity * mean_buy / 1000
    base = cost_eur(net, prices, sell_fee)
    with_dp, best = total(done, socs), total(perfect, perfect_socs)

    print(f"\n=== Backtest {DEVICE} {day:%a %d.%m.%Y} (SOC začetek {soc * 100:.0f} %) ===")
    print(f"{'ura':>5} {'cena':>6} {'neto':>6} {'napoved':>8} {'sonce_oc':>8} {'načrt':>6} {'izved.':>6} {'SOC':>5}")
    for h in range(24):
        sl = slice(h * 4, h * 4 + 4)
        avg = lambda xs: sum(xs[sl]) / 4
        fc_net = [l - s for l, s in zip(load_fc, solar_fc)]
        print(f"{h:5d} {avg(prices):6.0f} {avg(net):6.0f} {avg(fc_net):8.0f} {avg(solar_fc):8.0f} "
              f"{avg(planned):6.0f} {avg(done):6.0f} {socs[h * 4 + 3] * 100:5.0f}")
    print(f"\nNeto odjem: dejanski {sum(net) * H:.0f} kWh, napovedan {sum(l - s for l, s in zip(load_fc, solar_fc)) * H:.0f} kWh"
          f" (ocena sonca {sum(solar_fc) * H:.0f} kWh).")
    exported = [i for i, n in enumerate(net) if n < -1]
    if exported:
        print(f"Oddaja brez baterije v {len(exported)} intervalih (sonce > poraba): "
              f"povprečno {-sum(net[i] for i in exported) / len(exported):.0f} kW, "
              f"ocena sonca tam {sum(solar_fc[i] for i in exported) / len(exported):.0f} kW.")
    print(f"\nStrošek brez baterije:        {base:8.2f} EUR")
    print(f"Z baterijo (napoved + DP):    {with_dp:8.2f} EUR  → prihranek {base - with_dp:6.2f} EUR")
    print(f"Popolna napoved (zg. meja):   {best:8.2f} EUR  → prihranek {base - best:6.2f} EUR")
    if base - best > 0.01:
        print(f"Doseženo {100 * (base - with_dp) / (base - best):.0f} % največjega možnega prihranka.")
    print("Opomba: nakup = BSP × 1,1 (delni spot še ni upoštevan), izgube baterije niso upoštevane.")


if __name__ == "__main__":
    main()
