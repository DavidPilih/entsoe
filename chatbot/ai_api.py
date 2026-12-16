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

# Brezplačni Gemini je pogosto preobremenjen (503/timeout): poskusi modele po vrsti.
# Lite modeli odgovorijo v 1–3 s, 3.6-flash je bil 15 s do 2 min.
MODELS = [m.strip() for m in os.getenv(
    "GEMINI_MODEL", "gemini-flash-lite-latest,gemini-3.5-flash-lite,gemini-3.5-flash").split(",") if m.strip()]
API_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
MODEL_TIMEOUT = 30
MAX_TOKENS = 4096  # pri Geminiju šteje tudi razmišljanje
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

SYSTEM_PROMPT = """Si Tiby, AI pomočnik iQFleks v ThingsBoardu (če te kdo vpraša po imenu, si Tiby) za upravljanje baterijskih hranilnikov (BHEE) in porabe energije.
Odgovarjaj v slovenščini in KRATKO: največ 2–4 stavki ali nekaj alinej, brez uvodov in ponavljanja vprašanja. Številke zaokroži in dodaj enote.
Piši navadno besedilo brez markdowna (brez **, # ali tabel), ker ga okno klepeta ne oblikuje.
Časovni pas je Europe/Ljubljana. Trenutni čas: {now}.

Dobiš metapodatke naprave (atributi in zadnja telemetrija). Za trenutne vrednosti (SOC, moč zdaj ...) odgovori NEPOSREDNO iz metapodatkov, brez orodij.
Za zgodovino (npr. včeraj, zadnji teden) VEDNO najprej uporabi orodje telemetrija (hitro):
- telemetrija: povprečja/min/max izbranih ključev naprave po intervalih (privzeto zadnjih 7 dni, 60 min; za cel dan interval_min 1440).
- sql: samo kadar telemetrija ne zadošča (npr. urnik device_energy_schedule). SELECT v PostgreSQL bazo ThingsBoard (samo branje, največ {max_rows} vrstic, časovna omejitev 10 s).
  Pri ts_kv VEDNO filtriraj po entity_id, key (key_id iz slovarja) in ts, sicer poizvedba ne uspe. Ne izmišljuj si uuid-jev.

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

ROČNI URNIK PREK KLEPETA (orodje predlagaj_urnik):
- Ti urnika NIKOLI ne shraniš. S predlagaj_urnik pripraviš predlog, ki se nariše v grafu Upravljanje; uporabnik ga pregleda, popravi in shrani sam z gumbom Shrani.
- predlagaj_urnik pokliči SAMO, ko uporabnik izrecno prosi, da urnik spremeniš, popraviš, prilagodiš ali predlagaš (npr. "popravi urnik", "prilagodi urnik za to", "nariši mi predlog"). Pri vseh drugih vprašanjih (npr. komentar osnutka, splošna vprašanja) samo odgovori in grafa ne spreminjaj; lahko v enem stavku ponudiš, da urnik prilagodiš, če želi.
- Enota je moč iz omrežja NA PRAGU v kW (0–186, 186 = baterija miruje), NE moč baterije. Avtomatika v grafu je urno povprečje forecast_grid[kW].
- DODATNA PORABA PRI MARSIGROUP (okno 6–14h): kazen za konico (kvadrat odjema) velja med delavniki 6:00–14:00, zato je cilj čim bolj RAVEN prag čez celotno okno 6–14h, ne samo od ure, ko se poraba poveča. Baterija praznjenje porazdeli po vsem oknu, zato mora višji prag veljati že od 6:00.
  Postopek: (1) s sql preberi plan forecast_grid[kW] (in forecast_consumption[kW]) za ta dan med 6:00 in 14:00. (2) Izračunaj dodatno energijo E [kWh] = dodatna moč × trajanje znotraj 6–14h. Če uporabnik poda odstotek (npr. "10 % večja poraba"), je dodatna moč = odstotek × napovedana poraba v tistih urah. Če ne pove, do kdaj, privzemi do 14:00. (3) Nov prag za VSE ure 6–14h = povprečni plan praga v oknu + E / 8 h, enaka vrednost za vse ure (zaokroži, omeji na 0–185). Ure izven 6–14h ostanejo na avtomatiki (jih ne pošlji). (4) Ne sprašuj, do kdaj stroj dela; privzemi in to povej.
  Napoved dodatne porabe za prihodnost (npr. "ob 10 bom priključil stroj", "jutri bo nova naprava 50 kW") šteje kot prošnja za prilagoditev: takoj pripravi predlog s predlagaj_urnik (je le neshranjen osnutek v grafu). Če plana za ta dan še ni, uporabi plan zadnjega primerljivega delavnika in to povej.
  Odgovor v 1–2 stavkih, npr. "Za 10 % več porabe od 10:00 (~6 kW, 24 kWh) predlagam raven prag 6:00–14:00 na 58 kW namesto 55 kW. Preveri in shrani v grafu."
- Če sporočilo vsebuje [NESHRANJEN OSNUTEK URNIKA V GRAFU], je to trenutni (neshranjen) urnik v grafu po urah: kW na pragu, R = narisal uporabnik, A = avtomatika. Komentiraj ga, ko te vpraša; popravek s predlagaj_urnik pripravi samo, če ga izrecno zahteva.
- Če sporočilo vsebuje [SHRANJEN URNIK V GRAFU (vse ure so shranjene)], je uporabnik urnik že shranil: ne govori, da je kaj neshranjeno, in ga ne pozivaj, naj pritisne Shrani. V neshranjenem osnutku oznaka N pomeni uro, ki še ni shranjena (ure brez N so že shranjene).
- Po predlogu v enem stavku povej, kaj predlagaš, in da ga mora preveriti in shraniti v grafu.

DOPUST PREK KLEPETA (orodje predlagaj_dopust):
- Ko uporabnik omeni dopust, kolektivni dopust ali zaprtje podjetja od–do (tudi le kot obvestilo, npr. "letni dopust od 24. 12. do 2. 1."), takoj pokliči predlagaj_dopust; ne sprašuj za potrditev. Obdobje se v zavihku Režimi doda kot NESHRANJENO, shrani ga uporabnik z gumbom Shrani.
- Datume pretvori v YYYY-MM-DD glede na trenutni datum: brez leta vzemi najbližji prihodnji termin; obdobje čez novo leto (24. 12.–2. 1.) ima konec v naslednjem letu. "do" je vključno. Opisne izraze ("prvi teden januarja", "med prazniki") pretvori v konkretne datume in jih v odgovoru navedi.
- Naziv: kar pove uporabnik (npr. "Letni dopust", "Kolektivni dopust"), privzeto "Letni dopust".
- Če orodje vrne prekrivanje z obstoječim obdobjem, to kratko povej in vprašaj za druge datume.
- Odgovor v enem stavku, npr. "Letni dopust 24. 12. 2026–2. 1. 2027 sem dodal v Režime; preveri in shrani s Shrani."

Uporabni ključi telemetrije Marsigroup: HEE_SOC (SOC %), P_prag_kW (odjem na pragu), P_objekt_kW (poraba objekta), P_SE_kW (sončna elektrarna), P_HEE_kW (moč baterije), HEE_kWh (shranjena energija), HEE_kWh_nazivna (kapaciteta), forecast_grid[kW] in forecasted_soc[%] (plan).

Če podatka ne najdeš, to kratko povej; ne izmišljuj si številk."""

TOOLS = [
    {
        "name": "telemetrija",
        "description": "Zgodovina telemetrije naprave, agregirana po intervalih (avg, min, max). Privzeto zadnjih 7 dni po 60 min.",
        "parameters": {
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
        "parameters": {
            "type": "object",
            "properties": {"poizvedba": {"type": "string"}},
            "required": ["poizvedba"],
        },
    },
    {
        "name": "predlagaj_dopust",
        "description": (
            "Pripravi PREDLOG obdobja kolektivnega/letnega dopusta v zavihku Režimi (med dopustom se baterija noč prej "
            "ne polni iz omrežja). Obdobje se doda v seznam kot neshranjeno, shrani ga uporabnik z gumbom Shrani. "
            "Pokliči, ko uporabnik reče, da bo dopust/zaprto/kolektivni dopust od-do, ali prosi, da ga nastaviš."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "naziv": {"type": "string", "description": "Naziv obdobja, privzeto 'Letni dopust'."},
                "od": {"type": "string", "description": "Prvi dan dopusta, YYYY-MM-DD."},
                "do": {"type": "string", "description": "Zadnji dan dopusta (vključno), YYYY-MM-DD."},
            },
            "required": ["od", "do"],
        },
    },
    {
        "name": "predlagaj_urnik",
        "description": (
            "Pripravi PREDLOG ročnega urnika, ki se nariše v grafu Upravljanje kot neshranjene ure. Ne shrani ničesar: "
            "shrani uporabnik v grafu (gumb Shrani). Vrednost je želena moč iz omrežja NA PRAGU v kW, celo število 0–186 "
            "(186 = baterija miruje); null = ura ostane na avtomatiki. Zadnji klic za isto obdobje velja."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "naprava": {"type": "string", "description": "Ime naprave; privzeto trenutna naprava."},
                "vnosi": {
                    "type": "array",
                    "description": "Seznam obdobij {od, do, kw}; od/do ISO lokalni čas, do izključno, poravnano na 15 min.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "od": {"type": "string"}, "do": {"type": "string"},
                            "kw": {"type": "integer", "nullable": True},
                        },
                        "required": ["od", "do", "kw"],
                    },
                },
                "opis": {"type": "string", "description": "Kratek opis predloga (1 stavek)."},
            },
            "required": ["vnosi"],
        },
    },
]

_dict_table = None


def _connect():
    conn = psycopg2.connect(**DB_CONFIG)
    conn.set_session(readonly=True, autocommit=False)
    with conn.cursor() as cur:
        cur.execute("SET statement_timeout = 10000")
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
PROPOSAL_MARK = "[[PREDLOG]]"
MANUAL_MIN_KW, MANUAL_MAX_KW = 0, 186


def tool_predlagaj_urnik(args, device_name, proposal):
    """Preveri predlog in ga doda v `proposal` (slovar, ki ga main pripne odgovoru za widget)."""
    device = args.get("naprava") or device_name
    periods = []
    for period in args.get("vnosi") or []:
        if not period.get("od") or not period.get("do"):
            return {"napaka": "Manjka od/do."}
        start = _to_ms(period["od"], None)
        end = _to_ms(period["do"], None)
        start -= start % SLOT_MS
        if end % SLOT_MS:
            end += SLOT_MS - end % SLOT_MS
        if end <= start:
            return {"napaka": f"Konec mora biti za začetkom ({period})."}
        value = period.get("kw")
        if value is not None:
            value = int(round(float(value)))
            if not MANUAL_MIN_KW <= value <= MANUAL_MAX_KW:
                return {"napaka": f"{value} kW ni v območju {MANUAL_MIN_KW}–{MANUAL_MAX_KW} kW na pragu."}
        periods.append({"od": start, "do": end, "kw": value})
    if not periods:
        return {"napaka": "Ni obdobij."}
    proposal["naprava"] = device
    proposal.setdefault("vnosi", []).extend(periods)
    if args.get("opis"):
        proposal["opis"] = args["opis"]
    return {"ok": True, "obdobij": len(periods),
            "opomba": "Predlog bo narisan v grafu kot neshranjen; uporabnik ga pregleda in shrani sam."}


def _existing_leaves(device_name):
    """Shranjena obdobja dopusta iz SHARED atributa device_energy_protocol (zacasno, po dnevih) -> [(naziv, od, do)]."""
    if not device_name:
        return []
    dt = _get_dict_table()
    rows = _run_sql(
        f"""SELECT coalesce(a.json_v::text, a.str_v) FROM attribute_kv a
            JOIN {dt} kd ON kd.key_id = a.attribute_key
            WHERE a.entity_id = (SELECT id FROM device WHERE name = %(dev)s LIMIT 1)
              AND kd.key = 'device_energy_protocol'""",
        {"dev": device_name},
    )["vrstice"]
    groups = {}
    for (raw,) in rows:
        try:
            value = json.loads(raw) if isinstance(raw, str) else (raw or {})
        except ValueError:
            continue
        for i, item in enumerate(value.get("zacasno") or []):
            day = (item or {}).get("datum")
            if not day:
                continue
            g = groups.setdefault(item.get("skupina") or f"dopust_{i}",
                                  [item.get("naziv") or "Kolektivni dopust", day, day])
            g[1], g[2] = min(g[1], day), max(g[2], day)
    return sorted((tuple(g) for g in groups.values()), key=lambda g: g[1])


def tool_predlagaj_dopust(args, proposal, device_name=None):
    """Preveri obdobje dopusta in ga doda v `proposal["dopust"]` (widget Režimi ga doda kot neshranjeno)."""
    from datetime import date
    try:
        start = date.fromisoformat(str(args.get("od", ""))[:10])
        end = date.fromisoformat(str(args.get("do", ""))[:10])
    except ValueError:
        return {"napaka": "od/do morata biti datuma YYYY-MM-DD."}
    if end < start:
        return {"napaka": "Zadnji dan mora biti enak ali za prvim."}
    try:
        existing = _existing_leaves(device_name)
    except Exception as e:
        print(f"Branje obstoječih dopustov ni uspelo: {type(e).__name__}: {e}")
        existing = []
    for name, first, last in existing:
        if first <= end.isoformat() and start.isoformat() <= last:
            return {"napaka": f"Obdobje se prekriva z že shranjenim '{name}' ({first} do {last}). "
                              "Predloga nisem poslal; vprašaj uporabnika, ali želi drugačne datume."}
    proposal["dopust"] = {"naziv": (args.get("naziv") or "Letni dopust").strip(),
                          "od": start.isoformat(), "do": end.isoformat()}
    return {"ok": True, "opomba": "Obdobje bo dodano v zavihku Režimi kot neshranjeno; uporabnik pritisne Shrani."}


def _call_tool(name, args, device_name, proposal):
    try:
        if name == "telemetrija":
            result = tool_telemetrija(args, device_name)
        elif name == "sql":
            result = tool_sql(args)
        elif name == "predlagaj_dopust":
            result = tool_predlagaj_dopust(args, proposal, device_name)
        elif name == "predlagaj_urnik":
            result = tool_predlagaj_urnik(args, device_name, proposal)
        else:
            result = {"napaka": f"Neznano orodje {name}"}
    except Exception as e:
        result = {"napaka": f"{type(e).__name__}: {e}"}
    print(f"Orodje {name} {json.dumps(args, ensure_ascii=False)[:300]} -> {str(result)[:300]}")
    return json.dumps(result, ensure_ascii=False, default=str)


def _post(api_key, body):
    last = None
    for model in MODELS:
        try:
            response = requests.post(
                API_URL.format(model=model),
                params={"key": api_key},  # ta tip ključa (AQ.) deluje samo kot ?key=, ne v glavi
                headers={"content-type": "application/json"},
                json=body,
                timeout=MODEL_TIMEOUT,
            )
        except requests.exceptions.Timeout:
            print(f"Gemini {model}: timeout, poskusim naslednji model")
            last = "timeout"
            continue
        if response.status_code in (429, 500, 503):
            print(f"Gemini {model}: HTTP {response.status_code}, poskusim naslednji model")
            last = response.status_code
            continue
        if response.status_code >= 400:
            print("NAPAKA:")
            print(response.text)
        if response.status_code >= 400:
            # brez raise_for_status: njegovo sporočilo vsebuje URL s ključem
            raise RuntimeError(f"Gemini {model} HTTP {response.status_code}")
        return response.json()
    raise RuntimeError(f"Vsi Gemini modeli nedosegljivi ({last})")


def main(metadata, message):
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        print("NAPAKA: manjka GEMINI_API_KEY v .env")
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
    contents = [{
        "role": "user",
        "parts": [{"text": f"Metapodatki naprave:\n{metadata}\n\nVprašanje uporabnika: {message}"}],
    }]
    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "tools": [{"functionDeclarations": TOOLS}],
        "generationConfig": {"maxOutputTokens": MAX_TOKENS},
    }

    proposal = {}
    try:
        for _ in range(MAX_TOOL_ROUNDS):
            result = _post(api_key, {**body, "contents": contents})
            candidates = result.get("candidates") or []
            content = (candidates[0].get("content") if candidates else None) or {"role": "model", "parts": []}
            parts = content.get("parts") or []
            calls = [p["functionCall"] for p in parts if "functionCall" in p]
            if not calls:
                # besedilo brez "misli" (thought) delov
                answer = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
                if not answer:
                    print("Prazen odgovor:", json.dumps(result, ensure_ascii=False)[:500])
                    answer = "Žal nisem dobil odgovora."
                if proposal.get("vnosi") or proposal.get("dopust"):
                    answer += "\n" + PROPOSAL_MARK + json.dumps(proposal, ensure_ascii=False)
                print("REZULTAT:")
                print(answer)
                return answer
            # odgovor modela vrnemo nespremenjen (vsebuje thoughtSignature, ki ga Gemini zahteva)
            contents.append(content)
            contents.append({"role": "user", "parts": [
                {"functionResponse": {"name": c["name"], "response": {
                    "rezultat": json.loads(_call_tool(c["name"], c.get("args") or {}, device_name, proposal))}}}
                for c in calls
            ]})
        return "Žal mi ni uspelo pridobiti odgovora (preveč korakov)."

    except Exception as e:
        print("NAPAKA:")
        print(type(e).__name__, "-", str(e))
        return None
