"""Namesti trak "Energijski tokovi" SAMO na kopijo: widget type interactive_chart_prices3_copy
in dashboard scada28.10-COPY (Marsigroup). Original scada2 / interactive_chart_prices3 se ne spreminja.
Varnostna kopija pred spremembo je v tools/tb_backup/ (tb_fetch_widget_copy.py).
"""
import os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import config  # naloži .env
from thingsboard_send_data import _request

WIDGET_TYPE_ID = "b13aa0a0-cee8-11f1-95da-21a288838072"     # interactive chart prices (COPY)
DASHBOARD_ID = "f8054ed0-d29a-11f1-95da-21a288838072"       # scada28.10-COPY
WIDGET_ID = "6403e60e-2bce-c00a-db7e-ce0367d639b6"
MARSI_DEVICE_ID = "01f564f0-cd16-11f1-95da-21a288838072"
SCRIPT = os.path.join(os.path.dirname(HERE), "widgets", "interactive chart", "widget interactive chart prices COPY.js")
NEW_KEYS = [  # (ključ, barva)
    ("forecast_battery[kW]", "#2e7d32"),
    ("forecast_solar[kW]", "#f5b800"),
    ("forecast_grid_import[kW]", "#c62828"),
    ("forecast_grid_export[kW]", "#1565c0"),
]

wt = _request("GET", f"/api/widgetType/{WIDGET_TYPE_ID}").json()
assert wt.get("fqn") == "interactive_chart_prices3_copy", wt.get("fqn")
wt["descriptor"]["controllerScript"] = open(SCRIPT, encoding="utf-8").read()
saved = _request("POST", "/api/widgetType", json=wt).json()
print("Widget type shranjen:", saved.get("name"), "version", saved.get("version"))

d = _request("GET", f"/api/dashboard/{DASHBOARD_ID}").json()
assert d["title"] == "scada28.10-COPY", d["title"]
widget = d["configuration"]["widgets"][WIDGET_ID]
assert widget["typeFullFqn"] == "tenant.interactive_chart_prices3_copy"
source = next(ds for ds in widget["config"]["datasources"]
              if ds.get("type") == "device" and ds.get("deviceId") == MARSI_DEVICE_ID)
names = {k["name"] for k in source["dataKeys"]}
for name, color in NEW_KEYS:
    if name not in names:
        source["dataKeys"].append({"name": name, "type": "timeseries", "label": name,
                                   "color": color, "settings": {}})
        print("Dodan ključ:", name)
saved = _request("POST", "/api/dashboard", json=d).json()
print("Dashboard shranjen:", saved["title"], "version", saved.get("version"))
