# Nova struktura (novo/)

Pravilo: **vsak zunanji sistem ima eno datoteko** (`connectors/`), **algoritmi in naprave ne berejo
ničesar sami** (dobijo številke, vrnejo številke → enostavno testiranje), **programi so samo zanke**.

```
novo/
├─ config.py              hosti, poti, MarsiConfig (vse številke iz ../devices.json), to_ms
├─ connectors/            EDINA mesta, ki govorijo z zunanjim svetom
│  ├─ database.py         class Database – SQL: meritve, zadnje vrednosti, napoved porabe, urnik
│  ├─ thingsboard.py      class ThingsBoard – prijava, pošiljanje/branje telemetrije
│  ├─ mqtt.py             class Mqtt – povezava, publish/subscribe; setpoint_payload
│  ├─ weather.py          Open-Meteo obsevanje
│  └─ prices.py           borzne cene (Energy-Charts → ENTSO-E) + cache
├─ algorithms/            čista matematika
│  ├─ water_level.py      Battery, Interval, Step; vodna gladina (Marsigroup)
│  └─ dp.py               dinamično programiranje (kopija algo.py, 03-enerArkAgg)
├─ devices/               kako se dela urnik za posamezno napravo (brez IO)
│  ├─ marsi.py            časi, VT/MT, načini, popravek zadnje ure, pesimizem → water_level
│  ├─ enerark.py          cene + napovedi → dp
│  ├─ schedule.py         Step → operation/setpoint, vrstice za bazo, točke za TB
│  └─ workdays.py         prazniki, delavniki
├─ services/
│  └─ marsi_service.py    vsakih 15 min za Marsigroup
└─ tests/                 test_marsi, test_enerark, test_dp (brez omrežja)
```
(`connectors/` namesto `io/`: ime `io` bi zasenčilo Pythonov vgrajeni modul.)

## Tok podatkov – Marsigroup (vsakih 15 min)
1. `Database.latest` → SOC, kapaciteta, moč; `Database.averages` → izmerjena poraba (`P_objekt_kW`) in sonce (`P_SE_kW`) zadnje ure
2. `weather.radiation` × nazivna moč × `solar_factor` → napoved sonca; `Database.series` → napoved porabe
3. `marsi.make_plan` (brez IO):
   - razmerje = izmerjeni ÷ napovedani neto (poraba − sonce) zadnje ure, omejeno 0,5–1,5
   - neto za preostanek današnjega okna 6–14 × razmerje × `pessimism` (1,05; ne v zadnji uri)
   - `water_level.plan`: ponoči polni (≤ 60 % moči, odjem ≤ 185 kW), delavnik 6–14 raven odjem, sicer miruje
4. `Database.write_schedule` → `device_energy_schedule`; `ThingsBoard.send` → `forecast_*`, `forecasted_soc[%]`
5. `Mqtt.publish` → `.../no_params/res/Marsigroup` (setpoint za trenutni interval). Ob napaki: zadnji shranjeni.

## Zagon (iz mape novo/)
- testi: `python -m unittest discover tests`
- Marsigroup: `python -m services.marsi_service` – **še ni bilo zagnano**. Pred zagonom:
  ustavi `BHEE_simon_MQTT.py` in v `devices.json` pri Marsigroup dodaj `"own_service": true`
  (stari `no_mqtt_server.py` ga potem preskoči).

## Še ni prenešeno (deluje stara koda v korenu)
- `services/server.py` (zdaj `no_mqtt_server.py`): urna osvežitev 03, MQTT zahtevki, ročni urnik, watchdog, status;
  `chatbot/mqtt-ai.py` uvaža iz `no_mqtt_server.py`.
- `services/daily_jobs.py` + napovedi porabe (`consumption.py`, `consumption2.py`, `tb_entsoe_data_daily.py`).
- `solar_calibration.py`, grafi (`graph.py`), `client_params.py` (Docker), `marsi_today.py`.
