"""Za lokalni test widgeta primerjava: prenese surove podatke Weintek-Deplast za zadnje DNI dni v test_data.json."""
import json, os, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE)); import config_nopandas  # noqa: F401
from thingsboard_send_data import _request

DEVICE_ID = "c7829310-ddd2-11f1-8165-e3dbcd05613a"   # Weintek-Deplast
DNI = 3
KEYS = ["forecast_battery[kW]", "forecasted_soc[%]", "forecast_consumption[kW]", "forecast_consumption_lower[kW]",
        "forecast_consumption_upper[kW]", "forecast_grid[kW]", "forecast_solar[kW]", "P_HEE_kW", "HEE_SOC",
        "P_objekt_kW", "P_prag_kW", "P_SE_kW", "plan_da_battery[kW]", "plan_da_soc[%]", "plan_da_consumption[kW]",
        "plan_da_solar[kW]", "plan_da_grid[kW]"]
end = int(time.time() * 1000); start = end - DNI * 86400000
r = _request("GET", f"/api/plugins/telemetry/DEVICE/{DEVICE_ID}/values/timeseries",
             params={"keys": ",".join(KEYS), "startTs": start, "endTs": end, "limit": 50000, "agg": "NONE"}).json()
out = {"from": start, "to": end, "data": {k: [[p["ts"], p["value"]] for p in v] for k, v in r.items()}}
json.dump(out, open(os.path.join(HERE, "test_data.json"), "w"))
print({k: len(v) for k, v in out["data"].items()})
