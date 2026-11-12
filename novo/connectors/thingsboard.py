"""Edino mesto za ThingsBoard REST API (prijava, telemetrija)."""
import os

import pandas as pd
import requests

from config import TB_URL, TZ, to_ms


class ThingsBoard:
    def __init__(self):
        self.token = None

    def login(self):
        user, password = os.getenv("TB_USERNAME"), os.getenv("TB_PASSWORD")
        if not user or not password:
            raise RuntimeError("Manjkata TB_USERNAME in/ali TB_PASSWORD v .env.")
        resp = requests.post(f"{TB_URL}/api/auth/login", json={"username": user, "password": password}, timeout=30)
        resp.raise_for_status()
        self.token = resp.json()["token"]

    def request(self, method, path, **kwargs):
        """Token se hrani in obnovi samo, ko poteče (401)."""
        for attempt in range(2):
            if self.token is None:
                self.login()
            resp = requests.request(method, f"{TB_URL}{path}", timeout=30,
                                    headers={"X-Authorization": f"Bearer {self.token}"}, **kwargs)
            if resp.status_code == 401 and attempt == 0:
                self.token = None
                continue
            resp.raise_for_status()
            return resp

    def send(self, entity_id, points, entity_type="DEVICE"):
        """points: [{"ts": ms, "values": {...}}, ...]"""
        self.request("POST", f"/api/plugins/telemetry/{entity_type}/{entity_id}/timeseries/ANY", json=points)
        return len(points)

    def hourly_average(self, device_id, key, start, end):
        """Urna povprečja ključa kot pd.Series (indeks = začetek ure, lokalni čas)."""
        data = self.request(
            "GET", f"/api/plugins/telemetry/DEVICE/{device_id}/values/timeseries",
            params={"keys": key, "startTs": to_ms(start), "endTs": to_ms(end), "interval": 3600000,
                    "agg": "AVG", "limit": 10000}).json().get(key, [])
        # Zaokrožimo v UTC (lokalno bi ob prehodu na zimski čas 2:00 obstajala dvakrat).
        return pd.Series({pd.Timestamp(p["ts"], unit="ms", tz="UTC").floor("h").tz_convert(TZ): float(p["value"])
                          for p in data}, dtype=float)
