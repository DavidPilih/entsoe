"""03-enerArkAgg: borzne cene + napoved sonca in porabe → DP optimizacija (čiste funkcije).

Iste nastavitve kot stari client.parse_request (marža 0,1, minimum_profit 0,8, SOC 5–100 %).
Ročni urnik (manual) ima prednost: deleži −1..1 po intervalih, takrat DP ne išče najboljše poti.
"""
from dataclasses import dataclass

from algorithms.dp import optimize_energy
from algorithms.water_level import Step


@dataclass
class EnerArkSettings:
    margin: float = 0.1            # nakup = cena × (1 + margin)
    sell_margin: float = 0.1       # oddaja = cena − m·|cena|
    minimum_profit: float = 0.8    # kazen za polnjenje [EUR/MWh]


def make_plan(times, prices, solar, load, battery, settings=EnerArkSettings(), active=None, manual=None):
    """Urnik za vse intervale (neaktivni = pretekli, baterija miruje). Vrne seznam Step."""
    data = [{"time": t.isoformat(), "price": p} for t, p in zip(times, prices)]
    orders = optimize_energy(data, battery.capacity_kwh, battery.power_kw, battery.soc, battery.min_soc,
                             battery.max_soc, solar, load, settings.margin, settings.minimum_profit,
                             active=active, manual=manual, sell_margin=settings.sell_margin)
    return [Step(t, o["price"], o["solar_kw"], o["consumption_kw"], o["battery_kw"], o["grid_kw"], o["soc"])
            for t, o in zip(times, orders)]
