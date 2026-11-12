"""Izračun urnika za Marsigroup (vsakih 15 min).

Koraki:
1) Napoved porabe (TB) in sonca (Open-Meteo × nazivna moč × solar_factor) za danes in jutri.
2) Popravek z zadnjo uro: razmerje = izmerjeni neto (poraba − sonce) ÷ napovedan neto v zadnji uri.
   S tem razmerjem pomnožimo napovedan neto za preostanek današnjega okna praznjenja (6–14).
   Tako ujamemo napako porabe in sonca hkrati (megla, večja poraba ...).
3) Malo pesimizma: neto še × PESSIMISM (npr. 1,05), da baterija zanesljivo zdrži do 14h.
   Zadnjo uro okna pesimizma ni: takrat porabimo vse, kar je ostalo.
4) algo_marsi.optimize_marsi: ponoči polni, 6–14 prazni z ravnim odjemom (vodna gladina).
"""
import pandas as pd

from algo_marsi import is_discharge_time, optimize_marsi
from config import device_settings
from prepare_data import build_schedule, fixed_prices, load_consumption, load_solar

MIN_SOC, MAX_SOC = 0.05, 1.0
MARGIN, MINIMUM_PROFIT = 0.1, 0.8      # enako kot privzeto v client.parse_request
RATIO_LIMITS = (0.5, 1.5)               # popravek z zadnjo uro ne sme biti prevelik
MIN_FORECAST_NET_KW = 10.               # pri manjšem napovedanem neto razmerje ni zanesljivo
MEASURED_LOAD, MEASURED_SOLAR = "P_objekt_kW", "P_SE_kW"
TZ = "Europe/Ljubljana"


def net_ratio(measured_net, forecast_net):
    """Razmerje izmerjeno/napovedano (zadnja ura), omejeno na RATIO_LIMITS; brez podatkov 1."""
    if measured_net is None or forecast_net is None or forecast_net < MIN_FORECAST_NET_KW:
        return 1.
    low, high = RATIO_LIMITS
    return min(high, max(low, measured_net / forecast_net))


def adjusted_consumption(timestamps, solar, consumption, scale_mask, factor):
    """Poraba, pri kateri je neto (poraba − sonce) pomnožen s factor, kjer je scale_mask True."""
    return [s + (c - s) * factor if scale and c > s else c
            for s, c, scale in zip(solar, consumption, scale_mask)]


class MarsiPlanner:
    def __init__(self, name, lat, lng, log=print):
        self.name, self.lat, self.lng, self.log = name, lat, lng, log
        settings = device_settings(name)
        self.fixed = settings["fixed_marsi"]
        self.solar_factor = float(settings.get("solar_factor", 1.))
        self.pessimism = float(self.fixed.get("pessimism", 1.))

    def forecasts(self, timestamps, needed):
        """(sonce kW, poraba kW) po intervalih; poraba samo za needed intervale (ostali 0)."""
        day = pd.Timestamp(timestamps[0], tz=TZ)
        solar, percent = load_solar(self.name, self.lat, self.lng, day, True, timestamps, self.log)
        solar_kw = [solar['rated_power_kw'] * p / 100 * self.solar_factor for p in percent]
        consumption = load_consumption(self.name, timestamps, needed, self.log)
        return solar_kw, consumption

    def plan(self, now, capacity, power, soc, measured):
        """Urnik od trenutnega 15-min intervala do jutri 24h.

        measured = {MEASURED_LOAD: kW, MEASURED_SOLAR: kW} povprečje zadnje ure (iz baze).
        Vrne (orders, rows za bazo, info).
        """
        slot = now.floor("15min")
        combined, _, _ = fixed_prices(slot.normalize(), True, self.fixed)
        timestamps = [ts for ts, _ in combined]
        prices = [price for _, price in combined]
        local_slot = slot.tz_localize(None)
        active = [ts >= local_slot for ts in timestamps]
        last_hour = [local_slot - pd.Timedelta(hours=1) <= ts < local_slot for ts in timestamps]
        solar, consumption = self.forecasts(timestamps, [a or b for a, b in zip(active, last_hour)])

        # 2) Popravek z zadnjo uro.
        hour = [c - s for c, s, last in zip(consumption, solar, last_hour) if last]
        forecast_net = sum(hour) / len(hour) if hour else None
        measured_net = (measured[MEASURED_LOAD] - measured[MEASURED_SOLAR]
                        if MEASURED_LOAD in measured and MEASURED_SOLAR in measured else None)
        ratio = net_ratio(measured_net, forecast_net)
        # 3) Pesimizem, razen v zadnji uri okna (takrat se porabi vse).
        last_window_hour = local_slot.hour >= self.fixed['peak_to'] - 1
        factor = ratio * (1. if last_window_hour else self.pessimism)
        scale = [a and ts.date() == local_slot.date() and is_discharge_time(ts, self.fixed)
                 for ts, a in zip(timestamps, active)]
        planned_consumption = adjusted_consumption(timestamps, solar, consumption, scale, factor)

        data = [{"time": ts.isoformat(), "price": p} for ts, p in zip(timestamps, prices)]
        orders = optimize_marsi(data, timestamps, capacity, power, soc, MIN_SOC, MAX_SOC, solar,
                                planned_consumption, MARGIN, MINIMUM_PROFIT, active, 0., prices, self.fixed)
        rows = build_schedule(orders, slot)
        info = {"measured_net": measured_net, "forecast_net": forecast_net, "ratio": ratio, "factor": factor}
        return [o for o, a in zip(orders, active) if a], rows, info
