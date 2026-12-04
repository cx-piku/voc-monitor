"""VOC monitor - Stage 2 dashboard (Flask, LAN only, READ-ONLY).

Reads what Stage 1 writes and never changes it:
  - /run/vocmon/live.json   (current values, written every second by vocmon.py)
  - ~/vocmon/data/voc.db    (10 s averages, sessions, jobs) opened read-only

Run:  ~/vocmon/.venv/bin/python ~/vocmon/web/dashboard.py
Open: http://<pi-name>.local:5000
"""
import argparse
import json
import os
import sqlite3
import time
from contextlib import closing

import yaml
from flask import Flask, jsonify, request, send_from_directory

HERE = os.path.dirname(os.path.abspath(__file__))
LIVE_PATHS = ["/run/vocmon/live.json", "/tmp/vocmon-run/live.json"]

app = Flask(__name__, static_folder=os.path.join(HERE, "static"), static_url_path="/static")
CFG = {}


def db():
    """Read-only connection: the dashboard can never modify Stage 1 data."""
    path = os.path.expanduser(CFG["storage"]["db_path"])
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2)
    con.row_factory = sqlite3.Row
    return closing(con)


@app.after_request
def no_cache(resp):
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.get("/api/live")
def live():
    for path in LIVE_PATHS:
        try:
            with open(path) as f:
                d = json.load(f)
        except (OSError, ValueError):
            continue
        d["age_s"] = round(time.time() - d["ts"], 1)
        return jsonify(d)
    return jsonify(state="OFFLINE", status="MONITOR NOT RUNNING", leds=["off", "off"])


@app.get("/api/samples")
def samples():
    """10 s averages of one session (default: the newest), optionally only after `since`."""
    session = request.args.get("session", type=int)
    since = request.args.get("since", default=0.0, type=float)
    with db() as con:
        if session is None:
            session = con.execute("SELECT max(id) FROM sessions").fetchone()[0]
        rows = con.execute(
            "SELECT ts, state, baseline, voc, nox, pm25, temp, rh FROM samples "
            "WHERE session=? AND ts>? ORDER BY ts", (session, since)).fetchall()
    return jsonify(session=session, rows=[list(r) for r in rows])


@app.get("/api/sessions")
def sessions():
    with db() as con:
        rows = con.execute("""
            SELECT s.id, s.start, s.baseline,
                   (SELECT max(ts)  FROM samples WHERE session=s.id) AS end,
                   (SELECT max(voc) FROM samples WHERE session=s.id) AS peak_voc,
                   (SELECT max(pm25) FROM samples WHERE session=s.id) AS peak_pm25,
                   (SELECT count(*) FROM jobs WHERE session=s.id)    AS jobs
            FROM sessions s ORDER BY s.id DESC LIMIT 30""").fetchall()
    return jsonify([dict(r) for r in rows])


@app.get("/api/jobs")
def jobs():
    with db() as con:
        rows = con.execute("SELECT id, session, start, end, baseline, peak_voc, clear_s "
                           "FROM jobs ORDER BY id DESC LIMIT 50").fetchall()
    return jsonify([dict(r) for r in rows])


@app.get("/api/config")
def config():
    r = CFG["rule"]
    return jsonify(clear_delta=r["clear_delta"], job_delta=r["job_delta"],
                   hard_limit=r["hard_limit"], pm25_limit=r.get("pm25_limit"),
                   nox_limit=r.get("nox_limit"), clear_hold_s=r["clear_hold_s"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="~/vocmon/config.yaml")
    ap.add_argument("--host", default="0.0.0.0")      # LAN; no port forwarding anywhere
    ap.add_argument("--port", type=int, default=5000)
    args = ap.parse_args()
    with open(os.path.expanduser(args.config)) as f:
        CFG.update(yaml.safe_load(f))
    app.run(host=args.host, port=args.port, threaded=True, debug=False)


if __name__ == "__main__":
    main()
