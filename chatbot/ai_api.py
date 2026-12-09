import json
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg2
import requests
from dotenv import load_dotenv

# Ključ je v .env (mapa Weintek), nikoli v kodi. V Dockerju pride prek env_file.
load_dotenv(Path(__file__).resolve().parent.parent / ".env")

API_URL = "https://api.anthropic.com/v1/messages"
MODEL = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5")
MAX_TOKENS = 1024
MAX_TOOL_ROUNDS = 10
MAX_ROWS = 300
TZ = ZoneInfo("Europe/Ljubljana")

DB_CONFIG = {
    "host": os.getenv("DB_HOST", "10.188.20.3"),
    "port": int(os.getenv("DB_PORT", "5432")),
    "dbname": "thingsboard",
    "user": os.getenv("USER_DB"),
    "password": os.getenv("PASSWORD_DB"),
}

SYSTEM_PROMPT = """Si AI pomočnik iQFleks v ThingsBoardu za upravljanje baterijskih hranilnikov (BHEE) in porabe energije.
Odgovarjaj v slovenščini in KRATKO: največ 2–4 stavki ali nekaj alinej, brez uvodov in ponavljanja vprašanja. Številke zaokroži in dodaj enote.
Piši navadno besedilo brez markdowna (brez **, # ali tabel), ker ga okno klepeta ne oblikuje.
Časovni pas je Europe/Ljubljana. Trenutni čas: {now}.

Dobiš metapodatke naprave (atributi in zadnja telemetrija). Za zgodovino (npr. zadnji teden) uporabi orodji:
- telemetrija: povprečja/min/max izbranih ključev naprave po intervalih (privzeto zadnjih 7 dni, 60 min).
- sql: poljubna SELECT poizvedba v PostgreSQL bazo ThingsBoard (samo branje, največ {max_rows} vrstic).

Baza ThingsBoard (PostgreSQL):
- device(id uuid, name, type, ...) – naprave; tudi asset(id, name).
- ts_kv(entity_id uuid, key int, ts bigint [ms od epoch], bool_v, str_v, long_v, dbl_v, json_v) – zgodovina telemetrije. ZELO velika tabela: vedno filtriraj po entity_id, key in ts.
- {dict_table}(key varchar, key_id int) – slovar imen ključev (ts_kv.key = {dict_table}.key_id).
- ts_kv_latest(entity_id, key, ts, ...vrednosti) – zadnje vrednosti.
- attribute_kv(entity_id, attribute_key, ...vrednosti) – atributi.
- device_energy_schedule(device_id, "timestamp" bigint ms, protocol, manual, ...) – urnik po 15-min intervalih (manual = ročni setpoint).
Za pretvorbo časa: to_timestamp(ts/1000) AT TIME ZONE 'Europe/Ljubljana'.

KAKO DELUJE MARSIGROUP (to so fiksna pravila; na vprašanja "kdaj bo polnila/praznila" odgovori NEPOSREDNO po njih, z dnevom in uro, brez ugibanja in brez razlage, da urnik ni vnesen):
- Baterija (HEE ~200 kW) borze ne gleda. Tarifa: VT 140 EUR/MWh med delavniki 6:00–22:00, sicer MT 80 EUR/MWh (noči, vikendi, prazniki ves dan MT).
- Polnjenje: ponoči ob začetku MT, od 22:00 do 5:00, do polne. Odjem na pragu med polnjenjem največ ~185 kW. Če po 5:00 še ni polna, polni s polno dovoljeno močjo do 6:00.
- Ne polni v noči s petka na soboto, s sobote na nedeljo in v noči pred praznikom. Za ponedeljek polni v nedeljo zvečer od 22:00.
- Praznjenje: samo delavniki od 6:00 do 15:15, z "ravnim odjemom" (enakomerno zniža odjem iz omrežja), nikoli ne oddaja v omrežje. Ob 15:15 je SOC ~5 % in tam ostane do večera – to je PRIČAKOVANO, ni napaka.
- Vikendi in prazniki: čez dan miruje (ne polni, ne prazni).
- Čez dan ne polni iz omrežja.
- Namen: znižati konice odjema dopoldne (kazen za konico velja 6:00–14:00) in prenesti porabo v MT.
- Ročni urnik (device_energy_schedule.manual, setpoint na pragu v kW, 186 = mirovanje) povozi avtomatiko, če je vnesen.

ROČNI URNIK PREK KLEPETA (orodje rocni_urnik):
- Ko uporabnik pove, da bo v nekem času dodatna poraba (npr. "jutri od 8 do 16 vklopim novo napravo 50 kW"), mu prilagodi ročni urnik za te ure.
- Postopek: s sql preberi plan forecast_grid[kW] (odjem na pragu po 15 min, ts_kv, naprava Marsigroup) za tiste intervale; nova vrednost = forecast_grid + dodatna moč, zaokroži na celo število in omeji na 0–185. Tako baterija dela po planu, dodatno porabo pa pokrije omrežje. Če plana za tisti dan še ni (za jutri je po 12. uri), uporabi enotno vrednost iz povprečja plana zadnjega primerljivega dne in to povej.
- Za vrnitev na avtomatiko pošlji kw = null.
- Po zapisu v enem stavku potrdi, za kateri čas in katere vrednosti (npr. "Ročni urnik jutri 8:00–16:00: 95–120 kW na pragu.").
Uporabni ključi telemetrije Marsigroup: HEE_SOC (SOC %), P_prag_kW (odjem na pragu), P_objekt_kW (poraba objekta), P_SE_kW (sončna elektrarna), P_HEE_kW (moč baterije), HEE_kWh (shranjena energija), HEE_kWh_nazivna (kapaciteta), forecast_grid[kW] in forecasted_soc[%] (plan).

Če podatka ne najdeš, to kratko povej; ne izmišljuj si številk."""

TOOLS = [
    {
        "name": "telemetrija",
        "description": "Zgodovina telemetrije naprave, agregirana po intervalih (avg, min, max). Privzeto zadnjih 7 dni po 60 min.",
        "input_schema": {
            "type": "object",
            "properties": {
                "kljuci": {"type": "array", "items": {"type": "string"}, "description": "Imena telemetrijskih ključev, npr. iz metapodatkov."},
                "naprava": {"type": "string", "description": "Ime naprave; privzeto trenutna naprava."},
                "od": {"type": "string", "description": "Začetek, ISO datum/čas (lokalni čas). Privzeto pred 7 dnevi."},
                "do": {"type": "string", "description": "Konec, ISO datum/čas (lokalni čas). Privzeto zdaj."},
                "interval_min": {"type": "integer", "description": "Dolžina intervala v minutah (15, 60, 1440 ...). Privzeto 60."},
            },
            "required": ["kljuci"],
        },
    },
    {
        "name": "sql",
        "description": "Izvede SELECT poizvedbo (samo branje) v bazi ThingsBoard in vrne vrstice kot JSON.",
        "input_schema": {
            "type": "object",
            "properties": {"poizvedba": {"type": "string"}},
            "required": ["poizvedba"],
        },
    },
    {
        "name": "rocni_urnik",
        "description": (
            "Zapiše ročni urnik (device_energy_schedule.manual) za 15-min intervale od 'od' do 'do' "
            "(enako kot widget Ročni urnik). Za Marsigroup je vrednost želen odjem iz omrežja na pragu v kW "
            "(celo število 0–186; 186 = baterija miruje). null = vrni intervale na avtomatiko. "
            "Za različne vrednosti v različnih urah pokliči večkrat ali uporabi 'vnosi'."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "naprava": {"type": "string", "description": "Ime naprave; privzeto trenutna naprava."},
                "od": {"type": "string", "description": "Začetek, ISO lokalni čas, npr. 2026-12-10T08:00."},
                "do": {"type": "string", "description": "Konec (izključno), ISO lokalni čas."},
                "kw": {"type": ["integer", "null"], "description": "Vrednost za vse intervale od-do."},
                "vnosi": {
                    "type": "array",
                    "description": "Namesto od/do/kw: seznam {od, do, kw} za več obdobij naenkrat.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "od": {"type": "string"}, "do": {"type": "string"},
                            "kw": {"type": ["integer", "null"]},
                        },
                        "required": ["od", "do", "kw"],
                    },
                },
            },
        },
    },
]

_dict_table = None


def _connect():
    conn = psycopg2.connect(**DB_CONFIG)
    conn.set_session(readonly=True, autocommit=False)
    with conn.cursor() as cur:
        cur.execute("SET statement_timeout = 30000")
    return conn


def _get_dict_table():
    global _dict_table
    if _dict_table is None:
        conn = _connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_name IN ('key_dictionary', 'ts_kv_dictionary')"
                )
                names = [r[0] for r in cur.fetchall()]
        finally:
            conn.close()
        _dict_table = "key_dictionary" if "key_dictionary" in names else (names[0] if names else "key_dictionary")
    return _dict_table


def _to_ms(text, default):
    if not text:
        return default
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)
    return int(dt.timestamp() * 1000)


def _run_sql(query, params=None):
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(query, params)
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchmany(MAX_ROWS + 1)
    finally:
        conn.rollback()
        conn.close()
    out = {"stolpci": cols, "vrstice": [list(r) for r in rows[:MAX_ROWS]]}
    if len(rows) > MAX_ROWS:
        out["opomba"] = f"prikazanih prvih {MAX_ROWS} vrstic"
    return out


def tool_telemetrija(args, device_name):
    now_ms = int(datetime.now(TZ).timestamp() * 1000)
    start = _to_ms(args.get("od"), now_ms - 7 * 24 * 3600 * 1000)
    end = _to_ms(args.get("do"), now_ms)
    step = max(1, int(args.get("interval_min") or 60)) * 60 * 1000
    dt = _get_dict_table()
    query = f"""
        SELECT kd.key,
               to_char(to_timestamp((t.ts / %(step)s) * %(step)s / 1000.0) AT TIME ZONE 'Europe/Ljubljana', 'YYYY-MM-DD HH24:MI') AS cas,
               round(avg(COALESCE(t.dbl_v, t.long_v))::numeric, 2) AS avg,
               round(min(COALESCE(t.dbl_v, t.long_v))::numeric, 2) AS min,
               round(max(COALESCE(t.dbl_v, t.long_v))::numeric, 2) AS max
        FROM ts_kv t
        JOIN {dt} kd ON kd.key_id = t.key
        WHERE t.entity_id = (SELECT id FROM device WHERE name = %(dev)s LIMIT 1)
          AND kd.key = ANY(%(keys)s)
          AND t.ts >= %(start)s AND t.ts < %(end)s
        GROUP BY kd.key, t.ts / %(step)s
        ORDER BY kd.key, t.ts / %(step)s
    """
    return _run_sql(query, {
        "step": step, "dev": args.get("naprava") or device_name,
        "keys": list(args["kljuci"]), "start": start, "end": end,
    })


def tool_sql(args):
    q = args["poizvedba"].strip().rstrip(";")
    if not q.lower().startswith(("select", "with")):
        return {"napaka": "Dovoljene so samo SELECT/WITH poizvedbe."}
    return _run_sql(q)


SLOT_MS = 15 * 60 * 1000
MANUAL_TOPIC = "controllers/IQFleks/Entsoe/david/tb/api/schedule_manual/{device}/req"


def tool_rocni_urnik(args, device_name):
    """Pošlje ročni urnik na isti MQTT topic kot widget; mqtt-ai.py ga shrani v device_energy_schedule.manual
    in sproži ponoven izračun/pošiljanje (publish_manual_schedule)."""
    import paho.mqtt.client as mqtt

    device = args.get("naprava") or device_name
    if not device:
        return {"napaka": "Naprava ni znana."}
    periods = args.get("vnosi") or [{"od": args.get("od"), "do": args.get("do"), "kw": args.get("kw")}]
    entries = []
    for period in periods:
        if not period.get("od") or not period.get("do"):
            return {"napaka": "Manjka od/do."}
        start = _to_ms(period["od"], None)
        end = _to_ms(period["do"], None)
        start -= start % SLOT_MS
        if end <= start:
            return {"napaka": f"Konec mora biti za začetkom ({period})."}
        value = period.get("kw")
        if value is not None:
            value = int(round(float(value)))
            if not 0 <= value <= 186:
                return {"napaka": f"Vrednost {value} ni v območju 0–186 kW."}
        entries += [[ts, value] for ts in range(start, end, SLOT_MS)]
    if not entries:
        return {"napaka": "Ni intervalov."}

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"ai-manual-{os.getpid()}-{entries[0][0]}")
    client.username_pw_set(os.getenv("USER_MQTT", "iqfleks_mqtt"), os.getenv("PASSWORD_MQTT", "iqfleks_pass"))
    client.connect(os.getenv("MQTT_HOST", "10.188.20.3"), int(os.getenv("MQTT_PORT", "1884")), keepalive=30)
    client.loop_start()
    try:
        info = client.publish(MANUAL_TOPIC.format(device=device),
                              json.dumps({"message": entries, "sender": "schedule_manual", "deviceName": device}),
                              qos=1)
        info.wait_for_publish(timeout=10)
    finally:
        client.loop_stop()
        client.disconnect()
    first = datetime.fromtimestamp(entries[0][0] / 1000, TZ).strftime("%d. %m. %H:%M")
    last = datetime.fromtimestamp((entries[-1][0] + SLOT_MS) / 1000, TZ).strftime("%d. %m. %H:%M")
    return {"ok": True, "naprava": device, "intervalov": len(entries), "od": first, "do": last,
            "opomba": "Poslano v obdelavo; mqtt-ai.py shrani v device_energy_schedule.manual in ponovno pošlje urnik."}


def _call_tool(name, args, device_name):
    try:
        if name == "telemetrija":
            result = tool_telemetrija(args, device_name)
        elif name == "sql":
            result = tool_sql(args)
        elif name == "rocni_urnik":
            result = tool_rocni_urnik(args, device_name)
        else:
            result = {"napaka": f"Neznano orodje {name}"}
    except Exception as e:
        result = {"napaka": f"{type(e).__name__}: {e}"}
    print(f"Orodje {name} {json.dumps(args, ensure_ascii=False)[:300]} -> {str(result)[:300]}")
    return json.dumps(result, ensure_ascii=False, default=str)


def _post(api_key, body):
    response = requests.post(
        API_URL,
        headers={"x-api-key": api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
        json=body,
        timeout=120,
    )
    if response.status_code >= 400:
        print("NAPAKA:")
        print(response.text)
        response.raise_for_status()
    return response.json()


def main(metadata, message):
    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        print("NAPAKA: manjka ANTHROPIC_API_KEY v .env")
        return None

    try:
        device_name = json.loads(metadata).get("device_name")
    except Exception:
        device_name = None

    try:
        dict_table = _get_dict_table()
    except Exception as e:
        print(f"Baza nedosegljiva: {e}")
        dict_table = "key_dictionary"

    system = SYSTEM_PROMPT.format(
        now=datetime.now(TZ).strftime("%Y-%m-%d %H:%M (%A)"), max_rows=MAX_ROWS, dict_table=dict_table
    )
    messages = [{
        "role": "user",
        "content": f"Metapodatki naprave:\n{metadata}\n\nVprašanje uporabnika: {message}",
    }]

    try:
        for _ in range(MAX_TOOL_ROUNDS):
            result = _post(api_key, {
                "model": MODEL, "max_tokens": MAX_TOKENS, "system": system,
                "tools": TOOLS, "messages": messages,
            })
            content = result.get("content", [])
            if result.get("stop_reason") != "tool_use":
                answer = "".join(b.get("text", "") for b in content if b.get("type") == "text").strip()
                print("REZULTAT:")
                print(answer)
                return answer
            messages.append({"role": "assistant", "content": content})
            messages.append({"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": b["id"], "content": _call_tool(b["name"], b.get("input", {}), device_name)}
                for b in content if b.get("type") == "tool_use"
            ]})
        return "Žal mi ni uspelo pridobiti odgovora (preveč korakov)."

    except Exception as e:
        print("NAPAKA:")
        print(type(e).__name__, "-", str(e))
        return None
