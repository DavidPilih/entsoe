"""Samo branje: shrani widget type interactive_chart_prices3_copy in oba COPY dashboarda v tools/tb_backup/."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config  # naloži .env
from thingsboard_send_data import _request

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tb_backup")
os.makedirs(OUT, exist_ok=True)
def find_widget_type(fqn):
    seen, page_no = [], 0
    while True:
        page = _request("GET", "/api/widgetTypes", params={"pageSize": 200, "page": page_no,
                                                         "tenantOnly": "true"}).json()
        for item in page.get("data", []):
            seen.append(item.get("fqn"))
            if item.get("fqn") == fqn:
                return _request("GET", f"/api/widgetType/{item['id']['id']}").json()
        if not page.get("hasNext"):
            break
        page_no += 1
    raise SystemExit(f"Widget type {fqn} ni najden. Tenant fqn: {seen}")

wt = find_widget_type("interactive_chart_prices3_copy")
json.dump(wt, open(os.path.join(OUT, "widget_type_copy.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
open(os.path.join(OUT, "widget_copy_controller.js"), "w", encoding="utf-8", newline="").write(
    wt["descriptor"]["controllerScript"])
print("widget type:", wt["id"]["id"], wt.get("name"), "version", wt.get("version"))
for did in ("f8054ed0-d29a-11f1-95da-21a288838072", "20afd400-cec1-11f1-95da-21a288838072"):
    d = _request("GET", f"/api/dashboard/{did}").json()
    json.dump(d, open(os.path.join(OUT, f"dashboard_{did}.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("dashboard", d["title"], "version", d.get("version"))
