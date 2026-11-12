"""Algoritem "vodna gladina" za baterijo (čista matematika: brez baze, MQTT, interneta).

Vsak interval ima način (mode), ki ga določi naprava (devices/marsi.py):
- "charge":    polni, kolikor sme (meja moči, meja odjema iz omrežja), dokler ni polna
- "charge_slow": zaporedni intervali polnijo enakomerno čim počasneje, da je polna ob koncu bloka
- "discharge": prazni tako, da je odjem iz omrežja čim bolj raven (vodna gladina)
- "idle":      miruje
"""
from dataclasses import dataclass

H = 0.25  # dolžina intervala [h]


@dataclass
class Battery:
    capacity_kwh: float
    power_kw: float
    soc: float               # 0–1
    min_soc: float = 0.05
    max_soc: float = 1.0


@dataclass
class Interval:
    time: object             # pd.Timestamp (lokalni čas)
    price: float             # EUR/MWh
    solar_kw: float
    load_kw: float
    mode: str = "idle"       # charge / discharge / idle

    @property
    def net_kw(self):
        """Neto poraba = poraba − sonce (kolikor bi šlo iz omrežja brez baterije)."""
        return self.load_kw - self.solar_kw


@dataclass
class Step:
    """Rezultat za en interval."""
    time: object
    price: float
    solar_kw: float
    load_kw: float
    battery_kw: float        # + polni, − prazni
    grid_kw: float           # + odjem, − oddaja
    soc: float               # po koncu intervala


def flat_level(net, energy_kwh, power_kw):
    """Raven odjema L [kW]: baterija pokrije vse nad L (največ s polno močjo)
    in pri tem porabi točno energy_kwh. Nikoli pod 0 (baterija ne oddaja v omrežje)."""
    def used(level):
        return sum(min(power_kw, max(0., n - level)) for n in net) * H

    if not net or used(0.) <= energy_kwh:
        return 0.
    low, high = 0., max(net)
    for _ in range(60):  # bisekcija: used(L) pada, ko L raste
        mid = (low + high) / 2
        if used(mid) > energy_kwh:
            low = mid
        else:
            high = mid
    return high


def charge_level(limits, need_kwh):
    """Enakomerna moč polnjenja P [kW]: interval i polni min(P, limits[i]), skupaj need_kwh.
    Če časa ni dovolj, vsak interval polni z največjo dovoljeno močjo."""
    def used(power):
        return sum(min(power, limit) for limit in limits) * H

    if need_kwh <= 0 or not limits:
        return 0.
    if used(max(limits)) <= need_kwh:
        return max(limits)
    low, high = 0., max(limits)
    for _ in range(60):  # bisekcija: used(P) raste, ko P raste
        mid = (low + high) / 2
        if used(mid) < need_kwh:
            low = mid
        else:
            high = mid
    return high


def block_from(intervals, t, mode):
    """Indeksi zaporednih intervalov z istim načinom od t naprej."""
    block = [t]
    while block[-1] + 1 < len(intervals) and intervals[block[-1] + 1].mode == mode:
        block.append(block[-1] + 1)
    return block


def plan(intervals, battery, charge_limit_kw, grid_limit_kw):
    """Urnik po intervalih. Okno praznjenja = zaporedni "discharge" intervali (načrt za celo okno naenkrat)."""
    low, high = battery.capacity_kwh * battery.min_soc, battery.capacity_kwh * battery.max_soc
    energy = min(high, max(low, battery.capacity_kwh * battery.soc))
    steps, discharge, slow = [], {}, {}

    def limit(iv):
        return max(0., min(charge_limit_kw, grid_limit_kw - iv.net_kw))

    for t, iv in enumerate(intervals):
        battery_kw = 0.
        if iv.mode == "discharge":
            if t not in discharge:  # prvi interval okna: raven za celo okno
                block = block_from(intervals, t, "discharge")
                net = [max(0., intervals[i].net_kw) for i in block]
                level = flat_level(net, energy - low, battery.power_kw)
                discharge = {i: -min(battery.power_kw, max(0., n - level)) for i, n in zip(block, net)}
            battery_kw = max(discharge[t], -(energy - low) / H)
        elif iv.mode == "charge_slow":
            if t not in slow:  # prvi interval bloka: enakomerna moč iz trenutnega SOC
                block = block_from(intervals, t, "charge_slow")
                level = charge_level([limit(intervals[i]) for i in block], high - energy)
                slow = {i: min(level, limit(intervals[i])) for i in block}
            battery_kw = slow[t]
        elif iv.mode == "charge":
            battery_kw = limit(iv)
        if battery_kw > 0:
            missing = high - energy if high - energy > 1e-3 else 0.  # < 1 Wh: polna (zaokroževanje)
            battery_kw = min(battery_kw, missing / H)
        energy = min(high, max(low, energy + battery_kw * H))
        steps.append(Step(iv.time, iv.price, iv.solar_kw, iv.load_kw, battery_kw,
                          iv.net_kw + battery_kw, energy / battery.capacity_kwh))
    return steps
