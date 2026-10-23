import sys
 
import consumption

DEVICE = "Marsigroup"
FORECAST_DEVICE = DEVICE
 
KEYS = {
    "grid_power": "P_prag_kW",
    "battery_power": "P_HEE_kW",
    "solar_power": "P_SE_kW",
}
 
 
def main():
    if DEVICE == "IME_NAPRAVE":
        print("NAPAKA: v consumption2.py najprej vpiši DEVICE (ime naprave).", file=sys.stderr)
        sys.exit(1)
 
    missing = set(consumption.SOURCES) - set(KEYS)
    if missing:
        print(f"NAPAKA: v KEYS manjkajo viri {sorted(missing)} iz consumption.SOURCES.", file=sys.stderr)
        sys.exit(1)
 
    consumption.SOURCES = {label: (DEVICE, KEYS[label]) for label in consumption.SOURCES}
 
    if "--tb-device" not in sys.argv:
        sys.argv += ["--tb-device", FORECAST_DEVICE]
 
    consumption.main()
 
 
if __name__ == "__main__":
    try:
        main()
    except (consumption.psycopg2.Error, ValueError) as exc:
        print(f"NAPAKA: {exc}", file=sys.stderr)
        sys.exit(1)