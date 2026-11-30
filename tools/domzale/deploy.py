"""Domžale: naloži 4 nove widget tipe (widgets/domzale/*) in sestavi dashboard s stanjema Pregled + Obračun.
Obstoječi widget tipi se NE spreminjajo (vsi so novi, fqn domzale_*).
Varnostna kopija dashboarda pred spremembo: tools/domzale/backup/dashboard_domzale.json (fetch.py).
"""
import json, os, sys, uuid
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(HERE)); import config_nopandas  # noqa: F401 – naloži .env (brez pandas, če je blokiran)
from thingsboard_send_data import _request

DASHBOARD_ID = "e4cf9d30-d82f-11f1-8165-e3dbcd05613a"
WIDGET_DIR = os.path.join(ROOT, "widgets", "domzale")
CHART_JS = [{"url": "https://cdn.jsdelivr.net/npm/chart.js@4.4.0/dist/chart.umd.min.js"}]

# fqn -> (mapa z datotekami, ime, potrebuje Chart.js)
WIDGET_TYPES = {
    "domzale_energy_flow": ("energy_flow", "Domžale – tok energije", False),
    "domzale_kpi_cards": ("kpi_cards", "Domžale – kartice", False),
    "domzale_power_chart": ("power_chart", "Domžale – graf moči danes", True),
    "domzale_obracun": ("obracun", "Domžale – obračun", True),
}
# Graf moči je normalen časovni widget: TB pošilja podatke po časovnem oknu widgeta
# ("Danes", AVG na 1 min); ostali so "latest" (zadnja vrednost).
WIDGET_KIND = {"domzale_power_chart": "timeseries"}
CHART_TIMEWINDOW = {
    "selectedTab": 0,
    "realtime": {"realtimeType": 1, "quickInterval": "CURRENT_DAY", "timewindowMs": 86400000, "interval": 60000},
    "aggregation": {"type": "AVG", "limit": 50000},
}

# alias -> naprava 07-*
DEVICES = {
    "P3": "a5b04be0-d825-11f1-8165-e3dbcd05613a",          # 07-dlmsMeterP3 (glavni)
    "P3 rezerva": "a3fa1060-d825-11f1-8165-e3dbcd05613a",  # 07-elNet_P3
    "P2": "a425b440-d825-11f1-8165-e3dbcd05613a",          # 07-dlmsMeterP2
    "P2 rezerva": "a4428b10-d825-11f1-8165-e3dbcd05613a",  # 07-elNet_P2
    "Sonce": "a4164af0-d825-11f1-8165-e3dbcd05613a",       # 07-solarEdgeAgg
    "Baterija": "a52f0df0-d825-11f1-8165-e3dbcd05613a",    # 07-enerArkAgg
    "EnergyManager": "a490f930-d825-11f1-8165-e3dbcd05613a",
    # posamezne naprave za obračun (števci agregatov padejo, ko naprava izpade iz komunikacije)
    "Sonce G1": "a4058210-d825-11f1-8165-e3dbcd05613a",
    "Sonce G2": "a4615db0-d825-11f1-8165-e3dbcd05613a",
    "Sonce G3": "a3e7e7f0-d825-11f1-8165-e3dbcd05613a",
    "Sonce G4": "a4336fe0-d825-11f1-8165-e3dbcd05613a",
    "Baterija U1": "a456af50-d825-11f1-8165-e3dbcd05613a",
    "Baterija U2": "a49f7820-d825-11f1-8165-e3dbcd05613a",
    "Baterija U3": "a4713c30-d825-11f1-8165-e3dbcd05613a",
    "Baterija U4": "a4831680-d825-11f1-8165-e3dbcd05613a",
}
ALIAS_IDS = {name: str(uuid.uuid5(uuid.NAMESPACE_URL, "domzale-alias-" + name)) for name in DEVICES}


def read(folder, name):
    return open(os.path.join(WIDGET_DIR, folder, name), encoding="utf-8").read()


def find_widget_type(fqn):
    page = _request("GET", "/api/widgetTypes", params={"pageSize": 500, "page": 0, "tenantOnly": "true"}).json()
    for item in page["data"]:
        if item.get("fqn") == fqn:
            return _request("GET", f"/api/widgetType/{item['id']['id']}").json()
    return None


def deploy_widget_types():
    for fqn, (folder, name, chartjs) in WIDGET_TYPES.items():
        wt = find_widget_type(fqn) or {"fqn": fqn, "deprecated": False, "scada": False, "descriptor": {}}
        wt["name"] = name
        wt["descriptor"].update({
            "type": WIDGET_KIND.get(fqn, "latest"), "sizeX": 8, "sizeY": 5,
            "resources": CHART_JS if chartjs else [],
            "templateHtml": read(folder, "template.html"),
            "templateCss": read(folder, "style.css"),
            "controllerScript": read(folder, "controller.js"),
            "settingsForm": [], "dataKeySettingsForm": [],
            "defaultConfig": json.dumps({"datasources": [], "showTitle": False, "settings": {}}),
        })
        saved = _request("POST", "/api/widgetType", json=wt).json()
        print("widget type", fqn, saved["id"]["id"], "version", saved.get("version"))


def ds(alias, keys):
    return {"type": "entity", "name": alias, "entityAliasId": ALIAS_IDS[alias], "filterId": None,
            "dataKeys": [{"name": k, "type": "timeseries", "label": k, "color": "#2196f3", "settings": {}}
                         for k in keys]}


def widget(fqn, datasources, title):
    wid = str(uuid.uuid5(uuid.NAMESPACE_URL, "domzale-widget-" + fqn))
    w = {
        "id": wid, "typeFullFqn": "tenant." + fqn, "type": WIDGET_KIND.get(fqn, "latest"), "sizeX": 8, "sizeY": 5,
        "config": {"datasources": datasources, "showTitle": False, "title": title,
                   "backgroundColor": "#ffffff", "color": "rgba(0, 0, 0, 0.87)", "padding": "8px",
                   "settings": {}, "dropShadow": True, "enableFullscreen": True, "borderRadius": "6px",
                   "widgetStyle": {}, "actions": {}},
    }
    if fqn in WIDGET_KIND:
        w["config"]["useDashboardTimewindow"] = False
        w["config"]["displayTimewindow"] = False
        w["config"]["timewindow"] = json.loads(json.dumps(CHART_TIMEWINDOW))
    return wid, w


def patch_chart_widget():
    """Samo graf moči na obstoječem dashboardu -> časovni widget (ostale Davidove spremembe ostanejo)."""
    d = _request("GET", f"/api/dashboard/{DASHBOARD_ID}").json()
    backup = os.path.join(HERE, "backup", "dashboard_before_chart_patch_v%s.json" % d.get("version"))
    json.dump(d, open(backup, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    n = 0
    for w in d["configuration"]["widgets"].values():
        if w.get("typeFullFqn") == "tenant.domzale_power_chart":
            w["type"] = "timeseries"
            w["config"]["useDashboardTimewindow"] = False
            w["config"]["displayTimewindow"] = False
            w["config"]["timewindow"] = json.loads(json.dumps(CHART_TIMEWINDOW))
            n += 1
    saved = _request("POST", "/api/dashboard", json=d).json()
    print("graf popravljen na", n, "widgetih; dashboard version", saved.get("version"), "kopija:", backup)


def nav_button(template, label, target, key):
    w = json.loads(json.dumps(template))
    wid = str(uuid.uuid5(uuid.NAMESPACE_URL, "domzale-nav-" + key))
    w["id"] = wid
    w["config"]["settings"]["appearance"]["label"] = label
    act = w["config"]["actions"]["click"][0]
    act["id"] = str(uuid.uuid5(uuid.NAMESPACE_URL, "domzale-nav-act-" + key))
    act["targetDashboardStateId"] = target
    return wid, w


def grid(columns_margin, row_height):
    return {"layoutType": "default", "backgroundColor": "#F4F6F9", "columns": 24, "margin": columns_margin,
            "outerMargin": True, "backgroundSizeMode": "100%", "minColumns": 24, "viewFormat": "grid",
            "autoFillHeight": False, "rowHeight": row_height, "mobileAutoFillHeight": False,
            "mobileRowHeight": row_height}


def build_dashboard():
    d = _request("GET", f"/api/dashboard/{DASHBOARD_ID}").json()
    c = d["configuration"]
    template_btn = next(w for w in c["widgets"].values() if w["typeFullFqn"] == "system.action_button")

    c["entityAliases"] = {
        ALIAS_IDS[name]: {"id": ALIAS_IDS[name], "alias": name,
                          "filter": {"type": "singleEntity", "resolveMultiple": False,
                                     "singleEntity": {"entityType": "DEVICE", "id": dev}}}
        for name, dev in DEVICES.items()}

    P = "power_active_total[kW]"
    widgets = {}
    flow_id, w = widget("domzale_energy_flow", [ds("P3", [P]), ds("P3 rezerva", [P]), ds("P2", [P]), ds("P2 rezerva", [P]),
                                               ds("Sonce", ["active_power_total[kW]"]),
                                               ds("Baterija", ["active_power_total[kW]", "SOC[%]"])], "Tok energije")
    widgets[flow_id] = w
    kpi_id, w = widget("domzale_kpi_cards", [ds("P3", [P]), ds("P3 rezerva", [P]),
                                             ds("Sonce", ["active_power_total[kW]", "inverters_rated_power[kW]",
                                                          "devices_in_comm_fault_state[]"]),
                                             ds("Baterija", ["active_power_total[kW]", "SOC[%]"]),
                                             ds("EnergyManager", ["state", "effective_state", "running", "error",
                                                                  "current_price[EUR_MWh]"])], "Kartice")
    widgets[kpi_id] = w
    chart_id, w = widget("domzale_power_chart", [ds("P3", [P]), ds("P3 rezerva", [P]), ds("P2", [P]),
                                                 ds("Sonce", ["active_power_total[kW]"]),
                                                 ds("Baterija", ["active_power_total[kW]", "SOC[%]"])], "Moči danes")
    widgets[chart_id] = w
    E = "import_active_energy_total[kWh]"
    ob_id, w = widget("domzale_obracun", [ds("P3", [E]), ds("P3 rezerva", [E]), ds("P2", [E])] +
                      [ds("Sonce G%d" % i, ["exported_active_energy[kWh]"]) for i in range(1, 5)] +
                      [ds("Baterija U%d" % i, ["imported_activ_energy[kWh]"]) for i in range(1, 5)], "Obračun")
    widgets[ob_id] = w

    navs = {}
    for state_id in ("default", "obracun"):
        a_id, a = nav_button(template_btn, "Pregled", "default", state_id + "-pregled")
        b_id, b = nav_button(template_btn, "Obračun", "obracun", state_id + "-obracun")
        widgets[a_id], widgets[b_id] = a, b
        navs[state_id] = (a_id, b_id)

    def nav_layout(state_id, xs):
        a_id, b_id = navs[state_id]
        if xs:
            return {a_id: {"sizeX": 12, "sizeY": 3, "row": 0, "col": 0},
                    b_id: {"sizeX": 12, "sizeY": 3, "row": 0, "col": 12}}
        return {a_id: {"sizeX": 3, "sizeY": 1, "row": 0, "col": 0, "mobileOrder": 0},
                b_id: {"sizeX": 3, "sizeY": 1, "row": 0, "col": 3, "mobileOrder": 1}}

    pregled_md = nav_layout("default", False)
    pregled_md.update({
        kpi_id: {"sizeX": 24, "sizeY": 2, "row": 1, "col": 0, "mobileOrder": 2},
        flow_id: {"sizeX": 10, "sizeY": 6, "row": 3, "col": 0, "mobileOrder": 3},
        chart_id: {"sizeX": 14, "sizeY": 6, "row": 3, "col": 10, "mobileOrder": 4},
    })
    pregled_xs = nav_layout("default", True)
    pregled_xs.update({
        kpi_id: {"sizeX": 24, "sizeY": 9, "row": 3, "col": 0},
        flow_id: {"sizeX": 24, "sizeY": 10, "row": 12, "col": 0},
        chart_id: {"sizeX": 24, "sizeY": 14, "row": 22, "col": 0},
    })
    obracun_md = nav_layout("obracun", False)
    obracun_md[ob_id] = {"sizeX": 24, "sizeY": 10, "row": 1, "col": 0, "mobileOrder": 2}
    obracun_xs = nav_layout("obracun", True)
    obracun_xs[ob_id] = {"sizeX": 24, "sizeY": 36, "row": 3, "col": 0}

    def state(name, root, md, xs):
        return {"name": name, "root": root, "layouts": {"main": {
            "widgets": md, "gridSettings": grid(10, 70),
            "breakpoints": {"xs": {"widgets": xs, "gridSettings": grid(8, 30)}}}}}

    c["widgets"] = widgets
    c["states"] = {"default": state("Pregled", True, pregled_md, pregled_xs),
                   "obracun": state("Obračun", False, obracun_md, obracun_xs)}
    saved = _request("POST", "/api/dashboard", json=d).json()
    print("dashboard", saved["title"], "version", saved.get("version"))


# Dashboard prepiše celotne widgete in stanja (tudi ročne spremembe v TB urejevalniku)!
# Zato privzeto nalagamo samo widget tipe; dashboard samo, ko se spremenijo aliasi/postavitev.
REBUILD_DASHBOARD = False
PATCH_CHART = False  # enkratni popravek grafa (2026-11-05) je že narejen

if __name__ == "__main__":
    deploy_widget_types()
    if PATCH_CHART:
        patch_chart_widget()
    if REBUILD_DASHBOARD:
        d = _request("GET", f"/api/dashboard/{DASHBOARD_ID}").json()
        backup = os.path.join(HERE, "backup", "dashboard_before_rebuild_v%s.json" % d.get("version"))
        json.dump(d, open(backup, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("varnostna kopija:", backup)
        build_dashboard()
