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
  watchdog (vsakih 10 s na `no_params/res/status`; `watchdogs.<naprava>` se menja 0/1, obstane po 5 min brez ukaza, pri Marsigroup po 15). Odgovori na `req` (in ročni urnik) gredo na `no_params/res/<skupina>` (npr. `/03`),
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
- `BHEE_simon_MQTT.py` + `Dockerfile.simon` – ločen program: vsakih 15 min prebere `auto_operation` + `grid_setpoint_kw`
  za trenutni interval (`device_energy_schedule`, naprava `Marsigroup`) in pošlje na `no_params/res/Marsigroup`. Brez izračuna.
- `marsi_service.py` + paket `marsi/` – ločen program za Marsigroup, vsakih 15 min: `MarsiDatabase` (SOC/parametri,
  povprečje meritev zadnje ure `P_objekt_kW`/`P_SE_kW` iz `ts_kv`, zapis `device_energy_schedule`), `MarsiPlanner`
  (napoved × `solar_factor`; neto (poraba − sonce) za preostanek današnjega okna 6–14 × razmerje izmerjeno/napovedano
  zadnje ure (0.5–1.5) × `fixed_marsi.pessimism` (1.05, ne v zadnji uri okna); nato `algo_marsi`), `MarsiMqtt`
  (setpoint na `no_params/res/Marsigroup`, ob napaki zadnji shranjeni). TB telemetrija enaka kot client.
  Nadomesti `BHEE_simon_MQTT.py`; z `"own_service": true` v devices.json ga `no_mqtt_server` preskoči (bere se sproti).
- `Dockerfile.marsi` + `docker-compose.marsi.yml` + `run_marsi.py`: en kontejner, ki poganja `no_mqtt_server.py`, `BHEE_simon_MQTT.py` in `chatbot/mqtt-ai.py` (vsak v svojem procesu, ob padcu ponovni zagon čez 30 s). `consumption_fallback.py`: ko `prepare_data` javi "Manjka veljaven forecast_consumption[kW]", `no_mqtt_server.update_device` požene `consumption2.py` (Marsigroup/Deplast) oz. `consumption.py` (03-enerArkAgg) in izračun ponovi enkrat; ista skripta največ enkrat na 60 min.
- `oldpy/` – zastarela koda, ne uporabljaj kot vzor. Pred brisanjem "neuporabljene" kode preveri tudi `chatbot/`.

## Naprave in ključi
- Urnik se računa samo za naprave iz `devices.json` (zdaj `03-enerArkAgg` in `Marsigroup`); nova naprava = nov vnos.
- Parametri baterije (iz `ts_kv_latest`, `long_v`/`dbl_v`): `total_capacity[kWh]`, `available_charge_power[kW]`,
  `SOC[%]` (/100 → delež 0–1). **Privzetih vrednosti ni** – če kaj manjka, naprava javi napako in se preskoči.
- `devices.json` (`config.device_settings`): na napravo `solar` {`device`, `rated_power` ključ} (0 → 100 kW),
  neobvezno `keys` {`capacity`/`power`/`soc`} (seznam = min) in `capacity_kwh` (fiksno). Vse naprave iz datoteke
  se urno osvežujejo.
- `sell_margin` v `devices.json` (neobvezno): marža pri oddaji (Marsigroup 0.311648 po pogodbi ECE 23.4.–31.12.2026);
  `margin` (0.1) ostane za nakup. Odkupna cena = price − m·|price| (pri negativni ceni ×(1+m)).
- `fixed_marsi` v `devices.json` (neobvezno): fiksne cene [EUR/MWh] za nakup IN oddajo (brez marž, BSP se ne uporablja,
  intervali se ustvarijo brez cenovnega cache): `high` med delavniki od `high_from` do `high_to` (ura), sicer `low`;
  vikendi in prazniki ves dan `low`. Marsigroup: VT 6–22 (po pogodbi), 140/80 = groba ocena, prave cene pridejo naknadno.
  `peak_penalty` [EUR/(kW²·h)] med delavniki `peak_from`–`peak_to` (6–14): kazen za odjem² → zgladi konico
  (prilagodi se napovedi sonca, namesto ročnih pragov 45/85 kW). Ne šteje v result_eur.
  `charge_grid_limit_kw` (185): med polnjenjem odjem iz omrežja ne sme čez to mejo. Vse meje so v devices.json.
  `charge_power_frac` (0.6): moč polnjenja ≤ delež × moč baterije (`charge_power_limit` v algo). `charge_from` (22):
  od te ure do `high_from` (6h) pri enaki ceni polni čim prej in nato čaka (`early_charge` = zadnji tie-break v DP,
  po rezultatu, izmenjavi z omrežjem in ciklih; ekonomske odločitve ne spremeni).
  `no_export` (true, ves dan): baterija prazni največ do porabe − sonce (odjem ≥ 0, nikoli oddaja iz baterije);
  oddaja presežka sonca, ki ga baterija ne more sprejeti, ostane dovoljena.
  `"algo": "marsi"` → `prepare_data` namesto DP pokliče `algo_marsi.optimize_marsi` (enostavna pravila, brez DP;
  ročni urnik še vedno gre skozi `algo.py`): ponoči od `charge_from` do `high_from` polni z
  min(`charge_power_frac`×moč, `charge_grid_limit_kw` − neto, do polne), med delavniki `high_from`–`peak_to` (6–14)
  prazni z "vodno gladino" (raven odjem, bisekcija, nikoli oddaja), sicer miruje (vikend/praznik čez dan miruje).
  Neobvezno (zdaj NI v devices.json): `charge_full_by` (5) → 22–5h polni enakomerno čim počasneje iz dejanskega
  SOC (bisekcija, meje 185 kW/`charge_power_frac`), po 5h s polno dovoljeno močjo, če še ni polna;
  `idle_setpoint_kw` (186) → mirovanje POLNE baterije pošlje to namesto None (delno polna: napovedan odjem);
  `empty_zero_setpoint` (true) → mirovanje pri SOC ≤ min_soc = self_consumption 0; BHEE_simon_MQTT varovalka:
  dejanski HEE_SOC ≤ 5 % in ne charging → self_consumption 0. Enako v novo/.
  `night_use_measured_load` (true): če se izračun začne ponoči, je poraba za to noč = izmerjeno povprečje
  `P_objekt_kW` zadnje ure (`prepare_data.replace_night_load`), sicer napoved (ponoči je bila ~75 namesto ~10 kW).
  `peak_penalty`, `early_charge` in `no_export` se v tem načinu ne uporabljajo (pravila jih že vsebujejo). Testi: `test_algo_marsi.py`.
  `solar_factor` (na napravi, Marsigroup 0.8): napoved sonca (nazivna × obsevanje/1000) se pomnoži s tem
  (privzeto 1). `solar_calibration: true` (zdaj NI vklopljeno) → faktor iz meritev zadnjih 7 dni
  (`solar_calibration.py`: TB `solar.actual_power` = `P_SE_kW` proti Open-Meteo obsevanju, ure > 100 W/m²,
  meje 0.4–1.1, cache `cache/solar_factor/`, `solar_factor` je rezerva). Pregled: `python solar_calibration.py`.
  Testni izračun za cel dan od 00:00 s SOC 0 (brez zapisa v bazo, pošlje v TB + graf): `python marsi_today.py`.
  `leave_setpoint_kw` (2): med kolektivnim dopustom BHEE_simon_MQTT pošlje self_consumption s tem odjemom namesto 0,
  največ izmerjeni neto odjem (ob višku sonca ali brez meritve 0).
- `Marsigroup` (skupina 13, en vir za vse): `HEE_SOC`, min(`HEE_P_max_prejem`, `HEE_P_max_oddaja`), kapaciteta
  `HEE_kWh_nazivna` (`HEE_kWh` je shranjena energija, ne kapaciteta), sonce `P_nazivna_SE_kW`. Napoved porabe: `consumption2.py`.
- `forecast_consumption[kW]` mora biti na `03-enerArkAgg`: `python consumption.py` (`TB_DEVICE` v datoteki).
- Zgodovina za `consumption.py`: `03-eastron` (omrežje), `03-enerArk` (baterija), `03-deyeString` (sonce).

- `Deplast` (FE 184 kW + HEE 300 kW, 645 kWh; enaki ključi kot Marsigroup): spot cene, DP (`algo.py`), nastavitve v
  devices.json `control` (NE `fixed_marsi`, ta vklopi fiksne cene). Pogodba ECE: oddaja = BSP − 14 EUR/MWh
  (`sell_fee_eur_mwh`, `sell_margin` 0). `workday_no_export`: med delavniki zero export (DP `no_export` po intervalih),
  ob vikendih/praznikih nakup/prodaja z oddajo na pragu ≤ `export_limit_kw` (175, soglasje 185).
  Meritev sonca (`P_SE_kW`) ne deluje → napoved porabe = neto (`P_prag_kW + P_HEE_kW`) + ocena sonca iz Open-Meteo
  (`consumption2.estimated_solar`, 184 kW × `solar_factor` 0.7) = bruto; urnik (`request.use_sun_data` true) odšteje isto oceno,
  zato je sonce šteto enkrat. `use_sun_data` in `ESTIMATE_SOLAR` se morata spreminjati skupaj. "request" = privzete vrednosti
  zahtevka v `client.parse_request`.
  `deplast_service.py`: realtime vsake 2 min (ločen program, Marsigroup ga ne uporablja): blok iz urnika
  (polnjenje/praznjenje/mirovanje, `auto`), moč = energija bloka (omejena s SOC) / čas do konca bloka, neto
  = povprečje `P_prag_kW + P_HEE_kW` 10 min; setpoint na `no_params/res/Deplast`. `control.dry_run` = samo izpis.
  `override` kot pri Marsigroup. Testi: `test_deplast.py`.
- Deplast razlika cen (David/Simon, 28. 12. 2026): omrežje → baterija → omrežje samo, če je BSP prodaje − BSP nakupa ≥ 40 EUR/MWh
  (prodaja 2026) oz. ≥ 71 (2027). `grid_charge_cost_eur_mwh` 26 (samo polnjenje iz omrežja, ne višek sonca) + `sell_fee_periods`
  po datumu prodaje (14 / 45; po 31. 3. 2027 velja zadnji z opozorilom). `request` margin in minimum_profit sta 0, izgube so v 26.
  `leave` (datumi vključno): poraba = mediana izmerjenega neto
  odjema v temi (18–7h) zadnjih `leave_load_hours`. Oddajo določa režim (spodaj).
  `deplast_service`: praznjenje sledi moči trenutne četrture iz urnika (ne povprečju bloka), prodaja samo pri `discharging`,
  polnjenje iz sonca nikoli ne kupuje iz omrežja.
- Deplast režimi (David, 28. 12. 2026): `navadni` (nič izbrano), `trgovanje_s_prevzemom`, `trgovanje_brez_prevzema` (baterija nikoli iz
  omrežja: DP `solar_only`, `deplast_service` in `clamp_schedule`). Vir: widget `rezimi_2_deplast` (atribut `device_energy_protocol`); ko je
  v njem kaj shranjeno, velja widget (dan brez režima = navadni), sicer `control.regime_periods` v devices.json; neznan režim → devices.json
  + OPOZORILO. `client.trading_regime`. Obdobje v delu "Kolektivni dopust" (`zacasno`) pomeni tudi izmerjeno osnovno porabo, kot `leave`.
- Oddaja v izgubi (BSP − 14/45 < 0): baterija ne prazni v omrežje; pred takimi urami z viškom sonca ostane prostor = napovedan višek +
  `solar_reserve_pct_per_hour` (3) % na uro (`prepare_data.solar_energy_limits`, mehka meja `energy_limits` v algo). Servis bere
  `forecast_sell_price[EUR/MWh]` (telemetrija, samo naprave s `control`) in takrat ves višek shrani, razen prostora za še cenejšo uro.
- `Intersocks-dev` (naprave 07-*, 860 kWh, 300 kW, sonce 399.6 kW; David, 29. 12. 2026): ista regulacija kot Deplast (`control`), meja odjema in oddaje 390 kW,
  brez pogodbenih odbitkov (`sell_fee_eur_mwh` 0). Popravek `export_min_price_eur_mwh` (250): baterija prodaja samo v četrturah z BSP ≥ 250, najprej v
  najdražjih, sicer samo lastna raba (`prepare_data.export_allowed_mask`, telemetrija `forecast_export_allowed`; servis brez podatka ne oddaja).
  Setpoint na `no_params/res/Intersocks` (`mqtt_topic_name`), v vseh MQTT sporočilih (`unique_id`, status, `watchdogs`) je ime `Intersocks` (`mqtt_unique_id`), interno/TB/baza `Intersocks-dev`. Napoved porabe in sonca: `consumption_intersocks.py`. Predogled:
  `tools/intersocks_dev/trade.py`. Realtime: `deplast_service.py` z `REALTIME_DEVICE=Intersocks-dev`.
  Ukaz na MQTT (David, 29. 12. 2026): dan brez BSP ≥ 250 → ves dan `self_consumption` in setpoint 0; dan z BSP ≥ 250 → ves dan
  `operation` = `trading`, setpoint po urniku/realtime (`deplast_service.read_trading_day`; velja za naprave z `export_min_price_eur_mwh`).
  Izjema: jutri je BSP ≥ 250 in sonce baterije do prve prodaje ne bo napolnilo (`hold_for_tomorrow`) → danes `self_consumption` po
  urniku (hrani energijo), ne 0.
  Baterija se NE sme polniti iz omrežja (David, 29. 12. 2026): režim `trgovanje_brez_prevzema`, samo višek sonca.
  VKLOPLJENO 29. 12. 2026 (David): kontejner `intersocks` v docker-compose.marsi.yml. Izklop: `dry_run` true.
- Plan "dan prej" (`plan_day_ahead: true` v devices.json, zdaj samo Deplast): `client.day_ahead_telemetry` ob prvem
  izračunu z `next_day`, ki pokrije cel jutrišnji dan, enkrat zapiše `plan_da_battery/grid/solar/consumption[kW]` in
  `plan_da_soc[%]` (ts = ciljni čas, SOC = konec intervala); urni izračuni jih ne prepisujejo (preverba v `ts_kv_latest`).
- Widget `primerjava_deplast` (`widgets/deplast/primerjava/`, zavihek "Primerjava" na dashboardu DEPLAST): plan (črtkano),
  plan dan prej, dejansko; 15-min povprečja v widgetu, tabela po dnevih. Deploy `tools/deplast_dash/deploy.py`,
  lokalni test `tools/deplast_dash/primerjava_test.html`. DEPLAST uporablja tudi *_marsi tipe – teh ne spreminjaj za Deplast.
- `soc_plan_alarm.py` (v `run_marsi.py`): ob prvem zagonu dneva zapiše `cache/soc_plan/plan_YYYY-MM-DD.json` (planirani SOC
  iz `forecasted_soc[%]` za cel dan, Deplast + Marsigroup) in pošlje e-pošto (Gmail SMTP, `.env`: GMAIL_USER,
  GMAIL_APP_PASSWORD, ALERT_EMAIL_TO), ko dejanski SOC odstopa > 10 odstotnih točk. Marsigroup flat: `k_max` null = brez meje
  (zaščita `k_min_forecast_kw` 20).
- `alarm.py` opazuje vse naprave z "alarm" v devices.json (Marsigroup → predpona "Marsi"); meja null alarm izklopi;
  `export_limit_kw` = alarm za oddajo nad mejo.

## Dogovorjene odločitve
- `device_energy_schedule`: `auto` (double precision, −1..1, CHECK `check_auto_value`; prej integer – zaokroževalo!) + `auto_operation` (charging/discharging/self_consumption/idle, enako
  kot v MQTT odgovoru; stolpec dodan ročno z `ALTER TABLE ... ADD COLUMN auto_operation text`), `manual`, `protocol`.
- MQTT odgovor vsebuje samo `success`, `unique_id`, `data` (`energy_balance`/`solar_device`/`dry_run` sta
  zakomentirana v `client.py`; bilanca gre v TB kot `forecast_*`, `forecasted_soc[%]`).
- `data`: `{timestamp (ms), power_setpoint[kW], operation}`. **power_setpoint = moč na števcu omrežje–objekt**
  (ne moč baterije!): + odjem, − oddaja. `prepare_data.grid_setpoint`: `idle` (baterija miruje, setpoint null),
  `charging` (polnjenje iz omrežja, setpoint = načrtovan odjem), `discharging` (oddaja, setpoint < 0),
  `self_consumption` (vse ostalo, setpoint = načrtovan odjem ≥ 0; 0 samo, ko baterija pokrije vse – nikoli
  fiksno 0 pri delnem praznjenju, sicer se baterija prezgodaj izprazni). V bazi stolpca `auto_operation` in `grid_setpoint_kw`.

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
- Python: `python -m unittest test_algo test_energy_pipeline test_algo_marsi test_solar_calibration test_marsi_planner test_deplast test_alarm test_bhee_guard test_soc_plan_alarm`
- Widget: `node "widgets/interactive chart/test_energy_forecast.cjs"`

## Odprto / TODO
- VARNOST: stara gesla so še v git zgodovini (uporabnik jih ne bo menjal). MQTT geslo je še zapisano v
  `client_params.py`; v `chatbot/` sta Gemini ključ in MQTT geslo v kodi → pred commitom `chatbot/` v `.env`.
- `use_regime` v `client.py` režime prebere, a se v izračunu še ne uporabljajo (uporabnik: pusti).
- `sun_factor` se ne uporablja (ostane v podpisu zaradi `client_params.py`). `readme.txt` ne opisuje dejanskega formata odgovora.
- Dnevne skripte (`consumption.py`, `consumption2.py`, `tb_entsoe_data_daily.py`) poganja `daily_jobs.py`
  (ločen kontejner `Dockerfile.daily`) ob zagonu in vsak dan ob 13:30. `Dockerfile` = samo strežnik.
- Widget: ko se rdeč blok premakne, izpraznjeno mesto ostane mirovanje – uporabnik se še ni odločil, ali naj bo oranžno.
