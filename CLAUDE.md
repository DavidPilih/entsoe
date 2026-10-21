# Weintek / IQFleks – urnik baterije (BHEE)

Uporabnik govori slovensko; odgovarjaj in komentiraj kodo v slovenščini. Uporabnik se uči
(magisterij, študentsko delo) – razlagaj jasno in po korakih, ko sprašuje "kako deluje".

## Kaj sistem dela
Vsako uro izračuna 15-minutni urnik polnjenja/praznjenja baterije (dinamično programiranje)
iz cen elektrike, napovedi sonca in napovedi porabe, ga zapiše v bazo in pošlje v ThingsBoard + MQTT.

Tok: `no_mqtt_server.py` → `client.process_request` → `prepare_data.main` → `algo.optimize_energy`

- `no_mqtt_server.py` – glavni program. Niti: SQL zapisovalec (`client.db_writer_loop`, vrsta `db_queue`),
  urna osvežitev (`hourly_loop` → `refresh_all_devices` → `update_device`), MQTT (`no_params/req`),
  watchdog (vsakih 10 s na `no_params/res/status`). Odgovori gredo na `no_params/res/<skupina>` (npr. `/03`).
- `client.py` – `process_request` (ročni urnik ima prednost, telemetrija v TB, SQL), `fetch_device_parameters`.
- `prepare_data.py` – cene (Energy-Charts → ENTSO-E, cache `cache/prices_data`), sonce (Open-Meteo ×
  `rated_power[kW]` elektrarne iz `solar_devices.json`), napoved porabe (`forecast_consumption[kW]` iz TB).
- `algo.py` – DP optimizacija; testi `test_algo.py`.
- `consumption.py` – 7-dnevna napoved porabe iz 30 dni zgodovine → TB. Mora teči redno (napoved velja 7 dni).
- `config.py` – skupno: `db_connect()`, `fetch_device_id()`, `to_ms()`, `price_cache_path()`, hosti (DB/MQTT/TB),
  naloži `.env`. Novo kodo piši s temi funkcijami, ne kopiraj povezave na bazo.
- `thingsboard_send_data.py` – `send_tb_device/asset`; ena prijava, token v cache, obnova ob 401.
  `TB_USERNAME`/`TB_PASSWORD` iz `.env`.
- `tb_entsoe_data_daily.py` – cene + `sun_percent` na TB asset; po 12:00 še za jutri (vsak dan svoja datoteka
  `cache/prices_data/prices_YYYY-MM-DD.xlsx`). Poganjati dnevno po ~13:00.
- `api_client.py` – cene (Energy-Charts, ENTSO-E kot rezerva, klient se ustvari šele ob uporabi), Open-Meteo.
- `chatbot/mqtt-ai.py` – MQTT poslušalec (`.../david/tb/api/{chatbot|schedule|schedule_manual}/{naprava}/req`);
  uvaža `publish_manual_schedule` in `report_manual_status` iz `no_mqtt_server.py` → teh dveh ne briši/preimenuj.
- `client_params.py` + `Dockerfile` = MQTT storitev s parametri v zahtevku (Docker) – ostaneta, podpis
  `prepare_data.main(...)` mora ostati združljiv.
- `oldpy/` – zastarela koda, ne uporabljaj kot vzor. Pred brisanjem "neuporabljene" kode preveri tudi `chatbot/`.

## Naprave in ključi (skupina 03)
- Urnik se računa SAMO za `03-enerArkAgg` (filter `DEVICE_TYPES=["03"]` + ime vsebuje `Agg`, brez `controllers`).
- Parametri baterije (iz `ts_kv_latest`, `long_v`/`dbl_v`): `total_capacity[kWh]`, `available_charge_power[kW]`,
  `SOC[%]` (/100 → delež 0–1). **Privzetih vrednosti ni** – če kaj manjka, naprava javi napako in se preskoči.
- `solar_devices.json`: `"03-enerArkAgg": "03-deyeString"`; od elektrarne se bere samo `rated_power[kW]` (0 → 100 kW).
- `forecast_consumption[kW]` mora biti na `03-enerArkAgg`: `python consumption.py --tb-device 03-enerArkAgg`.
- Zgodovina za `consumption.py`: `03-eastron` (omrežje), `03-enerArk` (baterija), `03-deyeString` (sonce).

## Dogovorjene odločitve
- MQTT odgovor vsebuje samo `success`, `unique_id`, `data` (`energy_balance`/`solar_device`/`dry_run` sta
  zakomentirana v `client.py`; bilanca gre v TB kot `forecast_*`, `forecasted_soc[%]`).
- `data`: `{timestamp (ms), power_setpoint[kW] (+polnjenje/−praznjenje), operation}`.

## ThingsBoard widget "interactive chart prices"
- Widget type id `c10006c0-ade0-11f1-b7f5-15bc125d53d2` (fqn `interactive_chart_prices3`), dashboard `scada2`
  `5fdee3d0-a6aa-11f1-b7f5-15bc125d53d2` na https://app.iqfleks.si. Lokalna kopija:
  `widgets/interactive chart/widget interactive chart prices.js` (= verzija 41 v TB, CRLF).
- Spremembe: uredi lokalno datoteko, poženi `node "widgets/interactive chart/test_energy_forecast.cjs"`,
  nato kodo prilepi v Widget Editor (JavaScript zavihek) in shrani. Lokalna kopija in TB morata ostati enaka.
- En trak urnika, trije tipi: `polnjenje` (+1, zelena), `praznjenje` (do porabe: −(poraba−sonce)/moč, oranžna,
  brez izvoza), `omrezje` (−1, rdeča, višek gre v omrežje). Neto poraba se izpelje iz `forecast_grid[kW]` −
  `schedule_auto`×moč, če `forecast_solar[kW]` ni na widgetu. Kjer tip ostane enak, se ohrani vrednost algoritma.
- Dobiček = prihodek izvoza baterije v omrežje − strošek energije iz omrežja za polnjenje (gola cena, brez marže),
  omejeno s SOC. SOC črta je stopničasta: izmerjeni SOC + prejeta napoved; po spremembi urnika lokalna napoved.
- Zmogljivost: serije moči imajo ~20k točk – `validTelemetryPoints` ima cache (WeakMap), iskanje je bisekcija.
  Ne uvajaj ponovnega filtriranja/razvrščanja velikih serij v zankah izrisa.

## Testi
- Python: `python -m unittest test_algo test_energy_pipeline`
- Widget: `node "widgets/interactive chart/test_energy_forecast.cjs"`

## Odprto / TODO
- VARNOST: stara gesla so še v git zgodovini (uporabnik jih ne bo menjal). MQTT geslo je še zapisano v
  `client_params.py`; v `chatbot/` sta Gemini ključ in MQTT geslo v kodi → pred commitom `chatbot/` v `.env`.
- `Dockerfile` ne kopira `prepare_data.py`, `config.py`, `solar_devices.json`, `thingsboard_send_data.py`.
- `use_regime` v `client.py` režime prebere, a se v izračunu še ne uporabljajo (uporabnik: pusti).
- `sun_factor` se ne uporablja (ostane v podpisu zaradi `client_params.py`). `readme.txt` ne opisuje dejanskega formata odgovora.
- `consumption.py` dnevni zagon (Task Scheduler) še ni nastavljen.
- Widget: ko se rdeč blok premakne, izpraznjeno mesto ostane mirovanje – uporabnik se še ni odločil, ali naj bo oranžno.
