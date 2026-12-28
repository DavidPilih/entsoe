"""15-minutni algoritem za urnik baterije in energijsko bilanco."""
import math
import time
import numpy as np

INTERVAL_HOURS = 0.25
ENERGY_STEPS = 100


def validate(capacity, power, soc, min_soc, max_soc):
    values = (capacity, power, soc, min_soc, max_soc)
    if any(isinstance(v, bool) or not math.isfinite(float(v)) for v in values):
        raise ValueError('Energy parameters must be finite numbers.')
    if capacity <= 0 or power <= 0 or not 0 <= min_soc <= soc <= max_soc <= 1:
        raise ValueError('Invalid capacity, power or SOC limits.')


def sell_price(price, sell_margin, sell_fee=0.):
    """Odkupna cena: pri pozitivni ceni price × (1 − m), pri negativni price × (1 + m), minus
    fiksni strošek sell_fee [EUR/MWh] (npr. Deplast po pogodbi ECE: BSP − 14)."""
    return price - sell_margin * abs(price) - sell_fee


def interval_balance(time, price, solar_kw, consumption_kw, battery_kw, soc,
                     capacity, power, margin, minimum_profit, sell_margin, buy_price=None, sell_fee=0.,
                     grid_charge_cost=0.):
    # buy_price: fiksna nakupna cena [EUR/MWh] (npr. fixed_marsi); None = price × (1 + margin).
    buy_price = price * (1 + margin) if buy_price is None else buy_price
    h = INTERVAL_HOURS
    charge, discharge = max(0., battery_kw), max(0., -battery_kw)
    grid = consumption_kw + battery_kw - solar_kw
    imported, exported = max(0., grid), max(0., -grid)
    energy_delta = battery_kw * h
    # Polnjenje iz omrežja = polnjenje, ki presega višek sonca (sonce − poraba).
    grid_charge = max(0., charge - max(0., solar_kw - consumption_kw))
    # Preserve the previous proportional charge penalty; prices are EUR/MWh.
    result_eur = (sell_price(price, sell_margin, sell_fee) * exported -
                  buy_price * imported - minimum_profit * charge -
                  grid_charge_cost * grid_charge) * h / 1000
    return dict(time=time, price=float(price), buy_price=float(buy_price),
                order='buy' if battery_kw > 1e-9 else 'sell' if battery_kw < -1e-9 else 'hold',
                energy_fraction=float(abs(battery_kw) / power),
                solar_kw=float(solar_kw), consumption_kw=float(consumption_kw),
                battery_kw=float(battery_kw), grid_kw=float(grid),
                grid_import_kw=imported, grid_export_kw=exported,
                solar_to_load_kw=min(solar_kw, consumption_kw),
                solar_to_battery_kw=min(max(0., solar_kw - consumption_kw), charge),
                grid_to_battery_kw=grid_charge,
                consumption_kwh=consumption_kw * h,
                battery_consumption_kwh=min(discharge, max(0., consumption_kw - solar_kw)) * h,
                grid_consumption_kwh=min(imported, max(0., consumption_kw - solar_kw)) * h,
                trade_energy_kwh=abs(battery_kw) * h,
                result_eur=float(result_eur), soc=float(soc + energy_delta / capacity))


def optimize_energy(data, capacity, power, soc, min_soc, max_soc, solar_kw,
                    consumption_kw, margin, minimum_profit, active=None,
                    manual=None, sell_margin=None, buy_prices=None, peak_penalty=None,
                    charge_grid_limit=None, charge_power_limit=None, early_charge=None, no_export=False,
                    export_limit=None, sell_fee=0., grid_charge_cost=0., solar_only=None,
                    energy_limits=None):
    """DP maximizes horizon result, then minimizes grid exchange and cycling.

    States include both bounds and the exact initial energy. Manual setpoints
    bypass optimization and are limited by power and energy, interval by interval.
    No forced final SOC and no reserve preventing later grid purchases.
    sell_margin: marža pri oddaji v omrežje (privzeto = margin); margin velja za nakup.
    buy_prices: fiksne nakupne cene [EUR/MWh] po intervalih (namesto price × (1 + margin)).
    peak_penalty: kazen [EUR/(kW²·h)] po intervalih za odjem² – zniža in zgladi konico
        (npr. blok 6–14). Vpliva samo na izbiro urnika, ne na result_eur.
    charge_grid_limit: največji odjem iz omrežja [kW], ko se baterija polni (npr. 185).
    charge_power_limit: največja moč polnjenja baterije [kW] (npr. 60 % nazivne moči).
    early_charge: True po intervalih, kjer naj pri enakem rezultatu polni čim prej
        (npr. MT ponoči od 22h). Samo zadnji tie-break, ekonomske odločitve ne spremeni.
    no_export: baterija s praznjenjem ne sme povzročiti oddaje v omrežje (prazni največ do
        porabe − sonce). Oddaja presežka sonca ostane dovoljena (se je ne da preprečiti).
        Lahko je tudi seznam po intervalih (npr. Deplast: True med delavniki, False ob vikendih).
    export_limit: največja oddaja na pragu [kW] (npr. 175), ko baterija prazni; None = brez meje.
    sell_fee: fiksni strošek oddaje [EUR/MWh], odšteje se od odkupne cene (npr. 14);
        lahko tudi seznam po intervalih (npr. 14 do 31. 12. in 45 od 1. 1.).
    grid_charge_cost: stalni strošek [EUR/MWh] samo za polnjenje iz omrežja (ne za višek sonca). Najmanjša
        razlika cen za omrežje → baterija → omrežje je grid_charge_cost + sell_fee (npr. 26 + 14 = 40).
    solar_only: True po intervalih, kjer se baterija sme polniti samo iz viška sonca (nikoli iz omrežja).
    energy_limits: največja energija baterije [kWh] ob začetku intervala (rezerva prostora za sonce); None = brez.
        Mehka meja: preseganje je dražje od vsakega zaslužka v obdobju, a urnik obstaja tudi, če je že presežena.
    """
    started = time.perf_counter()
    def progress(message):
        print(f"[algo +{time.perf_counter() - started:.2f}s] {message}", flush=True)

    progress("Preverjam podatke ...")
    validate(capacity, power, soc, min_soc, max_soc)
    n = len(data)
    active = list(active) if active is not None else [True] * n
    if not (len(solar_kw) == len(consumption_kw) == len(active) == n):
        raise ValueError('Forecast lengths must match prices.')
    sell_margin = margin if sell_margin is None else sell_margin
    if not 0 <= margin <= 1 or not 0 <= sell_margin <= 1 or not math.isfinite(minimum_profit):
        raise ValueError('Invalid margin or minimum_profit.')
    if any(not math.isfinite(float(v)) or v < 0 for v in [*solar_kw, *consumption_kw]):
        raise ValueError('Solar and load must be finite and nonnegative.')
    prices = np.array([float(item['price']) for item in data])
    if not np.isfinite(prices).all():
        raise ValueError('Invalid prices.')
    if buy_prices is None:
        buy = prices * (1 + margin)
    else:
        buy = np.array([float(v) for v in buy_prices])
        if len(buy) != n or not np.isfinite(buy).all():
            raise ValueError('Invalid buy prices.')
    peak = np.zeros(n) if peak_penalty is None else np.array([float(v) for v in peak_penalty])
    if len(peak) != n or not np.isfinite(peak).all() or (peak < 0).any():
        raise ValueError('Invalid peak penalty.')
    if charge_grid_limit is not None and (not math.isfinite(charge_grid_limit) or charge_grid_limit < 0):
        raise ValueError('Invalid charge grid limit.')
    if charge_power_limit is not None and (not math.isfinite(charge_power_limit) or charge_power_limit < 0):
        raise ValueError('Invalid charge power limit.')
    early = [False] * n if early_charge is None else [bool(v) for v in early_charge]
    if len(early) != n:
        raise ValueError('Invalid early charge mask.')
    no_export_mask = [bool(no_export)] * n if isinstance(no_export, bool) else [bool(v) for v in no_export]
    if len(no_export_mask) != n:
        raise ValueError('Invalid no_export mask.')
    if export_limit is not None and (not math.isfinite(export_limit) or export_limit < 0):
        raise ValueError('Invalid export limit.')
    fees = [float(sell_fee)] * n if isinstance(sell_fee, (int, float)) else [float(v) for v in sell_fee]
    if len(fees) != n or not all(math.isfinite(v) for v in fees):
        raise ValueError('Invalid sell fee.')
    sell_prices = sell_price(prices, sell_margin, np.array(fees))
    if not math.isfinite(grid_charge_cost) or grid_charge_cost < 0:
        raise ValueError('Invalid grid charge cost.')
    solar_only = [False] * n if solar_only is None else [bool(v) for v in solar_only]
    if len(solar_only) != n:
        raise ValueError('Invalid solar only mask.')
    limits = [None] * n if energy_limits is None else list(energy_limits)
    if len(limits) != n or any(v is not None and not math.isfinite(v) for v in limits):
        raise ValueError('Invalid energy limits.')
    # EUR/MWh: precej več, kot se da v obdobju zaslužiti z nakupom in prodajo.
    limit_penalty = 10 * (100. + max(0., float(sell_prices.max())) + max(0., -float(buy.min()))) if n else 0.
    if manual is not None and (len(manual) != n or any(not math.isfinite(float(v)) for v in manual)):
        raise ValueError('Invalid manual setpoints.')
    h = INTERVAL_HOURS
    low, high, initial = capacity * min_soc, capacity * max_soc, capacity * soc
    step = power * h / ENERGY_STEPS
    states = np.unique(np.r_[np.arange(low, high, step), high, initial])
    count = len(states)
    progress(f"Pripravljenih {n} intervalov in {count} možnih stanj baterije.")
    choices = []
    if manual is None:
        future = np.zeros(count)
        grid_future = np.zeros(count)
        cycle_future = np.zeros(count)
        # Zadnji tie-break: vsota t × polnjenje v intervalih early_charge – manjša = prej polni.
        late_future = np.zeros(count)
        indices = np.arange(count)
        # Extra slots cover the inserted initial energy and upper-bound state.
        reach = min(count - 1, ENERGY_STEPS + 2)
        offsets = [0] + [d for k in range(1, reach + 1) for d in (k, -k)]
        checkpoint = max(1, n // 4)
        for t in range(n - 1, -1, -1):
            best = np.full(count, -np.inf)
            best_grid = np.full(count, np.inf)
            best_cycle = np.full(count, np.inf)
            best_late = np.full(count, np.inf)
            chosen = indices.copy()
            for offset in offsets if active[t] else [0]:
                src = indices[max(0, -offset):min(count, count - offset)]
                dst = src + offset
                delta = states[dst] - states[src]
                battery = delta / h
                valid = np.abs(battery) <= power + 1e-8
                if charge_power_limit is not None:
                    valid &= battery <= charge_power_limit + 1e-8
                src, dst, battery = src[valid], dst[valid], battery[valid]
                grid = consumption_kw[t] + battery - solar_kw[t]
                if charge_grid_limit is not None:
                    # Polnjenje ne sme dvigniti odjema nad mejo; mirovanje/praznjenje je vedno dovoljeno.
                    ok = (battery <= 1e-8) | (grid <= charge_grid_limit + 1e-8)
                    src, dst, battery, grid = src[ok], dst[ok], battery[ok], grid[ok]
                if solar_only[t]:
                    # Polnjenje največ z viškom sonca.
                    ok = battery <= max(solar_kw[t] - consumption_kw[t], 0.) + 1e-8
                    src, dst, battery, grid = src[ok], dst[ok], battery[ok], grid[ok]
                if no_export_mask[t]:
                    # Praznjenje sme le do odjema 0; mirovanje in polnjenje sta vedno dovoljena.
                    ok = (battery >= -1e-8) | (grid >= -1e-6)
                    src, dst, battery, grid = src[ok], dst[ok], battery[ok], grid[ok]
                elif export_limit is not None:
                    # Praznjenje sme oddajati največ do export_limit na pragu.
                    ok = (battery >= -1e-8) | (grid >= -export_limit - 1e-6)
                    src, dst, battery, grid = src[ok], dst[ok], battery[ok], grid[ok]
                reward = (sell_prices[t] * np.maximum(-grid, 0) -
                          buy[t] * np.maximum(grid, 0) -
                          minimum_profit * np.maximum(battery, 0)) * h / 1000
                if grid_charge_cost:
                    surplus = max(solar_kw[t] - consumption_kw[t], 0.)
                    reward -= grid_charge_cost * np.maximum(np.maximum(battery, 0) - surplus, 0) * h / 1000
                reward -= peak[t] * np.maximum(grid, 0) ** 2 * h
                score = future[dst] + reward
                exchanged = grid_future[dst] + np.abs(grid) * h
                cycled = cycle_future[dst] + np.abs(battery) * h
                late = late_future[dst] + (t * np.maximum(battery, 0) * h if early[t] else 0.)
                equal = np.abs(score - best[src]) <= 1e-10
                same_grid = np.abs(exchanged - best_grid[src]) <= 1e-10
                same_cycle = np.abs(cycled - best_cycle[src]) <= 1e-10
                better = ((score > best[src] + 1e-10) |
                          (equal & ((exchanged < best_grid[src] - 1e-10) |
                           (same_grid & ((cycled < best_cycle[src] - 1e-10) |
                                         (same_cycle & (late < best_late[src] - 1e-10)))))))
                selected = src[better]
                best[selected], best_grid[selected], best_cycle[selected] = score[better], exchanged[better], cycled[better]
                best_late[selected] = late[better]
                chosen[selected] = dst[better]
            if limits[t] is not None:
                best = best - limit_penalty * np.maximum(states - limits[t], 0.) / 1000
            future, grid_future, cycle_future, late_future = best, best_grid, best_cycle, best_late
            choices.append(chosen)
            processed = n - t
            if processed == 1 or processed == n or processed % checkpoint == 0:
                progress(f"Optimizacija nazaj: {processed}/{n} intervalov.")
        choices.reverse()
    else:
        progress("Uporabljam ročni urnik; iskanje najboljše poti ni potrebno.")
    index = int(np.searchsorted(states, initial))
    energy = initial
    orders = []
    for t, item in enumerate(data):
        if manual is not None:
            requested = max(-1., min(1., float(manual[t]))) * power if active[t] else 0.
            battery = min(requested, (high - energy) / h) if requested >= 0 else max(requested, -(energy - low) / h)
        else:
            nxt = int(choices[t][index])
            delta = states[nxt] - states[index]
            battery = delta / h
            index = nxt
        row = interval_balance(item['time'], prices[t], solar_kw[t], consumption_kw[t], battery,
                               energy / capacity, capacity, power, margin, minimum_profit, sell_margin,
                               None if buy_prices is None else buy[t], fees[t], grid_charge_cost)
        energy = min(high, max(low, row['soc'] * capacity))
        row['soc'] = energy / capacity
        orders.append(row)
    progress(f"Urnik sestavljen ({len(orders)} intervalov).")
    return orders
