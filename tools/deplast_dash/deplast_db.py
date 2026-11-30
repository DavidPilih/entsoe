"""Skupno za orodja Deplast (samo branje baze): povezava in 15-min povprečja ključev naprave Weintek-Deplast."""
import datetime as dt
import os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from dotenv import load_dotenv
load_dotenv(os.path.join(ROOT, ".env"))
import psycopg2

DEVICE_ID = "c7829310-ddd2-11f1-8165-e3dbcd05613a"   # Weintek-Deplast
Q = 900000                                          # 15 min [ms]
DAY = 86400000


def connect():
    conn = psycopg2.connect(host="10.188.20.3", port=5432, dbname="thingsboard", user=os.getenv("USER_DB"),
                            password=os.getenv("PASSWORD_DB"), connect_timeout=10)
    conn.set_session(readonly=True)
    return conn


def slots(cur, keys, start, end):
    """{ključ: {začetek 15-min intervala [ms]: povprečje}}"""
    cur.execute("SELECT (ts/%s)*%s, kd.key, avg(coalesce(dbl_v, long_v)) FROM ts_kv t "
                "JOIN key_dictionary kd ON kd.key_id = t.key WHERE entity_id = %s AND kd.key = ANY(%s) "
                "AND ts >= %s AND ts < %s GROUP BY 1, 2", (Q, Q, DEVICE_ID, keys, start, end))
    out = {}
    for s, k, v in cur.fetchall():
        if v is not None:
            out.setdefault(k, {})[int(s)] = float(v)
    return out


def day_ms(day):
    """Začetek lokalnega dne 'YYYY-MM-DD' v ms."""
    return int(dt.datetime.strptime(day, "%Y-%m-%d").timestamp() * 1000)


def label(ms):
    return dt.datetime.fromtimestamp(ms / 1000).strftime("%Y-%m-%d %H:%M")
