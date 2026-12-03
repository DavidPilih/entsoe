"""soc_plan_alarm.py – plan SOC za cel dan (plan.json) in e-pošta, ko dejanski SOC odstopa od plana.

Samo bere (baza) in pošilja e-pošto; krmilnikom nič ne pošilja.
1) Ob prvem zagonu dneva (oz. ko za napravo še ni plana) zapiše cache/soc_plan/plan_YYYY-MM-DD.json:
   {naprava: {"HH:MM": SOC [%], ...}} iz forecasted_soc[%] (urnik), po 15-min intervalih za cel dan.
   Plan se čez dan NE spreminja (to je posnetek urnika ob prvem zagonu dneva, najbolje takoj po polnoči).
2) Vsakih CHECK_SECONDS primerja zadnji izmerjeni SOC s planom za trenutni interval. Če je razlika večja od
   THRESHOLD_PP odstotnih točk, pošlje e-pošto; dokler odstopanje traja, jo ponovi vsakih REPEAT_MIN minut.
   Ko se vrne v mejo, pošlje »spet OK«.

E-pošta (Gmail, SMTP): v .env nastavi GMAIL_USER, GMAIL_APP_PASSWORD (Googlovo »geslo za aplikacije«, ne
običajno geslo) in ALERT_EMAIL_TO (lahko več naslovov, ločenih z vejico). Brez njih skripta le izpisuje.
Zagon (iz mape Weintek): py .\\soc_plan_alarm.py   (v kontejnerju ga zažene run_marsi.py)
"""
import json
import os
import smtplib
import time
from email.message import EmailMessage
from pathlib import Path

import pandas as pd

from config import db_connect, db_device_name, device_settings, measure_device_name

DEVICES = ["Deplast", "Marsigroup"]
THRESHOLD_PP = 10.          # odstotne točke
CHECK_SECONDS = 5 * 60
REPEAT_MIN = 60
MAX_AGE_MIN = 10            # starejši SOC se ne primerja
PLAN_KEY = "forecasted_soc[%]"
PLAN_DIR = Path(__file__).with_name("cache") / "soc_plan"
TZ = "Europe/Ljubljana"


# ---------------------------------------------------------------- čiste funkcije (testi: test_soc_plan_alarm.py)

def plan_value(plan, now):
    """SOC iz plana za 15-min interval, v katerem je now (lokalni čas); None, če ga ni."""
    return plan.get(now.floor("15min").strftime("%H:%M"))


def evaluate(actual, planned, threshold=THRESHOLD_PP):
    """(odstopa?, razlika v odstotnih točkah); pri manjkajočih podatkih (False, None)."""
    if actual is None or planned is None:
        return False, None
    diff = actual - planned
    return abs(diff) > threshold, diff


def next_action(active, last_sent_min, deviates, now_min, repeat_min=REPEAT_MIN):
    """Kaj poslati: "alarm" (novo ali ponovitev), "ok" (konec odstopanja) ali None."""
    if deviates:
        if not active or last_sent_min is None or now_min - last_sent_min >= repeat_min:
            return "alarm"
        return None
    return "ok" if active else None


# ---------------------------------------------------------------- baza in e-pošta

def build_plan(device, day):
    """{"HH:MM": SOC} za cel dan iz forecasted_soc[%] (zadnja zapisana vrednost za vsak interval)."""
    start = pd.Timestamp(day, tz=TZ)
    end = start + pd.Timedelta(days=1)
    conn = db_connect(readonly=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                'SELECT t.ts, coalesce(t.dbl_v, t.long_v) FROM ts_kv t JOIN key_dictionary kd ON kd.key_id = t."key" '
                'JOIN device d ON d.id = t.entity_id WHERE d.name = %s AND kd.key = %s AND t.ts >= %s AND t.ts < %s',
                (db_device_name(device), PLAN_KEY, int(start.timestamp() * 1000), int(end.timestamp() * 1000)))
            rows = cur.fetchall()
    finally:
        conn.close()
    plan = {}
    for ts, value in sorted(rows):
        if value is not None:
            plan[pd.Timestamp(ts, unit="ms", tz="UTC").tz_convert(TZ).floor("15min").strftime("%H:%M")] = round(float(value), 1)
    return plan


def load_or_create_plan(day):
    """Plan za dan iz datoteke; manjkajoče naprave doda (posnetek urnika ob prvem branju) in datoteko shrani."""
    path = PLAN_DIR / f"plan_{day:%Y-%m-%d}.json"
    plans = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    changed = False
    for device in DEVICES:
        if not plans.get(device):
            plans[device] = build_plan(device, day)
            changed = True
            print(f"Plan SOC {device} {day:%d.%m.}: {len(plans[device])} intervalov.", flush=True)
    if changed:
        PLAN_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(plans, ensure_ascii=False, indent=1), encoding="utf-8")
    return plans


def read_soc(device):
    """(SOC [%], čas) zadnje meritve; (None, None), če je ni."""
    key = (device_settings(device).get("keys") or {}).get("soc", "HEE_SOC")
    conn = db_connect(readonly=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                'SELECT l.ts, coalesce(l.dbl_v, l.long_v) FROM ts_kv_latest l JOIN key_dictionary kd ON kd.key_id = l."key" '
                'JOIN device d ON d.id = l.entity_id WHERE d.name = %s AND kd.key = %s',
                (measure_device_name(device), key))
            row = cur.fetchone()
    finally:
        conn.close()
    if row is None or row[1] is None:
        return None, None
    return float(row[1]), pd.Timestamp(row[0], unit="ms", tz="UTC").tz_convert(TZ)


def send_email(subject, body):
    user, password, to = os.getenv("GMAIL_USER"), os.getenv("GMAIL_APP_PASSWORD"), os.getenv("ALERT_EMAIL_TO")
    print(f"[e-pošta] {subject}", flush=True)
    if not (user and password and to):
        print("[e-pošta] GMAIL_USER / GMAIL_APP_PASSWORD / ALERT_EMAIL_TO niso nastavljeni v .env; ne pošiljam.", flush=True)
        return False
    message = EmailMessage()
    message["Subject"], message["From"], message["To"] = subject, user, to
    message.set_content(body)
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as smtp:
            smtp.login(user, password)
            smtp.send_message(message)
        return True
    except Exception as exc:
        print(f"NAPAKA [e-pošta] {type(exc).__name__}: {exc}", flush=True)
        return False


def check_once(state):
    now = pd.Timestamp.now(tz=TZ)
    plans = load_or_create_plan(now.normalize().tz_localize(None))
    now_min = now.timestamp() / 60
    for device in DEVICES:
        soc, measured_at = read_soc(device)
        if measured_at is not None and now - measured_at > pd.Timedelta(minutes=MAX_AGE_MIN):
            soc = None
        planned = plan_value(plans.get(device, {}), now)
        deviates, diff = evaluate(soc, planned)
        info = state.setdefault(device, {"active": False, "last": None})
        action = next_action(info["active"], info["last"], deviates, now_min)
        if action == "alarm":
            text = (f"{device}: dejanski SOC {soc:.0f} %, plan {planned:.0f} % ({diff:+.0f} odstotnih točk) "
                    f"ob {now:%H:%M}. Meja je {THRESHOLD_PP:.0f} točk.")
            if send_email(f"{device}: SOC odstopa od plana ({diff:+.0f} točk)", text):
                info["last"] = now_min
            info["active"] = True
        elif action == "ok":
            send_email(f"{device}: SOC spet v mejah plana",
                       f"{device}: SOC {soc if soc is None else round(soc)} %, plan {planned} % ob {now:%H:%M}.")
            info.update(active=False, last=None)
        print(f"{now:%H:%M} {device}: SOC {soc}, plan {planned}, razlika {diff}", flush=True)


def main():
    state = {}
    while True:
        try:
            check_once(state)
        except Exception as exc:
            print(f"NAPAKA: {type(exc).__name__}: {exc}", flush=True)
        time.sleep(CHECK_SECONDS)


if __name__ == "__main__":
    main()
