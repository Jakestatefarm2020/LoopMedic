"""LoopMedic (Linux) scenario tests - no hardware, nothing powers off, runs on any OS with Python 3.8+.

Runs the real loopmedic/loopmedic.py against fake /sys + /proc trees in throwaway folders, changes the
"readings" over time, and checks what the service did (status.json, log). Every run is a dry run.

    python3 tests/run-tests.py               all scenarios (in parallel, ~1.5 min)
    python3 tests/run-tests.py spike cancel  only the ones whose names contain these words
"""
import base64, json, os, re, socket, socketserver, shutil, subprocess, sys, tempfile, threading, time
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
SRC = os.path.join(REPO, "loopmedic", "loopmedic.py")
LIMITS = os.path.join(REPO, "loopmedic", "cpu-limits.json")
BASE = tempfile.mkdtemp(prefix="loopmedic-linux-tests-")
CPU = "AMD Ryzen 7 9800X3D 8-Core Processor"


def w(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        f.write(str(text))
    os.replace(tmp, path)


def retry(fn):
    """Windows only: the service may have the fake sysfs file open for a moment (real Linux has no such lock)."""
    for _ in range(20):
        try:
            return fn()
        except PermissionError:
            time.sleep(0.05)
    return fn()


class Rig:
    def __init__(self, name, cpu=CPU, temp=50.0, pump=2400, **cfg):
        self.root = os.path.join(BASE, name)
        self.h = os.path.join(self.root, "sys", "class", "hwmon")
        w(os.path.join(self.h, "hwmon0", "name"), "k10temp\n")
        w(os.path.join(self.h, "hwmon0", "temp1_label"), "Tctl\n")
        w(os.path.join(self.h, "hwmon1", "name"), "nct6683\n")
        for i, r in enumerate([1180, pump, 0, 0, 940, 0, 0], 1):
            w(os.path.join(self.h, "hwmon1", f"fan{i}_input"), r)
        self.set_temp(temp)
        w(os.path.join(self.root, "proc", "cpuinfo"), f"processor\t: 0\nmodel name\t: {cpu}\n")
        c = {"PumpSensorId": "nct6683|fan2", "CpuTempSensorId": "k10temp|temp1", "CpuName": CPU,
             "PumpStoppedRpm": 150, "PumpMinRpm": 500, "PumpFailSeconds": 6, "PumpFailSecondsCool": 60, "CoolCpuTempC": 60,
             "CpuMaxTempC": 90, "CpuHotSeconds": 30, "PollSeconds": 1, "StartupGraceSeconds": 3, "ShutdownDelaySeconds": 20,
             "HotShutdownDelaySeconds": 3, "RearmSeconds": 120, "HeartbeatMinutes": 60}
        c.update(cfg)
        w(os.path.join(self.root, "config.json"), json.dumps(c))
        os.makedirs(os.path.join(self.root, "control"), exist_ok=True)
        self.proc = None

    def set_load(self, pct):
        """A fake /proc/stat whose counters keep ticking at pct % busy (CpuLoad needs two different readings)."""
        self.load_pct = pct
        if getattr(self, "_ticker", None):
            return
        import threading
        path = os.path.join(self.root, "proc", "stat")
        self._stop = threading.Event()

        def tick():
            busy = idle = 1000
            while not self._stop.is_set():
                busy += self.load_pct; idle += 100 - self.load_pct
                try:
                    with open(path, "w") as f:
                        f.write(f"cpu  {busy} 0 0 {idle} 0 0 0 0 0 0\n")
                except OSError:
                    pass
                time.sleep(0.25)
        self._ticker = threading.Thread(target=tick, daemon=True)
        self._ticker.start()

    def set_pump(self, v):
        retry(lambda: w(os.path.join(self.h, "hwmon1", "fan2_input"), int(v)))

    def remove_pump(self):
        retry(lambda: os.remove(os.path.join(self.h, "hwmon1", "fan2_input")))

    def set_temp(self, c):
        w(os.path.join(self.h, "hwmon0", "temp1_input"), int(c * 1000))

    def start(self, *extra, duration=30):
        args = [sys.executable, SRC, "--config", os.path.join(self.root, "config.json"), "--cpu-limits", LIMITS,
                "--state-dir", self.root, "--data-dir", self.root, "--control-dir", os.path.join(self.root, "control"),
                "--log", os.path.join(self.root, "pg.log"), "--sysfs", os.path.join(self.root, "sys"),
                "--proc", os.path.join(self.root, "proc"), "--mail", os.path.join(self.root, "mail.json"),
                "--mail-check-seconds", "2", "--dry-run", *[str(x) for x in extra]]
        if duration:
            args += ["--duration", str(duration)]
        self.proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        return self

    def wait(self):
        try:
            return self.proc.wait(200)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            return "timeout"

    def status(self):
        try:
            with open(os.path.join(self.root, "status.json")) as f:
                return json.load(f)
        except Exception as e:  # noqa: BLE001
            return {"state": f"<no status: {e}>"}

    def next_status(self, timeout=5):
        """Wait until the service writes its next status (= it just finished one check)."""
        first = self.status().get("at")
        end = time.time() + timeout
        while time.time() < end:
            s = self.status()
            if s.get("at") != first:
                return s
            time.sleep(0.05)
        return self.status()

    def log(self):
        try:
            with open(os.path.join(self.root, "pg.log"), encoding="utf-8") as f:
                return f.read()
        except OSError:
            return ""

    def control(self, name, field, when, mtime=None, **extra):
        p = os.path.join(self.root, "control", name)
        with open(p, "w") as f:
            json.dump({field: when.astimezone().isoformat(), **extra}, f)
        if mtime is not None:
            os.utime(p, (mtime.timestamp(), mtime.timestamp()))


def expect(cond, what, p):
    if not cond:
        p.append(what)


# ---------------------------------------------------------------- scenarios
def t_pump_stops_hot():
    r = Rig("pump_stops_hot", temp=92).start(duration=20)
    time.sleep(5); r.set_pump(0)
    time.sleep(3); s1 = r.status()["state"]
    r.wait(); log = r.log(); p = []
    expect(s1 == "WATCHING", f"after stop: {s1}", p)
    expect("would power off in 3s" in log, "CPU already hot -> short countdown (hotter, faster)", p)
    expect("WOULD POWER OFF NOW" in log, "countdown reached the power-off", p)
    return p


def t_pump_stops_cool_then_warms():
    r = Rig("pump_stops_cool", temp=45).start(duration=26)
    time.sleep(5); r.set_pump(0)
    time.sleep(10); s1 = r.status()["state"]
    r.set_temp(66)
    time.sleep(3); s2 = r.status()["state"]
    r.wait(); p = []
    expect(s1 == "WATCHING", f"stopped while cool: {s1}, want WATCHING (60 s allowed)", p)
    expect(s2 == "TRIPPED", f"after CPU warmed: {s2}", p)
    return p


def t_stall_with_failed_reads_trips():
    r = Rig("stall_failed_reads", temp=70).start(duration=26)
    time.sleep(5)
    for _ in range(8):                      # dying tach: 0, no reading, 0, no reading ... (~12 s)
        r.set_pump(0); time.sleep(0.75)
        r.remove_pump(); time.sleep(0.75)
    s = r.status()
    r.wait(); p = []
    expect(s["state"] == "TRIPPED" and s.get("tripKind") == "pump", f"0 / failed reads: {s['state']}/{s.get('tripKind')}, want a pump trip", p)
    return p


def t_single_failed_read_ignored():
    r = Rig("single_failed_read", temp=50).start(duration=14)
    time.sleep(5); r.remove_pump()
    time.sleep(1.5); r.set_pump(2400)
    time.sleep(4); s = r.status()
    r.wait(); log = r.log(); p = []
    expect(s["state"] == "ARMED", f"one failed read while healthy: {s['state']}, want ARMED", p)
    expect("stopped:" not in log and "would power off" not in log, "no stall started, no trip", p)
    return p


def t_stall_then_real_recovery():
    r = Rig("stall_recovers", temp=50).start(duration=20)
    time.sleep(5); r.set_pump(0)
    time.sleep(2); r.remove_pump()          # a failed read mid-stall keeps the timer
    time.sleep(1.5); r.set_pump(2400)
    time.sleep(8); s = r.status()
    r.wait(); log = r.log(); p = []
    expect("recovered" in log, "real reading above the stopped line -> recovered", p)
    expect(s["state"] == "ARMED" and "would power off" not in log, f"timer cleared, no trip ({s['state']})", p)
    return p


def t_spike_ignored():
    r = Rig("spike_ignored").start(duration=14)
    time.sleep(5); r.next_status()
    r.set_pump(4600); s1 = r.next_status()      # the check that saw 4600
    r.set_pump(2400); s2 = r.next_status()      # back to normal on the next check
    r.wait(); p = []
    expect(s1.get("pumpRpm") == 2400 and s2.get("pumpRpm") == 2400, f"one-reading spike must not reach status ({s1.get('pumpRpm')}, {s2.get('pumpRpm')})", p)
    expect("1 one-reading pump glitch ignored" in r.log(), "glitch counted in the hourly line", p)
    return p


def t_rise_confirmed():
    r = Rig("rise_confirmed").start(duration=12)
    time.sleep(5); r.set_pump(3600)
    time.sleep(3); s = r.status().get("pumpRpm")
    r.wait(); p = []
    expect(s == 3600, f"real rise accepted after one more reading ({s})", p)
    expect("confirmed by the next reading" in r.log(), "logged", p)
    return p


def t_slow_pump_warns_only():
    r = Rig("slow_pump", temp=55).start(duration=22)
    time.sleep(5); r.set_pump(350)
    time.sleep(10); st = r.status()
    r.wait(); log = r.log(); p = []
    expect(st["state"] == "DEGRADED" and any("slower than usual" in d for d in st.get("degraded", [])), f"slow pump warning ({st['state']})", p)
    expect("trip:" not in log, "a slow, spinning pump must NOT power off", p)
    return p


def t_cancel():
    r = Rig("cancel", temp=70).start(duration=26)
    time.sleep(5); r.set_pump(0)
    time.sleep(9); st = r.status(); s1 = st["state"]
    r.control("cancel.json", "at", datetime.now(), tripId=st.get("tripId"))
    time.sleep(3); s2 = r.status()["state"]
    r.wait(); log = r.log(); p = []
    expect(s1 == "TRIPPED", f"before cancel: {s1}", p)
    expect(bool(st.get("tripId")), "status.json names the trip (tripId)", p)
    expect(s2 != "TRIPPED", f"after cancel: {s2}", p)
    expect("WOULD POWER OFF NOW" not in log, "cancelled trip must not reach power-off", p)
    return p


def t_poweroff_now():
    r = Rig("poweroff_now", temp=70).start(duration=20)
    time.sleep(5); r.set_pump(0)
    time.sleep(9); r.control("poweroff.json", "at", datetime.now(), tripId=r.status().get("tripId"))
    r.wait(); p = []
    expect('would power off now ("Shut down now" pressed)' in r.log(), "power off now honoured", p)
    return p


def t_cancel_dated_in_future_ignored():
    # A cancel.json dated an hour ahead (clock was ahead when Cancel was pressed, or a hand-made file) is
    # already there before the trip. It must not cancel the trip.
    r = Rig("cancel_future", temp=70)
    r.control("cancel.json", "at", datetime.now() + timedelta(hours=1))
    r.start(duration=48)
    time.sleep(5); r.set_pump(0)
    time.sleep(9); st = r.status()
    r.control("cancel.json", "at", datetime.now() + timedelta(hours=1), tripId=st.get("tripId"))   # right trip, but from the future
    r.wait(); log = r.log(); p = []
    expect(st["state"] == "TRIPPED", f"tripped: {st['state']}", p)
    expect("CANCELLED" not in log, "future-dated cancel ignored", p)
    expect("WOULD POWER OFF NOW" in log, "trip reached power-off", p)
    return p


def t_cancel_for_another_trip_ignored():
    r = Rig("cancel_other", temp=70).start(duration=48)
    time.sleep(5); r.set_pump(0)
    time.sleep(9); st = r.status()
    r.control("cancel.json", "at", datetime.now(), tripId="0123456789abcdef")
    r.control("poweroff.json", "at", datetime.now(), tripId="0123456789abcdef")
    r.wait(); log = r.log(); p = []
    expect(st["state"] == "TRIPPED", f"tripped: {st['state']}", p)
    expect("CANCELLED" not in log, "cancel naming another trip ignored", p)
    expect('"Shut down now" pressed' not in log, "power-off-now naming another trip ignored", p)
    expect("WOULD POWER OFF NOW" in log, "trip reached power-off on its own", p)
    return p


def t_hotter_faster_during_countdown():
    r = Rig("hot_fast", temp=70).start(duration=24)
    time.sleep(5); r.set_pump(0)
    time.sleep(9); r.set_temp(93)
    r.wait(); log = r.log(); p = []
    expect("hotter, faster" in log, "countdown cut short when the CPU got hot", p)
    return p


def t_cpu_trip():
    r = Rig("cpu_trip", CpuHotSeconds=4).start(duration=16)
    time.sleep(5); r.set_temp(91)
    time.sleep(7); s = r.status()
    r.wait(); p = []
    expect(s["state"] == "TRIPPED" and s.get("tripKind") == "cpu", f"CPU trip ({s['state']}/{s.get('tripKind')})", p)
    return p


def t_pause_keeps_cpu_backstop():
    # paused: pump at 0 and CPU over the normal limit but under the backstop -> nothing; then over the backstop -> CPU trip
    r = Rig("pause_backstop", CpuHotSeconds=4).start(duration=34)
    time.sleep(6); r.control("pause.json", "until", datetime.now() + timedelta(minutes=20))
    time.sleep(3); st = r.status()
    r.set_pump(0); r.set_temp(93)
    time.sleep(10); quiet = r.log()
    r.set_temp(97)
    r.wait(); log = r.log(); p = []
    expect(st.get("state") == "PAUSED" and st.get("pauseCpuLimit") == 95, f"paused, backstop 95 C in status.json ({st.get('state')}, {st.get('pauseCpuLimit')})", p)
    expect("DRY RUN - trip" not in quiet, "no trip while paused for a stopped pump or CPU under the backstop", p)
    expect("during a pause" in log and "DRY RUN - trip: CPU at" in log, "CPU over the backstop while paused -> CPU trip", p)
    return p


def t_pause_ends_pump_trip_armed_again():
    r = Rig("pause_ends", temp=70).start(duration=40)   # warm CPU: the normal 10 s pump window
    time.sleep(6); r.control("pause.json", "until", datetime.now() + timedelta(seconds=12))
    time.sleep(2); r.set_pump(0)
    time.sleep(9); during = r.log()
    r.wait(); log = r.log(); p = []
    expect("DRY RUN - trip" not in during, "pump at 0 while paused -> no trip", p)
    expect("Pause ended - ARMED again" in log, "pause ended", p)
    expect("DRY RUN - trip: pump at 0 rpm" in log, "after the pause the pump trip fires", p)
    return p


def t_hot_near_idle_quiet_note():
    # pump reads normal, CPU within 10 C of the limit at 5 % load -> a quiet note: status "notes" + log, NOT DEGRADED
    r = Rig("idle_hot", temp=85); r.set_load(5)
    r.start(duration=40)
    time.sleep(36); st = r.status()
    r.wait(); log = r.log(); p = []
    expect(any("nearly idle" in n for n in st.get("notes", [])), f"note in status.json ({st.get('notes')})", p)
    expect(st.get("state") == "ARMED" and not st.get("degraded"), f"stays ARMED - no warning pop-up ({st.get('state')})", p)
    expect(log.count("Note: CPU") == 1, "logged once", p)
    expect("DRY RUN - trip" not in log, "no power-off for it", p)
    return p


def t_warm_cpu_gaming_load_no_note():
    # a game: CPU warm at 20 % total load -> nothing at all
    r = Rig("gaming_warm", temp=85); r.set_load(20)
    r.start(duration=40)
    time.sleep(36); st = r.status()
    r.wait(); p = []
    expect(not st.get("notes") and not st.get("degraded"), f"no note, no warning ({st.get('notes')}, {st.get('degraded')})", p)
    return p


def t_cpu_hovering_at_limit_still_trips():
    # 0.1 C either side of the limit on every reading: the hold time must not restart on each dip
    r = Rig("cpu_hover", CpuHotSeconds=8).start(duration=18)
    stop = threading.Event()

    def flip():
        hi = True
        while not stop.is_set():
            r.set_temp(90 + (0.1 if hi else -0.1))
            hi = not hi
            time.sleep(1)
    th = threading.Thread(target=flip, daemon=True)
    time.sleep(4); th.start()
    r.wait(); stop.set(); log = r.log(); p = []
    expect("DRY RUN - trip: CPU at" in log, "trips after the hold time despite the dips", p)
    return p


def t_stuck_cpu_temp_warns():
    # the same CPU temperature while the load swings 5 % <-> 80 % -> "may be stuck" warning (never a trip)
    r = Rig("stuck_temp", temp=55).start("--stuck-seconds", 6, duration=16)
    stop = threading.Event()

    def swing():
        hi = False
        while not stop.is_set():
            r.set_load(80 if hi else 5)
            hi = not hi
            time.sleep(1 * 2)
    threading.Thread(target=swing, daemon=True).start()
    time.sleep(16 - 3); st = r.status()
    r.wait(); stop.set(); log = r.log(); p = []
    expect(st.get("state") == "DEGRADED" and any("may be stuck" in d for d in st.get("degraded", [])), f"stuck temperature warning ({st.get('state')})", p)
    expect("DRY RUN - trip" not in log, "never a power-off", p)
    return p


def t_steady_temp_at_steady_load_not_stuck():
    # a whole-degree sensor sitting still at idle is NOT stuck, and neither is a fixed-speed pump this soon
    r = Rig("steady_temp", temp=55)
    r.set_load(5)
    r.start("--stuck-seconds", 6, duration=16)
    time.sleep(16 - 3); st = r.status()
    r.wait(); p = []
    expect(not any("stuck" in d for d in st.get("degraded", [])), f"no stuck warning ({st.get('degraded')})", p)
    return p


def t_stuck_pump_quiet_note():
    # exactly the same rpm for 3 x --stuck-seconds -> a quiet note only (not DEGRADED)
    r = Rig("stuck_pump", temp=55).start("--stuck-seconds", 4, duration=22)
    time.sleep(19); st = r.status()
    r.wait(); p = []
    expect(any("has read exactly" in n for n in st.get("notes", [])), f"note in status.json ({st.get('notes')})", p)
    expect(st.get("state") == "ARMED", f"stays ARMED ({st.get('state')})", p)
    return p


def t_pause_capped():
    r = Rig("pause").start(duration=14)
    time.sleep(4); r.control("pause.json", "until", datetime(2099, 1, 1))
    time.sleep(2); pu = r.status().get("pausedUntil")
    r.control("pause.json", "until", datetime(2099, 1, 1), mtime=datetime.now() + timedelta(hours=3))
    time.sleep(3); s2 = r.status()["state"]
    r.wait(); p = []
    want = datetime.now() + timedelta(minutes=30)
    ok = pu and abs((datetime.fromisoformat(pu[:19]) - want).total_seconds()) < 120
    expect(ok, f"2099 pause capped to ~30 min ({pu})", p)
    expect(s2 == "PAUSED", f"future-dated file ignored, earlier pause kept ({s2})", p)
    return p


def t_sensor_vanishes():
    r = Rig("sensor_gone").start(duration=42)
    time.sleep(5); r.remove_pump()
    time.sleep(34); st = r.status()
    r.wait(); p = []
    expect(st["state"] == "DEGRADED" and any("not responding" in d for d in st.get("degraded", [])), f"pump sensor gone ({st.get('degraded')})", p)
    return p


def t_cpu_changed_uses_table():
    r = Rig("cpu_changed", cpu="AMD Ryzen 9 9950X 16-Core Processor").start(duration=6)
    time.sleep(5); st = r.status()
    r.wait(); p = []
    expect(st.get("cpuMaxTemp") == 95, f"9950X runs at its limit -> 95 C ({st.get('cpuMaxTemp')})", p)
    expect(any("CPU changed" in d for d in st.get("degraded", [])), "CPU change flagged", p)
    return p


def t_limit_zero_uses_table():
    r = Rig("limit_zero", CpuMaxTempC=0).start(duration=6)
    time.sleep(5); st = r.status()
    r.wait(); p = []
    expect(st.get("cpuMaxTemp") == 90, f"0 = off not allowed; 9800X3D -> 90 ({st.get('cpuMaxTemp')})", p)
    return p


def t_cpu_limit_above_tjmax():
    r = Rig("cpu_above_tj", CpuMaxTempC=104).start(duration=6)   # 9800X3D: TjMax 95
    time.sleep(5); st = r.status()
    r.wait(); p = []
    expect(st.get("cpuMaxTemp") == 95, f"104 C -> the CPU's max, 95 C ({st.get('cpuMaxTemp')})", p)
    expect("above this CPU's max" in r.log(), "logged", p)
    return p


def t_cpu_limit_too_low():
    r = Rig("cpu_too_low", temp=50, CpuMaxTempC=1).start(duration=12)
    time.sleep(5); st = r.status()
    r.wait(); log = r.log(); p = []
    expect(st.get("cpuMaxTemp") == 60, f"1 C -> 60 C ({st.get('cpuMaxTemp')})", p)
    expect("DRY RUN - trip" not in log, "no power-off at 50 C (no power-off loop)", p)
    return p


def t_cpu_limit_unknown_cpu_capped():
    r = Rig("cpu_unknown_cap", cpu="Mystery CPU 3000", CpuName="", CpuMaxTempC=109).start(duration=6)
    time.sleep(5); st = r.status()
    r.wait(); p = []
    expect(st.get("cpuMaxTemp") == 105, f"unknown CPU, 109 C -> 105 C ({st.get('cpuMaxTemp')})", p)
    return p


def t_unknown_cpu_fallback():
    r = Rig("unknown_cpu", cpu="Mystery CPU 3000", CpuName="", CpuMaxTempC=0).start(duration=6)
    time.sleep(5); st = r.status()
    r.wait(); p = []
    expect(st.get("cpuMaxTemp") == 95, f"unknown CPU -> 95 C ({st.get('cpuMaxTemp')})", p)
    return p


def t_broken_config():
    r = Rig("broken_config")
    w(os.path.join(r.root, "config.json"), "{ not json")
    r.start(duration=4)
    code = r.wait(); st = r.status(); p = []
    expect(code == 4 and st["state"] == "DEGRADED", f"exit {code}, status {st['state']}", p)
    return p


def t_test_request():
    r = Rig("test_request").start(duration=12)
    time.sleep(5); r.control("test.json", "requested", datetime.now())
    time.sleep(2); st = r.status()
    r.wait(); p = []
    expect(st["state"] == "TEST", f"state {st['state']}", p)
    return p


def t_test_then_real_pump_trip():
    # A real failure during a test: the real checks keep running, the real trip takes over, and the
    # still-open test pop-up's Cancel (it names the test) can't cancel the real trip.
    r = Rig("test_real_pump", temp=70).start(duration=40)
    time.sleep(6); r.control("test.json", "requested", datetime.now())
    time.sleep(3); st0 = r.status()
    r.set_pump(0)
    time.sleep(10); st1 = r.status()
    r.control("cancel.json", "at", datetime.now(), tripId=st0.get("tripId"))   # the test pop-up's Cancel
    time.sleep(4); st2 = r.status()
    r.wait(); log = r.log(); p = []
    expect(st0["state"] == "TEST" and st0.get("tripKind") == "test", f"test running: {st0['state']}/{st0.get('tripKind')}", p)
    expect(st1["state"] == "TRIPPED" and st1.get("tripKind") == "pump", f"real pump trip during the test: {st1['state']}/{st1.get('tripKind')}", p)
    expect("Test ended: a real trip takes over" in log, "test ended by the real trip", p)
    expect(st2["state"] == "TRIPPED", f"test's Cancel left the real trip alone: {st2['state']}", p)
    expect("CANCELLED" not in log, "nothing cancelled", p)
    expect("WOULD POWER OFF NOW" in log, "real trip reached power-off", p)
    return p


def t_test_then_real_cpu_trip():
    r = Rig("test_real_cpu", temp=50, CpuHotSeconds=10).start(duration=30)
    time.sleep(6); r.control("test.json", "requested", datetime.now())
    time.sleep(2); r.set_temp(95)
    time.sleep(16); st = r.status()
    r.wait(); log = r.log(); p = []
    expect(st["state"] == "TRIPPED" and st.get("tripKind") == "cpu", f"CPU trip while a test was running: {st['state']}/{st.get('tripKind')}", p)
    expect("Test ended: a real trip takes over" in log, "test ended by the real trip", p)
    return p


def t_test_spam_one_test_only():
    # Any local user can write test.json. Rewriting it every 5 s must give one test, not endless blindness.
    r = Rig("test_spam", temp=50, CpuHotSeconds=10).start(duration=64)
    time.sleep(6)
    for i in range(11):
        r.control("test.json", "requested", datetime.now())
        if i == 2:
            r.set_temp(95)
        time.sleep(5)
    st = r.status()
    r.wait(); log = r.log(); p = []
    expect(log.count("TEST - trip:") == 1, f"one test only (got {log.count('TEST - trip:')})", p)
    expect("Test request ignored" in log, "later requests logged and ignored", p)
    expect("TRIPPED: CPU" in log or "DRY RUN - trip: CPU" in log, "real CPU trip still fired", p)
    expect(st.get("testAvailableIn", 0) > 0, f"status says when the next test is allowed ({st.get('testAvailableIn')})", p)
    return p


def t_bad_temp_reading():
    r = Rig("bad_temp", temp=3).start(duration=6)
    time.sleep(5); st = r.status()
    r.wait(); p = []
    expect(any("looks wrong" in d for d in st.get("degraded", [])), f"implausible temp flagged ({st.get('degraded')})", p)
    return p


def t_sleep_restarts_trip_timers():
    # The pump reads 0 and the 10 s watch starts, then the PC "sleeps" (the boot clock jumps ahead). After
    # waking: 20 s to settle, then a full new watch - and a pump that's really dead still trips.
    r = Rig("sleep_reset", temp=70).start("--simulate-sleep", 60, "--simulate-sleep-at", 9, duration=50)
    time.sleep(5); r.set_pump(0)
    time.sleep(13); st1 = r.status()          # ~9 s after waking
    r.wait(); log = r.log(); p = []
    expect("Woke up from sleep" in log and "while watching" in log, "sleep detected, watch restarted", p)
    expect(st1["state"] != "TRIPPED", f"no trip during the settle time: {st1['state']}", p)
    expect("DRY RUN - trip: pump at 0 rpm" in log, "dead pump still trips after the settle time", p)
    return p


def t_restart_remembers_pump_spun():
    # The pump spins, the service restarts (same boot), then the pump is dead: the normal pump trip must fire,
    # not be held as "never spun since boot".
    r = Rig("seen_restart", temp=70); set_boot(r, "boot-s")
    r.start(duration=6); r.wait()
    r.set_pump(0)
    r.start(duration=24); r.wait()
    log = r.log(); p = []
    expect("already spun earlier this boot" in log, "remembered across the restart", p)
    expect("DRY RUN - trip: pump at 0 rpm" in log, "normal pump trip fired after the restart", p)
    return p


def t_pump_seen_other_boot_ignored():
    r = Rig("seen_old_boot", temp=70); set_boot(r, "boot-t")
    r.start(duration=6); r.wait()     # pump spins: pump-seen.json written for boot-t
    path = os.path.join(r.root, "pump-seen.json")
    rec = json.load(open(path))
    rec["boot"] = "an-earlier-boot"   # ...then pretend that was a previous boot
    w(path, json.dumps(rec))
    r.set_pump(0)
    r.start(duration=20); r.wait()
    log = r.log(); p = []
    expect("already spun earlier this boot" not in log, "an earlier boot's record doesn't count", p)
    expect("DRY RUN - trip: pump at 0 rpm" not in log, "never-spun rules apply (no plain pump trip)", p)
    return p


def t_tray_version_mismatch_logged():
    r = Rig("tray_version").start(duration=14)
    time.sleep(3); ver = r.status().get("version")
    r.control("tray.json", "at", datetime.now(), version=ver)          # same version: nothing logged
    time.sleep(3)
    r.control("tray.json", "at", datetime.now(), version="1.0.0")      # an old tray still running
    time.sleep(3)
    r.control("tray.json", "at", datetime.now(), version="1.0.0")
    time.sleep(3)
    r.control("tray.json", "at", datetime.now(), version="1.0.0\nFAKE LOG LINE")
    r.wait(); log = r.log(); p = []
    expect(log.count("Tray app is version 1.0.0,") == 1, "an old tray is logged once", p)
    expect(f"Tray app is version {ver}," not in log, "a matching tray isn't logged", p)
    expect("FAKE LOG LINE" not in log and "Tray app is version unknown," in log, "a junk version never reaches the log as-is", p)
    return p


def t_stall_logged():
    r = Rig("stall").start("--simulate-stall", 9, duration=18)
    r.wait(); p = []
    expect("Stalled: no check for" in r.log(), "stall line", p)
    return p


def t_monthly_selftest():
    r = Rig("selftest")
    fail_flag = os.path.join(r.root, "fail-selftest")
    r.start("--selftest-min-uptime", 4, "--selftest-interval-hours", 0.002, "--fake-selftest-fail", fail_flag, duration=24)
    time.sleep(8); open(fail_flag, "w").close()
    time.sleep(10); st = r.status()
    r.wait(); log = r.log(); p = []
    expect("Monthly self-test OK" in log, "first self-test OK", p)
    expect("Monthly self-test FAILED" in log, "second self-test FAILED", p)
    expect(any("self-test FAILED" in d for d in st.get("degraded", [])), "failure shows as DEGRADED", p)
    return p


def t_never_spun_hot_idle_trips():
    r = Rig("ns_trip", pump=0, temp=80, CpuHotSeconds=6)
    r.set_load(10)                         # dead pump from boot, CPU hot while nearly idle
    r.start(duration=20)
    time.sleep(16); s = r.status()
    r.wait(); log = r.log(); p = []
    expect(s["state"] == "TRIPPED" and s.get("tripKind") == "neverspun", f"never-spun trip: {s['state']}/{s.get('tripKind')}", p)
    expect("hasn't spun since boot" in log and "would power off" in log, "trip logged with its reason", p)
    return p


def t_never_spun_cool_warns_only():
    r = Rig("ns_cool", pump=0, temp=45, CpuHotSeconds=6)
    r.set_load(10)                         # cable on the wrong header, cooler fine
    r.start(duration=16)
    time.sleep(12); s = r.status()
    r.wait(); log = r.log(); p = []
    expect(s["state"] == "DEGRADED", f"cool CPU: {s['state']}, want DEGRADED (warning only)", p)
    expect("since boot - cable moved?" in log and "would power off" not in log, "warned, never tripped", p)
    return p


def t_never_spun_busy_cpu_no_trip():
    r = Rig("ns_busy", pump=0, temp=82, CpuHotSeconds=6)
    r.set_load(80)                         # misplugged pump while gaming: hot because busy
    r.start(duration=18)
    time.sleep(14); s = r.status()
    r.wait(); p = []
    expect(s["state"] == "DEGRADED", f"busy CPU: {s['state']}, want DEGRADED", p)
    expect("would power off" not in r.log(), "a busy CPU is left to the normal CPU trip", p)
    return p


def t_never_spun_no_load_sensor():
    r = Rig("ns_noload", pump=0, temp=80, CpuHotSeconds=6).start(duration=16)
    time.sleep(12); s = r.status()
    r.wait(); p = []
    expect(s["state"] == "DEGRADED" and "would power off" not in r.log(), f"no load reading -> warning only ({s['state']})", p)
    return p


def t_never_spun_boot_loop_guard():
    r = Rig("ns_guard", pump=0, temp=80, CpuHotSeconds=6)
    r.set_load(10)
    w(os.path.join(r.root, "last-poweroff.json"), json.dumps({"at": datetime.now().astimezone().isoformat(), "reason": "pump hasn't spun since boot",
                                        "kind": "neverspun", "armed": True, "reported": False}))
    r.start(duration=26)
    time.sleep(16); s1 = r.status()
    r.set_pump(2400)                       # pump fixed -> guard cleared
    r.wait(); log1 = r.log(); p = []
    with open(os.path.join(r.root, "last-poweroff.json")) as f:
        lp = json.load(f)
    expect(s1["state"] == "DEGRADED", f"guarded boot: {s1['state']}, want DEGRADED (no trip)", p)
    expect(any("already powered off once" in d for d in s1.get("degraded", [])), "tray gets the guard warning", p)
    expect("NOT powering off" in log1 and "would power off" not in log1, "alarm only, no power-off", p)
    expect(lp.get("cleared") is True and "armed again" in log1, f"pump spun -> guard cleared ({lp})", p)
    # next boot with the pump dead again: the rule works normally
    r.set_pump(0)
    r.start(duration=20)
    time.sleep(16); s2 = r.status()
    r.wait()
    expect(s2.get("tripKind") == "neverspun", f"after the guard cleared it trips again ({s2['state']}/{s2.get('tripKind')})", p)
    return p


# ---------------------------------------------------------------- updates: a throwaway signing key
# Plain-Python RSA, made fresh for each test run. The real release key is never used by the tests.
_TEST_KEY = None
_TEST_KEY_LOCK = threading.Lock()


def test_key():
    with _TEST_KEY_LOCK:                     # scenarios run in parallel: make the key once
        if not _TEST_KEY:
            _make_test_key()
        return _TEST_KEY


def _make_test_key():
    global _TEST_KEY
    import hashlib, random
    rnd = random.SystemRandom()

    def is_prime(n):
        if n % 2 == 0:
            return False
        d, r = n - 1, 0
        while d % 2 == 0:
            d, r = d // 2, r + 1
        for _ in range(24):
            x = pow(rnd.randrange(2, n - 1), d, n)
            if x in (1, n - 1):
                continue
            for _ in range(r - 1):
                x = pow(x, 2, n)
                if x == n - 1:
                    break
            else:
                return False
        return True

    def prime(bits):
        while True:
            c = rnd.getrandbits(bits) | (3 << (bits - 2)) | 1
            if all(c % p for p in (3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37)) and is_prime(c):
                return c
    e = 65537

    def pair():
        while True:
            p, q = prime(512), prime(512)
            phi = (p - 1) * (q - 1)
            if p != q and phi % e:
                return p * q, pow(e, -1, phi)
    # three keys: [0] stands in for the main release key, [1] for the backup one, [2] is a stranger's
    _TEST_KEYS[:] = [pair() for _ in range(3)]
    n, d = _TEST_KEYS[0]
    path = os.path.join(BASE, "test-key.json")
    b64 = lambda v: base64.b64encode(v.to_bytes((v.bit_length() + 7) // 8, "big")).decode()
    with open(path, "w") as f:
        json.dump({"n": b64(n), "n2": b64(_TEST_KEYS[1][0]), "e": base64.b64encode(e.to_bytes(3, "big")).decode()}, f)
    _TEST_KEY = (n, d, path)


_TEST_KEYS = []


def sign(data, which=0):
    import hashlib
    test_key()
    n, d = _TEST_KEYS[which]
    k = (n.bit_length() + 7) // 8
    di = bytes.fromhex("3031300d060960864801650304020105000420") + hashlib.sha256(data).digest()
    em = b"\x00\x01" + b"\xff" * (k - len(di) - 3) + b"\x00" + di
    return base64.b64encode(pow(int.from_bytes(em, "big"), d, n).to_bytes(k, "big"))


README_FILES = [os.path.join(REPO, "..", "README.md"), os.path.join(REPO, "README.txt")]


def release_key_fingerprints():
    """{"loopmedic.py": [SHA-256 of each built-in release key's modulus]} (the tray uses the same copy)."""
    code = ("import sys, hashlib; sys.path.insert(0, sys.argv[1]); import loopmedic as m; "
            "print(' '.join(hashlib.sha256(n.to_bytes((n.bit_length() + 7) // 8, 'big')).hexdigest().upper() "
            "for n, e in m.RELEASE_KEYS if n.bit_length() == 3072 and e == 65537))")
    out = subprocess.run([sys.executable, "-c", code, os.path.join(REPO, "loopmedic")], capture_output=True, text=True,
                         timeout=30).stdout.split()
    return {"loopmedic.py": out}


def repo_version():
    m = re.search(VERSION_RE, open(VERSION_SRC, encoding="utf-8").read(), re.M)
    return m.group(1)


VERSION_SRC = SRC
VERSION_RE = r'^VERSION = "(\d+\.\d+\.\d+)"'


def update_pkg(name, version, extra=None, tamper=False, signer=0):
    """A small signed LoopMedic-Linux.tar.gz (the parts --apply-update looks at). Returns (folder, pkg, sig)."""
    import io, tarfile
    d = os.path.join(BASE, name)
    os.makedirs(d, exist_ok=True)
    t = os.path.join(d, "LoopMedic-Linux.tar.gz")

    def add(tar, name, text):
        b = text.encode()
        ti = tarfile.TarInfo(name)
        ti.size = len(b)
        tar.addfile(ti, io.BytesIO(b))
    files = {"LoopMedic-Linux/loopmedic/loopmedic.py": f'VERSION = "{version}"\n',
             "LoopMedic-Linux/loopmedic/setup_loopmedic.py": "print('test package')\n"}
    files.update(extra or {})
    with tarfile.open(t, "w:gz") as tar:
        for k, v in files.items():
            add(tar, k, v)
    data = open(t, "rb").read()
    with open(t + ".sig", "wb") as f:
        f.write(sign(data, signer))
    if tamper:                               # changed after signing (e.g. swapped before the password prompt)
        with open(t, "ab") as f:
            f.write(b"\0" * 16)
    return d, t, t + ".sig"


def apply_update(d, pkg, sig, *extra, dry=True, key=True):
    args = [sys.executable, SRC, "--apply-update", pkg, sig, "--user", "u", "--group", "g"]
    if dry:
        args += ["--apply-dry-run", "--data-dir", d]
    if key:
        args += ["--test-key", test_key()[2]]
    r = subprocess.run(args + list(extra), capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    return r.returncode, r.stdout + r.stderr


def t_update_newer_accepted():
    d, pkg, sig = update_pkg("upd_newer", "9.9.9")
    rc, out = apply_update(d, pkg, sig)
    p = []
    expect(rc == 0 and "would run" in out, f"signed newer package: rc {rc}, {out.strip()[-200:]}", p)
    expect(os.path.exists(os.path.join(d, "staging", "x", "LoopMedic-Linux", "loopmedic", "setup_loopmedic.py")), "unpacked in staging", p)
    expect("--allow-downgrade" not in out, "no downgrade switch passed on", p)
    return p


def t_update_backup_key_accepted_unknown_key_refused():
    p = []
    d, pkg, sig = update_pkg("upd_backup_key", "9.9.9", signer=1)
    rc, out = apply_update(d, pkg, sig)
    expect(rc == 0, f"signed with the backup key: accepted (rc {rc}, {out.strip()[-160:]})", p)
    d, pkg, sig = update_pkg("upd_unknown_key", "9.9.9", signer=2)
    rc, out = apply_update(d, pkg, sig)
    expect(rc == 2 and "signature" in out, f"signed with any other key: refused (rc {rc}, want 2)", p)
    return p


def t_release_keys_match_published_fingerprints():
    # the built-in keys: two different RSA-3072 keys, and their fingerprints are the ones the READMEs publish
    import hashlib
    p = []
    fps = release_key_fingerprints()
    expect(fps and all(len(v) == 2 and len(set(v)) == 2 for v in fps.values()), f"main + backup key in each part ({fps})", p)
    expect(len({tuple(v) for v in fps.values()}) == 1, "every part carries the same two keys", p)
    for doc in README_FILES:
        if os.path.exists(doc):
            text = re.sub(r"\s+", "", open(doc, encoding="utf-8").read()).upper()
            for fp in next(iter(fps.values())):
                expect(fp in text, f"{os.path.basename(doc)} publishes {fp[:16]}...", p)
    return p


def t_update_tampered_refused():
    d, pkg, sig = update_pkg("upd_tampered", "9.9.9", tamper=True)
    rc, out = apply_update(d, pkg, sig)
    p = []
    expect(rc == 2 and "signature" in out, f"tampered package: rc {rc}, want 2 (signature)", p)
    expect(not os.path.exists(os.path.join(d, "staging", "x")), "nothing unpacked", p)
    return p


def t_update_older_refused_and_allow_downgrade():
    p = []
    for v in ("1.0.0", repo_version()):
        d, pkg, sig = update_pkg("upd_old_" + v.replace(".", "_"), v)
        rc, out = apply_update(d, pkg, sig)
        expect(rc == 3 and "not newer" in out, f"package {v}: rc {rc}, want 3 (not newer)", p)
    d, pkg, sig = update_pkg("upd_downgrade", "1.0.0")
    rc, out = apply_update(d, pkg, sig, "--allow-downgrade")
    expect(rc == 0 and "--allow-downgrade" in out, f"--allow-downgrade: rc {rc}, {out.strip()[-200:]}", p)
    return p


def t_update_path_escape_refused():
    d, pkg, sig = update_pkg("upd_escape", "9.9.9", extra={"LoopMedic-Linux/../../escaped.txt": "x"})
    rc, out = apply_update(d, pkg, sig)
    p = []
    expect(rc == 4 and "unexpected file" in out, f"tar with ../: rc {rc}, want 4", p)
    expect(not os.path.exists(os.path.join(d, "escaped.txt")), "nothing written outside", p)
    return p


def t_update_test_switches_need_dry_run():
    d, pkg, sig = update_pkg("upd_real_testkey", "9.9.9")
    rc, out = apply_update(d, pkg, sig, dry=False)        # a real run handed the test key
    p = []
    expect(rc == 6 and "can't be used for a real update" in out, f"test key on a real update: rc {rc}, want 6", p)
    return p


def t_last_poweroff_notice():
    r = Rig("last_poweroff")
    w(os.path.join(r.root, "last-poweroff.json"), json.dumps({"at": datetime.now().astimezone().isoformat(), "reason": "pump at 0 rpm for 10s",
                                                               "kind": "pump", "armed": True, "reported": False}))
    r.start(duration=5)
    time.sleep(4); st = r.status()
    r.wait(); p = []
    with open(os.path.join(r.root, "last-poweroff.json")) as f:
        lp = json.load(f)
    expect("Last power-off by LoopMedic" in r.log(), "logged at start", p)
    expect((st.get("lastPowerOff") or {}).get("reason") == "pump at 0 rpm for 10s", f"status carries it ({st.get('lastPowerOff')})", p)
    expect(lp.get("reported") is True, "marked as reported", p)
    return p


def t_air_cooler_fan_stops():
    r = Rig("air_cooler", pump=900, temp=95, CoolerType="air", PumpMinRpm=250).start(duration=16)
    time.sleep(4); st = r.status(); r.set_pump(0)
    r.wait(); log = r.log(); p = []
    expect(st.get("coolerType") == "air", f"status says air cooler ({st.get('coolerType')})", p)
    expect("air cooler" in log and "CPU fan: Fan #2" in log, "start line names the CPU fan", p)
    expect("CPU fan stopped: 0 rpm" in log, "a stopped CPU fan is watched like a stopped pump", p)
    expect("CPU fan at 0 rpm" in log and "would power off in 3s" in log, "same trip rule (CPU hot -> short countdown)", p)
    return p


def health_history(rig, days, rpm_at, per_day=24, band="light"):
    """Pre-write `days` of health samples (newest last). rpm_at(days_ago) -> median rpm for that sample."""
    now = datetime.now()
    lines = []
    for i in range(days * per_day, 0, -1):
        ago = i / per_day
        at = (now - timedelta(days=ago)).astimezone().isoformat()
        lines.append(json.dumps({"at": at, "bands": {band: [round(rpm_at(ago), 1), 45.0, 60]}}))
    with open(os.path.join(rig.root, "health-samples.jsonl"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


class FakeSmtp:
    """A tiny local mail server (plain SMTP, accepts any login) that keeps what it receives."""

    def __init__(self):
        self.mails, self.logins = [], []
        box = self

        class H(socketserver.StreamRequestHandler):
            def handle(self):
                def say(t):
                    self.wfile.write((t + "\r\n").encode())
                say("220 fake ESMTP")
                data, in_data, auth = [], False, None
                while True:
                    raw = self.rfile.readline()
                    if not raw:
                        return
                    line = raw.decode(errors="replace").rstrip("\r\n")
                    if in_data:
                        if line == ".":
                            in_data = False; box.mails.append("\n".join(data)); data = []; say("250 queued")
                        else:
                            data.append(line[1:] if line.startswith("..") else line)
                        continue
                    if auth:
                        box.logins.append(line); auth -= 1
                        say("334 UGFzc3dvcmQ6" if auth else "235 ok")
                        continue
                    cmd = line.upper()
                    if cmd.startswith("EHLO"):
                        self.wfile.write(b"250-fake\r\n250 AUTH LOGIN\r\n")
                    elif cmd.startswith("AUTH LOGIN"):
                        parts = line.split()
                        if len(parts) > 2:      # user name sent with the command
                            box.logins.append(parts[2]); auth = 1; say("334 UGFzc3dvcmQ6")
                        else:
                            auth = 2; say("334 VXNlcm5hbWU6")
                    elif cmd == "DATA":
                        in_data = True; say("354 go")
                    elif cmd == "QUIT":
                        say("221 bye"); return
                    else:
                        say("250 ok")

        self.server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def subjects(self):
        return [l for m in self.mails for l in m.split("\n") if l.lower().startswith("subject:")]


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close()
    return p


def mail_json(port, enabled=True):
    return {"Enabled": enabled, "Server": "127.0.0.1", "Port": port, "Security": "none", "Username": "alerts@example.com",
            "Password": "hunter2-test", "From": "alerts@example.com", "To": "me@example.com"}


def write_mail(rig, port, enabled=True):
    w(os.path.join(rig.root, "mail.json"), json.dumps(mail_json(port, enabled)))


def t_health_off_by_default():
    r = Rig("health_off")      # no EarlyWarning in config: the experimental feature stays off
    health_history(r, 30, lambda ago: 2050 if ago <= 3 else 2400)
    r.start(duration=6)
    time.sleep(4); st = r.status()
    r.wait(); p = []
    expect("EARLY WARNING" not in r.log(), "no early warning unless switched on", p)
    expect(st.get("earlyWarning") is False, f"status says it's off ({st.get('earlyWarning')})", p)
    return p


def t_health_dying_pump():
    r = Rig("health_dying", EarlyWarning=True)
    health_history(r, 30, lambda ago: 2050 if ago <= 3 else 2400)
    r.start(duration=6)
    time.sleep(4); st = r.status()
    r.wait(); log = r.log(); p = []
    expect("EARLY WARNING: Your pump has run 15% slower" in log, "15% slower for 3 days -> early warning", p)
    expect("slower than its normal" in ((st.get("healthWarning") or {}).get("text") or ""), "warning handed to the tray", p)
    expect(st.get("state") in ("ARMED", "STARTING") and not st.get("degraded"), f"a warning only ({st.get('state')})", p)
    return p


def t_health_slow_decline_and_raise():
    a = Rig("health_decline", EarlyWarning=True); health_history(a, 37, lambda ago: 2400 if ago >= 23 else 2400 - (23 - ago) * 20)
    b = Rig("health_raised", EarlyWarning=True); health_history(b, 30, lambda ago: 2800 if ago <= 3 else 2400)
    c = Rig("health_steady", EarlyWarning=True); health_history(c, 30, lambda ago: 2400 + (ago % 1) * 20)
    d = Rig("health_learning", EarlyWarning=True); health_history(d, 4, lambda ago: 2000 if ago <= 2 else 2400)
    e = Rig("health_too_soon", EarlyWarning=True); health_history(e, 6, lambda ago: 2000 if ago <= 1 else 2400)
    for x in (a, b, c, d, e):
        x.start(duration=5)
    for x in (a, b, c, d, e):
        x.wait()
    p = []
    expect("Learned the normal" in e.log() and "EARLY WARNING" not in e.log(), "no verdict until a full 3 days after learning", p)
    expect("Learned the normal pump speed: 2,400 rpm" in a.log() and "EARLY WARNING" in a.log(), "slow decline caught against the fixed normal", p)
    expect("EARLY WARNING: Your pump has run 17% faster" in b.log() and "air in it or low coolant" in b.log()
           and "Learning the new normal" not in b.log(), "faster -> early warning (air / low coolant?), not a silent relearn", p)
    expect("EARLY WARNING" not in c.log(), "steady pump never warns", p)
    expect("EARLY WARNING" not in d.log(), "no warning before 5 days", p)
    return p


def t_health_samples_and_relearn():
    r = Rig("health_sampling", EarlyWarning=True, HealthSampleMinutes=0.1, HealthMinReadings=3, HealthWarmupSeconds=0).start(duration=22)
    time.sleep(14)
    r.control("health-reset.json", "at", datetime.now())
    r.wait(); p = []
    path = os.path.join(r.root, "health-samples.jsonl")
    lines = open(path, encoding="utf-8").read().split("\n") if os.path.exists(path) else []
    lines = [l for l in lines if l.strip()]
    expect("Relearn requested from the tray" in r.log(), "relearn request handled", p)
    expect(len(lines) >= 1, f"samples written after the relearn ({len(lines)})", p)
    if lines:
        s = json.loads(lines[-1])
        expect("all" in s["bands"] and abs(s["bands"]["all"][0] - 2400) < 1, f"sample = median rpm of the window ({s})", p)
    return p


def t_mail_on_trip_password_scrambled():
    smtp = FakeSmtp()
    r = Rig("mail_trip", temp=92)
    write_mail(r, smtp.port)
    r.start(duration=18)
    time.sleep(5); r.set_pump(0)
    r.wait(); log = r.log(); p = []
    text = open(os.path.join(r.root, "mail.json"), encoding="utf-8").read()
    expect("hunter2-test" not in text and '"PasswordProtected"' in text, "password scrambled in mail.json", p)
    expect(any("POWERING OFF" in s for s in smtp.subjects()), f"power-off email received ({smtp.subjects()})", p)
    expect(not any(smtp.logins), "no login sent over a plain (\"Security\": \"none\") connection", p)
    expect("Username and password NOT sent" in log, "and the log says why", p)
    # the scrambled password still reads back (it is sent once STARTTLS is used)
    code = ("import sys, json; sys.path.insert(0, sys.argv[1]); import loopmedic as m; "
            "mm = m.Mail(sys.argv[2], sys.argv[3], print); print(mm._unprotect(json.load(open(sys.argv[2]))['PasswordProtected']))")
    back = subprocess.run([sys.executable, "-c", code, os.path.join(REPO, "loopmedic"), os.path.join(r.root, "mail.json"),
                           os.path.join(r.root, "mail.key")], capture_output=True, text=True, timeout=30).stdout.strip()
    expect(back.endswith("hunter2-test"), f"the scrambled password decodes back ({back[-20:]!r})", p)
    expect("WOULD POWER OFF NOW" in log, "the power-off still happened", p)
    expect(any("POWERING OFF" in m and "Readings from the last minute" in m for m in smtp.mails), "power-off email carries the last minute", p)
    return p


def t_mail_reload_bad_json_and_warning():
    smtp = FakeSmtp()
    r = Rig("mail_reload")
    write_mail(r, smtp.port, enabled=False)
    r.start(duration=30)
    time.sleep(4); write_mail(r, smtp.port)
    time.sleep(6)
    with open(os.path.join(r.root, "mail.json"), "w", encoding="utf-8") as f:
        f.write('{ "Enabled": true, "Server": ')
    time.sleep(5); r.set_pump(400)
    r.wait(); log = r.log(); p = []
    expect("Email alerts on" in log, "change picked up without a restart", p)
    expect("has a mistake" in log, "broken mail.json logged", p)
    expect(any("Warning" in s and "slower" in s for s in smtp.subjects()), f"warning email sent with the old settings ({smtp.subjects()})", p)
    return p


def t_mail_test_email_and_server_down():
    smtp = FakeSmtp()
    a = Rig("mail_test"); write_mail(a, smtp.port)
    out = subprocess.run([sys.executable, SRC, "--test-mail", "--mail", os.path.join(a.root, "mail.json"), "--data-dir", a.root,
                          "--log", os.path.join(a.root, "pg.log")], capture_output=True, text=True, timeout=60)
    b = Rig("mail_tray_test"); write_mail(b, smtp.port)
    b.start(duration=10)
    time.sleep(4); b.control("mail-test.json", "at", datetime.now())
    c = Rig("mail_down", temp=92); write_mail(c, free_port())
    c.start(duration=16)
    time.sleep(5); c.set_pump(0)
    b.wait(); c.wait(); p = []
    expect(out.returncode == 0 and "Test alert sent" in out.stdout, f"--test-mail ({out.returncode}: {out.stdout.strip()} {out.stderr[-200:]})", p)
    expect(sum("test alert" in s for s in smtp.subjects()) == 2, f"two test alerts ({smtp.subjects()})", p)
    log = c.log()

    def at(text):
        line = next((l for l in log.splitlines() if text in l), None)
        return datetime.strptime(line[:19], "%Y-%m-%d %H:%M:%S") if line else None
    t0, t1 = at("would power off in 3s"), at("WOULD POWER OFF NOW")
    took = (t1 - t0).total_seconds() if t0 and t1 else 999
    expect(took <= 4, f"3 s countdown kept with the mail server down ({took} s)", p)
    expect("Mail: not sent" in log, "failed send logged", p)
    return p


def t_setup_guided():
    setup_py = os.path.join(os.path.dirname(SRC), "setup_loopmedic.py")
    r = Rig("setup_guided", temp=45)
    # AIO (1), pick fan #1 (1 -> fastest, pump 2400 rpm), CPU limit "80c", early warning "n", skip mail "n"
    out = subprocess.run(
        [sys.executable, setup_py, "--cli", "--sysfs", os.path.join(r.root, "sys"), "--proc", os.path.join(r.root, "proc"), "--out-dir", r.root],
        input="1\n1\n80c\nn\nn\n", capture_output=True, text=True, timeout=60,
    )
    cfg = json.load(open(os.path.join(r.root, "config.json"), encoding="utf-8"))
    p = []
    expect(out.returncode == 0, f"setup exited {out.returncode}: {out.stderr.strip()}", p)
    expect(cfg.get("CoolerType") == "aio", f"CoolerType aio ({cfg.get('CoolerType')})", p)
    expect(cfg.get("PumpSensorId") == "nct6683|fan2", f"fastest fan picked ({cfg.get('PumpSensorId')})", p)
    expect(cfg.get("CpuMaxTempC") == 80, f"80c parsed as 80 ({cfg.get('CpuMaxTempC')})", p)
    expect(cfg.get("EarlyWarning") is False, "early warning off", p)
    return p


def t_dead_fan_and_zero_rpm_learning():
    r = Rig("fan_watch", temp=45)
    r.start("--fan-stop-seconds", 3, "--fan-cool-stop-seconds", 5, duration=18)
    time.sleep(3)
    w(os.path.join(r.h, "hwmon1", "fan1_input"), 0)
    time.sleep(2); st_idle = r.status()
    time.sleep(5); st_stop = r.status()
    fid = next((x.get("id") for x in st_stop.get("fans", []) if x.get("id", "").endswith("|fan1")), "")
    with open(os.path.join(r.root, "control", "fan-mute.json"), "w", encoding="utf-8") as f:
        json.dump({"id": fid, "at": datetime.now().astimezone().isoformat()}, f)
    time.sleep(3); st_mute = r.status()
    r.wait()

    r2 = Rig("fan_learned", temp=45)
    with open(os.path.join(r2.root, "fan-curves.json"), "w", encoding="utf-8") as f:
        json.dump({fid: {"muted": False, "cycles": 3, "firstCycle": (datetime.now() - timedelta(days=3)).astimezone().isoformat(), "lastRpm": 1180, "seenSpin": True}}, f)
    r2.start("--fan-stop-seconds", 3, "--fan-cool-stop-seconds", 4, duration=12)
    time.sleep(3); w(os.path.join(r2.h, "hwmon1", "fan1_input"), 0)
    time.sleep(6); st_learned = r2.status()
    r2.wait()

    p = []
    f_idle = next((x for x in st_idle.get("fans", []) if x.get("id") == fid), {})
    f_stop = next((x for x in st_stop.get("fans", []) if x.get("id") == fid), {})
    f_mute = next((x for x in st_mute.get("fans", []) if x.get("id") == fid), {})
    f_lrn = next((x for x in st_learned.get("fans", []) if x.get("id") == fid), {})
    expect(f_idle.get("state") == "idle", f"cool stop starts idle ({f_idle})", p)
    expect(f_stop.get("state") == "stopped" and st_stop.get("state") == "ARMED", f"warns stopped without tripping ({f_stop}, {st_stop.get('state')})", p)
    expect("WARNING: Case fan" in r.log(), "stopped logged", p)
    expect(f_mute.get("state") == "idle", f"mute clears stopped ({f_mute})", p)
    expect(f_lrn.get("state") == "idle", f"learned zero-RPM stays idle while cool ({f_lrn})", p)
    return p


def t_fan_rules_learned_and_learning():
    """2.5.1: the 60 C rule covers learned fans, long cool stops still count as learning cycles, 55-59 C stops don't,
    and a mute request for something that isn't a case fan is ignored (never reaches the log as typed)."""
    FID = "nct6683|fan1"
    fast = ("--fan-stop-seconds", 3, "--fan-cool-stop-seconds", 5, "--fan-hot-stop-seconds", 4)

    def curves(rig, cycles):
        with open(os.path.join(rig.root, "fan-curves.json"), "w", encoding="utf-8") as f:
            json.dump({FID: {"muted": False, "cycles": cycles, "firstCycle": (datetime.now() - timedelta(days=3)).astimezone().isoformat(),
                             "lastRpm": 1180, "seenSpin": True}}, f)

    def set_fan(rig, v):
        retry(lambda: w(os.path.join(rig.h, "hwmon1", "fan1_input"), int(v)))

    def fan(st):
        return next((x for x in st.get("fans", []) if x.get("id", "").endswith("|fan1")), {})

    # 1. learned fan stops while the CPU is already >= 60 C -> warns after --fan-stop-seconds
    a = Rig("fan_learned_warm_stop", temp=65); curves(a, 3)
    a.start(*fast, duration=12)
    time.sleep(3); set_fan(a, 0)
    time.sleep(6); st_a = a.status(); a.wait()

    # 2+3. learned fan off while cool, CPU then warms to 65 C -> stays idle; CPU reaches 72 C -> warns (hot rule)
    b = Rig("fan_learned_warmup", temp=45); curves(b, 3)
    b.start(*fast, duration=20)
    time.sleep(3); set_fan(b, 0)
    time.sleep(2); b.set_temp(65)
    time.sleep(6); st_b_warm = b.status()
    b.set_temp(72)
    time.sleep(7); st_b_hot = b.status(); b.wait()

    # 4+5. still learning (2 cycles): a long cool stop warns, the fan restarts by itself -> 3rd cycle -> learned,
    #      so the next long cool stop stays idle
    c = Rig("fan_long_stop_counts", temp=45); curves(c, 2)
    c.start(*fast, duration=22)
    time.sleep(3); set_fan(c, 0)
    time.sleep(7); st_c_warn = c.status()
    set_fan(c, 1180)
    time.sleep(3); set_fan(c, 0)
    time.sleep(7); st_c_learned = c.status(); c.wait()

    # 6. a stop that begins at 57 C (between cool and warm) is not a learning cycle; plus a bogus mute request
    d = Rig("fan_57c_no_cycle", temp=57); curves(d, 2)
    d.start(*fast, duration=22)
    time.sleep(3); set_fan(d, 0)
    time.sleep(7)
    with open(os.path.join(d.root, "control", "fan-mute.json"), "w", encoding="utf-8") as f:
        json.dump({"id": "not-a-fan\r\nWARNING: fake line", "at": datetime.now().astimezone().isoformat()}, f)
    set_fan(d, 1180)
    time.sleep(3); d.set_temp(45); set_fan(d, 0)
    time.sleep(7); st_d = d.status(); d.wait()

    p = []
    expect(fan(st_a).get("state") == "stopped" and st_a.get("state") == "ARMED", f"learned fan stopped while warm warns, no trip ({fan(st_a)}, {st_a.get('state')})", p)
    expect(fan(st_b_warm).get("state") == "idle", f"learned fan off, CPU warms to 65 C -> still idle ({fan(st_b_warm)})", p)
    expect(fan(st_b_hot).get("state") == "stopped", f"learned fan off at 72 C -> warns ({fan(st_b_hot)})", p)
    expect(fan(st_c_warn).get("state") == "stopped", f"learning: long cool stop warns ({fan(st_c_warn)})", p)
    expect(fan(st_c_learned).get("state") == "idle", f"long stop that restarted by itself counted -> learned, idle ({fan(st_c_learned)})", p)
    expect(fan(st_d).get("state") == "stopped", f"57 C stop not counted -> still learning, warns ({fan(st_d)})", p)
    expect("Fan mute request ignored" in d.log() and "not-a-fan" not in d.log(), "bogus mute ignored, not logged as typed", p)
    return p


def t_ntfy_and_discord_alerts():
    import http.server
    got = []
    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            got.append((self.path, dict(self.headers), self.rfile.read(n).decode("utf-8", "replace")))
            self.send_response(200); self.end_headers()
        def log_message(self, *a): pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    a = Rig("ntfy_discord")
    mail_path = os.path.join(a.root, "mail.json")
    with open(mail_path, "w", encoding="utf-8") as f:
        json.dump({
            "Enabled": False,
            "NtfyEnabled": True, "NtfyServer": f"http://127.0.0.1:{port}", "NtfyTopic": "lm-secret-topic-99",
            "DiscordEnabled": True, "DiscordWebhook": f"http://127.0.0.1:{port}/api/webhooks/123/abc",
        }, f)
    out = subprocess.run([sys.executable, SRC, "--test-mail", "--mail", mail_path, "--data-dir", a.root,
                          "--log", os.path.join(a.root, "pg.log")], capture_output=True, text=True, timeout=60)
    saved = json.load(open(mail_path, encoding="utf-8"))
    srv.shutdown()
    p = []
    expect(out.returncode == 0 and "ntfy" in out.stdout and "Discord" in out.stdout, f"--test-mail ntfy+discord ({out.returncode}: {out.stdout.strip()})", p)
    expect(saved.get("NtfyTopic") == "" and bool(saved.get("NtfyTopicProtected")), "ntfy topic encrypted", p)
    expect(saved.get("DiscordWebhook") == "" and bool(saved.get("DiscordWebhookProtected")), "discord webhook encrypted", p)
    expect(any(path == "/lm-secret-topic-99" for path, _, _ in got), f"ntfy POST received ({[x[0] for x in got]})", p)
    expect(any(path == "/api/webhooks/123/abc" and "LoopMedic" in body for path, _, body in got), "discord POST received", p)
    return p


def t_temperature_only():
    r = Rig("temp_only", PumpSensorId="").start(duration=6)
    time.sleep(5); st = r.status()
    r.wait(); p = []
    expect(st["state"] in ("ARMED", "STARTING"), f"temperature-only still armed ({st['state']})", p)
    expect("temperature-only protection" in r.log(), "logged", p)
    return p



# ----------------------------------------------------------------- power-off log + checkup (2.4.0)
def set_boot(rig, boot):
    w(os.path.join(rig.root, "proc", "sys", "kernel", "random", "boot_id"), boot + "\n")


def flight_doc(boot, temps, rpms, clean=False, cpu_max=90, step=1.0):
    t0 = 1000.0
    samples = [[t0 + i * step, rpm, tc, 20] for i, (tc, rpm) in enumerate(zip(temps, rpms))]
    return {"v": 1, "version": "2.4.0", "bootId": boot, "savedAt": (datetime.now() - timedelta(minutes=5)).astimezone().isoformat(),
            "savedT": samples[-1][0] if samples else 0, "trip": None, "cleanStop": clean, "samples": samples,
            "pumpLabel": "pump", "pumpWatched": True, "pumpMin": 500, "pumpStopped": 150, "cpuMax": cpu_max}


def read_rig_json(rig, name):
    try:
        with open(os.path.join(rig.root, name), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def parse_iso_age(s):
    try:
        return (datetime.now().astimezone() - datetime.fromisoformat(s)).total_seconds()
    except (TypeError, ValueError):
        return 1e9


def t_flight_clean_stop_and_new_boot():
    r = Rig("flight_clean"); set_boot(r, "boot-a")
    r.start(duration=8); r.wait(); p = []
    f1 = read_rig_json(r, "flight.json") or {}
    expect(f1.get("cleanStop") is True and f1.get("bootId") == "boot-a", f"normal stop saved as clean ({f1.get('cleanStop')})", p)
    expect(len(f1.get("samples") or []) >= 4, f"readings recorded ({len(f1.get('samples') or [])})", p)
    set_boot(r, "boot-b")
    r.start(duration=6); time.sleep(4); st = r.status(); r.wait()
    prev = read_rig_json(r, "flight-previous.json") or {}
    expect(prev.get("bootId") == "boot-a", "the earlier boot's recording was moved aside", p)
    expect(st.get("lastShutdown") is None, f"a clean shutdown shows nothing ({st.get('lastShutdown')})", p)
    expect("unexpectedly" not in r.log(), "no unexpected-shutdown line", p)
    return p


def t_flight_same_boot_restart_continues():
    r = Rig("flight_restart"); set_boot(r, "boot-a")
    w(os.path.join(r.root, "flight.json"), json.dumps(flight_doc("boot-a", [50] * 20, [2400] * 20)))
    r.start(duration=6); r.wait(); p = []
    f = read_rig_json(r, "flight.json") or {}
    expect(not os.path.exists(os.path.join(r.root, "flight-previous.json")), "same boot (service restart): nothing moved aside", p)
    expect(len(f.get("samples") or []) >= 22, f"earlier readings kept ({len(f.get('samples') or [])})", p)
    return p


def t_flight_unexpected_verdicts():
    cases = {"heat": ([60 + i for i in range(30)], [2400] * 25 + [0] * 5),     # pump stopped + CPU climbing to 89
             "normal": ([45] * 30, [2400] * 30),
             "high": ([78] * 30, [2400] * 30),
             "nodata": ([], [])}
    rigs = {}
    for k, (temps, rpms) in cases.items():
        r = Rig(f"flight_{k}"); set_boot(r, "boot-new")
        w(os.path.join(r.root, "flight.json"), json.dumps(flight_doc("boot-old", temps, rpms)))
        w(os.path.join(r.root, "pg.log"), "2026-11-28 10:00:00  OK  pump 2400 rpm, CPU 45 C  (previous run)\n")
        rigs[k] = r.start(duration=6)
    time.sleep(4)
    p = []
    for k, r in rigs.items():
        st = r.status(); r.wait()
        ls = st.get("lastShutdown") or {}
        expect(ls.get("kind") == "unexpected" and ls.get("verdict") == k, f"{k}: verdict {ls.get('verdict')} ({ls.get('verdictText')})", p)
        prev = read_rig_json(r, "flight-previous.json") or {}
        expect((prev.get("shutdown") or {}).get("verdict") == k and any("previous run" in x for x in prev.get("logTail") or []),
               f"{k}: verdict + previous log lines saved with the recording", p)
    expect("powered off unexpectedly" in rigs["heat"].log(), "logged at start-up", p)
    ck = read_rig_json(rigs["normal"], "checkup-period.json") or {}
    expect(len(ck.get("unexpected") or []) == 1, "counted for the monthly checkup", p)
    return p


def t_flight_loopmedic_poweroff():
    r = Rig("flight_lm"); set_boot(r, "boot-new")
    w(os.path.join(r.root, "flight.json"), json.dumps(flight_doc("boot-old", [70] * 30, [0] * 30)))
    w(os.path.join(r.root, "last-poweroff.json"), json.dumps({"at": datetime.now().astimezone().isoformat(), "reason": "pump stopped (0 rpm)",
                                                              "kind": "pump", "armed": True, "reported": False}))
    r.start(duration=6); time.sleep(4); st = r.status(); r.wait(); p = []
    ls = st.get("lastShutdown") or {}
    expect(ls.get("kind") == "loopmedic" and "pump stopped" in (ls.get("reason") or ""), f"LoopMedic's own power-off ({ls})", p)
    return p


def t_flight_trip_saves_at_once():
    r = Rig("flight_trip", temp=92); set_boot(r, "boot-a")
    r.start(duration=14)
    time.sleep(4); r.set_pump(0)
    time.sleep(8)
    f = read_rig_json(r, "flight.json") or {}
    r.wait(); p = []
    expect((f.get("trip") or {}).get("kind") == "pump", f"trip saved straight away ({f.get('trip')})", p)
    expect(any(x[1] == 0 for x in f.get("samples") or []), "the stopped pump is in the recording", p)
    return p


def t_flight_disk_problem_never_stops_protection():
    r = Rig("flight_ro", temp=92); set_boot(r, "boot-a")
    os.makedirs(os.path.join(r.root, "flight.json.tmp"), exist_ok=True)     # the temp file can't be created
    r.start(duration=14)
    time.sleep(4); r.set_pump(0)
    r.wait(); log = r.log(); p = []
    expect("WOULD POWER OFF NOW" in log, "the trip still happened", p)
    expect(log.count("Power-off log: couldn't save") == 1, f"logged once, not every save ({log.count('Power-off log: couldn')})", p)
    expect("Loop error" not in log, "no loop errors", p)
    return p


def t_damaged_records_never_stop_protection():
    """Every record file the service reads at start, damaged in odd ways: it still starts, watches and trips."""
    now = datetime.now().astimezone().isoformat()
    cases = {
        "same_boot_bad_samples": {"flight.json": json.dumps({"v": 1, "bootId": "boot-a", "samples": 5, "savedAt": 7})},
        "not_json": {"flight.json": "\x00 not json {", "flight-previous.json": json.dumps({"v": 1, "shutdown": "x", "samples": "y"})},
        "odd_old_recording": {"flight.json": json.dumps({"v": 1, "bootId": "old", "cleanStop": False, "cpuMax": "hot",
                                                         "samples": [["x", 1, 2, 3], [1, "a", "b", None], [2, 2400, 50, 10]]})},
        "bad_checkup": {"checkup-period.json": json.dumps({"start": "2026-11-01T00:00:00", "seconds": [], "warnings": 5,
                                                           "hottest": {"c": "hot"}, "powerOffs": {"a": 1}, "lastSeen": 3, "boot": 9})},
        "bad_history": {"checkups.json": json.dumps({"reports": [{"title": 5, "lines": 3}, "x", {"title": "Checkup (May)", "lines": "no"}]})},
    }
    rigs = []
    for name, files in cases.items():
        r = Rig("damaged_" + name, temp=92); set_boot(r, "boot-a")
        for fn, text in files.items():
            w(os.path.join(r.root, fn), text)
        r.start(duration=20)     # 4 s + 10 s stopped + a 3 s countdown, with room for a busy PC
        rigs.append((name, r))
    time.sleep(4)
    for _, r in rigs:
        r.set_pump(0)
    p = []
    for name, r in rigs:
        r.wait(); log = r.log()
        expect("WOULD POWER OFF NOW" in log, f"{name}: the trip still happened", p)
        expect("Loop error" not in log and "checkup error" not in log, f"{name}: no loop / recorder errors", p)
        st = r.status()
        expect(st.get("state") in ("TRIPPED", "ARMED", "WATCHING", "DEGRADED"), f"{name}: status written ({st.get('state')})", p)
    return p


def t_not_protecting_time_counts_in_checkup():
    """Broken settings (nothing can be watched): that time counts as "not watching" for the next checkup."""
    r = Rig("not_protecting"); set_boot(r, "boot-a")
    w(os.path.join(r.root, "config.json"), "{ not json")
    ago = (datetime.now() - timedelta(minutes=10)).astimezone().isoformat()
    w(os.path.join(r.root, "checkup-period.json"), json.dumps({"start": ago, "seconds": {"on": 100}, "boot": "boot-a", "lastSeen": ago}))
    r.start(duration=4)
    code = r.wait(); p = []
    d = read_rig_json(r, "checkup-period.json") or {}
    nw = (d.get("seconds") or {}).get("notWatching", 0)
    expect(code == 4, f"exit {code}, want 4", p)
    expect(590 <= nw <= 700, f"~10 min counted as not watching ({nw})", p)
    return p


def t_clean_stop_never_overwritten():
    """A routine save that is already on its way can't land after the normal-stop save (would look 'unexpected')."""
    import importlib.util
    import types
    sys.modules.setdefault("grp", types.ModuleType("grp"))
    spec = importlib.util.spec_from_file_location("lm_unit", SRC)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    d = tempfile.mkdtemp(prefix="lm-race-")
    rec = m.Recorder(d, lambda *a, **k: None, 2, "boot-a", {})
    rec.start(fresh=True)
    rec.add(2400, 45, 10)
    routine = rec.doc()          # taken before the stop, written after it
    rec.stop_clean()
    rec._write(routine)
    p = []
    expect(json.load(open(os.path.join(d, "flight.json")))["cleanStop"] is True, "the clean mark survived", p)
    return p


def t_damaged_health_never_stops_protection():
    """Early warning on, health.json damaged: the service starts, warns nothing odd, and still trips."""
    r = Rig("health_damaged", temp=92, EarlyWarning=True); set_boot(r, "boot-a")
    w(os.path.join(r.root, "health.json"), json.dumps({"warnedDrop": "x", "normal": [1], "warning": 5, "learnFrom": 7}))
    w(os.path.join(r.root, "health-samples.jsonl"), '{"at": "2026-11-01T00:00:00", "bands": {"all": ["a", 1, 2]}}\n[1,2]\n')
    r.start(duration=14)
    time.sleep(4); r.set_pump(0)
    r.wait(); log = r.log(); p = []
    expect("WOULD POWER OFF NOW" in log, "the trip still happened", p)
    expect("Loop error" not in log and "Traceback" not in log, "no loop errors", p)
    return p


def t_timing_limits_enforced():
    """A hand-edited config can't make a trip wait forever: the slow end is limited, a quick trip is untouched."""
    r = Rig("timing_limits", CpuHotSeconds=999999, ShutdownDelaySeconds=100000, PumpStoppedRpm=-50, PumpFailSeconds=1)
    r.start(duration=5)
    r.wait(); log = r.log(); p = []
    expect("CpuHotSeconds = 999999 is outside the safe range - using 300" in log, "CPU hot time limited to 300 s", p)
    expect("ShutdownDelaySeconds = 100000 is outside the safe range - using 120" in log, "countdown limited to 120 s", p)
    expect("PumpStoppedRpm = -50 is outside the safe range - using 0" in log, "stopped line can't go below 0", p)
    expect("PumpFailSeconds" not in log.split("started")[0], "a quicker pump trip is left alone", p)
    return p


def t_not_protecting_email_once_then_back():
    """Can't protect (broken settings): one NOT PROTECTING email per boot, then "Protecting again" once it's fixed."""
    smtp = FakeSmtp()
    r = Rig("np_mail"); set_boot(r, "boot-a"); write_mail(r, smtp.port)
    good = open(os.path.join(r.root, "config.json"), encoding="utf-8").read()
    w(os.path.join(r.root, "config.json"), "{ not json")
    r.start(duration=4); r.wait()
    r.start(duration=4); r.wait()            # the same problem again, same boot: no second email
    w(os.path.join(r.root, "config.json"), good)
    r.start("--np-clear-seconds", 3, duration=8); r.wait()
    time.sleep(1)
    subs = smtp.subjects(); p = []
    expect(sum("NOT PROTECTING" in s for s in subs) == 1, f"one NOT PROTECTING email ({subs})", p)
    expect(any("Protecting again" in s for s in subs), f"protecting-again email ({subs})", p)
    expect(not os.path.exists(os.path.join(r.root, "not-protecting-mail.json")), "marker cleared", p)
    return p


def status_age(r):
    try:
        return (datetime.now().astimezone() - datetime.fromisoformat(r.status()["at"])).total_seconds()
    except Exception:  # noqa: BLE001
        return 999


def t_loop_errors_still_report():
    """Every check fails: status.json keeps being written (DEGRADED, so the tray doesn't just go Offline) and
    NOT PROTECTING is emailed after 30 s."""
    smtp = FakeSmtp()
    r = Rig("loop_errors"); set_boot(r, "boot-l"); write_mail(r, smtp.port)
    r.start("--simulate-loop-error-after", 5, duration=46)
    time.sleep(42); st = r.status(); age = status_age(r)
    r.proc.kill(); r.wait()    # --duration is part of the check that fails here, so it never ends by itself
    log = r.log(); subs = smtp.subjects(); p = []
    expect(st["state"] == "DEGRADED", f"DEGRADED while checks fail: {st['state']}", p)
    expect(age < 5, f"status.json still being written ({age:.0f} s old)", p)
    expect(log.count("Loop error") == 1, f"logged once, not every check ({log.count('Loop error')})", p)
    expect(sum("NOT PROTECTING" in s for s in subs) == 1, f"one NOT PROTECTING email ({subs})", p)
    return p


def t_restart_loop_not_protecting():
    """systemd keeps restarting the service: the 5th start in an hour (same boot) emails NOT PROTECTING."""
    smtp = FakeSmtp()
    r = Rig("restart_loop"); set_boot(r, "boot-r"); write_mail(r, smtp.port)
    for _ in range(5):
        r.start(duration=2); r.wait()
    time.sleep(2)
    log = r.log(); subs = smtp.subjects(); p = []
    expect("Started 5 times in the last hour" in log, "restart loop noticed", p)
    expect(sum("NOT PROTECTING" in s for s in subs) == 1, f"one NOT PROTECTING email ({subs})", p)
    return p


def t_checkup_monthly_report_and_email():
    smtp = FakeSmtp()
    good = Rig("checkup_good"); set_boot(good, "boot-a")
    m = mail_json(smtp.port); m["MonthlyCheckup"] = True
    w(os.path.join(good.root, "mail.json"), json.dumps(m))
    start = (datetime.now() - timedelta(days=31)).astimezone().isoformat()
    w(os.path.join(good.root, "checkup-period.json"), json.dumps({"start": start, "seconds": {"on": 86400 * 20}, "boot": "boot-a",
                                                                   "lastSeen": datetime.now().astimezone().isoformat()}))
    bad = Rig("checkup_bad"); set_boot(bad, "boot-a")
    w(os.path.join(bad.root, "checkup-period.json"), json.dumps({"start": start, "seconds": {"on": 86400 * 20, "notWatching": 7200},
                                                                  "powerOffs": [{"at": start, "reason": "pump stopped (0 rpm)"}]}))
    early = Rig("checkup_early"); set_boot(early, "boot-a")
    w(os.path.join(early.root, "checkup-period.json"), json.dumps({"start": (datetime.now() - timedelta(days=3)).astimezone().isoformat()}))
    for r in (good, bad, early):
        r.start("--selftest-min-uptime", 3, duration=10)
    time.sleep(8); sg = good.status(); sb = bad.status()
    for r in (good, bad, early):
        r.wait()
    time.sleep(2); p = []
    cg, cb = sg.get("checkup") or {}, sb.get("checkup") or {}
    expect(cg.get("good") is True and len(cg.get("lines") or []) == 6, f"good month: 6 lines, all good ({cg})", p)
    month = f"Checkup ({datetime.now() - timedelta(days=15.5):%B})"   # named for the month it covers, not the day made
    expect(cg.get("title") == month, f"title = {month} ({cg.get('title')})", p)
    expect(cb.get("good") is False and any("by LoopMedic" in x for x in cb.get("lines") or []), f"bad month: needs a look ({cb.get('lines')})", p)
    expect(any("Monthly checkup: all good" in x for x in smtp.subjects()), f"opt-in email sent ({smtp.subjects()})", p)
    expect("Monthly checkup" not in early.log(), "no report before 20 days", p)
    np = read_rig_json(good, "checkup-period.json") or {}
    expect(parse_iso_age(np.get("start")) < 120, "a new period started", p)
    return p


def t_checkup_counts_time_not_running():
    r = Rig("checkup_gap"); set_boot(r, "boot-a")
    seen = (datetime.now() - timedelta(minutes=30)).astimezone().isoformat()
    w(os.path.join(r.root, "checkup-period.json"), json.dumps({"start": seen, "boot": "boot-a", "lastSeen": seen}))
    r.start(duration=5); r.wait(); p = []
    ck = read_rig_json(r, "checkup-period.json") or {}
    nr = (ck.get("seconds") or {}).get("notRunning") or 0
    expect(1700 < nr < 1900, f"30 min the service wasn't running on this boot is counted ({nr:.0f} s)", p)
    return p

def t_checkup_first_run_counts_no_gap():
    r = Rig("checkup_fresh"); set_boot(r, "boot-a")          # first run after the update: no period file yet
    r.start(duration=5); r.wait(); p = []
    ck = read_rig_json(r, "checkup-period.json") or {}
    nr = (ck.get("seconds") or {}).get("notRunning")
    expect(nr == 0, f"the PC's uptime before the update isn't counted as 'not running' ({nr})", p)
    return p


SAFE_UPDATE_SCRIPT = r"""
import json, os, re, subprocess, sys, time, types
base, pkg = sys.argv[1], sys.argv[2]
sys.path.insert(0, pkg)
import setup_loopmedic as su
real_run = subprocess.run
root = os.path.join(base, "root")
su.OPT = os.path.join(root, "opt"); su.ETC_CFG = os.path.join(root, "etc", "config.json")
su.UNIT = os.path.join(root, "unit", "loopmedic.service"); su.PREV = os.path.join(root, "var", "update-previous")
su.STATUS = os.path.join(root, "run", "status.json"); su.CONTROL = os.path.join(root, "var", "control")
os.makedirs(os.path.dirname(su.STATUS), exist_ok=True)
events = []

def fake_systemctl(args):
    events.append(" ".join(args))
    if args[1] == "restart":
        code = open(os.path.join(su.OPT, "loopmedic.py")).read()
        if "BROKEN" not in code:   # a working version reports in; the broken one never does
            v = re.search(r'VERSION = "([^"]+)"', code).group(1)
            time.sleep(0.05)
            json.dump({"version": v, "state": "WATCHING"}, open(su.STATUS, "w"))
    return 0

def fake_sudo(args, input_text=None, check=True, quiet=False):
    if args[0] == "systemctl":
        return fake_systemctl(args)
    r = real_run(args, input=input_text, text=True, stderr=subprocess.DEVNULL if quiet else None)
    if check and r.returncode != 0:
        raise RuntimeError(f"{args} failed ({r.returncode})")
    return r.returncode

def strip_owner(args):
    out, skip = [], False
    for a in args:
        if skip: skip = False; continue
        if a in ("-o", "-g"): skip = True; continue
        out.append(a)
    return out

su.sudo = lambda args, input_text=None, check=True, quiet=False: fake_sudo(strip_owner(args), input_text, check, quiet)
su.remove_pumpguard = lambda *a, **k: None
su.stop_tray = lambda: None
su.ensure_mail = lambda *a, **k: None
su.subprocess = types.SimpleNamespace(run=lambda args, **k: None, Popen=subprocess.Popen, DEVNULL=subprocess.DEVNULL)
orig_wait = su.wait_for_service
su.wait_for_service = lambda v, since, seconds=60: orig_wait(v, since, 4)
cfg = os.path.join(base, "config.json"); open(cfg, "w").write("{}")

def release(ver, broken=False):
    d = os.path.join(base, "src-" + ver); os.makedirs(d, exist_ok=True)
    open(os.path.join(d, "loopmedic.py"), "w").write(f'VERSION = "{ver}"\n' + ("BROKEN = True\n" if broken else ""))
    open(os.path.join(d, "loopmedic_tray.py"), "w").write("# tray " + ver + "\n")
    open(os.path.join(d, "cpu-limits.json"), "w").write("{}")
    su.HERE = d; su.LIMITS = os.path.join(d, "cpu-limits.json"); su.pg.VERSION = ver

def installed():
    return re.search(r'VERSION = "([^"]+)"', open(os.path.join(su.OPT, "loopmedic.py")).read()).group(1)

def status():
    try: return json.load(open(su.STATUS)).get("version")
    except Exception: return None

out = {}
os.makedirs(su.OPT, exist_ok=True)
release("1.0.1"); su.install(cfg, False); out["a"] = [installed(), status()]
release("1.0.2"); su.install(cfg, False)
out["b"] = [installed(), status(), re.search(r'"([^"]+)"', open(os.path.join(su.PREV, "loopmedic.py")).read()).group(1)]
release("1.0.3", broken=True)
try:
    su.install(cfg, False); out["c_err"] = None
except RuntimeError as e:
    out["c_err"] = str(e)
out["c"] = [installed(), status(), sum("restart" in e for e in events)]
print(json.dumps(out))
"""


def t_safe_update_rolls_back():
    d = tempfile.mkdtemp(dir=BASE, prefix="safe_update_")
    r = subprocess.run([sys.executable, "-c", SAFE_UPDATE_SCRIPT, d, os.path.join(REPO, "loopmedic")],
                       capture_output=True, text=True, timeout=120)
    p = []
    try:
        out = json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:  # noqa: BLE001
        return [f"script failed: {r.stdout[-400:]} {r.stderr[-800:]}"]
    expect(out["a"] == ["1.0.1", "1.0.1"], f"fresh install runs and reports 1.0.1 ({out['a']})", p)
    expect(out["b"] == ["1.0.2", "1.0.2", "1.0.1"], f"good update: 1.0.2 runs, 1.0.1 kept as previous ({out['b']})", p)
    expect(out["c_err"] and "put back" in out["c_err"], f"broken update reports a rollback ({out['c_err']})", p)
    expect(out["c"][:2] == ["1.0.2", "1.0.2"], f"1.0.2 is installed and reporting again ({out['c']})", p)
    return p


def t_setup_kept_settings():
    """"Keep these settings": a chip that runs at its limit gets its longer hold time back (the window used to save 30 s)."""
    code = ("import sys, json; sys.path.insert(0, sys.argv[1]); import setup_loopmedic as s; "
            "k = lambda c, m, h: s.kept_hot_seconds({'CpuMaxTempC': m, 'CpuHotSeconds': h}, c); "
            "print(json.dumps([k('AMD Ryzen 7 9700X', 95, 30), k('AMD Ryzen 7 9700X', 85, 30), k('AMD Ryzen 7 9700X', 95, 90), k('AMD Ryzen 7 7800X3D', 84, 30)]))")
    out = subprocess.run([sys.executable, "-c", code, os.path.dirname(SRC)], capture_output=True, text=True, timeout=60)
    p = []
    expect(out.stdout.strip() == "[60.0, 30.0, 90.0, 30.0]", f"kept hold times ({out.stdout.strip()} {out.stderr[-300:]})", p)
    return p


def t_setup_check_without_pump():
    """Temperature-only setup: the check before installing fails if nothing can be watched, and passes if the CPU can be read."""
    good, bad = Rig("setup_check_ok", temp=45), Rig("setup_check_bad", temp=45)
    for r, temp_id in ((good, None), (bad, "gone|temp1")):
        path = os.path.join(r.root, "config.json")
        c = json.load(open(path, encoding="utf-8")); c["PumpSensorId"] = ""
        if temp_id:
            c["CpuTempSensorId"] = temp_id
        w(path, json.dumps(c))
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import setup_loopmedic as s, subprocess as sp; run = sp.run; "
            "s.subprocess.run = lambda a, **k: run(a + ['--sysfs', sys.argv[3], '--proc', sys.argv[4]], **k); "
            "lines = []; print('RESULT', s.dry_run_test(sys.argv[2], False, lines=lines), len(lines) > 0)")
    res = {}
    for name, r in (("good", good), ("bad", bad)):
        if name == "bad":
            shutil.rmtree(os.path.join(r.root, "sys")); os.makedirs(os.path.join(r.root, "sys", "class", "hwmon"))
        out = subprocess.run([sys.executable, "-c", code, os.path.dirname(SRC), os.path.join(r.root, "config.json"), os.path.join(r.root, "sys"),
                              os.path.join(r.root, "proc")], capture_output=True, text=True, timeout=60)
        res[name] = next((x for x in out.stdout.splitlines() if x.startswith("RESULT")), out.stderr[-300:])
    p = []
    expect(res["good"] == "RESULT True True", f"readable CPU passes ({res['good']})", p)
    expect(res["bad"] == "RESULT False True", f"nothing to watch fails ({res['bad']})", p)
    return p


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("t_")]
    if len(sys.argv) > 1:
        tests = [t for t in tests if any(x in t.__name__ for x in sys.argv[1:])]
    results = {}

    def run(t):
        try:
            results[t.__name__] = t()
        except Exception as e:  # noqa: BLE001
            results[t.__name__] = [f"EXCEPTION {e!r}"]

    th = [threading.Thread(target=run, args=(t,)) for t in tests]
    for t in th:
        t.start()
    for t in th:
        t.join()
    failed = 0
    for name in sorted(results):
        print(("PASS  " if not results[name] else "FAIL  ") + name[2:])
        for x in results[name]:
            print("        - " + x)
        failed += bool(results[name])
    print(f"\n{len(results) - failed}/{len(results)} passed   (run folders: {BASE})")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
