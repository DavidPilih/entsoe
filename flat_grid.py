"""Raven nivo omrežja (flat grid) – čiste funkcije, brez baze.

load_kw = profil neto porabe (poraba − sonce) po 15-min intervalih [kW].
slot_h  = dolžina intervala v urah (število ali seznam – prvi interval je lahko krajši, ker je delno že mimo).

flat_grid_level:   podnevi – baterija pokrije vse nad nivojem G (praznjenje), porabi točno energy_kwh.
flat_charge_level: ponoči – baterija polni do nivoja G (G − poraba), napolni točno energy_needed_kwh.
"""

ITERATIONS = 60  # bisekcija: 60 korakov = natančnost veliko pod 1 W


def _hours(slot_h, n):
    return list(slot_h) if isinstance(slot_h, (list, tuple)) else [slot_h] * n


def flat_grid_level(load_kw, energy_kwh, p_max_kw, slot_h=0.25):
    """Nivo G ≥ 0: Σ min(p_max, max(0, L_t − G)) × slot_h = energy_kwh.

    Če baterija lahko pokrije vse (tudi pri G = 0), je G = 0 (nikoli izvoz).
    Če energije ni (≤ 0), je G = max(load) – baterija miruje.
    """
    if not load_kw:
        return 0.
    hours = _hours(slot_h, len(load_kw))
    top = max(0., max(load_kw))
    if energy_kwh <= 0:
        return top

    def used(level):
        return sum(min(p_max_kw, max(0., load - level)) * h for load, h in zip(load_kw, hours))

    if used(0.) <= energy_kwh:
        return 0.
    low, high = 0., top  # used pada, ko G raste
    for _ in range(ITERATIONS):
        mid = (low + high) / 2
        if used(mid) > energy_kwh:
            low = mid
        else:
            high = mid
    return high


def flat_charge_level(load_kw, energy_needed_kwh, p_max_kw, grid_limit_kw, slot_h=0.25):
    """Nivo G ≤ grid_limit: Σ min(p_max, max(0, G − L_t)) × slot_h = energy_needed_kwh.

    Če do polnega ne gre niti pri G = grid_limit, je G = grid_limit (polni, kolikor se da).
    Če ni treba polniti (≤ 0), je G = min(load) (baterija miruje).
    """
    if not load_kw:
        return float(grid_limit_kw)
    hours = _hours(slot_h, len(load_kw))
    bottom = min(load_kw)
    if energy_needed_kwh <= 0:
        return min(float(grid_limit_kw), bottom)

    def charged(level):
        return sum(min(p_max_kw, max(0., level - load)) * h for load, h in zip(load_kw, hours))

    if charged(grid_limit_kw) <= energy_needed_kwh:
        return float(grid_limit_kw)
    low, high = min(bottom, float(grid_limit_kw)), float(grid_limit_kw)  # charged raste, ko G raste
    for _ in range(ITERATIONS):
        mid = (low + high) / 2
        if charged(mid) < energy_needed_kwh:
            low = mid
        else:
            high = mid
    return high
