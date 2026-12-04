"""Offline test of the state machine with simulated sessions (no hardware needed).

Run on the Pi:  ~/vocmon/.venv/bin/python ~/vocmon/test_logic.py
"""
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import vocmon  # noqa: E402

cfg = vocmon.load_config(os.path.join(HERE, "config.yaml"))
PRINT_START, PRINT_END = 900, 1300


def voc_at(t):
    """Measured-like curve: warm-up (no value), ramp 1 -> 100, clean air, print, clearing."""
    if t < 50:
        return None
    if t < PRINT_START:
        ramp = 1 + 99 * (1 - math.exp(-(t - 50) / 40))     # like the real SEN55 ramp
        return ramp + 3 * math.sin(t / 20)
    if t < PRINT_END:
        return 100 + 160 * (1 - math.exp(-(t - PRINT_START) / 60))
    return 102 + 158 * math.exp(-(t - PRINT_END) / 240)


def run(name, restart_at=None, dropout=None, verbose=True, extra=None):
    """extra(t) -> dict of additional readings, e.g. {"pm25": 40}."""
    print(f"\n=== {name}")
    m = vocmon.Monitor(cfg)
    m.last_ok = 0
    last, green_times, ramp_green = None, [], False
    for t in range(0, 4000):
        if restart_at and t == restart_at:
            m.sensor_restarted()
        if dropout and dropout[0] <= t < dropout[1]:
            reading = None
        else:
            v = voc_at(t)
            if restart_at and t >= restart_at:        # after a reset the index re-ramps
                v = None if t < restart_at + 50 else min(v, 1 + 99 * (1 - math.exp(-(t - restart_at - 50) / 40)))
            reading = {"voc": v, "pm25": 5.0, "nox": 1.0}
            if extra:
                reading.update(extra(t))
        m.update(float(t), reading)
        v = reading["voc"] if reading else None
        key = (m.state, m.leds(v))
        if key != last and verbose:
            print(f"t={t:5d}s VOC={'--' if v is None else round(v):>3} {m.state:9s} "
                  f"LED(g,r)={m.leds(v)} OLED='{m.status_text(v)}' base={m.baseline}")
        last = key
        if m.green(v):
            green_times.append(t)
            if t < 250:          # VOC index still ramping (ends ~200 s)
                ramp_green = True
    return m, green_times, ramp_green


# 1) normal session
m, g, ramp_green = run("normal session (with 15 s data gap during clearing)", dropout=(1400, 1415))
assert not ramp_green, "green during warm-up ramp"
assert m.baseline and 95 < m.baseline < 105, f"baseline wrong: {m.baseline}"
assert any(PRINT_START - 150 < t < PRINT_START for t in g), "not green before the print"
assert not any(PRINT_START + 40 < t < PRINT_END + 300 for t in g), "green during print"
after = [t for t in g if t > PRINT_END]
assert after, "never green after the print"
print(f"PASS normal: baseline {m.baseline}, green again {(after[0] - PRINT_END) / 60:.1f} min after print end")

# 2) sensor reset while clearing -> must never go green again in this session
m, g, _ = run("sensor reset during clearing", restart_at=1500)
assert not [t for t in g if t >= 1500], "went green after a mid-job sensor reset"
print("PASS reset-in-job: locked, status:", m.status_text(None))

# 3) sensor reset before the job -> re-learns, still works
m, g, _ = run("sensor reset before the job", restart_at=300, verbose=False)
assert m.baseline and 95 < m.baseline < 105, f"baseline wrong after relearn: {m.baseline}"
print("PASS reset-before-job: relearned baseline", m.baseline)

# 4) PM2.5 spike (60 s at 40 ug/m3) and NOx spike (60 s at 50) in clean air -> red, then green
spikes = {"pm25": (600, 660, 40.0), "nox": (1100 + 1500, 1160 + 1500, 50.0)}
for key, (s, e, val) in spikes.items():
    m, g, _ = run(f"{key} spike", verbose=True,
                  extra=lambda t, k=key, s=s, e=e, val=val: {k: val} if s <= t < e else {})
    assert not [t for t in g if s <= t < e], f"green during {key} spike"
    back = [t for t in g if t >= e]
    assert back and back[0] >= e + cfg["rule"]["clear_hold_s"] - 1, f"{key}: green too early"
    print(f"PASS {key} spike: red during spike, green again {(back[0] - e) / 60:.1f} min after it")
