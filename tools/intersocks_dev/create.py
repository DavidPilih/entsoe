"""Dashboard "intersocks dev": kopija dashboarda DEPLAST (12e559c0), ki kaže Intersocks (naprave 07-*).

Deplast widgeti berejo ključe P_SE_kW, P_HEE_kW, HEE_SOC, P_prag_kW, P_objekt_kW z ENE naprave.
Zato se ustvari virtualna naprava "Intersocks-dev" z izračunanim poljem (calculated field), ki iz agregatov
sestavi iste ključe:
  P_SE_kW     = 07-solarEdgeAgg  active_power_total[kW]   (sonce, vsota SolarEdge)
  P_HEE_kW    = 07-enerArkAgg    active_power_total[kW]   (+ praznjenje, − polnjenje)
  HEE_SOC     = 07-enerArkAgg    SOC[%]
  P_prag_kW   = 07-dlmsMeterP3   power_active_total[kW]   (omrežje: + odjem, − oddaja)
  P_objekt_kW = P_prag + P_SE + P_HEE
Vsi widgeti (tudi Režimi, Energy mode, Alarmiranje, ki pišejo atribute) kažejo na Intersocks-dev,
nič ne kaže na Weintek-Deplast. Obstoječi tipi widgetov in DEPLAST dashboard se samo berejo.

  python tools/intersocks_dev/create.py      # ZAPISI = False → samo pregled
"""
import copy, json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.dirname(HERE)); sys.path.insert(0, ROOT); import config_nopandas  # noqa: F401 – naloži .env
from thingsboard_send_data import _request

ZAPISI = True
SRC_DASH = "12e559c0-eee8-11f1-aa09-21dd16aeebab"          # DEPLAST – samo branje
DEPLAST_DEVICE = "c7829310-ddd2-11f1-8165-e3dbcd05613a"    # Weintek-Deplast – se zamenja
NEW_TITLE = "intersocks dev"
DEVICE_NAME = "Intersocks-dev"
DEFAULT_PROFILE = "518999d0-8f1a-11f1-b714-4132923502b2"
SUN = "a4164af0-d825-11f1-8165-e3dbcd05613a"               # 07-solarEdgeAgg
BATT = "a52f0df0-d825-11f1-8165-e3dbcd05613a"              # 07-enerArkAgg
GRID = "a5b04be0-d825-11f1-8165-e3dbcd05613a"              # 07-dlmsMeterP3
BACKUP = os.path.join(HERE, "backup")

SCRIPT = """var out = {};
if (sun != null) out.P_SE_kW = sun;
if (batt != null) out.P_HEE_kW = batt;
if (soc != null) out.HEE_SOC = soc;
if (grid != null) out.P_prag_kW = grid;
if (sun != null && batt != null && grid != null) out.P_objekt_kW = Math.round((grid + sun + batt) * 100) / 100;
return out;"""


def get(path, **params):
    return _request("GET", path, params=params or None).json()


def post(path, body):
    return _request("POST", path, json=body).json()


def arg(dev, key):
    return {"refEntityId": {"entityType": "DEVICE", "id": dev},
            "refEntityKey": {"key": key, "type": "TS_LATEST"}, "defaultValue": ""}


def find_device(name):
    for d in get("/api/tenant/devices", pageSize=100, page=0, textSearch=name)["data"]:
        if d["name"] == name:
            return d
    return None


def ensure_device():
    dev = find_device(DEVICE_NAME)
    if dev:
        print("naprava obstaja", dev["id"]["id"])
        return dev["id"]["id"]
    if not ZAPISI:
        return "NOVA-NAPRAVA"
    dev = post("/api/device", {"name": DEVICE_NAME, "type": "default", "label": "Intersocks (virtualna, dashboard intersocks dev)",
                               "deviceProfileId": {"entityType": "DEVICE_PROFILE", "id": DEFAULT_PROFILE}})
    print("ustvarjena naprava", dev["id"]["id"])
    return dev["id"]["id"]


def ensure_cf(dev_id):
    if not ZAPISI:
        return
    have = get(f"/api/DEVICE/{dev_id}/calculatedFields", pageSize=50, page=0)["data"]
    if any(c["name"] == "intersocks agregati" for c in have):
        print("izračunano polje obstaja")
        return
    cf = post("/api/calculatedField", {
        "entityId": {"entityType": "DEVICE", "id": dev_id},
        "type": "SCRIPT", "name": "intersocks agregati",
        "debugSettings": {"failuresEnabled": True, "allEnabled": False},
        "configuration": {
            "type": "SCRIPT",
            "arguments": {"sun": arg(SUN, "active_power_total[kW]"), "batt": arg(BATT, "active_power_total[kW]"),
                          "soc": arg(BATT, "SOC[%]"), "grid": arg(GRID, "power_active_total[kW]")},
            "expression": SCRIPT,
            "output": {"type": "TIME_SERIES", "strategy": {"type": "IMMEDIATE", "ttl": 0, "saveTimeSeries": True,
                                                           "saveLatest": True, "sendWsUpdate": True, "processCfs": True}},
        },
    })
    print("ustvarjeno izračunano polje", cf["id"]["id"])


def build_dashboard(dev_id):
    src = get(f"/api/dashboard/{SRC_DASH}")
    os.makedirs(BACKUP, exist_ok=True)
    with open(os.path.join(BACKUP, "dashboard_deplast_src_v%s.json" % src.get("version")), "w", encoding="utf-8") as f:
        json.dump(src, f, ensure_ascii=False, indent=1)
    s = json.dumps(src["configuration"], ensure_ascii=False)
    n = s.count(DEPLAST_DEVICE)
    s = s.replace(DEPLAST_DEVICE, dev_id).replace('"Weintek-Deplast"', json.dumps(DEVICE_NAME))
    cfg = json.loads(s)
    for st in cfg.get("states", {}).values():
        if st.get("name") == "DEPLAST":
            st["name"] = "INTERSOCKS"
    assert DEPLAST_DEVICE not in json.dumps(cfg)
    print("zamenjanih sklicev na Deplast:", n)
    return {"title": NEW_TITLE, "configuration": cfg}


def main():
    for d in get("/api/tenant/dashboards", pageSize=200, page=0)["data"]:
        if d["title"] == NEW_TITLE:
            print("dashboard že obstaja", d["id"]["id"]); return
    dev_id = ensure_device()
    ensure_cf(dev_id)
    body = build_dashboard(dev_id)
    if not ZAPISI:
        print("ZAPISI = False – nič ni zapisano"); return
    new = post("/api/dashboard", body)
    print("ustvarjen dashboard", new["id"]["id"], "https://app.iqfleks.si/dashboards/" + new["id"]["id"])


if __name__ == "__main__":
    main()
