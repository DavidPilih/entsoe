"""Deplast dashboard (DEPLAST): nov tip widgeta primerjava_deplast (plan / dejansko za pretekle dni) in
zavihek "Primerjava" z gumbom v navigaciji vseh zavihkov.
Izvor widgeta: widgets/deplast/primerjava/. Marsijevi tipi (*_marsi, ki jih uporablja tudi DEPLAST) se NE spreminjajo;
osnova descriptorja je le prebrana iz html_front_copy. Kopija dashboarda pred spremembo gre v backup/.
Lokalni test widgeta: tools/deplast_dash/primerjava_test.html (navodila v datoteki).
"""
import copy, json, os, sys, uuid
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.dirname(HERE)); import config_nopandas  # noqa: F401 – naloži .env
from thingsboard_send_data import _request

DASHBOARD_ID = "c114d170-de6b-11f1-8165-e3dbcd05613a"      # DEPLAST
DEVICE_ID = "c7829310-ddd2-11f1-8165-e3dbcd05613a"         # Weintek-Deplast
FQN = "primerjava_deplast"
NAME = "Primerjava plan / dejansko (Deplast)"
SOURCE_TYPE_ID = "b16c37f0-cee8-11f1-95da-21a288838072"     # html_front_copy – samo branje descriptorja
STATE_ID = "primerjava"
NAV_LABEL = "Primerjava"
FOLDER = os.path.join(ROOT, "widgets", "deplast", "primerjava")
VERSIONS_FILE = os.path.join(HERE, "deployed_versions.json")
PATCH_DASHBOARD = True   # False, ko je zavihek že dodan (potem se posodobi samo koda widgeta)

KEYS = [  # (ključ, oznaka, barva)
    ("forecast_battery[kW]", "Baterija – plan", "#2F5D8A"), ("P_HEE_kW", "Baterija – dejansko", "#E07B39"),
    ("forecasted_soc[%]", "SOC – plan", "#2F5D8A"), ("HEE_SOC", "SOC – dejansko", "#E07B39"),
    ("forecast_consumption[kW]", "Poraba – plan", "#2F5D8A"), ("forecast_consumption_lower[kW]", "Poraba – spodnja meja", "#9fb6cf"),
    ("forecast_consumption_upper[kW]", "Poraba – zgornja meja", "#9fb6cf"), ("P_objekt_kW", "Poraba – dejansko", "#E07B39"),
    ("forecast_grid[kW]", "Omrežje – plan", "#2F5D8A"), ("P_prag_kW", "Omrežje – dejansko", "#E07B39"),
    ("forecast_solar[kW]", "Sonce – plan", "#2F5D8A"), ("P_SE_kW", "Sonce – dejansko", "#E07B39"),
    ("plan_da_battery[kW]", "Baterija – plan dan prej", "#8E6FC4"), ("plan_da_soc[%]", "SOC – plan dan prej", "#8E6FC4"),
    ("plan_da_consumption[kW]", "Poraba – plan dan prej", "#8E6FC4"), ("plan_da_grid[kW]", "Omrežje – plan dan prej", "#8E6FC4"),
    ("plan_da_solar[kW]", "Sonce – plan dan prej", "#8E6FC4"),
]
# zgodovina zadnjih 7 dni, surove točke (widget sam povpreči na 15 min)
TIMEWINDOW = {"selectedTab": 1, "realtime": {"realtimeType": 0, "timewindowMs": 86400000, "interval": 900000},
              "history": {"historyType": 0, "timewindowMs": 7 * 86400000, "interval": 900000},
              "aggregation": {"type": "NONE", "limit": 50000}}


def read(name):
    return open(os.path.join(FOLDER, name), encoding="utf-8").read()


def find_widget_type(fqn):
    page = _request("GET", "/api/widgetTypes", params={"pageSize": 500, "page": 0, "tenantOnly": "true"}).json()
    for item in page["data"]:
        if item.get("fqn") == fqn:
            return _request("GET", f"/api/widgetType/{item['id']['id']}").json()
    return None


def deploy_type():
    assert "marsi" not in FQN
    try:
        known = json.load(open(VERSIONS_FILE, encoding="utf-8"))
    except FileNotFoundError:
        known = {}
    wt = find_widget_type(FQN)
    if wt is None:
        src = _request("GET", f"/api/widgetType/{SOURCE_TYPE_ID}").json()
        wt = {"fqn": FQN, "deprecated": False, "scada": False, "descriptor": copy.deepcopy(src["descriptor"])}
    elif FQN in known and wt.get("version") != known[FQN]:
        path = os.path.join(HERE, "backup", "wt_%s_v%s.json" % (FQN, wt.get("version")))
        json.dump(wt, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        sys.exit("PRESKOČENO: tip je bil v TB spremenjen (verzija %s namesto %s) – kopija %s" % (wt.get("version"), known[FQN], path))
    wt["name"] = NAME
    wt["descriptor"]["type"] = "timeseries"
    wt["descriptor"]["templateHtml"] = read("template.html")
    wt["descriptor"]["templateCss"] = read("style.css")
    wt["descriptor"]["controllerScript"] = read("controller.js")
    saved = _request("POST", "/api/widgetType", json=wt).json()
    known[FQN] = saved.get("version")
    json.dump(known, open(VERSIONS_FILE, "w", encoding="utf-8"), indent=1)
    print("widget type", FQN, saved["id"]["id"], "version", saved.get("version"))


def nav_label(w):
    return ((w["config"].get("settings") or {}).get("appearance") or {}).get("label")


def nav_button(c, state, label):
    for wid in state["layouts"]["main"]["widgets"]:
        w = c["widgets"][wid]
        if w.get("typeFullFqn") == "system.action_button" and nav_label(w) == label:
            return wid
    return None


def add_widget(c, layout, widget, pos):
    wid = str(uuid.uuid4())
    widget = copy.deepcopy(widget)
    widget["id"] = wid
    c["widgets"][wid] = widget
    layout["widgets"][wid] = pos
    return wid


def primerjava_button(c, template_wid):
    """Kopija gumba "Režimi" (isti videz) z oznako Primerjava in ciljem STATE_ID."""
    w = copy.deepcopy(c["widgets"][template_wid])
    w["config"]["settings"]["appearance"]["label"] = NAV_LABEL
    for a in w["config"]["actions"]["click"]:
        a["id"] = str(uuid.uuid4())
        a["targetDashboardStateId"] = STATE_ID
    return w


def chart_widget():
    return {
        "typeFullFqn": "tenant." + FQN, "type": "timeseries", "sizeX": 24, "sizeY": 24,
        "config": {
            "datasources": [{"type": "device", "name": "Weintek-Deplast", "deviceId": DEVICE_ID,
                             "dataKeys": [{"name": k, "type": "timeseries", "label": lbl, "color": col, "settings": {},
                                           "_hash": i / 100.0} for i, (k, lbl, col) in enumerate(KEYS)]}],
            "timewindow": TIMEWINDOW, "useDashboardTimewindow": False, "displayTimewindow": True,
            "showTitle": True, "title": "Primerjava: plan / dejansko", "titleStyle": {"fontSize": "16px", "fontWeight": 500},
            "backgroundColor": "#ffffff", "color": "rgba(0, 0, 0, 0.87)", "padding": "4px", "settings": {},
            "dropShadow": True, "enableFullscreen": True, "enableDataExport": True, "showLegend": False,
            "widgetStyle": {}, "widgetCss": "", "pageSize": 1024, "noDataDisplayMessage": "", "actions": {},
        },
    }


def patch_dashboard():
    d = _request("GET", f"/api/dashboard/{DASHBOARD_ID}").json()
    c = d["configuration"]
    if STATE_ID in c["states"]:
        print("Zavihek", STATE_ID, "že obstaja – dashboarda ne spreminjam.")
        return
    backup = os.path.join(HERE, "backup", "dashboard_before_primerjava_v%s.json" % d.get("version"))
    json.dump(d, open(backup, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    # nov zavihek: navigacija kot v "regime" + widget
    regime = c["states"]["regime"]
    state = {"name": "Primerjava", "root": False, "layouts": {"main": {"widgets": {}, "gridSettings": copy.deepcopy(regime["layouts"]["main"]["gridSettings"])}}}
    lay = state["layouts"]["main"]
    for wid, pos in regime["layouts"]["main"]["widgets"].items():
        if c["widgets"][wid].get("typeFullFqn") == "system.action_button":
            add_widget(c, lay, c["widgets"][wid], copy.deepcopy(pos))
    c["states"][STATE_ID] = state

    # gumb "Primerjava" v vrstici 1, stolpec 3 (desno od "Režimi") v vseh zavihkih
    for sid, st in c["states"].items():
        layout = st["layouts"]["main"]
        rez = nav_button(c, st, "Režimi")
        if rez is None or nav_button(c, st, NAV_LABEL):
            continue
        pos = copy.deepcopy(layout["widgets"][rez])
        pos.update({"row": 1, "col": 3})
        add_widget(c, layout, primerjava_button(c, rez), pos)
    add_widget(c, lay, chart_widget(), {"sizeX": 24, "sizeY": 24, "row": 2, "col": 0, "mobileHeight": 24, "mobileOrder": 10})

    saved = _request("POST", "/api/dashboard", json=d).json()
    print("dashboard", saved["title"], "version", saved.get("version"), "kopija:", backup)


if __name__ == "__main__":
    deploy_type()
    if PATCH_DASHBOARD:
        patch_dashboard()
