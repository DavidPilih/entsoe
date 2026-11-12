"""Edino mesto s SQL: ThingsBoard PostgreSQL (meritve, napovedi, urnik)."""
import math
import os

import psycopg2
from psycopg2.extras import execute_values

from config import DB_HOST, DB_NAME, DB_PORT, to_ms

UPSERT_SCHEDULE = (
    "INSERT INTO device_energy_schedule (device_id, timestamp, auto, auto_operation, grid_setpoint_kw) "
    "VALUES %s ON CONFLICT (device_id, timestamp) DO UPDATE SET auto = EXCLUDED.auto, "
    "auto_operation = EXCLUDED.auto_operation, grid_setpoint_kw = EXCLUDED.grid_setpoint_kw"
)


class Database:
    def connect(self, readonly=True):
        user, password = os.getenv("USER_DB"), os.getenv("PASSWORD_DB")
        if not user or not password:
            raise RuntimeError("Manjkata USER_DB in/ali PASSWORD_DB v .env.")
        conn = psycopg2.connect(host=DB_HOST, port=DB_PORT, dbname=DB_NAME, user=user,
                                password=password, connect_timeout=10)
        if readonly:
            conn.set_session(readonly=True)
        return conn

    def query(self, sql, params=(), readonly=True):
        conn = self.connect(readonly)
        try:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                return cur.fetchall()
        finally:
            conn.close()

    def device_id(self, name):
        rows = self.query("SELECT id FROM device WHERE name = %s", (name,))
        if not rows:
            raise ValueError(f"Naprava '{name}' ne obstaja v tabeli device.")
        return rows[0][0]

    def latest(self, device_id, keys):
        """Zadnje vrednosti {ključ: število} (ts_kv_latest)."""
        rows = self.query(
            'SELECT kd.key, t.long_v, t.dbl_v FROM ts_kv_latest t '
            'JOIN key_dictionary kd ON kd.key_id = t."key" WHERE t.entity_id = %s AND kd.key = ANY(%s)',
            (device_id, list(keys)))
        return {key: float(lng if lng is not None else dbl) for key, lng, dbl in rows
                if (lng if lng is not None else dbl) is not None}

    def averages(self, device_id, keys, start, end):
        """Povprečja meritev {ključ: kW} med start in end; ključ brez podatkov manjka."""
        rows = self.query(
            'SELECT kd.key, avg(coalesce(t.dbl_v, t.long_v)) FROM ts_kv t '
            'JOIN key_dictionary kd ON kd.key_id = t."key" '
            'WHERE t.entity_id = %s AND kd.key = ANY(%s) AND t.ts >= %s AND t.ts < %s GROUP BY kd.key',
            (device_id, list(keys), to_ms(start), to_ms(end)))
        return {key: float(value) for key, value in rows if value is not None}

    def series(self, device_id, key, times):
        """Vrednosti ključa točno ob danih časih (npr. napoved porabe); manjkajoča = napaka."""
        if not times:
            return []
        wanted = [to_ms(t) for t in times]
        rows = self.query(
            'SELECT t.ts, coalesce(t.dbl_v, t.long_v) FROM ts_kv t '
            'JOIN key_dictionary kd ON kd.key_id = t."key" '
            'WHERE t.entity_id = %s AND kd.key = %s AND t.ts >= %s AND t.ts <= %s',
            (device_id, key, min(wanted), max(wanted)))
        values = {int(ts): value for ts, value in rows}
        result = []
        for ms, t in zip(wanted, times):
            value = values.get(ms)
            if value is None or not math.isfinite(float(value)):
                raise ValueError(f"Manjka {key} za {t}.")
            result.append(max(0., float(value)))
        return result

    def write_schedule(self, device_id, rows):
        """rows: (čas ms, auto, operation, setpoint) → device_energy_schedule."""
        conn = self.connect(readonly=False)
        try:
            with conn.cursor() as cur:
                execute_values(cur, UPSERT_SCHEDULE, [(device_id, *row) for row in rows])
            conn.commit()
        finally:
            conn.close()
        return len(rows)

    def stored_setpoint(self, device_id, slot_ms):
        """(operation, setpoint) iz že shranjenega urnika; None, če vrstice ni."""
        rows = self.query('SELECT auto_operation, grid_setpoint_kw FROM device_energy_schedule '
                          'WHERE device_id = %s AND "timestamp" = %s AND auto_operation IS NOT NULL',
                          (device_id, slot_ms))
        if not rows:
            return None
        operation, setpoint = rows[0]
        return operation, None if setpoint is None else float(setpoint)
