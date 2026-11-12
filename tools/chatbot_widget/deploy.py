"""AI widget (chatbot2): zgradi kodo (style.css vstavi v controller kot CSS portala) in jo po želji naloži v TB.
Izvor: widgets/chatbot2/{template.html, style.css, controller.js}. Zgrajeno: widgets/chatbot2/build/.
chatbot2 se uporablja na več dashboardih (tudi scada2) -> DEPLOY samo z Davidovim dovoljenjem.
Kopija pred spremembo: tools/chatbot_widget/backup/wt_chatbot2_v22.json.
"""
import json, os, re, sys
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)

SRC = os.path.join(ROOT, "widgets", "chatbot2")
WIDGET_TYPE_ID = "28824dc0-a9e1-11f1-b7f5-15bc125d53d2"
DEPLOY = False   # True -> naloži v TB (vsi dashboardi s chatbot2)


def read(name):
    return open(os.path.join(SRC, name), encoding="utf-8", newline="").read()


def prefix_rules(css, root):
    """Vsakemu selektorju doda predpono root (tudi znotraj @media); @keyframes ostane nespremenjen."""
    out, i = [], 0
    while i < len(css):
        brace = css.find("{", i)
        if brace < 0:
            out.append(css[i:])
            break
        head = css[i:brace]
        depth, j = 1, brace + 1
        while depth:
            depth += {"{": 1, "}": -1}.get(css[j], 0)
            j += 1
        body = css[brace + 1:j - 1]
        selector = re.sub(r"/\*.*?\*/", "", head, flags=re.S).strip()
        if selector.startswith("@media"):
            out.append(head + "{" + prefix_rules(body, root) + "}")
        elif selector.startswith("@"):
            out.append(head + "{" + body + "}")
        else:
            sel = ", ".join(root + " " + s.strip() for s in selector.split(","))
            out.append("\n" + sel + " {" + body + "}")
        i = j
    return "".join(out)


def build():
    css = re.sub(r"/\*.*?\*/", "", read("style.css"), flags=re.S)
    portal_css = prefix_rules(css, "__ROOT__")
    controller = read("controller.js")
    marker = "'/*__PORTAL_CSS__*/'"
    assert controller.count(marker) == 1
    controller = controller.replace(marker, json.dumps(portal_css, ensure_ascii=False))
    os.makedirs(os.path.join(SRC, "build"), exist_ok=True)
    open(os.path.join(SRC, "build", "controller.js"), "w", encoding="utf-8", newline="").write(controller)
    return controller


if __name__ == "__main__":
    controller = build()
    print("zgrajeno: widgets/chatbot2/build/controller.js")
    if DEPLOY:
        import config  # naloži .env
        from thingsboard_send_data import _request
        wt = _request("GET", f"/api/widgetType/{WIDGET_TYPE_ID}").json()
        assert wt["fqn"] == "chatbot2"
        wt["descriptor"]["templateHtml"] = read("template.html")
        wt["descriptor"]["templateCss"] = read("style.css")
        wt["descriptor"]["controllerScript"] = controller
        saved = _request("POST", "/api/widgetType", json=wt).json()
        print("chatbot2 naložen, version", saved.get("version"))
