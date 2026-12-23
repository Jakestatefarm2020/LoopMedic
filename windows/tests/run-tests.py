"""LoopMedic (Windows) scenario tests - no hardware, nothing powers off.

Runs bin\\LoopMedic.exe against a fake sensor file (--fake-sensors) in throwaway folders, changes the
"readings" over time, and checks what the watchdog did (status.json, log, control files).
Every run is a dry run. Needs: Python 3.8+, a built bin\\LoopMedic.exe (run build.ps1 first).

    python tests\\run-tests.py            all scenarios (in parallel, ~2.5 min)
    python tests\\run-tests.py spike cancel   only the ones whose names contain these words
"""
import base64, json, os, re, shutil, socket, socketserver, subprocess, sys, tempfile, threading, time
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
EXE = os.path.join(REPO, "bin", "LoopMedic.exe")
BASE = tempfile.mkdtemp(prefix="loopmedic-tests-")
PUMP_ID, TEMP_ID = "/lpc/fake/0/fan/0", "/amdcpu/0/temperature/2"

BASE_CONFIG = {
    "PumpSensorId": PUMP_ID, "CpuTempSensorId": TEMP_ID, "CpuName": "AMD Ryzen 7 5800X3D",
    "PumpMinRpm": 500, "PumpStoppedRpm": 150, "PumpFailSeconds": 10, "PumpFailSecondsCool": 60, "CoolCpuTempC": 60,
    "CpuMaxTempC": 85, "CpuHotSeconds": 30, "PollSeconds": 2, "StartupGraceSeconds": 4,
    "ShutdownDelaySeconds": 30, "HotShutdownDelaySeconds": 5, "RearmSeconds": 120, "HeartbeatMinutes": 60,
}


class Rig:
    """One throwaway install folder + fake sensors."""

    def __init__(self, name, cpu_name="AMD Ryzen 7 5800X3D", pump=2400.0, temp=50.0, **cfg):
        self.name = name
        self.root = os.path.join(BASE, name)
        os.makedirs(os.path.join(self.root, "control"))
        shutil.copy(os.path.join(REPO, "cpu-limits.json"), self.root)
        c = dict(BASE_CONFIG)
        c.update(cfg)
        self.write_json("config.json", c)
        self.fake = os.path.join(self.root, "fake-sensors.json")
        self.state = {"cpuName": cpu_name, "pump": pump, "temp": temp, "clockOffsetSeconds": 0, "privilegeFail": False,
                      "pumpPresent": True}
        self.push()
        self.proc = None

    def write_json(self, rel, obj):
        p = os.path.join(self.root, rel)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f)
        os.replace(tmp, p)

    def push(self, **changes):
        self.state.update(changes)
        s = self.state
        sensors = [{"id": TEMP_ID, "name": "Core (Tctl/Tdie)", "type": "Temperature", "hw": "Cpu", "value": s["temp"]},
                   {"id": "/lpc/fake/0/fan/1", "name": "Fan #2", "type": "Fan", "hw": "SuperIO", "value": s.get("fan2", 1200)}]
        if s.get("load") is not None:
            sensors.append({"id": "/amdcpu/0/load/0", "name": "CPU Total", "type": "Load", "hw": "Cpu", "value": s["load"]})
        if s["pumpPresent"]:
            sensors.insert(0, {"id": PUMP_ID, "name": "Fan #1", "type": "Fan", "hw": "SuperIO", "value": s["pump"]})
        for i, (name, rpm) in enumerate(s.get("ec") or []):   # fans on the board's second sensor chip (embedded controller)
            sensors.append({"id": f"/motherboard/ec/fan/{i}", "name": name, "type": "Fan", "hw": "EmbeddedController", "value": rpm})
        for x in s.get("extra") or []:
            sensors.append(x)
        doc = {"cpuName": s["cpuName"], "sensors": sensors, "boardName": s.get("board", ""),
               "clockOffsetSeconds": s["clockOffsetSeconds"], "privilegeFail": s["privilegeFail"]}
        if s.get("oneShot"):
            doc["oneShot"], doc["oneShotNonce"] = s["oneShot"], s["oneShotNonce"]
        for k in ("bootId", "shutdownEvents", "hardwareErrors", "bootSeconds", "updateThrows", "boardLock", "cpuLock", "disks"):   # power-off log tests: this "boot" + shutdown events; failing reads
            if k in s:
                doc[k] = s[k]
        self.write_json("fake-sensors.json", doc)

    def glitch(self, pump_value):
        """The pump reads pump_value for exactly one check, then its normal value again."""
        self.push(oneShot={PUMP_ID: pump_value}, oneShotNonce=str(time.time()))

    def start(self, *extra, duration=40, supervise=False):
        args = [EXE, "--root", self.root, "--fake-sensors", self.fake, "--dry-run"]
        if not supervise:
            args.append("--worker")
        args += [str(x) for x in extra]
        if duration:
            args += ["--duration", str(duration)]
        self.proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        return self

    def wait(self, timeout=200):
        try:
            return self.proc.wait(timeout)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            return "timeout"

    def status(self):
        err = None
        for _ in range(5):   # the watchdog replaces status.json atomically; a read can land mid-replace
            try:
                with open(os.path.join(self.root, "status.json"), encoding="utf-8") as f:
                    return json.load(f)
            except Exception as e:  # noqa: BLE001
                err = e
                time.sleep(0.1)
        return {"state": f"<no status: {err}>"}

    def log(self):
        try:
            with open(os.path.join(self.root, "loopmedic.log"), encoding="utf-8") as f:
                return f.read()
        except OSError:
            return ""

    def control(self, name, field, when, mtime=None, **extra):
        p = os.path.join(self.root, "control", name)
        with open(p, "w", encoding="utf-8") as f:
            json.dump({field: when.astimezone().isoformat(), **extra}, f)
        if mtime is not None:
            os.utime(p, (mtime.timestamp(), mtime.timestamp()))


def expect(cond, what, problems):
    if not cond:
        problems.append(what)


# ---------------------------------------------------------------- scenarios
# Each returns a list of problems (empty = pass).

def t_pump_stops_hot():
    r = Rig("pump_stops_hot", temp=88).start(duration=26)
    time.sleep(7); r.push(pump=0)
    time.sleep(5); s1 = r.status()["state"]
    r.wait(); log = r.log(); p = []
    expect(s1 == "WATCHING", f"6 s after stop: {s1}, want WATCHING", p)
    expect("would power off in 5s" in log, "CPU already hot -> 5 s countdown (hotter, faster)", p)
    expect("WOULD POWER OFF NOW" in log, "helper reached the power-off", p)
    return p


def t_pump_stops_cool_then_warms():
    r = Rig("pump_stops_cool", temp=45).start(duration=44)
    time.sleep(7); r.push(pump=0)
    time.sleep(16); s1 = r.status()["state"]
    r.push(temp=66)
    time.sleep(6); s2 = r.status()
    r.wait(); p = []
    expect(s1 == "WATCHING", f"16 s stopped while cool: {s1}, want WATCHING (60 s allowed)", p)
    expect(s2["state"] == "TRIPPED", f"after CPU warmed: {s2['state']}, want TRIPPED", p)
    expect("allowing 60s" in r.log(), "cool grace logged", p)
    return p


def t_stall_with_failed_reads_trips():
    r = Rig("stall_failed_reads", temp=70).start(duration=34)
    time.sleep(7)
    for _ in range(4):                      # dying tach: 0, no reading, 0, no reading ... (~20 s, polls every 2 s)
        r.push(pump=0, pumpPresent=True); time.sleep(2.5)
        r.push(pumpPresent=False); time.sleep(2.5)
    s = r.status()
    r.wait(); p = []
    expect(s["state"] == "TRIPPED" and s.get("tripKind") == "pump", f"0 / failed reads: {s['state']}/{s.get('tripKind')}, want a pump trip", p)
    return p


def t_single_failed_read_ignored():
    r = Rig("single_failed_read", temp=50).start(duration=18)
    time.sleep(7); r.push(pumpPresent=False)
    time.sleep(2.5); r.push(pumpPresent=True)
    time.sleep(5); s = r.status()
    r.wait(); log = r.log(); p = []
    expect(s["state"] == "ARMED", f"one failed read while healthy: {s['state']}, want ARMED", p)
    expect("stopped:" not in log and "would power off" not in log, "no stall started, no trip", p)
    return p


def t_stall_then_real_recovery():
    r = Rig("stall_recovers", temp=50).start(duration=24)
    time.sleep(7); r.push(pump=0)
    time.sleep(3); r.push(pumpPresent=False)  # a failed read mid-stall keeps the timer
    time.sleep(2); r.push(pumpPresent=True, pump=2400)
    time.sleep(10); s = r.status()
    r.wait(); log = r.log(); p = []
    expect("recovered" in log, "real reading above the stopped line -> recovered", p)
    expect(s["state"] == "ARMED" and "would power off" not in log, f"timer cleared, no trip ({s['state']})", p)
    return p


def t_spike_ignored():
    r = Rig("spike_ignored").start(duration=20)
    time.sleep(7); r.glitch(4600)             # exactly one bad reading, like the tach noise seen on one tester's PC
    seen = []
    for _ in range(12):
        time.sleep(0.5); seen.append(r.status().get("pumpRpm"))
    r.wait(); log = r.log(); p = []
    expect(4600 not in seen, f"one-reading spike must not reach status (saw {seen})", p)
    expect("1 one-reading pump glitch ignored" in log, "glitch counted in the hourly line", p)
    return p


def t_rise_confirmed():
    r = Rig("rise_confirmed").start(duration=20)
    time.sleep(7); r.push(pump=3600)
    time.sleep(6); s = r.status().get("pumpRpm")
    r.wait(); p = []
    expect(s == 3600, f"a real rise is accepted after one more reading (status {s})", p)
    expect("confirmed by the next reading" in r.log(), "confirmed jump logged", p)
    return p


def t_slow_pump_warns_only():
    r = Rig("slow_pump", temp=55).start(duration=40)
    time.sleep(7); r.push(pump=350)
    time.sleep(16); st = r.status()
    r.wait(); log = r.log(); p = []
    expect(st["state"] == "DEGRADED", f"slow pump: {st['state']}, want DEGRADED (warning)", p)
    expect(any("slower than usual" in d for d in st.get("degraded", [])), "slow-pump warning text", p)
    expect("trip:" not in log, "a slow (spinning) pump must NOT power off", p)
    return p


def t_clock_jump_back():
    r = Rig("clock_jump", temp=70).start(duration=30)
    time.sleep(7); r.push(pump=0)
    time.sleep(4); r.push(clockOffsetSeconds=-3600)   # clock goes back an hour mid-failure
    time.sleep(10); s = r.status()["state"]
    r.wait(); p = []
    expect(s == "TRIPPED", f"clock jumped back 1 h: {s}, want TRIPPED on time", p)
    return p


def t_cancel():
    r = Rig("cancel", temp=70).start(duration=34)
    time.sleep(7); r.push(pump=0)
    time.sleep(14); st = r.status(); s1 = st["state"]
    r.control("cancel.json", "at", datetime.now(), tripId=st.get("tripId"))
    time.sleep(4); s2 = r.status()["state"]
    r.wait(); log = r.log(); p = []
    expect(s1 == "TRIPPED", f"before cancel: {s1}", p)
    expect(bool(st.get("tripId")), "status.json names the trip (tripId)", p)
    expect(s2 != "TRIPPED", f"after cancel: {s2}", p)
    expect("cancelled from the tray" in log, "helper saw the cancel", p)
    expect("WOULD POWER OFF NOW" not in log, "cancelled trip must not reach power-off", p)
    return p


def t_cancel_dated_in_future_ignored():
    # A cancel.json dated an hour ahead (clock was ahead when Cancel was pressed, or a hand-made file) is
    # already there before the trip. It must not cancel the trip - neither in the watchdog nor in the helper.
    r = Rig("cancel_future", temp=70)
    r.control("cancel.json", "at", datetime.now() + timedelta(hours=1))
    r.start(duration=52)
    time.sleep(7); r.push(pump=0)
    time.sleep(14); st = r.status()
    r.control("cancel.json", "at", datetime.now() + timedelta(hours=1), tripId=st.get("tripId"))   # right trip, but from the future
    r.wait(); log = r.log(); p = []
    expect(st["state"] == "TRIPPED", f"tripped: {st['state']}", p)
    expect("cancelled from the tray" not in log and "CANCELLED" not in log, "future-dated cancel ignored", p)
    expect("WOULD POWER OFF NOW" in log, "trip reached power-off", p)
    return p


def t_cancel_for_another_trip_ignored():
    r = Rig("cancel_other", temp=70).start(duration=52)
    time.sleep(7); r.push(pump=0)
    time.sleep(14); st = r.status()
    r.control("cancel.json", "at", datetime.now(), tripId="0123456789abcdef")
    r.wait(); log = r.log(); p = []
    expect(st["state"] == "TRIPPED", f"tripped: {st['state']}", p)
    expect("CANCELLED" not in log, "cancel naming another trip ignored", p)
    expect("WOULD POWER OFF NOW" in log, "trip reached power-off", p)
    return p


def t_hotter_faster_during_countdown():
    r = Rig("hot_fast", temp=70).start(duration=36)
    time.sleep(7); r.push(pump=0)
    time.sleep(13); r.push(temp=90)   # trip started at CPU 70 (30 s countdown), then it heats up
    r.wait(); log = r.log(); p = []
    expect("hotter, faster" in log, "countdown cut short when the CPU got hot", p)
    expect("(power off now)" in log, "helper powered off early", p)
    expect(not os.path.exists(os.path.join(r.root, "control", "poweroff.json")),
           "the watchdog wrote nothing into the user-writable control folder", p)
    expect(os.path.exists(os.path.join(r.root, "poweroff-now.json")), "it used the admin-only poweroff-now.json", p)
    return p


def t_cpu_trip():
    r = Rig("cpu_trip", temp=50, CpuHotSeconds=6).start(duration=24)
    time.sleep(7); r.push(temp=87)
    time.sleep(12); s = r.status()
    r.wait(); p = []
    expect(s["state"] == "TRIPPED" and s.get("tripKind") == "cpu", f"CPU trip: {s['state']}/{s.get('tripKind')}", p)
    return p


def t_pause_keeps_cpu_backstop():
    # paused: pump at 0 and CPU over the normal limit but under the backstop -> nothing; then over the backstop -> CPU trip
    r = Rig("pause_backstop", CpuHotSeconds=4).start(duration=34)
    time.sleep(6); r.control("pause.json", "until", datetime.now() + timedelta(minutes=20))
    time.sleep(3); st = r.status()
    r.push(pump=0, temp=88)
    time.sleep(10); quiet = r.log()
    r.push(temp=93)
    r.wait(); log = r.log(); p = []
    expect(st.get("state") == "PAUSED" and st.get("pauseCpuLimit") == 90, f"paused, backstop 90 C in status.json ({st.get('state')}, {st.get('pauseCpuLimit')})", p)
    expect("DRY RUN - trip" not in quiet, "no trip while paused for a stopped pump or CPU under the backstop", p)
    expect("during a pause" in log and "DRY RUN - trip: CPU at" in log, "CPU over the backstop while paused -> CPU trip", p)
    return p


def t_pause_ends_pump_trip_armed_again():
    r = Rig("pause_ends", temp=70).start(duration=40)   # warm CPU: the normal 10 s pump window
    time.sleep(6); r.control("pause.json", "until", datetime.now() + timedelta(seconds=12))
    time.sleep(2); r.push(pump=0)
    time.sleep(9); during = r.log()
    r.wait(); log = r.log(); p = []
    expect("DRY RUN - trip" not in during, "pump at 0 while paused -> no trip", p)
    expect("Pause ended - ARMED again" in log, "pause ended", p)
    expect("DRY RUN - trip: pump at 0 rpm" in log, "after the pause the pump trip fires", p)
    return p


def t_hot_near_idle_quiet_note():
    # pump reads normal, CPU within 10 C of the limit at 5 % load -> a quiet note: status "notes" + log, NOT DEGRADED
    r = Rig("idle_hot", temp=80); r.push(load=5)
    r.start(duration=44)
    time.sleep(40); st = r.status()
    r.wait(); log = r.log(); p = []
    expect(any("nearly idle" in n for n in st.get("notes", [])), f"note in status.json ({st.get('notes')})", p)
    expect(st.get("state") == "ARMED" and not st.get("degraded"), f"stays ARMED - no warning pop-up ({st.get('state')})", p)
    expect(log.count("Note: CPU") == 1, "logged once", p)
    expect("DRY RUN - trip" not in log, "no power-off for it", p)
    return p


def t_warm_cpu_gaming_load_no_note():
    # a game: CPU warm at 20 % total load -> nothing at all
    r = Rig("gaming_warm", temp=80); r.push(load=20)
    r.start(duration=44)
    time.sleep(40); st = r.status()
    r.wait(); p = []
    expect(not st.get("notes") and not st.get("degraded"), f"no note, no warning ({st.get('notes')}, {st.get('degraded')})", p)
    return p


def t_cpu_hovering_at_limit_still_trips():
    # 0.1 C either side of the limit on every reading: the hold time must not restart on each dip
    r = Rig("cpu_hover", CpuHotSeconds=8).start(duration=26)
    stop = threading.Event()

    def flip():
        hi = True
        while not stop.is_set():
            r.push(temp=85 + (0.1 if hi else -0.1))
            hi = not hi
            time.sleep(2)
    th = threading.Thread(target=flip, daemon=True)
    time.sleep(4); th.start()
    r.wait(); stop.set(); log = r.log(); p = []
    expect("DRY RUN - trip: CPU at" in log, "trips after the hold time despite the dips", p)
    return p


def t_stuck_cpu_temp_warns():
    # the same CPU temperature while the load swings 5 % <-> 80 % -> "may be stuck" warning (never a trip)
    r = Rig("stuck_temp", temp=55).start("--stuck-seconds", 6, duration=20)
    stop = threading.Event()

    def swing():
        hi = False
        while not stop.is_set():
            r.push(load=80 if hi else 5)
            hi = not hi
            time.sleep(2 * 2)
    threading.Thread(target=swing, daemon=True).start()
    time.sleep(20 - 3); st = r.status()
    r.wait(); stop.set(); log = r.log(); p = []
    expect(st.get("state") == "DEGRADED" and any("may be stuck" in d for d in st.get("degraded", [])), f"stuck temperature warning ({st.get('state')})", p)
    expect("DRY RUN - trip" not in log, "never a power-off", p)
    return p


class OtherProgram:
    """Another monitoring program holding a stand-in sensor lock (a Windows mutex belongs to the thread that took it)."""

    def __init__(self):
        import ctypes
        self.k = ctypes.WinDLL("kernel32", use_last_error=True)
        self.k.CreateMutexW.restype = ctypes.c_void_p
        self.k.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        for f in (self.k.WaitForSingleObject, self.k.ReleaseMutex):
            f.argtypes = [ctypes.c_void_p] + ([ctypes.c_uint32] if f is self.k.WaitForSingleObject else [])
        self.name = "Local\\LoopMedicTest-" + os.urandom(8).hex()
        self.h = self.k.CreateMutexW(None, False, self.name)

    def hold(self, die=False):
        """Take the lock until let_go(). die=True: the thread ends without releasing it (the program crashed)."""
        self.go, have = threading.Event(), threading.Event()

        def run():
            self.k.WaitForSingleObject(self.h, 5000)
            have.set()
            if not die:
                self.go.wait()
                self.k.ReleaseMutex(self.h)
        self.t = threading.Thread(target=run, daemon=True)
        self.t.start()
        have.wait()
        if die:
            self.t.join()

    def let_go(self):
        self.go.set()
        self.t.join()


def t_lock_blocked_pump_is_noticed():
    # another program hangs while holding the motherboard sensor lock, and then the pump stops: the old "2400 rpm"
    # must not be believed for long, and the trip must come as soon as the sensor can be read again
    o = OtherProgram()
    r = Rig("lock_pump", temp=70)
    r.push(boardLock=o.name)
    r.start(duration=76)
    time.sleep(7); o.hold(); r.push(pump=0)
    time.sleep(5); s1 = r.status()
    time.sleep(43); s2 = r.status()
    o.let_go()
    time.sleep(16); s3 = r.status()
    r.wait(); log = r.log(); p = []
    expect(s1.get("state") == "ARMED", f"5 s of a busy lock is nothing yet ({s1.get('state')})", p)
    expect(s2.get("state") == "DEGRADED" and any("Pump sensor blocked" in d for d in s2.get("degraded", [])), f"blocked warning within 48 s ({s2.get('state')}, {s2.get('degraded')})", p)
    expect(s3.get("state") == "TRIPPED" and s3.get("tripKind") == "pump", f"lock free: stopped pump trips ({s3.get('state')})", p)
    expect("Stalled" not in log, "the checks kept coming while the lock was held", p)
    return p


def t_lock_blocked_then_free_goes_quiet():
    o = OtherProgram()
    r = Rig("lock_recovers", temp=50)
    r.push(boardLock=o.name)
    r.start(duration=62)
    time.sleep(6); o.hold()
    time.sleep(46); s1 = r.status(); o.let_go()
    time.sleep(6); s2 = r.status()
    r.wait(); log = r.log(); p = []
    expect(s1.get("state") == "DEGRADED", f"blocked: {s1.get('state')}", p)
    expect(s2.get("state") == "ARMED" and "Protection back to normal" in log, f"free again: {s2.get('state')}", p)
    expect("DRY RUN - trip" not in log and "stopped:" not in log, "a blocked sensor alone never trips", p)
    expect(log.count("DEGRADED:") == 1, f"one warning, not a stream ({log.count('DEGRADED:')})", p)
    return p


def t_lock_busy_in_bursts_is_harmless():
    # a monitor that takes the lock for 3 s at a time, over and over: nothing to report, no trip
    o = OtherProgram()
    r = Rig("lock_bursts", temp=50)
    r.push(boardLock=o.name, cpuLock=o.name)
    r.start(duration=50)
    time.sleep(5)
    for _ in range(9):
        o.hold(); time.sleep(3); o.let_go(); time.sleep(1.5)
    s = r.status()
    r.wait(); log = r.log(); p = []
    expect(s.get("state") == "ARMED", f"stays ARMED ({s.get('state')})", p)
    expect("DEGRADED" not in log and "Stalled" not in log and "trip" not in log.split("started (", 1)[-1].split("\n", 1)[-1], "nothing logged", p)
    return p


def t_lock_cannot_hold_off_a_pump_trip():
    # the pump stopped BEFORE the lock got stuck: the power-off still comes, on time
    o = OtherProgram()
    r = Rig("lock_pump_trip", temp=70)
    r.push(boardLock=o.name)
    r.start(duration=34)
    time.sleep(7); r.push(pump=0)
    time.sleep(4); o.hold()
    time.sleep(13); s = r.status()
    o.let_go(); r.wait(); p = []
    expect(s.get("state") == "TRIPPED" and s.get("tripKind") == "pump", f"pump trip with the lock stuck: {s.get('state')}/{s.get('tripKind')}", p)
    return p


def t_lock_cannot_hold_off_a_cpu_trip():
    o = OtherProgram()
    r = Rig("lock_cpu_trip", temp=50)
    r.push(cpuLock=o.name)
    r.start(duration=50)
    time.sleep(7); r.push(temp=92)
    time.sleep(5); o.hold()
    time.sleep(32); s = r.status()
    o.let_go(); r.wait(); p = []
    expect(s.get("state") == "TRIPPED" and s.get("tripKind") == "cpu", f"CPU trip with the lock stuck: {s.get('state')}/{s.get('tripKind')}", p)
    return p


def t_lock_blocked_cpu_is_noticed():
    o = OtherProgram()
    r = Rig("lock_cpu", temp=50)
    r.push(cpuLock=o.name)
    r.start(duration=58)
    time.sleep(6); o.hold(); r.push(temp=95)
    time.sleep(46); s = r.status()
    o.let_go(); r.wait(); p = []
    expect(any("CPU temperature blocked" in d for d in s.get("degraded", [])), f"blocked CPU sensor warning ({s.get('state')}, {s.get('degraded')})", p)
    return p


def t_lock_left_by_a_crashed_program():
    # the other program dies while holding the lock: Windows hands it over, nothing is blocked
    o = OtherProgram()
    r = Rig("lock_abandoned", temp=50)
    r.push(boardLock=o.name)
    r.start(duration=26)
    time.sleep(6); o.hold(die=True); r.push(pump=0)
    time.sleep(6); s = r.status()
    r.wait(); p = []
    expect(s.get("state") == "WATCHING", f"stopped pump is seen straight away ({s.get('state')})", p)
    return p


def t_lock_real_sensor_class():
    # the real sensor class + the shipped library, made-up chips and a stand-in lock (sensor-lock-check.cs)
    d = os.path.join(BASE, "lock_class")
    os.makedirs(d)
    lhm = os.path.join(REPO, "bin", "lhm")
    for f in os.listdir(lhm):
        shutil.copy(os.path.join(lhm, f), d)
    fw = os.path.join(os.environ["SystemRoot"], "Microsoft.NET", "Framework64", "v4.0.30319")
    exe = os.path.join(d, "sensor-lock-check.exe")
    c = subprocess.run([os.path.join(fw, "csc.exe"), "/nologo", "/main:SensorLockCheck", "/out:" + exe] +
                       ["/r:" + x for x in ("System.dll", "System.Core.dll", "System.Web.Extensions.dll", "System.Security.dll", "System.IO.Compression.dll",
                                            "System.IO.Compression.FileSystem.dll", os.path.join(fw, "netstandard.dll"), os.path.join(d, "LibreHardwareMonitorLib.dll"), os.path.join(d, "HidSharp.dll"))] +
                       [VERSION_SRC, os.path.join(HERE, "sensor-lock-check.cs")], capture_output=True, text=True, timeout=120)
    if c.returncode != 0:
        return ["didn't compile: " + c.stdout.strip()[-400:]]
    shutil.copy(EXE + ".config", exe + ".config")
    r = subprocess.run([exe], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    p = [x for x in r.stdout.splitlines() if x.startswith("FAIL")]
    expect(r.returncode == 0 and r.stdout.count("PASS") == 12, f"all 12 checks ran: rc {r.returncode}, {(r.stdout + r.stderr).strip()[-600:]}", p)
    return p


# ---- fans on an ASUS board's second sensor chip
ASUS, OPT, CHIPSET = "ASUS ROG STRIX X670E-E", "CPU Optional Fan", "Chipset Fan"


def board_rig(name, ec, board=ASUS, **kw):
    r = Rig(name, temp=45, **kw)
    r.push(board=board, ec=ec)
    return r


def board_fans(st):
    return {f["name"]: f["rpm"] for f in st.get("fans", []) if f["id"].startswith("/motherboard/ec")}


def t_board_nothing_spinning_is_left_alone():
    r = board_rig("board_nothing", [(OPT, 0), (CHIPSET, 0)]).start("--board-look-seconds", 3, duration=16)
    time.sleep(8); s1 = r.status()
    r.push(ec=[(OPT, 1500), (CHIPSET, 0)])      # not read any more, so this must not show up
    time.sleep(4); s2 = r.status()
    r.wait(); log = r.log(); p = []
    expect(board_fans(s1) == {} and board_fans(s2) == {}, f"hidden ({board_fans(s1)}, {board_fans(s2)})", p)
    expect(s1.get("boardFans") is None and s2.get("boardFans") is None, "nothing to ask", p)
    expect(log.count("nothing is spinning on the second sensor chip") == 1, "said once in the log", p)
    expect(s2.get("state") == "ARMED" and not s2.get("degraded"), f"still ARMED ({s2.get('state')}, {s2.get('degraded')})", p)
    return p


def t_board_asks_then_hides():
    r = board_rig("board_hide", [(OPT, 1100), (CHIPSET, 2900)]).start("--board-look-seconds", 3, duration=18)
    time.sleep(8); s1 = r.status()
    r.control("board-fans.json", "at", datetime.now(), answer="hide")
    time.sleep(5); s2 = r.status()
    r.wait()
    r.start("--board-look-seconds", 3, duration=9); time.sleep(7); s3 = r.status(); r.wait(); p = []
    ask = s1.get("boardFans") or {}
    expect(ask.get("board") == ASUS and ask.get("fans") == [OPT] and ask.get("builtIn") == [CHIPSET] and ask.get("canMove") is True and ask.get("pump") is False,
           f"asks about the right fans ({ask})", p)
    expect(board_fans(s1) == {OPT: 1100, CHIPSET: 2900}, f"nothing changes before the answer ({board_fans(s1)})", p)
    expect(board_fans(s2) == {} and s2.get("boardFans") is None, f"hidden after the answer ({board_fans(s2)})", p)
    expect(board_fans(s3) == {} and s3.get("boardFans") is None, f"still hidden after a restart ({board_fans(s3)})", p)
    return p


def t_board_hidden_fans_do_not_weaken_protection():
    r = board_rig("board_hide_trip", [(OPT, 1100)])
    r.write_json("board-fans.json", {"answer": "hide", "at": datetime.now().astimezone().isoformat()})
    r.start("--board-look-seconds", 3, duration=30)
    time.sleep(7); r.push(pump=0, temp=70)
    time.sleep(14); st = r.status()
    r.wait(); p = []
    expect(st.get("state") == "TRIPPED", f"pump stop still trips ({st.get('state')})", p)
    return p


def t_board_leave_it_alone():
    r = board_rig("board_keep", [(OPT, 1100)]).start("--board-look-seconds", 3, duration=14)
    time.sleep(7); r.control("board-fans.json", "at", datetime.now(), answer="keep")
    time.sleep(4); st = r.status()
    r.wait(); p = []
    expect(st.get("boardFans") is None and board_fans(st) == {OPT: 1100}, f"not asked again, fan still shown ({st.get('boardFans')}, {board_fans(st)})", p)
    return p


def t_board_move_promise():
    r = board_rig("board_move", [(OPT, 1100)]).start("--board-look-seconds", 3, duration=12)
    time.sleep(7); r.control("board-fans.json", "at", datetime.now(), answer="move")
    r.wait()
    r.start("--board-look-seconds", 3, duration=9); time.sleep(7); s1 = r.status(); r.wait()   # next start: not moved
    r.push(ec=[(OPT, 0)])
    r.start("--board-look-seconds", 3, duration=9); time.sleep(7); s2 = r.status(); r.wait()   # moved
    saved = read_rig_json(r, "board-fans.json") or {}; p = []
    ask = s1.get("boardFans") or {}
    expect(ask.get("answer") == "move" and ask.get("since"), f"next start: the tray can remind them ({ask})", p)
    expect(s2.get("boardFans") is None and board_fans(s2) == {}, f"moved: nothing more to say, chip not read ({s2.get('boardFans')}, {board_fans(s2)})", p)
    expect(saved.get("answer") is None and "was moved" in r.log(), f"the promise is ticked off ({saved})", p)
    return p


def t_board_pump_on_the_chip_is_always_read():
    r = board_rig("board_pump", [(OPT, 2600)], PumpSensorId="/motherboard/ec/fan/0").start("--board-look-seconds", 3, duration=34)
    time.sleep(7); s1 = r.status()
    r.control("board-fans.json", "at", datetime.now(), answer="hide")      # a hand-made file: the tray has no Hide here
    time.sleep(4); s2 = r.status()
    r.push(ec=[(OPT, 0)], temp=70)
    time.sleep(14); s3 = r.status()
    r.wait(); p = []
    expect((s1.get("boardFans") or {}).get("pump") is True, f"says it's the pump ({s1.get('boardFans')})", p)
    expect(s2.get("pumpRpm") == 2600 and board_fans(s2) == {OPT: 2600}, f"can't be hidden ({s2.get('pumpRpm')})", p)
    expect(s3.get("state") == "TRIPPED", f"pump stop trips ({s3.get('state')})", p)
    return p


def t_board_other_makes_read_as_always():
    r = board_rig("board_other", [("CPU Fan", 2100), ("GPU Fan", 0)], board="Framework Laptop 16").start("--board-look-seconds", 3, duration=11)
    time.sleep(8); st = r.status()
    r.wait(); p = []
    expect(st.get("boardFans") is None and board_fans(st) == {"CPU Fan": 2100, "GPU Fan": 0}, f"nothing changes ({board_fans(st)})", p)
    expect("Board fans" not in r.log(), "nothing in the log", p)
    return p


def t_board_bad_answers_ignored():
    r = board_rig("board_bad", [(OPT, 1100)])
    r.write_json("board-fans.json", {"answer": None, "at": datetime.now().astimezone().isoformat()})   # setup ran, no answer
    r.start("--board-look-seconds", 3, duration=24)
    time.sleep(6); p = []
    for what, when, answer in (("dated ahead", datetime.now() + timedelta(hours=1), "hide"), ("older than setup", datetime.now() - timedelta(hours=1), "hide"),
                               ("not one of the answers", datetime.now(), "format c:")):
        r.control("board-fans.json", "at", when, answer=answer)
        time.sleep(4); st = r.status()
        expect((st.get("boardFans") or {}).get("fans") == [OPT] and board_fans(st) == {OPT: 1100}, f"{what}: ignored ({st.get('boardFans')})", p)
    r.wait()
    expect("format c" not in r.log(), "nothing typed into the file reaches the log", p)
    return p


def t_board_looks_again_after_sleep():
    # "Shut down" with Windows' Fast Startup looks like a sleep to the watchdog: a fan plugged in meanwhile is found
    r = board_rig("board_sleep", [(OPT, 0)]).start("--board-look-seconds", 4, "--simulate-sleep", 15, "--simulate-sleep-at", 12, duration=50)
    time.sleep(10); s1 = r.status()
    r.push(ec=[(OPT, 1100)])
    asked = None
    for _ in range(35):
        time.sleep(1)
        asked = asked or r.status().get("boardFans")
    r.wait(); p = []
    expect(board_fans(s1) == {}, f"left alone before ({board_fans(s1)})", p)
    expect((asked or {}).get("fans") == [OPT], f"asks after the wake ({asked})", p)
    return p


def setup_words(ask_args):
    """What both setups would say: runs Get-BoardFanAsk from Setup-LoopMedic.ps1 on made-up sensors."""
    src = open(os.path.join(REPO, "package", "Setup-LoopMedic.ps1"), encoding="utf-8").read().replace("\r\n", "\n")
    fn = src[src.index("function Get-BoardFanAsk"):src.index("# The answer goes next to the installer")]
    sens = "@(" + ",".join(f"[pscustomobject]@{{Identifier='/ec/{i}';Name='{n}';SensorType='Fan';Value={v};Hardware=[pscustomobject]@{{HardwareType='EmbeddedController'}}}}"
                           for i, (n, v) in enumerate(ask_args[0])) + ")"
    ps = fn + f"\n$a = Get-BoardFanAsk 'ASUS TEST' {sens} '{ask_args[1]}' '/amdcpu/0'\n$a.Title; $a.Text; \"$($a.More)\"; $a.Steps; $a.Choices | Where-Object {{ $_[0] -eq 'hide' }} | ForEach-Object {{ $_[1] }}"
    out = subprocess.run(["powershell", "-NoProfile", "-EncodedCommand", base64.b64encode(ps.encode("utf-16-le")).decode()], capture_output=True, text=True, timeout=60)
    return out.stdout.replace("\r\n", "\n").rstrip("\n").split("\n")


def t_board_tray_words():
    # how often the tray warns (twice, one reminder), and that setup and tray say exactly the same
    d = os.path.join(BASE, "board_words"); os.makedirs(d)
    exe = os.path.join(d, "board-fans-check.exe")
    fw = os.path.join(os.environ["SystemRoot"], "Microsoft.NET", "Framework64", "v4.0.30319")
    wm = os.path.join(os.environ["SystemRoot"], "System32", "WinMetadata")
    refs = ["System.dll", "System.Core.dll", "System.Web.Extensions.dll", "System.Security.dll", "System.Drawing.dll", "System.Windows.Forms.dll",
            "System.IO.Compression.dll", "System.IO.Compression.FileSystem.dll"] + [os.path.join(wm, f"Windows.{x}.winmd") for x in ("UI", "Data", "Foundation")] + \
           [os.path.join(fw, x) for x in ("System.Runtime.dll", "System.Runtime.WindowsRuntime.dll", "System.Runtime.InteropServices.WindowsRuntime.dll")]
    c = subprocess.run([os.path.join(fw, "csc.exe"), "/nologo", "/main:LoopMedicTray.BoardFansCheck", "/out:" + exe] + ["/r:" + x for x in refs] +
                       [os.path.join(REPO, "tray", "LoopMedicTray.cs"), os.path.join(HERE, "board-fans-check.cs")], capture_output=True, text=True, timeout=120)
    if c.returncode != 0:
        return ["didn't compile: " + c.stdout.strip()[-400:]]
    out = subprocess.run([exe], capture_output=True, text=True, timeout=60).stdout.splitlines()
    p = [x for x in out if x.startswith("FAIL")]
    expect(sum(x.startswith("PASS") for x in out) == 9, f"all 9 checks ran ({out[:12]})", p)
    tray = {}
    for x in out:
        if x.startswith("SAY|"):
            _, name, line = x.split("|", 2); tray.setdefault(name, []).append(line)
    cases = {"header": ([(OPT, 1100), (CHIPSET, 0)], ""), "header+chipset": ([(OPT, 1100), (CHIPSET, 2900)], ""), "pump": ([(OPT, 2600)], "/ec/0"),
             "chipset": ([(OPT, 0), (CHIPSET, 2900)], ""), "chipset+vrm": ([(CHIPSET, 2900), ("VRM Heat Sink Fan", 3000)], "")}
    for name, args in cases.items():
        s = setup_words(args)
        t = tray.get(name, [])
        if name.startswith("chipset"):          # nothing to move there: the steps are never shown
            s, t = s[:3] + s[-1:], t[:3] + t[-1:]
        expect(s == t, f"{name}: setup and tray say the same\n            setup: {s}\n            tray:  {t}", p)
    return p


def t_board_setup_asks():
    setup_ps = os.path.join(REPO, "package", "Setup-LoopMedic.ps1"); p = []
    for name, ec, answers, want, says in (("hide", [(OPT, 1100)], "2\n", "hide", "ASUS ROG STRIX X670E-E detected"), ("move", [(OPT, 1100)], "1\n", "move", "such as CHA_FAN"),
                                          ("none", [(OPT, 0)], "", None, "")):
        r = board_rig("board_setup_" + name, ec)
        shutil.copy(os.path.join(REPO, "package", "config.template.json"), os.path.join(r.root, "config.json"))
        # AIO (1), fan #1 (1), [the board question], CPU limit 80, early warning n, mail n
        out = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", setup_ps, "-Cli", "-FakeSensors", r.fake, "-OutRoot", r.root],
                             input=f"1\n1\n{answers}80\nn\nn\n", capture_output=True, text=True, timeout=60)
        try:
            got = json.load(open(os.path.join(r.root, "board-fans.json"), encoding="utf-8-sig"))
        except OSError as e:
            got = {"answer": repr(e)}
        expect(out.returncode == 0 and got.get("answer") == want, f"{name}: rc {out.returncode}, saved {got}, {out.stderr.strip()[-300:]}", p)
        expect(says in out.stdout and (want is not None or "can cause stutter" not in out.stdout), f"{name}: wording ({out.stdout[-900:]})", p)
        if want == "hide":      # the watchdog takes setup's answer: no question from the tray
            r.write_json("config.json", {**BASE_CONFIG})
            r.start("--board-look-seconds", 3, duration=9); time.sleep(7); st = r.status(); r.wait()
            expect(st.get("boardFans") is None and board_fans(st) == {}, f"hidden from the first start ({st.get('boardFans')}, {board_fans(st)})", p)
    return p


def t_steady_temp_at_steady_load_not_stuck():
    # a whole-degree sensor sitting still at idle is NOT stuck, and neither is a fixed-speed pump this soon
    r = Rig("steady_temp", temp=55)
    r.push(load=5)
    r.start("--stuck-seconds", 6, duration=20)
    time.sleep(20 - 3); st = r.status()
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
    r = Rig("pause").start(duration=22)
    time.sleep(6); r.control("pause.json", "until", datetime(2099, 1, 1))
    time.sleep(4); pu = r.status().get("pausedUntil")
    r.control("pause.json", "until", datetime(2099, 1, 1), mtime=datetime.now() + timedelta(hours=3))   # future-dated file
    time.sleep(4); s2 = r.status()["state"]
    r.wait(); p = []
    want = datetime.now() + timedelta(minutes=30)
    ok = pu and abs((datetime.fromisoformat(pu[:19]) - want).total_seconds()) < 120
    expect(ok, f"2099 pause capped to ~30 min (got {pu})", p)
    expect(s2 == "PAUSED", f"future-dated file ignored, earlier pause kept: {s2}", p)
    return p


def t_sensor_vanishes():
    r = Rig("sensor_gone").start(duration=46)
    time.sleep(7); r.push(pumpPresent=False)
    time.sleep(36); st = r.status()
    r.wait(); p = []
    expect(st["state"] == "DEGRADED" and any("not responding" in d for d in st.get("degraded", [])), f"pump sensor gone: {st.get('degraded')}", p)
    return p


def t_cpu_changed_uses_table():
    r = Rig("cpu_changed", cpu_name="AMD Ryzen 9 9950X3D").start(duration=10)
    time.sleep(8); st = r.status()
    r.wait(); p = []
    expect(st.get("cpuMaxTemp") == 90, f"9950X3D -> 90 C from the table (got {st.get('cpuMaxTemp')})", p)
    expect(any("CPU changed" in d for d in st.get("degraded", [])), "CPU change flagged", p)
    return p


def t_limit_zero_uses_table():
    r = Rig("limit_zero", CpuMaxTempC=0).start(duration=10)
    time.sleep(8); st = r.status()
    r.wait(); p = []
    expect(st.get("cpuMaxTemp") == 85, f"0 = off is not allowed any more; 5800X3D -> 85 (got {st.get('cpuMaxTemp')})", p)
    return p


def t_cpu_limit_above_tjmax():
    r = Rig("cpu_above_tj", CpuMaxTempC=104).start(duration=10)   # 5800X3D: TjMax 90
    time.sleep(8); st = r.status()
    r.wait(); p = []
    expect(st.get("cpuMaxTemp") == 90, f"104 C -> the CPU's max, 90 C (got {st.get('cpuMaxTemp')})", p)
    expect("above this CPU's max" in r.log(), "logged", p)
    return p


def t_cpu_limit_too_low():
    r = Rig("cpu_too_low", temp=50, CpuMaxTempC=1).start(duration=16)
    time.sleep(8); st = r.status()
    r.wait(); log = r.log(); p = []
    expect(st.get("cpuMaxTemp") == 60, f"1 C -> 60 C (got {st.get('cpuMaxTemp')})", p)
    expect("DRY RUN - trip" not in log, "no power-off at 50 C (no power-off loop)", p)
    return p


def t_cpu_limit_unknown_cpu_capped():
    r = Rig("cpu_unknown_cap", cpu_name="Mystery CPU 3000", CpuName="", CpuMaxTempC=109).start(duration=10)
    time.sleep(8); st = r.status()
    r.wait(); p = []
    expect(st.get("cpuMaxTemp") == 105, f"unknown CPU, 109 C -> 105 C (got {st.get('cpuMaxTemp')})", p)
    return p


def t_unknown_cpu_fallback():
    r = Rig("unknown_cpu", cpu_name="Mystery CPU 3000", CpuName="", CpuMaxTempC=0).start(duration=10)
    time.sleep(8); st = r.status()
    r.wait(); p = []
    expect(st.get("cpuMaxTemp") == 95, f"unknown CPU -> 95 C fallback (got {st.get('cpuMaxTemp')})", p)
    return p


def t_broken_config():
    r = Rig("broken_config")
    with open(os.path.join(r.root, "config.json"), "w") as f:
        f.write("{ not json")
    r.start(duration=5)
    code = r.wait(); st = r.status(); p = []
    expect(code == 4, f"exit code {code}, want 4", p)
    expect(st["state"] == "DEGRADED", f"status {st['state']}", p)
    return p


def t_test_request():
    r = Rig("test_request").start(duration=22)
    time.sleep(7); r.control("test.json", "requested", datetime.now())
    time.sleep(4); st = r.status()
    r.wait(); p = []
    expect(st["state"] == "TEST", f"state {st['state']}, want TEST", p)
    return p


def t_no_power_permission():
    r = Rig("no_permission")
    r.push(privilegeFail=True)
    r.start(duration=10)
    time.sleep(8); st = r.status()
    r.wait(); p = []
    expect(any("No permission to power off" in d for d in st.get("degraded", [])), f"boot self-test: {st.get('degraded')}", p)
    return p


def t_test_then_real_pump_trip():
    # A real failure during a test: the real checks keep running, the real trip takes over, and the
    # still-open test pop-up's Cancel (it names the test) can't cancel the real trip.
    r = Rig("test_real_pump", temp=70).start(duration=56)
    time.sleep(6); r.control("test.json", "requested", datetime.now())
    time.sleep(3); st0 = r.status()
    r.push(pump=0)
    time.sleep(16); st1 = r.status()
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
    time.sleep(2); r.push(temp=92)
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
            r.push(temp=92)
        time.sleep(5)
    st = r.status()
    r.wait(); log = r.log(); p = []
    expect(log.count("TEST - trip:") == 1, f"one test only (got {log.count('TEST - trip:')})", p)
    expect("Test request ignored" in log, "later requests logged and ignored", p)
    expect("TRIPPED: CPU" in log or "DRY RUN - trip: CPU" in log, "real CPU trip still fired", p)
    expect(st.get("testAvailableIn", 0) > 0, f"status says when the next test is allowed ({st.get('testAvailableIn')})", p)
    return p


def t_bad_temp_reading():
    r = Rig("bad_temp", temp=3).start(duration=10)
    time.sleep(8); st = r.status()
    r.wait(); p = []
    expect(any("looks wrong" in d for d in st.get("degraded", [])), f"implausible CPU temp flagged: {st.get('degraded')}", p)
    return p


def t_sleep_restarts_trip_timers():
    # The pump reads 0 and the 10 s watch starts, then the PC sleeps 15 s. Windows' clock counts the sleep,
    # so before the fix the first reading after waking tripped at once. Now: 20 s to settle, then a full
    # new watch - and a pump that's really dead still trips.
    r = Rig("sleep_reset", temp=70).start("--simulate-sleep", 15, "--simulate-sleep-at", 14, duration=74)
    time.sleep(7); r.push(pump=0)
    time.sleep(31); st1 = r.status()          # ~9 s after waking
    r.wait(); log = r.log(); p = []
    expect("Woke up from sleep (15 s) while watching - the watch starts again" in log, "sleep detected, watch restarted", p)
    expect("too busy" not in log, "a sleep isn't called a busy PC", p)
    expect(st1["state"] != "TRIPPED", f"no instant trip after waking: {st1['state']}", p)
    expect("DRY RUN - trip: pump at 0 rpm" in log, "dead pump still trips after the settle time", p)
    return p


def t_restart_remembers_pump_spun():
    # The pump spins, the watchdog restarts (same boot), then the pump is dead: the normal pump trip must fire,
    # not be held as "never spun since boot".
    r = Rig("seen_restart", temp=70); r.push(bootId="500")
    r.start(duration=8); r.wait()
    r.push(pump=0)
    r.start(duration=34); r.wait()
    log = r.log(); p = []
    expect("already spun earlier this boot" in log, "remembered across the restart", p)
    expect("DRY RUN - trip: pump at 0 rpm" in log, "normal pump trip fired after the restart", p)
    return p


def t_pump_seen_other_boot_ignored():
    r = Rig("seen_old_boot", temp=70, pump=0); r.push(bootId="501")
    r.write_json("pump-seen.json", {"boot": "an-earlier-boot", "sensor": PUMP_ID})
    r.start(duration=24); r.wait()
    log = r.log(); p = []
    expect("already spun earlier this boot" not in log, "an earlier boot's record doesn't count", p)
    expect("DRY RUN - trip: pump at 0 rpm" not in log, "never-spun rules apply (no plain pump trip)", p)
    return p


def t_tray_version_mismatch_logged():
    r = Rig("tray_version").start(duration=18)
    time.sleep(5); ver = r.status().get("version")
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
    r = Rig("stall").start("--simulate-stall", 9, duration=22)
    r.wait(); p = []
    expect("Stalled: no check for" in r.log() and "the sensor read itself took" in r.log(), "slow-read stall line", p)
    return p


def t_busy_stall_keeps_trip_timers():
    # 2.5.2: a PC too busy to run LoopMedic (a job on every core) is NOT a sleep. Before, a 15-25 s hold-up was
    # taken for one: the pump watch restarted and a 20 s settle time began, delaying a real trip by 30 s or more.
    # Now the watch keeps going: the pump read 0 before and after the hold-up, so it trips straight away.
    r = Rig("busy_stall", temp=70).start("--simulate-busy", 15, "--simulate-busy-at", 14, duration=34)
    time.sleep(7); r.push(pump=0)
    r.wait(); log = r.log(); p = []
    expect("Stalled: no check for 1" in log and "the PC was too busy to run LoopMedic" in log, "busy stall logged as busy", p)
    expect("Woke up" not in log, "no sleep reset after a busy stall", p)
    expect("DRY RUN - trip: pump at 0 rpm" in log, "the trip fires right after the hold-up (no settle time)", p)
    return p


def t_runs_at_high_priority():
    # 2.5.2: Windows starts scheduled tasks below normal priority; the supervisor and the watchdog raise
    # themselves to High so busy programs can't hold them up.
    r = Rig("priority").start(duration=14, supervise=True)
    time.sleep(7)
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          "Get-CimInstance Win32_Process -Filter \"Name='LoopMedic.exe'\" | Where-Object { $_.CommandLine -like '*" + r.root + "*' } | "
                          "ForEach-Object { (Get-Process -Id $_.ProcessId).PriorityClass }"], capture_output=True, text=True).stdout.split()
    r.wait(); p = []
    expect(len(out) == 2 and all(x == "High" for x in out), f"supervisor + watchdog run at High: {out}", p)
    return p


def t_monthly_selftest():
    r = Rig("selftest").start("--selftest-min-uptime", 6, "--selftest-interval-hours", 0.003, duration=40)
    time.sleep(16)
    r.push(privilegeFail=True)   # second run (~11 s later) must fail
    time.sleep(20); st = r.status()
    r.wait(); log = r.log(); p = []
    expect("Monthly self-test OK" in log, "first self-test OK", p)
    expect("Monthly self-test FAILED" in log, "second self-test FAILED once permission is gone", p)
    expect(any("self-test FAILED" in d for d in st.get("degraded", [])), "failed self-test shows as DEGRADED", p)
    return p


def t_never_spun_hot_idle_trips():
    r = Rig("ns_trip", pump=0, temp=75, CpuHotSeconds=6)
    r.push(load=10)                         # dead pump from boot, CPU hot while nearly idle
    r.start(duration=20)
    time.sleep(16); s = r.status()
    r.wait(); log = r.log(); p = []
    expect(s["state"] == "TRIPPED" and s.get("tripKind") == "neverspun", f"never-spun trip: {s['state']}/{s.get('tripKind')}", p)
    expect("hasn't spun since boot" in log and "would power off" in log, "trip logged with its reason", p)
    return p


def t_never_spun_cool_warns_only():
    r = Rig("ns_cool", pump=0, temp=45, CpuHotSeconds=6)
    r.push(load=10)                         # cable on the wrong header, cooler fine
    r.start(duration=16)
    time.sleep(12); s = r.status()
    r.wait(); log = r.log(); p = []
    expect(s["state"] == "DEGRADED", f"cool CPU: {s['state']}, want DEGRADED (warning only)", p)
    expect("since boot - cable moved?" in log and "would power off" not in log, "warned, never tripped", p)
    return p


def t_never_spun_busy_cpu_no_trip():
    r = Rig("ns_busy", pump=0, temp=78, CpuHotSeconds=6)
    r.push(load=80)                         # misplugged pump while gaming: hot because busy
    r.start(duration=18)
    time.sleep(14); s = r.status()
    r.wait(); p = []
    expect(s["state"] == "DEGRADED", f"busy CPU: {s['state']}, want DEGRADED", p)
    expect("would power off" not in r.log(), "a busy CPU is left to the normal CPU trip", p)
    return p


def t_never_spun_no_load_sensor():
    r = Rig("ns_noload", pump=0, temp=75, CpuHotSeconds=6).start(duration=16)
    time.sleep(12); s = r.status()
    r.wait(); p = []
    expect(s["state"] == "DEGRADED" and "would power off" not in r.log(), f"no load reading -> warning only ({s['state']})", p)
    return p


def t_never_spun_boot_loop_guard():
    r = Rig("ns_guard", pump=0, temp=75, CpuHotSeconds=6)
    r.push(load=10)
    r.write_json("last-poweroff.json", {"at": datetime.now().astimezone().isoformat(), "reason": "pump hasn't spun since boot",
                                        "kind": "neverspun", "reported": False})
    r.start(duration=26)
    time.sleep(16); s1 = r.status()
    r.push(pump=2400)                       # pump fixed -> guard cleared
    r.wait(); log1 = r.log(); p = []
    with open(os.path.join(r.root, "last-poweroff.json")) as f:
        lp = json.load(f)
    expect(s1["state"] == "DEGRADED", f"guarded boot: {s1['state']}, want DEGRADED (no trip)", p)
    expect(any("already powered off once" in d for d in s1.get("degraded", [])), "tray gets the guard warning", p)
    expect("NOT powering off" in log1 and "would power off" not in log1, "alarm only, no power-off", p)
    expect(lp.get("cleared") is True and "armed again" in log1, f"pump spun -> guard cleared ({lp})", p)
    # next boot with the pump dead again: the rule works normally
    r.push(pump=0)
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


def repo_version():
    m = re.search(VERSION_RE, open(VERSION_SRC, encoding="utf-8").read(), re.M)
    return m.group(1)


VERSION_SRC = os.path.join(REPO, "src", "LoopMedic.cs")
README_FILES = [os.path.join(REPO, "..", "README.md"), os.path.join(REPO, "package", "README.txt")]


def release_key_fingerprints():
    """{part: [SHA-256 of each built-in release key's modulus, spaced hex removed]} for the service and the tray."""
    import hashlib
    out = {}
    for part in ("src/LoopMedic.cs", "tray/LoopMedicTray.cs"):
        src = open(os.path.join(REPO, part), encoding="utf-8").read()
        mods = re.findall(r'const string (?:Backup)?KeyModulus = "([^"]+)";', src)
        out[part] = [hashlib.sha256(base64.b64decode(m)).hexdigest().upper() for m in mods]
    return out
VERSION_RE = r'public const string Version = "(\d+\.\d+\.\d+)";'


def update_pkg(name, version, extra=None, tamper=False, signer=0):
    """A small signed LoopMedic.zip (the parts --apply-update looks at). Returns (folder, zip, sig)."""
    import zipfile
    d = os.path.join(BASE, name)
    os.makedirs(d, exist_ok=True)
    z = os.path.join(d, "LoopMedic.zip")
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("LoopMedic/src/LoopMedic.cs", f'class X {{ public const string Version = "{version}"; }}\n')
        f.writestr("LoopMedic/Update-LoopMedic.ps1", "Write-Host 'test package'\n")
        for k, v in (extra or {}).items():
            f.writestr(k, v)
    data = open(z, "rb").read()
    with open(z + ".sig", "wb") as f:
        f.write(sign(data, signer))
    if tamper:                               # changed after signing (e.g. swapped before the admin prompt)
        with zipfile.ZipFile(z, "a") as f:
            f.writestr("LoopMedic/evil.ps1", "Write-Host 'not signed'\n")
    return d, z, z + ".sig"


def apply_update(d, z, sig, *extra, dry=True, key=True):
    args = [EXE, "--apply-update", "--package", z, "--sig", sig]
    if dry:
        args += ["--apply-dry-run", "--root", d]
    if key:
        args += ["--test-key", test_key()[2]]
    r = subprocess.run(args + list(extra), capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    return r.returncode, r.stdout + r.stderr


def t_update_newer_accepted():
    d, z, sig = update_pkg("upd_newer", "9.9.9")
    rc, out = apply_update(d, z, sig)
    p = []
    expect(rc == 0 and "would run" in out, f"signed newer package: rc {rc}, {out.strip()[-200:]}", p)
    expect(os.path.exists(os.path.join(d, "staging", "x", "LoopMedic", "Update-LoopMedic.ps1")), "unpacked in staging", p)
    expect("-AllowDowngrade" not in out, "no downgrade switch passed on", p)
    return p


def t_update_backup_key_accepted_unknown_key_refused():
    p = []
    d, z, sig = update_pkg("upd_backup_key", "9.9.9", signer=1)
    rc, out = apply_update(d, z, sig)
    expect(rc == 0, f"signed with the backup key: accepted (rc {rc}, {out.strip()[-160:]})", p)
    d, z, sig = update_pkg("upd_unknown_key", "9.9.9", signer=2)
    rc, out = apply_update(d, z, sig)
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
    d, z, sig = update_pkg("upd_tampered", "9.9.9", tamper=True)
    rc, out = apply_update(d, z, sig)
    p = []
    expect(rc == 2 and "signature" in out, f"tampered package: rc {rc}, want 2 (signature)", p)
    expect(not os.path.exists(os.path.join(d, "staging", "x")), "nothing unpacked", p)
    return p


def t_update_older_refused_and_allow_downgrade():
    p = []
    for v in ("1.0.0", repo_version()):
        d, z, sig = update_pkg("upd_old_" + v.replace(".", "_"), v)
        rc, out = apply_update(d, z, sig)
        expect(rc == 3 and "not newer" in out, f"package {v}: rc {rc}, want 3 (not newer)", p)
    d, z, sig = update_pkg("upd_downgrade", "1.0.0")
    rc, out = apply_update(d, z, sig, "--allow-downgrade")
    expect(rc == 0 and "-AllowDowngrade" in out, f"--allow-downgrade: rc {rc}, {out.strip()[-200:]}", p)
    return p


def t_update_path_escape_refused():
    d, z, sig = update_pkg("upd_escape", "9.9.9", extra={"../escaped.txt": "x"})
    rc, out = apply_update(d, z, sig)
    p = []
    expect(rc == 4 and "unexpected file" in out, f"zip with ../: rc {rc}, want 4", p)
    expect(not os.path.exists(os.path.join(d, "staging", "escaped.txt")), "nothing written outside", p)
    return p


def t_update_test_switches_need_dry_run():
    d, z, sig = update_pkg("upd_real_testkey", "9.9.9")
    rc, out = apply_update(d, z, sig, dry=False)          # a real run handed the test key
    p = []
    expect(rc == 6 and "can't be used for a real update" in out, f"test key on a real update: rc {rc}, want 6", p)
    return p


def t_update_environment_is_clean():
    # 2.5.3: the user's environment variables (any of their programs can change them) never reach the admin update
    d, z, sig = update_pkg("upd_env", "9.9.9")
    bad = os.path.join(d, "planted")
    env = dict(os.environ, WINDIR=bad, COR_PROFILER_PATH=bad, PSModulePath=bad, LOOPMEDIC_PLANTED=bad,
               PATH=bad + ";" + os.environ["PATH"])
    r = subprocess.run([EXE, "--apply-update", "--package", z, "--sig", sig, "--apply-dry-run", "--root", d,
                        "--test-key", test_key()[2]], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL, env=env)
    got = {k.lower(): v for k, v in re.findall(r"DRY RUN - env ([^=\r\n]+)=([^\r\n]*)", r.stdout)}
    p = []
    expect(r.returncode == 0 and "systemroot" in got, f"dry run lists the environment: rc {r.returncode}, {r.stdout.strip()[-200:]}", p)
    leaked = sorted(k for k, v in got.items() if "planted" in (k + v).lower())
    expect(not leaked, f"nothing planted is passed on (got {leaked})", p)
    expect(os.path.exists(os.path.join(got.get("windir", ""), "System32", "icacls.exe")), f"windir is the real one ({got.get('windir')})", p)
    return p


def t_build_ignores_changed_windir():
    # 2.5.3: build.ps1 (admin during an update) must use Windows' own compiler, not one WINDIR points at
    d = os.path.join(BASE, "build_windir")
    fake = os.path.join(d, "fakewin", "Microsoft.NET", "Framework64", "v4.0.30319")
    os.makedirs(fake)
    marker = os.path.join(d, "fake-ran.txt")
    src = os.path.join(d, "fake.cs")
    with open(src, "w", encoding="utf-8") as f:
        f.write('class P { static int Main() { System.IO.File.WriteAllText(@"' + marker + '", "ran"); return 0; } }')
    import ctypes
    buf = ctypes.create_unicode_buffer(260)
    ctypes.windll.kernel32.GetSystemWindowsDirectoryW(buf, 260)
    win = buf.value
    real = os.path.join(win, "Microsoft.NET", "Framework64", "v4.0.30319", "csc.exe")
    subprocess.run([real, "/nologo", "/out:" + os.path.join(fake, "csc.exe"), src], check=True, capture_output=True, timeout=60)
    out = os.path.join(d, "out")
    r = subprocess.run([os.path.join(win, "System32", "WindowsPowerShell", "v1.0", "powershell.exe"), "-NoProfile", "-ExecutionPolicy", "Bypass",
                        "-File", os.path.join(REPO, "build.ps1"), "-OutDir", out],
                       capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL, env=dict(os.environ, WINDIR=os.path.join(d, "fakewin")))
    p = []
    expect(not os.path.exists(marker), "the planted compiler never ran", p)
    expect(r.returncode == 0 and os.path.exists(os.path.join(out, "LoopMedic.exe")) and os.path.exists(os.path.join(out, "LoopMedicTray.exe")),
           f"both programs still build: rc {r.returncode}, {(r.stdout + r.stderr).strip()[-300:]}", p)
    return p


def t_update_keys_match():
    tray = open(os.path.join(REPO, "tray", "LoopMedicTray.cs"), encoding="utf-8").read()
    exe = open(VERSION_SRC, encoding="utf-8").read()
    a = re.findall(r'const string KeyModulus = "([^"]+)";', tray)
    b = re.findall(r'const string KeyModulus = "([^"]+)";', exe)
    p = []
    expect(len(a) == 1 and len(b) == 1 and a == b, "tray and LoopMedic.exe carry the same release key", p)
    return p


def t_last_poweroff_notice():
    r = Rig("last_poweroff")
    r.write_json("last-poweroff.json", {"at": datetime.now().astimezone().isoformat(), "reason": "pump at 0 rpm for 10s", "kind": "pump", "reported": False})
    r.start(duration=8)
    time.sleep(6); st = r.status()
    r.wait(); p = []
    with open(os.path.join(r.root, "last-poweroff.json")) as f:
        lp = json.load(f)
    expect("Last power-off by LoopMedic" in r.log(), "logged once at start", p)
    expect((st.get("lastPowerOff") or {}).get("reason") == "pump at 0 rpm for 10s", f"status carries it for the tray: {st.get('lastPowerOff')}", p)
    expect(lp.get("reported") is True, "marked as reported", p)
    return p


def t_air_cooler_fan_stops():
    r = Rig("air_cooler", pump=900, temp=88, CoolerType="air", PumpMinRpm=250).start(duration=26)
    time.sleep(7); st = r.status(); r.push(pump=0)
    r.wait(); log = r.log(); p = []
    expect(st.get("coolerType") == "air", f"status says air cooler ({st.get('coolerType')})", p)
    expect("air cooler" in log and "CPU fan: Fan #1" in log, "start line names the CPU fan", p)
    expect("CPU fan stopped: 0 rpm" in log, "a stopped CPU fan is watched like a stopped pump", p)
    expect("CPU fan at 0 rpm" in log and "would power off in 5s" in log, "same trip rule (CPU hot -> 5 s)", p)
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


def t_health_off_by_default():
    r = Rig("health_off")      # no EarlyWarning in config: the experimental feature stays off
    health_history(r, 30, lambda ago: 2050 if ago <= 3 else 2400)
    r.start(duration=6).wait()
    st = r.status(); p = []    # the last status it wrote: on a busy PC there may be none yet after a few seconds
    expect("EARLY WARNING" not in r.log(), "no early warning unless switched on", p)
    expect(st.get("earlyWarning") is False, f"status says it's off ({st.get('earlyWarning')})", p)
    return p


def t_health_dying_pump():
    r = Rig("health_dying", EarlyWarning=True)
    health_history(r, 30, lambda ago: 2050 if ago <= 3 else 2400)    # the last 3 days ~15% slower
    r.start(duration=8)
    time.sleep(6); st = r.status()
    r.wait(); log = r.log(); p = []
    expect("EARLY WARNING: Your pump has run 15% slower" in log, "15% slower for 3 days -> early warning in the log", p)
    hw = st.get("healthWarning") or {}
    expect("slower than its normal" in (hw.get("text") or ""), f"warning handed to the tray ({hw})", p)
    expect(st.get("state") in ("ARMED", "STARTING"), f"a warning only - protection state unchanged ({st.get('state')})", p)
    expect(not st.get("degraded"), "not shown as DEGRADED", p)
    return p


def t_health_speed_setting_raised():
    r = Rig("health_raised", EarlyWarning=True)
    health_history(r, 30, lambda ago: 2800 if ago <= 3 else 2400)    # pump curve changed upwards
    r.start(duration=6)
    r.wait(); log = r.log(); p = []
    expect("EARLY WARNING: Your pump has run 17% faster" in log and "air in it or low coolant" in log, "faster -> early warning (air / low coolant?)", p)
    expect("Learning the new normal" not in log, "not relearned silently", p)
    with open(os.path.join(r.root, "health-samples.jsonl"), encoding="utf-8") as f:
        expect(f.read().strip() != "", "the learned normal is kept (Relearn in the tray resets it)", p)
    return p


def t_health_slow_decline():
    # 5 flat days set the normal, then the pump loses ~20 rpm a day for 23 days: the fixed normal catches it
    r = Rig("health_decline", EarlyWarning=True)
    health_history(r, 37, lambda ago: 2400 if ago >= 23 else 2400 - (23 - ago) * 20)
    r.start(duration=6)
    r.wait(); log = r.log(); p = []
    expect("Learned the normal pump speed: 2,400 rpm" in log, "normal learned from the first 5 days", p)
    expect("EARLY WARNING" in log, "a slow decline is caught against the fixed normal", p)
    return p


def t_health_steady_and_learning():
    a = Rig("health_steady", EarlyWarning=True); health_history(a, 30, lambda ago: 2400 + (ago % 1) * 20)
    b = Rig("health_learning", EarlyWarning=True); health_history(b, 4, lambda ago: 2000 if ago <= 2 else 2400)   # only 4 days: still learning
    c = Rig("health_too_soon", EarlyWarning=True); health_history(c, 6, lambda ago: 2000 if ago <= 1 else 2400)   # learned, but < 3 days since
    a.start(duration=6); b.start(duration=6); c.start(duration=6)
    a.wait(); b.wait(); c.wait(); p = []
    expect("Learned the normal" in c.log() and "EARLY WARNING" not in c.log(), "no verdict until a full 3 days after learning", p)
    expect("EARLY WARNING" not in a.log(), "a steady pump never warns", p)
    expect("EARLY WARNING" not in b.log(), "no warning before 5 days of history", p)
    return p


def t_health_samples_and_relearn():
    # short windows: a sample every 6 s from 3+ readings, no warm-up
    r = Rig("health_sampling", EarlyWarning=True, HealthSampleMinutes=0.1, HealthMinReadings=3, HealthWarmupSeconds=0).start(duration=26)
    time.sleep(16)
    r.control("health-reset.json", "at", datetime.now())
    r.wait(); p = []
    path = os.path.join(r.root, "health-samples.jsonl")
    lines = open(path, encoding="utf-8").read().split() if os.path.exists(path) else []
    expect("Relearn requested from the tray" in r.log(), "relearn request from the tray handled", p)
    expect(len(lines) >= 1, f"samples written after the relearn ({len(lines)})", p)
    if lines:
        s = json.loads(lines[-1])
        expect("all" in s["bands"] and abs(s["bands"]["all"][0] - 2400) < 1, f"sample = median rpm of the window ({s})", p)
    return p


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


def t_mail_on_trip_password_encrypted():
    smtp = FakeSmtp()
    r = Rig("mail_trip", temp=88)
    r.write_json("mail.json", mail_json(smtp.port))
    r.start(duration=24)
    time.sleep(7); r.push(pump=0)
    r.wait(); log = r.log(); p = []
    with open(os.path.join(r.root, "mail.json"), encoding="utf-8") as f:
        m = json.load(f)
    expect(m.get("Password") == "" and len(m.get("PasswordProtected", "")) > 40, f"password encrypted in mail.json ({m.get('Password')!r})", p)
    expect("hunter2-test" not in open(os.path.join(r.root, "mail.json"), encoding="utf-8").read(), "no plain-text password left", p)
    expect("Email alerts on" in log, "mail switched on at start", p)
    expect(any("POWERING OFF" in s for s in smtp.subjects()), f"power-off email received ({smtp.subjects()})", p)
    expect("WOULD POWER OFF NOW" in log, "the power-off still happened", p)
    expect(not any(smtp.logins), "no login sent over a plain (\"Security\": \"none\") connection", p)
    expect("Username and password NOT sent" in log, "and the log says why", p)
    return p


def t_mail_reload_bad_json_and_warning():
    smtp = FakeSmtp()
    r = Rig("mail_reload")
    r.write_json("mail.json", mail_json(smtp.port, enabled=False))
    r.start(duration=40)
    time.sleep(5)
    r.write_json("mail.json", mail_json(smtp.port))                 # switched on while running: no restart
    time.sleep(6)
    with open(os.path.join(r.root, "mail.json"), "w", encoding="utf-8") as f:
        f.write('{ "Enabled": true, "Server": ')                    # a broken save
    time.sleep(5)
    r.push(pump=400)                                                 # slow pump -> warning email
    r.wait(); log = r.log(); p = []
    expect("Email alerts on" in log, "change picked up without a restart", p)
    expect("has a mistake" in log, "broken mail.json logged", p)
    expect(any("Warning" in s and "slower" in s for s in smtp.subjects()), f"warning email still sent with the old settings ({smtp.subjects()})", p)
    return p


def t_mail_test_email():
    smtp = FakeSmtp()
    a = Rig("mail_test_cmd"); a.write_json("mail.json", mail_json(smtp.port))
    out = subprocess.run([EXE, "--test-mail", "--root", a.root, "--no-eventlog"], capture_output=True, text=True, timeout=60)
    b = Rig("mail_test_tray"); b.write_json("mail.json", mail_json(smtp.port))
    b.start(duration=12)
    time.sleep(5); b.control("mail-test.json", "at", datetime.now())
    time.sleep(3); st = b.status()
    b.wait(); p = []
    expect(out.returncode == 0 and "Test alert sent" in out.stdout, f"--test-mail sends at once ({out.returncode}: {out.stdout.strip()})", p)
    expect(st.get("mail") is True, "status tells the tray mail is on", p)
    expect("Test email requested from the tray" in b.log(), "tray request handled", p)
    expect(sum("test alert" in s for s in smtp.subjects()) == 2, f"two test alerts received ({smtp.subjects()})", p)
    return p


def t_setup_guided():
    setup_ps = os.path.join(os.path.dirname(os.path.dirname(EXE)), "package", "Setup-LoopMedic.ps1")
    tmpl = os.path.join(os.path.dirname(os.path.dirname(EXE)), "package", "config.template.json")
    r = Rig("setup_guided", temp=45)
    left = json.load(open(tmpl, encoding="utf-8-sig"))
    left["PumpMinRpm"] = 200         # as an earlier air-cooler run in the same folder leaves it
    r.write_json("config.json", left)
    # AIO cooler (1), pick fan #1 (1), CPU limit "80c", early warning "n", skip mail "n"
    out = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", setup_ps, "-Cli", "-FakeSensors", r.fake, "-OutRoot", r.root],
        input="1\n1\n80c\nn\nn\n", capture_output=True, text=True, timeout=60,
    )
    cfg = json.load(open(os.path.join(r.root, "config.json"), encoding="utf-8-sig"))
    p = []
    expect(out.returncode == 0, f"setup exited {out.returncode}: {out.stderr.strip()}", p)
    expect(cfg.get("CoolerType") == "aio", f"CoolerType aio ({cfg.get('CoolerType')})", p)
    expect(cfg.get("PumpSensorId") == PUMP_ID, f"fastest fan picked ({cfg.get('PumpSensorId')})", p)
    expect(cfg.get("CpuMaxTempC") == 80, f"80c parsed as 80 ({cfg.get('CpuMaxTempC')})", p)
    expect(cfg.get("EarlyWarning") is False, "early warning off", p)
    expect(cfg.get("PumpMinRpm") == 500, f"a pump gets the pump's warning speed, not the leftover fan one ({cfg.get('PumpMinRpm')})", p)
    return p


def t_dead_fan_and_zero_rpm_learning():
    # 1. Cool stop during learning: starts as "idle", then warns "stopped" after --fan-cool-stop-seconds; mute clears it
    r = Rig("fan_watch", temp=45)
    r.start("--fan-stop-seconds", 3, "--fan-cool-stop-seconds", 5, duration=22)
    time.sleep(4)
    r.push(temp=45, fan2=0)
    time.sleep(2); st_idle = r.status()
    time.sleep(6); st_stop = r.status()
    r.write_json(os.path.join("control", "fan-mute.json"), {"id": "/lpc/fake/0/fan/1", "at": datetime.now().astimezone().isoformat()})
    time.sleep(3); st_mute = r.status()
    r.wait()

    # 2. Learned zero-RPM (3 cycles over 3 days): stays "idle" while cool
    r2 = Rig("fan_learned", temp=45)
    r2.write_json("fan-curves.json", {"/lpc/fake/0/fan/1": {"muted": False, "cycles": 3, "firstCycle": (datetime.now() - timedelta(days=3)).astimezone().isoformat(), "lastRpm": 1200, "seenSpin": True}})
    r2.start("--fan-stop-seconds", 3, "--fan-cool-stop-seconds", 4, duration=14)
    time.sleep(4); r2.push(temp=45, fan2=0)
    time.sleep(6); st_learned = r2.status()
    r2.wait()

    p = []
    f_idle = next((x for x in st_idle.get("fans", []) if x.get("name") == "Fan #2"), {})
    f_stop = next((x for x in st_stop.get("fans", []) if x.get("name") == "Fan #2"), {})
    f_mute = next((x for x in st_mute.get("fans", []) if x.get("name") == "Fan #2"), {})
    f_lrn = next((x for x in st_learned.get("fans", []) if x.get("name") == "Fan #2"), {})
    expect(f_idle.get("state") == "idle", f"cool stop starts idle ({f_idle})", p)
    expect(f_stop.get("state") == "stopped" and st_stop.get("state") == "ARMED", f"warns stopped without tripping ({f_stop}, {st_stop.get('state')})", p)
    expect("WARNING: Case fan Fan #2 stopped" in r.log(), "stopped logged", p)
    expect(f_mute.get("state") == "idle", f"mute clears stopped ({f_mute})", p)
    expect(f_lrn.get("state") == "idle", f"learned zero-RPM stays idle while cool ({f_lrn})", p)
    return p


def t_fan_rules_learned_and_learning():
    """2.5.1: the 60 C rule covers learned fans, long cool stops still count as learning cycles, 55-59 C stops don't,
    and a mute request for something that isn't a case fan is ignored (never reaches the log as typed)."""
    FID = "/lpc/fake/0/fan/1"
    fast = ("--fan-stop-seconds", 3, "--fan-cool-stop-seconds", 5, "--fan-hot-stop-seconds", 4)

    def curves(rig, cycles):
        rig.write_json("fan-curves.json", {FID: {"muted": False, "cycles": cycles, "firstCycle": (datetime.now() - timedelta(days=3)).astimezone().isoformat(),
                                                 "lastRpm": 1200, "seenSpin": True}})

    def fan(st):
        return next((x for x in st.get("fans", []) if x.get("id") == FID), {})

    # 1. learned fan stops while the CPU is already >= 60 C -> warns after --fan-stop-seconds
    a = Rig("fan_learned_warm_stop", temp=65); curves(a, 3)
    a.start(*fast, duration=14)
    time.sleep(4); a.push(temp=65, fan2=0)
    time.sleep(7); st_a = a.status(); a.wait()

    # 2+3. learned fan off while cool, CPU then warms to 65 C -> stays idle; CPU reaches 72 C -> warns (hot rule)
    b = Rig("fan_learned_warmup", temp=45); curves(b, 3)
    b.start(*fast, duration=24)
    time.sleep(4); b.push(temp=45, fan2=0)
    time.sleep(3); b.push(temp=65)
    time.sleep(7); st_b_warm = b.status()
    b.push(temp=72)
    time.sleep(8); st_b_hot = b.status(); b.wait()

    # 4+5. still learning (2 cycles): a long cool stop warns, the fan restarts by itself -> 3rd cycle -> now learned,
    #      so the next long cool stop stays idle
    c = Rig("fan_long_stop_counts", temp=45); curves(c, 2)
    c.start(*fast, duration=26)
    time.sleep(4); c.push(fan2=0)
    time.sleep(8); st_c_warn = c.status()
    c.push(fan2=1200)
    time.sleep(4); c.push(fan2=0)
    time.sleep(8); st_c_learned = c.status(); c.wait()

    # 6. a stop that begins at 57 C (between cool and warm) is not a learning cycle; plus a bogus mute request
    d = Rig("fan_57c_no_cycle", temp=57); curves(d, 2)
    d.start(*fast, duration=26)
    time.sleep(4); d.push(fan2=0)
    time.sleep(8)
    d.write_json(os.path.join("control", "fan-mute.json"), {"id": "not-a-fan\r\nWARNING: fake line", "at": datetime.now().astimezone().isoformat()})
    d.push(fan2=1200)
    time.sleep(4); d.push(temp=45, fan2=0)
    time.sleep(8); st_d = d.status(); d.wait()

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
    a.write_json("mail.json", {
        "Enabled": False,
        "NtfyEnabled": True, "NtfyServer": f"http://127.0.0.1:{port}", "NtfyTopic": "lm-secret-topic-99",
        "DiscordEnabled": True, "DiscordWebhook": f"http://127.0.0.1:{port}/api/webhooks/123/abc",
    })
    out = subprocess.run([EXE, "--test-mail", "--root", a.root, "--no-eventlog"], capture_output=True, text=True, timeout=60)
    saved = json.load(open(os.path.join(a.root, "mail.json"), encoding="utf-8"))
    srv.shutdown()
    p = []
    expect(out.returncode == 0 and "ntfy" in out.stdout and "Discord" in out.stdout, f"--test-mail ntfy+discord ({out.returncode}: {out.stdout.strip()})", p)
    expect(saved.get("NtfyTopic") == "" and bool(saved.get("NtfyTopicProtected")), "ntfy topic encrypted", p)
    expect(saved.get("DiscordWebhook") == "" and bool(saved.get("DiscordWebhookProtected")), "discord webhook encrypted", p)
    expect(any(path == "/lm-secret-topic-99" for path, _, _ in got), f"ntfy POST received ({[x[0] for x in got]})", p)
    expect(any(path == "/api/webhooks/123/abc" and "LoopMedic" in body for path, _, body in got), "discord POST received", p)
    return p


def t_mail_server_down_never_delays_power_off():
    r = Rig("mail_down", temp=88)
    r.write_json("mail.json", mail_json(free_port()))               # nothing listening there
    r.start(duration=24)
    time.sleep(7); r.push(pump=0)
    r.wait(); log = r.log(); p = []

    def at(text):
        line = next((l for l in log.splitlines() if text in l), None)
        return datetime.strptime(line[:19], "%Y-%m-%d %H:%M:%S") if line else None
    t0, t1 = at("would power off in 5s"), at("WOULD POWER OFF NOW")
    took = (t1 - t0).total_seconds() if t0 and t1 else 999
    expect(took <= 6, f"5 s countdown kept with the mail server down ({took} s)", p)
    expect("Mail: not sent" in log, "failed send logged", p)
    return p


def t_temperature_only():
    r = Rig("temp_only", PumpSensorId="").start(duration=10)
    time.sleep(8); st = r.status()
    r.wait(); p = []
    expect(st["state"] in ("ARMED", "STARTING"), f"no pump wire = temperature-only, still armed ({st['state']})", p)
    expect("temperature-only protection" in r.log(), "logged", p)
    return p


def t_supervisor_restarts_crash():
    r = Rig("sup_crash").start("--crash-after", 6, duration=0, supervise=True)
    time.sleep(16)
    r.proc.kill()
    log = r.log(); p = []
    expect("watchdog exited (code 1) - restarting in 2 s" in log, "supervisor restarted the crashed watchdog", p)
    expect(log.count("started (DRY RUN)") >= 2, "watchdog came back", p)
    return p


def t_supervisor_restarts_hang():
    r = Rig("sup_hang").start("--hang-after", 6, duration=0, supervise=True)
    time.sleep(100)
    r.proc.kill()
    log = r.log(); p = []
    expect("stopped responding for 30 s - restarting it" in log, "supervisor restarted the hung watchdog", p)
    return p


# ---------------------------------------------------------------- power-off log + checkup (2.4.0)
def flight_doc(boot, temps, rpms, clean=False, cpu_max=85, step=2.0):
    samples = [[1000.0 + i * step, rpm, tc, 20] for i, (tc, rpm) in enumerate(zip(temps, rpms))]
    return {"v": 1, "version": "2.4.0", "bootId": boot, "savedAt": (datetime.now() - timedelta(minutes=5)).astimezone().isoformat(),
            "savedT": samples[-1][0] if samples else 0, "trip": None, "cleanStop": clean, "samples": samples,
            "pumpLabel": "pump", "pumpWatched": True, "pumpMin": 500, "pumpStopped": 150, "cpuMax": cpu_max}


def read_rig_json(rig, name):
    try:
        with open(os.path.join(rig.root, name), encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def iso_age(s):
    try:
        return (datetime.now().astimezone() - datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", s))).total_seconds()
    except (TypeError, ValueError):
        return 1e9


POWER_CUT = [{"id": 41, "BugcheckCode": 0, "PowerButtonTimestamp": 0, "SleepInProgress": 0}, {"id": 6008}]


def t_flight_clean_stop_and_new_boot():
    r = Rig("flight_clean"); r.push(bootId="310")
    r.start(duration=12); r.wait(); p = []
    f1 = read_rig_json(r, "flight.json") or {}
    expect(f1.get("cleanStop") is True and f1.get("bootId") == "310", f"normal stop saved as clean ({f1.get('cleanStop')})", p)
    expect(len(f1.get("samples") or []) >= 4, f"readings recorded ({len(f1.get('samples') or [])})", p)
    r.push(bootId="311")
    r.start(duration=8); time.sleep(6); st = r.status(); r.wait()
    prev = read_rig_json(r, "flight-previous.json") or {}
    expect(prev.get("bootId") == "310", "the earlier boot's recording was moved aside", p)
    expect(st.get("lastShutdown") is None, f"a clean shutdown shows nothing ({st.get('lastShutdown')})", p)
    return p


def t_flight_windows_normal_shutdown_is_quiet():
    # Windows gives no stop signal at shutdown: a recording without cleanStop + no event 41/6008 = a normal shutdown
    r = Rig("flight_winnormal"); r.push(bootId="311", shutdownEvents=[])
    r.write_json("flight.json", flight_doc("310", [45] * 30, [2400] * 30))
    r.start(duration=8); time.sleep(6); st = r.status(); r.wait(); p = []
    expect(st.get("lastShutdown") is None, f"no events -> nothing shown ({st.get('lastShutdown')})", p)
    expect("unexpectedly" not in r.log(), "no unexpected-shutdown line", p)
    return p


def t_flight_same_boot_restart_continues():
    r = Rig("flight_restart"); r.push(bootId="310")
    r.write_json("flight.json", flight_doc("310", [50] * 20, [2400] * 20))
    r.start(duration=8); r.wait(); p = []
    f = read_rig_json(r, "flight.json") or {}
    expect(not os.path.exists(os.path.join(r.root, "flight-previous.json")), "same boot (restart): nothing moved aside", p)
    expect(len(f.get("samples") or []) >= 22, f"earlier readings kept ({len(f.get('samples') or [])})", p)
    return p


def t_flight_unexpected_verdicts():
    cases = {"heat": ([60 + i for i in range(30)], [2400] * 25 + [0] * 5, POWER_CUT, "power was cut"),
             "normal": ([45] * 30, [2400] * 30, [{"id": 41, "BugcheckCode": 2684354561}], "stop code 0xA0000001"),
             "high": ([75] * 30, [2400] * 30, [{"id": 41, "BugcheckCode": 0, "PowerButtonTimestamp": 133}], "power button"),
             "nodata": ([], [], [{"id": 6008}], "didn't shut down properly")}
    rigs = {}
    for k, (temps, rpms, evs, _) in cases.items():
        r = Rig(f"flight_{k}"); r.push(bootId="311", shutdownEvents=evs)
        r.write_json("flight.json", flight_doc("310", temps, rpms))
        with open(os.path.join(r.root, "loopmedic.log"), "w", encoding="utf-8") as f:
            f.write("2026-11-28 10:00:00  OK  pump 2400 rpm, CPU 45 C  (previous run)\n")
        rigs[k] = r.start(duration=10)
    time.sleep(8)
    p = []
    for k, r in rigs.items():
        st = r.status(); r.wait()
        ls = st.get("lastShutdown") or {}
        expect(ls.get("kind") == "unexpected" and ls.get("verdict") == k, f"{k}: verdict {ls.get('verdict')} ({ls.get('verdictText')})", p)
        expect(cases[k][3] in (ls.get("kindLine") or ""), f"{k}: kind line from Windows' events ({ls.get('kindLine')})", p)
        prev = read_rig_json(r, "flight-previous.json") or {}
        expect((prev.get("shutdown") or {}).get("verdict") == k and any("previous run" in x for x in prev.get("logTail") or []),
               f"{k}: verdict + previous log lines saved with the recording", p)
    expect("powered off unexpectedly" in rigs["heat"].log(), "logged at start-up", p)
    ck = read_rig_json(rigs["normal"], "checkup-period.json") or {}
    expect(len(ck.get("unexpected") or []) == 1, "counted for the monthly checkup", p)
    return p


def t_flight_hardware_errors():
    def at(minutes):      # minutes before the last saved reading (which is 5 min old in flight_doc)
        return (datetime.now() - timedelta(minutes=5 + minutes)).astimezone().isoformat()
    cut = POWER_CUT
    cases = {  # name: (shutdown events, hardware errors, code, words that must be in the text)
        "none": (cut, [], "none", "recorded no hardware errors"),
        "cpu": (cut, [{"id": 18, "at": at(-1)}], "fatal", "serious hardware error, reported by the processor."),
        "gpu": (cut, [{"id": 1, "at": at(-1)}, {"id": 16, "at": at(-1)}], "fatal", "on a PCI Express device"),
        "ram": (cut, [{"id": 46, "at": at(-1)}], "fatal", "in the memory (RAM)"),
        "stopcode": ([{"id": 41, "BugcheckCode": 0x124}], [], "fatal", "0x124"),
        "small": (cut, [{"id": 17, "at": at(m)} for m in (5, 10, 20)] + [{"id": 19, "at": at(30)}], "corrected", "corrected 4 smaller ones on a PCI Express device"),
        "old": (cut, [{"id": 18, "at": at(60 * 24)}, {"id": 17, "at": at(60 * 5)}, {"id": 3, "at": at(2)}], "none", "recorded no hardware errors"),
        "normal_shutdown": ([], [{"id": 18, "at": at(-1)}], None, "")}
    rigs = {}
    for k, (evs, hw, _, _) in cases.items():
        r = Rig(f"hw_{k}"); r.push(bootId="311", shutdownEvents=evs, hardwareErrors=hw)
        r.write_json("flight.json", flight_doc("310", [45] * 30, [2400] * 30))
        rigs[k] = r.start(duration=10)
    time.sleep(8); p = []
    for k, r in rigs.items():
        ls = r.status().get("lastShutdown") or {}; r.wait()
        code, words = cases[k][2:]
        expect(ls.get("hardware") == code and words in (ls.get("hardwareText") or ""), f"{k}: {ls.get('hardware')} ({ls.get('hardwareText')})", p)
        expect(bool(ls.get("hardwareShort")) == (code == "fatal"), f"{k}: only a serious one goes in the notification ({ls.get('hardwareShort')})", p)
        saved = ((read_rig_json(r, "flight-previous.json") or {}).get("shutdown") or {}).get("hardware")
        expect(saved == code, f"{k}: saved with the recording ({saved})", p)
    return p


def t_flight_hardware_error_logged_late():
    # Windows logs a serious error some seconds into the new boot, sometimes after LoopMedic started
    r = Rig("hw_late"); r.push(bootId="311", shutdownEvents=POWER_CUT, hardwareErrors=[], bootSeconds=110)
    r.write_json("flight.json", flight_doc("310", [45] * 30, [2400] * 30))
    r.start(duration=40); time.sleep(6); early = r.status(); kept = read_rig_json(r, "flight-previous.json") or {}
    r.push(hardwareErrors=[{"id": 18, "at": datetime.now().astimezone().isoformat()}])
    for _ in range(28):      # ~10 s after the first look, later when every test runs at once
        time.sleep(1); st = r.status()
        if st.get("lastShutdown"):
            break
    r.wait(); p = []
    expect(early.get("lastShutdown") is None and (kept.get("shutdown") or {}).get("verdict") == "normal", f"waits, with the verdict already safe on disk ({kept.get('shutdown')})", p)
    expect((st.get("lastShutdown") or {}).get("hardware") == "fatal", f"found on the second look ({st.get('lastShutdown')})", p)
    return p


def t_flight_hardware_real_log():
    # the real reader on this PC's own Windows log: every record there must be one it understands, and the query must run
    d = os.path.join(BASE, "hw_real"); os.makedirs(d)
    src, exe = os.path.join(d, "t.cs"), os.path.join(d, "t.exe")
    with open(src, "w", encoding="utf-8") as f:
        f.write("""using System; using System.Collections.Generic; using LoopMedic;
static class HwReal { static void Main(string[] a) { var all = Recorder.ReadHardwareErrors(DateTime.Now.AddDays(-365)); Console.WriteLine("read " + all.Count);
  foreach (var e in all) { var at = DateTime.Parse((string)e["at"]); var h = Recorder.Hardware(null, Recorder.ReadHardwareErrors(at.AddHours(-1)), at.AddSeconds(-40), at.AddSeconds(-10)); Console.WriteLine(e["id"] + "|" + h[0] + "|" + h[1]); } } }""")
    fw = os.path.join(os.environ["SystemRoot"], "Microsoft.NET", "Framework64", "v4.0.30319"); lhm = os.path.join(REPO, "bin", "lhm")
    c = subprocess.run([os.path.join(fw, "csc.exe"), "/nologo", "/main:HwReal", "/out:" + exe] +
                       ["/r:" + x for x in ("System.dll", "System.Core.dll", "System.Web.Extensions.dll", "System.Security.dll", "System.IO.Compression.dll",
                                            "System.IO.Compression.FileSystem.dll", os.path.join(fw, "netstandard.dll"), os.path.join(lhm, "LibreHardwareMonitorLib.dll"))] +
                       [VERSION_SRC, src], capture_output=True, text=True, timeout=120)
    if c.returncode != 0:
        return ["didn't compile: " + c.stdout.strip()[-400:]]
    out = subprocess.run([exe], capture_output=True, text=True, timeout=60); p = []
    lines = out.stdout.splitlines()
    expect(out.returncode == 0 and lines and lines[0].startswith("read "), f"the query runs ({out.stdout[-300:]}{out.stderr[-300:]})", p)
    for x in lines[1:]:
        i, code, text = x.split("|", 2)
        print("      this PC's own record:", x)
        if int(i) in (1, 16, 18, 20, 22, 24, 26, 29, 40, 42, 44, 46, 48):
            expect(code == "fatal", f"a serious record is called serious ({x})", p)
    return p


def t_sensor_report():
    r = board_rig("sensor_report", [(OPT, 0), (CHIPSET, 0)])
    r.start("--board-look-seconds", 3, duration=26)
    time.sleep(8); asked = datetime.now().astimezone(); r.control("sensor-report.json", "at", asked)
    time.sleep(4); d = read_rig_json(r, "sensor-report.json") or {}; t = d.get("text") or ""
    r.control("sensor-report.json", "at", datetime.now() + timedelta(hours=1))      # dated ahead: ignored
    time.sleep(4); d2 = read_rig_json(r, "sensor-report.json") or {}; st = r.status()
    r.wait(); p = []
    expect(abs((datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", d.get("at", "2000-01-01T00:00:00+00:00"))) - asked).total_seconds()) < 0.005, f"answers that request ({d.get('at')})", p)
    for want in (ASUS, "AMD Ryzen 7 5800X3D", "2400 rpm", "45 \u00b0C", PUMP_ID, "<- watched", "not read: nothing on it is needed", "Windows:      build "):
        expect(want in t, f"has {want!r}", p)
    for private in (os.environ.get("USERNAME"), os.environ.get("COMPUTERNAME")):
        expect(not private or private.lower() not in t.lower(), "no user or PC name", p)
    expect(d2.get("at") == d.get("at"), "a request dated ahead is ignored", p)
    expect(st.get("state") == "ARMED", f"protection unaffected ({st.get('state')})", p)
    return p


def t_flight_loopmedic_poweroff():
    r = Rig("flight_lm"); r.push(bootId="311", shutdownEvents=[{"id": 6008}])
    r.write_json("flight.json", flight_doc("310", [70] * 30, [0] * 30))
    r.write_json("last-poweroff.json", {"at": datetime.now().astimezone().isoformat(), "reason": "pump stopped (0 rpm)", "kind": "pump", "reported": False})
    r.start(duration=8); time.sleep(6); st = r.status(); r.wait(); p = []
    ls = st.get("lastShutdown") or {}
    expect(ls.get("kind") == "loopmedic" and "pump stopped" in (ls.get("reason") or ""), f"LoopMedic's own power-off ({ls})", p)
    return p


def t_flight_trip_saves_at_once():
    smtp = FakeSmtp()
    r = Rig("flight_trip", temp=88); r.push(bootId="310")
    r.write_json("mail.json", mail_json(smtp.port))
    r.start(duration=24)
    time.sleep(7); r.push(pump=0)
    time.sleep(13)
    f = read_rig_json(r, "flight.json") or {}
    r.wait(); p = []
    expect((f.get("trip") or {}).get("kind") == "pump", f"trip saved straight away ({f.get('trip')})", p)
    expect(any(x[1] == 0 for x in f.get("samples") or []), "the stopped pump is in the recording", p)
    expect(any("POWERING OFF" in m and "Readings from the last minute" in m for m in smtp.mails), "power-off email carries the last minute", p)
    return p


def t_flight_disk_problem_never_stops_protection():
    r = Rig("flight_ro", temp=88); r.push(bootId="310")
    os.makedirs(os.path.join(r.root, "flight.json.tmp"), exist_ok=True)     # the temp file can't be created
    r.start(duration=24)
    time.sleep(7); r.push(pump=0)
    r.wait(); log = r.log(); p = []
    expect("WOULD POWER OFF NOW" in log, "the trip still happened", p)
    expect(log.count("Power-off log: couldn't save") == 1, f"logged once, not every save ({log.count('Power-off log: couldn')})", p)
    expect("checkup error" not in log, "no recorder errors", p)
    return p


def t_damaged_records_never_stop_protection():
    """Every record file the watchdog reads at start, damaged in odd ways: it still starts, watches and trips."""
    cases = {
        "same_boot_bad_samples": {"flight.json": json.dumps({"v": 1, "bootId": "310", "samples": [["x", 1, 2, 3], 5], "savedAt": 7})},
        "not_json": {"flight.json": "\x00 not json {", "flight-previous.json": json.dumps({"v": 1, "shutdown": "x", "samples": "y"})},
        "odd_old_recording": {"flight.json": json.dumps({"v": 1, "bootId": "300", "cleanStop": False, "cpuMax": "hot",
                                                         "samples": [["x", 1, 2, 3], [1, "a", "b", None], [2, 2400, 50, 10]]})},
        "bad_checkup": {"checkup-period.json": json.dumps({"start": "2026-11-01T00:00:00", "seconds": [], "warnings": 5,
                                                           "hottest": {"c": "hot"}, "powerOffs": {"a": 1}, "lastSeen": 3, "boot": 9})},
        "bad_history": {"checkups.json": json.dumps({"reports": [{"title": 5, "lines": 3}, "x", {"title": "Checkup (May)", "lines": "no"}]})},
    }
    rigs = []
    for name, files in cases.items():
        r = Rig("damaged_" + name, temp=88); r.push(bootId="310", shutdownEvents=POWER_CUT)
        for fn, text in files.items():
            with open(os.path.join(r.root, fn), "w", encoding="utf-8") as f:
                f.write(text)
        r.start(duration=24)
        rigs.append((name, r))
    time.sleep(7)
    for _, r in rigs:
        r.push(pump=0)
    p = []
    for name, r in rigs:
        r.wait(); log = r.log()
        expect("WOULD POWER OFF NOW" in log, f"{name}: the trip still happened", p)
        expect("checkup error" not in log and "FATAL" not in log, f"{name}: no fatal / recorder errors", p)
        st = r.status()
        expect(st.get("state") in ("TRIPPED", "ARMED", "WATCHING", "DEGRADED"), f"{name}: status written ({st.get('state')})", p)
    return p


def t_not_protecting_time_counts_in_checkup():
    """Broken settings (nothing can be watched): that time counts as "not watching" for the next checkup."""
    r = Rig("not_protecting"); r.push(bootId="310")
    with open(os.path.join(r.root, "config.json"), "w") as f:
        f.write("{ not json")
    ago = (datetime.now() - timedelta(minutes=10)).astimezone().isoformat()
    r.write_json("checkup-period.json", {"start": ago, "seconds": {"on": 100}, "boot": "310", "lastSeen": ago})
    r.start(duration=5)
    code = r.wait(); p = []
    d = read_rig_json(r, "checkup-period.json") or {}
    nw = (d.get("seconds") or {}).get("notWatching", 0)
    expect(code == 4, f"exit {code}, want 4", p)
    expect(590 <= nw <= 700, f"~10 min counted as not watching ({nw})", p)
    return p


def t_damaged_health_never_stops_protection():
    """Early warning on, health.json damaged: the watchdog starts and still trips."""
    r = Rig("health_damaged", temp=88, EarlyWarning=True)
    with open(os.path.join(r.root, "health.json"), "w", encoding="utf-8") as f:
        f.write(json.dumps({"warnedDrop": "x", "normal": [1], "warning": 5, "learnFrom": 7}))
    with open(os.path.join(r.root, "health-samples.jsonl"), "w", encoding="utf-8") as f:
        f.write('{"at": "2026-11-01T00:00:00", "bands": {"all": ["a", 1, 2]}}\n[1,2]\n')
    r.start(duration=24)
    time.sleep(7); r.push(pump=0)
    r.wait(); log = r.log(); p = []
    expect("WOULD POWER OFF NOW" in log, "the trip still happened", p)
    expect("FATAL" not in log and "Early warning error" not in log, "no fatal / early-warning errors", p)
    return p


def t_timing_limits_enforced():
    """A hand-edited config can't make a trip wait forever: the slow end is limited, a quick trip is untouched."""
    r = Rig("timing_limits", CpuHotSeconds=999999, ShutdownDelaySeconds=100000, PumpStoppedRpm=-50, PumpFailSeconds=1)
    r.start(duration=6)
    r.wait(); log = r.log(); p = []
    expect("CpuHotSeconds = 999999 is outside the safe range - using 300" in log, "CPU hot time limited to 300 s", p)
    expect("ShutdownDelaySeconds = 100000 is outside the safe range - using 120" in log, "countdown limited to 120 s", p)
    expect("PumpStoppedRpm = -50 is outside the safe range - using 0" in log, "stopped line can't go below 0", p)
    expect("PumpFailSeconds =" not in log, "a quicker pump trip is left alone", p)
    return p


def t_not_protecting_email_once_then_back():
    """Can't protect (broken settings): one NOT PROTECTING email per boot and one log line an hour,
    then "Protecting again" once it's fixed."""
    smtp = FakeSmtp()
    r = Rig("np_mail"); r.push(bootId="310")
    r.write_json("mail.json", mail_json(smtp.port))
    with open(os.path.join(r.root, "config.json"), encoding="utf-8") as f:
        good = f.read()
    with open(os.path.join(r.root, "config.json"), "w") as f:
        f.write("{ not json")
    r.start(duration=5); r.wait()
    r.start(duration=5); r.wait()            # the supervisor's retry: same problem, same boot
    log = r.log()
    with open(os.path.join(r.root, "config.json"), "w") as f:
        f.write(good)
    r.start("--np-clear-seconds", 3, duration=10); r.wait()
    time.sleep(1)
    subs = smtp.subjects(); p = []
    expect(sum("NOT PROTECTING" in s for s in subs) == 1, f"one NOT PROTECTING email ({subs})", p)
    expect(any("Protecting again" in s for s in subs), f"protecting-again email ({subs})", p)
    expect(log.count("ERROR: config.json can't be read") == 1, f"logged once, not every retry ({log.count('ERROR: config.json')})", p)
    expect(not os.path.exists(os.path.join(r.root, "not-protecting-mail.json")), "marker cleared", p)
    return p


def status_age(r):
    try:
        return (datetime.now().astimezone() - datetime.fromisoformat(r.status()["at"])).total_seconds()
    except Exception:  # noqa: BLE001
        return 999


def t_sensor_update_failure_still_reports():
    """Every sensor update throws: status.json keeps being written (DEGRADED, not a stale file and a restart
    loop), NOT PROTECTING is emailed, and "Protecting again" once the sensors are back."""
    smtp = FakeSmtp()
    r = Rig("update_throws"); r.push(bootId="420")
    r.write_json("mail.json", mail_json(smtp.port))
    r.start("--np-clear-seconds", 6, duration=62)
    time.sleep(6); r.push(updateThrows=True)
    time.sleep(40); st = r.status(); age = status_age(r)
    r.push(updateThrows=False)
    r.wait(); time.sleep(1)
    log = r.log(); subs = smtp.subjects(); p = []
    expect(st["state"] == "DEGRADED", f"DEGRADED while reads fail: {st['state']}", p)
    expect(age < 8, f"status.json still being written ({age:.0f} s old)", p)
    expect("Sensor update failed" in log, "failure logged", p)
    expect(log.count("Sensor update failed") <= 2, f"logged once, not every check ({log.count('Sensor update failed')})", p)
    expect(sum("NOT PROTECTING" in s for s in subs) == 1, f"one NOT PROTECTING email ({subs})", p)
    expect(any("Protecting again" in s for s in subs), f"protecting-again email after the reads came back ({subs})", p)
    return p


def t_restart_loop_not_protecting():
    """The watchdog keeps crashing: after 5 restarts in an hour the supervisor emails NOT PROTECTING."""
    smtp = FakeSmtp()
    r = Rig("restart_loop"); r.push(bootId="421")
    r.write_json("mail.json", mail_json(smtp.port))
    r.start("--crash-after", 3, duration=0, supervise=True)
    time.sleep(45)
    r.proc.kill()
    time.sleep(2)
    log = r.log(); subs = smtp.subjects(); p = []
    expect("5 restarts in an hour" in log, "restart loop noticed", p)
    expect(sum("NOT PROTECTING" in s for s in subs) == 1, f"one NOT PROTECTING email ({subs})", p)
    expect(not any("Protecting again" in s for s in subs), f"no 'Protecting again' while it keeps crashing ({subs})", p)
    return p


def t_checkup_monthly_report_and_email():
    smtp = FakeSmtp()
    start = (datetime.now() - timedelta(days=31)).astimezone().isoformat()
    good = Rig("checkup_good"); good.push(bootId="310")
    m = mail_json(smtp.port); m["MonthlyCheckup"] = True
    good.write_json("mail.json", m)
    good.write_json("checkup-period.json", {"start": start, "seconds": {"on": 86400 * 20}, "boot": "310", "lastSeen": datetime.now().astimezone().isoformat()})
    bad = Rig("checkup_bad"); bad.push(bootId="310")
    bad.write_json("checkup-period.json", {"start": start, "seconds": {"on": 86400 * 20, "notWatching": 7200},
                                           "powerOffs": [{"at": start, "reason": "pump stopped (0 rpm)"}]})
    early = Rig("checkup_early"); early.push(bootId="310")
    early.write_json("checkup-period.json", {"start": (datetime.now() - timedelta(days=3)).astimezone().isoformat()})
    for r in (good, bad, early):
        r.start("--selftest-min-uptime", 4, duration=16)
    time.sleep(13); sg = good.status(); sb = bad.status()
    for r in (good, bad, early):
        r.wait()
    time.sleep(3); p = []
    cg, cb = sg.get("checkup") or {}, sb.get("checkup") or {}
    expect(cg.get("good") is True and len(cg.get("lines") or []) == 6, f"good month: 6 lines, all good ({cg})", p)
    month = f"Checkup ({datetime.now() - timedelta(days=15.5):%B})"   # named for the month it covers, not the day made
    expect(cg.get("title") == month, f"title = {month} ({cg.get('title')})", p)
    expect(cb.get("good") is False and any("by LoopMedic" in x for x in cb.get("lines") or []), f"bad month: needs a look ({cb.get('lines')})", p)
    expect(any("Monthly checkup: all good" in x for x in smtp.subjects()), f"opt-in email sent ({smtp.subjects()})", p)
    expect("Monthly checkup" not in early.log(), "no report before 20 days", p)
    np = read_rig_json(good, "checkup-period.json") or {}
    expect(iso_age(np.get("start")) < 120, "a new period started", p)
    return p


def t_checkup_counts_time_not_running():
    r = Rig("checkup_gap"); r.push(bootId="310")
    seen = (datetime.now() - timedelta(minutes=30)).astimezone().isoformat()
    r.write_json("checkup-period.json", {"start": seen, "boot": "310", "lastSeen": seen})
    r.start(duration=8); r.wait(); p = []
    ck = read_rig_json(r, "checkup-period.json") or {}
    nr = (ck.get("seconds") or {}).get("notRunning") or 0
    expect(1700 < nr < 1900, f"30 min the watchdog wasn't running on this boot is counted ({nr:.0f} s)", p)
    return p

def t_flight_stale_or_asleep_is_not_enough_data():
    stale = Rig("flight_stale"); stale.push(bootId="311", shutdownEvents=[{"id": 41}, {"id": 6008, "lastAlive": datetime.now().astimezone().isoformat()}])
    asleep = Rig("flight_asleep"); asleep.push(bootId="311", shutdownEvents=[{"id": 41, "SleepInProgress": 4}])
    for r in (stale, asleep):
        r.write_json("flight.json", flight_doc("310", [88] * 30, [0] * 30))     # would be "heat" if the readings reached the end
        r.start(duration=8)
    time.sleep(6); p = []
    for r, what in ((stale, "min before the PC stopped"), (asleep, "while asleep")):
        ls = r.status().get("lastShutdown") or {}
        r.wait()
        expect(ls.get("verdict") == "nodata" and what in (ls.get("verdictText") or ""), f"{r.name}: {ls.get('verdict')} ({ls.get('verdictText')})", p)
    return p

def t_checkup_first_run_counts_no_gap():
    r = Rig("checkup_fresh"); r.push(bootId="310")          # first run after the update: no period file yet
    r.start(duration=8); r.wait(); p = []
    ck = read_rig_json(r, "checkup-period.json") or {}
    nr = (ck.get("seconds") or {}).get("notRunning")
    expect(nr == 0, f"the PC's uptime before the update isn't counted as 'not running' ({nr})", p)
    return p


def t_telemetry_and_diagnostics():
    r = Rig("telemetry_diag")
    extra_sensors = [
        {"id": "/lpc/nct6797d/0/voltage/0", "name": "CPU VCore", "type": "Voltage", "hw": "SuperIO", "value": 1.24},
        {"id": "/lpc/nct6797d/0/voltage/1", "name": "+12V", "type": "Voltage", "hw": "SuperIO", "value": 12.096},
        {"id": "/lpc/nct6797d/0/voltage/2", "name": "+5V", "type": "Voltage", "hw": "SuperIO", "value": 5.04},
        {"id": "/lpc/nct6797d/0/voltage/3", "name": "+3.3V", "type": "Voltage", "hw": "SuperIO", "value": 3.312},
    ]
    fake_disks = [{"driveNumber": 0, "model": "Test NVMe SSD", "status": "Good", "lifePct": 98, "tempC": 37, "powerOnHours": 420}]
    r.push(bootId="401", extra=extra_sensors, disks=fake_disks)
    r.start(duration=14); r.wait(); p = []
    fl = read_rig_json(r, "flight.json") or {}
    cols = fl.get("metricsCols") or []
    metrics = fl.get("metrics") or []
    msum = fl.get("metricsSummary") or {}
    expect(cols == ["t", "vcore", "v12", "v5", "v33", "ramPct"], f"flight.json metricsCols: {cols}", p)
    expect(len(metrics) >= 3 and len(metrics[0]) == 6 and metrics[0][1] == 1.24 and metrics[0][2] == 12.096, f"flight.json metrics: {metrics[:2]}", p)
    expect(msum.get("v12Min") == 12.096 and msum.get("v12Max") == 12.096, f"metricsSummary: {msum}", p)
    diag = read_rig_json(r, "diagnostics.json") or {}
    expect(diag.get("version") == "2.5.6", f"diagnostics version: {diag.get('version')}", p)
    expect(((diag.get("memory") or {}).get("totalMb") or 0) > 0, f"diagnostics memory: {diag.get('memory')}", p)
    expect(((diag.get("voltages") or {}).get("current") or {}).get("vcore") == 1.24, f"diagnostics voltages: {diag.get('voltages')}", p)
    disks = diag.get("disks") or []
    expect(len(disks) == 1 and disks[0].get("model") == "Test NVMe SSD" and disks[0].get("lifePct") == 98, f"diagnostics disks: {disks}", p)
    return p


def t_diagnostics_failure_is_logged_once():
    """diagnostics.json can't be written: said once in the log, and protection carries on (up to 2.5.5 it was silent)."""
    r = Rig("diag_blocked", temp=60)
    os.makedirs(os.path.join(r.root, "diagnostics.json"))      # a folder where the file should go
    r.start(duration=22)
    time.sleep(12); r.push(pump=0)
    r.wait(); log = r.log(); p = []
    expect(log.count("couldn't save diagnostics.json") == 1, f"logged once ({log.count('diagnostics.json')})", p)
    expect("stopped" in log and "Loop error" not in log, "the pump is still being watched", p)
    return p


def run_setup_functions(script):
    """Runs a line of PowerShell with only the functions of Setup-LoopMedic.ps1 loaded."""
    setup_ps = os.path.join(REPO, "package", "Setup-LoopMedic.ps1")
    load = ("$a = [Management.Automation.Language.Parser]::ParseFile('" + setup_ps.replace("'", "''") + "', [ref]$null, [ref]$null); "
            "foreach ($f in $a.FindAll({ param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] }, $false)) { . ([scriptblock]::Create($f.Extent.Text)) }; "
            "$lim = Get-Content '" + os.path.join(REPO, "cpu-limits.json").replace("'", "''") + "' -Raw | ConvertFrom-Json; ")
    out = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", load + script], capture_output=True, text=True, timeout=60)
    return (out.stdout + out.stderr).split()


def t_setup_kept_settings():
    """"Keep these settings": a chip that runs at its limit gets its longer hold time back; nothing else is lost."""
    p = []
    got = run_setup_functions(
        "function K($c, $m, $h) { Get-KeptHotSeconds ([pscustomobject]@{ CpuMaxTempC = $m; CpuHotSeconds = $h }) $lim $c }; "
        "K 'AMD Ryzen 7 9700X' 95 30; K 'AMD Ryzen 7 9700X' 85 30; K 'AMD Ryzen 7 9700X' 95 90; K 'AMD Ryzen 7 7800X3D' 84 30; K 'Some CPU' 95 45; "
        "$n = [pscustomobject]@{ PumpMinRpm = 500; PumpFailSeconds = 10; New = 1 }; "
        "Copy-KeptSettings $n ([pscustomobject]@{ PumpMinRpm = 640; PumpFailSeconds = 8; Gone = 2 }); '{0}/{1}/{2}/{3}' -f $n.PumpMinRpm, $n.PumpFailSeconds, $n.New, $n.Gone")
    expect(got == ["60", "30", "90", "30", "45", "640/8/1/"], f"kept hold times and settings ({got})", p)
    return p


# ---------------------------------------------------------------- runner
def main():
    if not os.path.exists(EXE):
        sys.exit(f"{EXE} not found - run build.ps1 first")
    tests = [v for k, v in sorted(globals().items()) if k.startswith("t_")]
    if len(sys.argv) > 1:
        tests = [t for t in tests if any(w in t.__name__ for w in sys.argv[1:])]
    results = {}

    def run(t):
        try:
            results[t.__name__] = t()
        except Exception as e:  # noqa: BLE001
            results[t.__name__] = [f"EXCEPTION {e!r}"]

    threads = [threading.Thread(target=run, args=(t,)) for t in tests]
    for th in threads:
        th.start()
        time.sleep(0.05)      # over 100 programs starting in the same instant hold each other up
    for th in threads:
        th.join()
    failed = 0
    for name in sorted(results):
        probs = results[name]
        print(("PASS  " if not probs else "FAIL  ") + name[2:])
        for x in probs:
            print("        - " + x)
        failed += bool(probs)
    print(f"\n{len(results) - failed}/{len(results)} passed   (run folders: {BASE})")
    # stop any supervisor/worker/helper still running from these folders
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    "Get-CimInstance Win32_Process -Filter \"Name='LoopMedic.exe'\" | Where-Object { $_.CommandLine -like '*" + BASE + "*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"],
                   capture_output=True)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
