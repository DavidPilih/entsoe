"""Skupno vsem napravam: iz Step → ukaz za baterijo, vrstica za bazo, točke za ThingsBoard."""
from config import INTERVAL_HOURS, to_ms


def operation(step, empty_soc=None, idle_setpoint=None, full_soc=1.):
    """(operation, setpoint na števcu omrežje–objekt kW; + odjem, − oddaja).

    idle: baterija miruje, števec ni reguliran (None).
    charging: polnjenje iz omrežja, setpoint = načrtovan odjem.
    discharging: praznjenje z oddajo v omrežje, setpoint < 0.
    self_consumption: vse ostalo, setpoint = načrtovan odjem ≥ 0.
    empty_soc: miruje in je prazna (SOC ≤ empty_soc) → self_consumption 0 (BMS ne prazni).
    idle_setpoint: miruje POLNA → to število namesto None (krmilnik ob None obdrži zadnjo vrednost);
      delno polna v mirovanju dobi napovedan odjem, ker bi jo visok setpoint polnil iz omrežja.
    """
    battery, grid = step.battery_kw, round(step.grid_kw, 3)
    if abs(battery) <= 1e-6:
        if empty_soc is not None and step.soc <= empty_soc + 1e-3:
            return "self_consumption", 0.
        if idle_setpoint is None:
            return "idle", None
        return "idle", float(idle_setpoint) if step.soc >= full_soc - 1e-3 else max(grid, 0.)
    if battery > 0 and grid > 0:
        return "charging", grid
    if battery < 0 and grid < 0:
        return "discharging", grid
    return "self_consumption", max(grid, 0.)


def database_rows(steps, power_kw, **options):
    """Vrstice za device_energy_schedule: (čas ms, auto −1..1, operation, setpoint).
    options = empty_soc, idle_setpoint, full_soc (glej operation)."""
    return [(to_ms(s.time), s.battery_kw / power_kw, *operation(s, **options)) for s in steps]


def telemetry(steps, start, battery):
    """Iste TB točke kot stari client.build_telemetry (widget jih že pozna). Poraba se ne pošilja,
    ker forecast_consumption[kW] piše napoved porabe (consumption2.py)."""
    h_ms = int(INTERVAL_HOURS * 3600 * 1000)
    points = [{"ts": to_ms(start), "values": {
        "forecasted_soc[%]": battery.soc * 100,
        "battery_model_power[kW]": battery.power_kw, "battery_model_capacity[kWh]": battery.capacity_kwh,
        "battery_model_min_soc[%]": battery.min_soc * 100, "battery_model_max_soc[%]": battery.max_soc * 100}}]
    for s in steps:
        imported, exported = max(0., s.grid_kw), max(0., -s.grid_kw)
        surplus = max(0., s.solar_kw - s.load_kw)
        charge = max(0., s.battery_kw)
        points.append({"ts": to_ms(s.time), "values": {
            "schedule_auto": s.battery_kw / battery.power_kw,
            "forecast_solar[kW]": s.solar_kw, "forecast_battery[kW]": s.battery_kw,
            "forecast_grid[kW]": s.grid_kw, "forecast_grid_import[kW]": imported,
            "forecast_grid_export[kW]": exported,
            "forecast_result[EUR]": s.price * (exported - imported) * INTERVAL_HOURS / 1000,
            "forecast_solar_to_battery[kW]": min(surplus, charge),
            "forecast_grid_to_battery[kW]": max(0., charge - surplus)}})
        points.append({"ts": to_ms(s.time) + h_ms, "values": {"forecasted_soc[%]": s.soc * 100}})
    return points
