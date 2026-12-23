==========================================================================
  LOOPMEDIC 2.5
  by Jake

  Powers your PC off if your CPU cooler (AIO pump or air cooler fan)
  stops, instead of letting the CPU sit at its thermal limit unnoticed.
==========================================================================

  PLEASE READ: NO WARRANTY
  LoopMedic is an EXTRA layer of protection, not a replacement for the
  ones your PC already has (see "LAYERS OF PROTECTION" below). It can
  miss a failure, and it can power your PC off when nothing is wrong.
  We aren't saving anyone's hardware - we're adding one more layer on top
  of the ones you should already have. Use it at your own risk; the
  authors accept no liability for damage, lost work or lost data
  (see LICENSE.md).

  THE POWER-OFF IS IMMEDIATE: programs close at once and unsaved work is
  lost. You get a 30-second countdown first (5 seconds if the CPU is
  already over its limit), and you can cancel it.

It runs quietly in the background from startup. Every 2 seconds it reads:
  - the pump speed, from the motherboard header the pump's speed cable
    plugs into
  - the CPU temperature

  When...                              for...   then...
  -----------------------------------  -------  --------------------------
  the pump has STOPPED                 10 sec   an alarm pops up with a
  (150 rpm or less)                             30 sec countdown; if you
                                                don't choose, the PC
                                                powers off
                                                (5 sec if the CPU is
                                                already over its limit)
  the CPU is at or above its limit     30 sec   same
                                       (60 sec
                                       on some
                                       chips)
  the pump is SLOWER than usual        10 sec   a warning only - the PC
  (under 500 rpm, but spinning)                 is NOT powered off for
                                                this; the CPU limit above
                                                still covers you
  the CPU runs HOT while nearly       30 sec   a quiet note in the tray
  idle (within 10 C of its limit                panel only - no pop-up,
  at 10 % load or less)                         no email (check the cooler)

A shield icon in the system tray shows it's working, with live pump,
CPU and fan readings.

AIR COOLER? Setup asks what cools your CPU. With an air cooler, the CPU
fan takes the pump's place: same rules, "CPU fan" instead of "pump".

EARLY WARNING (EXPERIMENTAL, off unless you turn it on in setup):
LoopMedic learns your pump's normal speed (about 5 days), then warns you
if it slowly runs slower - pumps often do that as they wear out. A
Windows notification and a log line, never a power-off. Only briefly
tested so far, so it may give false warnings.

ALERTS (optional): LoopMedic can message you when it powers the PC off,
when it's back on, when a warning starts or clears, if its self-test
fails, and if it can't protect the PC at all (for example a missing
sensor driver). By phone notification (the free ntfy app), Discord or
email. See "ALERTS" below.

It doesn't touch your cooler's app (NZXT CAM, iCUE, etc.); that keeps
working as normal. LoopMedic only READS sensors; it never changes a fan
or pump speed. ("Only reads" means no setting is changed. To read the
sensors, the PawnIO driver does briefly write the sensor chip's index and
bank registers - that's how those chips are read, and why monitoring
tools share a lock so they don't get in each other's way.)


--------------------------------------------------------------------------
BEFORE YOU START
--------------------------------------------------------------------------

* Windows 10 or 11. Everything else is in this folder.

* Your pump's speed cable should be plugged into the motherboard.
  Most AIOs have a small 3-pin lead for this, going to a header labelled
  PUMP, AIO_PUMP, W_PUMP or CPU_FAN.
  If your pump only reports its speed over USB to its own app, LoopMedic
  can only use the CPU temperature check (setup spots this and tells you).

* Extract the zip first: right-click LoopMedic.zip > Extract All, then
  open the new folder. Setup can't run from inside the zip.
  Put it somewhere permanent (e.g. Documents\LoopMedic).

* Windows may show "Windows protected your PC", because LoopMedic isn't
  signed with a paid Windows certificate. Click "More info" > "Run
  anyway". To avoid that message: before extracting, right-click the zip
  > Properties > tick "Unblock" > OK.


--------------------------------------------------------------------------
INSTALL (about 3 minutes)
--------------------------------------------------------------------------

1. Double-click Install.bat and click Yes on the admin prompt.

2. Follow the 6 steps in the window:

   Step 1 - Getting ready. Builds LoopMedic from its source code (with
            the compiler built into Windows, about 10 seconds) and checks
            the sensor driver. If PawnIO is missing, press the button to
            install it.
            - PawnIO is a small, signed, open-source driver from
              https://pawnio.eu, the one LibreHardwareMonitor and
              FanControl use.
            - Its official installer is included, so no internet is
              needed. Setup checks its digital signature first.
            - If Windows asks for a restart, restart and run Install.bat
              again.
            Had LoopMedic before? Setup shows your settings and asks
            whether to keep them.

   Step 2 - What cools your CPU: a liquid cooler (AIO or custom loop) or
            an air cooler.

   Step 3 - Pick your pump (or CPU fan) from a list with live speeds,
            fastest on top. Nothing is picked for you. The fastest one is
            often a case fan, so check: change the pump speed in your
            cooler app and watch which number moves.
            Not in the list? Tick the box under it, and LoopMedic watches
            the CPU temperature only.
            A CPU fan that stops at idle ("zero RPM" / fan stop in the
            BIOS) can't be watched - setup tells you.
            Some ASUS boards: if a fan is plugged into CPU_OPT, setup
            says that checking it can cause stutter, and asks what to do.

   Step 4 - The CPU temperature limit, suggested for YOUR chip. Leave it
            if you're not sure.
            - Most chips: 5 C under the maker's maximum, for 30 seconds.
            - Ryzen 7000/9000 (non-X3D) and Intel 12th gen and newer are
              designed to run right at their maximum under heavy load, so
              for those it's the maximum itself, for 60 seconds.
            - A CPU that isn't in the list gets a safe 95 C.
            The temperature check can't be turned off: it's the backup
            for everything the pump check can't see.
            The experimental early warning (see below) is here too.

   Step 5 - Alerts, optional: phone (ntfy), Discord or email. To skip,
            leave the boxes empty and press Next. "Send test alert"
            checks that they arrive.

   Step 6 - Shows what you chose, then "Test & Install". The test
            pretends the pump has stopped and checks that LoopMedic
            reacts; nothing powers off. If it fails, nothing is
            installed. It takes about a minute or two.

  You can close the window at any time before the install itself starts,
  and nothing is changed.
  Prefer text? Open PowerShell as administrator in this folder and run:
  powershell -ExecutionPolicy Bypass -File Setup-LoopMedic.ps1 -Cli

You're done. It now starts with Windows.

  NOT SURE WHICH SENSOR IS THE PUMP?
  The list in step 3 is live: change the pump speed in your cooler app
  while it's on screen and the number that moves is your pump.
  (Watch-Pump.bat shows the same live list on its own, any time.)


--------------------------------------------------------------------------
THE TRAY ICON
--------------------------------------------------------------------------

Look for the shield in the system tray (bottom right; it may be hidden
under the ^ arrow - drag it onto the taskbar to keep it visible).

  Shield colour          Meaning
  ---------------------  ----------------------------------------------
  green, tick            ARMED - all good, protecting
  orange, !              WATCHING - pump stopped or CPU hot, counting
  red, !                 TRIPPED - power-off countdown running
  orange, ?              DEGRADED - protection is weaker, or the pump is
                         slower than usual. The panel says what; a
                         Windows notification pops up too.
  blue, T                TEST, or STARTING (first 20 sec after boot)
  grey, II               PAUSED - pump check off, CPU backstop still on
                         at the CPU's max (max 30 min, resumes by itself)
  dark grey, ?           OFFLINE - no data for 20+ sec

  Hover        one-line summary
  Left-click   panel:
                 - pump + CPU with 10-minute graphs
                 - what trips (pump stopped / CPU limit) and what only
                   warns (slow pump), and your CPU headroom
                 - today's CPU peak and lowest pump speed
                 - the last self-test result
                 - every fan with a speed bar (pump in green)
                 - your graphics card (temperature, hot spot, fan) under
                   the CPU - view only, never trips or warns
                 - after a power-off: a note with "View log"; after a
                   monthly checkup: a line with "View"
                 - buttons: Pause 30 min / Run test / Open log
                 - bottom-left dot: Live (green), Waiting for sensors
                   (orange, 10-20 sec old), Offline (20+ sec)
  Right-click  the same actions, plus:
                 - Last power-off log, Last checkup
                 - Save sensor report: a text file on your desktop with
                   every sensor reading (no user or PC name in it)
                 - Show graphics card (off by default on laptops)
                 - Themes: Carbon (default, monochrome silver), Stealth
                   (emerald and violet), Atomic (navy and hazard gold),
                   Dark Side (rose-magenta and steel), Neon Dark
                   (cyan and magenta), Neon Light (cobalt and berry
                   on white), Ice (blue-teal and sapphire on white).
                   Status colours never change: green ARMED / Live,
                   orange warnings, red alarms.
                 - Relearn normal pump speed (only with the early
                   warning on, see EARLY WARNING)
                 - Send a test alert (only once alerts are on)
                 - Exit tray icon (only hides the icon - protection
                   keeps running)

UPDATES: click the version number (e.g. "v2.5.6") at the top of the panel.
It turns blue when you point at it. LoopMedic asks GitHub for the newest
version and either says you're up to date or shows what's new with an
"Update now" button. Update now downloads it, checks it is genuinely
signed by the author (a changed or fake download is refused), then asks
for admin permission and installs it. Your settings are kept. Nothing
checks for updates by itself.
Release signing keys (SHA-256 of the key's modulus) - only these two:
  main:   D2DD 9D2B 5A05 B6CF E1DE 1FF4 E5D7 B3D9 0F10 8D8C 0394 70A7 F1CD BA84 76E2 D6FC
  backup: F39B 6717 DC87 ACB9 DBAD 67A7 C362 B5C0 98A3 1F5A 18AD F417 99BE 77DD 295F 872D

TRY IT: right-click the shield > Run test. A blue TEST alarm shows what a
real trip looks like. Nothing powers off.


--------------------------------------------------------------------------
CHECK IT'S WORKING
--------------------------------------------------------------------------

Easiest: the shield is green and the panel says "Live".

Or open PowerShell and run these two commands:

    Get-ScheduledTask LoopMedic | Select-Object TaskName, State
    Get-Content C:\ProgramData\LoopMedic\loopmedic.log -Tail 20

You want "State: Running" and a log that says "ARMED" and
"Start-up self-check: OK". After that it adds one "OK" line per hour with
the hottest CPU temperature and the slowest and fastest pump speed.

It checks itself, too:
  - At every start: the CPU temperature reads something sensible
    (10-100 C) and Windows lets it power the PC off.
  - Once a month: it runs its power-off helper in a "pretend" mode to
    prove the power-off path still works.
  If either fails, the shield turns orange (DEGRADED) and you get a
  notification. Run Install.bat again to fix it.

EVENT VIEWER: LoopMedic also writes important moments to Windows' own
log: Event Viewer > Windows Logs > Application, source "LoopMedic".

  Event ID   Meaning
  --------   ------------------------------------------------------------
  1000       Started
  1001       Protection reduced (DEGRADED) - the message says why
  1002       Protection back to normal
  1010       TRIPPED - power-off countdown started
  1011       Countdown cancelled
  1012       Powering off now
  1013       Test trip (from "Run test")
  1020/1021  Self-test OK / FAILED
  1030       The watchdog was restarted (it crashed or froze)
  1040       Pump slower than usual (warning only)
  1050       "LoopMedic powered off this PC" - read at the next start

  After a power-off, 1010 and 1012 are usually MISSING. Windows keeps the
  newest Event Viewer entries in memory and loses the last half minute or
  so when the power is cut - nothing a program can do about it (tested).
  1050 is the one to look for: it's written after the restart, from
  LoopMedic's own record, which is saved to disk before the power-off.
  loopmedic.log has every line too.

POWER-OFF LOG. LoopMedic keeps the last ~5 minutes of pump speed, CPU
temperature and CPU load and saves them every 60 s (every 10 s while
something is wrong, and at once when it starts a power-off). After the PC
comes back: right-click the shield > Last power-off log, or "View log" in
the panel - both graphs, where it went wrong and the last log lines. The
power-off email includes the last minute of readings too.

If the PC went off WITHOUT a normal shutdown, the next start says so once
- "This PC powered off unexpectedly" - using Windows' own records for that
boot (a blue screen, the power button held down, or a sudden power cut /
reset), with a verdict from LoopMedic's readings: heat or the cooler
likely, probably not heat, not clear, or not enough data. It also says
whether Windows recorded a hardware error (processor, memory, or a PCI
Express device such as the graphics card). "Nothing recorded" doesn't rule
out a power cut or a failing power supply. A normal shutdown, restart or
Fast Startup never shows this.

MONTHLY CHECKUP. Right after the monthly self-test: six lines on the last
month (protected the whole time?, power-offs, warnings, self-test, hottest
CPU, slowest pump). Right-click > Last checkup; a notification only if it
needs a look.

Other lines you may see in the log (none of them powers anything off):
  OK ... 3 one-reading pump glitches ignored   (in the hourly line)
               single bad readings (see PUMP READINGS below)
  EARLY WARNING: ...   only with the experimental early warning on
  Mail: ...            alerts: settings loaded, sent, or why not
  Pump jump: 2400 -> 3600 rpm (confirmed by the next reading)
               the pump really did speed up (your cooler app changed it)
  Stalled: no check for 12 s
               LoopMedic fell behind (checks normally land every 2 sec).
               Once in a while is fine; lots of them = tell whoever set
               this up.


--------------------------------------------------------------------------
PUMP READINGS: WHAT THE NUMBER REALLY MEANS
--------------------------------------------------------------------------

* THE RPM IS AN ESTIMATE. Your pump's speed wire sends a few electrical
  pulses per turn, and the motherboard converts that into rpm assuming
  the usual 2 pulses per turn. Some pumps send a different number, and
  some AIOs make up the signal in their own controller. So the rpm
  LoopMedic shows can be different from your cooler app (NZXT CAM,
  iCUE...) - both can be steady and still disagree. We can't correct
  this for every pump without measuring each one.

  That's why LoopMedic only POWERS OFF when the pump reads as STOPPED
  (150 rpm or less) - a stopped pump reads near zero whatever the
  conversion. "Slower than usual" (under 500 rpm) is only a warning, so
  a pump in a quiet / eco mode that really spins at 700 rpm but reads
  400 will not power your PC off. If a pump is spinning but not moving
  enough coolant, the CPU temperature limit is what catches it.

* CABLE ROUTING CAN CAUSE BAD READINGS. The pump's speed wire is thin
  and unshielded. Run next to power cables (the 24-pin, CPU 8-pin or GPU
  power cables) it can pick up electrical noise that looks like extra
  pulses. On one tester's PC, about 1 reading in 30 came back at roughly
  double the real speed under heavy load - the pump itself was fine.
  If your log shows lots of "Pump jump" lines, try routing the pump's
  speed wire away from power cables.

  How LoopMedic handles it: a sudden JUMP UP is only believed if the
  next reading agrees. A single odd reading is ignored and counted in
  the hourly "OK" line ("N one-reading pump glitches ignored"). A DROP
  always counts straight away, so noise can never hide a pump that has
  stopped. The panel shows what LoopMedic believes; real jumps are
  logged so you can see them.


--------------------------------------------------------------------------
IF IT EVER FIRES
--------------------------------------------------------------------------

An alarm near the top of the screen says "PUMP FAILURE DETECTED" or
"CPU TEMPERATURE LIMIT REACHED" and counts down 30 seconds:

  [Shut down now]     cuts power immediately
  [Cancel shutdown]   false alarm? stops it; LoopMedic re-arms in 2 min
  (no choice)         the PC powers off when the timer runs out

HOTTER = FASTER: if the CPU is already over its limit when the pump
stops, the countdown is 5 seconds instead of 30. If the CPU gets that hot
DURING a countdown (5 C over the limit for a CPU alarm), LoopMedic
doesn't wait for the timer and powers off after 5 seconds.

The power-off is FORCED, like holding the power button: it does not wait
for apps, does not save open work, and skips "Working on updates" - the
point is to protect the hardware. Then CHECK YOUR PUMP before using the
PC hard again.

The power-off comes from the background watchdog, not the tray app - so
even if the tray icon was closed, the PC still powers off. Windows' own
shutdown timer is set as a backup too: that's the "You're about to be
signed out" box in the middle of the screen. Clicking its "Close" only
hides it - it doesn't cancel or speed anything up. [Cancel shutdown] in
LoopMedic's alarm cancels both.
If the tray app isn't running, a plain Windows message box with an OK
button shows the warning instead.

If the CPU is cool (under 60 C) when the pump stops, LoopMedic waits up
to 60 seconds instead of 10 (a cooler firmware update can stop the pump
briefly). As soon as the CPU warms past 60 C, the normal 10 seconds apply.

  "WHY DID MY PC TURN OFF?"
  If LoopMedic powered your PC off, it says so the next time you sign in:
  a notification "LoopMedic powered off this PC" with the time and the
  reason (it stays on screen until you dismiss it, then in the
  notification center), an orange line in the panel for 24 hours, event
  1050 in Event Viewer, and the full story in loopmedic.log.
  No notification = it wasn't LoopMedic (look in Event Viewer > System
  for event 6008 "unexpected shutdown" or "Kernel-Power" instead).


--------------------------------------------------------------------------
LAYERS OF PROTECTION (LoopMedic is only one)
--------------------------------------------------------------------------

Your PC already has safety layers. LoopMedic sits on top of them:

  1. THE CPU ITSELF. Every modern CPU slows down (throttles) when it
     reaches its maximum temperature, and cuts its own power if it goes
     far past it. This works even if Windows has frozen. It's the last
     line of defence - it stops the chip dying, but running hot over and
     over isn't good for it.

  2. YOUR MOTHERBOARD (BIOS). Worth five minutes in the BIOS (names vary
     by brand - look in the "Hardware Monitor", "Fan" or "Smart Fan"
     section):
       - Set the pump's header to full speed / "Pump" mode, so it never
         slows to a stop on its own.
       - Turn on the fan-fail warning for the pump header ("CPU Fan Fail
         Warning", "Fan Speed Low Limit"...). It beeps or warns at boot
         if the pump isn't spinning.
       - If your board has a "shutdown temperature" or "CPU over
         temperature protection" setting, turn it on.
     These work before Windows starts and while it's frozen.

  3. LOOPMEDIC. Watches from inside Windows, so it can warn you, count
     down, let you cancel, explain what happened, and keep a log. It
     only works while Windows is running.

  4. YOU. Glance at the shield now and then, listen to your pump, and
     keep your cooler maker's software and firmware up to date.

What LoopMedic can't do:
  - help while the PC is asleep, booting, or frozen solid (layers 1 + 2
    cover that)
  - see a pump that spins but moves no coolant (air lock, blockage,
    leak) - only the CPU temperature limit catches that
  - see a pump that reports its speed only over USB (temperature only)


--------------------------------------------------------------------------
BEFORE YOU UPDATE OR TINKER
--------------------------------------------------------------------------

Click the shield > Pause 30 min first if you are about to:
  * update your cooler's firmware (NZXT CAM, iCUE, Lian Li L-Connect...)
  * run fan calibration / auto-tuning (ASUS Fan Xpert, FanControl,
    MSI Center...) - these spin headers down to 0 on purpose
  * update the BIOS, or change fan curves in it

After any of these, plus big Windows feature updates, or installing /
removing other hardware-monitor apps (FanControl, HWiNFO, OpenRGB,
Armoury Crate...): check the shield is GREEN and the panel says "Live".
Orange "?" or a notification = run Install.bat again.

Updating LoopMedic itself: click the version number in the panel (see
THE TRAY ICON). By hand: unzip the new LoopMedic.zip and run Install.bat.


--------------------------------------------------------------------------
EARLY WARNING: A PUMP SLOWING DOWN  (EXPERIMENTAL)
--------------------------------------------------------------------------

Off unless you turned it on in setup (step 4). It has only been briefly
tested: treat a warning as "worth a look", not as proof of a bad pump.
A pump that follows the liquid temperature can also run slower in a
colder room, which can look like wear.

Pumps usually wear out slowly before they stop. Three times an hour
LoopMedic saves a "health sample": the middle value of about 600 pump
readings, kept apart by how busy the CPU was (light / medium / heavy),
so like is compared with like. Only normal running counts: not the
first 5 minutes after start or waking, not while paused or alarming.

* The first 5 days set your pump's NORMAL speed.
* After that (from day 8), if the last 3 days run 12% or more slower,
  you get ONE Windows notification (it stays in the notification
  center) and an "EARLY WARNING" line in the log - plus an alert if
  you set those up. It repeats after a week, or sooner if it gets
  5% worse. It is never a power-off and never shows in the panel.
* Running FASTER than normal warns too: a pump with air in it or low
  coolant often spins faster. Changed the pump speed on purpose (a new
  curve in your cooler app)? Right-click the shield > Relearn normal
  pump speed.

The samples are in health-samples.jsonl (60 days kept) next to the log.


--------------------------------------------------------------------------
ALERTS (optional): PHONE, DISCORD, EMAIL
--------------------------------------------------------------------------

LoopMedic can message you about:
  - POWERING OFF (sent as the countdown starts)
  - back on after LoopMedic powered the PC off
  - a power-off cancelled at the PC
  - a warning starting (incl. the early warning) and clearing
  - the monthly self-test failing
  - LoopMedic not being able to protect the PC
Alerts are the only thing LoopMedic sends out by itself, and only if you
set them up. (It also contacts GitHub, but only when you click the
version number to check for an update.) Sending happens in the
background: a slow or broken server can never delay a power-off.

Set them up in setup (step 5), or later by editing
  C:\ProgramData\LoopMedic\mail.json
in Notepad run as administrator (the file is admin-only). Save it and
LoopMedic picks it up within a few seconds - no restart.

  PHONE (ntfy, free): install the ntfy app and subscribe to a topic.
    "NtfyEnabled": true, "NtfyServer" ("https://ntfy.sh"), "NtfyTopic".
    Anyone who knows the topic can read it, so make it long and random
    (setup has a button for that).

  DISCORD: Server settings > Integrations > Webhooks > New webhook >
    Copy webhook URL.
    "DiscordEnabled": true, "DiscordWebhook".

  EMAIL, through your own mail server (SMTP):
    "Enabled": true, "Server", "Port" (587), "Security" ("starttls", or
    "none" for a local relay on port 25), "Username", "Password", "To".
    Port 465 (SSL) isn't supported - nearly every provider also offers
    587. Gmail, Outlook and most big providers need an APP PASSWORD, not
    your normal one. With "none", the username and password are never
    sent (they'd go unencrypted).

Type the password, topic and webhook as plain text: LoopMedic encrypts
them straight away, so a copy of the file is useless on another PC. On
this PC, though, any program can decrypt them - what really protects them
is that mail.json is admin-only.
If the file has a mistake, the log says so and the previous settings keep
working. Then right-click the shield > Send a test alert.
"MonthlyCheckup": true also emails the monthly checkup (subject "all good"
or "needs a look") - proof LoopMedic is running and email works.


--------------------------------------------------------------------------
CHANGE SETTINGS / REMOVE
--------------------------------------------------------------------------

* Different pump or limit: run Install.bat again. (If nothing changed on
  the PC it offers to keep your current settings - handy after an update
  of LoopMedic itself.)

* Fine-tuning: edit config.json in this folder, then run Install.bat.
  The settings are:
    PumpStoppedRpm (150)     at or below this = stopped = power off
    PumpMinRpm (500)         below this = "slower than usual" warning
    PumpFailSeconds (10)     how long the pump must be stopped
    CpuMaxTempC              your CPU limit. 0 or a silly value doesn't
                             turn it off - LoopMedic uses the table's
                             value for your CPU (or 95 C) instead.
    CpuHotSeconds (30)       how long the CPU must stay at the limit
    NeverSpunTripC (0)       pump read 0 since boot: power off anyway if
                             the CPU reaches this at light load (0 = the
                             limit minus 15 C)
    NeverSpunMaxLoad (25)    ...and the CPU is at most this % busy
    ShutdownDelaySeconds (30)      the alarm's countdown
    HotShutdownDelaySeconds (5)    the countdown when already too hot
    CoolerType ("aio")       "air" = watch the CPU fan instead of a pump
    HealthWarnPercent (12)   early warning: how much slower than normal
    HealthLearnDays (5)      early warning: days to learn the normal
    EarlyWarning (false)     the experimental early warning on / off

* Remove completely: double-click Uninstall.bat.

  !! MOVING THE PUMP CABLE TO ANOTHER HEADER?
  !! Run Install.bat again afterwards. Until then LoopMedic sees 0 rpm,
  !! shows DEGRADED and only watches the CPU temperature.

  !! NEW CPU?
  !! LoopMedic notices, switches to the table's limit for the new chip,
  !! and shows DEGRADED until you run Install.bat again to confirm.


--------------------------------------------------------------------------
WHAT'S IN THIS FOLDER
--------------------------------------------------------------------------

  Install.bat              Guided setup + install (run this)
  Uninstall.bat            Removes LoopMedic (and the tray icon)
  Watch-Pump.bat           Live fan speeds, to find your pump
  src\LoopMedic.cs         Source code: the watchdog + power-off helper
  tray\LoopMedicTray.cs    Source code: the tray icon app
  build.ps1                Builds both into bin\ (setup runs it for you)
  Setup-LoopMedic.ps1      \
  Setup-Gui.ps1             |
  Install-LoopMedic.ps1     > The scripts the .bat files run
  Watch-Pump.ps1           /
  Update-LoopMedic.ps1     Used by the tray's "Update now" (keeps settings)
  config.json              Your settings (written by setup)
  cpu-limits.json          The CPU temperature table
  lhm\                     LibreHardwareMonitor sensor library
  pawnio\                  Official PawnIO driver installer + its license
  THIRD-PARTY-NOTICES.txt  Licenses of the two parts above
  LICENSE.md               LoopMedic's license (free for personal,
                           non-commercial use)
  CHANGELOG.md             What changed in each version
  README.txt               This file

Once installed, the running copy lives in C:\ProgramData\LoopMedic
(admin-only), and you can delete or move this folder. Keep it if you
want to change settings or uninstall later.
