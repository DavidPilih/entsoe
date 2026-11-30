"""Widget "Ročni urnik" (vnos čas: vrednost): naloži widget tip manual_schedule_input (widgets/manual_schedule/)
in ga enkrat doda na Marsi dashboard (scada28.10-COPY), stanje default: namizje desno od html fronta,
telefon takoj pod načinom delovanja (ostali widgeti na telefonu se zamaknejo navzdol).
Kopija dashboarda pred spremembo v tools/manual_schedule/backup/.
"""
import json, os, sys, uuid
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(HERE)); import config_nopandas  # noqa: F401 – naloži .env (brez pandas, če je blokiran)
from thingsboard_send_data import _request

FQN = "manual_schedule_input"
SRC = os.path.join(ROOT, "widgets", "manual_schedule")
DASHBOARD_ID = "f8054ed0-d29a-11f1-95da-21a288838072"   # scada28.10-COPY (Marsigroup)
MARSI_DEVICE_ID = "01f564f0-cd16-11f1-95da-21a288838072"
ADD_TO_DASHBOARD = False  # že dodan na scada28.10-COPY (2026-11-12)
XS_ROW, XS_HEIGHT = 14, 22          # telefon: pod načinom delovanja (vrstice po 30 px)
MD_POS = {"sizeX": 7, "sizeY": 7, "row": 3, "col": 17}


def read(name):
    return open(os.path.join(SRC, name), encoding="utf-8").read()


def deploy_type():
    page = _request("GET", "/api/widgetTypes", params={"pageSize": 500, "page": 0, "tenantOnly": "true"}).json()
    found = next((i for i in page["data"] if i.get("fqn") == FQN), None)
    wt = _request("GET", f"/api/widgetType/{found['id']['id']}").json() if found else \
        {"fqn": FQN, "deprecated": False, "scada": False, "descriptor": {}}
    wt["name"] = "Ročni urnik (vnos)"
    wt["descriptor"].update({
        "type": "latest", "sizeX": 7, "sizeY": 7, "resources": [],
        "templateHtml": read("template.html"), "templateCss": read("style.css"),
        "controllerScript": read("controller.js"), "settingsForm": [], "dataKeySettingsForm": [],
        "defaultConfig": json.dumps({"datasources": [], "showTitle": False, "settings": {}}),
    })
    saved = _request("POST", "/api/widgetType", json=wt).json()
    print("widget type", FQN, saved["id"]["id"], "version", saved.get("version"))


def add_to_dashboard():
    d = _request("GET", f"/api/dashboard/{DASHBOARD_ID}").json()
    c = d["configuration"]
    if any(w.get("typeFullFqn") == "tenant." + FQN for w in c["widgets"].values()):
        print("widget je že na dashboardu")
        return
    os.makedirs(os.path.join(HERE, "backup"), exist_ok=True)
    backup = os.path.join(HERE, "backup", "dashboard_v%s.json" % d["version"])
    json.dump(d, open(backup, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    wid = str(uuid.uuid4())
    c["widgets"][wid] = {
        "id": wid, "typeFullFqn": "tenant." + FQN, "type": "latest", "sizeX": 7, "sizeY": 7,
        "config": {"datasources": [{"type": "device", "deviceId": MARSI_DEVICE_ID,
                                    "dataKeys": [{"name": "HEE_SOC", "type": "timeseries", "label": "HEE_SOC",
                                                  "color": "#2196f3", "settings": {}}]}],
                   "showTitle": False, "title": "Ročni urnik", "backgroundColor": "#ffffff",
                   "color": "rgba(0, 0, 0, 0.87)", "padding": "8px", "settings": {}, "dropShadow": True,
                   "borderRadius": "6px", "widgetStyle": {}, "actions": {}},
    }
    lay = c["states"]["default"]["layouts"]["main"]
    lay["widgets"][wid] = dict(MD_POS)
    xs = lay["breakpoints"]["xs"]["widgets"]
    for pos in xs.values():
        if pos["row"] >= XS_ROW:
            pos["row"] += XS_HEIGHT
    xs[wid] = {"col": 0, "row": XS_ROW, "sizeX": 24, "sizeY": XS_HEIGHT}
    saved = _request("POST", "/api/dashboard", json=d).json()
    print("dodan na dashboard", saved["title"], "version", saved.get("version"), "kopija:", backup)


if __name__ == "__main__":
    deploy_type()
    if ADD_TO_DASHBOARD:
        add_to_dashboard()
