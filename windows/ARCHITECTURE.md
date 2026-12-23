# LoopMedic: how it works

A safety add-on: if the AIO pump stops, or the CPU stays too hot, it forces a power-off. It is one layer
among several (the CPU's own thermal shutdown, BIOS fan-fail and temperature settings). It is not a
replacement for them.

## Processes (Windows)

```
Task Scheduler (SYSTEM, at startup + every 5 min "is it running?", restart after 1 min)
  └─ LoopMedic.exe                 supervisor: one per install folder (Global mutex)
       └─ LoopMedic.exe --worker   the watchdog: reads sensors every 2 s, decides, writes status.json
            └─ LoopMedic.exe --poweroff ...   power-off helper: countdown, then NtShutdownSystem(PowerOff)
LoopMedicTray.exe (the signed-in user, not elevated)   reads status.json, writes requests to control\
```

The tray only goes online when the user clicks the version number in the panel (see Updates).

- **Supervisor.** Restarts a worker that exits within 2 s. If status.json hasn't changed for 30 s (after a
  60 s start-up allowance), the worker is treated as frozen, killed and restarted. Exit codes 2–4 (config or
  sensor problems) and more than 5 restarts in 2 minutes back off to 30 s. Each restart logs event 1030.
- **Worker.** Exits if its supervisor dies (`--parent`), so there is never a worker without a supervisor.
- **Helper.** A separate process, so the countdown survives a worker crash. On a real trip it also sets
  `shutdown /s /f /t <delay+60>` as a backup timer. Cancelling aborts both.
- **Tray.** Purely a viewer and remote control. Protection never depends on it.

## Updates

Clicking the version number asks the GitHub API for the latest release of `Jakestatefarm2020/LoopMedic`.
If it is newer, the tray shows the release notes and, on **Update now**, downloads `LoopMedic.zip` and
`LoopMedic.zip.sig` to %TEMP% and checks the signature: RSA-3072, PKCS#1 v1.5 over SHA-256, against the
public keys compiled into the tray. Only then does it unzip and start `Update-LoopMedic.ps1` elevated (UAC).
That builds the new version, keeps the current `config.json` (adding any new setting with its default)
and runs the installer. `tools/pack-release.py` signs the packages with the private key, which is never in
this repo. The Linux tray does the same with `LoopMedic-Linux.tar.gz(.sig)` and pkexec.

**Two keys.** The service, the tray and Linux each carry the main public key and a backup one (fingerprints
in README.md; the tests check every part carries the same two and that the READMEs publish them). The
backup's private half is kept offline and is never used unless the main key is lost or leaked: then a
release is signed with the backup, installs everywhere, and a later release can drop the old key. Without
it there'd be no trusted way to ship an update at all. `pack-release.py` prints the fingerprint it signs with.
It also pins the SHA-256 of every bundled third-party file (the LibreHardwareMonitorLib/HidSharp DLLs, the
PawnIO installer and its license) and refuses to build if one changed or a new one appeared.

**Safe swap (installer, both platforms):** the new program files are copied into `update-new\` and checked
(SHA-256) while the old watchdog keeps running; the installed ones are copied to `update-previous\`. Only
then is the old watchdog stopped, the new files swapped in (checked again) and the task registered. The
update counts as done when `status.json` is written by the new version within 60 s. If any step after the
stop fails, the previous files go back, the task is registered again and the old version starts; the error
says so. (On a fresh install there's nothing to go back to: a slow first report is only a warning.) Linux:
the running service doesn't need stopping to replace its files, so they're copied first and the service is
restarted on them; the rollback copy lives in `/var/lib/loopmedic/update-previous` (root, 700).

**Tray version check:** the tray's check-in (`tray.json`) names its version; `status.json` names the watchdog's.
A tray of another version (only a plain x.y.z is read; anything else is "unknown") is logged once per
version and doesn't count as present for the trip pop-up, so Windows also shows the msg.exe message. The tray
compares the other way: if its file on disk now matches the watchdog's version it starts that file
(`--restarted` waits for the old copy's single-instance lock) and quits, never during a countdown; if not, it
says once that it needs a sign-out.

## Files

| Path (`C:\ProgramData\LoopMedic`) | Who writes | What |
|---|---|---|
| `LoopMedic.exe`, `lhm\`, `config.json`, `cpu-limits.json` | installer (admin-only ACL) | program and settings |
| `status.json` | worker (atomic replace) | live state for the tray |
| `loopmedic.log` (+ `.old`) | worker, helper | 1 MB rotation, one old file |
| `selftest.json` | worker | last monthly self-test |
| `pump-seen.json` | worker | the pump has spun this boot (boot ID + sensor), survives a restart |
| `last-poweroff.json` | helper (write-through, before power-off) | "why did my PC turn off" |
| `health-samples.jsonl`, `health.json` | worker | early-warning samples (60 days) and the learned normal |
| `flight.json`, `flight-previous.json` | worker (recorder thread, write-through) | power-off log: the last ~5 min of pump / CPU / load, and the previous boot's copy |
| `checkup-period.json`, `checkups.json` | worker | monthly checkup: running totals for this period, and the saved reports |
| `not-protecting-mail.json`, `last-error.json` | worker | "NOT PROTECTING" email sent this boot; the last start-up error (logged once an hour) |
| `mail.json` | installer (setup's answers, or a template), you, worker (encrypts the secrets) | alert settings: email, ntfy, Discord; SYSTEM + Administrators only |
| `diagnostics.json` | worker (background thread, every 5 min) | memory, voltages, Windows hardware errors since boot, disk health (SMART); troubleshooting only, never used for a trip |
| `sensor-report.json` | worker, when the tray asks | the last sensor report; the tray copies its text to the user's desktop |
| `board-fans.json` | installer (setup's answer), worker (the tray's answer) | ASUS second sensor chip: move / hide / keep, and when |
| `control\` (Users: create files, change/delete those files; not the folder itself) | tray only - the worker never writes here | `pause.json` (until), `test.json` (requested), `cancel.json` (at + tripId), `poweroff.json` (at + tripId), `tray.json` (at + version), `health-reset.json` (at), `mail-test.json` (at) |

The worker reads only **dates**, the trip ID, the tray's version (plain x.y.z), a muted fan's ID (must be one of this
PC's case fans) and the answer in `board-fans.json` (one of three words) from `control\` files and ignores everything
else in them. Its own "power off now" for the helper (hotter, faster) goes in `poweroff-now.json` in the admin-only install folder: SYSTEM never writes into a folder users can change, so that write can't be redirected through a link.

## Fans on an ASUS board's second sensor chip (`BoardFans`)

LibreHardwareMonitor reads the embedded controller of many ASUS boards: the CPU_OPT header and the built-in chipset
and VRM fans. Windows uses that chip too, and reading it every 2 s can make some PCs stutter. After every start and
wake the worker looks at it for 30 s. Nothing spinning: logged, and the chip isn't read again until the next start.
Something spinning: it stays read, and `status.json` carries `boardFans` (board, fans, pump, answer). The tray then
warns at most twice, at two different sign-ins; clicking opens the window with the choices. "I'll move it" gets one
reminder if the fan is still there at a later sign-in. "Hide" stops the reading. If the pump or CPU sensor is on the
chip it is always read, whatever the answer. Other makes are read as always and never asked.

## Decision rules (every 2 s)

1. **Pump reading → accepted value (jump rule).** A rise to more than 1.4× and more than 100 rpm is held.
   It is accepted if the next reading is within 25 % of it, otherwise dropped ("came straight back").
   Drops are accepted at once.
2. **Pump stopped** (accepted ≤ `PumpStoppedRpm`, and the pump has read above that since start): trip after
   `PumpFailSeconds` (10), or `PumpFailSecondsCool` (60) while the CPU is below `CoolCpuTempC` (60).
   **Missing readings:** a missing pump reading never *starts* this timer. But once a real reading at or below
   the stopped line has started it, missing readings count as stopped and can finish the trip (a dying pump
   that flickers between 0 and no reading must not keep restarting the window). Only a real reading above
   the stopped line clears it. A pump with no reading at all for 30 s is a DEGRADED warning (not watched).
3. **Pump slow** (stopped < accepted < `PumpMinRpm`) for 10 s: DEGRADED warning only (event 1040).
   **Hot while nearly idle:** CPU ≥ limit − 10 at ≤ 10 % load for 30 s, with the pump reading normal or no
   pump sensor (no flow with a spinning pump: air lock, low coolant, blocked cold plate). A *quiet note*:
   `notes` in status.json (tray panel), logged once, counted in the monthly checkup - not DEGRADED, no
   pop-up, no email, never a trip. The thresholds are tighter than the never-spun rule's on purpose: games
   can run a CPU warm at low total load. No load reading = no note. A pump that hasn't spun has the never-spun
   trip instead.
   **Stuck sensors** (never a trip): the CPU temperature exactly unchanged for 10 min while the load swung by
   30+ points is a DEGRADED warning (unchanged alone isn't enough: whole-degree sensors sit still at idle).
   The pump at exactly the same rpm for 30 min is a quiet note (some coolers report a fixed value).
4. **CPU ≥ limit** for `CpuHotSeconds`: trip. Hysteresis: once the watch has started it keeps counting while
   the CPU stays ≥ limit − 1, so readings flickering around the limit can't restart it. The limit comes from config (kept between 60 °C and the CPU's
   Tjmax, see the CPU limit note under 9), or, if it is 0 / over 110, from `cpu-limits.json` (trip = Tjmax − 5,
   or Tjmax held 60 s for chips that run at their limit), or a 95 °C fallback.
5. **Countdown:** `ShutdownDelaySeconds` (30), or `HotShutdownDelaySeconds` (5) if a pump trip starts with
   the CPU already over its limit. During a countdown, CPU ≥ limit (pump trip) or ≥ limit + 5 (CPU trip),
   held 5 s, cuts the countdown short.
6. Grace: no trips in the first `StartupGraceSeconds` (20), or for `RearmSeconds` (120) after a cancel.
   A cancel or "power off now" counts only if it names the running trip (`tripId` in status.json, a random ID
   per trip that the tray pop-up echoes back) and isn't dated more than 5 s ahead. The worker and the power-off
   helper both check this, so a stale or future-dated `cancel.json` can't cancel a later trip.
   **Test** (tray > Run test): a dry-run countdown kept apart from real trips. Every real check keeps running
   during it; a real trip ends the test (its dry-run helper is stopped) and takes over. One test per 5 minutes
   (monotonic clock; `testAvailableIn` in status.json); requests in between are logged and ignored. The state
   shows TEST only when nothing real is going on (TRIPPED, PAUSED and WATCHING come first).
   **After a sleep** (a 10 s+ gap where the sensor read itself was quick, or 300 s+): every trip timer
   (pump stopped, CPU hot, never spun) starts again, and no trip for 20 s while readings settle. Windows'
   Stopwatch counts sleep, so without this a watch started just before a sleep could finish on the first
   reading after waking. A slow sensor read doesn't count as a sleep (resetting then could hold off a real
   trip). Linux spots a sleep as CLOCK_BOOTTIME running ahead of CLOCK_MONOTONIC and does the same.
   **Sensor errors:** each LHM device is updated on its own (try/catch per device); a device whose update
   failed reads as unknown (null) that round, never as its last value. A failed update never skips the rest
   of the loop, so status.json keeps being written. **NOT PROTECTING** is emailed (once per boot, up to 5
   tries) when: setup/sensors are broken at start (as before); no watched sensor has answered for 30 s; or
   the supervisor has restarted the watchdog 5 times in an hour (Linux: the service started 5 times in an
   hour, counted in `starts.json`, or the checks themselves keep failing for 30 s). "Protecting again" waits
   until protection has been fine for 120 s.
   **Pump seen this boot:** the first reading above `PumpStoppedRpm` writes `pump-seen.json` (boot ID + pump
   sensor ID). After a watchdog restart in the same boot, it counts as "pump has spun", so rule 2 (the normal
   pump trip) stays armed instead of falling back to the never-spun rules. Another boot or sensor: ignored.

7. **Never spun since boot** (pump ≤ `PumpStoppedRpm` on every reading so far, so rule 2 is held - it could
   be a speed cable on the wrong header): DEGRADED warning (important email). It trips anyway if the CPU
   confirms the cooler is dead: ≥ `NeverSpunTripC` (0 = limit − 15, never below `CoolCpuTempC`) while CPU
   load ≤ `NeverSpunMaxLoad` (25 %) for `CpuHotSeconds`. No load reading = warning only. A busy CPU is left
   to rule 4. Boot-loop guard: if the last power-off was this rule (`last-poweroff.json` kind `neverspun`),
   it only warns (tray + log, no email) until the pump reads OK once, which writes `cleared: true`.
8. **Air cooler mode** (`CoolerType` = `air`): the CPU fan is watched with exactly the same rules; only the
   wording changes.
9. **Timing limits:** the service enforces the same ranges setup accepts, so a hand-edited `config.json`
   can't switch a trip off by making it wait forever. Only the slow end is limited: `PumpFailSeconds` ≤ 120,
   `PumpFailSecondsCool` ≤ 600, `CpuHotSeconds` ≤ 300, `CoolCpuTempC` ≤ 90 (and 5 °C under the CPU limit),
   `PumpStoppedRpm` 0–1000, `PollSeconds` ≤ 10, `StartupGraceSeconds` ≤ 120, `ShutdownDelaySeconds` ≤ 120,
   `HotShutdownDelaySeconds` ≤ 60, `RearmSeconds` ≤ 3600. A value outside is logged and replaced.
   **CPU limit:** `CpuMaxTempC` 0 (or over 110) means the table's value; otherwise it is kept between 60 °C
   (lower would power off an idle PC at every boot) and the CPU's TjMax from `cpu-limits.json` (105 °C if the
   CPU isn't listed; above TjMax the CPU throttles first, so the trip would never fire).

**Pause** switches off the pump checks only (rules 2, 3 and the never-spun rule): cooler firmware/software
updates stop the pump on purpose. Rule 4 stays armed at a pause limit: the CPU's Tjmax from `cpu-limits.json`,
or max(`CpuMaxTempC`, fallback) for an unknown CPU, never below the normal limit, same `CpuHotSeconds`,
countdown and Cancel (the reason says "during a pause"). `pauseCpuLimit` is in status.json while paused. Every
timer starts again when a pause starts or ends.

All durations use a monotonic clock (Stopwatch), so a clock change can't delay a trip. A pause request is
turned into a monotonic deadline when the file is first seen. The deadline is capped at 30 min from the file's
write time, and files dated more than 5 min in the future are ignored.

## Early warning (a pump slowing down) - experimental

Off unless `EarlyWarning` is true (a setup question, default no). Briefly tested only.

Accepted readings go into the current 20-minute window (`HealthSampleMinutes`), but only while running
normally: pump known good and above the stopped line, no pause or trip, and at least 5 min after start or
after a 10 s+ stall (sleep). Each reading is filed under the CPU load band at that moment (LHM "CPU Total":
light < 25 %, medium < 60 %, heavy; "all" without a load sensor). At the end of the window, each band with
≥ 60 readings becomes one sample (median rpm, median °C, count) appended to `health-samples.jsonl`.

The first `HealthLearnDays` (5) of samples set the **normal** per band (median of ≥ 36 samples), kept in
`health.json`. It is fixed so that a slow decline can't drag its own baseline down. Once a full
`HealthRecentDays` (3) window has passed after learning (day 8), each new sample compares the median of the
last 3 days (≥ 18 samples) with the normal:
- ≥ `HealthWarnPercent` (12 %) slower in any band: `EARLY WARNING` log line, `healthWarning` {id, text} in
  status.json (the tray shows it once per id as a notification, never in the panel), and an email.
  Repeats after 7 days or 5 points worse; clears below half the threshold.
- ≥ 12 % faster with nothing slower: also a warning (same repeat/clear rules), because a pump running dry
  or with air in it often spins faster. (Before, it was taken as a changed curve and relearned silently.)
  `control\health-reset.json` (tray: Relearn) resets the samples and normal when the speed was changed
  on purpose.

Known limit: a pump that follows the liquid temperature runs slower in a colder room, which looks like wear.
That's one reason it is experimental and warning-only.

## Email alerts

Optional, off until `mail.json` says `"Enabled": true`. The worker loads it at start, then reloads it ~2 s
after a FileSystemWatcher change notice (no polling), with a last-write-time check once a minute as a
backstop. A bad file is logged and the previous settings stay in use; protection is never restarted.
A plain-text `Password` is replaced at once by `PasswordProtected` (DPAPI, LocalMachine scope plus a fixed
entropy), and the file's ACL is reset to SYSTEM + Administrators. Be clear about what that buys: the blob
can't be decrypted on another PC, but on this PC **any process** can decrypt it (LocalMachine scope, and the
entropy is in this public source). The real protection is the file's admin-only ACL; DPAPI only keeps the
password from being readable at a glance or in a copied file. Use an app password. With `"Security": "none"`
the username and password are never sent (they'd travel in plain text); a no-login local relay still works.
Messages go into a queue served by a background thread (`SmtpClient`, 20 s timeout, STARTTLS or none;
important ones retry for ~15 min, others are capped at 6 an hour). A trip never waits on mail.

**NOT PROTECTING:** if the worker can't protect at all (no sensor library, sensors can't be opened, broken
`config.json`, nothing to watch) it sends one email per boot straight away, before it exits for the
supervisor to retry (up to 5 tries per boot, recorded in `not-protecting-mail.json`). The next normal start
sends "Protecting again" and removes the file. The log line and Event Viewer error for the same problem are
written once an hour, not on every 30 s retry.

## Power-off log and monthly checkup (2.4)

Both only record; they never change the protection, and a damaged file is kept as `<name>.bad` and started
fresh, so it can never stop the watchdog.

- **Power-off log:** a recorder thread keeps the last ~5 min of `[time, pump rpm, CPU °C, CPU load]` and
  saves `flight.json` (temp file, flush, replace) every 60 s, every 10 s while something is wrong, and at once
  on a trip. A normal stop marks it `cleanStop`. On a new boot the old file becomes `flight-previous.json`,
  and the shutdown is judged: clean, LoopMedic's own power-off, or unexpected. For an unexpected one the
  event log (41 / 6008 / 1001, and the hardware errors from WHEA-Logger) and the last readings decide whether heat was likely. The tray shows it.
- **Monthly checkup:** running totals in `checkup-period.json` (time protected, paused, not watching, not
  running, warnings, hottest CPU, power-offs). About once a month, right after the self-test, they become a
  report in `checkups.json`, titled by the month it covers, shown in the tray and, if `MonthlyCheckup` is on
  in `mail.json`, emailed.

## Self-checks

- **Start-up:** CPU temperature in 10–100 °C, and `RtlAdjustPrivilege(SeShutdownPrivilege)` succeeds
  (then restored). A failure → DEGRADED, plus a notification from the tray.
- **Monthly:** runs the helper with `--self-test --dry-run` (exit 0 OK, 5 no privilege). The first run comes
  10 min after the first start, and a failure retries in 24 h.

## Threat model (what we defend against, and what we don't)

| Risk | Handling |
|---|---|
| Worker crash or hang | supervisor (seconds), then the task (1 min / 5 min) |
| Tray closed or crashed | protection unaffected; the helper uses msg.exe if the tray isn't alive |
| Clock changes (DST, NTP, user) | monotonic durations |
| A non-admin user stopping protection | can only write to `control\`. **Pause is the known lever:** any local user can pause the pump checks for up to 30 min at a time and re-write it (the CPU backstop stays on). Accepted: the tool assumes the users of the PC aren't hostile to it. It is a safety tool, not a security boundary. |
| A malicious `control\` file | only a date is parsed. Size and type limits apply, links are refused (Windows: reparse points; Linux: O_NOFOLLOW). Nothing running as SYSTEM/root writes into `control\`. |
| Tampering with the program files | admin-only ACL. The SYSTEM task never runs anything a normal user can edit. The ACL is set before any file is copied in, and only on a folder an administrator (or SYSTEM) owns: a standard user who made `C:\ProgramData\LoopMedic` first would own it and could rewrite its permissions later, so the installer moves such a folder (or a link/junction in its place) aside as `LoopMedic.untrusted-<date>` and makes a fresh one, owned by Administrators. Setup and the updater don't read settings from an untrusted folder. Uninstall removes links inside the folder as links first (and a folder that is itself a link as just the link), so it never deletes through one. |
| A fake or altered update (hijacked account, swapped download) | refused unless signed with the main or backup release key; neither ever leaves the author's hands (the backup is offline). The first download from the Releases page is trusted as-is (HTTPS from GitHub). |
| Sensor noise / bad tach | jump rule; only a *stopped* pump trips |
| Another monitoring program hangs while holding the shared sensor lock | the library skips the read without an error and keeps the old value, so LoopMedic takes the lock itself first (200 ms wait) and knows when it missed. After 10 s a healthy old value counts as unknown, and 30 s later that is a DEGRADED warning. A bad old value (pump stopped, CPU hot) still counts, so this can't hold off a power-off. The read is always made, lock or not. |
| The mail password on disk | admin-only file (the real protection). Also DPAPI-encrypted as soon as it is seen, which stops a copied file from being read elsewhere - but any process on this PC can decrypt it, so an admin (or anything that can read the file) can recover it. Use an app password. Never sent over an unencrypted connection. |
| Other software running as the user swapping the update in %TEMP% before the admin prompt | the tray hands the files to the INSTALLED `LoopMedic.exe --apply-update` (admin-only folder), which copies them into an admin-only `staging\`, checks the signature again there with its own built-in key, refuses a version not newer than itself (`--allow-downgrade` / `-AllowDowngrade` for deliberate rollbacks; the tray never passes it), refuses zip paths outside the folder, and starts the new `Update-LoopMedic.ps1` from staging with Windows PowerShell's full path, only Windows' module folders, and a fresh set of environment variables (the user's own, which any of their programs can change, are dropped). `build.ps1` also asks Windows where its folder is instead of trusting `WINDIR`. This doesn't stop malware already running as an administrator's account: Windows itself doesn't treat the admin prompt as a wall against that. Linux: the same in `/opt/loopmedic/loopmedic.py --apply-update`, staging in `/var/lib/loopmedic/staging` (root, 700). |
| A dead or slow mail server | sends run on their own thread with timeouts; trips and power-offs never wait for them |
| Pulse-count mismatch (rpm wrong by 2×) | only a *stopped* pump trips. Slow = warning. |
| A pump spinning without flow | CPU temperature trip only |
| A frozen OS, sleep, boot | out of scope: the CPU's own THERMTRIP and BIOS settings |
| A false trip powering off a healthy PC | 30 s countdown with Cancel, cool-CPU grace, jump rule, chip-aware limits. Still possible: no warranty. |

## Setup

`Install.bat` asks for admin and runs `Setup-LoopMedic.ps1`, which opens the window in `Setup-Gui.ps1` (the text version
is `Setup-LoopMedic.ps1 -Cli`; Linux: `setup_gui.py`, or `install.sh --cli`). The window picks nothing for the user, runs
everything slow in its own process so it can be closed at any time before the install itself, and at the end reads
`status.json` to say whether LoopMedic is really protecting the PC.

## Tests

`tests\run-tests.py` runs the real exe against fake sensors (`--fake-sensors` JSON), in dry-run mode, with the
Event Log off. It covers over 120 scenarios (Linux: over 85, same idea, `linux/tests/run-tests.py`; both runners print
the exact count): trips, the jump rule, slow-pump warnings, clock jumps, cancel, hotter =
faster, pause limits, a sensor vanishing, CPU changes, broken config, missing privilege, self-tests, last
power-off, temperature-only mode, air cooler mode, supervisor restarts after a crash or a hang, the early
warning (off by default, a dying pump, a slow decline, a raised curve, a steady pump, still learning, sampling and relearn)
and email alerts against a local fake mail server (trip email, encrypted password, live reload, a broken
file, test emails, and a dead server that must not delay the power-off).

`tests\Test-Installer.ps1` (run as admin, ~2 min) checks the safe swap with a stub watchdog in a scratch
folder and a scratch task: a fresh install, a good update, and a broken update that must be rolled back.
Linux: `safe_update_rolls_back` runs the real install code against a scratch root with a fake systemctl.

Tested on the author's own PC (November 2026, real hardware, real forced power-offs; scripts in `tools/real-tests/`):

- **Sleep / resume:** protection carries on after waking. This test found a bug: the supervisor took sleep for a hang. Fixed in 2.2.0.
- **Pump stopped:** 30 s alarm, forced power-off, and the "why your PC turned off" notice after boot.
- **CPU too hot:** forced power-off, including the hotter = faster cut about 8 s in.
- **Pump stopped while the CPU is already hot:** 5 s power-off.

The Linux version's automated tests run in WSL with fake sensors; it hasn't yet been tried on a Linux PC with
real fan sensors and real power-offs.
