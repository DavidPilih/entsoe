"""Rezerva za napoved porabe: ko urnik javi, da manjka veljaven forecast_consumption[kW],
se požene skripta z napovedjo porabe (consumption2.py za Marsigroup/Deplast, consumption.py za 03-enerArkAgg)
in izračun se ponovi.

Skripta teče v ločenem procesu (consumption2 spreminja globalne spremenljivke modula consumption).
Ista skripta se ne požene pogosteje kot na COOLDOWN_MINUTES (če baza nima zgodovine, je ne kličemo vsakih 15 min).
"""
import os
import subprocess
import sys
import threading
import time

MISSING_TEXT = "Manjka veljaven forecast_consumption[kW]"
COOLDOWN_MINUTES = 60
TIMEOUT_SECONDS = 15 * 60

# naprava -> skripta (naprave, ki niso tu, gredo na consumption2.py, ki zdaj pokrije Marsigroup in Deplast)
SCRIPT_FOR_DEVICE = {
    "03-enerArkAgg": "consumption.py",
    "Intersocks-dev": "consumption_intersocks.py",
}
DEFAULT_SCRIPT = "consumption2.py"

_last_run = {}  # skripta -> čas zadnjega zagona (s)
_lock = threading.Lock()


def is_missing_forecast(exc):
    """Ali je napaka 'ni veljavne napovedi porabe'."""
    return isinstance(exc, ValueError) and MISSING_TEXT in str(exc)


def script_for(device):
    return SCRIPT_FOR_DEVICE.get(device, DEFAULT_SCRIPT)


def regenerate(device, log=print):
    """Požene skripto z napovedjo porabe za napravo. True, če je skripta uspela (koda 0)."""
    script = script_for(device)
    with _lock:  # ena skripta naenkrat; druga nit počaka in nato vidi cooldown
        last = _last_run.get(script)
        if last is not None and time.time() - last < COOLDOWN_MINUTES * 60:
            log(f"[poraba] {script} je tekel pred {(time.time() - last) / 60:.0f} min; ne poganjam znova.")
            return False
        _last_run[script] = time.time()
        folder = os.path.dirname(os.path.abspath(__file__))
        log(f"[poraba] Ni veljavne napovedi porabe za {device}; zaganjam {script} ...")
        try:
            done = subprocess.run([sys.executable, "-u", script], cwd=folder, timeout=TIMEOUT_SECONDS)
        except Exception as exc:
            log(f"NAPAKA [poraba] {script}: {type(exc).__name__}: {exc}")
            return False
        log(f"[poraba] {script} končan (koda {done.returncode}).")
        return done.returncode == 0


def run_with_fallback(device, action, log=print):
    """Izvede action(); če javi manjkajočo napoved porabe, požene skripto porabe in action() ponovi enkrat."""
    try:
        return action()
    except ValueError as exc:
        if not is_missing_forecast(exc) or not regenerate(device, log):
            raise
    log(f"[poraba] Ponavljam izračun za {device} z novo napovedjo porabe ...")
    return action()
