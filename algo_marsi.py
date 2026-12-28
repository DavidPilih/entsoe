import math

import pandas as pd

from algo import INTERVAL_HOURS, interval_balance

H = INTERVAL_HOURS

WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def charge_night_allowed(ts, fixed):
    """Ali se ta noč sme polniti. Noč pripada večeru, ko se začne (npr. pet 22h – sob 6h = "fri").
    devices.json "no_charge_nights": dnevi v tednu ("fri", "sat", ...) in/ali "before_holiday"."""
    blocked = fixed.get('no_charge_nights') or []
    if not blocked:
        return True
    evening = ts.date() if ts.hour >= fixed['charge_from'] else (ts - pd.Timedelta(days=1)).date()
    if WEEKDAYS[evening.weekday()] in blocked:
        return False
    if "before_holiday" in blocked:
        from client import is_slovenian_holiday  # tu, da ni krožnega uvoza
        return not is_slovenian_holiday(evening + pd.Timedelta(days=1).to_pytimedelta())
    return True


def is_night(ts, fixed):
    """Okno polnjenja: od charge_from (22h) čez polnoč do high_from (6h), razen prepovedanih noči."""
    return (ts.hour >= fixed['charge_from'] or ts.hour < fixed['high_from']) and charge_night_allowed(ts, fixed)


def is_discharge_time(ts, fixed):
    from prepare_data import in_workday_window  # tu, da ni krožnega uvoza
    return in_workday_window(ts, fixed['high_from'], fixed['peak_to'])


def flat_level(net, energy, power):
    """Raven odjema L [kW]: baterija pokrije vse nad L (največ s polno močjo)
    in pri tem porabi točno energy [kWh]. net = poraba − sonce po intervalih."""
    def used(level):
        return sum(min(power, max(0., n - level)) for n in net) * H

    if used(0.) <= energy:
        return 0.  # energije je dovolj, da pokrije vse (odjem 0, nikoli oddaja)
    low, high = 0., max(net)
    for _ in range(60):  # bisekcija: used(L) pada, ko L raste
        mid = (low + high) / 2
        if used(mid) > energy:
            low = mid
        else:
            high = mid
    return high


def plan_discharge(start, timestamps, active, net_kw, energy, power, fixed):
    """Moč praznjenja [kW] za vse zaporedne intervale okna 6–14 od indeksa start naprej."""
    block = []
    t = start
    while t < len(timestamps) and active[t] and is_discharge_time(timestamps[t], fixed):
        block.append(t)
        t += 1
    net = [max(0., net_kw[i]) for i in block]
    level = flat_level(net, energy, power)
    return {i: -min(power, max(0., n - level)) for i, n in zip(block, net)}


def before_full_by(ts, fixed):
    """Okno počasnega polnjenja: od charge_from (22h) čez polnoč do charge_full_by (npr. 5h)."""
    return ts.hour >= fixed['charge_from'] or ts.hour < fixed['charge_full_by']


def charge_level(limits, need):
    """Enakomerna moč polnjenja P [kW]: interval i polni min(P, limits[i]), skupaj točno need [kWh].
    Če časa ni dovolj, polni vsak interval z največjo dovoljeno močjo."""
    def used(power):
        return sum(min(power, limit) for limit in limits) * H

    if need <= 0 or not limits:
        return 0.
    if used(max(limits)) <= need:
        return max(limits)
    low, high = 0., max(limits)
    for _ in range(60):  # bisekcija: used(P) raste, ko P raste
        mid = (low + high) / 2
        if used(mid) < need:
            low = mid
        else:
            high = mid
    return high


def plan_charge(start, timestamps, active, net_kw, need, charge_max, grid_limit, fixed):
    """Moč polnjenja [kW] za zaporedne intervale do charge_full_by: čim počasneje, da je polna ob charge_full_by.
    Meja v intervalu: charge_max in odjem iz omrežja (poraba − sonce + polnjenje) ≤ grid_limit."""
    block = []
    t = start
    while t < len(timestamps) and active[t] and before_full_by(timestamps[t], fixed):
        block.append(t)
        t += 1
    limits = [max(0., min(charge_max, grid_limit - net_kw[i])) for i in block]
    level = charge_level(limits, need)
    return {i: min(level, limit) for i, limit in zip(block, limits)}


def optimize_marsi(data, timestamps, capacity, power, soc, min_soc, max_soc, solar_kw,
                   consumption_kw, margin, minimum_profit, active, sell_margin, buy_prices, fixed, leave=None):
    """leave (neobvezno): seznam True/False po intervalih – kolektivni dopust: baterija pokriva porabo in polni
    samo iz presežka sonca (cilj 0 na pragu), brez polnjenja iz omrežja."""
    low, high = capacity * min_soc, capacity * max_soc
    energy = min(high, max(low, capacity * soc))
    # Največja moč polnjenja: del nazivne moči in meja odjema iz omrežja.
    charge_max = power * fixed.get('charge_power_frac', 1.)
    grid_limit = fixed.get('charge_grid_limit_kw', math.inf)
    net_kw = [c - s for c, s in zip(consumption_kw, solar_kw)]

    plan = {}  # načrtovano praznjenje za trenutno okno 6–14
    charge_plan = {}  # načrtovano polnjenje do charge_full_by (samo, če je nastavljen)
    slow_charge = fixed.get('charge_full_by') is not None
    orders = []
    for t, ts in enumerate(timestamps):
        battery = 0.
        on_leave = bool(leave and leave[t] and active[t])
        if on_leave:
            battery = min(max(-net_kw[t], -power, -(energy - low) / H), power, (high - energy) / H)
        elif active[t] and is_discharge_time(ts, fixed):
            if t not in plan:  # prvi interval okna: naredi načrt za celo okno
                plan = plan_discharge(t, timestamps, active, net_kw, energy - low, power, fixed)
            battery = max(plan[t], -(energy - low) / H)
        elif active[t] and is_night(ts, fixed):
            if slow_charge and before_full_by(ts, fixed):
                # Počasi do charge_full_by; ob vsakem preračunu iz dejanskega SOC (prvi interval = zdaj).
                if t not in charge_plan:
                    charge_plan = plan_charge(t, timestamps, active, net_kw, high - energy,
                                              charge_max, grid_limit, fixed)
                battery = charge_plan[t]
            else:
                # Brez charge_full_by ali po njem (npr. 5–6h, če še ni polna): s polno dovoljeno močjo.
                battery = min(charge_max, grid_limit - net_kw[t])
            missing = high - energy if high - energy > 1e-3 else 0.  # < 1 Wh: polna (zaokroževanje)
            battery = max(0., min(battery, missing / H))

        row = interval_balance(data[t]['time'], float(data[t]['price']), solar_kw[t], consumption_kw[t],
                               battery, energy / capacity, capacity, power, margin, minimum_profit,
                               sell_margin, buy_prices[t])
        energy = min(high, max(low, row['soc'] * capacity))
        row['soc'] = energy / capacity
        if on_leave:
            row['self_use'] = True  # prepare_data.grid_setpoint → self_consumption 0
        orders.append(row)
    return orders
