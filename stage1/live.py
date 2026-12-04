"""Live terminal view of the running VOC monitor. Read-only, changes nothing.

From the laptop (PowerShell):
    ssh -t cx-mslavoc@cx-mslavoc.local "~/vocmon/.venv/bin/python ~/vocmon/live.py"
Quit with Ctrl+C.
Colours: green = within limit, red = too high (also switches the red LED).
"""
import json
import os
import sys
import time

PATHS = ["/run/vocmon/live.json", "/tmp/vocmon-run/live.json"]
LED_TEXT = {"off": "  .  ", "on": " ON  ", "blink": "BLINK", "alt": " ALT ", "breathe": "BRTH "}
GREEN, RED, YELLOW, MAGENTA, GREY, RESET = (
    "\033[1;32m", "\033[1;31m", "\033[1;33m", "\033[1;35m", "\033[90m", "\033[0m")


def num(x, width, d=0):
    return " " * (width - 2) + "--" if x is None else f"{x:{width}.{d}f}"


def coloured(text, high, valid=True):
    if not valid:
        return GREY + text + RESET
    return (RED if high else GREEN) + text + RESET


def main():
    print("VOC monitor - live view (Ctrl+C to quit)   AIR = air index (VOC), 100 = air at power-on; green = ok, red = too high\n")
    print(" time     status              AIR  base  peak  PM2.5  NOx   temp    RH   green  red")
    last_ts = None
    while True:
        path = next((p for p in PATHS if os.path.exists(p)), None)
        if not path:
            print("\rservice not running (no live.json)        ", end="", flush=True)
            time.sleep(2)
            continue
        try:
            with open(path) as f:
                d = json.load(f)
        except (OSError, ValueError):
            time.sleep(0.5)
            continue
        if d["ts"] != last_ts:
            last_ts = d["ts"]
            high = d.get("high", [])
            stale = time.time() - d["ts"] > 5
            status = "NO UPDATE" if stale else d["status"]
            if status in ("SENSOR FAULT", "RESTART GADGET", "NO UPDATE"):
                scol = MAGENTA
            elif d["leds"][0] == "on":
                scol = GREEN
            elif d["leds"][1] in ("on", "blink"):
                scol = RED
            else:
                scol = YELLOW                       # warm-up / learning
            measuring = d["state"] not in ("WARMUP",)
            g, r = (LED_TEXT.get(x, x) for x in d["leds"])
            print(f" {time.strftime('%H:%M:%S', time.localtime(d['ts']))} "
                  f"{scol}{status:<18}{RESET} "
                  f"{coloured(num(d.get('voc'), 4), 'voc' in high, measuring)} "
                  f"{num(d.get('baseline'), 5)} {num(d.get('peak'), 5)} "
                  f"{coloured(num(d.get('pm25'), 6, 1), 'pm25' in high)} "
                  f"{coloured(num(d.get('nox'), 4), 'nox' in high)} "
                  f"{num(d.get('temp'), 6, 1)}C {num(d.get('rh'), 4)}%  {g}  {r}")
        time.sleep(1)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
