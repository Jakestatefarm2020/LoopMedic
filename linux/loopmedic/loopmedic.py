#!/usr/bin/env python3
"""
LoopMedic for Linux - by Jake, (c) 2026

Powers the PC off if the AIO pump stops or the CPU overheats.

Runs as root from systemd (loopmedic.service). Reads fan speeds and the CPU
temperature straight from the kernel (/sys/class/hwmon) - no extra driver.
Only the Python standard library is used, so protection never depends on the
tray app or any package.

Every poll it writes /run/loopmedic/status.json (read by the tray app) and reads
small request files from /var/lib/loopmedic/control (pause / test / cancel /
poweroff / tray heartbeat). Those are only ever parsed as dates - never run.

On a trip it arms a systemd timer (loopmedic-poweroff.timer) that forces a
power-off when the countdown ends. The timer is its own unit, so it fires even
if this program crashes. A countdown thread here is the backup for the timer.
systemd restarts this program within a second if it exits, and its watchdog
(WatchdogSec) restarts it if it stops checking in for 30 s.

Important events also go to the system journal with a priority
(journalctl -t loopmedic -p warning) - the Linux side of Windows' Event Viewer.

Test switches:
  --dry-run               never power off; log what would happen
  --once                  print the sensors once and exit
  --simulate-pump N       pretend the pump reads N rpm
  --simulate-healthy S    ...but read a healthy 2400 rpm for the first S seconds
  --simulate-stall N      freeze one check for N extra seconds
  --simulate-sleep N      pretend the PC slept N seconds (at --simulate-sleep-at S, default 10)
  --duration N            stop after N seconds
  --selftest-interval-hours H, --selftest-min-uptime S, --fake-selftest-fail FILE
  --test-mail             send one test email with mail.json now, and exit (0 = sent)
"""
import argparse
import base64
import glob
import hashlib
import hmac
import json
import math
import os
import re
import shutil
import smtplib
import socket
import ssl
import stat
import subprocess
import sys
import signal
import tarfile
import threading
import time
from datetime import datetime, timedelta
from email.message import EmailMessage

VERSION = "2.5.2"
GPU_CHIPS = {"amdgpu", "radeon", "nouveau", "nvidia", "i915", "xe"}
CPU_CHIPS = ("k10temp", "zenpower", "coretemp")
TIMER_UNIT = "loopmedic-poweroff"
# Flush what we can (max 5 s), then power off at once without stopping services:
# like holding the power button, minus most of the data-loss risk.
POWEROFF_CMD = "timeout 5 sync; systemctl poweroff -ff || echo o > /proc/sysrq-trigger"


# ----------------------------------------------------------------- helpers
def natural_key(s):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)]


def read_text(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return None


def now_iso():
    return datetime.now().astimezone().isoformat()


def to_iso(dt):
    return dt.astimezone().isoformat() if dt else None


def parse_when(s):
    """ISO-8601 date -> naive local datetime, or None. Accepts .NET ('o') and Python styles."""
    if not isinstance(s, str):
        return None
    m = re.match(r"^\s*(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2})(\.\d+)?(Z|[+-]\d{2}:?\d{2})?\s*$", s)
    if not m:
        return None
    base, frac, tz = m.groups()
    txt = base.replace(" ", "T")
    if frac:
        txt += "." + (frac[1:] + "000000")[:6]
    if tz:
        txt += "+00:00" if tz == "Z" else (tz if ":" in tz else tz[:3] + ":" + tz[3:])
    try:
        dt = datetime.fromisoformat(txt)
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone().replace(tzinfo=None)
    return dt


# ----------------------------------------------------------------- sensors
class Sensor:
    def __init__(self, sid, chip, kind, chan, label, path):
        self.id, self.chip, self.kind, self.chan, self.label, self.path = sid, chip, kind, chan, label, path

    def read(self):
        v = read_text(self.path)
        if v is None:
            return None
        try:
            x = float(v)
        except ValueError:
            return None
        if self.kind == "temp":
            x /= 1000.0
        return round(x, 1)


def scan_sensors(sysfs="/sys"):
    """Every fan and temperature the kernel exposes. IDs use the chip's device path,
    which stays the same across boots (the hwmonN numbers do not)."""
    out = []
    for d in sorted(glob.glob(os.path.join(sysfs, "class", "hwmon", "hwmon*")), key=natural_key):
        chip = read_text(os.path.join(d, "name")) or "unknown"
        real = os.path.realpath(d).replace("\\", "/")
        dev = re.sub(r"/(hwmon/)?hwmon\d+$", "", real)
        if not dev or dev == real or dev.endswith("/class"):
            dev = chip
        for kind, pattern in (("fan", "fan*_input"), ("temp", "temp*_input")):
            for p in sorted(glob.glob(os.path.join(d, pattern)), key=natural_key):
                chan = os.path.basename(p)[: -len("_input")]
                n = re.sub(r"\D", "", chan)
                label = read_text(os.path.join(d, chan + "_label"))
                if not label:
                    label = f"Fan #{n}" if kind == "fan" else f"{chip} temp{n}"
                out.append(Sensor(f"{dev}|{chan}", chip, kind, chan, label, p))
    return out


def fan_sensors(sensors):
    return [s for s in sensors if s.kind == "fan" and s.chip not in GPU_CHIPS]


def find_cpu_temp(sensors):
    for chip, label in (("k10temp", "Tctl"), ("zenpower", "Tctl"), ("k10temp", "Tdie"), ("coretemp", "Package id 0")):
        for s in sensors:
            if s.kind == "temp" and s.chip == chip and s.label == label:
                return s
    for s in sensors:
        if s.kind == "temp" and s.chip in CPU_CHIPS:
            return s
    return None


def cpu_model(proc="/proc"):
    txt = read_text(os.path.join(proc, "cpuinfo")) or ""
    m = re.search(r"^model name\s*:\s*(.+)$", txt, re.M)
    return m.group(1).strip() if m else ""


def board_name(sysfs="/sys"):
    v = read_text(os.path.join(sysfs, "class", "dmi", "id", "board_vendor")) or ""
    n = read_text(os.path.join(sysfs, "class", "dmi", "id", "board_name")) or ""
    return (v + " " + n).strip()


# ----------------------------------------------------------------- plumbing
class Log:
    def __init__(self, path):
        self.path = path
        if path:
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)
            except OSError:
                pass

    def __call__(self, text, prio=None):
        """prio = syslog level for the journal (2 crit, 3 err, 4 warning, 6 info); None = normal line."""
        line = f"{datetime.now():%Y-%m-%d %H:%M:%S}  {text}"
        print((f"<{prio}>" if prio is not None else "") + line, flush=True)
        if not self.path:
            return
        try:
            if os.path.exists(self.path) and os.path.getsize(self.path) > 1_000_000:
                os.replace(self.path, self.path + ".old")
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
            os.chmod(self.path, 0o644)
        except OSError:
            pass


def write_status(path, st):
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(st, f, separators=(",", ":"))
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except OSError:
        pass


def read_control_json(ctl_dir, name):
    """(dict, stat) from a small JSON request file, or None.
    The control folder is user-writable: no symlinks, regular files only, max 4 KB."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(os.path.join(ctl_dir, name), flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > 4096:
            return None
        data = os.read(fd, 4096)
    except OSError:
        return None
    finally:
        os.close(fd)
    try:
        j = json.loads(data.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError):
        return None
    return (j, st) if isinstance(j, dict) else None


def read_control(ctl_dir, name, field):
    """(date, file write time) from a small JSON request file, or None. Dates only."""
    r = read_control_json(ctl_dir, name)
    val = parse_when(r[0].get(field)) if r else None
    if val is None:
        return None
    return val, datetime.fromtimestamp(r[1].st_mtime)


def control_for_trip(ctl_dir, name, trip_id):
    """True if cancel.json / poweroff.json names this trip (the tripId the tray copied from status.json) and
    isn't dated more than 5 s ahead. Without this, a request dated in the future (a clock that was ahead when
    Cancel was pressed, a time change, or a hand-made file) would cancel later, real trips."""
    if not trip_id:
        return False
    r = read_control_json(ctl_dir, name)
    if not r or r[0].get("tripId") != trip_id:
        return False
    at = parse_when(r[0].get("at"))
    return at is not None and at <= datetime.now() + timedelta(seconds=5)


def read_control_date(ctl_dir, name, field):
    r = read_control(ctl_dir, name, field)
    return r[0] if r else None


def load_cpu_limits(path):
    """cpu-limits.json -> (fallback trip C, [(compiled regex, entry dict)]). Missing file = fallback only."""
    try:
        with open(path, encoding="utf-8-sig") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return 95.0, []
    table = []
    for e in d.get("chips") or []:
        try:
            table.append((re.compile(e["match"], re.I), e))
        except (KeyError, re.error, TypeError):
            pass
    return float(d.get("fallbackTripC") or 95), table


def cpu_limit_for(name, table):
    """(trip C, hot seconds or None, family) for a CPU name, or None if it isn't in the table."""
    for rx, e in table:
        if name and rx.search(name):
            tj = float(e.get("tjmax", 95))
            trip = tj if e.get("runsAtLimit") else tj - 5
            return trip, e.get("hotSeconds"), e.get("family", "?")
    return None


def cpu_tjmax_for(name, table):
    """The CPU's max operating temperature from the table, or None if it isn't in it."""
    for rx, e in table:
        if name and rx.search(name):
            return float(e.get("tjmax", 95))
    return None


CPU_MIN_TRIP_C, CPU_MAX_UNKNOWN_C = 60.0, 105.0


def sd_notify(msg):
    """Tell systemd we're alive (Type=notify + WatchdogSec). No-op outside systemd."""
    addr = os.environ.get("NOTIFY_SOCKET")
    if not addr:
        return
    if addr.startswith("@"):
        addr = "\0" + addr[1:]
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.connect(addr)
            s.sendall(msg.encode())
    except (OSError, AttributeError):
        pass


def write_json_durable(path, obj):
    """Small state file that must survive a hard power-off right after it's written."""
    tmp = path + ".tmp"
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError:
        pass


def read_json(path):
    try:
        with open(path, encoding="utf-8-sig") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def run_quiet(args):
    try:
        return subprocess.run(args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=10, text=True)
    except (OSError, subprocess.SubprocessError) as e:
        return subprocess.CompletedProcess(args, 1, "", str(e))


class PowerOff:
    """Countdown + forced power-off. Real trips: a systemd timer (survives a crash of this
    program) plus a countdown thread here as a backup. Dry runs and tests: the thread only logs."""

    def __init__(self, log):
        self.log = log
        self.ev = None
        self.dry = True

    def clear_timer(self):
        run_quiet(["systemctl", "stop", f"{TIMER_UNIT}.timer", f"{TIMER_UNIT}.service"])
        run_quiet(["systemctl", "reset-failed", f"{TIMER_UNIT}.timer", f"{TIMER_UNIT}.service"])

    def arm(self, delay, dry):
        if self.ev:
            self.ev.set()
        self.ev = threading.Event()
        self.dry = dry
        deadline = time.monotonic() + delay
        if not dry:
            self.clear_timer()
            r = run_quiet(["systemd-run", f"--unit={TIMER_UNIT}", f"--on-active={int(delay)}",
                           "--timer-property=AccuracySec=100ms", "--description=LoopMedic forced power-off",
                           "/bin/sh", "-c", POWEROFF_CMD])
            if r.returncode == 0:
                self.log(f"Power-off timer armed ({TIMER_UNIT}.timer, {int(delay)} s).")
            else:
                self.log(f"Couldn't arm the systemd power-off timer ({(r.stderr or '').strip()}) - the watchdog will power off itself.")
        else:
            self.log(f"[power-off] armed (DRY RUN): would power off in {int(delay)} s")
        threading.Thread(target=self._countdown, args=(self.ev, deadline, dry), daemon=True).start()

    def _countdown(self, ev, deadline, dry):
        wait = deadline - time.monotonic() + (0 if dry else 5)   # real trips: the timer goes first
        if ev.wait(max(0.0, wait)):
            return
        if dry:
            self.log("[power-off] DRY RUN - WOULD POWER OFF NOW (forced: sync, then immediate power-off).")
        else:
            self.now("the countdown ended and the PC is still on")

    def cancel(self):
        if self.ev:
            self.ev.set()
        if not self.dry:
            self.clear_timer()

    def now(self, why):
        if self.ev:
            self.ev.set()
        if self.dry:
            self.log(f"[power-off] DRY RUN - would power off now ({why}).")
            return
        self.log(f"POWERING OFF NOW ({why}).")
        try:
            subprocess.run(["/bin/sh", "-c", POWEROFF_CMD], timeout=30)
        except (OSError, subprocess.SubprocessError) as e:
            self.log(f"Power-off command failed: {e}")


# ----------------------------------------------------------------- main
# ----------------------------------------------------------------- early warning: a pump slowing down
# A pump usually wears out slowly before it stops: its speed creeps down over days or weeks. Every HealthSampleMinutes
# (20) the readings of that window become one sample: the median pump speed (and CPU temperature) per CPU-load band,
# so like is compared with like. Samples go to health-samples.jsonl (60 days kept). EXPERIMENTAL: off unless
# "EarlyWarning": true (a setup question). The first HealthLearnDays (5) of
# samples set the pump's NORMAL speed, kept in health.json: a fixed reference, so a slowly wearing pump can't drag its
# own "normal" down with it. After that the last HealthRecentDays (3) are compared with it. HealthWarnPercent (12)
# slower = a WARNING ONLY (log, tray notification, email if set up) - never a power-off, never DEGRADED. Clearly
# FASTER than normal = the speed setting was changed: forget the old normal and learn again. The tray's
# "Relearn normal pump speed" (control/health-reset.json) does the same on request.
class CpuLoad:
    """CPU busy % from /proc/stat, between two calls."""

    def __init__(self, proc):
        self.path = os.path.join(proc, "stat")
        self.last = None

    def read(self):
        try:
            with open(self.path) as f:
                v = [int(x) for x in f.readline().split()[1:9]]
        except (OSError, ValueError, IndexError):
            return None
        if len(v) < 8:              # an empty or cut-off line: no reading (never an error in the loop)
            return None
        idle, total = v[3] + v[4], sum(v)
        prev, self.last = self.last, (idle, total)
        if not prev or total <= prev[1]:
            return None
        return 100.0 * (1 - (idle - prev[0]) / (total - prev[1]))


def median(v):
    s = sorted(v)
    n = len(s)
    if not n:
        return None
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


class Health:
    def __init__(self, data_dir, control_dir, what, log, sample_min, learn_days, recent_days, warn_pct, min_readings, notify=None):
        self.samples_path = os.path.join(data_dir, "health-samples.jsonl")
        self.state_path = os.path.join(data_dir, "health.json")
        self.control_dir, self.what, self.log, self.notify = control_dir, what, log, notify
        self.sample_s = max(5.0, sample_min * 60)
        self.learn_days, self.recent_days = learn_days, recent_days
        self.warn = max(0.03, warn_pct / 100)
        self.min_readings = max(1, int(min_readings))
        self.window_start = time.monotonic()
        self.rpms, self.temps = {}, {}
        self.samples = []
        st = read_json(self.state_path)
        if not isinstance(st, dict):
            st = {}
        self.learn_from = parse_when(st.get("learnFrom")) or datetime.min
        self.last_reset = parse_when(st.get("lastResetRequest")) or datetime.min
        self.warned_at = parse_when(st.get("warnedAt"))
        self.warned_drop = _num(st.get("warnedDrop")) or 0.0
        w = st.get("warning")
        self.warning = w if self.warned_at and isinstance(w, str) else None
        self.normal_until = parse_when(st.get("normalUntil"))
        nm = st.get("normal")
        self.normal = {str(k): float(v) for k, v in (nm.items() if isinstance(nm, dict) else ())
                       if isinstance(v, (int, float)) and not isinstance(v, bool)}
        self._load()

    @staticmethod
    def band(load):
        if load is None:
            return "all"
        return "light" if load < 25 else "medium" if load < 60 else "heavy"

    def add(self, rpm, temp, load):
        b = self.band(load)
        self.rpms.setdefault(b, []).append(rpm)
        if temp is not None:
            self.temps.setdefault(b, []).append(temp)

    def tick(self, now, mono):
        reset = read_control_date(self.control_dir, "health-reset.json", "at")
        if reset and reset > self.last_reset and reset <= now + timedelta(minutes=5):
            self.last_reset = reset
            self._relearn(now, f"Relearn requested from the tray: forgetting the old normal {self.what} speed and learning it again "
                               f"(about {self.learn_days:g} days).")
        if mono - self.window_start < self.sample_s:
            return
        self.window_start = mono
        bands = {}
        for b, v in self.rpms.items():
            if len(v) >= self.min_readings:
                t = median(self.temps.get(b, []))
                bands[b] = [round(median(v), 1), None if t is None else round(t, 1), len(v)]
        self.rpms, self.temps = {}, {}
        if not bands:
            return
        s = {"at": to_iso(now), "bands": bands}
        self.samples.append((now, bands))
        try:
            with open(self.samples_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(s) + "\n")
        except OSError:
            pass
        self.analyze(now)

    def analyze(self, now):
        usable = [s for s in self.samples if s[0] >= self.learn_from]
        if not self.normal:
            if not usable:
                return
            first = min(s[0] for s in usable)
            if (now - first).total_seconds() < self.learn_days * 86400:
                return
            self.normal_until = first + timedelta(days=self.learn_days)
            for b in {b for s in usable for b in s[1]}:
                v = [s[1][b][0] for s in usable if s[0] < self.normal_until and b in s[1]]
                if len(v) >= 36:
                    self.normal[b] = median(v)
            if not self.normal:
                return
            parts = [f"{v:,.0f} rpm" + ("" if b == "all" else f" at {b} CPU load") for b, v in self.normal.items()]
            self.log(f"Learned the normal {self.what} speed: {', '.join(parts)}. Early warnings are on from now.")
            self._save()
        # judge only on a full recent window after learning (first verdict: learn_days + recent_days)
        cut = now - timedelta(days=self.recent_days)
        if self.normal_until and cut < self.normal_until:
            return
        worst, worst_band, w_base, w_recent = 0.0, None, 0.0, 0.0
        fastest, fast_band, f_base, f_recent = 0.0, None, 0.0, 0.0
        for b, base in self.normal.items():
            recent = [s[1][b][0] for s in usable if s[0] >= cut and b in s[1]]
            if len(recent) < 18:
                continue
            r = median(recent)
            drop = 1 - r / base
            if drop > worst:
                worst, worst_band, w_base, w_recent = drop, b, base, r
            if -drop > fastest:
                fastest, fast_band, f_base, f_recent = -drop, b, base, r
        cap = self.what[:1].upper() + self.what[1:]
        # Slower = wear. Faster (with nothing slower) used to be taken as a changed speed setting and relearned
        # silently - but a pump running dry or with air in it often spins FASTER. So it warns too; Relearn (tray)
        # is the way to say "I changed it on purpose".
        slow_warn = bool(worst_band) and worst >= self.warn
        fast_warn = not slow_warn and bool(fast_band) and fastest >= self.warn
        if slow_warn or fast_warn:
            size = worst if slow_warn else fastest
            if not self.warned_at or (now - self.warned_at).total_seconds() >= 7 * 86400 or size >= self.warned_drop + 0.05:
                self.warned_at, self.warned_drop = now, size
                if slow_warn:
                    self.warning = (f"Your {self.what} has run {worst * 100:.0f}% slower than its normal over the last {self.recent_days:g} days "
                                    f"({w_recent:,.0f} rpm vs {w_base:,.0f} rpm{'' if worst_band == 'all' else ' at ' + worst_band + ' CPU load'}). "
                                    f"{cap}s often slow down as they wear out - check it soon. LoopMedic is still protecting this PC. "
                                    f"If you lowered the {self.what} speed on purpose, use the tray menu > Relearn normal {self.what} speed.")
                else:
                    self.warning = (f"Your {self.what} has run {fastest * 100:.0f}% faster than its normal over the last {self.recent_days:g} days "
                                    f"({f_recent:,.0f} rpm vs {f_base:,.0f} rpm{'' if fast_band == 'all' else ' at ' + fast_band + ' CPU load'}). "
                                    + ("A pump with air in it or low coolant often spins faster - check the loop. " if self.what == "pump" else "")
                                    + f"LoopMedic is still protecting this PC. If you raised the {self.what} speed on purpose, use the tray "
                                    f"menu > Relearn normal {self.what} speed.")
                self.log("EARLY WARNING: " + self.warning, 4)
                self._save()
                if self.notify:
                    self.notify("warn", self.warning)
        elif self.warned_at and worst < self.warn / 2 and fastest < self.warn / 2:
            self.log(f"Early warning cleared: the {self.what} is back to its normal speed.")
            self.warned_at, self.warned_drop, self.warning = None, 0.0, None
            self._save()
            if self.notify:
                self.notify("clear", f"Your {self.what} is back to its normal speed.")

    def status(self):
        return {"id": to_iso(self.warned_at), "text": self.warning} if self.warning and self.warned_at else None

    def _relearn(self, now, why):
        self.log(why)
        self.learn_from, self.normal, self.normal_until = now, {}, None
        self.samples = []
        try:
            open(self.samples_path, "w").close()
        except OSError:
            pass
        self.warned_at, self.warned_drop, self.warning = None, 0.0, None
        self._save()

    def _load(self):
        try:
            with open(self.samples_path, encoding="utf-8") as f:
                lines = f.read().splitlines()
        except OSError:
            return
        oldest = datetime.now() - timedelta(days=60)
        dropped = 0
        for line in lines:
            try:
                d = json.loads(line)
                at = parse_when(d.get("at"))
                bands = {k: [float(x) if x is not None else None for x in v] for k, v in d["bands"].items() if isinstance(v, list) and len(v) >= 3}
            except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
                dropped += 1
                continue
            if not at or at < oldest or at < self.learn_from or not bands:
                dropped += 1
                continue
            self.samples.append((at, bands))
        if dropped:
            try:
                with open(self.samples_path, "w", encoding="utf-8") as f:
                    f.writelines(json.dumps({"at": to_iso(at), "bands": b}) + "\n" for at, b in self.samples)
            except OSError:
                pass

    def _save(self):
        write_json_durable(self.state_path, {
            "learnFrom": to_iso(self.learn_from) if self.learn_from != datetime.min else None,
            "lastResetRequest": to_iso(self.last_reset) if self.last_reset != datetime.min else None,
            "warnedAt": to_iso(self.warned_at) if self.warned_at else None, "warnedDrop": self.warned_drop, "warning": self.warning,
            "normal": {k: round(v, 1) for k, v in self.normal.items()},
            "normalUntil": to_iso(self.normal_until) if self.normal_until else None})


# ----------------------------------------------------------------- power-off log ("flight recorder")
# The last ~5 minutes of readings (pump, CPU temperature, CPU load) stay in memory and are saved to flight.json
# every 60 s - every 10 s while something looks wrong, and at once on a trip - so that after a power-off,
# LoopMedic's own or an unexpected one, the tray can show what happened just before ("View log").
# Saving runs on its own thread: a slow or full disk can never delay a check or a trip. A normal stop (systemd's
# SIGTERM at shutdown) saves one last time with "cleanStop": true; a recording without it, from an earlier boot,
# that LoopMedic didn't power off, means the PC stopped suddenly. At start-up a recording from an earlier boot is
# moved to flight-previous.json BEFORE anything is saved, so this boot can't overwrite it.
FLIGHT_VERSION = 1


def boot_clock():
    """Seconds since boot, counting time asleep (CLOCK_BOOTTIME), so a sleep shows up as a gap."""
    try:
        return time.clock_gettime(time.CLOCK_BOOTTIME)
    except (AttributeError, OSError, ValueError):
        return time.monotonic()


def read_boot_id(proc):
    try:
        with open(os.path.join(proc, "sys", "kernel", "random", "boot_id"), encoding="utf-8") as f:
            return f.read().strip()[:64]
    except OSError:
        return ""


def write_file_durable(path, text, mode=0o644):
    """temp file -> fsync -> rename: after a power cut the file is the old one or the new one, never half."""
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _num(v):
    """A real number (not True/False), else None."""
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def set_aside(path):
    """A damaged record file: keep it as <name>.bad (for a look later) so the next start begins fresh."""
    try:
        if os.path.exists(path):
            os.replace(path, path + ".bad")
    except OSError:
        pass


def read_json_capped(path, cap=256 * 1024):
    try:
        if os.path.getsize(path) > cap:
            return None
        with open(path, encoding="utf-8-sig") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


class Recorder:
    def __init__(self, data_dir, log, poll_s, boot_id, info):
        self.path = os.path.join(data_dir, "flight.json")
        self.prev_path = os.path.join(data_dir, "flight-previous.json")
        self.log, self.boot_id, self.info = log, boot_id, info
        self.samples = []
        self.keep = max(30, int(300 / max(1.0, poll_s)) + 1)   # ~5 minutes
        self.trip = None
        self.lock = threading.Lock()      # pending document
        self.io_lock = threading.Lock()   # one writer at a time (thread or clean stop)
        self.wake = threading.Event()
        self.pending = None
        self.last_save = None
        self.resumed_at = None     # same boot, service restarted: when the recording was last saved
        self.fail_hour = None
        self.stopped = False

    def start(self, fresh=False):
        """Once, before the first save. Returns the recording from an EARLIER boot (moved aside), or None.
        A recording from this same boot (the service restarted) is simply continued. fresh=True: ignore the files
        (after a damaged one was set aside) - this path reads nothing, so it can't fail on a file's content."""
        old = None if fresh else read_json_capped(self.path)
        if old and old.get("v") == FLIGHT_VERSION and self.boot_id and old.get("bootId") == self.boot_id:
            rows = old.get("samples")
            for row in rows if isinstance(rows, list) else []:
                if isinstance(row, list) and len(row) == 4 and _num(row[0]) is not None \
                        and all(x is None or _num(x) is not None for x in row[1:]):
                    self.samples.append([_num(x) if x is not None else None for x in row])
            self.samples = self.samples[-self.keep:]
            self.resumed_at = parse_when(old.get("savedAt"))
            old = None
        elif not fresh and os.path.exists(self.path):
            try:
                os.replace(self.path, self.prev_path)
            except OSError:
                old = None
        if old and old.get("v") != FLIGHT_VERSION:
            old = None
        threading.Thread(target=self._writer, name="flight-recorder", daemon=True).start()
        return old

    def add(self, rpm, temp, load):
        r = lambda v, n: None if v is None else round(float(v), n)  # noqa: E731
        self.samples.append([round(boot_clock(), 1), r(rpm, 1), r(temp, 1), r(load, 0)])
        if len(self.samples) > self.keep:
            del self.samples[0]

    def doc(self, clean=False):
        return dict(self.info, v=FLIGHT_VERSION, version=VERSION, bootId=self.boot_id, savedAt=now_iso(),
                    savedT=round(boot_clock(), 1), trip=self.trip, cleanStop=clean, samples=list(self.samples))

    def tick(self, trouble):
        """Every poll: save when due (60 s, or 10 s while something looks wrong)."""
        t = boot_clock()
        if self.last_save is None or t - self.last_save >= (10 if trouble else 60):
            self.save()

    def save(self):
        self.last_save = boot_clock()
        with self.lock:
            self.pending = self.doc()
        self.wake.set()

    def mark_trip(self, kind, reason):
        """Called right AFTER the power-off is armed; the save happens on the writer thread."""
        self.trip = {"at": now_iso(), "t": round(boot_clock(), 1), "kind": kind, "reason": reason}
        self.save()

    def climb60(self):
        """How far the CPU temperature rose over the last minute (now minus the lowest reading)."""
        if not self.samples or self.samples[-1][2] is None:
            return 0.0
        end, cur = self.samples[-1][0], self.samples[-1][2]
        rec = [x[2] for x in self.samples if end - x[0] <= 60 and x[2] is not None]
        return cur - min(rec) if rec else 0.0

    def stop_clean(self):
        """Normal stop (SIGTERM / test end): one last save, on this thread, marked clean."""
        if self.stopped:
            return
        self.stopped = True
        self._write(self.doc(clean=True))

    def last_60s_text(self, what):
        """The readings of the last minute, about every 10 s, for the power-off email."""
        if not self.samples:
            return ""
        end = self.samples[-1][0]
        lines, last_t = [], None
        for t, rpm, temp, load in self.samples:
            if end - t > 62 or (last_t is not None and t - last_t < 9.5 and t != end):
                continue
            last_t = t
            lines.append(f"  {t - end:+5.0f} s   {what} {'-' if rpm is None else f'{rpm:,.0f} rpm':>10}   "
                         f"CPU {'-' if temp is None else f'{temp:.1f} C':>7}   load {'-' if load is None else f'{load:.0f}%'}")
        return "Readings from the last minute:\n" + "\n".join(lines) if lines else ""

    def _writer(self):
        while True:
            self.wake.wait()
            self.wake.clear()
            with self.lock:
                d, self.pending = self.pending, None
            if d is not None and not self.stopped:
                self._write(d)

    def _write(self, d):
        with self.io_lock:
            if self.stopped and not d.get("cleanStop"):
                return      # the normal-stop save already happened (or is next): never overwrite it
            try:
                write_file_durable(self.path, json.dumps(d, separators=(",", ":")))
                if self.fail_hour is not None:
                    self.fail_hour = None
                    self.log("Power-off log: saving works again.")
            except OSError as e:
                h = datetime.now().strftime("%Y%m%d%H")
                if self.fail_hour != h:
                    self.fail_hour = h
                    self.log(f"Power-off log: couldn't save ({e.strerror or e}) - protection is not affected.", 4)


NOT_PROTECTING_MARK = "not-protecting-mail.json"


def mail_not_protecting(data_dir, mail_path, key_path, log, boot_id, msgs):
    """LoopMedic can't protect this PC (no sensors, broken settings): one email per boot, sent right away
    (the service may not get as far as starting its normal email sender). True = sent or nothing to do."""
    mark = os.path.join(data_dir, NOT_PROTECTING_MARK)
    try:
        d = read_json(mark)
        if not isinstance(d, dict) or d.get("boot") != boot_id:
            d = {"boot": boot_id, "tries": 0, "sent": False}
        tries = int(_num(d.get("tries")) or 0)
        if d.get("sent") is True or tries >= 5:
            return True
        m = Mail(mail_path, key_path, log)
        if not m.on:
            return True
        try:
            m._send_now(m.cur, f"LoopMedic ({socket.gethostname()}): NOT PROTECTING",
                        "LoopMedic is running on this PC but can NOT protect it right now:\n\n" + "\n".join(msgs) +
                        "\n\nUntil this is fixed, the PC will NOT be powered off if the cooler stops or the CPU overheats. "
                        "You'll get another email when protection is back.")
            d["sent"] = True
            log('Mail: sent "NOT PROTECTING".')
        except Exception as e:  # noqa: BLE001
            d["tries"] = tries + 1
            log(f'Mail: "NOT PROTECTING" not sent ({e}).')
        write_json_durable(mark, {"boot": boot_id, "tries": d["tries"], "sent": d["sent"], "at": now_iso()})
        return d["sent"] is True
    except Exception as e:  # noqa: BLE001 - never in the way of anything else
        log(f"Mail: NOT PROTECTING email error ({e!r}).")
        return False


def protecting_again(data_dir, mail):
    """Protection is running normally: if a NOT PROTECTING email went out, say it's back (once)."""
    mark = os.path.join(data_dir, NOT_PROTECTING_MARK)
    d = read_json(mark)
    if isinstance(d, dict) and d.get("sent") is True:
        mail.send("Protecting again", "LoopMedic is protecting this PC again. The problem from the earlier "
                  "\"NOT PROTECTING\" email has cleared.", True)
    try:
        os.remove(mark)
    except OSError:
        pass


class RecordsOff:
    """Stand-in when even a fresh power-off log / checkup can't start: they're off for this run, protection isn't."""
    resumed_at = None
    prev_path = ""

    def climb60(self):
        return 0.0

    def last_60s_text(self, what):
        return ""

    def due(self, min_days=0):
        return False

    def __getattr__(self, name):
        return lambda *a, **k: None


def flight_verdict(doc):
    """How the readings looked just before an unexpected shutdown: (code, text). Honest: 'likely', never 'caused'."""
    samples = [s for s in (doc.get("samples") or []) if isinstance(s, list) and len(s) == 4 and isinstance(s[0], (int, float))]
    what = str(doc.get("pumpLabel") or "pump")
    if not samples:
        return "nodata", "LoopMedic has no readings from just before the shutdown, so it can't tell whether heat was involved."
    end, rpm, temp, _ = samples[-1]
    if temp is None:
        return "nodata", "The CPU temperature wasn't readable just before the shutdown, so LoopMedic can't tell whether heat was involved."
    cpu_max = float(doc.get("cpuMax") or 0) or 95.0
    watched = bool(doc.get("pumpWatched"))
    pmin, pstop = float(doc.get("pumpMin") or 0), float(doc.get("pumpStopped") or 0)
    recent = [s[2] for s in samples if end - s[0] <= 60 and s[2] is not None]
    climb = temp - min(recent) if recent else 0.0
    why = []
    if temp >= cpu_max - 5:
        why.append(f"the CPU was at {temp:.0f} °C (limit {cpu_max:.0f} °C)")
    if watched and rpm is not None and rpm <= pstop:
        why.append(f"the {what} had stopped ({rpm:,.0f} rpm)")
    elif watched and rpm is not None and rpm < pmin:
        why.append(f"the {what} was slow ({rpm:,.0f} rpm, warning line {pmin:,.0f})")
    if climb >= 10:
        why.append(f"the CPU climbed {climb:.0f} °C in the last minute")
    if why:
        return "heat", "Heat or the cooler was the likely cause: in the last readings " + ", and ".join(why) + "."
    pump_ok = (not watched) or (rpm is not None and rpm >= pmin)
    p_txt = f", {what} {rpm:,.0f} rpm" if watched and rpm is not None else ""
    if pump_ok and temp <= cpu_max - 15:
        return "normal", (f"Cooling looked normal right up to the last reading (CPU {temp:.0f} °C{p_txt}), "
                          "so the cause was probably something else.")
    return "high", f"Temperatures were high but under the limit (CPU {temp:.0f} °C, limit {cpu_max:.0f} °C{p_txt}) - heat is possible but not certain."


def judge_shutdown(prev, loopmedic_off):
    """What the recording from the previous boot says about how that boot ended. None = nothing to show."""
    if not prev or prev.get("cleanStop"):
        return None
    if loopmedic_off:
        return {"kind": "loopmedic", "at": loopmedic_off.get("at"), "reason": loopmedic_off.get("reason"),
                "headline": f"LoopMedic powered this PC off: {loopmedic_off.get('reason')}"}
    code, text = flight_verdict(prev)
    return {"kind": "unexpected", "at": prev.get("savedAt"), "verdict": code, "verdictText": text,
            "headline": "This PC powered off unexpectedly", "kindLine": "The PC stopped suddenly (a crash, a power cut, a reset or the power button)."}


def log_tail(path, n=15):
    """The last n lines of the log, read at start-up before this run writes anything: the end of the previous run."""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 16384))
            lines = f.read().decode("utf-8", "replace").splitlines()
        return [ln[:300] for ln in lines[-n:]]
    except OSError:
        return []


def tail_until(lines, saved_at, n=15):
    """The last n log lines written up to the recording's last save (+15 s). Drops lines from a start that came
    before this one but never got as far as the recorder (e.g. sensors missing at boot), which happened after the
    power-off. Lines without a time stamp go with the line above them."""
    end = parse_when(saved_at)
    if end is None:
        return lines[-n:]
    end += timedelta(seconds=15)
    keep, last_ok = [], True
    for ln in lines:
        t = parse_when(ln[:19]) if len(ln) >= 19 else None
        if t is not None:
            last_ok = t <= end
        if last_ok:
            keep.append(ln)
    return keep[-n:]


# ----------------------------------------------------------------- monthly checkup
# Running totals since the last report (checkup-period.json, saved hourly and on a trip) and, right after a monthly
# self-test, a six-line report (checkups.json keeps the last 12). Peaks come from the readings the watchdog
# believed (glitches already filtered out). The main point is proof of life: a report arriving says LoopMedic is
# running and email works. It never changes the protection.
CHECKUP_MIN_DAYS = 20


def fmt_dur(s):
    s = int(max(0, s))
    if s < 60:
        return f"{s} s"
    h, m = divmod(s // 60, 60)
    return f"{h} h {m} min" if h and m else f"{h} h" if h else f"{m} min"


def empty_period(boot=None):
    """A new checkup period: every field present, so nothing below can trip over a missing one."""
    p = {"start": now_iso(), "seconds": {"on": 0.0, "paused": 0.0, "notWatching": 0.0, "notRunning": 0.0},
         "warnings": {}, "powerOffs": [], "unexpected": []}
    if boot:
        p["boot"] = boot
    return p


class Checkup:
    @staticmethod
    def load(path):
        """checkup-period.json with every field checked (anything odd is dropped, never trusted), or {}."""
        p = read_json_capped(path, 64 * 1024) or {}
        if not parse_when(p.get("start")):
            return {}
        sec = p.get("seconds") if isinstance(p.get("seconds"), dict) else {}
        p["seconds"] = {k: max(0.0, _num(sec.get(k)) or 0.0) for k in ("on", "paused", "notWatching", "notRunning")}
        w = p.get("warnings") if isinstance(p.get("warnings"), dict) else {}
        p["warnings"] = {str(k)[:80]: _num(v) for k, v in w.items() if _num(v) is not None}
        for k in ("powerOffs", "unexpected"):
            v = p.get(k) if isinstance(p.get(k), list) else []
            p[k] = [x for x in v if isinstance(x, dict) and isinstance(x.get("at"), str)][-20:]
        for k, f in (("hottest", "c"), ("pumpMin", "rpm")):
            v = p.get(k)
            if not (isinstance(v, dict) and _num(v.get(f)) is not None):
                p.pop(k, None)
        for k in ("boot", "lastSeen"):
            if not isinstance(p.get(k), str):
                p.pop(k, None)
        return p

    def __init__(self, data_dir, log, boot_id, uptime_s, last_alive=None, fresh_files=False):
        self.path = os.path.join(data_dir, "checkup-period.json")
        self.reports_path = os.path.join(data_dir, "checkups.json")
        self.log = log
        p = {} if fresh_files else self.load(self.path)
        fresh = not p          # first run (e.g. right after the update to 2.4.0): nothing to compare with
        now = datetime.now()
        self.p = p if p else empty_period()
        sec = self.p["seconds"]
        # time LoopMedic wasn't running while the PC was on: the same boot -> since we last saw ourselves (the
        # power-off log's last save, every minute, or the hourly save here); a new boot -> from boot until now
        # (a few seconds normally; minutes if the service failed to start)
        seen = max([x for x in (parse_when(self.p.get("lastSeen")), last_alive) if x] or [None]) if not fresh else None
        if fresh:
            gap = 0
        elif seen and self.p.get("boot") == boot_id and boot_id:
            gap = (now - seen).total_seconds()
        else:
            gap = uptime_s
        if 120 < gap < 40 * 86400:
            sec["notRunning"] += gap
            sec["on"] += gap
        self.p["boot"] = boot_id
        self.p["lastSeen"] = to_iso(now)
        self.last_save = time.monotonic()

    def tick(self, dt, paused, not_watching, warnings, temp, rpm, pump_ok):
        if dt <= 0 or dt > 10:          # asleep (or a long stall): not "on" time
            return
        sec = self.p["seconds"]
        sec["on"] += dt
        if paused:
            sec["paused"] += dt
        elif not_watching:
            sec["notWatching"] += dt
        for w in warnings:
            key = w.split(":")[0].split(" - ")[0].strip()[:80]
            self.p["warnings"][key] = float(self.p["warnings"].get(key) or 0) + dt
        if temp is not None and (self.p.get("hottest") is None or temp > self.p["hottest"]["c"]):
            self.p["hottest"] = {"c": round(temp, 1), "at": now_iso()}
        if pump_ok and rpm is not None and (self.p.get("pumpMin") is None or rpm < self.p["pumpMin"]["rpm"]):
            self.p["pumpMin"] = {"rpm": round(rpm), "at": now_iso()}

    def power_off(self, reason):
        self.p["powerOffs"].append({"at": now_iso(), "reason": str(reason)[:200]})
        del self.p["powerOffs"][:-20]
        self.save()

    def unexpected_shutdown(self, at):
        self.p["unexpected"].append({"at": at})
        del self.p["unexpected"][:-20]

    def save(self):
        self.p["lastSeen"] = now_iso()
        self.last_save = time.monotonic()
        try:
            write_file_durable(self.path, json.dumps(self.p, separators=(",", ":")))
        except OSError:
            pass

    def maybe_save(self, mono):
        if mono - self.last_save >= 3600:
            self.save()

    def due(self, min_days=CHECKUP_MIN_DAYS):
        start = parse_when(self.p.get("start"))
        return bool(start and (datetime.now() - start).total_seconds() >= min_days * 86400)

    def report(self, selftest, cpu_max, pump_min, what, pump_watched):
        """Make the report, start a new period, return it."""
        p, sec = self.p, self.p["seconds"]
        on = max(1.0, sec["on"])
        off_s = sec["paused"] + sec["notWatching"] + sec["notRunning"]
        pct = max(0.0, 100.0 * (1 - off_s / on))
        if off_s < 60:
            l1 = f"Protected the whole time this PC was on ({fmt_dur(on)})."
        else:
            parts = [f"{lbl} {fmt_dur(sec[k])}" for k, lbl in (("paused", "paused"), ("notWatching", "not watching"),
                                                               ("notRunning", "LoopMedic not running")) if sec[k] >= 60]
            l1 = f"Protected {pct:.0f}% of the time this PC was on ({fmt_dur(on)}): " + " · ".join(parts) + "."
        po, un = p["powerOffs"], p["unexpected"]
        if not po and not un:
            l2 = "Power-offs: none."
        else:
            bits = []
            if po:
                last = po[-1]
                w = parse_when(last["at"])
                bits.append(f"{len(po)} by LoopMedic (last {w:%b %d, %H:%M}: {last['reason']})" if w else f"{len(po)} by LoopMedic")
            if un:
                bits.append(f"{len(un)} unexpected")
            l2 = "Power-offs: " + "; ".join(bits) + "."
        warns = sorted(((k, v) for k, v in p["warnings"].items() if v >= 60), key=lambda kv: -kv[1])
        l3 = "Warnings: none." if not warns else "Warnings: " + ", ".join(f"{k} ({fmt_dur(v)})" for k, v in warns[:4]) + "."
        st_at = parse_when((selftest or {}).get("at"))
        st_ok = bool((selftest or {}).get("ok"))
        l4 = (f"Self-test: passed ({st_at:%b %d})." if st_ok else f"Self-test: FAILED ({st_at:%b %d}) - {selftest.get('detail')}.") if st_at else "Self-test: not run yet."
        hot = p.get("hottest")
        l5 = (f"Hottest CPU: {hot['c']:.0f} °C (limit {cpu_max:.0f} °C, {max(0, cpu_max - hot['c']):.0f} °C to spare)." if hot
              else "Hottest CPU: no readings.")
        cap = what[:1].upper() + what[1:]
        pm = p.get("pumpMin")
        if not pump_watched:
            l6 = f"{cap}: not watched (temperature-only protection)."
        elif pm:
            l6 = f"{cap} never below {pm['rpm']:,.0f} rpm (warning line {pump_min:,.0f} rpm)."
        else:
            l6 = f"{cap}: no readings."
        trouble_s = sec["notWatching"] + sec["notRunning"]
        good = not po and not un and trouble_s < 3600 and not warns and st_ok
        start = parse_when(p.get("start"))
        now = datetime.now()
        covered = start + (now - start) / 2 if start and start < now else now   # named for the month it covers (its middle)
        rep = {"at": now_iso(), "from": p.get("start"), "good": good,
               "title": f"Checkup ({covered:%B})", "lines": [l1, l2, l3, l4, l5, l6]}
        hist = read_json_capped(self.reports_path, 128 * 1024) or {}
        old = hist.get("reports") if isinstance(hist.get("reports"), list) else []
        lst = [r for r in old if isinstance(r, dict)][-11:] + [rep]
        try:
            write_file_durable(self.reports_path, json.dumps({"reports": lst}, separators=(",", ":")))
        except OSError:
            pass
        self.p = empty_period(p.get("boot"))
        self.save()
        return rep


def count_not_protecting(data_dir, boot_id, uptime_s):
    """LoopMedic is running but can't protect (no sensors, broken settings): add the time since it last counted
    (same boot) or since boot (new boot) to "not watching", so the next checkup can't say "protected the whole
    time". Called at that start and then every minute. Never raises."""
    try:
        path = os.path.join(data_dir, "checkup-period.json")
        p = Checkup.load(path) or empty_period()
        now = datetime.now()
        seen = parse_when(p.get("lastSeen"))
        gap = (now - seen).total_seconds() if seen and boot_id and p.get("boot") == boot_id else uptime_s
        if 0 < gap < 40 * 86400:
            p["seconds"]["notWatching"] += gap
            p["seconds"]["on"] += gap
        p["boot"], p["lastSeen"] = boot_id, to_iso(now)
        write_file_durable(path, json.dumps(p, separators=(",", ":")))
    except Exception:  # noqa: BLE001 - only a count; never in the way
        pass


def latest_checkup(data_dir):
    d = read_json_capped(os.path.join(data_dir, "checkups.json"), 128 * 1024) or {}
    lst = [r for r in (d.get("reports") if isinstance(d.get("reports"), list) else []) if isinstance(r, dict)]
    r = lst[-1] if lst else None
    if not r or not isinstance(r.get("lines"), list) or not isinstance(r.get("title"), str):
        return None
    return dict(r, lines=[str(x)[:300] for x in r["lines"][:12]])


# ----------------------------------------------------------------- email alerts (optional, your own mail server)
# /etc/loopmedic/mail.json (root-only): off until "Enabled": true. inotify tells us when it changes (no polling),
# plus a cheap date check once a minute in case a notice was missed. A typed password is obfuscated straight away
# (SHA-256 keystream + HMAC) with a random key in /var/lib/loopmedic/mail.key (root-only), so it never sits in the
# file as plain text. The key is on the same disk, so this is obfuscation, not real protection: root can recover the
# password - use an app password. (Kept as it is: changing it would break existing mail.json files.) A broken
# file is logged and the previous settings kept. Emails go out from a background thread with short timeouts: a slow
# or dead mail server can never delay a trip or a power-off.
def _keystream(key, nonce, n):
    out = b""
    i = 0
    while len(out) < n:
        out += hashlib.sha256(key + nonce + i.to_bytes(4, "big")).digest()
        i += 1
    return out[:n]


class Inotify:
    """Change notices for one folder (Linux only; None elsewhere)."""

    def __init__(self, folder):
        import ctypes
        import ctypes.util
        libc = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6", use_errno=True)
        self.fd = libc.inotify_init1(os.O_NONBLOCK | 0o2000000)   # IN_NONBLOCK | IN_CLOEXEC
        if self.fd < 0:
            raise OSError("inotify_init1 failed")
        # IN_MODIFY | IN_ATTRIB | IN_CLOSE_WRITE | IN_MOVED_FROM | IN_MOVED_TO | IN_CREATE | IN_DELETE
        if libc.inotify_add_watch(self.fd, folder.encode(), 0x2 | 0x4 | 0x8 | 0x40 | 0x80 | 0x100 | 0x200) < 0:
            os.close(self.fd)
            raise OSError("inotify_add_watch failed")

    def changed(self, name):
        hit = False
        while True:
            try:
                buf = os.read(self.fd, 4096)
            except BlockingIOError:
                return hit
            except OSError:
                return hit
            if not buf:
                return hit
            i = 0
            while i + 16 <= len(buf):
                ln = int.from_bytes(buf[i + 12:i + 16], sys.byteorder)
                nm = buf[i + 16:i + 16 + ln].split(b"\0", 1)[0].decode(errors="replace")
                if nm == name or nm.startswith(name + "."):
                    hit = True
                i += 16 + ln


class Mail:
    def __init__(self, path, key_path, log, check_s=60.0):
        self.path, self.key_path, self.log, self.check_s = path, key_path, log, check_s
        self.cur, self.sig = None, ""
        self.changed_at = None
        self.last_check = time.monotonic()
        self.mtime = None
        self.queue, self.lock, self.wake = [], threading.Lock(), threading.Event()
        self.sent = []
        self.watch = None
        self._load()
        try:
            self.watch = Inotify(os.path.dirname(os.path.abspath(path)))
        except Exception:  # noqa: BLE001 - not Linux, or no inotify: the once-a-minute check covers it
            self.watch = None

    def start(self):
        threading.Thread(target=self._sender, daemon=True, name="mail").start()
        return self

    @property
    def on(self):
        return self.cur is not None

    def poll(self, mono):
        if self.watch and self.watch.changed(os.path.basename(self.path)):
            self.changed_at = mono
        if self.changed_at is not None and mono - self.changed_at >= 2:   # let the editor finish saving
            self.changed_at = None
            self._load()
        elif mono - self.last_check >= self.check_s:
            self.last_check = mono
            if self._mtime() != self.mtime:
                self._load()

    def send(self, subject, body, important=False):
        if not self.cur:
            return
        with self.lock:
            self.queue.append({"subject": f"LoopMedic ({socket.gethostname()}): {subject}", "body": body, "important": important,
                               "attempt": 0, "not_before": 0.0})
        self.wake.set()

    def test_body(self):
        return (f"This is a test alert from LoopMedic on {socket.gethostname()}.\n\nAlerts work. You'll get an alert when LoopMedic "
                "is about to power this PC off, when it's back on after that, when a warning starts or clears, if the monthly self-test fails, and if it can't protect this PC at all.")

    def test_now(self):
        if not self.cur:
            print("Alerts are off or mail.json has a problem - see the last lines of the LoopMedic log.")
            return 2
        try:
            self._send_now(self.cur, f"LoopMedic ({socket.gethostname()}): test alert", self.test_body(), True)
            via = []
            if self.cur["smtp_on"]:
                via.append(f"email ({self.cur['to']})")
            if self.cur["ntfy_on"]:
                via.append("ntfy")
            if self.cur["discord_on"]:
                via.append("Discord")
            print(f"Test alert sent via {', '.join(via)}.")
            return 0
        except Exception as e:  # noqa: BLE001
            print(f"Couldn't send: {e}")
            return 1

    # --- internals
    def _mtime(self):
        try:
            return os.stat(self.path).st_mtime_ns
        except OSError:
            return None

    def _key(self):
        try:
            with open(self.key_path, "rb") as f:
                k = f.read()
            if len(k) == 32:
                return k
        except OSError:
            pass
        k = os.urandom(32)
        fd = os.open(self.key_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(k)
        return k

    def protect(self, plain):
        key, nonce = self._key(), os.urandom(16)
        data = plain.encode()
        ct = bytes(x ^ y for x, y in zip(data, _keystream(key, nonce, len(data))))
        mac = hmac.new(key, nonce + ct, hashlib.sha256).digest()
        return base64.b64encode(nonce + ct + mac).decode()

    def _unprotect(self, blob):
        raw = base64.b64decode(blob)
        nonce, ct, mac = raw[:16], raw[16:-32], raw[-32:]
        key = self._key()
        if not hmac.compare_digest(mac, hmac.new(key, nonce + ct, hashlib.sha256).digest()):
            raise ValueError("key mismatch")
        return bytes(x ^ y for x, y in zip(ct, _keystream(key, nonce, len(ct)))).decode()

    def _set(self, s, line):
        sig = "" if s is None else json.dumps(s, sort_keys=True)
        if sig == self.sig:
            self.cur = s
            return
        was = self.cur is not None
        self.cur, self.sig = s, sig
        if s is not None or was:
            self.log(f"Mail: {'settings updated. ' if was and s else ''}{line}")

    def _load(self):
        self.mtime = self._mtime()
        if self.mtime is None:
            self._set(None, "mail.json not found - email alerts off.")
            return
        try:
            if os.path.getsize(self.path) > 64 * 1024:
                raise ValueError("file too big")
            with open(self.path, encoding="utf-8-sig") as f:
                d = json.load(f)
            if not isinstance(d, dict):
                raise ValueError("not a JSON object")
        except Exception as e:  # noqa: BLE001
            self.log(f"Mail: mail.json has a mistake ({e}) - keeping the previous mail settings. Fix the file and save it again.")
            return
        rewrote = False
        for plain_k, prot_k in (("Password", "PasswordProtected"), ("NtfyTopic", "NtfyTopicProtected"), ("DiscordWebhook", "DiscordWebhookProtected")):
            plain = str(d.get(plain_k) or "")
            if not plain:
                continue
            try:
                d[plain_k] = ""
                d[prot_k] = self.protect(plain)
                rewrote = True
            except Exception as e:  # noqa: BLE001
                self.log(f"Mail: couldn't scramble {plain_k} in mail.json ({e}).")
        if rewrote:
            try:
                tmp = self.path + ".tmp"
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(d, f, indent=2)
                    f.write("\n")
                os.replace(tmp, self.path)
                self.mtime = self._mtime()
                self.log("Mail: password scrambled in mail.json (the key is root-only).")
            except Exception as e:  # noqa: BLE001
                self.log(f"Mail: couldn't save scrambled mail.json ({e}).")
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass
        smtp_on = d.get("Enabled") is True
        ntfy_on = d.get("NtfyEnabled") is True
        discord_on = d.get("DiscordEnabled") is True
        if not smtp_on and not ntfy_on and not discord_on:
            self._set(None, 'Email alerts off (mail.json: "Enabled": false).')
            return
        try:
            port = int(d.get("Port") or 587)
        except (TypeError, ValueError):
            port = -1
        s = {
            "smtp_on": smtp_on, "ntfy_on": ntfy_on, "discord_on": discord_on,
            "server": str(d.get("Server") or "").strip(), "port": port, "security": str(d.get("Security") or "starttls").strip().lower(),
            "user": str(d.get("Username") or "").strip(), "from": str(d.get("From") or "").strip(), "to": str(d.get("To") or "").strip(),
            "password": "", "monthly": d.get("MonthlyCheckup") is True,
            "ntfy_server": str(d.get("NtfyServer") or "https://ntfy.sh").strip().rstrip("/"),
            "ntfy_topic": "", "discord_webhook": "",
        }
        s["from"] = s["from"] or s["user"]
        for prot_k, plain_k, field in (("PasswordProtected", "Password", "password"),
                                       ("NtfyTopicProtected", "NtfyTopic", "ntfy_topic"),
                                       ("DiscordWebhookProtected", "DiscordWebhook", "discord_webhook")):
            if d.get(prot_k):
                try:
                    s[field] = self._unprotect(str(d[prot_k]))
                except Exception:  # noqa: BLE001
                    self.log(f'Mail: the saved {plain_k} can\'t be read - type it into mail.json again ("{plain_k}": "...").')
        problem = None
        if smtp_on:
            if not s["server"]:
                problem = '"Server" is empty'
            elif not 1 <= port <= 65535:
                problem = '"Port" must be 1-65535'
            elif not s["to"] or not s["from"]:
                problem = '"To" and "From" (or "Username") are needed'
            elif s["security"] == "ssl" or port == 465:
                problem = 'port 465 / "ssl" isn\'t supported - use port 587 with "Security": "starttls"'
            elif s["security"] not in ("starttls", "none"):
                problem = '"Security" must be "starttls" or "none"'
        if problem is None and ntfy_on:
            if not self._allowed_url(s["ntfy_server"], False):
                problem = '"NtfyServer" must be https:// (or http://localhost / http://127.0.0.1)'
            elif not re.fullmatch(r"[A-Za-z0-9._-]{1,128}", s["ntfy_topic"]):
                problem = '"NtfyTopic" must be 1-128 letters, digits, ., _, or -'
        if problem is None and discord_on:
            if not self._allowed_url(s["discord_webhook"], True):
                problem = '"DiscordWebhook" must be a Discord webhook URL'
        if problem:
            self.log(f"Mail: mail.json - {problem}. Keeping the previous mail settings.")
            return
        summary = []
        if smtp_on:
            no_login = ""
            if s["security"] == "none" and s["user"]:
                # A username/password over a plain connection would travel unencrypted: never sent. A local relay that
                # needs no login still works; anything else should use port 587 with "Security": "starttls".
                s["user"], s["password"] = "", ""
                no_login = (' Username and password NOT sent: "Security" is "none" (no encryption) - use port 587 with '
                            '"starttls" if your server needs a login.')
            summary.append(f"Email alerts on: to {s['to']} via {s['server']}:{port} ({s['security']})." + no_login)
        if ntfy_on:
            summary.append(f"ntfy on ({s['ntfy_server']}).")
        if discord_on:
            summary.append("Discord webhook on.")
        self._set(s, " ".join(summary))

    @staticmethod
    def _allowed_url(u, discord):
        if not u:
            return False
        low = u.lower()
        if low.startswith(("http://127.0.0.1:", "http://localhost:")) or low in ("http://127.0.0.1", "http://localhost"):
            return True
        if not discord:
            return low.startswith("https://")
        return low.startswith(("https://discord.com/api/webhooks/", "https://discordapp.com/api/webhooks/"))

    def _send_now(self, s, subject, body, important=False):
        import urllib.parse
        import urllib.request
        errs, sent = [], 0
        if s["smtp_on"]:
            try:
                msg = EmailMessage()
                msg["Subject"], msg["From"], msg["To"] = subject, s["from"], ", ".join(x.strip() for x in re.split(r"[,;]", s["to"]) if x.strip())
                msg.set_content(body)
                with smtplib.SMTP(s["server"], s["port"], timeout=20) as c:
                    if s["security"] == "starttls":
                        c.starttls(context=ssl.create_default_context())
                    if s["user"]:
                        c.login(s["user"], s["password"])
                    c.send_message(msg)
                sent += 1
            except Exception as e:  # noqa: BLE001
                errs.append(f"email: {e}")
        if s["ntfy_on"]:
            try:
                url = f"{s['ntfy_server']}/{urllib.parse.quote(s['ntfy_topic'], safe='')}"
                headers = {
                    "User-Agent": f"LoopMedic/{VERSION}",
                    "Content-Type": "text/plain; charset=utf-8",
                    "Title": re.sub(r"[^\x20-\x7e]", "", subject),
                    "Priority": "urgent" if important else "default",
                    "Tags": "rotating_light" if important else "white_check_mark",
                }
                req = urllib.request.Request(url, data=body.encode("utf-8"), headers=headers, method="POST")
                with urllib.request.urlopen(req, timeout=15):
                    pass
                sent += 1
            except Exception as e:  # noqa: BLE001
                errs.append(f"ntfy: {e}")
        if s["discord_on"]:
            try:
                txt = f"**{subject}**\n{body}"
                if len(txt) > 1950:
                    txt = txt[:1947] + "..."
                payload = json.dumps({"username": "LoopMedic", "content": txt}).encode("utf-8")
                req = urllib.request.Request(
                    s["discord_webhook"],
                    data=payload,
                    headers={"User-Agent": f"LoopMedic/{VERSION}", "Content-Type": "application/json; charset=utf-8"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=15):
                    pass
                sent += 1
            except Exception as e:  # noqa: BLE001
                errs.append(f"discord: {e}")
        if errs and sent == 0:
            raise RuntimeError("; ".join(errs))
        if errs:
            self.log(f"Mail: partial alert failure ({'; '.join(errs)}).")

    def _sender(self):
        while True:
            self.wake.wait(10)
            self.wake.clear()
            while True:
                now = time.monotonic()
                with self.lock:
                    m = next((x for x in self.queue if x["not_before"] <= now), None)
                    if m:
                        self.queue.remove(m)
                if not m:
                    break
                s = self.cur
                if not s:
                    continue
                self.sent = [t for t in self.sent if now - t < 3600]
                if not m["important"] and len(self.sent) >= 6:
                    self.log(f'Mail: more than 6 emails this hour - not sending "{m["subject"]}".')
                    continue
                try:
                    self._send_now(s, m["subject"], m["body"], m["important"])
                    self.sent.append(now)
                    self.log(f'Mail: sent "{m["subject"]}".')
                except Exception as e:  # noqa: BLE001
                    m["attempt"] += 1
                    if m["attempt"] < (5 if m["important"] else 2):
                        m["not_before"] = now + 30 * 2 ** (m["attempt"] - 1)
                        with self.lock:
                            self.queue.append(m)
                        self.log(f"Mail: not sent ({e}) - trying again in {int(m['not_before'] - now)} s.")
                    else:
                        self.log(f'Mail: not sent ({e}) - giving up on "{m["subject"]}".')


# Public half of the release signing key (RSA-3072); the private half never leaves the author's PC.
KEY_N = int.from_bytes(base64.b64decode(
    "90PksaPHuTI9JIRU4CFL7dWDKaUDSGOrGCzGP8uwaAW8UqZsEfGJY9aeQY9cI1NcPOrwDWSBJZgkYC3brpgKLwzt1RCtwGS4+cuB/bEsYfFj7y5wUv58k/iXxSwJ"
    "hYZhrVBhnoU48g/FEL/oZyQrqJsLw139aAW54AxxFS4Q2fehI2nFuTiB6vRvOQILXvW756vnuccAILq1Duxfn+pZpfZq5111pfFopqaJaE1y9nEZ98trjDCgJuXI"
    "9WSIS2enYprBs3Wh34tkbjrOV/pPjzHxiuZUD7i+xfS2UhMmUwTQ5ifyL3kmNO7mVnoKxshSen5JhEhhnN5XQCNa3Y3PcGEV+CTrZn4hs1aNp4PX7HZyA1nu6XFO"
    "MVn8G5Sy+Meq4YxrvwZuQ1KPpReTIsyCv4gHhOfZJVgiNvHIvmH7L5TywQnYhV5EMc0rt/VJNw+fCOCjAeHdHWUpiaGb5WpAqziWP3ExDppYTjpGo7cmf38wHBxS"
    "NomRqOl6WXpjLZnF"), "big")
KEY_E = 65537
# Backup release key (RSA-3072, kept offline). Never used unless the main key is lost or leaked: then a release
# signed with this one still installs, and the release after it can drop the old key.
KEY_N_BACKUP = int.from_bytes(base64.b64decode(
    "qoY8xV58p7vch/+PdTMyJxKZCqd3N2gsmgRo9NCIJN08aDLwBJbqEGw+v+wfJhXGDBCTQC8rueyzGDYo0pgbpt0niYGlWcVGZ4gelHlJzyr1S77JlwMBWeW9bUPljL4N"
    "0LSrGd7FpXaUvaSqeWMntJdxeGMaRBPQ8zRvjvYeR+KoS85Bn/UyJb8do2hKmMG77Kuccy+R6Lk19hizZpxc8vG3NkajmzGqXz4WdnWtan3xqbyCSh53/xzlQLELOFej"
    "352bBd+9RAGXZiC16ErR1cgfCdM1VPyl/Ivtu7Iypd3h6GhrQ4zBuJtiAfSU3NO8dvrlImZSIk2okj5qoo+NmWZJGvHAQGDadCSLatQmO7+M4GM5s82He7cCk7jz3Vx5"
    "dTBcKYd8hqHmdRGDLlUC22wbawYx1O4GE2Ku72lS6AEAm5aGMiGbnijAd3NrBq5SN/E4iwV/OzKp6qpaOtP8IfCPk5QOtn5RbgCRiK042YYCcU0YWiOkceGAJ69475F5"), "big")
RELEASE_KEYS = [(KEY_N, KEY_E), (KEY_N_BACKUP, KEY_E)]
SHA256_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")


def verify_signature(data, sig, key=None):
    """RSA PKCS#1 v1.5 / SHA-256 check: signed by the main OR the backup release key (standard library only).
    key = (n, e) or a list of them is for tests only."""
    keys = RELEASE_KEYS if key is None else (key if isinstance(key, list) else [key])
    return any(_verify_with(data, sig, n, e) for n, e in keys)


def _verify_with(data, sig, n, e):
    k = (n.bit_length() + 7) // 8
    if len(sig) != k:
        return False
    di = SHA256_PREFIX + hashlib.sha256(data).digest()
    expected = b"\x00\x01" + b"\xff" * (k - len(di) - 3) + b"\x00" + di
    return pow(int.from_bytes(sig, "big"), e, n).to_bytes(k, "big") == expected


# ------------------------------------------------------------------ update: the elevated step
# The tray downloads + checks the release in a temp folder the user can write to (a fast pre-filter), then runs
# THIS - the installed copy in /opt/loopmedic, which only root can change - through pkexec:
#   loopmedic.py --apply-update PACKAGE SIG --user U --group G [--allow-downgrade]
# Nothing from the temp folder is trusted: the package is copied into a root-only staging folder, its
# signature is checked again there, it must be newer than this version, and only then is its
# setup_loopmedic.py --update-root run - from staging. --apply-dry-run (tests) does everything except run it.
MAX_PACKAGE = 64 * 1024 * 1024


def apply_update(argv):
    ap = argparse.ArgumentParser(prog="loopmedic.py --apply-update")
    ap.add_argument("--apply-update", nargs=2, metavar=("PACKAGE", "SIG"), required=True)
    ap.add_argument("--user", required=True)
    ap.add_argument("--group", required=True)
    ap.add_argument("--allow-downgrade", action="store_true", help="skip only the version check (deliberate rollback)")
    ap.add_argument("--apply-dry-run", action="store_true", help=argparse.SUPPRESS)   # tests: never runs the installer
    ap.add_argument("--data-dir", help=argparse.SUPPRESS)                              # tests only (with --apply-dry-run)
    ap.add_argument("--test-key", help=argparse.SUPPRESS)                              # tests only (with --apply-dry-run)
    a = ap.parse_args(argv)
    dry = a.apply_dry_run

    def refuse(code, msg):
        print(f"UPDATE REFUSED: {msg}", file=sys.stderr)
        return code

    if not dry:
        if a.data_dir or a.test_key:
            return refuse(6, "--data-dir / --test-key can't be used for a real update")
        if os.geteuid() != 0:
            return refuse(5, "this must run as root (the tray starts it through pkexec)")
    if not (re.fullmatch(r"[A-Za-z0-9._-]+", a.user) and re.fullmatch(r"[A-Za-z0-9._-]+", a.group)):
        return refuse(6, "bad --user / --group")
    pkg_src, sig_src = a.apply_update
    try:
        if not os.path.isfile(pkg_src) or os.path.getsize(pkg_src) > MAX_PACKAGE or not os.path.isfile(sig_src) \
                or os.path.getsize(sig_src) > 64 * 1024:
            return refuse(4, "the downloaded package is missing or too big")
        data_dir = a.data_dir if dry else "/var/lib/loopmedic"
        stage = os.path.join(data_dir, "staging")
        if os.path.islink(stage):
            os.remove(stage)
        elif os.path.isdir(stage):
            shutil.rmtree(stage)
        os.makedirs(data_dir, exist_ok=True)
        os.mkdir(stage, 0o700)
        if not dry:
            st = os.lstat(stage)
            if not stat.S_ISDIR(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o077:
                return refuse(6, "the staging folder isn't root-only")
        pkg = os.path.join(stage, "LoopMedic-Linux.tar.gz")
        sig_path = os.path.join(stage, "LoopMedic-Linux.tar.gz.sig")
        shutil.copyfile(pkg_src, pkg)
        shutil.copyfile(sig_src, sig_path)
        # from here on, only the staged copies are read
        with open(pkg, "rb") as f:
            data = f.read()
        try:
            with open(sig_path, "rb") as f:
                sig = base64.b64decode(f.read().strip(), validate=True)
        except ValueError:
            return refuse(2, "the signature file is damaged")
        key = None
        if dry and a.test_key:
            with open(a.test_key, encoding="utf-8") as f:
                k = json.load(f)
            e = int.from_bytes(base64.b64decode(k["e"]), "big")
            key = [(int.from_bytes(base64.b64decode(k[x]), "big"), e) for x in ("n", "n2") if k.get(x)]
        if not verify_signature(data, sig, key):
            return refuse(2, "the package FAILED the signature check in the protected folder - please tell the author")
        x = os.path.join(stage, "x")
        with tarfile.open(pkg) as tar:
            for m in tar.getmembers():   # nothing outside the folder, no links or devices
                if m.name.startswith("/") or ".." in m.name.replace("\\", "/").split("/") or not (m.isfile() or m.isdir()):
                    return refuse(4, f"the package has an unexpected file in it ({m.name})")
            if hasattr(tarfile, "data_filter"):   # Python 3.12+: also refuses links, devices and odd permissions
                tar.extractall(x, filter="data")
            else:
                tar.extractall(x)
        new_py = os.path.join(x, "LoopMedic-Linux", "loopmedic", "loopmedic.py")
        setup = os.path.join(x, "LoopMedic-Linux", "loopmedic", "setup_loopmedic.py")
        if not (os.path.isfile(new_py) and os.path.isfile(setup)):
            return refuse(4, "the package has no setup script - download it from GitHub and run install.sh")
        with open(new_py, encoding="utf-8") as f:
            m = re.search(r'^VERSION = "(\d+\.\d+\.\d+)"', f.read(), re.M)
        new_v = tuple(int(p) for p in m.group(1).split(".")) if m else None
        now_v = tuple(int(p) for p in VERSION.split("."))
        if not new_v:
            return refuse(4, "can't read the package's version")
        if new_v <= now_v and not a.allow_downgrade:
            return refuse(3, f"the package is LoopMedic {m.group(1)}, not newer than the installed {VERSION} "
                             "(going back on purpose? run install.sh from the older release)")
    except (OSError, tarfile.TarError, KeyError, ValueError) as e:
        return refuse(6, f"update failed: {e}")
    print(f"Signature OK. LoopMedic {VERSION} -> {m.group(1)}.")
    cmd = [sys.executable, setup, "--update-root", "--user", a.user, "--group", a.group] + (["--allow-downgrade"] if a.allow_downgrade else [])
    if dry:
        print("DRY RUN - would run: " + " ".join(cmd))
        return 0
    r = subprocess.run(cmd)
    shutil.rmtree(stage, ignore_errors=True)
    return r.returncode


class FanWatch:
    """Dead case-fan warning + 2-3 day auto-learning for zero-RPM fan curves (warning only, never trips)."""

    def __init__(self, data_dir, log, mail):
        self.path = os.path.join(data_dir, "fan-curves.json")
        self.log, self.mail = log, mail
        self.entries, self.dirty, self.last_save = {}, False, 0.0
        try:
            if os.path.exists(self.path) and os.path.getsize(self.path) <= 128 * 1024:
                d = json.load(open(self.path, encoding="utf-8"))
                if isinstance(d, dict):
                    for k, m in d.items():
                        if isinstance(m, dict):
                            self.entries[k] = {
                                "muted": bool(m.get("muted")),
                                "cycles": int(m.get("cycles") or 0),
                                "first_cycle": parse_when(m.get("firstCycle")),
                                "last_rpm": float(m.get("lastRpm") or 0),
                                "seen_spin": bool(m.get("seenSpin")),
                                "zero_since": None, "hot_zero_since": None,
                                "zero_hot": False, "warned": False, "was_idle": False,
                                "stopped_at": None, "state": "",
                            }
        except Exception:  # noqa: BLE001
            pass

    def _entry(self, fid):
        return self.entries.setdefault(fid, {
            "muted": False, "cycles": 0, "first_cycle": None, "last_rpm": 0.0, "seen_spin": False,
            "zero_since": None, "hot_zero_since": None, "zero_hot": False, "warned": False,
            "was_idle": False, "stopped_at": None, "state": "",
        })

    def save(self, force, mono):
        if not self.dirty or (not force and mono - self.last_save < 60):
            return
        self.dirty, self.last_save = False, mono
        try:
            out = {k: {"muted": v["muted"], "cycles": v["cycles"],
                       "firstCycle": to_iso(v["first_cycle"]) if v["first_cycle"] else None,
                       "lastRpm": v["last_rpm"], "seenSpin": v["seen_spin"]}
                   for k, v in self.entries.items()}
            write_json_durable(self.path, out)
        except OSError:
            pass

    def mute(self, fid):
        if not fid:
            return
        e = self._entry(fid)
        e["muted"], e["warned"] = True, False
        e["state"] = "idle" if e["zero_since"] is not None else ""
        self.dirty = True
        self.log(f"Case fan muted ({fid}): won't warn when idle.")

    @staticmethod
    def is_learned(e, now, learn_days):
        """Known to switch itself off: 3+ clean stop/start cycles, the first one learn_days or more ago."""
        return e["cycles"] >= 3 and e["first_cycle"] is not None and (now - e["first_cycle"]).total_seconds() >= learn_days * 86400

    def update(self, fid, name, rpm, temp, mono, now, stop_s, cool_stop_s, hot_stop_s=120, learn_days=2.0):
        """Rules (all warning only):
          1. Every fan: stopped while the CPU is >= 60 C and it stays >= 60 C for stop_s (60 s). A fan still learning
             also counts a warm-up that comes after it stopped; a learned fan only a stop that began while warm.
          2. Every fan: at 0 rpm while the CPU is >= 70 C for hot_stop_s (2 min).
          3. Learning only: at 0 rpm for cool_stop_s (15 min) at all.
        A stop that began below 55 C, never reached 60 C, lasted min(30, stop_s) s or more (not a one-reading tach
        glitch) and ended with the fan starting again on its own is one learning cycle - however long it lasted."""
        e = self._entry(fid)
        if rpm is None:
            return e
        if rpm > 0:
            if e["warned"]:
                self.log(f"Case fan {name} spinning again ({rpm:.0f} rpm).")
            if (e["zero_since"] is not None and e.get("stopped_cool") and not e["zero_hot"] and not e["muted"]
                    and mono - e["zero_since"] >= min(30, stop_s)):
                e["cycles"] += 1
                if e["first_cycle"] is None:
                    e["first_cycle"] = now
                self.dirty = True
            if not e["seen_spin"]:
                e["seen_spin"] = True
                self.dirty = True
            e.update({"last_rpm": float(rpm), "zero_since": None, "hot_zero_since": None, "warm_since": None,
                      "zero_hot": False, "stopped_cool": False, "stopped_warm": False,
                      "warned": False, "was_idle": False, "stopped_at": None, "state": ""})
            return e

        if not e["seen_spin"] or e["muted"]:
            e["state"] = "idle" if e["seen_spin"] else ""
            return e
        warm = temp is not None and temp >= 60
        if e["zero_since"] is None:
            e["zero_since"] = mono
            e["stopped_at"] = now.strftime("%H:%M")
            e["stopped_warm"] = warm
            e["stopped_cool"] = temp is not None and temp < 55
            e["zero_hot"] = False
        if warm:
            e["zero_hot"] = True
            if e.get("warm_since") is None:
                e["warm_since"] = mono
        else:
            e["warm_since"] = None
        if temp is not None and temp >= 70:
            if e["hot_zero_since"] is None:
                e["hot_zero_since"] = mono
        else:
            e["hot_zero_since"] = None

        learned = self.is_learned(e, now, learn_days)
        held = mono - e["zero_since"]
        hot_rule = e["hot_zero_since"] is not None and mono - e["hot_zero_since"] >= hot_stop_s
        if learned:
            is_stopped = hot_rule or (e.get("stopped_warm") and e.get("warm_since") is not None
                                      and mono - e["warm_since"] >= stop_s)
        else:
            is_stopped = hot_rule or (e["zero_hot"] and held >= stop_s) or held >= cool_stop_s

        if is_stopped:
            e["state"], e["was_idle"] = "stopped", False
            if not e["warned"]:
                e["warned"] = True
                msg = f"Case fan {name} stopped at {e['stopped_at']} (was {e['last_rpm']:,.0f} rpm)."
                self.log(f"WARNING: {msg}", 4)
                self.mail.send(
                    f"Case fan stopped: {name}",
                    msg + "\n\nThis is a warning only (LoopMedic will not power off for a case fan). "
                          'If this fan uses a zero-RPM curve, click "It\'s meant to be off" in the tray.',
                    False,
                )
        else:
            e["state"], e["was_idle"] = "idle", True
        return e


def _build_fans(fans, pump, rpm, temp, mono, now, fan_watch, a):
    out = []
    for f in fans:
        is_pump = bool(pump and f.id == pump.id)
        fr = rpm if is_pump else f.read()
        d = {"id": f.id, "name": f.label, "rpm": fr, "pump": is_pump}
        if not is_pump:
            fw = fan_watch.update(f.id, f.label, fr, temp, mono, now, max(2, a.fan_stop_seconds), max(2, a.fan_cool_stop_seconds),
                                  max(2, a.fan_hot_stop_seconds), max(0.0, a.fan_learn_days))
            if fw["state"]:
                d["state"] = fw["state"]
                d["lastRpm"] = fw["last_rpm"]
                if fw["stopped_at"]:
                    d["stoppedAt"] = fw["stopped_at"]
        out.append(d)
    return out


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if "--apply-update" in argv:
        return apply_update(argv)
    ap = argparse.ArgumentParser(description="LoopMedic for Linux - powers off if the AIO pump stops or the CPU overheats.")
    ap.add_argument("--config", default="/etc/loopmedic/config.json")
    ap.add_argument("--cpu-limits", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "cpu-limits.json"))
    ap.add_argument("--state-dir", default="/run/loopmedic")
    ap.add_argument("--data-dir", default="/var/lib/loopmedic")
    ap.add_argument("--control-dir", default="/var/lib/loopmedic/control")
    ap.add_argument("--log", default="/var/log/loopmedic/loopmedic.log")
    ap.add_argument("--sysfs", default="/sys")
    ap.add_argument("--proc", default="/proc")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--simulate-pump", type=float, default=-1)
    ap.add_argument("--simulate-healthy", type=int, default=0)
    ap.add_argument("--duration", type=int, default=0)
    ap.add_argument("--simulate-stall", type=int, default=0, help="freeze one check for N extra seconds (tests the Stalled log line)")
    ap.add_argument("--np-clear-seconds", type=int, default=120, help="healthy this long before 'Protecting again' (tests)")
    ap.add_argument("--stuck-seconds", type=int, default=600, help="a reading unchanged this long (pump: 3x) counts as stuck (tests)")
    ap.add_argument("--simulate-loop-error-after", type=int, default=0, help="tests: every check fails after S seconds")
    ap.add_argument("--simulate-sleep", type=int, default=0, help="pretend the PC slept N seconds (tests the after-wake reset)")
    ap.add_argument("--simulate-sleep-at", type=int, default=10, help="when --simulate-sleep happens (seconds after start)")
    ap.add_argument("--selftest-interval-hours", type=float, default=24 * 30)
    ap.add_argument("--selftest-min-uptime", type=float, default=600)
    ap.add_argument("--fake-selftest-fail", default="", help="tests: if this file exists, the self-test fails")
    ap.add_argument("--mail", default="/etc/loopmedic/mail.json", help="email alert settings (optional)")
    ap.add_argument("--mail-check-seconds", type=float, default=60, help="date check for mail.json changes inotify missed")
    ap.add_argument("--test-mail", action="store_true", help="send one test email now and exit")
    ap.add_argument("--checkup-min-days", type=float, default=CHECKUP_MIN_DAYS, help="tests: shortest period for a monthly checkup")
    ap.add_argument("--fan-stop-seconds", type=int, default=60, help="tests: seconds before a stopped case fan warns")
    ap.add_argument("--fan-cool-stop-seconds", type=int, default=900, help="tests: seconds before a cool 0-rpm fan warns while learning")
    ap.add_argument("--fan-hot-stop-seconds", type=int, default=120, help="tests: seconds at 0 rpm with the CPU >= 70 C before a case fan warns")
    ap.add_argument("--fan-learn-days", type=float, default=2.0, help="tests: zero-RPM learning period in days")
    a = ap.parse_args(argv)

    log = Log(a.log)
    prev_tail = log_tail(a.log, 60)   # the end of the previous run, read before this run writes anything
    for d in (a.state_dir, a.data_dir):
        try:
            os.makedirs(d, exist_ok=True)
        except OSError:
            pass
    status_path = os.path.join(a.state_dir, "status.json")
    last_off_path = os.path.join(a.data_dir, "last-poweroff.json")
    selftest_path = os.path.join(a.data_dir, "selftest.json")
    test_mode = a.duration > 0 or a.once
    mail_key = os.path.join(a.data_dir, "mail.key")
    if a.test_mail:
        return Mail(a.mail, mail_key, log).test_now()

    def hold_degraded(msgs, code):
        """Nothing can be watched: keep telling the tray why (it would otherwise just say Offline)."""
        log("NOT PROTECTING: " + " | ".join(msgs), 3)
        bid = read_boot_id(a.proc)
        count_not_protecting(a.data_dir, bid, boot_clock())      # for the monthly checkup
        if test_mode:
            write_status(status_path, {"at": now_iso(), "state": "DEGRADED", "version": VERSION, "degraded": msgs, "fans": []})
            mail_not_protecting(a.data_dir, a.mail, mail_key, log, bid, msgs)
            return code

        def mail_tries():   # in the background: the watchdog keep-alive below must never wait on a mail server
            for _ in range(5):
                if mail_not_protecting(a.data_dir, a.mail, mail_key, log, bid, msgs):
                    return
                time.sleep(120)
        threading.Thread(target=mail_tries, daemon=True, name="mail").start()

        def on_term_degraded(signum, frame):
            count_not_protecting(a.data_dir, bid, boot_clock())
            raise SystemExit(0)
        try:
            signal.signal(signal.SIGTERM, on_term_degraded)
        except (ValueError, OSError):
            pass
        sd_notify("READY=1")
        last_count = time.monotonic()
        while True:
            write_status(status_path, {"at": now_iso(), "state": "DEGRADED", "version": VERSION, "degraded": msgs, "fans": []})
            sd_notify("WATCHDOG=1")
            if time.monotonic() - last_count >= 60:
                last_count = time.monotonic()
                count_not_protecting(a.data_dir, bid, boot_clock())
            time.sleep(2)

    # ---- config
    try:
        with open(a.config, encoding="utf-8-sig") as f:
            cfg = json.load(f)
        if not isinstance(cfg, dict):
            raise ValueError("not a JSON object")
    except Exception as e:  # noqa: BLE001 - any problem here means "not protecting"
        log(f"ERROR: {a.config} can't be read ({e}). NOT PROTECTING. Re-run setup.")
        return hold_degraded(["config.json is broken - NOT PROTECTING. Re-run setup."], 4)

    def num(name, default):
        v = cfg.get(name)
        if v is None or isinstance(v, bool):
            return default
        try:
            return float(v)
        except (TypeError, ValueError):
            return default

    pump_min = num("PumpMinRpm", 500)                # below this = "slow" warning
    pump_stopped = num("PumpStoppedRpm", 150)        # at or below this = stopped -> trip
    pump_fail_s = num("PumpFailSeconds", 10)
    pump_fail_cool_s = num("PumpFailSecondsCool", 60)
    cool_cpu_c = num("CoolCpuTempC", 60)
    cpu_max = num("CpuMaxTempC", 0)
    cpu_hot_s = num("CpuHotSeconds", 30)
    poll_s = max(1.0, num("PollSeconds", 2))
    grace_s = num("StartupGraceSeconds", 20)
    delay_s = max(5, int(num("ShutdownDelaySeconds", 30)))
    hot_delay_s = max(2, int(num("HotShutdownDelaySeconds", 5)))
    rearm_s = num("RearmSeconds", 120)
    heartbeat_min = num("HeartbeatMinutes", 60)
    health_warmup = num("HealthWarmupSeconds", 300)    # no health samples for 5 min after start / wake
    if pump_stopped >= pump_min:
        pump_stopped = max(0.0, pump_min - 1)
    # Air cooler mode: the CPU fan takes the pump's place. Same rules, only the wording changes.
    air = str(cfg.get("CoolerType") or "").strip().lower() == "air"
    Pw, pw = ("CPU fan", "CPU fan") if air else ("Pump", "pump")
    fallback_c, limits = load_cpu_limits(a.cpu_limits)

    # ---- sensors
    sensors = scan_sensors(a.sysfs)
    problems = []
    pump = None
    pump_id = str(cfg.get("PumpSensorId") or "")
    if pump_id:
        pump = next((s for s in sensors if s.id == pump_id), None)
        if not pump:
            log(f"WARNING: {pw} sensor '{pump_id}' not found - {pw} check OFF.")
            problems.append(f"{Pw} sensor not found (BIOS/driver/kernel change?) - {pw} NOT watched. Re-run setup.")
    else:
        log(f"No {pw} sensor in config.json (no speed wire on a motherboard header) - temperature-only protection.")

    cpu_temp = None
    temp_id = str(cfg.get("CpuTempSensorId") or "")
    if temp_id:
        cpu_temp = next((s for s in sensors if s.id == temp_id), None)
    if not cpu_temp:
        cpu_temp = find_cpu_temp(sensors)
    cpu_now = cpu_model(a.proc)
    if not cpu_temp:
        log("WARNING: no CPU temperature sensor found - temperature check OFF.")
        problems.append("CPU temperature sensor not found - temperature NOT watched.")

    # ---- temperature limit: can't be switched off any more
    known = cpu_limit_for(cpu_now, limits)
    cfg_cpu = str(cfg.get("CpuName") or "")
    if cfg_cpu and cpu_now and cpu_now != cfg_cpu:
        cpu_max = known[0] if known else fallback_c
        if known and known[1]:
            cpu_hot_s = float(known[1])
        src = f"{known[2]} table" if known else "fallback"
        log(f"WARNING: CPU changed ('{cfg_cpu}' -> '{cpu_now}') - temperature trip now {cpu_max:g} C ({src}). Re-run setup to confirm.")
        problems.append(f"CPU changed to {cpu_now} - temperature trip set to {cpu_max:g} C ({src}). Re-run setup to confirm.")
    elif cpu_max <= 0 or cpu_max > 110:
        cpu_max = known[0] if known else fallback_c
        if known and known[1]:
            cpu_hot_s = float(known[1])
        log(f"CpuMaxTempC was off or out of range - the temperature trip can't be turned off; using {cpu_max:g} C "
            f"({known[2] + ' table' if known else 'fallback'}).")
    else:
        # A hand-edited limit stays between 60 C and this CPU's own max (TjMax; 105 C if the CPU isn't in the
        # table). Above TjMax the CPU throttles before it gets there, so the trip would never fire; below 60 an
        # idle CPU would trip it at every boot (a power-off loop).
        tj = cpu_tjmax_for(cpu_now, limits)
        hi = tj if tj is not None else CPU_MAX_UNKNOWN_C
        if cpu_max > hi:
            log(f"CpuMaxTempC {cpu_max:g} C is above this CPU's max ({hi:g} C, {known[2] if known else 'unknown CPU'}) "
                f"- it would never be reached; using {hi:g} C.")
            cpu_max = hi
        elif cpu_max < CPU_MIN_TRIP_C:
            log(f"CpuMaxTempC {cpu_max:g} C is below {CPU_MIN_TRIP_C:g} C - that would power off an idle PC; "
                f"using {CPU_MIN_TRIP_C:g} C.")
            cpu_max = CPU_MIN_TRIP_C
    # Pause turns off the PUMP checks only (cooler firmware/software updates stop the pump on purpose). A CPU backstop
    # stays armed at the chip's own max (TjMax; for an unknown CPU the higher of the limit and the fallback), never
    # below the normal limit.
    tj_now = cpu_tjmax_for(cpu_now, limits)
    pause_cpu_limit = max(cpu_max, tj_now if tj_now is not None else fallback_c)
    # Timing limits: the ranges setup accepts, enforced here too, so a hand edit (CpuHotSeconds: 999999)
    # can't quietly switch a trip off. Only the slow end is limited - a quicker trip is never changed.
    def limit(name, value, hi, lo=None):
        v = min(value, hi) if lo is None else min(max(value, lo), hi)
        if v != value:
            log(f"{name} = {value:g} is outside the safe range - using {v:g}.", 4)
        return v
    pump_fail_s = limit("PumpFailSeconds", pump_fail_s, 120)
    pump_fail_cool_s = limit("PumpFailSecondsCool", pump_fail_cool_s, 600)
    cpu_hot_s = limit("CpuHotSeconds", cpu_hot_s, 300)
    cool_cpu_c = limit("CoolCpuTempC", cool_cpu_c, min(90, cpu_max - 5))
    pump_stopped = limit("PumpStoppedRpm", pump_stopped, 1000, 0)
    poll_s = limit("PollSeconds", poll_s, 10)
    grace_s = limit("StartupGraceSeconds", grace_s, 120)
    delay_s = int(limit("ShutdownDelaySeconds", delay_s, 120))
    hot_delay_s = int(limit("HotShutdownDelaySeconds", hot_delay_s, min(60, delay_s)))
    rearm_s = limit("RearmSeconds", rearm_s, 3600)
    temp_check = cpu_temp is not None
    # A pump that has read "stopped" since boot isn't trusted (a misplugged speed cable reads 0 too), so the normal
    # pump trip waits for one good reading. Second path: it trips anyway if the CPU confirms the cooler is dead -
    # warm (NeverSpunTripC, 0 = the limit minus 15) while lightly loaded (<= NeverSpunMaxLoad %), for CpuHotSeconds.
    # Never below CoolCpuTempC. A busy CPU (gaming) is left to the normal CPU trip.
    never_spun_c = num("NeverSpunTripC", 0)
    if never_spun_c <= 0:
        never_spun_c = cpu_max - 15
    never_spun_c = max(never_spun_c, cool_cpu_c)
    never_spun_load = num("NeverSpunMaxLoad", 25)

    fans = fan_sensors(sensors)
    simulating = a.simulate_pump >= 0

    if not pump and not temp_check and not simulating:
        log(f"ERROR: no {pw} sensor and no CPU temperature; nothing to guard.")
        return hold_degraded(problems + ["Nothing can be watched - NOT PROTECTING."], 2)

    # ---- start-up self-check
    t0 = cpu_temp.read() if cpu_temp else None
    if cpu_temp and (t0 is None or t0 < 10 or t0 > 100):
        problems.append(f"CPU temperature reads {t0 if t0 is not None else 'nothing'} - that looks wrong, the temperature trip may not work.")
    if not a.dry_run and not test_mode:
        if hasattr(os, "geteuid") and os.geteuid() != 0:
            problems.append("Not running as root - LoopMedic could NOT power off this PC. Reinstall it.")
        if not shutil.which("systemctl") or not shutil.which("systemd-run"):
            problems.append("systemctl / systemd-run not found - LoopMedic could NOT power off this PC.")
    log("Start-up self-check: " + ("OK (sensors present, CPU " + str(t0) + " C)." if not problems else " | ".join(problems)))

    def desc(s):
        return f"{s.label} [{s.id}]" if s else "none"

    mode = "DRY RUN" if a.dry_run else "ARMED"
    start_line = (f"LoopMedic {VERSION} (Linux) started ({mode}{', air cooler' if air else ''}). {Pw}: {desc(pump)}, trips if stopped (<= {pump_stopped:g} rpm) for "
                  f"{pump_fail_s:g}s ({pump_fail_cool_s:g}s while CPU < {cool_cpu_c:g} C), slow warning below {pump_min:g} rpm. "
                  f"CPU: {desc(cpu_temp)}, max {cpu_max:g} C for {cpu_hot_s:g}s. Fans: {len(fans)}. "
                  f"Power-off after {delay_s}s ({hot_delay_s}s if the CPU is already hot).")
    log(start_line, 6)

    if a.once:
        r = a.simulate_pump if simulating else (pump.read() if pump else None)
        log(f"{Pw} rpm: {r}   CPU temp: {cpu_temp.read() if cpu_temp else None} C")
        for f in fans:
            log(f"  {f.label:<20} {f.read()} rpm   [{f.id}]")
        return 0

    # ---- email alerts (optional: mail.json)
    mail = Mail(a.mail, mail_key, log, a.mail_check_seconds).start()
    # ("Protecting again" for an earlier NOT PROTECTING email is sent from the loop, once protection has been
    #  fine for a while - so a restart loop can't send NOT PROTECTING / Protecting again back and forth.)

    # ---- why did the PC turn off last time?
    last_off = read_json(last_off_path)
    fresh_off = dict(last_off) if last_off and last_off.get("armed") and not last_off.get("reported") else None
    if last_off and last_off.get("armed") and not last_off.get("reported"):
        log(f"Last power-off by LoopMedic: {last_off.get('at')} - {last_off.get('reason')}", 4)
        mail.send("PC back on after a power-off", f"This PC is running again after LoopMedic powered it off.\n\n"
                  f"Last power-off by LoopMedic: {last_off.get('at')} - {last_off.get('reason')}\n\n"
                  "Find out why before running anything heavy. The log is /var/log/loopmedic/loopmedic.log.", True)
        last_off["reported"] = True
        write_json_durable(last_off_path, last_off)
    elif last_off and not last_off.get("armed"):
        last_off = None
    # Boot-loop guard: the last power-off was this never-spun rule and the pump hasn't spun since -> this boot only
    # warns for it. Cleared (in last-poweroff.json) the first time the pump reads OK.
    never_spun_guard = bool(last_off and last_off.get("kind") == "neverspun" and not last_off.get("cleared"))
    if never_spun_guard:
        log(f"Last power-off was for a {pw} that never spun. Not powering off again for that until the {pw} spins "
            "(the CPU trip still works).", 4)

    # ---- power-off log: move the previous boot's recording aside FIRST, then judge how that boot ended
    boot_id = read_boot_id(a.proc)

    # ---- NOT PROTECTING while running (one email per boot; mail_not_protecting keeps the mark file)
    np_lock = threading.Lock()

    def send_np(msgs):
        if not np_lock.acquire(blocking=False):
            return

        def run():
            try:
                mail_not_protecting(a.data_dir, a.mail, mail_key, log, boot_id, msgs)
            finally:
                np_lock.release()
        threading.Thread(target=run, daemon=True, name="np-mail").start()

    # systemd restarts the service when it exits or stops answering; 5 starts in an hour (this boot) means
    # protection has gaps, so that's NOT PROTECTING too (the email the review found missing).
    starts_path = os.path.join(a.data_dir, "starts.json")
    try:
        sd = read_json(starts_path)
        bc = boot_clock()
        times = [t for t in (sd.get("t") or []) if isinstance(t, (int, float)) and 0 <= bc - t < 3600] \
            if isinstance(sd, dict) and sd.get("boot") == boot_id else []
        times.append(round(bc, 1))
        write_json_durable(starts_path, {"boot": boot_id, "t": times[-20:]})
        if len(times) >= 5 and not simulating:
            log(f"Started {len(times)} times in the last hour - NOT PROTECTING properly.", 3)
            send_np([f"The LoopMedic service keeps restarting ({len(times)} starts in the last hour), so protection has gaps. See the log."])
    except Exception as e:  # noqa: BLE001 - only bookkeeping
        log(f"Couldn't count restarts ({e!r}).")
    flight_info = {"pumpLabel": pw, "pumpWatched": bool(pump or simulating), "pumpMin": pump_min, "pumpStopped": pump_stopped, "cpuMax": cpu_max}
    try:
        recorder = Recorder(a.data_dir, log, poll_s, boot_id, flight_info)
        prev = recorder.start()
    except Exception as e:  # noqa: BLE001 - a damaged file must never stop protection: set it aside, start fresh
        log(f"Power-off log: flight.json was damaged ({e!r}) - kept as flight.json.bad, starting a new one. Protection is not affected.", 4)
        set_aside(os.path.join(a.data_dir, "flight.json"))
        try:
            recorder = Recorder(a.data_dir, log, poll_s, boot_id, flight_info)
            prev = recorder.start(fresh=True)
        except Exception as e2:  # noqa: BLE001
            log(f"Power-off log is off for this run ({e2!r}). Protection is not affected.", 4)
            recorder, prev = RecordsOff(), None
    last_shutdown = None
    if prev is not None:
        try:
            last_shutdown = judge_shutdown(prev, fresh_off)
        except Exception as e:  # noqa: BLE001 - an odd recording: no verdict, nothing else changes
            log(f"Power-off log: couldn't judge the last shutdown ({e!r}).", 4)
            last_shutdown = None
        if last_shutdown:
            prev["shutdown"] = last_shutdown
            prev["logTail"] = tail_until(prev_tail, prev.get("savedAt"))
            try:
                write_file_durable(recorder.prev_path, json.dumps(prev, separators=(",", ":")))
            except OSError:
                pass
            if last_shutdown["kind"] == "unexpected":
                log(f"The PC powered off unexpectedly last time (no normal stop recorded, last reading {prev.get('savedAt')}). "
                    + last_shutdown["verdictText"], 4)
    else:
        kept = read_json_capped(recorder.prev_path) if recorder.prev_path else None
        last_shutdown = kept.get("shutdown") if kept and isinstance(kept.get("shutdown"), dict) else None
        if last_shutdown and not isinstance(last_shutdown.get("kind"), str):
            last_shutdown = None
    try:
        checkup = Checkup(a.data_dir, log, boot_id, boot_clock(), recorder.resumed_at)
    except Exception as e:  # noqa: BLE001 - same rule as above
        log(f"Monthly checkup: checkup-period.json was damaged ({e!r}) - kept as .bad, starting a new period. Protection is not affected.", 4)
        set_aside(os.path.join(a.data_dir, "checkup-period.json"))
        try:
            checkup = Checkup(a.data_dir, log, boot_id, boot_clock(), recorder.resumed_at, fresh_files=True)
        except Exception as e2:  # noqa: BLE001
            log(f"Monthly checkup is off for this run ({e2!r}). Protection is not affected.", 4)
            checkup = RecordsOff()
    if prev is not None and last_shutdown and last_shutdown["kind"] == "unexpected":
        checkup.unexpected_shutdown(last_shutdown.get("at"))
    checkup.save()
    latest_rep = latest_checkup(a.data_dir)
    recorder_err = False

    def on_term(signum, frame):
        """systemd stop / shutdown: one last clean save, then exit."""
        recorder.stop_clean()
        checkup.save()
        raise SystemExit(0)

    try:
        signal.signal(signal.SIGTERM, on_term)
    except (ValueError, OSError):
        pass

    sd_notify("READY=1")
    power = PowerOff(log)
    started = time.monotonic()
    pump_bad_since = hot_since = pump_null_since = temp_null_since = pump_slow_since = never_spun_since = None
    light_hot_since, light_hot_logged = None, False
    stuck_temp_val = stuck_temp_since = stuck_load_min = stuck_load_max = None
    stuck_rpm_val = stuck_rpm_since = None
    pump_stuck_logged = False
    never_spun_held = False   # the guard stopped a never-spun trip this boot
    pump_ever_ok = pump_slow_reported = False
    # "The pump has spun this boot" survives a service restart (crash, hang, update): pump-seen.json, keyed on the
    # boot ID and the pump sensor. Without it, after any restart a pump that had already died would be held as
    # "never spun since boot" and the normal pump trip wouldn't come back.
    seen_path = os.path.join(a.data_dir, "pump-seen.json")
    seen_saved = False
    if not simulating and pump and boot_id:
        sn = read_json(seen_path)
        if isinstance(sn, dict) and sn.get("boot") == boot_id and sn.get("sensor") == pump.id:
            pump_ever_ok = seen_saved = True
            log(f"{Pw} already spun earlier this boot (before the restart) - the normal {pw} trip is armed.")
    last_heartbeat = time.monotonic()
    cooldown_until = 0.0
    max_temp = min_rpm = max_rpm = None
    accepted = pending = None        # the pump reading the watchdog believes / a jump waiting for confirmation
    jump_hour, jump_count, glitches = -1, 0, 0
    stall_hour, stall_count, stall_sim_done = -1, 0, False
    last_check = time.monotonic()
    day = datetime.now().date()
    day_max_temp = day_min_pump = None
    trip = None                       # a REAL trip only (dict: kind, reason, started, deadline_mono, ...); real checks run while None
    # A test from the tray lives apart from real trips, so the real checks keep running during it, and a real
    # trip ends a running test. At most one test every 5 minutes (any local user can ask for one).
    test = None
    TEST_EVERY_S = 300
    last_test_start = float("-inf")
    last_test = datetime.now()
    was_paused = False
    pause_end_mono, pause_mtime, pause_until_wall = 0.0, None, None
    last_degraded = last_degraded_mail = ""
    selftest = read_json(selftest_path)
    selftest_problem = None
    if selftest and selftest.get("ok") is False:
        selftest_problem = f"Monthly self-test FAILED: {selftest.get('detail')}"

    def selftest_due(st):
        if not st or not parse_when(st.get("at")):
            return a.selftest_min_uptime
        interval = a.selftest_interval_hours * 3600 if st.get("ok") else min(24 * 3600, a.selftest_interval_hours * 3600)
        left = interval - (datetime.now() - parse_when(st.get("at"))).total_seconds()
        return max(a.selftest_min_uptime, left)

    next_selftest = started + selftest_due(selftest)
    # early warning (a pump slowing down over days): EXPERIMENTAL, off unless setup switched it on
    # ("EarlyWarning": true). Only with a real pump/fan sensor, never in simulations.
    health = None
    if pump and not simulating and cfg.get("EarlyWarning") is True:
        def make_health():
            h = Health(a.data_dir, a.control_dir, pw, log, num("HealthSampleMinutes", 20), num("HealthLearnDays", 5),
                       num("HealthRecentDays", 3), num("HealthWarnPercent", 12), num("HealthMinReadings", 60),
                       lambda kind, text: mail.send(f"Early warning: {pw} slowing down" if kind == "warn" else f"{pw} speed back to normal", text))
            h.analyze(datetime.now())
            return h
        try:
            health = make_health()
        except Exception as e:  # noqa: BLE001 - a damaged file must never stop protection
            log(f"Early warning: its files were damaged ({e!r}) - kept as .bad, learning again. Protection is not affected.", 4)
            set_aside(os.path.join(a.data_dir, "health.json"))
            set_aside(os.path.join(a.data_dir, "health-samples.jsonl"))
            try:
                health = make_health()
            except Exception as e2:  # noqa: BLE001
                log(f"Early warning switched off for this run ({e2!r}). Protection is not affected.", 4)
                health = None
    cpu_load = CpuLoad(a.proc)
    last_wake = started
    # After a sleep, no trip for WAKE_GRACE_S and every trip timer starts again (as on Windows). The monotonic
    # clock stops while suspended, so a sleep shows up only as CLOCK_BOOTTIME running ahead of it; fans can read
    # 0 for a moment while waking up, and a timer started just before the sleep shouldn't finish on that.
    WAKE_GRACE_S = 20
    wake_grace_until = 0.0
    last_boot_clock = boot_clock()
    sleep_offset = 0.0              # tests: --simulate-sleep adds to the boot clock
    # NOT PROTECTING while running: nothing at all is being read (pump and CPU temperature both not responding
    # for 30 s), or every check keeps failing. "Protecting again" waits until it's been fine for --np-clear-seconds.
    healthy_since = started
    np_check = True
    last_np_try = float("-inf")
    loop_err_since = None
    last_mail_test = datetime.now()
    last_fan_mute = datetime.now()
    fan_watch = FanWatch(a.data_dir, log, mail)
    tray_mismatch_logged = None

    def run_selftest():
        """The power-off path, minus the power-off: systemd can create our transient timer, and we're root."""
        if a.fake_selftest_fail and os.path.exists(a.fake_selftest_fail):
            return False, "systemd-run couldn't arm a timer (test)"
        if a.dry_run or test_mode:
            return True, "dry run - power-off path checks skipped"
        if hasattr(os, "geteuid") and os.geteuid() != 0:
            return False, "not running as root"
        r = run_quiet(["systemd-run", "--unit=loopmedic-selftest", "--on-active=1h", "--description=LoopMedic self-test (never fires)", "/bin/true"])
        run_quiet(["systemctl", "stop", "loopmedic-selftest.timer"])
        run_quiet(["systemctl", "reset-failed", "loopmedic-selftest.timer", "loopmedic-selftest.service"])
        if r.returncode != 0:
            return False, f"systemd-run couldn't arm a timer ({(r.stderr or '').strip()[:120]})"
        return True, "power-off path works (root, systemd timer armed and removed)"

    def protect(kind, reason, delay):
        nonlocal trip, test
        t = {"kind": kind, "reason": reason, "started": datetime.now(), "deadline_mono": time.monotonic() + delay,
             "hot_since": None, "hot_sent": False, "now_sent": False,
             "id": os.urandom(8).hex()}   # random per trip; cancel / power-off-now requests must name it
        if kind == "test":
            test = t
        else:
            if test:
                log("Test ended: a real trip takes over.")   # power.arm() below stops the test's countdown
                test = None
            trip = t
        dry = a.dry_run or kind == "test"
        if kind == "test":
            log(f"TEST - trip: {reason} - would power off in {delay}s (power-off runs in dry-run mode)", 6)
        elif dry:
            log(f"DRY RUN - trip: {reason} - would power off in {delay}s (power-off runs in dry-run mode)", 4)
        else:
            log(f"TRIPPED: {reason} - powering off in {delay}s unless cancelled.", 2)
            # written now (the systemd timer does the power-off, not us): read after the restart
            write_json_durable(last_off_path, {"at": now_iso(), "reason": reason, "kind": kind, "armed": True, "reported": False})
        power.arm(delay, dry)
        if kind != "test":   # all of this AFTER the power-off is armed, and in the background - never holds up the countdown
            minute = ""
            try:
                recorder.mark_trip(kind, reason)
                if not dry:
                    checkup.power_off(reason)
                minute = recorder.last_60s_text(pw)
            except Exception as e:  # noqa: BLE001 - the power-off is already armed; this is only the log
                log(f"Power-off log error (the power-off is still armed): {e!r}", 4)
            mail.send(("DRY RUN - " if dry else "") + "POWERING OFF", f"LoopMedic tripped: {reason}.\n\nThe PC powers off in {delay} s "
                      f"unless someone cancels it at the PC ({datetime.now():%Y-%m-%d %H:%M:%S})." + ("\n\n" + minute if minute else ""), True)

    def jump_log(text, now):
        nonlocal jump_hour, jump_count
        if jump_hour != now.hour:
            jump_hour, jump_count = now.hour, 0
        jump_count += 1
        if jump_count <= 20:
            log(f"{Pw} jump: " + text)
        elif jump_count == 21:
            log(f"{Pw} jump: more than 20 this hour - not logging the rest until the next hour.")

    def fmt(v):
        return "-" if v is None else f"{v:g}"

    while True:
        time.sleep(poll_s)
        try:
            read_start = time.monotonic()
            if a.simulate_stall > 0 and not stall_sim_done and read_start - started >= 4:
                stall_sim_done = True
                time.sleep(a.simulate_stall)
            if a.simulate_loop_error_after and read_start - started >= a.simulate_loop_error_after:
                raise RuntimeError("simulated loop error")
            raw = pump.read() if pump else None
            temp = cpu_temp.read() if cpu_temp else None
            mono = time.monotonic()
            now = datetime.now()
            elapsed = mono - started
            if simulating:
                raw = 2400.0 if elapsed < a.simulate_healthy else a.simulate_pump

            # Stalls: a check should land every PollSeconds; log when 10 s or more go by without one
            # (up to 20 lines an hour). The monotonic clock stops during suspend, so sleep doesn't count.
            gap = mono - last_check
            last_check = mono
            if a.simulate_sleep > 0 and not sleep_offset and elapsed >= a.simulate_sleep_at:
                sleep_offset = float(a.simulate_sleep)
            boot_now = boot_clock() + sleep_offset
            slept = (boot_now - last_boot_clock) - gap
            last_boot_clock = boot_now
            if slept >= 10:
                log(f"Woke up from sleep ({slept:.0f} s)" + (" while watching - the watch starts again" if pump_bad_since is not None or hot_since is not None
                                                         or never_spun_since is not None else "") + f"; {WAKE_GRACE_S} s to settle.")
                pump_bad_since = hot_since = never_spun_since = None
                pump_null_since = temp_null_since = pump_slow_since = None
                wake_grace_until = mono + WAKE_GRACE_S
                last_wake = mono
            if gap >= 10:
                last_wake = mono   # after a sleep or a long stall, readings settle before health sampling resumes
                if stall_hour != now.hour:
                    stall_hour, stall_count = now.hour, 0
                stall_count += 1
                if stall_count <= 20:
                    read = mono - read_start
                    why = (f"the sensor read itself took {read:.1f} s" if read >= gap / 2
                           else "the PC was too busy to run LoopMedic")
                    log(f"Stalled: no check for {gap:.0f} s ({why}).")
                elif stall_count == 21:
                    log("Stalled: more than 20 this hour - not logging the rest until the next hour.")

            # ---- the jump rule: a sudden rise must be confirmed by the next reading; drops count at once
            if raw is None:
                rpm, pending = None, None
            elif accepted is None:
                rpm = raw
            elif raw > accepted * 1.4 and raw - accepted > 100:
                if pending is not None and abs(raw - pending) <= pending * 0.25:
                    if not simulating:
                        jump_log(f"{fmt(accepted)} -> {fmt(raw)} rpm (confirmed by the next reading) (CPU {fmt(temp)} C)", now)
                    rpm, pending = raw, None
                else:
                    pending, rpm = raw, accepted
            else:
                if pending is not None:
                    # One wild reading that came straight back: tach noise. Counted in the hourly line, not logged one by one.
                    if not simulating:
                        glitches += 1
                    pending = None
                elif not simulating and accepted > 0 and abs(raw - accepted) / accepted > 0.15:
                    jump_log(f"{fmt(accepted)} -> {fmt(raw)} rpm (CPU {fmt(temp)} C)", now)
                rpm = raw
            if rpm is not None:
                accepted = rpm

            if temp is not None and (max_temp is None or temp > max_temp):
                max_temp = temp
            if rpm is not None and (min_rpm is None or rpm < min_rpm):
                min_rpm = rpm
            if rpm is not None and (max_rpm is None or rpm > max_rpm):
                max_rpm = rpm
            if now.date() != day:
                day, day_max_temp, day_min_pump = now.date(), None, None
            if temp is not None and (day_max_temp is None or temp > day_max_temp):
                day_max_temp = temp
            if rpm is not None and (day_min_pump is None or rpm < day_min_pump):
                day_min_pump = rpm
            if rpm is not None and rpm > pump_stopped:
                pump_ever_ok = True
                if not seen_saved and not simulating and pump and boot_id:
                    seen_saved = True
                    try:
                        write_json_durable(seen_path, {"boot": boot_id, "sensor": pump.id, "at": now_iso()})
                    except OSError as e:
                        log(f"Couldn't save pump-seen.json ({e}) - protection is not affected.")
                if never_spun_guard:
                    never_spun_guard = never_spun_held = False
                    last_off["cleared"] = True
                    write_json_durable(last_off_path, last_off)
                    log(f"{Pw} is spinning ({rpm:g} rpm) - the never-spun power-off is armed again.")
            load = cpu_load.read()
            if rpm is None and (pump or simulating):
                pump_null_since = pump_null_since or mono
            else:
                pump_null_since = None
            if temp is None and cpu_temp:
                temp_null_since = temp_null_since or mono
            else:
                temp_null_since = None

            end_now = a.duration > 0 and elapsed >= a.duration
            if end_now or (mono - last_heartbeat) / 60 >= heartbeat_min:
                g = f", {glitches} one-reading {pw} glitch{'' if glitches == 1 else 'es'} ignored" if glitches else ""
                log(f"OK  {pw} {fmt(rpm)} rpm, CPU {fmt(temp)} C  (since last line: CPU max {fmt(max_temp)} C, {pw} min {fmt(min_rpm)} / max {fmt(max_rpm)} rpm{g})")
                last_heartbeat, max_temp, min_rpm, max_rpm, glitches = mono, None, None, None, 0
            if end_now:
                log("Test duration reached - exiting.")
                recorder.stop_clean()
                checkup.save()
                return 0

            # --- requests from the tray app
            # A tray of another version than this service (an update replaced the files, but that copy kept running)
            # restarts itself on the new file; logged once per version seen. Only a plain x.y.z reaches the log.
            tr = read_control_json(a.control_dir, "tray.json")
            tat = parse_when(tr[0].get("at")) if tr else None
            if tat is not None and abs((now - tat).total_seconds()) < 15:
                tv = tr[0].get("version")
                tv = "older than 2.4.1" if tv is None else (tv if isinstance(tv, str) and re.fullmatch(r"\d{1,4}\.\d{1,4}\.\d{1,4}", tv) else "unknown")
                if tv == VERSION:
                    tray_mismatch_logged = None
                elif tv != tray_mismatch_logged:
                    tray_mismatch_logged = tv
                    log(f"Tray app is version {tv}, the service {VERSION} - the tray restarts itself on the new version.")
            # Pause: read once per new request, turned into a monotonic deadline: at most 30 min from when the
            # request was WRITTEN, never from a future-dated file. Clock changes can't stretch it.
            pr = read_control(a.control_dir, "pause.json", "until")
            if pr and pr[1] != pause_mtime:
                pause_mtime = pr[1]
                if pr[1] <= now + timedelta(minutes=5):
                    until = min(pr[0], pr[1] + timedelta(minutes=30))
                    remaining = (until - now).total_seconds()
                    pause_end_mono = mono + remaining if remaining > 0 else 0.0
                    pause_until_wall = until if remaining > 0 else None
            paused = mono < pause_end_mono
            if paused and not was_paused:
                log(f"PAUSED by the tray app until {pause_until_wall:%H:%M}.", 4)
            if not paused and was_paused:
                log("Pause ended - ARMED again.")
            was_paused = paused

            t = read_control_date(a.control_dir, "test.json", "requested")
            if t and t > last_test and (now - t).total_seconds() < 60 and (t - now).total_seconds() <= 5:
                last_test = t
                if trip:
                    log("Test request ignored: a real power-off countdown is running.")
                elif test:
                    log("Test request ignored: a test is already running.")
                elif mono - last_test_start < TEST_EVERY_S:
                    log(f"Test request ignored: one test every 5 minutes (next one in {math.ceil(TEST_EVERY_S - (mono - last_test_start))} s).")
                else:
                    last_test_start = mono
                    protect("test", f"TEST - simulated {pw} failure (nothing will power off)", delay_s)
            if test and not trip and control_for_trip(a.control_dir, "cancel.json", test["id"]):
                power.cancel()   # only the test's dry-run countdown is armed (a real trip would have ended the test)
                log("Test closed from the tray pop-up.")
                test = None
            if test and not test["now_sent"] and control_for_trip(a.control_dir, "poweroff.json", test["id"]):
                test["now_sent"] = True
                log("Test pop-up: 'Shut down now' pressed - test only, nothing happens.")
            if test and mono > test["deadline_mono"] + 15:
                test = None

            if trip and control_for_trip(a.control_dir, "cancel.json", trip["id"]):
                power.cancel()
                log(f"Power-off CANCELLED from the tray pop-up ({trip['reason']}). Re-arming in {rearm_s:g}s.", 5)
                mail.send("Power-off cancelled", f"Someone at the PC cancelled the power-off ({trip['reason']}). LoopMedic re-arms shortly.", True)
                if not a.dry_run:
                    try:
                        os.remove(last_off_path)
                    except OSError:
                        pass
                trip = None
                cooldown_until = mono + rearm_s

            if trip and not trip["now_sent"] and control_for_trip(a.control_dir, "poweroff.json", trip["id"]):
                trip["now_sent"] = True
                power.now('"Shut down now" pressed')

            # --- hotter, faster: a countdown that's already running is cut short if the CPU is hot
            if trip and not trip["hot_sent"] and temp is not None and temp_check:
                hot_now = temp >= cpu_max if trip["kind"] == "pump" else temp >= cpu_max + 5
                if hot_now:
                    if trip["hot_since"] is None:
                        trip["hot_since"] = mono
                    elif mono - trip["hot_since"] >= hot_delay_s and trip["deadline_mono"] - mono > hot_delay_s:
                        trip["hot_sent"] = True
                        log(f"CPU at {fmt(temp)} C during the countdown - powering off now (hotter, faster).", 2)
                        power.now("hotter, faster")
                else:
                    trip["hot_since"] = None

            if trip and mono > trip["deadline_mono"] + 15:
                if not a.dry_run:
                    log("Still running after the deadline (timer stopped by hand?). Re-arming.", 4)
                    try:
                        os.remove(last_off_path)
                    except OSError:
                        pass
                trip = None

            # --- health: what makes the protection weaker
            degraded = list(problems)
            if selftest_problem:
                degraded.append(selftest_problem)
            if pump_null_since and mono - pump_null_since >= 30:
                degraded.append(f"{Pw} sensor not responding - {pw} NOT watched right now.")
            if temp_null_since and mono - temp_null_since >= 30:
                degraded.append("CPU temperature not responding.")
            in_grace = elapsed < grace_s or mono < wake_grace_until
            never_spun_line = (f"{Pw} has read {fmt(rpm)} rpm since boot - cable moved? {Pw} trip held until it spins; "
                               "the CPU trip and a hot-at-idle check still work.")
            if (pump or simulating) and not pump_ever_ok and not in_grace and rpm is not None:
                degraded.append(never_spun_line)
            # the guard's warning: tray notification + log only - no email (whoever powers the PC back on is at it)
            held_line = (f"{Pw} hasn't spun since boot and the CPU got hot at light load. LoopMedic already powered off once "
                         f"for this, so it won't again until the {pw} spins - check the {pw}.")
            if never_spun_held:
                degraded.append(held_line)
            # Slow but spinning: warn, don't power off (eco modes, or a pump that reports a different pulse
            # count, can read low). The CPU temperature trip still covers a pump that's really failing.
            if pump_ever_ok and rpm is not None and pump_stopped < rpm < pump_min:
                pump_slow_since = pump_slow_since or mono
                if mono - pump_slow_since >= pump_fail_s:
                    degraded.append(f"{Pw} slower than usual: {rpm:g} rpm (warning below {pump_min:g}). Not powering off for this alone; "
                                    "the CPU temperature trip is still armed.")
                    if not pump_slow_reported:
                        pump_slow_reported = True
            else:
                pump_slow_since, pump_slow_reported = None, False
            # Hot while nearly idle (within 10 C of the limit at <= 10 % load) with the pump reading normal, or no pump
            # sensor: an air lock, low coolant or a blocked cold plate can look like this. A QUIET note: the log, the
            # tray panel and the monthly checkup - no pop-up, no email, no DEGRADED state (games can run a CPU warm at
            # low total load; this must never interrupt one). Never a power-off: the CPU trip is. No load reading ->
            # no note. A pump that hasn't spun has its own rule (never spun).
            light_hot = (temp_check and not in_grace and temp is not None and load is not None and temp >= cpu_max - 10
                         and load <= 10 and not ((pump or simulating) and not pump_ever_ok))
            light_hot_note = None
            if light_hot:
                light_hot_since = light_hot_since or mono
                if mono - light_hot_since >= 30:
                    light_hot_note = (f"CPU {temp:g} C at only {load:.0f}% load - warm for a nearly idle CPU. Worth checking the "
                                      "cooler (air in the loop, low coolant, a blocked cold plate, the mount).")
                    if not light_hot_logged:
                        light_hot_logged = True
                        log(f"Note: {light_hot_note} (No power-off for this; the CPU trip is still armed.)")
            else:
                if light_hot_logged:
                    log(f"Note cleared: CPU {fmt(temp)} C at {fmt(load)}% load.")
                light_hot_since, light_hot_logged = None, False
            # Stuck sensors (never a trip). CPU temperature: exactly the same value for --stuck-seconds while the CPU
            # load swung by 30+ points - a working sensor would have moved - is a DEGRADED warning. (Only "the same
            # value" isn't enough: whole-degree sensors can sit still at idle.) Pump: exactly the same rpm for 3x as
            # long is a quiet note only - some coolers report a fixed value.
            if temp is not None:
                if stuck_temp_val is None or temp != stuck_temp_val:
                    stuck_temp_val, stuck_temp_since, stuck_load_min, stuck_load_max = temp, mono, load, load
                elif load is not None:
                    stuck_load_min = load if stuck_load_min is None else min(stuck_load_min, load)
                    stuck_load_max = load if stuck_load_max is None else max(stuck_load_max, load)
                if (mono - stuck_temp_since >= a.stuck_seconds and stuck_load_min is not None
                        and stuck_load_max - stuck_load_min >= 30):
                    degraded.append(f"CPU temperature has read exactly {temp:g} C for {int((mono - stuck_temp_since) / 60)} min although the CPU load changed - "
                                    "the sensor may be stuck. The CPU trip relies on it: restart the PC, and check the sensor if it stays like this.")
            else:
                stuck_temp_val = None
            pump_stuck_note = None
            if (pump or simulating) and rpm is not None and rpm > pump_stopped:
                if stuck_rpm_val is None or rpm != stuck_rpm_val:
                    if pump_stuck_logged:
                        log(f"{Pw} reading is changing again ({fmt(rpm)} rpm).")
                    stuck_rpm_val, stuck_rpm_since, pump_stuck_logged = rpm, mono, False
                elif mono - stuck_rpm_since >= 3 * a.stuck_seconds:
                    pump_stuck_note = (f"{Pw} has read exactly {fmt(rpm)} rpm for {int((mono - stuck_rpm_since) / 60)} min. Normal for "
                                       f"coolers that report a fixed value; otherwise the reading may be stuck (a stuck reading "
                                       f"would hide a stopped {pw}).")
                    if not pump_stuck_logged:
                        pump_stuck_logged = True
                        log(f"Note: {pump_stuck_note}")
            else:
                stuck_rpm_val, pump_stuck_logged = None, False
            notes = [n for n in (light_hot_note, pump_stuck_note) if n]
            nothing_watched = (pump is None or (pump_null_since is not None and mono - pump_null_since >= 30)) and \
                (cpu_temp is None or (temp_null_since is not None and mono - temp_null_since >= 30)) and \
                (pump is not None or cpu_temp is not None)
            if nothing_watched:
                healthy_since = mono
                if mono - last_np_try >= 30:
                    np_check, last_np_try = True, mono
                    send_np(["No sensor is responding - nothing is being watched."])
            elif np_check and not simulating and mono - healthy_since >= a.np_clear_seconds and loop_err_since is None:
                np_check = False
                protecting_again(a.data_dir, mail)
            dtext = " | ".join(degraded)
            if dtext != last_degraded:
                if dtext:
                    log(f"DEGRADED: {dtext}", 4)
                elif last_degraded:
                    log("Protection back to normal.", 5)
                last_degraded = dtext
            # email: everything except the guard's line; the never-spun warning is important (retried)
            mail_lines = [d for d in degraded if d != held_line]
            mtext = " | ".join(mail_lines)
            if mtext != last_degraded_mail:
                if mtext:
                    mail.send("Warning - " + mail_lines[0].split(":")[0], "LoopMedic warning on this PC:\n\n" + "\n".join(mail_lines) +
                              "\n\nNothing has been powered off. You'll get another email when this clears.", never_spun_line in mail_lines)
                elif last_degraded_mail:
                    mail.send("Back to normal", "The earlier LoopMedic warning has cleared. Protection is back to normal.")
                last_degraded_mail = mtext

            # --- checks
            if not in_grace and not trip and mono >= cooldown_until:
                # Once a stall has started, a failed read counts as still stopped: a dying tach that alternates
                # 0 / no reading must not keep restarting the window. Only a real reading above the stopped line
                # clears it. (pump_bad_since None here means rpm has a value.)
                if not paused and (pump or simulating) and pump_ever_ok and (rpm is not None or pump_bad_since is not None):
                    if rpm is None or rpm <= pump_stopped:
                        # CPU cool -> allow longer (a firmware flash or fan calibration stops the pump briefly).
                        cool = (not simulating) and temp is not None and temp < cool_cpu_c
                        window = pump_fail_cool_s if cool else pump_fail_s
                        if pump_bad_since is None:
                            pump_bad_since = mono
                            log(f"{Pw} stopped: {rpm:g} rpm - watching" +
                                (f" (CPU cool at {temp:g} C: allowing {pump_fail_cool_s:g}s, e.g. for a firmware update)." if cool else "."), 4)
                        elif mono - pump_bad_since >= window:
                            hot = temp_check and temp is not None and temp >= cpu_max
                            protect("pump", f"{pw} at {fmt(rpm)} rpm for {int(mono - pump_bad_since)}s (CPU {fmt(temp)} C)",
                                    hot_delay_s if hot else delay_s)
                            pump_bad_since = hot_since = None
                            cooldown_until = mono + rearm_s
                    elif pump_bad_since is not None:
                        log(f"{Pw} recovered: {rpm:g} rpm.")
                        pump_bad_since = None
                else:
                    pump_bad_since = None

                # never spun since boot + CPU hot at light load = the cooler really is dead
                never_spun_hot = (not paused and (pump or simulating) and not pump_ever_ok and rpm is not None and rpm <= pump_stopped
                                  and temp is not None and temp >= never_spun_c and load is not None and load <= never_spun_load)
                if never_spun_hot and not never_spun_held:
                    if never_spun_since is None:
                        never_spun_since = mono
                        log(f"{Pw} hasn't spun since boot and the CPU is {temp:g} C at {load:.0f}% load - watching.", 4)
                    elif mono - never_spun_since >= cpu_hot_s:
                        if never_spun_guard:
                            never_spun_held = True
                            log(f"NOT powering off: {pw} hasn't spun since boot, CPU {temp:g} C at {load:.0f}% load - "
                                "already powered off once for this (boot-loop guard).", 4)
                        else:
                            protect("neverspun", f"{pw} hasn't spun since boot, CPU {temp:g} C at {load:.0f}% load", delay_s)
                            pump_bad_since = hot_since = None
                            cooldown_until = mono + rearm_s
                        never_spun_since = None
                elif never_spun_since is not None and not never_spun_hot:
                    log(f"No longer hot at light load (CPU {fmt(temp)} C, {fmt(load)}% load).")
                    never_spun_since = None

                if temp_check and not trip and temp is not None:
                    limit_now = pause_cpu_limit if paused else cpu_max
                    during = f" during a pause (backstop {pause_cpu_limit:g} C)" if paused else ""
                    # Hysteresis: once watching, it keeps counting while the CPU stays within 1 C of the limit, so a
                    # failure hovering right at the limit (94.9 / 95.1) can't keep restarting the hold time.
                    if temp >= limit_now or (hot_since is not None and temp >= limit_now - 1):
                        if hot_since is None:
                            hot_since = mono
                            log(f"CPU hot: {temp:g} C{during} - watching.", 4)
                        elif mono - hot_since >= cpu_hot_s:
                            protect("cpu", f"CPU at {temp:g} C for {int(mono - hot_since)}s{during} ({pw} {fmt(rpm)} rpm)", delay_s)
                            pump_bad_since = hot_since = None
                            cooldown_until = mono + rearm_s
                    elif hot_since is not None:
                        log(f"CPU cooled: {temp:g} C.")
                        hot_since = None

            # --- monthly self-test (the power-off path, minus the power-off)
            if mono >= next_selftest and not trip and not paused and elapsed >= a.selftest_min_uptime:
                ok, detail = run_selftest()
                selftest = {"at": now_iso(), "ok": ok, "detail": detail}
                write_json_durable(selftest_path, selftest)
                if ok:
                    log(f"Monthly self-test OK: {detail}.", 6)
                    selftest_problem = None
                    next_selftest = mono + a.selftest_interval_hours * 3600
                else:
                    log(f"Monthly self-test FAILED: {detail}.", 3)
                    mail.send("Self-test FAILED", f"The monthly LoopMedic self-test failed: {detail}.\n\nLoopMedic may not be able to power this PC off. "
                              "Reinstall it.", True)
                    selftest_problem = f"Monthly self-test FAILED: {detail}. LoopMedic may not be able to power off. Reinstall."
                    next_selftest = mono + min(24 * 3600, a.selftest_interval_hours * 3600)
                # monthly checkup, right after the self-test so it always carries a fresh result
                if checkup.due(a.checkup_min_days):
                    latest_rep = checkup.report(selftest, cpu_max, pump_min, pw, bool(pump or simulating))
                    verdict = "all good" if latest_rep["good"] else "needs a look"
                    log(f"Monthly checkup: {verdict}. " + " ".join(latest_rep["lines"]), 6 if latest_rep["good"] else 4)
                    if mail.on and (mail.cur or {}).get("monthly"):
                        mail.send(f"Monthly checkup: {verdict}", "\n".join(latest_rep["lines"]) +
                                  "\n\nLoopMedic is running on this PC. This email comes once a month (\"MonthlyCheckup\" in mail.json).",
                                  not latest_rep["good"])

            # --- email: mail.json changed? (cheap: inotify + a date check once a minute); tray test request
            mail.poll(mono)
            mt = read_control_date(a.control_dir, "mail-test.json", "at")
            if mt and mt > last_mail_test and abs((now - mt).total_seconds()) < 300:
                last_mail_test = mt
                if mail.on:
                    log("Test email requested from the tray.")
                    mail.send("test alert", mail.test_body(), True)
                else:
                    log("Test email requested, but email alerts are off (mail.json).")
            fm = read_control_json(a.control_dir, "fan-mute.json")
            fm_at = parse_when(fm[0].get("at")) if fm else None
            if fm_at and fm_at > last_fan_mute and abs((now - fm_at).total_seconds()) < 300:
                last_fan_mute = fm_at
                # Only a real case-fan sensor ID is taken, so nothing typed into the control file reaches the log.
                mute_id = fm[0].get("id")
                if isinstance(mute_id, str) and any(f.id == mute_id and not (pump and f.id == pump.id) for f in fans):
                    fan_watch.mute(mute_id)
                    fan_watch.save(True, mono)
                else:
                    log("Fan mute request ignored: not a case fan on this PC.")

            # --- early warning: health samples (warning only, never a trip)
            if health:
                try:
                    settled = elapsed >= health_warmup and mono - last_wake >= health_warmup
                    if settled and not paused and not trip and pump_ever_ok and pump_bad_since is None and rpm is not None and rpm > pump_stopped:
                        health.add(rpm, temp, load)
                    health.tick(now, mono)
                except Exception as e:  # noqa: BLE001 - warning only: switch it off rather than fail every loop
                    log(f"Early warning error - switched off until LoopMedic restarts ({e!r}). Protection is not affected.", 3)
                    health = None

            # --- power-off log + monthly checkup (they only record; they never change the protection, and a
            # problem in them can't stop this loop: the checks above have already run, the status below still runs)
            try:
                recorder.add(rpm, temp, load)
                near_limit = temp_check and temp is not None and temp >= cpu_max - 10
                slow = bool((pump or simulating) and pump_ever_ok and rpm is not None and rpm < pump_min)
                trouble = bool(trip or pump_bad_since is not None or hot_since is not None or never_spun_since is not None
                               or near_limit or slow or recorder.climb60() >= 10)
                recorder.tick(trouble)
                not_watching = any(("NOT watched" in d or "not responding" in d or "could NOT power off" in d or "self-test FAILED" in d)
                                   for d in degraded)
                checkup.tick(gap, paused, not_watching, degraded + notes, temp, rpm,
                             pump_ever_ok and not trip)
                checkup.maybe_save(mono)
            except Exception as e:  # noqa: BLE001
                if not recorder_err:
                    recorder_err = True
                    log(f"Power-off log / checkup error (protection not affected): {e!r}", 4)

            # --- status for the tray app
            # A test shows as TEST only when nothing real is going on: TRIPPED, PAUSED and WATCHING come first.
            # The trip fields describe the real trip, else the test (the tray's pop-up follows them).
            state = "ARMED"
            if in_grace:
                state = "STARTING"
            if degraded:
                state = "DEGRADED"
            if test:
                state = "TEST"
            if pump_bad_since is not None or hot_since is not None:
                state = "WATCHING"
            if paused:
                state = "PAUSED"
            if trip:
                state = "TRIPPED"
            shown = trip or test
            lo = None
            if last_off and parse_when(last_off.get("at")) and (now - parse_when(last_off.get("at"))).total_seconds() < 24 * 3600:   # tray shows it for a day
                lo = {"at": last_off.get("at"), "reason": last_off.get("reason")}
            write_status(status_path, {
                "at": now_iso(),
                "version": VERSION,
                "state": state,
                "dryRun": bool(a.dry_run),
                "coolerType": "air" if air else "aio",
                "degraded": degraded,
                "notes": notes,
                "pumpRpm": rpm,
                "cpuTemp": temp,
                "cpuName": cpu_now,
                "pumpMinRpm": pump_min,
                "pumpStoppedRpm": pump_stopped,
                "cpuMaxTemp": cpu_max if temp_check else 0,
                "dayMaxTemp": day_max_temp,
                "dayMinPump": day_min_pump,
                "pausedUntil": to_iso(pause_until_wall) if paused and pause_until_wall else None,
                "pauseCpuLimit": pause_cpu_limit if paused and temp_check else None,
                "tripKind": shown["kind"] if shown else None,
                "tripReason": shown["reason"] if shown else None,
                "tripId": shown["id"] if shown else None,
                "tripDeadline": to_iso(now + timedelta(seconds=shown["deadline_mono"] - mono)) if shown else None,
                "testAvailableIn": max(0, math.ceil(TEST_EVERY_S - (mono - last_test_start))) if last_test_start != float("-inf") else 0,
                "lastPowerOff": lo,
                "selfTest": {"at": selftest.get("at"), "ok": bool(selftest.get("ok"))} if selftest else None,
                "mail": mail.on,
                "earlyWarning": health is not None,
                # early warning: the tray shows it once as a notification (never in the panel)
                "healthWarning": health.status() if health else None,
                # power-off log: shown by the tray for a day after the shutdown ("View log")
                "lastShutdown": last_shutdown if last_shutdown and parse_when(last_shutdown.get("at"))
                and (now - parse_when(last_shutdown.get("at"))).total_seconds() < 24 * 3600 else None,
                "checkup": {k: latest_rep.get(k) for k in ("at", "title", "good", "lines")} if latest_rep else None,
                "fans": _build_fans(fans, pump, rpm, temp, mono, now, fan_watch, a),
            })
            fan_watch.save(False, mono)
            sd_notify("WATCHDOG=1")
            loop_err_since = None
        except Exception as e:  # noqa: BLE001 - the watchdog must keep running
            tb = e.__traceback__
            while tb and tb.tb_next:
                tb = tb.tb_next
            m = time.monotonic()
            if loop_err_since is None:
                loop_err_since = m
                log(f"Loop error (continuing): {e!r}" + (f" at line {tb.tb_lineno}" if tb else ""), 3)
            # Still tell the tray (it would otherwise go stale and say Offline). No WATCHDOG=1 here: if checks
            # keep failing, systemd restarts the service, which may fix it - and 5 restarts an hour emails.
            msg = f"LoopMedic's checks are failing ({e!r}) - NOT PROTECTING right now."
            write_status(status_path, {"at": now_iso(), "state": "DEGRADED", "version": VERSION, "degraded": [msg], "fans": []})
            if m - loop_err_since >= 30 and m - last_np_try >= 30:
                np_check, last_np_try, healthy_since = True, m, m
                send_np([msg])


if __name__ == "__main__":
    sys.exit(main())
