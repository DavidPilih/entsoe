# Weintek / IQFleks – urnik baterije (BHEE)

Ne uporabljaj argparse/argumentov ukazne vrstice (in `help=` nizov), če niso res nujni – nastavitve so
konstante na vrhu datoteke.

Uporabnik govori slovensko; odgovarjaj in komentiraj kodo v slovenščini. Uporabnik se uči
(magisterij, študentsko delo) – razlagaj jasno in po korakih, ko sprašuje "kako deluje".

## Kaj sistem dela
Vsako uro izračuna 15-minutni urnik polnjenja/praznjenja baterije (dinamično programiranje)
iz cen elektrike, napovedi sonca in napovedi porabe, ga zapiše v bazo in pošlje v ThingsBoard + MQTT.

Tok: `no_mqtt_server.py` → `client.process_request` → `prepare_data.main` → `algo.optimize_energy`

- `no_mqtt_server.py` – glavni program. Niti: SQL zapisovalec (`client.db_writer_loop`, vrsta `db_queue`),
  urna osvežitev (`hourly_loop` → `refresh_all_devices` → `update_device`), MQTT (`no_params/req`),
  watchdog (vsakih 10 s na `no_params/res/status`). Odgovori na `req` (in ročni urnik) gredo na `no_params/res/<skupina>` (npr. `/03`),
  urna osvežitev pa na `no_params/real_time/<skupina>`.
- `client.py` – `process_request` (ročni urnik ima prednost, telemetrija v TB, SQL), `fetch_device_parameters`.
- `prepare_data.py` – cene (Energy-Charts → ENTSO-E, cache `cache/prices_data`), sonce (Open-Meteo ×
  nazivna moč elektrarne iz `devices.json`), napoved porabe (`forecast_consumption[kW]` iz TB).
- `algo.py` – DP optimizacija; testi `test_algo.py`.
- `consumption.py` – 7-dnevna napoved porabe → TB: povprečje 30 dni, spodnja/zgornja meja = min/max zadnjih 7 dni
  (po intervalu, ločeno delavnik/vikend). Brez grafa in CSV. Mora teči redno (napoved velja 7 dni).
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
- `BHEE_simon_MQTT.py` + `Dockerfile.simon` – ločen program: vsakih 15 min prebere `auto` + `auto_operation` za trenutni interval,
  (`device_energy_schedule`, naprava `Marsigroup`) × trenutna moč (ključi iz devices.json) → `power_setpoint[kW]`, pošlje na `no_params/res/Marsigroup`. Brez izračuna.
- `oldpy/` – zastarela koda, ne uporabljaj kot vzor. Pred brisanjem "neuporabljene" kode preveri tudi `chatbot/`.

## Naprave in ključi
- Urnik se računa samo za naprave iz `devices.json` (zdaj `03-enerArkAgg` in `Marsigroup`); nova naprava = nov vnos.
- Parametri baterije (iz `ts_kv_latest`, `long_v`/`dbl_v`): `total_capacity[kWh]`, `available_charge_power[kW]`,
  `SOC[%]` (/100 → delež 0–1). **Privzetih vrednosti ni** – če kaj manjka, naprava javi napako in se preskoči.
- `devices.json` (`config.device_settings`): na napravo `solar` {`device`, `rated_power` ključ} (0 → 100 kW),
  neobvezno `keys` {`capacity`/`power`/`soc`} (seznam = min) in `capacity_kwh` (fiksno). Vse naprave iz datoteke
  se urno osvežujejo.
- `Marsigroup` (skupina 13, en vir za vse): `HEE_SOC`, min(`HEE_P_max_prejem`, `HEE_P_max_oddaja`), kapaciteta
  `HEE_kWh_nazivna` (`HEE_kWh` je shranjena energija, ne kapaciteta), sonce `P_nazivna_SE_kW`. Napoved porabe: `consumption2.py`.
- `forecast_consumption[kW]` mora biti na `03-enerArkAgg`: `python consumption.py` (`TB_DEVICE` v datoteki).
- Zgodovina za `consumption.py`: `03-eastron` (omrežje), `03-enerArk` (baterija), `03-deyeString` (sonce).

## Dogovorjene odločitve
- `device_energy_schedule`: `auto` (double precision, −1..1, CHECK `check_auto_value`; prej integer – zaokroževalo!) + `auto_operation` (charging/discharging/self_consumption/idle, enako
  kot v MQTT odgovoru; stolpec dodan ročno z `ALTER TABLE ... ADD COLUMN auto_operation text`), `manual`, `protocol`.
- MQTT odgovor vsebuje samo `success`, `unique_id`, `data` (`energy_balance`/`solar_device`/`dry_run` sta
  zakomentirana v `client.py`; bilanca gre v TB kot `forecast_*`, `forecasted_soc[%]`).
- `data`: `{timestamp (ms), power_setpoint[kW] (+polnjenje/−praznjenje), operation}`; `operation` = `charging`,
  `discharging` (z izvozom v omrežje), `self_consumption` (praznjenje samo za porabo, brez izvoza), `idle`.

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
- `use_regime` v `client.py` režime prebere, a se v izračunu še ne uporabljajo (uporabnik: pusti).
- `sun_factor` se ne uporablja (ostane v podpisu zaradi `client_params.py`). `readme.txt` ne opisuje dejanskega formata odgovora.
- Dnevne skripte (`consumption.py`, `consumption2.py`, `tb_entsoe_data_daily.py`) poganja `daily_jobs.py`
  (ločen kontejner `Dockerfile.daily`) ob zagonu in vsak dan ob 13:30. `Dockerfile` = samo strežnik.
- Widget: ko se rdeč blok premakne, izpraznjeno mesto ostane mirovanje – uporabnik se še ni odločil, ali naj bo oranžno.
