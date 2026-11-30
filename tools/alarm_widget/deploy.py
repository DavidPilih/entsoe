"""Widget Alarmiranje (tenant.alarmiranje): naloži widgets/alarmiranje/controller.js v TB.
Uporablja se na MARSIGROUP, DEPLAST, scada23.10, scada23.10-COPY -> DEPLOY samo z Davidovim dovoljenjem.
Sprememba 2026-11-25: ob 403 na /api/v2/alarms (customer user z deljeno napravo) bere alarme po napravah.
Kopija pred spremembo: tools/alarm_widget/backup/wt_alarmiranje_v5.json.
"""
import os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(HERE)); import config_nopandas  # noqa: F401 – naloži .env (brez pandas)
from thingsboard_send_data import _request

WIDGET_TYPE_ID = "428fb1e0-cdee-11f1-95da-21a288838072"
EXPECTED_VERSION = 5     # verzija, iz katere je narejena lokalna koda; če je v TB drugačna, ne prepiši
DEPLOY = False

if __name__ == "__main__":
    wt = _request("GET", f"/api/widgetType/{WIDGET_TYPE_ID}").json()
    assert wt["fqn"] == "alarmiranje"
    if wt.get("version") != EXPECTED_VERSION:
        raise SystemExit(f"V TB je verzija {wt.get('version')}, pričakovana {EXPECTED_VERSION} – najprej preveri razliko.")
    if DEPLOY:
        wt["descriptor"]["controllerScript"] = open(os.path.join(ROOT, "widgets", "alarmiranje", "controller.js"),
                                                    encoding="utf-8", newline="").read()
        saved = _request("POST", "/api/widgetType", json=wt).json()
        print("alarmiranje naložen, version", saved.get("version"))
    else:
        print("DEPLOY = False – nič naloženo")
