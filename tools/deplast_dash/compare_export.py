"""Deplast – oddaja: plan proti dejanskemu po urah (samo branje).
Plan: (1) zadnji posnetek iz snapshots/, narejen pred začetkom dneva (= plan dan prej), in
      (2) "zadnji plan" iz TB (zadnji izračun pred vsakim intervalom).
Dejansko: P_prag_kW (+ odjem, − oddaja), P_HEE_kW (+ praznjenje), HEE_SOC, P_objekt_kW (neto poraba, sonce ni merjeno).
Napaka omrežja = napaka neto porabe + napaka baterije:
  plan:   omrežje = (poraba − sonce) + baterija(+ polnjenje)
  dej.:   P_prag  =  P_objekt        + (−P_HEE)
"""
import glob, json, os
from deplast_db import connect, slots, day_ms, Q, DAY

DAYS = ["2026-11-28"]
SNAP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "snapshots")
PLAN = ["forecast_grid[kW]", "forecast_battery[kW]", "forecast_consumption[kW]", "forecast_solar[kW]", "forecasted_soc[%]"]
REAL = ["P_prag_kW", "P_HEE_kW", "HEE_SOC", "P_objekt_kW"]


def day_ahead_snapshot(d0):
    best = None
    for path in sorted(glob.glob(os.path.join(SNAP_DIR, "*.json"))):
        snap = json.load(open(path))
        grid = snap["data"].get("forecast_grid[kW]", {})
        if snap["taken"] < d0 and sum(1 for s in grid if d0 <= int(s) < d0 + DAY) >= 90:
            best = (os.path.basename(path), {k: {int(s): v for s, v in m.items()} for k, m in snap["data"].items()})
    return best


def hour_rows(plan, real, d0):
    """[(ura, {vrednosti v kWh / kW})] za ure z oddajo ali polnjenjem/praznjenjem."""
    rows = []
    g = lambda m, k, s: m.get(k, {}).get(s)
    for h in range(24):
        r = dict(pe=0., re=0., pi=0., ri=0., pk=0., rk=0., net_err=0., bat_err=0., n=0)
        for q in range(4):
            s = d0 + (h * 4 + q) * Q
            pg, rg = g(plan, "forecast_grid[kW]", s), g(real, "P_prag_kW", s)
            pb, rb = g(plan, "forecast_battery[kW]", s), g(real, "P_HEE_kW", s)
            pc, ps, ro = g(plan, "forecast_consumption[kW]", s), g(plan, "forecast_solar[kW]", s) or 0., g(real, "P_objekt_kW", s)
            if pg is not None:
                r["pe"] += max(-pg, 0) / 4; r["pi"] += max(pg, 0) / 4; r["pk"] = min(r["pk"], pg)
            if rg is not None:
                r["re"] += max(-rg, 0) / 4; r["ri"] += max(rg, 0) / 4; r["rk"] = min(r["rk"], rg)
            if None not in (pb, rb, pc, ro):
                r["net_err"] += (ro - (pc - ps)) / 4      # + = dejanska neto poraba večja od plana
                r["bat_err"] += (-rb - pb) / 4            # + = baterija dejansko bolj polnila / manj praznila
                r["n"] += 1
        r["soc_p"] = g(plan, "forecasted_soc[%]", d0 + (h + 1) * 4 * Q)
        r["soc_r"] = g(real, "HEE_SOC", d0 + (h * 4 + 3) * Q)
        rows.append((h, r))
    return rows


def show(title, rows):
    print(title)
    print(" ura  oddaja plan/dej [kWh]  odjem plan/dej  vrh oddaje plan/dej [kW]  napaka: neto poraba / baterija [kWh]  SOC plan/dej")
    tot = dict(pe=0., re=0., pi=0., ri=0., net_err=0., bat_err=0.)
    for h, r in rows:
        for k in tot: tot[k] += r[k]
        if r["pe"] > 0.5 or r["re"] > 0.5:
            print(" %02d   %6.0f / %-6.0f      %5.0f / %-5.0f   %6.0f / %-6.0f            %+6.0f / %+6.0f                    %s / %s" % (
                h, r["pe"], r["re"], r["pi"], r["ri"], r["pk"], r["rk"], r["net_err"], r["bat_err"],
                "–" if r["soc_p"] is None else "%.0f" % r["soc_p"], "–" if r["soc_r"] is None else "%.0f" % r["soc_r"]))
    dev = (tot["re"] - tot["pe"]) / tot["pe"] * 100 if tot["pe"] > 1 else float("nan")
    print(" DAN  oddaja %.0f / %.0f kWh (odstopanje %+.0f %%), odjem %.0f / %.0f kWh, napaka neto porabe %+.0f kWh, baterije %+.0f kWh" % (
        tot["pe"], tot["re"], dev, tot["pi"], tot["ri"], tot["net_err"], tot["bat_err"]))


if __name__ == "__main__":
    conn = connect()
    try:
        with conn.cursor() as cur:
            for day in DAYS:
                d0 = day_ms(day)
                real = slots(cur, REAL, d0, d0 + DAY)
                print("\n===== %s =====" % day)
                snap = day_ahead_snapshot(d0)
                if snap:
                    show("-- plan dan prej (posnetek %s)" % snap[0], hour_rows(snap[1], real, d0))
                else:
                    print("-- ni posnetka plana dan prej (snapshot_forecast.py pred začetkom dneva)")
                show("-- zadnji plan pred intervalom (TB)", hour_rows(slots(cur, PLAN, d0, d0 + DAY + Q), real, d0))
    finally:
        conn.close()
