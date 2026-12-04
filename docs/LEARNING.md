# How this project was built – a guide for engineers new to embedded Linux

This page explains **what** we did and **why**, with analogies from mechanical engineering.
The diagrams render on GitHub and in VS Code (Markdown preview).

---

## 1. The overall workflow

Like a product development process: spec → design → prototype → test → release.

```mermaid
flowchart TD
    A["Idea<br/>tell me when it is safe to open the enclosure"] --> B["Spec<br/>CLAUDE_1.md = requirements sheet"]
    B --> C["Plan in 2 stages<br/>small, testable steps"]
    C --> S1["Stage 1: core device<br/>sensor, LEDs, OLED, log, autostart"]
    C --> S2["Stage 2: dashboard<br/>view data in the browser"]
    S1 --> T1{"Test<br/>simulated + real hardware"}
    T1 -- fails --> S1
    T1 -- passes --> G1["Git commit<br/>save a checkpoint"]
    G1 --> S2
    S2 --> T2{"Test in browser"}
    T2 -- fails --> S2
    T2 -- passes --> G2["Git commit + push to GitHub<br/>backup and history"]
    G2 --> U["Use, observe, improve<br/>e.g. green without 3 min wait, AIR label"]
    U --> G2
```

**Why two stages?** Stage 1 is the safety function (green/red). It must work on its own,
even without Wi-Fi or a browser. Stage 2 only *reads* its data. Like a machine: the
emergency stop works without the HMI screen.

---

## 2. How the hardware talks

```mermaid
flowchart LR
    SEN["SEN55 sensor<br/>VOC, NOx, PM, T, RH"] -- "I2C bus 1<br/>address 0x69" --> PI["Raspberry Pi Zero W<br/>vocmon.py"]
    PI -- "I2C bus 3<br/>address 0x3C" --> OLED["OLED screen<br/>128 x 64 pixels"]
    PI -- "GPIO18 (PWM)" --> GL["Green LED"]
    PI -- "GPIO23 (PWM)" --> RL["Red LED"]
    PI --> DB[("SQLite file<br/>voc.db")]
    PI --> LJ["live.json<br/>current values"]
    DB --> WEB["Dashboard<br/>Flask, port 5000"]
    LJ --> WEB
    WEB -- "Wi-Fi (LAN only)" --> BR["Browser on laptop/phone"]
```

---

## 3. How code gets from the laptop to the Pi (over Wi-Fi)

```mermaid
sequenceDiagram
    participant L as Laptop (VS Code / Claude)
    participant G as GitHub (personal, private)
    participant P as Pi Zero (over Wi-Fi)
    L->>L: edit file, run tests
    L->>P: scp file (secure copy over SSH)
    L->>P: ssh "sudo systemctl restart vocmon" (or reboot)
    P->>P: service restarts with new code
    L->>L: git commit (local checkpoint)
    L->>G: git push (backup + history online)
```

The Pi never needs a password stored for GitHub: the laptop is the "workshop", the Pi
is the "machine in the field". Code flows one way, laptop → Pi.

---

## 4. The logic inside the gadget (state machine)

Like a PLC sequence: each state has clear entry and exit conditions.

```mermaid
stateDiagram-v2
    [*] --> WARMUP: power on
    WARMUP --> LEARNING: sensor value has settled
    LEARNING --> IDLE: 3 min, baseline learned
    IDLE --> JOB: AIR > baseline + 20 for 30 s
    JOB --> CLEARING: value falling from its peak
    CLEARING --> JOB: rising again
    CLEARING --> IDLE: AIR <= baseline + 10, PM2.5 and NOx ok
    IDLE --> FAULT: no sensor data 10 s
    JOB --> FAULT: restart during a job (locked)
    FAULT --> [*]: power cycle
```

LEDs: WARMUP = both breathe, LEARNING = green blinks, IDLE + clean = **green on**,
JOB = red on, CLEARING = red blinks, FAULT = both alternate.

---

## 5. Glossary – the new words, in plain language

| Term | What it is | Mechanical analogy |
|---|---|---|
| **Raspberry Pi Zero W** | Small computer running Linux, with Wi-Fi and pins for electronics | The control cabinet |
| **GPIO** | General-purpose pins: the program switches them on/off (3.3 V) | Digital outputs of a PLC |
| **PWM** | Switching a pin on/off very fast; the ratio sets brightness | Like pulsing a valve to control flow; used for the "breathing" LEDs |
| **I2C** | 2-wire bus (SDA = data, SCL = clock). Many devices share it, each has an **address** | A shared hydraulic line with addressed valves; 0x69 = sensor, 0x3C = screen |
| **Software I2C (bus 3)** | A second I2C bus made from 2 normal GPIO pins | Adding a second line instead of branching the first |
| **SEN55** | Sensor module: heated metal-oxide element (VOC/NOx), laser particle counter (PM), T/RH | A measuring instrument with several gauges |
| **VOC Index / "AIR"** | Relative value: 100 = air at power-on, higher = worse | A comparator gauge zeroed at start, not an absolute gauge |
| **OLED (SSD1306)** | Small screen, 128 × 64 pixels; the Pi draws an image and sends it over I2C | A display panel on the machine |
| **Linux / Raspberry Pi OS Lite** | The operating system, without a desktop (headless) | The firmware of the control cabinet |
| **SSH** | Secure remote terminal over the network | Remote access to the machine's control panel |
| **scp** | Secure file copy over SSH | Sending a new program to the machine |
| **mDNS (`cx-mslavoc.local`)** | Find the Pi by name instead of IP address | Calling a colleague by name instead of desk number |
| **sudo** | Run a command as administrator (needs your password) | Key switch for maintenance mode |
| **systemd service** | Linux starts the program at power-on and restarts it if it crashes | Automatic restart after power failure |
| **venv** | A private folder with the Python libraries for this project | A dedicated toolbox per project |
| **config.yaml** | All thresholds in one text file, no code change needed | The parameter sheet of a machine |
| **SQLite** | A database in one single file; stores 10 s averages | The data logger / chart recorder |
| **Flask** | Small Python web server for the dashboard | The HMI screen, reachable by browser |
| **LAN** | Local network only, not the internet | The plant's internal network |
| **Git** | Saves checkpoints (commits) of all files, with history | Drawing revision control (rev A, B, C) |
| **GitHub** | Online copy of the Git history (your private repo) | The archive / PDM vault off-site |
| **commit / push** | commit = save a revision locally; push = upload it to GitHub | Release a drawing revision / file it in the vault |
| **State machine** | Program logic as clear states with transitions | A PLC step sequence (GRAFCET) |
| **Simulation test** | Fake sensor data to test the logic without hardware | Testing a control program on a simulator before the machine |

---

## 6. Tips to improve this kind of workflow

1. **Write the spec first, keep it updated.** CLAUDE_1.md is your requirements sheet;
   update it with every decision (date + reason). Next project: start from a copy.
2. **Small steps, test after each.** Change one thing, test, commit. When something
   breaks, you know which step caused it.
3. **Commit message = change note.** One line "what", optionally "why". Like an
   engineering change notice.
4. **Separate safety function from convenience.** The core (Stage 1) must work alone;
   extras (dashboard) only read. Same principle as safety PLC vs HMI.
5. **Parameters in a config file, not in code.** Tuning without programming, and the
   change is visible in Git.
6. **Test with simulated data first** (`test_logic.py`), then with real hardware.
7. **Log everything.** The SQLite data let us find the office-air problem in minutes.
8. **Keep secrets out of files and chat.** Passwords only typed at prompts; `.gitignore`
   blocks data and key files from GitHub.
9. **Keep a wiring table and photos** in the repo. Most hardware faults today were cables.
10. **Learn 10 commands by heart:** `ssh`, `scp`, `ls`, `cd`, `cat`, `nano`,
    `systemctl status`, `journalctl -u vocmon -f`, `git status`, `git log --oneline`.
11. **Next skill steps:** VS Code "Remote – SSH" extension (edit files on the Pi directly),
    GitHub Issues as a to-do list, a short `CHANGELOG.md`.
