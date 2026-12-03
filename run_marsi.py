"""Zažene no_mqtt_server.py, BHEE_simon_MQTT.py in chatbot/mqtt-ai.py v istem kontejnerju (Dockerfile.marsi).

Vsak program teče v svojem procesu. Če se eden ustavi, ga po RESTART_DELAY_SECONDS zažene znova;
drugi teče naprej. Izpis obeh gre na stdout kontejnerja (docker logs) s predpono imena.
"""
import signal
import subprocess
import sys
import threading
import time

PROGRAMS = ["no_mqtt_server.py", "BHEE_simon_MQTT.py", "chatbot/mqtt-ai.py", "soc_plan_alarm.py"]
RESTART_DELAY_SECONDS = 30

stopping = threading.Event()
processes = {}


def forward(name, stream):
    prefix = name.rsplit("/", 1)[-1].removesuffix(".py")
    for line in stream:
        print(f"[{prefix}] {line.rstrip()}", flush=True)


def keep_running(script):
    while not stopping.is_set():
        print(f"[zagon] Zaganjam {script} ...", flush=True)
        proc = subprocess.Popen([sys.executable, "-u", script], stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
        processes[script] = proc
        forward(script, proc.stdout)
        code = proc.wait()
        if stopping.is_set():
            break
        print(f"NAPAKA [zagon] {script} se je ustavil (koda {code}); ponovni zagon čez {RESTART_DELAY_SECONDS} s.",
              flush=True)
        stopping.wait(RESTART_DELAY_SECONDS)


def stop(*_):
    stopping.set()
    for proc in processes.values():
        if proc.poll() is None:
            proc.send_signal(signal.SIGINT)  # programa ob KeyboardInterrupt počistita (SQL vrsta, MQTT)


def main():
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    threads = [threading.Thread(target=keep_running, args=(script,)) for script in PROGRAMS]
    for thread in threads:
        thread.start()
    while any(thread.is_alive() for thread in threads):
        time.sleep(1)


if __name__ == "__main__":
    main()
