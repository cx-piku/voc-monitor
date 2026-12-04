# VOC Monitor – Resin 3D Printer Enclosure

## Goal
Tell the user when the air inside the resin printer enclosure has returned to its
pre-job level (before printing, IPA washing or curing), so it is OK to open the door.
Rough estimate only, not a certified safety device. Exhaust fan runs independently
(no fan control from the Pi).

## Usage pattern (decided 2026-12-04)
Not a 24/7 device. Each session is short:
1. Power on the gadget (power supply), wait ~5–10 min: warm-up + learn pre-job baseline.
2. Start the resin print / wash / cure. Gadget shows readings and red LED.
3. Open the MSLA enclosure ONLY when the green LED is on.
4. ~10 min later the gadget is switched off (often by cutting power).
Consequences: no long-term VOC algorithm learning, no hourly state save; baseline is
learned fresh every session; code and SQLite must survive sudden power loss.
Dashboard (Stage 2) is also only used during such a session. No printer status checks.

## Green/red rule (decided: "baseline + hard limit")
GREEN as soon as (no hold time, decided 2026-12-04): VOC Index <= baseline + 10 AND VOC Index < 150
AND PM2.5 < 15 µg/m3 (WHO 2021 24 h guideline) AND NOx Index < 20 (1 = normal).
Otherwise RED. Warm-up, learning and sensor fault are never green.
Displayed as "AIR" (OLED) / "Air index (VOC)" (dashboard): relative, NOT an AQI.
OLED is monochrome: PM2.5/NOx over a limit are shown zoomed (large font); live.py shows colours.
SEN55 gives a VOC Index (relative), not TVOC in ppb/mg/m3; there is no datasheet
"safe" value, so the rule compares against the pre-job air of the same session.

## Project stages
1. Stage 1 – Hardware + core service: SEN55 measuring (fan running), LEDs,
   OLED showing status, VOC Index and essentials, SQLite log, systemd autostart.
   No web server in Stage 1. Done = works standalone after power cycle.
2. Stage 2 – Local dashboard: Flask on the Pi reading the Stage 1 SQLite file.
   Must not change Stage 1 behaviour.

## Safety boundaries
- Work only on the Pi and this project's own files.
- On the laptop: do not install software, change settings, or touch other
  folders, OneDrive/Google Drive or credentials. Laptop = SSH client + browser only.
- The Pi is a dedicated device and may be reflashed; still ask before
  destructive commands (rm -rf, reflash, disk ops).
- Dashboard LAN only: no port forwarding, no cloud services, no telemetry.

## User context
The user is a mechanical engineer, new to embedded Linux. For every step:
explain briefly what is happening and why (short "what / why" notes),
name new concepts (e.g. I2C, systemd, venv) in plain language.
Work in small steps; test after each step before continuing.

## Hardware
- Raspberry Pi Zero W v1.1 (ARMv6, 512 MB RAM, 2.4 GHz WiFi only)
- OS: Raspberry Pi OS Lite 32-bit (Debian 13 trixie, Python 3.13), headless,
  hostname `cx-mslavoc` (`cx-mslavoc.local`), user `cx-mslavoc`, SSH key login from laptop
- Project on the Pi: `~/vocmon`, venv `~/vocmon/.venv` (--system-site-packages;
  Pillow, Flask, cbor2 from apt; sensirion + luma.oled from pip)
- `sudo` needs the user's password: Claude gives sudo commands to the user to run.
  Never put passwords in chat or files.
- Sensirion SEN55-SDN-T (VOC Index, NOx Index, PM1/2.5/4/10, temperature, RH)
  - I2C bus 1, address 0x69, supply 5 V
  - Outputs VOC Index (1–500, 100 = learned baseline), NOT ppb
- SSD1306 0.96" OLED 128x64, I2C bus 3 (software I2C), address 0x3C, supply 3.3 V
- Green LED on BCM GPIO18, red LED on BCM GPIO23, each with 330 Ω series resistor
- No buzzer, no fan MOSFET

## Wiring (physical pin → signal), one wire per pin
| Pin | Signal | Device |
|---|---|---|
| 2 | 5V | SEN55 VDD |
| 3 | SDA (bus 1) | SEN55 SDA |
| 5 | SCL (bus 1) | SEN55 SCL |
| 6 | GND | SEN55 GND |
| 9 | GND | SEN55 SEL (selects I2C) |
| 17 | 3.3V | OLED VDD |
| 25 | GND | OLED GND |
| 29 | BCM GPIO5, SDA (bus 3) | OLED SDA |
| 31 | BCM GPIO6, SCL (bus 3) | OLED SCK |
| 12 | BCM GPIO18 | Green LED anode (via 330 Ω) |
| 14 | GND | Green LED cathode |
| 16 | BCM GPIO23 | Red LED anode (via 330 Ω) |
| 20 | GND | Red LED cathode |

## System config
- I2C bus 1 enabled via raspi-config
- `/boot/firmware/config.txt`: `dtoverlay=i2c-gpio,bus=3,i2c_gpio_sda=5,i2c_gpio_scl=6`
- Expected: `i2cdetect -y 1` → 69, `i2cdetect -y 3` → 3c

## Software requirements
- Python in a venv; keep dependencies light (ARMv6, slow pip builds; avoid numpy/pandas)
- Libraries: sensirion-i2c-sen5x, sensirion-i2c-driver, luma.oled (port=3), gpiozero, flask
- Read SEN55 every 1 s; store 10 s averages in SQLite

### State machine (all values in config.yaml)
- WARMUP: until SEN55 delivers a VOC Index (~1 min). Red LED on.
- LEARNING: baseline = median VOC Index over the first 5 min. Green LED blinking
  ("do not start the job yet"). If VOC rises during learning (>= 60 s data), freeze early → JOB.
- IDLE: baseline frozen for the session. Green LED on (if VOC < hard limit).
- JOB: VOC > baseline + 20 for 30 s, or dashboard "Start job" button
  (job type: print / wash / cure). Freeze baseline. Red LED on.
- CLEARING: VOC falling but above frozen baseline + 10. Red LED blinking.
  Estimate minutes left from exponential decay fit of last 5 min.
- DONE: VOC <= frozen baseline + 10 (clear_hold_s, now 0 = immediately) → green LED,
  log job (type, start, end, peak VOC, clear time), back to IDLE.
- FAULT: sensor read error or no data for 10 s → LEDs alternate,
  OLED and dashboard show SENSOR FAULT. Never show green on fault.

### Sensor algorithm
- Default Sensirion VOC algorithm; fresh start every session (short sessions,
  so no state save/restore)

### OLED (Stage 1)
Line 1 status: WARM-UP / OK TO OPEN / JOB / WAIT ~X min / SENSOR FAULT
Line 2: VOC Index + frozen/rolling baseline
Line 3: PM2.5 µg/m³ + NOx Index
Line 4: temperature °C + RH %
Line 5: clock + Pi IP (small)
Update ~1x per second.

### Dashboard (Stage 2, Flask, port 5000, LAN only)
Implemented first as READ-ONLY (stage2/): reads /run/vocmon/live.json and the SQLite
file opened with mode=ro; own canvas charts instead of Chart.js (no internet/CDN).
"Start job" button and editable config are NOT built yet (they would change Stage 1).
Deployed to ~/vocmon/web, unit vocmon-web.service (Nice=10).
Original plan:
Status badge, live VOC vs baseline chart, 24 h history (Chart.js), PM, temp/RH,
job history table, editable config, "Start job" button,
reminder "Keep exhaust ON" during JOB/CLEARING.

### Service
systemd unit, auto-start on boot, restart on failure.

## Deliverables
Source code, config.yaml, requirements.txt, systemd unit,
README with setup, wiring and troubleshooting.

## Workflow
Claude Code runs on the laptop. Deploy to the Pi over SSH (cx-mslavoc@cx-mslavoc.local).
Code lives in this folder (`stage1/`, later `stage2/`); optional private repo on the
user's PERSONAL GitHub. Never touch company GitHub, company drives or infrastructure.
Ask before any destructive command on the Pi.
