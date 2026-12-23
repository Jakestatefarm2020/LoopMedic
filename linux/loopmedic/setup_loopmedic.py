#!/usr/bin/env python3
"""
LoopMedic for Linux - guided setup. by Jake, (c) 2026
Start it with ./install.sh (as your normal user; it asks for sudo when needed).

Steps: tray dependency -> motherboard sensors (adds the nct6683 'force=1'
setting if the fans are hidden) -> pick the pump (live view) -> CPU limit ->
safe dry-run test -> install the service + tray.

  setup_loopmedic.py            guided setup + install
  setup_loopmedic.py --watch    live fan speeds only (find your pump)
  setup_loopmedic.py --uninstall
"""
import argparse
import getpass
import grp
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import loopmedic as pg  # noqa: E402

OPT = "/opt/loopmedic"
ETC_CFG = "/etc/loopmedic/config.json"
ETC_MAIL = "/etc/loopmedic/mail.json"
MAIL_TEMPLATE = """{
  "_read_me": "LoopMedic alerts (optional): email, ntfy phone notifications and Discord. Fill in the ones you want, set Enabled / NtfyEnabled / DiscordEnabled to true and save (sudo nano /etc/loopmedic/mail.json). LoopMedic picks up the change within seconds - no restart. Type the password, topic or webhook as plain text: LoopMedic obfuscates it as soon as it sees it (the key is root-only, so root can still recover it: use an app password). Then use the tray menu > Send a test email.",
  "_security": "starttls = port 587 (most providers). none = port 25 (a local relay with no encryption). Port 465 (SSL) is not supported.",
  "_tip": "Gmail, Outlook and most big providers need an app password here, not your normal password. To = one address, or several separated by commas.",
  "Enabled": false,
  "Server": "smtp.example.com",
  "Port": 587,
  "Security": "starttls",
  "Username": "",
  "Password": "",
  "From": "",
  "To": "",
  "_monthly": "MonthlyCheckup true = also a short report once a month (the subject says all good or needs a look).",
  "MonthlyCheckup": false,
  "_ntfy": "Free phone notifications: install the ntfy app and subscribe to the topic you write here. Anyone who knows the topic can read it, so make it long and random.",
  "NtfyEnabled": false,
  "NtfyServer": "https://ntfy.sh",
  "NtfyTopic": "",
  "_discord": "Discord: Server settings > Integrations > Webhooks > New webhook > Copy webhook URL.",
  "DiscordEnabled": false,
  "DiscordWebhook": ""
}
"""
CONTROL = "/var/lib/loopmedic/control"
UNIT = "/etc/systemd/system/loopmedic.service"
MODPROBE_CONF = "/etc/modprobe.d/loopmedic-nct6683.conf"
MODLOAD_CONF = "/etc/modules-load.d/loopmedic.conf"
HOME = os.path.expanduser("~")
AUTOSTART = os.path.join(HOME, ".config", "autostart", "loopmedic-tray.desktop")
APPENTRY = os.path.join(HOME, ".local", "share", "applications", "loopmedic-tray.desktop")

C = {"cyan": "\033[96m", "green": "\033[92m", "yellow": "\033[93m", "red": "\033[91m", "dim": "\033[90m", "bold": "\033[1m", "x": "\033[0m"}


def say(text="", color=None):
    print(f"{C[color]}{text}{C['x']}" if color else text, flush=True)


def step(t):
    say()
    say(f"=== {t} ===", "cyan")


def yes_no(q):
    while True:
        a = input(f"{q} [y/n] ").strip().lower()
        if a in ("y", "yes"):
            return True
        if a in ("n", "no"):
            return False


def sudo(args, input_text=None, check=True, quiet=False):
    # already root (the tray's update runs this through pkexec): run directly
    # quiet: hide the command's own error text (stopping a timer that isn't there prints a harmless "not loaded")
    r = subprocess.run(args if os.geteuid() == 0 else ["sudo"] + args, input=input_text, text=True,
                       stderr=subprocess.DEVNULL if quiet else None)
    if check and r.returncode != 0:
        raise RuntimeError(f"'sudo {' '.join(args)}' failed (code {r.returncode})")
    return r.returncode


def sudo_write(path, text, mode="644"):
    sudo(["install", "-d", "-m", "755", os.path.dirname(path)])
    tmp = tempfile.NamedTemporaryFile("w", delete=False, suffix=".loopmedic")
    tmp.write(text)
    tmp.close()
    try:
        sudo(["install", "-m", mode, tmp.name, path])
    finally:
        os.unlink(tmp.name)


def board_fans():
    return pg.fan_sensors(pg.scan_sensors())


def module_loaded(name):
    return os.path.isdir(f"/sys/module/{name}")


# ------------------------------------------------------------------ live view
def watch(seconds=None):
    fans = board_fans()
    if not fans:
        say("No motherboard fan sensors found yet.", "yellow")
        return
    say("Live fan speeds - change your pump/fan speed now and watch which line moves.", "bold")
    say("Press Ctrl+C to stop." if seconds is None else f"(watching for {seconds} s, Ctrl+C to stop early)", "dim")
    first = {f.id: f.read() for f in fans}
    end = None if seconds is None else time.time() + seconds
    try:
        drawn = False
        while end is None or time.time() < end:
            if drawn:
                sys.stdout.write(f"\033[{len(fans)}F")
            for i, f in enumerate(fans, 1):
                v = f.read()
                d = (v or 0) - (first[f.id] or 0)
                mark = f"   {'+' if d > 0 else ''}{d:,.0f} since start" if abs(d) >= 80 else ""
                sys.stdout.write(f"\033[2K  {i:>2}. {f.label:<22} {v if v is not None else 0:>7,.0f} rpm{mark}\n")
            sys.stdout.flush()
            drawn = True
            time.sleep(1)
    except KeyboardInterrupt:
        print()


# ------------------------------------------------------------------ steps
def ensure_tray_deps():
    try:
        import PySide6  # noqa: F401
        say("PySide6 is installed (needed for the tray icon only).", "green")
        return True
    except ImportError:
        pass
    say("The tray icon needs PySide6 (Qt for Python). The protection itself works without it.")
    if shutil.which("pacman"):
        if yes_no("Install it now with: sudo pacman -S --needed pyside6 ?"):
            if sudo(["pacman", "-S", "--needed", "--noconfirm", "pyside6"], check=False) == 0:
                say("PySide6 installed.", "green")
                return True
            say("pacman couldn't install it - the tray will be skipped (run install.sh again later).", "yellow")
    else:
        say("Install your distro's PySide6 package (e.g. python3-pyside6), then run install.sh again.", "yellow")
    return False


def ensure_sensors():
    """Returns the board fans; tries the MSI/Nuvoton 'force=1' fix if none show up."""
    fans = board_fans()
    if fans:
        say(f"Found {len(fans)} fan sensor(s) on the motherboard.", "green")
        return fans
    say("No motherboard fan sensors are visible yet.", "yellow")
    say("Newer MSI boards (and some ASRock/others) use a Nuvoton NCT6687 chip. Linux's nct6683")
    say("driver reads it, but only switches itself on for Intel-made boards unless told 'force=1'.")
    say("LoopMedic only READS from it (it never changes a fan speed).")
    if yes_no("Try enabling it (sudo modprobe nct6683 force=1)?"):
        if module_loaded("nct6683"):
            sudo(["modprobe", "-r", "nct6683"], check=False)
        sudo(["modprobe", "nct6683", "force=1"], check=False)
        time.sleep(2)
        fans = board_fans()
        if fans:
            say(f"That worked: {len(fans)} fan sensor(s). Making it permanent...", "green")
            sudo_write(MODPROBE_CONF, "# added by LoopMedic setup - lets nct6683 read MSI/Nuvoton fan sensors (read-only use)\noptions nct6683 force=1\n")
            sudo_write(MODLOAD_CONF, "# added by LoopMedic setup\nnct6683\n")
            return fans
        sudo(["modprobe", "-r", "nct6683"], check=False)
        say("Still no fans with nct6683 - undid it.", "yellow")
    say("Other things to try later: 'sudo sensors-detect' (lm_sensors package), or for Gigabyte")
    say("boards the it87 driver from the AUR (it87-dkms-git). Then run install.sh again.")
    return []


LIMITS = os.path.join(HERE, "cpu-limits.json")


def chip_table():
    try:
        with open(LIMITS, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"fallbackTripC": 95, "chips": []}


def describe_chip(e):
    tj = float(e.get("tjmax", 95))
    if e.get("runsAtLimit"):
        hs = float(e.get("hotSeconds") or 30)
        return (tj, hs,
                f"{e['family']}: the maker's maximum is {tj:g} C, and these CPUs are designed to run right at it under heavy load. "
                f"That's why LoopMedic waits {hs:g} seconds.")
    return (tj - 5, 30.0, f"{e['family']}: the maker's maximum is {tj:g} C. Normal heavy use stays below {tj - 5:g} C, so staying there means cooling has failed.")


def suggest_limit(cpu):
    """(trip C, hot seconds, explanation) from cpu-limits.json - the same table the service uses."""
    fallback, table = pg.load_cpu_limits(LIMITS)
    for rx, e in table:
        if cpu and rx.search(cpu):
            return describe_chip(e)
    return (fallback, 30.0, f"This CPU isn't in LoopMedic's list, so {fallback:g} C is the safe default. "
                            "If you know your CPU's family, pick it from the list.")


def kept_hot_seconds(old, cpu):
    """How long the CPU may sit at a kept limit. The setup window before 2.5.6 always saved 30 s, also for a chip that is
    designed to run at its limit and needs longer (hotSeconds), so a kept limit at that chip's maximum gets the longer time."""
    hot = float(old.get("CpuHotSeconds") or 30)
    trip, chip_hot, _ = suggest_limit(cpu)
    return max(hot, chip_hot) if float(old.get("CpuMaxTempC") or 0) >= trip else hot


def saved_settings(fans, cpu, temp):
    """(settings, their pump sensor, note) of an earlier install. Settings are None if they no longer fit this PC;
    the note then says why ('' = nothing installed)."""
    path = ETC_CFG if os.path.exists(ETC_CFG) else OLD_NAME_CFG
    if not os.path.exists(path):
        return None, None, ""
    try:
        with open(path, encoding="utf-8") as f:
            old = json.load(f)
        air = str(old.get("CoolerType") or "") == "air"
        pump = next((f for f in fans if f.id == old.get("PumpSensorId")), None) if old.get("PumpSensorId") else None
        if old.get("CpuName") and old.get("CpuName") != cpu:
            return None, None, "LoopMedic is already installed, but your CPU has changed. Please choose the settings again."
        if old.get("PumpSensorId") and not (pump and (pump.read() or 0) >= (160 if air else 500)):
            return None, None, (f"LoopMedic is already installed, but your saved {'CPU fan' if air else 'pump'} is missing or not spinning. "
                                "Please choose the settings again.")
        if pump or (temp and float(old.get("CpuMaxTempC") or 0) > 0):
            return old, pump, ""
    except (OSError, ValueError, AttributeError, TypeError):
        pass
    return None, None, ""


def saved_mail():
    """mail.json of an earlier install, or None. It's root-only, so sudo asks for the password in the terminal."""
    if not os.path.exists(ETC_MAIL):
        return None
    try:
        r = subprocess.run(["sudo", "cat", ETC_MAIL], stdout=subprocess.PIPE, text=True)
        d = json.loads(r.stdout) if r.returncode == 0 else None
        return d if isinstance(d, dict) else None
    except (ValueError, OSError):
        return None


def protection_state(seconds=30):
    """After an install: ("ok" | "degraded" | "silent", why) from the service's own status file."""
    end = time.time() + seconds
    state, why = "", ""
    while time.time() < end:
        try:
            with open(STATUS, encoding="utf-8") as f:
                d = json.load(f)
            state, why = str(d.get("state") or ""), " ".join(str(x) for x in d.get("degraded") or [])
        except (OSError, ValueError):
            pass
        if state and state != "STARTING":
            break
        time.sleep(0.5)
    return ("degraded", why) if state == "DEGRADED" else ("ok", "") if state else ("silent", "")


def choose_limit(cpu):
    trip, hot_s, why = suggest_limit(cpu)
    say(f"Suggested: power off if the CPU stays at {trip:g} C or more for {hot_s:g} s.", "bold")
    say(why)
    say("The temperature check can't be turned off - it's the backup if the pump reading ever fails.", "dim")
    while True:
        ans = input(f"Press Enter for {trip:g}, type your own limit (60-105), or L for a list: ").strip().lower()
        if not ans:
            return trip, hot_s
        m = re.fullmatch(r"(\d{2,3})\s*c?", ans)     # 80, 80c and 80 c all mean 80
        if m and 60 <= int(m.group(1)) <= 105:
            return float(m.group(1)), hot_s
        if ans == "l":
            chips = chip_table().get("chips", [])
            for i, e in enumerate(chips, 1):
                t, hs, _ = describe_chip(e)
                say(f"  {i:>2}. {e['family']:<28} max {e['tjmax']:>3} C  -> trip {t:g} C for {hs:g} s")
            pick = input("Number (press Enter to go back): ").strip()
            if pick.isdigit() and 1 <= int(pick) <= len(chips):
                t, hs, why = describe_chip(chips[int(pick) - 1])
                say(why)
                return t, hs


def likely_pump(fans):
    """Best guess at the pump header: a 'pump' label, else the only header spinning at pump speeds."""
    readings = [(f, f.read() or 0) for f in fans]
    named = [f for f, v in readings if re.search(r"pump|aio", f.label, re.I) and v >= 500]
    if len(named) == 1:
        return named[0]
    in_range = [f for f, v in readings if 1500 <= v <= 4500]
    return in_range[0] if len(in_range) == 1 else None


def live_answer(fans, guess, what, prompt):
    """Shows the fan list and asks the question; while it waits, the speeds update every second
    (change the pump speed in your cooler app and watch the number move). Plain list if it can't redraw."""
    def line(i, f):
        hint = f"   {C['green']}<- looks like the {what}{C['x']}" if f is guess else ""
        return f"  {i:>2}. {f.label:<22} {f.read() or 0:>7,.0f} rpm{hint}"
    say("Fan speeds on your motherboard (live):")
    for i, f in enumerate(fans, 1):
        say(line(i, f))
    say(f"   0. My {what} is not on a motherboard header (temperature-only protection)")
    sys.stdout.write(prompt)
    sys.stdout.flush()
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return sys.stdin.readline()
    import select
    up = len(fans) + 1
    while True:
        ready, _, _ = select.select([sys.stdin], [], [], 1.0)
        if ready:
            return sys.stdin.readline()
        # save the cursor (on the answer line, after anything typed so far), redraw the speeds above it, restore
        out = ["\0337", f"\033[{up}A\r"]
        for i, f in enumerate(fans, 1):
            out.append(f"\033[2K{line(i, f)}\n")
        out.append("\0338")
        sys.stdout.write("".join(out))
        sys.stdout.flush()


def pick_pump(fans, air=False):
    if not fans:
        return None
    what = "CPU fan" if air else "pump"
    fans = sorted(fans, key=lambda f: -(f.read() or 0))    # fastest on top (the order stays put while you look)
    if air:
        named = [f for f in fans if re.search(r"cpu", f.label, re.I) and (f.read() or 0) > 150]
        guess = named[0] if len(named) == 1 else None
    else:
        guess = likely_pump(fans)
    if not air and not any(1000 <= (f.read() or 0) <= 5000 for f in fans):
        say("None of the motherboard headers is spinning at pump speeds (1,000-5,000 rpm).", "yellow")
        say("Some AIO coolers only report the pump speed over USB to their own app, with no speed wire")
        say("to the motherboard. If yours is one of them, choose 0: LoopMedic then protects with the CPU")
        say("temperature only (still a real safety net, just a slower one).")
    while True:
        default = str(fans.index(guess) + 1) if guess else ""
        a = live_answer(fans, guess, what, f"Which number is your {what}?{' (press Enter for ' + default + ')' if default else ''} ").strip().lower()
        if not a and default:
            a = default
        if not a.isdigit() or int(a) > len(fans):
            continue
        n = int(a)
        if n == 0:
            return None
        cand = fans[n - 1]
        v = cand.read() or 0
        if air:
            if v <= 150:
                # A fan that stops at idle (zero-RPM / fan-stop mode) would look like a dead fan and trip.
                say('That fan reads 0 rpm right now. If it is your CPU fan, its "zero RPM" / "fan stop" mode is', "yellow")
                say("probably on, so it stops when the PC is idle - LoopMedic would see that as a dead fan.", "yellow")
                say("Turn fan stop off for the CPU fan in the BIOS, then run ./install.sh again,", "yellow")
                say("or pick another number (0 = temperature only).", "yellow")
                continue
            if v < 300:
                say("Note: that fan is running very slowly. Make sure it never stops completely at idle.", "yellow")
            return cand
        if v < 500:
            say("That sensor reads under 500 rpm right now. Pick the one your pump is on.", "yellow")
            continue
        if v < 1000:
            say("Note: that is slow for a pump. Double-check it is not a case fan.", "yellow")
        return cand


def dry_run_test(cfg_path, has_pump, what="pump", stop=None, lines=None):
    """True if LoopMedic reacted. stop = an Event that ends the test early; lines = a list that gets its output (setup window)."""
    guard = os.path.join(HERE, "loopmedic.py")
    with tempfile.TemporaryDirectory(prefix="loopmedic-test-") as tmp:
        ctl = os.path.join(tmp, "control")
        os.makedirs(ctl)
        logf = os.path.join(tmp, "test.log")
        base = [sys.executable, guard, "--config", cfg_path, "--cpu-limits", LIMITS, "--state-dir", tmp, "--data-dir", tmp,
                "--control-dir", ctl, "--log", logf]
        if not has_pump:
            r = subprocess.run(base + ["--once"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            for line in r.stdout.splitlines():
                say("  " + re.sub(r"^<[0-7]>", "", line), "dim")
            if lines is not None:
                lines.extend(re.sub(r"^<[0-7]>", "", x) for x in r.stdout.splitlines())
            return r.returncode == 0
        say(f"Pretending the {what} spins, then stops (nothing will power off). About 70 seconds...")
        p = subprocess.Popen(base + ["--dry-run", "--simulate-pump", "0", "--simulate-healthy", "22", "--duration", "70"],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        if stop is not None:
            def watch_stop():
                while p.poll() is None:
                    if stop.wait(0.2):
                        p.kill()
                        return
            threading.Thread(target=watch_stop, daemon=True).start()
        for line in p.stdout:
            line = re.sub(r"^<[0-7]>", "", line.rstrip())
            say("  " + line, "dim")
            if lines is not None:
                lines.append(line)
        p.wait()
        text = open(logf, encoding="utf-8").read() if os.path.exists(logf) else ""
        return "DRY RUN - trip" in text and "WOULD POWER OFF NOW" in text


def unit_text():
    return f"""[Unit]
Description=LoopMedic - powers off if the AIO pump stops or the CPU overheats (by Jake)
After=systemd-modules-load.service

StartLimitIntervalSec=0

[Service]
# notify + WatchdogSec: systemd restarts the service if it stops checking in for 30 s (hung),
# and Restart=always brings it back 1 s after any exit.
Type=notify
NotifyAccess=main
WatchdogSec=30
ExecStart=/usr/bin/python3 {OPT}/loopmedic.py
Restart=always
RestartSec=1
# journal lines tagged "loopmedic"; a <N> prefix on a line sets its priority (journalctl -t loopmedic -p warning)
SyslogIdentifier=loopmedic
SyslogLevelPrefix=yes
RuntimeDirectory=loopmedic
RuntimeDirectoryMode=0755
LogsDirectory=loopmedic
LogsDirectoryMode=0755
Nice=-5
ProtectHome=yes
PrivateTmp=yes

[Install]
WantedBy=multi-user.target
"""


def desktop_text():
    return f"""[Desktop Entry]
Type=Application
Name=LoopMedic
Comment=AIO pump / CPU temperature guard (tray icon) - by Jake
Exec=/usr/bin/python3 {OPT}/loopmedic_tray.py
Icon=security-high
Terminal=false
Categories=System;Monitor;
X-KDE-autostart-after=panel
"""


def start_tray():
    subprocess.Popen(["/usr/bin/python3", f"{OPT}/loopmedic_tray.py"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)


def stop_tray():
    # only our own tray process, matched by its exact script path
    subprocess.run(["pkill", "-u", getpass.getuser(), "-f", f"{OPT}/loopmedic_tray.py"], stderr=subprocess.DEVNULL)


OLD_NAME_CFG = "/etc/pumpguard/config.json"   # LoopMedic was called PumpGuard up to v2.2


def remove_pumpguard(keep_records=True):
    """Remove an install made under the old name, so two watchdogs never run side by side."""
    if not (os.path.exists("/etc/systemd/system/pumpguard.service") or os.path.isdir("/opt/pumpguard")):
        return
    subprocess.run(["pkill", "-u", getpass.getuser(), "-f", "/opt/pumpguard/pumpguard_tray.py"], stderr=subprocess.DEVNULL)
    sudo(["systemctl", "disable", "--now", "pumpguard.service"], check=False)
    sudo(["systemctl", "stop", "pumpguard-poweroff.timer", "pumpguard-poweroff.service"], check=False, quiet=True)
    sudo(["rm", "-f", "/etc/systemd/system/pumpguard.service"], check=False)
    sudo(["systemctl", "daemon-reload"], check=False)
    if keep_records:
        sudo(["install", "-d", "-m", "755", "/var/lib/loopmedic", "/var/log/loopmedic"], check=False)
        for f in ("selftest.json", "last-poweroff.json"):
            if os.path.exists(f"/var/lib/pumpguard/{f}") and not os.path.exists(f"/var/lib/loopmedic/{f}"):
                sudo(["cp", f"/var/lib/pumpguard/{f}", "/var/lib/loopmedic/"], check=False)
        if os.path.exists("/var/log/pumpguard/pumpguard.log"):
            sudo(["cp", "/var/log/pumpguard/pumpguard.log", "/var/log/loopmedic/pumpguard-before-rename.log"], check=False)
    # the sensor setting keeps working; just give it the new name
    if os.path.exists("/etc/modprobe.d/pumpguard-nct6683.conf") and not os.path.exists(MODPROBE_CONF):
        sudo(["mv", "/etc/modprobe.d/pumpguard-nct6683.conf", MODPROBE_CONF], check=False)
        sudo(["mv", "/etc/modules-load.d/pumpguard.conf", MODLOAD_CONF], check=False)
    sudo(["rm", "-rf", "/opt/pumpguard", "/etc/pumpguard", "/var/lib/pumpguard", "/var/log/pumpguard"], check=False)
    for p in (os.path.join(HOME, ".config", "autostart", "pumpguard-tray.desktop"),
              os.path.join(HOME, ".local", "share", "applications", "pumpguard-tray.desktop")):
        if os.path.exists(p):
            os.remove(p)
    say("Removed the old PumpGuard install (LoopMedic replaces it).", "green")


def ensure_mail(mail_text=None):
    """mail.json (root-only): the settings from setup, else a switched-off template once - updates never touch it."""
    if mail_text:
        sudo_write(ETC_MAIL, mail_text, "600")
    elif not os.path.exists(ETC_MAIL):
        sudo_write(ETC_MAIL, MAIL_TEMPLATE, "600")


def setup_mail():
    """Setup step: ask, test, and return the mail.json text to install (or None to keep / write the template)."""
    old = None
    try:
        r = subprocess.run(["sudo", "cat", ETC_MAIL], capture_output=True, text=True) if os.path.exists(ETC_MAIL) else None
        old = json.loads(r.stdout) if r and r.returncode == 0 else None
    except (ValueError, OSError):
        old = None
    say("LoopMedic can email you when it powers this PC off, when a warning starts or clears, if its self-test fails, and if it can't protect this PC at all.")
    say("This needs a mail server you can send through (SMTP), e.g. your email provider's, with an app password.")
    q = (f"Email alerts are already on (to {old.get('To')}). Change them?" if isinstance(old, dict) and old.get("Enabled") is True
         else f"Set up a mail server for alerts? You can do this later by editing {ETC_MAIL}")
    if not yes_no(q):
        say(f"Skipped. To set it up later: sudo nano {ETC_MAIL} and set Enabled to true.")
        return None
    import getpass as gp
    while True:
        server = input("Mail server (e.g. smtp.gmail.com): ").strip()
        p = input("Port (press Enter for 587): ").strip()
        port = int(p) if p.isdigit() else 587
        if port == 465:
            say("Port 465 (SSL) is not supported - most providers also offer 587.", "yellow")
            port = 587
        security = "none" if port == 25 and not yes_no("Use encryption (STARTTLS)? Say n only for a local relay") else "starttls"
        user = input("User name (usually your email address): ").strip()
        password = gp.getpass("Password or app password (hidden): ")
        to = input(f"Send alerts to (press Enter for {user}): ").strip() or user
        monthly = yes_no("Also email a short monthly checkup? (6 lines, once a month - proof LoopMedic is running and email works)")
        mail = {"_read_me": "LoopMedic email alerts. Edit with: sudo nano /etc/loopmedic/mail.json - LoopMedic picks up changes within seconds. "
                            "To change the password, type it into Password as plain text - LoopMedic obfuscates it straight away (root can still recover it: use an app password).",
                "_security": "starttls = port 587 (most providers). none = port 25 (a local relay with no encryption). Port 465 (SSL) is not supported.",
                "_monthly": "MonthlyCheckup true = a short report once a month (the subject says 'all good' or 'needs a look').",
                "Enabled": True, "Server": server, "Port": port, "Security": security, "Username": user, "Password": password,
                "From": user, "To": to, "MonthlyCheckup": monthly}
        text = json.dumps(mail, indent=2) + "\n"
        say("Sending a test email...")
        tmp = tempfile.mkdtemp(prefix="loopmedic-mail-test-")
        try:
            path = os.path.join(tmp, "mail.json")
            fd = os.open(path, os.O_WRONLY | os.O_CREAT, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
            r = subprocess.run([sys.executable, os.path.join(HERE, "loopmedic.py"), "--test-mail", "--mail", path, "--data-dir", tmp, "--log", ""],
                               capture_output=True, text=True)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        for line in (r.stdout + r.stderr).strip().splitlines()[-3:]:
            say("  " + line)
        if r.returncode == 0:
            say("Check your inbox (and spam folder). Email alerts will be on after install.", "green")
            return text
        if not yes_no("That did not work. Enter the settings again?"):
            say(f"Kept anyway - fix them later with: sudo nano {ETC_MAIL} (the reason is above).", "yellow")
            return text


# ---- safe install/update: the running service keeps going until the new files are in and checked; then it's
#      restarted on them. If anything fails after that - a copy, systemd, or the new service not reporting in -
#      the previous version (kept in /var/lib/loopmedic/update-previous, root only) is put back and restarted,
#      so the PC is never left unwatched.
PREV = "/var/lib/loopmedic/update-previous"
STATUS = "/run/loopmedic/status.json"


def program_files():
    """(name in PREV, installed path) for everything an update replaces."""
    return [("loopmedic.py", os.path.join(OPT, "loopmedic.py")), ("loopmedic_tray.py", os.path.join(OPT, "loopmedic_tray.py")),
            ("cpu-limits.json", os.path.join(OPT, "cpu-limits.json")), ("config.json", ETC_CFG), ("loopmedic.service", UNIT)]


def sha256(path):
    import hashlib
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def backup_previous():
    """Copy the installed version into PREV. False if nothing is installed yet."""
    if not os.path.exists(os.path.join(OPT, "loopmedic.py")):
        return False
    sudo(["rm", "-rf", PREV])
    sudo(["install", "-d", "-m", "700", PREV])
    for name, path in program_files():
        if os.path.exists(path):
            sudo(["install", "-m", "600", path, os.path.join(PREV, name)])
    return True


def install_program(cfg_path):
    """The new program files and settings, each checked byte for byte after the copy."""
    sudo(["install", "-m", "644", os.path.join(HERE, "loopmedic.py"), os.path.join(HERE, "loopmedic_tray.py"), LIMITS, OPT])
    sudo(["install", "-m", "644", cfg_path, ETC_CFG])
    for src in (os.path.join(HERE, "loopmedic.py"), os.path.join(HERE, "loopmedic_tray.py"), LIMITS):
        if sha256(src) != sha256(os.path.join(OPT, os.path.basename(src))):
            raise RuntimeError(f"copy check failed for {os.path.join(OPT, os.path.basename(src))}")


def wait_for_service(version, since, seconds=60):
    """True once the service writes status.json with this version after `since`."""
    end = time.time() + seconds
    while time.time() < end:
        time.sleep(1)
        try:
            if os.stat(STATUS).st_mtime > since:
                with open(STATUS, encoding="utf-8") as f:
                    if json.load(f).get("version") == version:
                        return True
        except (OSError, ValueError):
            pass
    return False


def restart_and_confirm(had_previous):
    sudo(["systemctl", "daemon-reload"])
    sudo(["systemctl", "enable", "loopmedic.service"])
    started = time.time()
    sudo(["systemctl", "restart", "loopmedic.service"])
    if not wait_for_service(pg.VERSION, started):
        if had_previous:
            raise RuntimeError(f"the new service ({pg.VERSION}) didn't report in within 60 s")
        say("WARNING: LoopMedic is installed but hasn't reported in yet - check /var/log/loopmedic/loopmedic.log.", "yellow")


def restore_previous(why):
    """Put the backed-up version back and restart it. Always raises (the update did fail)."""
    say(f"Update failed ({why}) - putting the previous version back...", "yellow")
    try:
        for name, path in program_files():
            if sudo(["test", "-e", os.path.join(PREV, name)], check=False, quiet=True) == 0:
                sudo(["install", "-m", "644", os.path.join(PREV, name), path])
        sudo(["systemctl", "daemon-reload"])
        sudo(["systemctl", "restart", "loopmedic.service"])
    except Exception as e2:  # noqa: BLE001
        raise RuntimeError(f"The update failed ({why}) and the previous version couldn't be put back ({e2}). "
                           "LoopMedic is NOT running - run install.sh again.") from None
    raise RuntimeError(f"The update failed ({why}). Your previous LoopMedic was put back and is running again.")


def install(cfg_path, with_tray, mail_text=None):
    user = getpass.getuser()
    group = grp.getgrgid(os.getgid()).gr_name
    stop_tray()
    remove_pumpguard()
    sudo(["install", "-d", "-m", "755", OPT, os.path.dirname(ETC_CFG), "/var/lib/loopmedic"])
    had_previous = backup_previous()
    try:
        install_program(cfg_path)
        ensure_mail(mail_text)
        # control/ is the one folder the tray (you) may write: pause/test/cancel requests. The root
        # service only reads dates out of it, refuses symlinks and anything over 4 KB.
        sudo(["install", "-d", "-m", "755", "-o", user, "-g", group, CONTROL])
        sudo_write(UNIT, unit_text())
        restart_and_confirm(had_previous)
    except Exception as e:  # noqa: BLE001
        if not had_previous:
            raise
        restore_previous(e)
    if with_tray:
        for p in (AUTOSTART, APPENTRY):
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                f.write(desktop_text())
        start_tray()
    time.sleep(4)
    subprocess.run(["systemctl", "--no-pager", "--lines=0", "status", "loopmedic.service"])
    say()
    say("Latest log lines:", "bold")
    subprocess.run(["tail", "-n", "5", "/var/log/loopmedic/loopmedic.log"])


def installed_version():
    """The version in /opt/loopmedic/loopmedic.py, or None."""
    try:
        with open(os.path.join(OPT, "loopmedic.py"), encoding="utf-8") as f:
            m = re.search(r'^VERSION = "(\d+\.\d+\.\d+)"', f.read(), re.M)
        return tuple(int(p) for p in m.group(1).split(".")) if m else None
    except OSError:
        return None


def update_as_root(user, group, allow_downgrade=False):
    """The tray's "update now": started through pkexec after the new version's signature checked out.
    Keeps the settings in /etc/loopmedic/config.json (adds any new setting with its default), installs the
    new files and restarts the service. The tray restarts itself afterwards."""
    if os.geteuid() != 0:
        raise RuntimeError("--update-root must run as root (the tray starts it through pkexec)")
    if not os.path.exists(ETC_CFG):
        raise RuntimeError("LoopMedic isn't installed here - run install.sh instead")
    now = installed_version()
    if now and tuple(int(p) for p in pg.VERSION.split(".")) <= now and not allow_downgrade:
        raise RuntimeError(f"this package is LoopMedic {pg.VERSION}, not newer than the installed "
                           f"{'.'.join(map(str, now))} (going back on purpose? add --allow-downgrade, or run install.sh)")
    mine = json.load(open(ETC_CFG, encoding="utf-8"))
    defaults = json.load(open(os.path.join(ROOT, "config.json"), encoding="utf-8"))
    for k, v in defaults.items():
        if k not in mine:
            mine[k] = v
            say(f"new setting: {k} = {v}")
    tmp = tempfile.NamedTemporaryFile("w", delete=False, suffix=".json")
    json.dump(mine, tmp, indent=2)
    tmp.close()
    had_previous = backup_previous()
    try:
        install_program(tmp.name)
        ensure_mail()
        sudo(["install", "-d", "-m", "755", "-o", user, "-g", group, CONTROL])
        sudo_write(UNIT, unit_text())
        restart_and_confirm(had_previous)
    except Exception as e:  # noqa: BLE001
        if not had_previous:
            raise
        restore_previous(e)
    finally:
        os.remove(tmp.name)
    say(f"LoopMedic updated to {pg.VERSION}.", "green")


def uninstall():
    step("Removing LoopMedic")
    stop_tray()
    remove_pumpguard(keep_records=False)
    sudo(["systemctl", "disable", "--now", "loopmedic.service"], check=False)
    sudo(["systemctl", "stop", f"{pg.TIMER_UNIT}.timer", f"{pg.TIMER_UNIT}.service"], check=False, quiet=True)
    sudo(["rm", "-f", UNIT], check=False)
    sudo(["systemctl", "daemon-reload"], check=False)
    sudo(["rm", "-rf", OPT, os.path.dirname(ETC_CFG), "/var/lib/loopmedic", "/var/log/loopmedic"], check=False)
    for p in (AUTOSTART, APPENTRY):
        if os.path.exists(p):
            os.remove(p)
    if os.path.exists(MODPROBE_CONF):
        if yes_no("Also remove the 'nct6683 force=1' sensor setting LoopMedic added? (other monitor apps may use it)"):
            sudo(["rm", "-f", MODPROBE_CONF, MODLOAD_CONF], check=False)
    say("LoopMedic removed.", "green")


# ------------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--watch", action="store_true")
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--cli", action="store_true", help="run text setup instead of GUI")
    ap.add_argument("--sysfs", default="", help=argparse.SUPPRESS)
    ap.add_argument("--proc", default="", help=argparse.SUPPRESS)
    ap.add_argument("--out-dir", default="", help=argparse.SUPPRESS)
    ap.add_argument("--update-root", action="store_true", help=argparse.SUPPRESS)   # the tray's updater (via pkexec)
    ap.add_argument("--user", help=argparse.SUPPRESS)
    ap.add_argument("--group", help=argparse.SUPPRESS)
    ap.add_argument("--allow-downgrade", action="store_true", help=argparse.SUPPRESS)   # --update-root: deliberate rollback
    a = ap.parse_args()

    is_test = bool(a.sysfs or a.proc or a.out_dir)
    if a.sysfs:
        pg.SYSFS_ROOT = a.sysfs
    if a.proc:
        pg.PROC_ROOT = a.proc

    if a.update_root:
        if not (a.user and a.group and re.fullmatch(r"[A-Za-z0-9._-]+", a.user) and re.fullmatch(r"[A-Za-z0-9._-]+", a.group)):
            say("--update-root needs --user and --group", "red")
            return 2
        update_as_root(a.user, a.group, a.allow_downgrade)
        return 0

    if a.watch:
        watch()
        return 0
    if not is_test and os.geteuid() == 0:
        say("Please run ./install.sh as your normal user (not with sudo) - it asks for sudo itself.", "red")
        return 1
    if a.uninstall:
        uninstall()
        return 0
    if not is_test and not shutil.which("systemctl"):
        say("This needs systemd (systemctl). Setup stopped.", "red")
        return 1
    if not is_test and not a.cli and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        try:
            import PySide6  # noqa: F401
            import setup_gui
        except Exception:  # noqa: BLE001 - fall back to CLI if GUI libs missing
            setup_gui = None
        if setup_gui:
            ensure_sensors()     # the window can't ask this: hidden fans (MSI and others) are switched on here first
            say("The setup window is open. Keep this terminal open too: your password is asked for here.", "bold")
            try:
                return setup_gui.run_gui(sys.modules[__name__])
            except ImportError as e:     # part of Qt is missing: the text setup asks the same questions
                say(f"The setup window can't open ({e}). Using the text setup instead.", "yellow")

    say("LoopMedic setup: powers the PC off if the AIO pump (or CPU fan) stops or the CPU overheats.", "bold")
    say("by Jake", "dim")

    if is_test:
        with_tray = False
        say(f"Motherboard: {pg.board_name() or 'unknown'}")
        cpu = pg.cpu_model(a.proc or "/proc")
        say(f"CPU:         {cpu or 'unknown'}")
        sensors = pg.scan_sensors(sysfs=a.sysfs or "/sys")
        fans = sorted(pg.fan_sensors(sensors), key=lambda f: f.read() or 0, reverse=True)
        temp = pg.find_cpu_temp(sensors)
    else:
        step("1/6  Tray icon support")
        with_tray = ensure_tray_deps()

        step("2/6  Motherboard sensors")
        say(f"Motherboard: {pg.board_name() or 'unknown'}")
        cpu = pg.cpu_model()
        say(f"CPU:         {cpu or 'unknown'}")
        fans = ensure_sensors()
        sensors = pg.scan_sensors()
        temp = pg.find_cpu_temp(sensors)

    # Already installed with settings that still fit this PC? Offer to keep them.
    keep, pump, max_temp, air = False, None, -1, False
    old_cfg = "" if is_test else (ETC_CFG if os.path.exists(ETC_CFG) else OLD_NAME_CFG)
    if old_cfg and os.path.exists(old_cfg):
        try:
            old = json.load(open(old_cfg, encoding="utf-8"))
            old_air = str(old.get("CoolerType") or "") == "air"
            old_what = "CPU fan" if old_air else "Pump"
            old_pump = next((f for f in fans if f.id == old.get("PumpSensorId")), None) if old.get("PumpSensorId") else None
            pump_ok = not old.get("PumpSensorId") or (old_pump and (old_pump.read() or 0) >= (160 if old_air else 500))
            cpu_ok = not old.get("CpuName") or old.get("CpuName") == cpu
            if pump_ok and cpu_ok and (old_pump or float(old.get("CpuMaxTempC") or 0) > 0):
                say("LoopMedic is already installed with these settings:", "bold")
                say(f"  Cooler: {'air cooler' if old_air else 'AIO / water loop'}")
                say(f"  {old_what}: {old_pump.label + ' (reading %s rpm now)' % format(old_pump.read() or 0, ',.0f') if old_pump else 'none (temperature only)'}")
                old_limit = float(old.get("CpuMaxTempC") or 0)
                say(f"  CPU limit: {'%g C' % old_limit if old_limit > 0 else 'off (no longer allowed - you will pick a limit)'}")
                if yes_no("Keep these settings?"):
                    keep, pump, max_temp, air = True, old_pump, old_limit, old_air
            elif not cpu_ok:
                say(f"Your CPU changed ({old.get('CpuName')} -> {cpu}), so let's pick the settings again.", "yellow")
            else:
                say(f"Your saved {old_what.lower()} sensor is missing or not spinning, so let's pick it again.", "yellow")
        except (OSError, ValueError):
            pass

    step("3/6  Your CPU cooler")
    if keep:
        say(f"Keeping: {pump.label if pump else 'temperature only'}")
    else:
        say("What cools your CPU?", "bold")
        say("   1. An AIO or custom water loop (it has a pump)")
        say("   2. An air cooler (a heatsink with a fan)")
        while True:
            c = input("Number (press Enter for 1): ").strip()
            if c in ("", "1", "2"):
                air = c == "2"
                break
        say()
        pump = pick_pump(fans, air)
    what = "CPU fan" if air else "pump"

    step("4/6  CPU temperature limit")
    hot_s = None
    if not temp:
        say("No CPU temperature sensor found (k10temp/coretemp) - the temperature backup can't work.", "yellow")
        max_temp = 0
    elif keep and max_temp > 0:
        hot_s = kept_hot_seconds(old, cpu)
        say(f"Keeping the CPU limit: {max_temp:g} C for {hot_s:g} s")
    else:
        say(f"CPU temperature now: {temp.read()} C  ({temp.label})")
        max_temp, hot_s = choose_limit(cpu)
    if not pump and not temp:
        say(f"No {what} sensor and no CPU temperature sensor: there is nothing to watch. Setup stopped.", "red")
        return 1

    # optional: early warning (experimental)
    early = False
    if pump:
        say()
        say(f"EXPERIMENTAL: early warning for a {what} slowing down.", "yellow")
        say(f"LoopMedic learns your {what}'s normal speed over about 5 days, then warns you (a notification, never a")
        say(f"power-off) if it runs 12% slower for 3 days. It has only been briefly tested and may give false warnings.")
        early = yes_no("Turn on the experimental early warning?")

    cfg_path = os.path.join(a.out_dir or ROOT, "config.json")
    cfg = json.load(open(os.path.join(ROOT, "config.json"), encoding="utf-8"))
    if keep:
        cfg.update({k: v for k, v in old.items() if k in cfg})    # every saved setting, not just the ones asked about
    cfg["EarlyWarning"] = early
    cfg["PumpSensorId"] = pump.id if pump else ""
    cfg["CpuTempSensorId"] = temp.id if temp else ""
    cfg["CpuName"] = cpu           # remembered so LoopMedic notices a CPU swap
    cfg["CpuMaxTempC"] = max_temp
    cfg["CoolerType"] = "air" if air else "aio"
    if air and not keep:
        # CPU fans idle much slower than pumps: warn below 250 rpm (or 60% of what it reads now, if that's lower),
        # but always above the 150 rpm "stopped" line. The stopped rule itself is the same as for a pump.
        now_rpm = (pump.read() or 400) if pump else 400
        cfg["PumpMinRpm"] = int(max(160, min(250, now_rpm * 0.6)))
    elif not keep:
        cfg["PumpMinRpm"] = 500      # config.json may be left over from an earlier air-cooler run
    if hot_s:
        cfg["CpuHotSeconds"] = hot_s
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    say(f"Saved: {what} = {pump.label + ' [' + pump.id + ']' if pump else 'none (temperature only)'}, CPU limit = {'%g C' % max_temp if max_temp > 0 else 'none'}", "green")
    if is_test:
        return 0

    step("5/6  Email alerts (optional)")
    mail_text = setup_mail()

    say()
    say("That's all the questions.", "bold")
    say("In a real emergency you get a 30-second countdown (5 seconds if the CPU is already too hot), and you can cancel it.")
    say("After that the PC powers off at once and unsaved work is lost.", "yellow")
    if not yes_no("Run the safe test and install LoopMedic (service + tray icon) so it runs at every boot?"):
        say("Not installed. Run ./install.sh again whenever you are ready.")
        return 0
    # ask for the sudo password now, so the install doesn't stop for it after the test
    if os.geteuid() != 0 and subprocess.run(["sudo", "-v"]).returncode != 0:
        say("sudo didn't work - not installed. Run ./install.sh again.", "red")
        return 1
    say("You can leave it now: the test takes about 70 seconds and the install follows on its own.", "dim")

    step("6/6  Safe test, then install")
    if not dry_run_test(cfg_path, pump is not None, what):
        say("TEST FAILED: LoopMedic did not react. Not installing. Send the lines above to whoever gave you this.", "red")
        return 1
    if pump:
        say(f"TEST PASSED: LoopMedic reacted to a dead {what} (and would have powered off).", "green")
    say()
    install(cfg_path, with_tray, mail_text)
    say()
    say("Done. LoopMedic is running.", "green")
    if with_tray:
        say("Look for the green shield in the system tray (it may be in the ^ overflow area).")
        say("Click it for live pump / CPU / fan readings; right-click > Run test to see the alarm pop-up.")
    say("Terminal:  systemctl status loopmedic    journalctl -u loopmedic -f")
    say("Log file:  /var/log/loopmedic/loopmedic.log")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print()
        sys.exit(130)
    except RuntimeError as e:
        say(f"ERROR: {e}", "red")
        sys.exit(1)
