"""Enkratno (2026-11-25): na MARSIGROUP doda stanje "hisa" = kopija stanja default (Domov), le da je namesto
html fronta widget hisa_iso_marsi (izometrična hiša, predlog B), in gumb "Hiša" v navigaciji vseh stanj
(računalnik: za obstoječimi gumbi; telefon: 3 + 2 gumba). Kopija dashboarda pred spremembo v backup/.
"""
import copy, json, os, sys, uuid
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, os.path.dirname(HERE)); import config_nopandas  # noqa: F401
from thingsboard_send_data import _request

DASHBOARD_ID = "f8054ed0-d29a-11f1-95da-21a288838072"
MARSI_DEVICE_ID = "01f564f0-cd16-11f1-95da-21a288838072"
NEW_STATE, NEW_LABEL = "hisa", "Hiša"
NAV_ORDER = ["Domov", NEW_LABEL, "Cene elektrike", "Alarmiranje", "Režimi"]
HOUSE_KEYS = ["P_SE_kW", "P_objekt_kW", "P_HEE_kW", "P_prag_kW", "HEE_SOC"]

d = _request("GET", f"/api/dashboard/{DASHBOARD_ID}").json()
backup = os.path.join(HERE, "backup", "dashboard_before_hisa_v%s.json" % d["version"])
json.dump(d, open(backup, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
c = d["configuration"]
if NEW_STATE in c["states"]:
    raise SystemExit("stanje že obstaja")


def nav_label(w):
    return ((w["config"].get("settings") or {}).get("appearance") or {}).get("label")


# 1) novo stanje: kopija default z novimi id-ji widgetov
src = c["states"]["default"]
state = copy.deepcopy(src)
state["name"], state["root"] = "HIŠA", False
idmap = {}
for wid in src["layouts"]["main"]["widgets"]:
    new_id = str(uuid.uuid4())
    w = copy.deepcopy(c["widgets"][wid])
    w["id"] = new_id
    for act in (w["config"].get("actions") or {}).get("click", []):
        act["id"] = str(uuid.uuid4())
    if w["typeFullFqn"] == "tenant.html_front_marsi":
        w["typeFullFqn"] = "tenant.hisa_iso_marsi"
        w["config"]["title"] = "Izometrična hiša"
        w["config"]["datasources"] = [{"type": "device", "deviceId": MARSI_DEVICE_ID, "name": "Marsigroup",
                                       "dataKeys": [{"name": k, "type": "timeseries", "label": k, "color": "#2196f3",
                                                     "settings": {}} for k in HOUSE_KEYS]}]
    c["widgets"][new_id] = w
    idmap[wid] = new_id
lay = state["layouts"]["main"]
lay["widgets"] = {idmap[k]: v for k, v in lay["widgets"].items()}
lay["breakpoints"]["xs"]["widgets"] = {idmap[k]: v for k, v in lay["breakpoints"]["xs"]["widgets"].items() if k in idmap}
c["states"][NEW_STATE] = state

# 2) gumb "Hiša" v vsakem stanju (kopija gumba "Domov" tega stanja) + postavitev navigacije
for sid, st in c["states"].items():
    lay = st["layouts"]["main"]
    navs = {nav_label(c["widgets"][w]): w for w in lay["widgets"] if c["widgets"][w]["typeFullFqn"] == "system.action_button"}
    if NEW_LABEL not in navs:
        b = copy.deepcopy(c["widgets"][navs["Domov"]])
        b["id"] = str(uuid.uuid4())
        b["config"]["settings"]["appearance"]["label"] = NEW_LABEL
        act = b["config"]["actions"]["click"][0]
        act["id"] = str(uuid.uuid4())
        act["targetDashboardStateId"] = NEW_STATE
        c["widgets"][b["id"]] = b
        navs[NEW_LABEL] = b["id"]
    # računalnik: gumbi v vrsti 0 po 3 stolpce v vrstnem redu NAV_ORDER
    for i, label in enumerate(NAV_ORDER):
        lay["widgets"][navs[label]] = {"sizeX": 3, "sizeY": 1, "row": 0, "col": i * 3, "resizable": True, "mobileOrder": i}
    # telefon: 3 gumbi v prvi vrsti (po 8 stolpcev), 2 v drugi (po 12)
    xs = lay["breakpoints"]["xs"]["widgets"]
    for i, label in enumerate(NAV_ORDER):
        xs[navs[label]] = ({"col": i * 8, "row": 0, "sizeX": 8, "sizeY": 3} if i < 3
                           else {"col": (i - 3) * 12, "row": 3, "sizeX": 12, "sizeY": 3})

saved = _request("POST", "/api/dashboard", json=d).json()
print("dashboard", saved["title"], "version", saved["version"], "kopija:", backup)
