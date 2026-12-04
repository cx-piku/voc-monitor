"""VOC monitor - Stage 1 core service.

Reads the SEN55 every second, decides when it is OK to open the resin printer
enclosure, drives the green/red LEDs and the OLED, and logs 10 s averages to SQLite.

Run:  ~/vocmon/.venv/bin/python ~/vocmon/vocmon.py [--config ~/vocmon/config.yaml]
Rough estimate only, not a certified safety device.
"""
import argparse
import json
import logging
import math
import os
import signal
import socket
import sqlite3
import statistics
import time
from collections import deque

import yaml

log = logging.getLogger("vocmon")

# ---------------------------------------------------------------- states
WARMUP, LEARNING, IDLE, JOB, CLEARING, FAULT = (
    "WARMUP", "LEARNING", "IDLE", "JOB", "CLEARING", "FAULT")


def load_config(path):
    with open(os.path.expanduser(path)) as f:
        return yaml.safe_load(f)


# ---------------------------------------------------------------- sensor
class Sensor:
    """SEN55 wrapper. read() returns a dict, None (no new data) or raises."""

    def __init__(self, device, voc_tuning=None):
        self.device = device
        self.voc_tuning = voc_tuning
        self.tx = None
        self.dev = None

    def open(self):
        from sensirion_i2c_driver import I2cConnection, LinuxI2cTransceiver
        from sensirion_i2c_sen5x import Sen5xI2cDevice
        self.close()
        self.tx = LinuxI2cTransceiver(self.device)
        self.tx.open()
        self.dev = Sen5xI2cDevice(I2cConnection(self.tx))
        self.dev.device_reset()
        time.sleep(1.1)
        log.info("SEN55 %s serial %s", self.dev.get_product_name(),
                 self.dev.get_serial_number())
        if self.voc_tuning:                   # only allowed before start_measurement
            t = self.voc_tuning
            self.dev.set_voc_tuning_parameters(
                t["index_offset"], t["learning_time_offset_hours"],
                t["learning_time_gain_hours"], t["gating_max_duration_minutes"],
                t["std_initial"], t["gain_factor"])
            log.info("VOC tuning set: %s", self.dev.get_voc_tuning_parameters())
        self.dev.start_measurement()          # starts the fan + VOC/NOx heaters

    def read(self):
        if not self.dev.read_data_ready():
            return None
        v = self.dev.read_measured_values()

        def num(x):
            return None if x is None or math.isnan(x) else float(x)

        voc = num(v.voc_index.scaled)
        return {
            "voc": voc if voc and voc > 0 else None,   # 0/nan during warm-up
            "nox": num(v.nox_index.scaled),
            "pm1": num(v.mass_concentration_1p0.physical),
            "pm25": num(v.mass_concentration_2p5.physical),
            "pm4": num(v.mass_concentration_4p0.physical),
            "pm10": num(v.mass_concentration_10p0.physical),
            "temp": num(v.ambient_temperature.degrees_celsius),
            "rh": num(v.ambient_humidity.percent_rh),
        }

    def close(self):
        try:
            if self.dev:
                self.dev.stop_measurement()
        except Exception:
            pass
        try:
            if self.tx:
                self.tx.close()
        except Exception:
            pass
        self.tx = self.dev = None


# ---------------------------------------------------------------- LEDs
def breathing(max_level, period_s, step_s):
    """Endless smooth 0 -> max_level -> 0 brightness values (sine), one per step."""
    n = max(2, int(period_s / step_s))
    while True:
        for i in range(n):
            yield max_level * (1 - math.cos(2 * math.pi * i / n)) / 2


class Leds:
    """Green/red LEDs (PWM, so brightness can be dimmed).
    Patterns: off, on, blink, alt (alternate), breathe. Never fails the service."""

    def __init__(self, green_pin, red_pin, breathe_max=0.7, breathe_period_s=3.0):
        self.pattern = None
        self.breathe_max, self.breathe_period = breathe_max, breathe_period_s
        try:
            from gpiozero import PWMLED
            self.green, self.red = PWMLED(green_pin), PWMLED(red_pin)
        except Exception as e:
            log.error("LED init failed: %s", e)
            self.green = self.red = None

    def show(self, green, red):
        """green/red: 'off' | 'on' | 'blink' | 'alt' | 'breathe'."""
        if (green, red) == self.pattern or not self.green:
            return
        self.pattern = (green, red)
        try:
            for led in (self.green, self.red):
                led.source = None                   # stop a running breathing effect
                led.off()
            if green == "breathe":                  # warm-up: both breathe together
                step = 0.04                         # 25 brightness updates per second
                self.green.source_delay = step
                self.green.source = breathing(self.breathe_max, self.breathe_period, step)
                self.red.source_delay = step / 2
                self.red.source = self.green        # red follows green exactly
                return
            if green == "alt":                       # fault: alternate
                self.green.blink(0.5, 0.5)
                time.sleep(0.5)
                self.red.blink(0.5, 0.5)
                return
            for led, mode in ((self.green, green), (self.red, red)):
                if mode == "on":
                    led.on()
                elif mode == "blink":
                    led.blink(0.5, 0.5)
        except Exception as e:
            log.error("LED error: %s", e)

    def off(self):
        try:
            if self.green:
                self.green.off()
                self.red.off()
        except Exception:
            pass


# ---------------------------------------------------------------- OLED
class Oled:
    def __init__(self, port, address):
        self.port, self.address = port, address
        self.dev = None
        self.next_retry = 0

    def _open(self):
        from luma.core.interface.serial import i2c
        from luma.oled.device import ssd1306
        self.dev = ssd1306(i2c(port=self.port, address=self.address), width=128, height=64)

    def _font(self, size):
        """Built-in scalable font (Pillow + FreeType), cached per size."""
        if not hasattr(self, "_fonts"):
            self._fonts = {}
        if size not in self._fonts:
            from PIL import ImageFont
            self._fonts[size] = ImageFont.load_default(size=size)
        return self._fonts[size]

    def _fit(self, text, max_size, max_w=126):
        """Largest font (<= max_size) in which text fits the display width."""
        for size in range(max_size, 9, -1):
            f = self._font(size)
            if f.getbbox(text)[2] <= max_w:
                return f
        return self._font(10)

    def draw_zoom(self, status, big, footer):
        """Alert layout: small status on top, high values LARGE, small footer."""
        if not self._ready():
            return
        try:
            from luma.core.render import canvas
            with canvas(self.dev) as d:
                d.text((0, 0), status, fill="white")
                top, bottom = 12, 51
                h = (bottom - top) // len(big)
                for i, text in enumerate(big):
                    f = self._fit(text, min(26, h + (4 if len(big) == 1 else 0)))
                    y = top + i * h + (h - f.getbbox(text)[3]) // 2
                    d.text((0, y), text, font=f, fill="white")
                d.text((0, 53), footer, fill="white")
        except Exception as e:
            log.warning("OLED write failed: %s", e)
            self.dev = None

    def _ready(self):
        if self.dev is None:
            if time.monotonic() < self.next_retry:
                return False
            try:
                self._open()
            except Exception as e:
                log.warning("OLED not available: %s", e)
                self.next_retry = time.monotonic() + 10
                return False
        return True

    def draw(self, lines):
        if self.dev is None:
            if time.monotonic() < self.next_retry:
                return
            try:
                self._open()
            except Exception as e:
                log.warning("OLED not available: %s", e)
                self.next_retry = time.monotonic() + 10
                return
        try:
            from luma.core.render import canvas
            with canvas(self.dev) as d:
                for i, item in enumerate(lines):
                    text, invert = item if isinstance(item, tuple) else (item, False)
                    y = i * 13
                    if invert:                       # "bad" value: white bar, dark text
                        d.rectangle((0, y, 127, y + 11), outline="white", fill="white")
                        d.text((1, y), text, fill="black")
                    else:
                        d.text((0, y), text, fill="white")
        except Exception as e:
            log.warning("OLED write failed: %s", e)
            self.dev = None


def local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))     # no packet is sent; picks the LAN interface
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "no network"


# ---------------------------------------------------------------- storage
class Store:
    """SQLite log. Every write is committed at once so a power cut loses at most 10 s."""

    def __init__(self, path):
        path = os.path.expanduser(path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS sessions(
                id INTEGER PRIMARY KEY, start REAL, baseline REAL);
            CREATE TABLE IF NOT EXISTS samples(
                ts REAL, session INTEGER, state TEXT, baseline REAL,
                voc REAL, nox REAL, pm1 REAL, pm25 REAL, pm4 REAL, pm10 REAL,
                temp REAL, rh REAL);
            CREATE TABLE IF NOT EXISTS jobs(
                id INTEGER PRIMARY KEY, session INTEGER, start REAL, end REAL,
                baseline REAL, peak_voc REAL, clear_s REAL);
        """)
        self.session = self.db.execute(
            "INSERT INTO sessions(start) VALUES(?)", (time.time(),)).lastrowid
        self.db.commit()

    def set_baseline(self, b):
        self._exec("UPDATE sessions SET baseline=? WHERE id=?", (b, self.session))

    def sample(self, ts, state, baseline, avg):
        self._exec("INSERT INTO samples VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                   (ts, self.session, state, baseline, avg.get("voc"), avg.get("nox"),
                    avg.get("pm1"), avg.get("pm25"), avg.get("pm4"), avg.get("pm10"),
                    avg.get("temp"), avg.get("rh")))

    def job(self, start, end, baseline, peak, clear_s):
        self._exec("INSERT INTO jobs(session,start,end,baseline,peak_voc,clear_s) "
                   "VALUES(?,?,?,?,?,?)", (self.session, start, end, baseline, peak, clear_s))

    def _exec(self, sql, args):
        try:
            self.db.execute(sql, args)
            self.db.commit()
        except Exception as e:
            log.error("DB write failed: %s", e)


# ---------------------------------------------------------------- logic
class Monitor:
    def __init__(self, cfg):
        self.cfg = cfg
        self.r = cfg["rule"]
        self.locked = False               # sensor restarted mid-job: no green this session
        self.now = 0.0
        self._reset()
        self.last_ok = time.monotonic()
        self.events = []                  # finished jobs for the store

    def _reset(self):
        """Fresh start: warm-up, settle, learn a new baseline."""
        self.state = WARMUP
        self.prev_state = WARMUP          # state to return to after a fault
        self.warm = []                    # (t, voc) while the VOC index ramps up
        self.baseline = None
        self.learn = []                   # VOC values during LEARNING
        self.learn_start = None
        self.above_since = None           # VOC > baseline + job_delta since
        self.clear_since = None           # VOC <= baseline + clear_delta since
        self.job_start = None
        self.peak = None
        self.peak_t = 0.0
        self.history = deque()            # (t, voc) for the decay estimate
        self.wait_min = None
        self.high = []                    # "pm25" / "nox" when at or above their limit
        self.ok = False                   # True = green LED / OK TO OPEN

    def sensor_restarted(self):
        """The SEN55 was reset: its VOC index starts again from 1 and re-learns from
        the CURRENT air. Mid-job that air is polluted, so the new index could look
        'clean' -> lock the session (never green until the gadget is restarted)."""
        if self.state in (JOB, CLEARING) or (
                self.state == FAULT and self.prev_state in (JOB, CLEARING)):
            log.error("sensor restarted during a job: locked, restart the gadget")
            self.locked = True
            self.state, self.ok = FAULT, False
        else:
            log.warning("sensor restarted: warming up and learning again")
            self._reset()

    def _settled(self, now, voc):
        """True once the VOC index has stopped ramping up after power-on/reset."""
        s = self.cfg["session"]
        self.warm.append((now, voc))
        first = self.warm[0][0]
        if now - first >= s["settle_max_s"]:
            return True
        old = [v for t, v in self.warm if t <= now - 60]
        return (now - first >= s["settle_min_s"] and bool(old)
                and abs(voc - old[-1]) <= s["settle_delta"])

    # -- called once per second with the latest reading (or None)
    def update(self, now, reading):
        self.now = now
        if self.locked:
            self.state, self.ok = FAULT, False
            return
        if reading is None:
            if now - self.last_ok > self.cfg["sensor"]["fault_timeout_s"] and self.state != FAULT:
                log.error("SENSOR FAULT: no data for %ss", self.cfg["sensor"]["fault_timeout_s"])
                self.prev_state = self.state
                self.state = FAULT
                self.ok = False
            return
        self.last_ok = now
        if self.state == FAULT:
            log.info("sensor back, resuming %s", self.prev_state)
            self.state = self.prev_state
            self.clear_since = None       # must prove clean air again after a fault
            self.ok = False

        self.high = self._high_values(reading)
        voc = reading["voc"]
        if voc is None:                   # VOC algorithm still warming up
            return
        if self.state == WARMUP:          # VOC index ramps 1 -> ~100 for 2-3 min
            if self._settled(now, voc):
                self._go(LEARNING)
                self.learn_start = now
            return

        self.history.append((now, voc))
        while self.history and now - self.history[0][0] > self.r["decay_window_s"]:
            self.history.popleft()

        if self.state == LEARNING:
            self.learn.append(voc)
            median = statistics.median(self.learn)
            elapsed = now - self.learn_start
            if elapsed >= self.cfg["session"]["learn_min_s"] and self._above(now, voc, median):
                self._freeze(median)
                self._start_job(now, voc)       # job started during learning
            elif elapsed >= self.cfg["session"]["learn_s"]:
                self._freeze(median)
                self._go(IDLE)
                # the learning period itself was pre-job air: count it as "clean"
                if self._clean(voc):
                    self.clear_since = now - self.r["clear_hold_s"]
                    self.ok = True
            return

        b = self.baseline
        # green rule: VOC <= baseline + clear_delta AND < hard_limit AND PM2.5/NOx
        # below their limits, continuously for clear_hold_s
        if self._clean(voc):
            self.clear_since = self.clear_since or now
        else:
            self.clear_since = None
        held = self.clear_since is not None and now - self.clear_since >= self.r["clear_hold_s"]

        if self.state == IDLE:
            if self._above(now, voc, b):
                self._start_job(now, voc)
        elif self.state in (JOB, CLEARING):
            if voc >= self.peak:
                self.peak, self.peak_t = voc, now
            if self.state == JOB and voc <= self.peak - self.r["clear_delta"]:
                self._go(CLEARING)
            elif self.state == CLEARING and voc >= self.peak:
                self._go(JOB)                   # rising again (new peak)
            if held:
                log.info("air clear: job %.0f s, peak %.0f", now - self.job_start, self.peak)
                self.events.append((self.job_start, now, b, self.peak, now - self.job_start))
                self._go(IDLE)
                self.above_since = None
        self.ok = self.state == IDLE and held
        self.wait_min = self._estimate(now, voc) if self.state == CLEARING else None

    def _high_values(self, reading):
        """Names of PM2.5 / NOx values at or above their limits (None = not measured yet)."""
        high = []
        for key, limit in (("pm25", "pm25_limit"), ("nox", "nox_limit")):
            v = reading.get(key)
            if v is not None and limit in self.r and v >= self.r[limit]:
                high.append(key)
        return high

    def _clean(self, voc):
        return (voc <= self.baseline + self.r["clear_delta"] and voc < self.r["hard_limit"]
                and not self.high)

    def _above(self, now, voc, ref):
        if voc > ref + self.r["job_delta"]:
            self.above_since = self.above_since or now
            return now - self.above_since >= self.r["job_hold_s"]
        self.above_since = None
        return False

    def _freeze(self, median):
        self.baseline = round(median, 1)
        log.info("baseline frozen at %.1f", self.baseline)

    def _start_job(self, now, voc):
        self.job_start, self.peak, self.peak_t, self.clear_since = now, voc, now, None
        self._go(JOB)

    def _go(self, state):
        if state != self.state:
            log.info("state %s -> %s", self.state, state)
            self.state = state

    def _estimate(self, now, voc):
        """Minutes until OK: exponential decay fit of (VOC - baseline) over last 5 min."""
        thr = self.r["clear_delta"]
        hold = self.r["clear_hold_s"] / 60
        if self.clear_since:
            return max(0.0, hold - (now - self.clear_since) / 60)
        pts = [(t, math.log(v - self.baseline)) for t, v in self.history
               if t >= self.peak_t and v - self.baseline > 1]       # falling part only
        if len(pts) < 30:
            return None
        n = len(pts)
        mt = sum(t for t, _ in pts) / n
        my = sum(y for _, y in pts) / n
        den = sum((t - mt) ** 2 for t, _ in pts)
        if den == 0:
            return None
        slope = sum((t - mt) * (y - my) for t, y in pts) / den   # 1/s, negative when falling
        if slope >= 0:
            return None
        excess = voc - self.baseline
        secs = math.log(excess / thr) / -slope if excess > thr else 0
        return min(secs / 60 + hold, 999)

    # -- what to show
    def green(self, voc):
        return (self.ok and voc is not None and voc < self.r["hard_limit"]
                and not self.high)

    def leds(self, voc):
        if self.state == FAULT:
            return "alt", "alt"
        if self.state == LEARNING:
            return "blink", "off"
        if self.green(voc):
            return "on", "off"
        if self.state == WARMUP:
            return "breathe", "breathe"         # both breathe 0-70 %
        if self.state == CLEARING:
            return "off", "blink"
        return "off", "on"                      # JOB, or IDLE above limits

    def status_text(self, voc):
        if self.state == FAULT:
            return "RESTART GADGET" if self.locked else "SENSOR FAULT"
        if self.state == WARMUP:
            return "WARM-UP..."
        if self.state == LEARNING:
            left = self.cfg["session"]["learn_s"] - (self.now - self.learn_start
                                                     if self.learn_start else 0)
            return f"LEARNING ~{max(1, math.ceil(left / 60))} min"
        if self.green(voc):
            return "OK TO OPEN"
        if self.wait_min is not None:
            if self.wait_min > 60:
                return "WAIT >60 min"
            return f"WAIT ~{math.ceil(self.wait_min)} min"
        if self.state == CLEARING:
            return "CLEARING - WAIT"
        if self.state == IDLE:
            if self.high:
                return " + ".join("PM2.5" if k == "pm25" else "NOx" for k in self.high) + " HIGH"
            if self.clear_since is not None:     # values ok again, 3 min hold running
                left = self.r["clear_hold_s"] - (self.now - self.clear_since)
                return f"WAIT ~{max(1, math.ceil(left / 60))} min"
            return "VOC HIGH - WAIT"
        return "JOB - KEEP CLOSED"


# ---------------------------------------------------------------- main loop
def fmt(x, digits=0):
    return "--" if x is None else f"{x:.{digits}f}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="~/vocmon/config.yaml")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    cfg = load_config(args.config)

    running = True

    def stop(*_):
        nonlocal running
        running = False
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    leds = Leds(cfg["leds"]["green_gpio"], cfg["leds"]["red_gpio"],
                cfg["leds"].get("breathe_max", 0.7), cfg["leds"].get("breathe_period_s", 3.0))
    oled = Oled(cfg["oled"]["i2c_port"], cfg["oled"]["address"])
    store = Store(cfg["storage"]["db_path"])
    sensor = Sensor(cfg["sensor"]["i2c_device"], cfg["sensor"].get("voc_tuning"))
    mon = Monitor(cfg)

    # Crash-restart guard. The marker lives in RAM (/run, emptied at every boot):
    # a program restart within the same power-on that interrupted a job must NOT
    # re-learn the polluted air as "clean". A real power-on starts fresh.
    marker = os.path.join(os.environ.get("RUNTIME_DIRECTORY", "/tmp/vocmon-run"), "state")
    os.makedirs(os.path.dirname(marker), exist_ok=True)
    try:
        with open(marker) as f:
            if f.read().strip() in (JOB, CLEARING, "LOCKED"):
                log.error("restarted during a job (same power-on): locked")
                mon.locked = True
    except FileNotFoundError:
        pass
    marked = None
    live_path = os.path.join(os.path.dirname(marker), "live.json")

    leds.show("breathe", "breathe")
    oled.draw(["VOC monitor", "starting...", "", "", local_ip()])

    interval = cfg["sensor"]["read_interval_s"]
    avg_s = cfg["storage"]["average_s"]
    buf, buf_start = [], time.monotonic()
    sensor_ok, next_reinit = False, 0.0
    last, ip, ip_at = {}, local_ip(), 0.0
    saved_baseline, opened_once = None, False

    while running:
        t0 = time.monotonic()
        reading = None
        if not sensor_ok and t0 >= next_reinit:
            try:
                sensor.open()
                sensor_ok = True
                if opened_once:
                    mon.sensor_restarted()    # device_reset restarts the VOC index
                opened_once = True
            except Exception as e:
                log.error("sensor init failed: %s", e)
                next_reinit = t0 + cfg["sensor"]["reinit_interval_s"]
        if sensor_ok:
            try:
                reading = sensor.read()
            except Exception as e:
                log.error("sensor read failed: %s", e)
                sensor.close()
                sensor_ok = False
                next_reinit = t0 + cfg["sensor"]["reinit_interval_s"]

        mon.update(t0, reading)
        mark = "LOCKED" if mon.locked else (
            mon.prev_state if mon.state == FAULT else mon.state)
        if mark != marked:
            try:
                with open(marker, "w") as f:
                    f.write(mark)
                marked = mark
            except OSError as e:
                log.error("marker write failed: %s", e)
        if reading:
            last = reading
            buf.append(reading)
        if mon.state == FAULT:
            last = {}
        if mon.baseline is not None and mon.baseline != saved_baseline:
            store.set_baseline(mon.baseline)
            saved_baseline = mon.baseline
        for ev in mon.events:
            store.job(*[time.time() - (t0 - x) if i < 2 else x for i, x in enumerate(ev)])
        mon.events.clear()

        # 10 s averages -> SQLite
        if t0 - buf_start >= avg_s:
            if buf:
                avg = {}
                for k in buf[0]:
                    vals = [r[k] for r in buf if r[k] is not None]
                    avg[k] = round(sum(vals) / len(vals), 2) if vals else None
                store.sample(time.time(), mon.state, mon.baseline, avg)
            buf, buf_start = [], t0

        # outputs
        voc = last.get("voc")
        leds.show(*mon.leds(voc))
        if t0 - ip_at > 30:
            ip, ip_at = local_ip(), t0
        base = fmt(mon.baseline) if mon.baseline is not None else (
            fmt(statistics.median(mon.learn)) + "*" if mon.learn else "--")
        r = cfg["rule"]
        voc_high = voc is not None and (voc >= r["hard_limit"] or (
            mon.baseline is not None and voc > mon.baseline + r["clear_delta"]))
        pm_high, nox_high = "pm25" in mon.high, "nox" in mon.high
        if (pm_high or nox_high) and mon.state != FAULT:
            # a value above its safe limit: show it zoomed (large font)
            big = ([f"PM2.5 {fmt(last.get('pm25'), 1)}"] if pm_high else []) + \
                  ([f"NOx {fmt(last.get('nox'))}"] if nox_high else [])
            oled.draw_zoom(mon.status_text(voc), big,
                           f"VOC {fmt(voc)}  {fmt(last.get('temp'), 1)} C")
        else:
            oled.draw([
                mon.status_text(voc),
                f"VOC {fmt(voc)}  base {base}",
                f"PM2.5 {fmt(last.get('pm25'), 1)}  NOx {fmt(last.get('nox'))}",
                f"{fmt(last.get('temp'), 1)} C   {fmt(last.get('rh'))} %RH",
                f"{time.strftime('%H:%M')} {ip}",
            ])

        # live snapshot in RAM (/run) for live.py and later the dashboard
        try:
            live = dict(last, ts=time.time(), state=mon.state, status=mon.status_text(voc),
                        leds=mon.leds(voc), baseline=mon.baseline, peak=mon.peak,
                        wait_min=mon.wait_min, ip=ip, session=store.session,
                        high=mon.high + (["voc"] if voc_high else []),
                        limits={"pm25": r["pm25_limit"], "nox": r["nox_limit"],
                                "voc_hard": r["hard_limit"], "clear_delta": r["clear_delta"]})
            tmp = live_path + ".tmp"
            with open(tmp, "w") as f:
                json.dump(live, f)
            os.replace(tmp, live_path)          # atomic: readers never see half a file
        except Exception as e:
            log.debug("live write failed: %s", e)

        time.sleep(max(0.0, interval - (time.monotonic() - t0)))

    log.info("stopping")
    sensor.close()
    leds.off()
    oled.draw(["VOC monitor", "STOPPED", "", "", ""])


if __name__ == "__main__":
    main()
