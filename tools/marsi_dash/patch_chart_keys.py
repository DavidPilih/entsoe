"""Enkratno (2026-11-11): ključi grafa na Marsi dashboardu.
- odstrani ključe, ki jih naprava Marsigroup nima (graf zanje nikoli ni dobil podatkov)
- HEE_SOC dobi label "SOC[%]", da ga widget obravnava kot SOC (os %, napoved SOC)
- doda izmerjene vrednosti (P_*) ob napovedih in parametre baterije za lokalni izračun SOC
Kopija dashboarda pred spremembo v backup/. Brisanje je samo iz nastavitev widgeta, telemetrija v TB ostane.
"""
import json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, os.path.dirname(HERE)); import config_nopandas  # noqa: F401 – naloži .env (brez pandas, če je blokiran)
from thingsboard_send_data import _request

DASHBOARD_ID = "f8054ed0-d29a-11f1-95da-21a288838072"
MARSI_DEVICE_ID = "01f564f0-cd16-11f1-95da-21a288838072"
REMOVE = ["SOC[%]", "max_discharge_power[kW]", "active_power_total[kW]", "consumption[kW]"]
RELABEL = {"HEE_SOC": "SOC[%]"}
ADD = [  # (ključ, label, barva) – barva enaka kot pri pripadajoči napovedi
    ("P_objekt_kW", "Poraba – izmerjeno [kW]", "#15956b"),
    ("P_SE_kW", "Sonce – izmerjeno [kW]", "#f5b800"),
    ("P_prag_kW", "Omrežje – izmerjeno: + nakup / − prodaja [kW]", "#673ab7"),
    ("P_HEE_kW", "Hranilnik – izmerjeno: + polnjenje [kW]", "#2e7d32"),
    ("battery_model_power[kW]", "battery_model_power[kW]", "#607d8b"),
    ("battery_model_capacity[kWh]", "battery_model_capacity[kWh]", "#607d8b"),
    ("battery_model_min_soc[%]", "battery_model_min_soc[%]", "#607d8b"),
    ("battery_model_max_soc[%]", "battery_model_max_soc[%]", "#607d8b"),
]

d = _request("GET", f"/api/dashboard/{DASHBOARD_ID}").json()
backup = os.path.join(HERE, "backup", "dashboard_before_chart_keys_v%s.json" % d["version"])
json.dump(d, open(backup, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
for w in d["configuration"]["widgets"].values():
    if w["typeFullFqn"] != "tenant.interactive_chart_prices_marsi":
        continue
    ds = next(s for s in w["config"]["datasources"] if s.get("deviceId") == MARSI_DEVICE_ID)
    ds["dataKeys"] = [k for k in ds["dataKeys"] if k["name"] not in REMOVE]
    for k in ds["dataKeys"]:
        if k["name"] in RELABEL:
            k["label"] = RELABEL[k["name"]]
    have = {k["name"] for k in ds["dataKeys"]}
    for name, label, color in ADD:
        if name not in have:
            ds["dataKeys"].append({"name": name, "type": "timeseries", "label": label, "color": color, "settings": {}})
    print("ključi:", [k["name"] for k in ds["dataKeys"]])
saved = _request("POST", "/api/dashboard", json=d).json()
print("dashboard version", saved["version"], "kopija:", backup)
