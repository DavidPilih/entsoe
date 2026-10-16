import os

import requests

from config import TB_URL

TB_USERNAME = os.environ.get("TB_USERNAME")
TB_PASSWORD = os.environ.get("TB_PASSWORD")

_token = None


def login(username=TB_USERNAME, password=TB_PASSWORD):
    if not username or not password:
        raise RuntimeError("Manjkata TB_USERNAME in/ali TB_PASSWORD v .env.")
    resp = requests.post(
        f"{TB_URL}/api/auth/login",
        json={"username": username, "password": password},
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json()["token"]


def _request(method, path, **kwargs):
    """Pokliče TB API; token se hrani in obnovi samo, ko poteče (401)."""
    global _token
    for attempt in range(2):
        if _token is None:
            _token = login()
        resp = requests.request(
            method, f"{TB_URL}{path}",
            headers={"X-Authorization": f"Bearer {_token}"}, timeout=30, **kwargs,
        )
        if resp.status_code == 401 and attempt == 0:
            _token = None
            continue
        resp.raise_for_status()
        return resp


def _send(entity_type, entity_id, data):
    resp = _request("POST", f"/api/plugins/telemetry/{entity_type}/{entity_id}/timeseries/ANY", json=data)
    print(f"Poslano na ThingsBoard ({entity_type} {entity_id}): {len(data)} točk, status {resp.status_code}")


def send_tb_asset(data, id):
    _send("ASSET", id, data)


def send_tb_device(data, id):
    _send("DEVICE", id, data)


def delete_device_telemetry_key(key, id):
    _request(
        "DELETE", f"/api/plugins/telemetry/DEVICE/{id}/timeseries/delete",
        params={"keys": key, "deleteAllDataForKeys": "true", "deleteLatest": "true"},
    )
    print(f"Zbrisan telemetry key '{key}' za device {id}")
