"""Samo branje: varnostna kopija dashboarda Domžale + widget html_front_copy v tools/domzale/backup/."""
import json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
import config  # naloži .env
from thingsboard_send_data import _request

DASHBOARD_ID = "e4cf9d30-d82f-11f1-8165-e3dbcd05613a"
OUT = os.path.join(HERE, "backup")
os.makedirs(OUT, exist_ok=True)

d = _request("GET", f"/api/dashboard/{DASHBOARD_ID}").json()
json.dump(d, open(os.path.join(OUT, "dashboard_domzale.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("dashboard", d["title"], "version", d.get("version"))

page = _request("GET", "/api/widgetTypes", params={"pageSize": 500, "page": 0, "tenantOnly": "true"}).json()
for item in page["data"]:
    print("tenant widget:", item.get("fqn"), item["id"]["id"])
    if item.get("fqn") == "html_front_copy":
        wt = _request("GET", f"/api/widgetType/{item['id']['id']}").json()
        json.dump(wt, open(os.path.join(OUT, "wt_html_front_copy.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        for k in ("templateHtml", "templateCss", "controllerScript"):
            open(os.path.join(OUT, "html_front_copy." + k + ".txt"), "w", encoding="utf-8", newline="").write(wt["descriptor"].get(k) or "")
