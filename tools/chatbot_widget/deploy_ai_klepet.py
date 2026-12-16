"""Posodobi samo kodo tipa tenant.ai_klepet_marsi (AI klepet na MARSIGROUP - DEV) iz widgets/marsi/chatbot/.
David 2026-12-09: pogovor ostane ob menjavi zavihka (sessionStorage). Dashboarda ne spreminja.
Ustavi se, če je tip v TB medtem spremenil kdo drug (EXPECTED_VERSION). Kopija: backup/.

  python tools/chatbot_widget/deploy_ai_klepet.py
"""
import json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "tools", "porocila"))
import tbenv  # noqa: F401,E402
from thingsboard_send_data import _request  # noqa: E402

TYPE_ID = "9d095df0-f3ab-11f1-aa09-21dd16aeebab"
EXPECTED_VERSION = 10
SRC = os.path.join(ROOT, "widgets", "marsi", "chatbot")

wt = _request("GET", f"/api/widgetType/{TYPE_ID}").json()
assert wt["fqn"] == "ai_klepet_marsi"
if wt.get("version") != EXPECTED_VERSION:
    sys.exit("STOP: ai_klepet_marsi je v TB verzija %s (pričakovana %s)" % (wt.get("version"), EXPECTED_VERSION))
json.dump(wt, open(os.path.join(HERE, "backup", "wt_ai_klepet_marsi_v%s.json" % wt["version"]), "w", encoding="utf-8"),
          ensure_ascii=False, indent=1)
d = wt["descriptor"]
for f, k in (("controller.js", "controllerScript"), ("template.html", "templateHtml"), ("style.css", "templateCss")):
    d[k] = open(os.path.join(SRC, f), encoding="utf-8", newline="").read()
print("ai_klepet_marsi verzija", _request("POST", "/api/widgetType", json=wt).json().get("version"))
