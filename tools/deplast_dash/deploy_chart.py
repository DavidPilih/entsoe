"""Deplast: graf moči kot nov tip interactive_chart_prices_deplast (kopija interactive_chart_prices_marsi
+ popravek: napoved se riše od "zdaj" naprej, ne od začetka trenutnega 15-min intervala).
Marsijev tip se NE spreminja (uporablja ga MARSIGROUP); na dashboardu DEPLAST se zamenja samo typeFullFqn,
nastavitve in viri podatkov ostanejo enaki. Kopija dashboarda pred spremembo gre v backup/.
"""
import copy, json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.dirname(HERE)); import config_nopandas  # noqa: F401 – naloži .env
from thingsboard_send_data import _request

DASHBOARD_ID = "c114d170-de6b-11f1-8165-e3dbcd05613a"      # DEPLAST
SOURCE_FQN = "interactive_chart_prices_marsi"              # samo branje
FQN = "interactive_chart_prices_deplast"
NAME = "interactive chart prices (Deplast)"
CONTROLLER = os.path.join(ROOT, "widgets", "deplast", "interactive_chart", "controller.js")
VERSIONS_FILE = os.path.join(HERE, "deployed_versions.json")


def find_widget_type(fqn):
    page = _request("GET", "/api/widgetTypes", params={"pageSize": 500, "page": 0, "tenantOnly": "true"}).json()
    for item in page["data"]:
        if item.get("fqn") == fqn:
            return _request("GET", f"/api/widgetType/{item['id']['id']}").json()
    return None


def deploy_type():
    assert "marsi" not in FQN
    known = json.load(open(VERSIONS_FILE, encoding="utf-8")) if os.path.exists(VERSIONS_FILE) else {}
    wt = find_widget_type(FQN)
    if wt is None:
        src = find_widget_type(SOURCE_FQN)
        wt = {"fqn": FQN, "deprecated": False, "scada": False, "descriptor": copy.deepcopy(src["descriptor"])}
    elif FQN in known and wt.get("version") != known[FQN]:
        sys.exit("PRESKOČENO: %s je bil v TB spremenjen (verzija %s namesto %s)" % (FQN, wt.get("version"), known[FQN]))
    wt["name"] = NAME
    wt["descriptor"]["controllerScript"] = open(CONTROLLER, encoding="utf-8").read()
    saved = _request("POST", "/api/widgetType", json=wt).json()
    known[FQN] = saved.get("version")
    json.dump(known, open(VERSIONS_FILE, "w", encoding="utf-8"), indent=1)
    print("widget type", FQN, saved["id"]["id"], "version", saved.get("version"))


def patch_dashboard():
    d = _request("GET", f"/api/dashboard/{DASHBOARD_ID}").json()
    widgets = [w for w in d["configuration"]["widgets"].values() if w.get("typeFullFqn") == "tenant." + SOURCE_FQN]
    if not widgets:
        print("Na DEPLAST ni več", SOURCE_FQN, "– dashboarda ne spreminjam.")
        return
    backup = os.path.join(HERE, "backup", "dashboard_before_chart_deplast_v%s.json" % d.get("version"))
    json.dump(d, open(backup, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    for w in widgets:
        w["typeFullFqn"] = "tenant." + FQN
    saved = _request("POST", "/api/dashboard", json=d).json()
    print("zamenjanih widgetov:", len(widgets), "dashboard", saved["title"], "version", saved.get("version"), "kopija:", backup)


if __name__ == "__main__":
    deploy_type()
    patch_dashboard()
