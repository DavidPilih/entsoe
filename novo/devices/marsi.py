"""Marsigroup: iz napovedi in meritev → urnik (čiste funkcije, brez baze/MQTT/interneta).

Koraki v make_plan:
1) Popravek z zadnjo uro: razmerje = izmerjeni neto (poraba − sonce) ÷ napovedani neto zadnje ure.
   S tem razmerjem pomnožimo napovedani neto za preostanek današnjega okna praznjenja.
2) Pesimizem: neto še × cfg.pessimism, razen v zadnji uri okna (takrat se porabi vse).
3) algorithms.water_level: ponoči polni, med delavniki high_from–peak_to prazni z ravnim odjemom.
"""
from dataclasses import dataclass

import pandas as pd

from algorithms import water_level
from algorithms.water_level import Interval
from devices.workdays import is_workday

RATIO_LIMITS = (0.5, 1.5)     # popravek z zadnjo uro ne sme biti prevelik
MIN_FORECAST_NET_KW = 10.     # pri manjšem napovedanem neto razmerje ni zanesljivo
SOLAR_REFERENCE_W_M2 = 1000.


@dataclass
class PlanInfo:
    measured_net: float
    forecast_net: float
    ratio: float
    factor: float


def timeline(slot):
    """15-min časi (lokalni, brez cone) od ure pred slot do konca jutrišnjega dne."""
    start = slot - pd.Timedelta(hours=1)
    end = slot.normalize() + pd.Timedelta(days=2)
    return list(pd.date_range(start, end, freq="15min", inclusive="left"))


def mode(ts, cfg):
    """Delavnik high_from–peak_to: prazni; ponoči charge_from–high_from: polni; sicer miruje.

    Z charge_full_by (npr. 5): charge_from–charge_full_by polni čim počasneje ("charge_slow"),
    charge_full_by–high_from polni s polno dovoljeno močjo samo, če še ni polna ("charge").
    """
    if is_workday(ts.date()) and cfg.high_from <= ts.hour < cfg.peak_to:
        return "discharge"
    if cfg.charge_full_by is not None and (ts.hour >= cfg.charge_from or ts.hour < cfg.charge_full_by):
        return "charge_slow"
    if ts.hour >= cfg.charge_from or ts.hour < cfg.high_from:
        return "charge"
    return "idle"


def price(ts, cfg):
    """VT med delavniki high_from–high_to, sicer MT (vikendi in prazniki ves dan MT)."""
    return cfg.high_price if is_workday(ts.date()) and cfg.high_from <= ts.hour < cfg.high_to else cfg.low_price


def solar_kw(rated_kw, radiation_w_m2, factor):
    """Napoved sonca = nazivna moč × obsevanje/1000 W/m² × faktor (izkoristek + napaka napovedi)."""
    return rated_kw * min(max(radiation_w_m2, 0.), SOLAR_REFERENCE_W_M2) / SOLAR_REFERENCE_W_M2 * factor


def net_ratio(measured_net, forecast_net):
    """Izmerjeno ÷ napovedano (zadnja ura), omejeno na RATIO_LIMITS; brez podatkov 1."""
    if measured_net is None or forecast_net is None or forecast_net < MIN_FORECAST_NET_KW:
        return 1.
    low, high = RATIO_LIMITS
    return min(high, max(low, measured_net / forecast_net))


def make_plan(slot, battery, cfg, times, solar, load, measured_load=None, measured_solar=None):
    """Urnik od slot naprej.

    times/solar/load: napoved po intervalih iz timeline(slot) (prva ura = pretekla, za popravek).
    measured_*: povprečje meritev zadnje ure [kW] (None, če ni podatkov).
    Vrne (seznam water_level.Step od slot naprej, PlanInfo).
    """
    past = [(l - s) for t, s, l in zip(times, solar, load) if t < slot]
    forecast_net = sum(past) / len(past) if past else None
    measured_net = (measured_load - measured_solar
                    if measured_load is not None and measured_solar is not None else None)
    ratio = net_ratio(measured_net, forecast_net)
    last_hour = slot.hour >= cfg.peak_to - 1
    factor = ratio * (1. if last_hour else cfg.pessimism)

    intervals = []
    for t, s, l in zip(times, solar, load):
        if t < slot:
            continue
        m = mode(t, cfg)
        if m == "discharge" and t.date() == slot.date() and l > s:
            l = s + (l - s) * factor  # popravljen neto za preostanek današnjega okna
        intervals.append(Interval(t, price(t, cfg), s, l, m))
    steps = water_level.plan(intervals, battery, cfg.charge_power_frac * battery.power_kw,
                             cfg.charge_grid_limit_kw)
    return steps, PlanInfo(measured_net, forecast_net, ratio, factor)
