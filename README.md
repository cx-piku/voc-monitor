# VOC Monitor for a resin (MSLA) printer enclosure

A Raspberry Pi Zero W with a Sensirion SEN55 sensor tells you when the air inside the
printer enclosure is back to its pre-print level, so it is OK to open the door.

> Rough estimate only, **not a certified safety device**. Keep using gloves and ventilation.

New to embedded Linux? See [docs/LEARNING.md](docs/LEARNING.md) for diagrams and a glossary.

## How a session works

1. Switch the gadget on in the **closed** enclosure, printer off. Wait ~7 min.
2. Both LEDs breathe (warm-up), then green blinks (learning the clean air), then green is on.
3. Start the print. Red turns on when the air gets worse.
4. Open the enclosure only when the green LED is **steadily on**.

| Green LED | Red LED | Meaning | OLED |
|---|---|---|---|
| breathing | breathing | Warm-up (VOC Index ramps 1 → ~100) | WARM-UP... |
| blinking | off | Learning the clean air, do not start yet | LEARNING ~X min |
| **on** | off | Air clean: OK to open | OK TO OPEN |
| off | **on** | Print running / value too high | JOB - KEEP CLOSED / PM2.5 HIGH / NOx HIGH |
| off | blinking | Air clearing | WAIT ~X min |
| alternating | alternating | Sensor fault, never safe | SENSOR FAULT / RESTART GADGET |

**Green rule** (all, immediately, no hold time): VOC Index ≤ baseline + 10 and < 150,
PM2.5 < 15 µg/m³ (WHO 2021), NOx Index < 20. All limits are in `stage1/config.yaml`.
PM2.5 or NOx above the limit are shown in large font on the OLED.

The OLED and dashboard call the VOC Index **"AIR" / "Air index (VOC)"**: a relative
air-quality change indicator (100 = air at power-on, higher = worse), not a VOC
concentration and not a standardised AQI.

## Dashboard (Stage 2)

Open `http://<host>.local:5000` in a browser on the same network (office LAN only,
no internet needed). Read-only: it never changes the monitor or its data.

- Status badge + LED mirror, "keep exhaust ON" banner during a print/clearing
- Tiles: VOC (with baseline/peak), PM2.5, NOx (red when above limit), temperature, humidity
- Live VOC chart with baseline, green zone and hard limit; PM2.5 and temperature/humidity charts
- Session list (click to view an older session) and job list (time until air was clean)

Install: `stage2/dashboard.py` + `stage2/static/` → `~/vocmon/web/`, then the
`vocmon-web.service` unit like Stage 1 (runs at lower CPU priority than Stage 1).

## Hardware

- Raspberry Pi Zero W v1.1, Raspberry Pi OS Lite 32-bit
- Sensirion SEN55 on I2C bus 1 (address 0x69), 5 V
- SSD1306 0.96" OLED on software I2C bus 3 (GPIO5/6, address 0x3C), 3.3 V
- Green LED on GPIO18, red LED on GPIO23, each with 330 Ω

| Pin | Signal | Device |
|---|---|---|
| 2 | 5V | SEN55 VDD |
| 3 | SDA (bus 1) | SEN55 SDA |
| 5 | SCL (bus 1) | SEN55 SCL |
| 6 | GND | SEN55 GND |
| 9 | GND | SEN55 SEL (selects I2C) |
| 17 | 3.3V | OLED VDD |
| 25 | GND | OLED GND |
| 29 | GPIO5 | OLED SDA |
| 31 | GPIO6 | OLED SCK |
| 12 | GPIO18 | Green LED + (via 330 Ω) |
| 14 | GND | Green LED − |
| 16 | GPIO23 | Red LED + (via 330 Ω) |
| 20 | GND | Red LED − |

## Files

| Path | What |
|---|---|
| `stage1/vocmon.py` | The service: sensor, state machine, LEDs, OLED, SQLite log |
| `stage1/config.yaml` | All thresholds and pins |
| `stage1/vocmon.service` | systemd unit (autostart at power-on) |
| `stage1/live.py` | Live terminal view (read-only) |
| `stage1/test_logic.py` | Simulated sessions, no hardware needed |
| `pi-setup/setup-i2c.sh` | Enables I2C bus 1 and software bus 3 |
| `pi-setup/hw_test.py` | Quick hardware check (SEN55 + OLED) |

## Setup on a fresh Pi

```bash
sudo bash pi-setup/setup-i2c.sh && sudo reboot
sudo apt install -y python3-pil python3-flask python3-cbor2
mkdir -p ~/vocmon && python3 -m venv --system-site-packages ~/vocmon/.venv
~/vocmon/.venv/bin/pip install -r stage1/requirements.txt
cp stage1/*.py stage1/config.yaml stage1/vocmon.service ~/vocmon/
sudo cp ~/vocmon/vocmon.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now vocmon
```

Check: `/usr/sbin/i2cdetect -y 1` → `69`, `/usr/sbin/i2cdetect -y 3` → `3c`.

## Everyday commands

```bash
ssh -t <user>@<host>.local "~/vocmon/.venv/bin/python ~/vocmon/live.py"   # live view
ssh <user>@<host>.local "journalctl -u vocmon -f"                         # service log
~/vocmon/.venv/bin/python ~/vocmon/test_logic.py                          # logic tests
```

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| LEDs alternate, `SENSOR FAULT` | SEN55 cable loose (SDA/SCL), check `i2cdetect -y 1` |
| `RESTART GADGET` | Sensor or program restarted during a print: power-cycle with clean air |
| OLED blank | Check pins 29/31 (SDA/SCK swapped?), `i2cdetect -y 3` |
| Red right after start | Normal: warm-up and learning take ~7 min |
| Never green | Office air above limits? See `live.py` which value is red |
