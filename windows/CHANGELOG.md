# Changelog

LoopMedic for Windows. The Linux port (../linux) keeps the same version numbers and rules.

## 2.5.6 — 2026-12-22

Setup is rewritten to be safer and clearer for first-time users. The trip rules are unchanged.

- **Setup no longer picks a fan for you.** The setup window started with the fastest fan selected, which is often a
  case fan, so pressing Next could leave LoopMedic watching the wrong one. Now you have to choose.
- **Setup stops if there is nothing to watch.** Without a readable fan or CPU temperature it used to install anyway and
  say "LoopMedic is running". After installing, it now also checks that LoopMedic is really protecting the PC and says
  so if it isn't.
- **CPUs that run at their limit get their 60 seconds.** Picking the CPU family from the list, or keeping your settings,
  could save 30 seconds instead of 60 for Ryzen 7000 / 9000, Core Ultra 200S and 12th-14th gen Core. That could power
  the PC off under a long heavy load. **If you picked your CPU from that list, run Install.bat once more.**
- **Closing setup really stops it.** Closing the window during the safe test used to carry on and install.
- **Setup starts from any folder.** A folder with an apostrophe in its name (O'Connor) or a user name with a space
  could stop setup or its safe test. Started from inside the zip, it now tells you to extract it first.
- **Says that unsaved work is lost.** Setup now explains the countdown and that the power-off is immediate.
- **Reinstalling offers to keep your settings and alerts**, as the text setup already did.
- **Clearer all round:** plain wording, progress during the test and install, the window no longer freezes, Back keeps
  what you typed, and errors (the PawnIO driver, a failed test, port 465) say what went wrong and what to do.
- `mail.json` now lists the ntfy and Discord settings, and a disk or voltage snapshot that can't be saved is mentioned
  in the log (once per start). It never affects protection.
- **Drive health:** a bad cable on a SATA drive is no longer counted as damage to the drive itself.

## 2.5.5 — 2026-12-21

Richer pre-crash telemetry and disk health snapshots for troubleshooting, with no changes to the trip rules.

- **Extra pre-crash metrics in the power-off log (`flight.json`).** Logs motherboard voltage rails (`Vcore`, `+12V`, `+5V`, `+3.3V`) and physical RAM usage alongside the pump/CPU samples, plus boot-wide min/max summaries.
- **Periodic diagnostics snapshot (`diagnostics.json`).** Every 5 minutes on a background thread, saves RAM usage, voltage rail min/max, WHEA hardware error counts since boot, and SMART / NVMe disk health (via `DiskInfoToolkit.dll`) without ever blocking the 2-second safety loop. Disk SMART summaries also appear in **Save sensor report**.

## 2.5.4 — 2026-12-21

Other monitoring programs can no longer leave LoopMedic looking at an old reading. The trip rules are unchanged.

- **Notices when another program blocks the sensors.** Monitoring programs (HWiNFO, AIDA64, FanControl...) take
  turns on the sensor chips. If one hung during its turn, the pump speed on screen simply stopped changing, and
  LoopMedic only mentioned it after 30 minutes. A reading that has been blocked for 10 seconds now counts as
  unknown, and about 30 seconds later LoopMedic warns you and says why. A pump that had already stopped, or a CPU
  that was already too hot, still powers the PC off.
- **Asks about a sensor chip that can cause stutter (ASUS boards).** Many ASUS boards have a second sensor chip for
  the CPU_OPT header and the fans built into the board. Checking it every 2 seconds can make the whole PC stutter on
  some of them. If nothing is spinning there, LoopMedic now leaves the chip alone. If something is, it tells you
  once or twice and you choose: move the plug to another header, hide the fan, or leave it alone. Nothing changes
  until you answer, and a pump on that chip is always checked. New installs are asked during setup; to change your
  answer later, run Install.bat again. Tested with a made-up ASUS board only - reports from real ones are welcome.
- **Unexpected power-offs: says whether Windows recorded a hardware error.** Until now the verdict stopped at "heat"
  or "probably not heat". It now also checks Windows' hardware error records and says if the processor, the memory
  or a PCI Express device (such as the graphics card) reported one - or that nothing was recorded, which doesn't
  rule out a power cut or a failing power supply.
- **New: Save sensor report** (right-click the shield). Puts a text file on your desktop with your board, CPU and
  every sensor reading, for troubleshooting or a bug report. No user name, PC name or serial numbers.

## 2.5.3 — 2026-12-14

Security fixes, found in a review of our own code. No known abuse. Protection itself is unchanged.

- **Updates ignore changed environment settings.** An update builds the new version as administrator, and found
  the Windows compiler through a setting (`WINDIR`) that any program running as you can change. A malicious
  program already on the PC could have pointed it at its own file and waited for you to approve an update. The
  Windows folder now comes from Windows itself, and the updater starts with a fresh set of settings.
- **The email settings file is locked before it's filled in**, and on every Windows language. Before, on a
  non-English Windows other users of the PC could read it until LoopMedic locked it at its first start.

## 2.5.2 — 2026-12-05

A busy PC can no longer hold LoopMedic up, and setup explains a wrong download instead of failing.

- **Runs at high priority.** Windows starts scheduled tasks below normal priority, so a program using every
  CPU core (a game, a render, a big compile) could hold the watchdog up for 15–25 seconds at a time - just
  when the CPU runs hottest. LoopMedic now raises itself to High priority, and the installer creates its task
  at normal priority. It still uses only a sliver of CPU.
- **A busy PC is no longer mistaken for sleep.** A long gap between checks used to be taken for sleep, which
  restarted the pump and heat timers and added 20 s to settle, so a real trip during a busy spell could come
  30+ s late. LoopMedic now asks Windows how long the PC actually slept; a busy-PC gap keeps every timer
  running. The log says which it was ("Woke up from sleep" or "the PC was too busy to run LoopMedic").
- **Setup spots GitHub's source-code download.** The green "Code > Download ZIP" button gives the source
  without the sensor library, and setup then failed at every step. It now says so, nothing is installed, and
  it offers to open the Releases page.
- **Setup stops cleanly on an error.** A failed build stops at step 1 with the reason, and any other error
  shows a plain message instead of .NET's "Unhandled exception" box (whose Continue button let setup carry
  on into more errors).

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

GUI setup wizard, ntfy & Discord webhook alerts, and dead case-fan warnings with auto-learning zero-RPM curves.

- **GUI setup wizard (`Setup-Gui.ps1`).** Step-by-step Carbon dark WinForms wizard with the Pulse Shield
  logo, live fastest-first motherboard fan list, CPU limit picker, optional alert setup + test button, and
  70-second safe test before install (`-Cli` remains available).
- **ntfy & Discord alerts.** Added outbound `ntfy` mobile push (`https://ntfy.sh` or custom server) and
  Discord webhook support to `mail.json`, encrypted with DPAPI alongside SMTP email. Tray menu:
  **Send a test alert**.
- **Dead case-fan warning & zero-RPM learning.** Case fans that drop to `0 rpm` no longer vanish:
  healthy idle / learned zero-RPM headers show **Idle** next to the track bar; unexpected stops (or
  headers staying at `0 rpm` during the 2–3 day learning window) warn in amber **0 rpm STOPPED** with an
  **"It's meant to be off"** mute link (warning only, never trips).
- **Automated setup tests** added to `windows/tests/run-tests.py`.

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

- Fixed: sensor errors can no longer stop protection quietly. Each sensor device is read on its own, so one
  flaky device can't block the others; a device that fails reads as "not responding", never as its old value.
  The tray keeps getting a status (DEGRADED) instead of going stale. You now get the NOT PROTECTING email
  when no sensor at all has answered for 30 s, or when the watchdog has had to be restarted 5 times in an
  hour. "Protecting again" is sent once protection has been fine for 2 minutes (so a crash loop can't send
  the two emails back and forth).

- Fixed: after LoopMedic restarts itself (a crash, a freeze or an update), it remembers that the pump
  already spun this boot. Before, a pump that died and then a restart meant the normal pump trip didn't come
  back - the pump was treated as "never spun since boot" (only the CPU trip and the stricter never-spun rule
  were left). Kept in pump-seen.json, for this boot and this pump sensor only.

- Security: the installer only uses C:\ProgramData\LoopMedic if an administrator (or SYSTEM) owns it.
  Standard users can create folders in ProgramData, and whoever owns a folder can change its permissions,
  so a folder made before LoopMedic was installed could later have had its program swapped. Such a folder
  (or a link in its place) is now moved aside as `LoopMedic.untrusted-<date>` - kept, never deleted - and a
  fresh one is made. The folder is also locked down before any file is copied in, and setup / the updater
  don't take settings from a folder they can't trust.

- Hardening: uninstall removes links (junctions, symlinks) inside the install folder as links before deleting
  it, and if the folder itself is a link only the link is removed - so it can never delete what a link points
  at, whatever PowerShell version runs it. (Not a known bug: Windows PowerShell 5.1 already doesn't follow them.)

- Security: the watchdog (SYSTEM) no longer writes into the control folder, the one folder normal users can
  change. Its own "power off now" (CPU got hotter during a countdown) now goes in the admin-only install
  folder, so a user can't redirect that write by swapping the control folder for a link. The control folder's
  permissions are also narrower: users can create and change files in it, but not delete, rename or
  re-attribute the folder itself (updates fix this on existing installs).

- Fixed: a hand-edited CPU limit can no longer switch the CPU trip off or cause a power-off loop. The
  watchdog keeps CpuMaxTempC between 60 C and the CPU's own max temperature (TjMax from cpu-limits.json;
  105 C for a CPU that isn't listed), and logs when it changes a value. Above TjMax the CPU throttles before
  it gets there, so the trip could never fire; a very low value powered off an idle PC at every boot.

- Fixed: a failed update can no longer leave the PC unwatched. The new version is copied in next to the old
  one first (and every file checked), and only then is the old watchdog stopped. If anything fails after
  that - a copy (antivirus, a full disk), the task, or the new watchdog not reporting in within 60 s - the
  previous version is put back and started again, and the update window says so. The previous version is
  kept in `update-previous\` until the next update. A tray app that doesn't check in after an update is
  reported (protection doesn't depend on it).

- Tray and watchdog now check they're the same version. The tray names its version when it checks in; a
  tray of another version (an update replaced the files, but an old copy kept running - say in another
  user's session) is logged once and doesn't count as "the tray is there", so a power-off also shows the
  plain Windows message. That tray restarts itself on the new file (never during a countdown), or says once
  that it needs a sign-out if its file is old too.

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
- Docs: the mail password note now says plainly what the encryption does and doesn't do: any program on
  this PC can decrypt it, so what really protects it is mail.json's admin-only permissions.

- Release safety: a second, offline backup release key is built into the service, the tray and Linux, so a
  new release can still be trusted if the main key is ever lost or leaked. Both key fingerprints are
  published in the READMEs. The release builder now pins the SHA-256 of every bundled third-party file and
  refuses a changed one.
- Docs: "only reads sensors" explained - no setting is changed, but the sensor driver does write the chip's
  index/bank registers to read it.

## 2.4.0 — 2026-11-29

- **Easier setup.** All the questions come first; the last one is "Run the safe test and install?", and
  after that setup runs to the end on its own. The fan list is live (speeds update every second, fastest on
  top), so you can change the pump speed in your cooler app and see which number moves. The CPU limit
  question is plainer ("Press Enter for 85, type your own limit..."), and 80, 80c and 80 c all work.
- Fixed: when setup had no suggested pump, pressing Enter alone at "Which number is your pump?" quietly
  chose 0 (temperature only). It now asks again.
- **Power-off log.** LoopMedic keeps the last ~5 minutes of pump speed, CPU temperature and CPU load (one
  reading every ~2 s, in memory) and saves them to disk every 60 s, every 10 s while something is wrong, and
  at once when it starts a power-off. After the PC comes back, tray > **Last power-off log** (or **View log**
  in the panel) shows both graphs with the trip and warning lines, where it went wrong, and the last log
  lines. The power-off email now includes the last minute of readings. Saving is done off the protection
  loop; a disk problem is logged once an hour and never affects protection.
- **Unexpected shutdowns.** If the PC went off without a normal shutdown (a crash, a power cut, a reset or the
  power button), the next start says so once (notification + panel note for a day) with a plain verdict from
  the saved readings: heat/cooler likely, probably not heat, not clear, or not enough data.
  On Windows this comes from Windows' own records for that boot (Kernel-Power 41, EventLog 6008, a blue
  screen 1001), so a normal shutdown, a restart or Fast Startup never cause a false alarm, and it can tell a
  blue screen, the power button and a sudden power cut apart.
- **Monthly checkup.** Right after the monthly self-test, a six-line report on the last month: protected the
  whole time (or how long it was paused / not watching / not running), power-offs, warnings, self-test, the
  hottest CPU and the slowest pump. Tray > **Last checkup**; a notification only when it needs a look. Email
  is opt-in: `"MonthlyCheckup": true` in mail.json (setup asks when you set up email).
- **Graphics card in the tray (view only).** A one-line GPU row under the CPU: temperature, hot spot and fan,
  with a small graph. Read only while the panel is open, every 2 s, by the tray (never the protection
  service). It never trips, warns or changes anything. Tray > **Show graphics card** turns it off; it's off by
  default on laptops.
  Uses the bundled LibreHardwareMonitor with only the graphics-card part switched on.
- **"NOT PROTECTING" email.** If LoopMedic can't protect the PC at all (a missing sensor driver, a broken config.json),
  it now emails you once per boot (it used to show only in the tray), and "Protecting again" once it's fixed.
- **Timing settings are range-checked by the service too.** A hand-edited config.json can no longer switch a
  trip off by making it wait for hours (e.g. `"CpuHotSeconds": 999999`). The slow end is capped at the same
  ranges setup accepts; a quicker trip is never changed. Anything outside is logged.
- **Pause is capped at 30 minutes**, as the tray and the docs say (the service used to accept up to 2 hours).
- **A damaged record file can't stop protection.** A damaged power-off log or checkup file is kept as `.bad`
  and started fresh; damaged early-warning records are skipped.
- While LoopMedic can't protect, the same error is written to the log and Event Viewer once an hour instead
  of every 30 s.
- The download is smaller: LibreHardwareMonitor's window-app files (OxyPlot, Aga.Controls, TaskScheduler)
  are no longer included; LoopMedic never used them. THIRD-PARTY-NOTICES.txt now lists every bundled library
  with its license, and the full license texts are in `licenses\`.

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
  LoopMedic.exe (admin-only folder): it copies the package into an admin-only staging folder, checks the
  signature again there, refuses a version that isn't newer, and runs the new installer from there with only
  Windows' own PowerShell modules. `-AllowDowngrade` on `Update-LoopMedic.ps1` for a deliberate rollback;
  Install.bat from an older release still works. (This update itself still installs the old way.)
- **Tray:** empty fan headers (0 rpm) are no longer listed; the byline reads "by Jake".
- **Docs:** honest headline (powers off instead of letting the CPU sit at its thermal limit unnoticed).

## 2.3.1 — 2026-11-27

- **Two new themes.** Tray right-click > Themes: **Neon Dark** (hot magenta pump, neon cyan CPU) and
  **Neon Light** (magenta pump, electric violet CPU, neon orange for the other fans, on white).
- **Atomic** now uses yellow for the pump and CPU readings, both graphs and the pump bar; the other fans are
  grey, so the pump stands out. The "Update now" button follows the theme.
- The README now says plainly that LoopMedic works with AIO / water coolers and air coolers.

## 2.3.0 — 2026-11-27

- **Air coolers.** Setup asks what cools your CPU. With an air cooler, the CPU fan takes the pump's place:
  same rules, "CPU fan" instead of "pump" everywhere. A fan that stops at idle (zero RPM) is refused with advice.
- **Email alerts (optional).** Through your own SMTP server: powering off (as the countdown starts), back on
  after a power-off, a cancelled power-off, a warning starting or clearing, a failed self-test. Set up in
  setup (step 5/6) or later in `C:\ProgramData\LoopMedic\mail.json`; changes apply within seconds, no restart. The password is
  encrypted on the PC (Windows DPAPI) and the file is admin-only. Sending runs in the background, so a dead mail server never delays a power-off.
  Port 587 (STARTTLS) or 25; 465 isn't supported. Tray: **Send a test email**.
- **Early warning - EXPERIMENTAL, off unless you turn it on in setup.** Learns the pump's normal speed over
  5 days (per CPU-load band), then warns once (a Windows notification, a log line, an email if set up) if it runs 12% slower
  over 3 days. Never a power-off. Only briefly tested so far. Tray: **Relearn normal pump speed**.
- **Themes.** Tray right-click > Themes: Stealth (default), Atomic, Dark Side, Ice. Status colours (green
  ARMED / Live, orange warnings, red alarms) are the same in every theme.
- **Quieter log.** One-reading pump glitches are counted in the hourly line instead of one line each.

## 2.2.0 — 2026-11-25

**Renamed: PumpGuard is now LoopMedic.** Installing 2.2 removes an old PumpGuard install (task or service, tray, event source) and keeps its log, settings and self-test records.

**Trips**
- The pump trip fires only when the pump has **stopped** (≤ `PumpStoppedRpm`, 150 by default).
  A pump that is merely slow (below `PumpMinRpm`, 500) raises a warning (DEGRADED, event 1040) and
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
- The watchdog recreates a missing `control\` folder (Users: modify) at start, so the tray can always check in.
- Sleep no longer looks like a hang: the supervisor notices the PC was asleep and gives the watchdog a
  fresh 30 s instead of restarting it (found in the real sleep/resume test).
- The watchdog is now a compiled exe (`LoopMedic.exe`, .NET Framework 4, no install needed) in place of the
  PowerShell scripts. A supervisor process restarts a crashed worker within 2 s and a frozen one within
  30 s. The scheduled task (restart after 1 min plus a 5-minute "is it running?" trigger) is the second line.
- Start-up self-check: the CPU temperature is plausible (10–100 °C) and the power-off privilege can be
  enabled.
- Monthly self-test: the power-off helper runs in dry-run mode and proves the privilege path. A failure
  shows DEGRADED with a notification and is retried daily.
- `last-poweroff.json` is written (write-through) just before a forced power-off. The next start logs it
  and raises event 1050, and the tray shows "LoopMedic powered off this PC" once.
- Event Viewer: Application log, source `LoopMedic`, IDs 1000–1050 (see README).
- Memory use dropped from about 82 MB to about 53 MB (watchdog and tray together).

**Setup**
- CPU limit suggested from `cpu-limits.json`, with a picker for the CPU family.
- The likely pump header is pre-selected. Setup warns when no header spins at pump speeds (a USB-only AIO
  → temperature-only protection).
- The safe test runs the exe in a temporary folder.

**Tray**
- **Updates:** click the version number at the top of the panel to check GitHub for a newer release. If there is one,
  a window shows what's new; **Update now** downloads it, checks its RSA signature against the release key built into
  the tray (a changed download is refused), and installs it with your settings kept. The new tray says "updated" once.
  Nothing checks in the background.
- Notifications are real Windows notifications now: they stay in the notification center, and the
  "LoopMedic powered off this PC" one stays on screen until dismissed (falls back to a tray balloon).
- The trip alarm opens near the top of the screen, so Windows' own "You're about to be signed out" box
  (the backup shutdown, always in the middle) doesn't cover it.
- The power-off notice and the amber "last power-off" line clear after 24 hours (was 7 days).
- Each power-off is announced once, even with a second (test) tray running.
- The pump graph keeps headroom of 10% of the speed above and below the line, so the sensor's normal
  one-reading wiggles (a few %) show as small ticks instead of filling the graph. Every reading is still shown.

**Docs and tests**
- README: no-warranty notice, pump-reading accuracy and cable-routing warning, layers of protection and
  BIOS settings, Event Viewer IDs, "why did my PC turn off?".
- `tests/run-tests.py`: 24 scenarios against fake sensors (no hardware, nothing powers off).
- License: PolyForm Noncommercial 1.0.0.

## 2.1.1 — 2026-11-24
- Tray: one failed status read no longer flashes "protection off" then "on". It keeps the last good status
  and only notifies once a change has lasted 5 s.
- Tray "Live" indicator: Live ≤ 10 s, Waiting 10–20 s, Offline > 20 s.
- Log: "Pump jump" lines (> 15 % change between checks) and "Stalled" lines (no check for ≥ 10 s), each capped
  at 20 per hour.

## 2.1 — 2026-11-24
- DEGRADED state, cool-CPU grace period (60 s while the CPU is below 60 °C), tray app with panel and pop-up,
  pause capped at 2 hours, monotonic clock for all durations.
