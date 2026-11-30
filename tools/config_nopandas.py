"""Nadomestek za `import config` v orodjih za TB widgete, kadar pandas ne deluje
(Windows "Application Control policy" je 2026-11-25 blokiral pandas DLL).
Naloži .env in v sys.modules podtakne modul `config` samo s TB_URL, ki ga potrebuje thingsboard_send_data.
Uporaba v skripti namesto `import config`:  import config_nopandas  # noqa
"""
import os, sys, types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    import config  # noqa: F401  – če pandas deluje, uporabi pravi config
except ImportError:
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    stub = types.ModuleType("config")
    stub.TB_URL = "https://app.iqfleks.si"   # enako kot v config.py
    sys.modules["config"] = stub
