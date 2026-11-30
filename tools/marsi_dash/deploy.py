"""Marsigroup dashboard (scada28.10-COPY): nova widget tipa energy_mode_marsi (zaklenjen na manual) in
cene_elektrike_marsi (fiksna tarifa VT/MT). Izvor: widgets/marsi/<ime>/. Originala energy_mode_copy in
cene_elektrike_copy (uporabljena tudi na scada23.10-COPY) se NE spreminjata.
Na dashboardu se zamenja samo tip teh dveh widgetov; vse ostalo ostane. Kopija pred spremembo v backup/.
"""
import json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(HERE)); import config_nopandas  # noqa: F401 – naloži .env (brez pandas, če je blokiran)
from thingsboard_send_data import _request

DASHBOARD_ID = "f8054ed0-d29a-11f1-95da-21a288838072"   # scada28.10-COPY (Marsigroup)
# nov fqn -> (mapa v widgets/marsi, ime, izvorni widget tip, fqn na dashboardu, ki ga zamenja)
NEW_TYPES = {
    "energy_mode_marsi": ("energy_mode", "Energy mode (Marsi, zaklenjeno)", "b17c3d80-cee8-11f1-95da-21a288838072",
                          "tenant.energy_mode_copy"),
    "cene_elektrike_marsi": ("cene_elektrike", "Cene elektrike (Marsi, fiksna tarifa)", "f9c28980-cf08-11f1-95da-21a288838072",
                             "tenant.cene_elektrike_copy"),
    # 2026-11-05: graf brez vrstice "Izmerjeni rezultat / Napoved", html front s ključi Marsigroup (brez avta)
    "interactive_chart_prices_marsi": ("interactive_chart", "interactive chart prices (Marsi)",
                                       "b13aa0a0-cee8-11f1-95da-21a288838072", "tenant.interactive_chart_prices3_copy"),
    "html_front_marsi": ("html_front", "html front (Marsi)", "b16c37f0-cee8-11f1-95da-21a288838072",
                         "tenant.html_front_copy"),
    # 2026-11-25: alarmi za customer userja (deljena naprava) – ob 403 bere alarme po napravi
    "alarmiranje_marsi": ("alarmiranje", "Alarmiranje (Marsi)", "428fb1e0-cdee-11f1-95da-21a288838072",
                          "tenant.alarmiranje"),
    # 2026-11-25: Shrani deluje tudi, ko atribut device_energy_protocol še ne obstaja; napake na zaslonu
    "rezimi_2_marsi": ("rezimi", "rezimi 2 (Marsi)", "b15a0f80-cee8-11f1-95da-21a288838072",
                       "tenant.rezimi_2_copy"),
    # 2026-11-25: izometrična hiša (predlog B) za zavihek "Hiša" (osnova descriptorja = html_front_copy)
    "hisa_iso_marsi": ("hisa_iso", "Izometrična hiša (Marsi)", "b16c37f0-cee8-11f1-95da-21a288838072",
                       "tenant.__ni_zamenjave__"),
    # 2026-11-25: kartica Baterija (kot v domzale_kpi_cards), osnova descriptorja = html_front_copy
    "baterija_kartica_marsi": ("baterija", "Baterija – kartica (Marsi)", "b16c37f0-cee8-11f1-95da-21a288838072",
                               "tenant.__ni_zamenjave__"),
    # 2026-11-25: napolnjenost baterije čez dan (stolpci po 30 min), časovni widget
    "baterija_soc_marsi": ("baterija_soc", "Baterija – napolnjenost čez dan (Marsi)", "b16c37f0-cee8-11f1-95da-21a288838072",
                           "tenant.__ni_zamenjave__"),
}
# tip widgeta, kadar ni "latest" (izvorni descriptor je od html_front_copy)
WIDGET_KIND = {"baterija_soc_marsi": "timeseries"}
MARSI_DEVICE_ID = "01f564f0-cd16-11f1-95da-21a288838072"
HTML_FRONT_KEYS = ["P_HEE_kW", "P_SE_kW", "P_prag_kW", "P_objekt_kW"]
PATCH_DASHBOARD = False  # zamenjave na dashboardu so narejene (zadnja: rezimi 2026-11-25)


def read(folder, name):
    """Vsebina datoteke ali None, če je ni (potem ostane vrednost iz izvornega widget tipa)."""
    path = os.path.join(ROOT, "widgets", "marsi", folder, name)
    return open(path, encoding="utf-8").read() if os.path.exists(path) else None


def find_widget_type(fqn):
    page = _request("GET", "/api/widgetTypes", params={"pageSize": 500, "page": 0, "tenantOnly": "true"}).json()
    for item in page["data"]:
        if item.get("fqn") == fqn:
            return _request("GET", f"/api/widgetType/{item['id']['id']}").json()
    return None


# Naloži samo te tipe (prazno = vse). Tip, ki ga je nekdo medtem spremenil v TB (verzija ni enaka zadnji, ki
# smo jo naložili mi), se NE prepiše – najprej ročno preveri razliko (kopija gre v backup/).
ONLY = []
VERSIONS_FILE = os.path.join(HERE, "deployed_versions.json")


def deploy_types():
    try:
        known = json.load(open(VERSIONS_FILE, encoding="utf-8"))
    except FileNotFoundError:
        known = {}
    for fqn, (folder, name, source_id, _) in NEW_TYPES.items():
        if ONLY and fqn not in ONLY:
            continue
        wt = find_widget_type(fqn)
        if wt is None:
            src = _request("GET", f"/api/widgetType/{source_id}").json()
            wt = {"fqn": fqn, "deprecated": False, "scada": False, "descriptor": src["descriptor"]}
        elif fqn in known and wt.get("version") != known[fqn]:
            path = os.path.join(HERE, "backup", "wt_%s_v%s.json" % (fqn, wt.get("version")))
            json.dump(wt, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            print("PRESKOČENO", fqn, ": v TB je verzija", wt.get("version"), "namesto", known[fqn], "– kopija", path)
            continue
        wt["name"] = name
        if fqn in WIDGET_KIND:
            wt["descriptor"]["type"] = WIDGET_KIND[fqn]
        for key, name_ in (("templateHtml", "template.html"), ("templateCss", "style.css"), ("controllerScript", "controller.js")):
            text = read(folder, name_)
            if text is not None:
                wt["descriptor"][key] = text
        saved = _request("POST", "/api/widgetType", json=wt).json()
        known[fqn] = saved.get("version")
        print("widget type", fqn, saved["id"]["id"], "version", saved.get("version"))
    json.dump(known, open(VERSIONS_FILE, "w", encoding="utf-8"), indent=1)


def patch_dashboard():
    d = _request("GET", f"/api/dashboard/{DASHBOARD_ID}").json()
    backup = os.path.join(HERE, "backup", "dashboard_before_patch_v%s.json" % d.get("version"))
    json.dump(d, open(backup, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    swap = {old: "tenant." + fqn for fqn, (_, _, _, old) in NEW_TYPES.items()}
    n = 0
    for w in d["configuration"]["widgets"].values():
        if w.get("typeFullFqn") in swap:
            w["typeFullFqn"] = swap[w["typeFullFqn"]]
            n += 1
        if w.get("typeFullFqn") == "tenant.html_front_marsi":
            # namesto aliasa AggDevice (simulator) neposredno naprava Marsigroup
            w["config"]["datasources"] = [{"type": "device", "name": "Marsigroup", "deviceId": MARSI_DEVICE_ID,
                                           "dataKeys": [{"name": k, "type": "timeseries", "label": k, "color": "#2196f3",
                                                         "settings": {}} for k in HTML_FRONT_KEYS]}]
    saved = _request("POST", "/api/dashboard", json=d).json()
    print("zamenjanih widgetov:", n, "dashboard", saved["title"], "version", saved.get("version"), "kopija:", backup)


if __name__ == "__main__":
    deploy_types()
    if PATCH_DASHBOARD:
        patch_dashboard()
