"""Samo branje: poišče dashboarde z widgetom interactive_chart_prices* in izpiše, na katere naprave kažejo."""
import json, sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config  # naloži .env
from thingsboard_send_data import _request

WIDGET_TYPE_ID = "c10006c0-ade0-11f1-b7f5-15bc125d53d2"

wt = _request("GET", f"/api/widgetType/{WIDGET_TYPE_ID}").json()
print("Widget type:", wt.get("name"), wt.get("fqn"), "version", wt.get("version"))
page = _request("GET", "/api/tenant/dashboards", params={"pageSize": 200, "page": 0}).json()
for d in page["data"]:
    full = _request("GET", f"/api/dashboard/{d['id']['id']}").json()
    widgets = (full.get("configuration") or {}).get("widgets") or {}
    hits = []
    for wid, w in widgets.items():
        fqn = w.get("typeFullFqn") or w.get("bundleAlias", "") + "." + w.get("typeAlias", "")
        if "interactive_chart_prices" in str(fqn):
            ds = (w.get("config") or {}).get("datasources") or []
            keys = sorted({k.get("name") for s in ds for k in s.get("dataKeys", [])})
            aliases = [s.get("entityAliasId") for s in ds]
            hits.append((wid, fqn, aliases, keys))
    if hits:
        aliases = (full.get("configuration") or {}).get("entityAliases") or {}
        print(f"\nDASHBOARD {d['title']!r} id={d['id']['id']}")
        for wid, fqn, al, keys in hits:
            names = [json.dumps(aliases.get(a, {}).get("filter"), ensure_ascii=False)[:200] for a in al if a]
            print(f"  widget {wid} {fqn}\n    alias filter: {names}\n    keys: {keys}")
