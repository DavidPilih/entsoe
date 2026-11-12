"""Branje in pisanje baze za Marsigroup (ThingsBoard PostgreSQL)."""
from psycopg2.extras import execute_values

from client import fetch_device_parameters
from config import db_connect, fetch_device_id, to_ms

UPSERT_SCHEDULE = (
    "INSERT INTO device_energy_schedule (device_id, timestamp, auto, auto_operation, grid_setpoint_kw) "
    "VALUES %s ON CONFLICT (device_id, timestamp) DO UPDATE SET auto = EXCLUDED.auto, "
    "auto_operation = EXCLUDED.auto_operation, grid_setpoint_kw = EXCLUDED.grid_setpoint_kw"
)


class MarsiDatabase:
    def __init__(self, name):
        self.name = name
        self.device_id = fetch_device_id(name)

    def battery(self):
        """(kapaciteta kWh, moč kW, SOC 0–1) iz zadnjih vrednosti (ts_kv_latest)."""
        return fetch_device_parameters(self.device_id, self.name)

    def average(self, keys, start, end):
        """Povprečja meritev {ključ: kW} med start in end (pd.Timestamp); ključ brez podatkov manjka."""
        conn = db_connect(readonly=True)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    'SELECT kd.key, avg(coalesce(t.dbl_v, t.long_v)) FROM ts_kv t '
                    'JOIN key_dictionary kd ON kd.key_id = t."key" '
                    'WHERE t.entity_id = %s AND kd.key = ANY(%s) AND t.ts >= %s AND t.ts < %s '
                    'GROUP BY kd.key',
                    (self.device_id, list(keys), to_ms(start), to_ms(end)),
                )
                return {key: float(value) for key, value in cur.fetchall() if value is not None}
        finally:
            conn.close()

    def stored_setpoint(self, slot_ms):
        """(operation, setpoint) iz že shranjenega urnika za interval; None, če vrstice ni."""
        conn = db_connect(readonly=True)
        try:
            with conn.cursor() as cur:
                cur.execute('SELECT auto_operation, grid_setpoint_kw FROM device_energy_schedule '
                            'WHERE device_id = %s AND "timestamp" = %s AND auto_operation IS NOT NULL',
                            (self.device_id, slot_ms))
                row = cur.fetchone()
        finally:
            conn.close()
        return None if row is None else (row[0], None if row[1] is None else float(row[1]))

    def write_schedule(self, rows):
        """Zapiše urnik (vrstice iz prepare_data.build_schedule) v device_energy_schedule."""
        values = [(self.device_id, to_ms(row["timestamp"]), float(row["value"]), row["operation"],
                   None if row["grid_setpoint_kw"] is None else float(row["grid_setpoint_kw"]))
                  for row in rows]
        conn = db_connect()
        try:
            with conn.cursor() as cur:
                execute_values(cur, UPSERT_SCHEDULE, values)
            conn.commit()
        finally:
            conn.close()
        return len(values)
