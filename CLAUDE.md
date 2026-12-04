# VOC Monitor – Resin 3D Printer Enclosure

## Goal
Tell the user when the air inside the resin printer enclosure has returned to its
pre-job level (before printing, IPA washing or curing), so it is OK to open the door.
Rough estimate only, not a certified safety device. Exhaust fan runs independently
(no fan control from the Pi).

## User context
The user is a mechanical engineer, new to embedded Linux. For every step:
explain briefly what is happening and why (short "what / why" notes),
name new concepts (e.g. I2C, systemd, venv) in plain language.
Work in small steps; test after each step before continuing.

## Hardware
- Raspberry Pi Zero W v1.1 (ARMv6, 512 MB RAM, 2.4 GHz WiFi only)
- OS: Raspberry Pi OS Lite 32-bit (Debian 13 "trixie", Python 3.13), headless,
  hostname `cx-mslavoc` (mDNS `cx-mslavoc.local`), user `cx-mslavoc`, SSH key login from laptop
- WiFi: NetworkManager profile `office-wifi` (office 2.4 GHz network), DHCP address
- USB serial console enabled (dwc2 + g_serial) as fallback: Pi inner USB port → laptop COM port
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
- IDLE: rolling baseline = median VOC Index over last 10 min. Green LED on.
- JOB: VOC > baseline + 20 for 30 s, or dashboard "Start job" button
  (job type: print / wash / cure). Freeze baseline. Red LED on.
- CLEARING: VOC falling but above frozen baseline + 10. Red LED blinking.
  Estimate minutes left from exponential decay fit of last 5 min.
- DONE: VOC <= frozen baseline + 10 continuously for 3 min → green LED,
  log job (type, start, end, peak VOC, clear time), back to IDLE.
- FAULT: sensor read error or no data for 10 s → LEDs alternate,
  OLED and dashboard show SENSOR FAULT. Never show green on fault.

### Sensor algorithm
- On startup set VOC algorithm learning_time_offset_hours = 72
- Save VOC algorithm state hourly to file, restore on boot

### OLED
Status (OK TO OPEN / WAIT ~X min / FAULT), VOC vs baseline, temp/RH, Pi IP.
Update ~1x per second.

### Dashboard (Flask, port 5000, LAN only)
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
Ask before any destructive command on the Pi.
`sudo` on the Pi asks for a password: Claude cannot run sudo commands itself; give them
to the user to run in their own SSH session. Never put passwords in chat or files.
