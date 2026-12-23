# Changelog

LoopMedic for Linux. The Windows version (../windows) keeps the same version numbers and rules.

## 2.5.6 — 2026-12-22

Setup is rewritten to be safer and clearer for first-time users. The trip rules are unchanged.

- **Setup no longer picks a fan for you.** The setup window started with the fastest fan selected, which is often a
  case fan, so pressing Next could leave LoopMedic watching the wrong one. Now you have to choose.
- **CPUs that run at their limit get their 60 seconds.** The setup window always saved 30 seconds, also for Ryzen
  7000 / 9000, Core Ultra 200S and 12th-14th gen Core, which need 60. That could power the PC off under a long heavy
  load. **If you installed 2.5.0 to 2.5.5 with the setup window on one of these, run install.sh once more.**
- **The window finds hidden fans too.** Switching on the sensor chip of newer MSI boards was only offered by the text setup.
- **Setup stops if there is nothing to watch**, and after installing it checks that LoopMedic is really protecting the PC.
- **Closing setup really stops it**, and the window no longer freezes during the test and install.
- **Says that unsaved work is lost.** Setup now explains the countdown and that the power-off is immediate.
- **Reinstalling offers to keep your settings and alerts.**
- **Clearer all round:** plain wording, boxes you can see before they're ticked, a progress bar, Back keeps what you
  typed, and errors say what went wrong. Email settings now include the port, and the monthly checkup.
- `mail.json` now lists the ntfy and Discord settings.

## 2.5.5 — 2026-12-21

Same version as Windows 2.5.5. Windows adds extra pre-crash voltage/memory metrics and background disk SMART / WHEA snapshots for troubleshooting.

## 2.5.4 — 2026-12-21

Same version as Windows 2.5.4. Nothing changes on Linux: there the system's own drivers read the sensor chips.

## 2.5.3 — 2026-12-14

Same version as Windows 2.5.3, which fixes two Windows-only security problems. Nothing changes on Linux.

## 2.5.2 — 2026-12-05

Same version as Windows 2.5.2. The Linux service already ran at a raised priority and already told sleep apart
from a busy PC, so the only change here is the log wording.

- **Clearer stall lines.** A long gap between checks now says "the PC was too busy to run LoopMedic" when the
  sensor read itself was quick, instead of always blaming the read.

## 2.5.1 — 2026-12-01

Case-fan warning fixes (still warning only, never a trip).

- **Learned zero-RPM fans are watched while warm.** A fan that LoopMedic has learned switches itself off
  now also warns if it stops while the CPU is at 60 °C or more and stays there for 60 s. Before, a
  learned fan only warned at 70 °C or more for 2 minutes, so on most PCs a fan dying under a normal
  gaming load went unnoticed.
- **Long stops count toward learning.** A fan that stays off for a long time while the PC is idle still
  warns while LoopMedic is learning, but once it starts again by itself that stop now counts as a
  learning cycle. Before, a fan that idles for hours could never be learned. Stops shorter than 30 s
  (tach glitches) don't count.
- **55 °C cool line.** A stop only counts toward learning if it began with the CPU under 55 °C and never
  reached 60 °C (as planned for 2.5); stops that begin at 55–59 °C neither count nor warn on their own.
- **Fan mute requests are checked.** "It's meant to be off" is only accepted for a real case fan on this
  PC, so text written into the control file never reaches the log.
- **Test alert pop-up** no longer says "check your inbox" when the alert went to ntfy or Discord.

## 2.5.0 — 2026-11-30

GUI setup wizard, ntfy & Discord webhook alerts, dead case-fan warnings with auto-learning zero-RPM curves, and cross-distro testing.

- **GUI setup wizard (`setup_gui.py`).** Step-by-step Carbon dark PySide6 wizard with the Pulse Shield
  logo, live fastest-first fan list, CPU limit picker, optional alert setup + test button, and dry-run test
  before install (automatically falls back to CLI when no display is present or `--cli` is passed).
- **ntfy & Discord alerts.** Added outbound `ntfy` mobile push (`https://ntfy.sh` or custom server) and
  Discord webhook support to `mail.json`, encrypted with the root-only key. Tray menu: **Send a test alert**.
- **Dead case-fan warning & zero-RPM learning.** Case fans that drop to `0 rpm` no longer vanish:
  healthy idle / learned zero-RPM headers show **Idle** next to the track bar; unexpected stops (or
  headers staying at `0 rpm` during the 2–3 day learning window) warn in amber **0 rpm STOPPED** with an
  **"It's meant to be off"** mute link (warning only, never trips).
- **Cross-distro & setup tests.** Added automated setup tests and verified across Arch, Ubuntu 24.04,
  Debian, Fedora 44, and openSUSE Tumbleweed in WSL.

## 2.4.2 — 2026-11-30

Tray panel redesign and seven refreshed themes.

- **New tray layout.** Sensor cards now have left-rail accent bars, subtle borders, and area-tinted
  sparklines. The GPU row puts the model name up beside "GPU" so the temperature reading stays clean,
  and the Trips / Warns / Today lines are aligned in columns with highlighted values. Fan bars are
  slimmer with matching dot indicators, and the action buttons use crisp outlined styling.
- **Seven themes.** Added **Carbon** (the new default — matte monochrome silver & pewter) alongside
  refreshed palettes for **Stealth** (emerald & violet), **Atomic** (vault navy & hazard gold),
  **Dark Side** (rose-magenta & steel), **Neon Dark** (electric cyan & magenta), **Neon Light**
  (cobalt & berry on white), and **Ice** (blue-teal & sapphire on white). Across every theme, Pump,
  CPU, and the Pump fan share the primary accent while the GPU and case fans share the secondary
  accent. Status colours (green, amber, red, blue, grey) stay unchanged.

## 2.4.1 — 2026-11-30

Safety and security fixes from an independent review. **Please read if you use email alerts:** with
"Security": "none", LoopMedic no longer sends your username and password (they would go unencrypted). If your
mail server needs a login, switch mail.json to port 587 with "Security": "starttls".

- Fixed: a Cancel (or "Shut down now") request now only counts for the trip it was pressed for. Each trip
  gets a random ID that the tray pop-up sends back, and a request dated in the future is ignored. Before,
  a cancel file dated ahead of the clock (for example Cancel pressed while the clock was wrong, then the
  clock was corrected) could cancel the next real power-off.

- Fixed: a test from the tray no longer switches off real protection. The pump, CPU and never-spun checks
  keep running during a test; if one trips, the real power-off takes over and the test ends (its pop-up
  can't cancel the real trip). One test every 5 minutes at most - the tray says when the next one is
  available. Before, asking for a test over and over kept every real check off, showing only "TEST".

- Fixed: waking from sleep can't cause an instant power-off. Windows' clock keeps counting while the PC
  sleeps, so a pump or CPU watch that had just started before a sleep could finish on the first reading
  after waking (fans can read 0 for a moment while waking up). Now every watch starts again after a sleep,
  with 20 s to settle first. A slow sensor read is not treated as a sleep. Linux does the same for parity.

- Fixed: errors can no longer stop protection quietly. If the checks keep failing, the tray still gets a
  status (DEGRADED) instead of going stale, and after 30 s you get the NOT PROTECTING email. You also get it
  when no sensor at all has answered for 30 s, or when the service has started 5 times in an hour
  (systemd restarting it). "Protecting again" is sent once protection has been fine for 2 minutes (so a
  restart loop can't send the two emails back and forth).

- Fixed: after LoopMedic restarts itself (a crash, a freeze or an update), it remembers that the pump
  already spun this boot. Before, a pump that died and then a restart meant the normal pump trip didn't come
  back - the pump was treated as "never spun since boot" (only the CPU trip and the stricter never-spun rule
  were left). Kept in pump-seen.json, for this boot and this pump sensor only.

- Fixed: a hand-edited CPU limit can no longer switch the CPU trip off or cause a power-off loop. The
  watchdog keeps CpuMaxTempC between 60 C and the CPU's own max temperature (TjMax from cpu-limits.json;
  105 C for a CPU that isn't listed), and logs when it changes a value. Above TjMax the CPU throttles before
  it gets there, so the trip could never fire; a very low value powered off an idle PC at every boot.

- Fixed: a failed update can no longer leave the PC unwatched. The service keeps running while the new files
  are copied in and checked, then restarts on them. If anything fails - a copy, systemd, or the new service
  not reporting in within 60 s - the previous version (kept in /var/lib/loopmedic/update-previous) is put
  back and restarted, and you're told. Same for re-running install.sh over an existing install.

- Tray and service now check they're the same version. The tray names its version when it checks in, and a
  tray of another version (an update replaced the files, but an old copy kept running) is logged once. That
  tray restarts itself on the new file (never during a countdown), or says once that it needs a log-out if
  its file is old too.

- Changed: Pause now switches off the pump checks only. A CPU backstop stays on while paused, at the CPU's
  own maximum temperature (TjMax; for a CPU LoopMedic doesn't know, the higher of your limit and 95 C), so a
  CPU that overheats during a firmware update or fan calibration still powers off (normal countdown and
  Cancel). The tray says "pump check off, CPU backstop on at X C" while paused.

- Fixed: a CPU hovering right at its limit (say 94.9 / 95.1 C at a 95 C limit) now trips after the hold
  time. Once LoopMedic is watching a hot CPU it keeps counting while the CPU stays within 1 C of the limit;
  before, one reading just under the limit started the count again.
- New quiet note (never a power-off, never a pop-up or email): the CPU is within 10 C of its limit while
  nearly idle (10 % load or less) for 30 s, with the pump reading normal. An air lock, low coolant, a blocked
  cold plate or a loose mount can look like this while the pump still spins. It shows in the tray panel, the
  log and the monthly checkup only, so a game running the CPU warm can't set off anything. Needs a CPU load
  reading; the CPU trip is unchanged.

- Changed (early warning, experimental): a pump running 12 % or more FASTER than its learned normal now gets
  a warning too ("air in it or low coolant? check the loop"), instead of being relearned silently as a
  changed speed setting. A pump running dry or with air in it often spins faster. Changed the speed on
  purpose? Tray > Relearn normal pump speed, as for a slower pump.

- Security: with "Security": "none" (no encryption) the email username and password are never sent - they
  would travel as plain text. A local relay that needs no login still works; a server that needs a login
  should use port 587 with "starttls". The log says so when mail settings load.
- New warning (never a power-off): the CPU temperature reads exactly the same for 10 minutes while the CPU
  load swings by 30+ points - the sensor may be stuck, and the CPU trip relies on it. A pump reading exactly
  the same rpm for 30 minutes is a quiet note in the tray panel only (some coolers report a fixed value).

- Release safety: a second, offline backup release key is built into the service, the tray and Linux, so a
  new release can still be trusted if the main key is ever lost or leaked. Both key fingerprints are
  published in the READMEs. The release builder now pins the SHA-256 of every bundled third-party file and
  refuses a changed one.

## 2.4.0 — 2026-11-29

- **Easier setup.** All the questions come first; the last one is "Run the safe test and install?", and
  after that setup runs to the end on its own. The fan list is live (speeds update every second, fastest on
  top), so you can change the pump speed in your cooler app and see which number moves. The CPU limit
  question is plainer ("Press Enter for 85, type your own limit..."), and 80, 80c and 80 c all work.
- Setup asks for the sudo password before the test, so the install doesn't stop for it afterwards.
- **Power-off log.** LoopMedic keeps the last ~5 minutes of pump speed, CPU temperature and CPU load (one
  reading every ~2 s, in memory) and saves them to disk every 60 s, every 10 s while something is wrong, and
  at once when it starts a power-off. After the PC comes back, tray > **Last power-off log** (or **View log**
  in the panel) shows both graphs with the trip and warning lines, where it went wrong, and the last log
  lines. The power-off email now includes the last minute of readings. Saving is done off the protection
  loop; a disk problem is logged once an hour and never affects protection.
- **Unexpected shutdowns.** If the PC went off without a normal shutdown (a crash, a power cut, a reset or the
  power button), the next start says so once (notification + panel note for a day) with a plain verdict from
  the saved readings: heat/cooler likely, probably not heat, not clear, or not enough data.
  On Linux, a normal stop (shutdown, restart, `systemctl stop`) is recorded when the service gets SIGTERM;
  a new boot with no such mark is unexpected.
- **Monthly checkup.** Right after the monthly self-test, a six-line report on the last month: protected the
  whole time (or how long it was paused / not watching / not running), power-offs, warnings, self-test, the
  hottest CPU and the slowest pump. Tray > **Last checkup**; a notification only when it needs a look. Email
  is opt-in: `"MonthlyCheckup": true` in mail.json (setup asks when you set up email).
- **Graphics card in the tray (view only).** A one-line GPU row under the CPU: temperature, hot spot and fan,
  with a small graph. Read only while the panel is open, every 2 s, by the tray (never the protection
  service). It never trips, warns or changes anything. Tray > **Show graphics card** turns it off; it's off by
  default on laptops.
  Reads the kernel's sensor files (AMD, Intel, nouveau) or NVIDIA's own library when that driver is used;
  a graphics card that's asleep is never woken up.
- **Uninstall** no longer prints a harmless "Failed to enqueue jobs" / "not loaded" message when no power-off
  was pending.
- Fixed a rare start-up error when /proc/stat had an unexpected format.
- **"NOT PROTECTING" email.** If LoopMedic can't protect the PC at all (no sensors, a broken config.json),
  it now emails you once per boot (it used to show only in the tray), and "Protecting again" once it's fixed.
- **Timing settings are range-checked by the service too.** A hand-edited config.json can no longer switch a
  trip off by making it wait for hours (e.g. `"CpuHotSeconds": 999999`). The slow end is capped at the same
  ranges setup accepts; a quicker trip is never changed. Anything outside is logged.
- **Pause is capped at 30 minutes**, as the tray and the docs say (the service used to accept up to 2 hours).
- **A damaged record file can't stop protection.** A damaged power-off log or checkup file is kept as `.bad`
  and started fresh; damaged early-warning records are skipped.
- Fixed: with the early warning on, a damaged `health.json` could stop the service from starting.

## 2.3.2 — 2026-11-28

Fixes from an independent review.

- **A pump that's dead at boot can now trip.** A pump that has read "stopped" since boot isn't trusted on its
  own (a speed cable on the wrong header reads 0 too), so until now only a warning was given. Now LoopMedic
  powers off anyway if the CPU confirms the cooler is dead: at or above `NeverSpunTripC` (default: the limit
  minus 15 °C) while lightly loaded (`NeverSpunMaxLoad`, 25 %) for `CpuHotSeconds`. A busy CPU is left to the
  normal CPU trip. If the last power-off was for this, the next boot only warns (tray + log, no email) until
  the pump spins, so it can't power off on every boot. The "hasn't spun since boot" email is now important
  (retried).
- **Failed sensor reads no longer reset a stall.** Once the pump reads stopped, a failed read counts as still
  stopped; only a real reading above the stopped line clears it. A dying tach that alternates 0 and no
  reading now trips.
- **Safer updates.** The tray still checks the download, but the install now starts from the installed
  /opt/loopmedic/loopmedic.py (root-owned) through pkexec: it copies the package into a root-only staging
  folder, checks the signature again there, refuses a version that isn't newer, and runs the new setup from
  there. `--allow-downgrade` on `setup_loopmedic.py --update-root` for a deliberate rollback; install.sh from
  an older release still works. (This update itself still installs the old way.)
- **Mail password wording:** the docs now say plainly that it's obfuscated with a key on this PC (root can
  recover it), so use an app password.
- **Tray:** empty fan headers (0 rpm) are no longer listed; the byline reads "by Jake".
- **Docs:** honest headline (powers off instead of letting the CPU sit at its thermal limit unnoticed).

## 2.3.1 — 2026-11-27

- **Two new themes.** Tray right-click > Themes: **Neon Dark** (hot magenta pump, neon cyan CPU) and
  **Neon Light** (magenta pump, electric violet CPU, neon orange for the other fans, on white).
- **Atomic** now uses yellow for the pump and CPU readings, both graphs and the pump bar; the other fans are
  grey, so the pump stands out.
- The README now says plainly that LoopMedic works with AIO / water coolers and air coolers.

## 2.3.0 — 2026-11-27

- **Air coolers.** Setup asks what cools your CPU. With an air cooler, the CPU fan takes the pump's place:
  same rules, "CPU fan" instead of "pump" everywhere. A fan that stops at idle (zero RPM) is refused with advice.
- **Email alerts (optional).** Through your own SMTP server: powering off (as the countdown starts), back on
  after a power-off, a cancelled power-off, a warning starting or clearing, a failed self-test. Set up in
  setup (step 5/6) or later in `/etc/loopmedic/mail.json`; changes apply within seconds, no restart. The password is
  scrambled with a root-only key and the file is root-only. Sending runs in the background, so a dead mail server never delays a power-off.
  Port 587 (STARTTLS) or 25; 465 isn't supported. Tray: **Send a test email**.
- **Early warning - EXPERIMENTAL, off unless you turn it on in setup.** Learns the pump's normal speed over
  5 days (per CPU-load band), then warns once (a desktop notification, a log line, an email if set up) if it runs 12% slower
  over 3 days. Never a power-off. Only briefly tested so far. Tray: **Relearn normal pump speed**.
- **Themes.** Tray right-click > Themes: Stealth (default), Atomic, Dark Side, Ice. Status colours (green
  ARMED / Live, orange warnings, red alarms) are the same in every theme.
- **Quieter log.** One-reading pump glitches are counted in the hourly line instead of one line each.

## 2.2.0 — 2026-11-25

**Renamed: PumpGuard is now LoopMedic.** Running install.sh removes an old PumpGuard install (service,
power-off timer, tray autostart, files) and carries over its settings, log and self-test / last power-off records.

**Trips**
- The pump trip fires only when the pump has **stopped** (≤ `PumpStoppedRpm`, 150 by default).
  A pump that is merely slow (below `PumpMinRpm`, 500) raises a warning (DEGRADED, plus a journal warning) and
  never powers off by itself. Tach readings are estimates (pulses-per-turn varies by pump), so a slow
  reading isn't trusted enough to cut power. The CPU temperature trip covers a pump that is really failing.
- **Jump rule:** a one-reading upward jump (more than 1.4× and more than 100 rpm) is held until the
  next reading confirms it. Drops always count at once. Every jump is still logged.
- **The CPU temperature trip can no longer be switched off.** `CpuMaxTempC` ≤ 0 or > 110 uses
  `cpu-limits.json` (a table of common AMD/Intel chips), and unknown CPUs fall back to 95 °C. A CPU swap
  switches to the table's value and shows DEGRADED until setup is re-run.
- **Hotter = faster:** if the CPU is already over its limit when the pump stops, the countdown is
  `HotShutdownDelaySeconds` (5). If the CPU gets that hot during a countdown (the limit + 5 °C for a CPU trip),
  the PC powers off after 5 s.

**Robustness**
- The service checks in with systemd (`Type=notify`, `WatchdogSec`): systemd restarts it within a second if it
  exits and after 30 s if it freezes.
- Start-up self-check: the CPU temperature is plausible (10–100 °C), the service runs as root, and
  `systemctl` / `systemd-run` are present.
- Monthly self-test: arms and removes a harmless systemd timer, proving the power-off path works. A failure
  shows DEGRADED with a notification and is retried daily.
- `last-poweroff.json` (in /var/lib/loopmedic) is written just before a forced power-off; the tray shows
  "LoopMedic powered off this PC" once at the next login.
- Important moments also go to the system journal with a priority: `journalctl -t loopmedic -p warning`.

**Setup**
- CPU limit suggested from `cpu-limits.json`, with a picker for the CPU family.
- The likely pump header is pre-selected, with a live view (press w). Setup warns when no header spins at pump
  speeds (a USB-only AIO → temperature-only protection).
- Offers the `nct6683 force=1` setting when newer MSI boards hide their fans.

**Tray**
- **Updates:** click the version number at the top of the panel to check GitHub for a newer release. If there is one,
  a window shows what's new; **Update now** downloads it, checks its RSA signature against the release key built into
  the tray (a changed download is refused), asks for your password and installs it with your settings kept.
  The new tray says "updated" once. Nothing checks in the background.
- The power-off notice and the amber "last power-off" line clear after 24 hours (was 7 days).
- The pump graph keeps headroom of 10% of the speed above and below the line, so the sensor's normal
  one-reading wiggles (a few %) show as small ticks instead of filling the graph. Every reading is still shown.

**Docs and tests**
- README: no-warranty notice, pump-reading accuracy and cable-routing warning, layers of protection and
  BIOS settings, journal commands, "why did my PC turn off?".
- `tests/run-tests.py`: 21 scenarios against fake sensor folders (no hardware, nothing powers off).
- License: PolyForm Noncommercial 1.0.0.

## 2.1.1 — 2026-11-25
- First Linux version: a port of the Windows 2.1.1 rules as a root systemd service (Python standard library only),
  a PySide6 tray app for KDE Plasma, and a guided setup.
