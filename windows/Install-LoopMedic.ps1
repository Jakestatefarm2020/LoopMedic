# LoopMedic by Jake, (c) 2026
# Run as admin.
#   Install-LoopMedic.ps1            install / update the watchdog + tray app and start them
#   Install-LoopMedic.ps1 -Uninstall stop and remove everything
# Looks for its files next to itself (release folder) or in bin\ (source folder, after build.ps1).
# -InstallDir / -TaskName exist only for the installer's own tests (a scratch folder and task); leave them alone.
param([switch]$Uninstall, [string]$LhmSource = '', [string]$InstallDir = 'C:\ProgramData\LoopMedic', [string]$TaskName = 'LoopMedic')
$ErrorActionPreference = 'Stop'
$Dest = $InstallDir
$Src = $PSScriptRoot
$Exe = Join-Path $Dest 'LoopMedic.exe'
$TrayExe = Join-Path $Dest 'LoopMedicTray.exe'
$RunKey = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run'

$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) { throw 'Run this as admin.' }

# The install folder must belong to an administrator (or SYSTEM). Standard users can create folders in ProgramData,
# and whoever owns a folder can always change its permissions - so a folder someone made before LoopMedic was
# installed could later get their own LoopMedic.exe, which the task runs as SYSTEM. Such a folder (or a link /
# junction in its place) is renamed aside, never used and never deleted through; a fresh one is made instead.
function Test-AdminSid([string]$Sid) {
    # Administrators, SYSTEM, TrustedInstaller - or an account in the local Administrators group (on many PCs a
    # folder an admin makes is owned by their own account, not by the group).
    if ($Sid -in 'S-1-5-32-544', 'S-1-5-18', 'S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464') { return $true }
    try {
        foreach ($m in @(([ADSI]'WinNT://./Administrators,group').psbase.Invoke('Members'))) {
            $bytes = $m.GetType().InvokeMember('objectSid', 'GetProperty', $null, $m, $null)
            if ((New-Object Security.Principal.SecurityIdentifier($bytes, 0)).Value -eq $Sid) { return $true }
        }
    } catch { }
    return $false
}
function Test-TrustedFolder([string]$Path) {
    try {
        $item = Get-Item -LiteralPath $Path -Force -ErrorAction Stop
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { return $false }
        return (Test-AdminSid (Get-Acl -LiteralPath $Path).GetOwner([Security.Principal.SecurityIdentifier]).Value)
    } catch { return $false }
}
function Initialize-InstallFolder {
    if ((Test-Path -LiteralPath $Dest) -and -not (Test-TrustedFolder $Dest)) {
        $aside = "$Dest.untrusted-" + (Get-Date -Format 'yyyyMMdd-HHmmss')
        Rename-Item -LiteralPath $Dest -NewName (Split-Path $aside -Leaf)
        Write-Host "$Dest wasn't made by an administrator - moved it aside to $aside and starting a fresh folder (re-run setup if your settings were in it)."
    }
    if (-not (Test-Path -LiteralPath $Dest)) { New-Item -ItemType Directory $Dest | Out-Null }
    # Locked down BEFORE any file goes in: SYSTEM + Administrators full, Users read/run. (SIDs, not names: they
    # work in every Windows language.)
    & icacls.exe $Dest /setowner '*S-1-5-32-544' | Out-Null
    & icacls.exe $Dest /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-32-545:(OI)(CI)RX' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Couldn't lock down $Dest (icacls exit $LASTEXITCODE)." }
}

# Deletes a LoopMedic folder without ever walking into a link: links (junctions, symlinks) inside it are removed
# as links first, and if the folder itself is a link only the link goes. Whatever a link points at is untouched,
# whatever the PowerShell version does with links in a recursive delete.
function Remove-FolderSafely([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return }
    $top = Get-Item -LiteralPath $Path -Force
    if ($top.Attributes -band [IO.FileAttributes]::ReparsePoint) { [IO.Directory]::Delete($Path, $false); return }
    Get-ChildItem -LiteralPath $Path -Recurse -Force -Attributes ReparsePoint -ErrorAction SilentlyContinue |
        Sort-Object { $_.FullName.Length } -Descending | ForEach-Object {
            if ($_.PSIsContainer) { [IO.Directory]::Delete($_.FullName, $false) } else { [IO.File]::Delete($_.FullName) }
        }
    Remove-Item -LiteralPath $Path -Recurse -Force
}

function Stop-LoopMedic {
    # The task, then anything still running from the install folder - matched by exact path, nothing else.
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Host "Removed the old $TaskName task."
    }
    Get-Process -Name LoopMedic, LoopMedicTray -ErrorAction SilentlyContinue |
        Where-Object { $_.Path -eq $Exe -or $_.Path -eq $TrayExe } | Stop-Process -Force
    Start-Sleep -Milliseconds 800
}

function Remove-PumpGuard {
    # LoopMedic was called PumpGuard up to v2.2. Remove that install (any version) so two watchdogs never
    # run side by side; keep its log and self-test/power-off records.
    $old = 'C:\ProgramData\PumpGuard'
    $task = Get-ScheduledTask -TaskName 'PumpGuard' -ErrorAction SilentlyContinue
    if (-not $task -and -not (Test-Path $old)) { return }
    if ($task) {
        Stop-ScheduledTask -TaskName 'PumpGuard' -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName 'PumpGuard' -Confirm:$false
    }
    Get-Process -Name PumpGuard, PumpGuardTray -ErrorAction SilentlyContinue |
        Where-Object { $_.Path -like "$old\*" } | Stop-Process -Force
    Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like "*$old\PumpGuard.ps1*" -or $_.CommandLine -like "*$old\PowerOff.ps1*" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Remove-ItemProperty -Path $RunKey -Name 'PumpGuardTray' -ErrorAction SilentlyContinue
    Start-Sleep -Milliseconds 800
    if (Test-Path $old) {
        if (-not $Uninstall) {
            Initialize-InstallFolder
            foreach ($f in 'pumpguard.log', 'pumpguard.log.old') {
                if (Test-Path "$old\$f") { Copy-Item "$old\$f" (Join-Path $Dest ($f -replace '^pumpguard', 'pumpguard-before-rename')) -Force }
            }
            foreach ($f in 'selftest.json', 'last-poweroff.json') {
                if ((Test-Path "$old\$f") -and -not (Test-Path "$Dest\$f")) { Copy-Item "$old\$f" $Dest }
            }
        }
        try { Remove-FolderSafely $old } catch { }
    }
    try { if ([Diagnostics.EventLog]::SourceExists('PumpGuard')) { Remove-EventLog -Source 'PumpGuard' } } catch { }
    Write-Host 'Removed the old PumpGuard install (LoopMedic replaces it; its log is kept as pumpguard-before-rename.log).'
}

Remove-PumpGuard

if ($Uninstall) {
    Stop-LoopMedic
    Remove-ItemProperty -Path $RunKey -Name 'LoopMedicTray' -ErrorAction SilentlyContinue
    Remove-FolderSafely $Dest
    try { if ([Diagnostics.EventLog]::SourceExists('LoopMedic')) { Remove-EventLog -Source 'LoopMedic' } } catch { }
    Write-Host 'LoopMedic uninstalled.'
    return
}

# ---- find the files ----
function Find-First([string[]]$candidates) { $candidates | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1 }
$exeFrom  = Find-First @((Join-Path $Src 'LoopMedic.exe'), (Join-Path $Src 'bin\LoopMedic.exe'))
$trayFrom = Find-First @((Join-Path $Src 'LoopMedicTray.exe'), (Join-Path $Src 'bin\LoopMedicTray.exe'))
$lhmFrom  = Find-First @((Join-Path $Src 'lhm'), $LhmSource, (Join-Path $Src '..\tools\LibreHardwareMonitor-0.9.6'))
$limits   = Find-First @((Join-Path $Src 'cpu-limits.json'))
if (-not $exeFrom) { throw 'LoopMedic.exe not found (source folder: run build.ps1 first).' }
if (-not $lhmFrom -or -not (Test-Path (Join-Path $lhmFrom 'LibreHardwareMonitorLib.dll'))) { throw 'The lhm\ sensor library folder is missing.' }
if (-not $limits) { throw 'cpu-limits.json is missing.' }

# ---- check config.json before installing: a broken file would leave the PC unprotected ----
try { $cfg = Get-Content (Join-Path $Src 'config.json') -Raw | ConvertFrom-Json }
catch { throw "config.json is not valid JSON: $($_.Exception.Message)" }
$checks = @{ PumpMinRpm = @(50, 5000); PumpFailSeconds = @(2, 120); CpuMaxTempC = @(0, 110); CpuHotSeconds = @(2, 300);
             PollSeconds = @(1, 10); ShutdownDelaySeconds = @(5, 120); RearmSeconds = @(10, 3600) }
$optional = @{ PumpStoppedRpm = @(0, 1000); PumpFailSecondsCool = @(2, 600); CoolCpuTempC = @(20, 90); HotShutdownDelaySeconds = @(2, 60) }
foreach ($set in @(@{ c = $checks; req = $true }, @{ c = $optional; req = $false })) {
    foreach ($k in $set.c.Keys) {
        $v = $cfg.$k; $d = 0.0
        if ($null -eq $v -and -not $set.req) { continue }
        if ($null -eq $v -or -not [double]::TryParse([string]$v, [Globalization.NumberStyles]::Float, [Globalization.CultureInfo]::InvariantCulture, [ref]$d)) { throw "config.json: '$k' is missing or not a number." }
        if ($d -lt $set.c[$k][0] -or $d -gt $set.c[$k][1]) { throw "config.json: '$k' = $d is outside $($set.c[$k][0])..$($set.c[$k][1])." }
    }
}
if ($null -ne $cfg.PumpStoppedRpm -and [double]$cfg.PumpStoppedRpm -ge [double]$cfg.PumpMinRpm) { throw 'config.json: PumpStoppedRpm must be below PumpMinRpm.' }
# Not an error (an update must still go through), but say it: the watchdog keeps the limit between 60 C and the
# CPU's own max, so a hand edit can't switch the CPU trip off or cause a power-off loop.
$cpuLimit = [double]$cfg.CpuMaxTempC
if ($cpuLimit -gt 0 -and $cpuLimit -lt 60) { Write-Host "Note: CpuMaxTempC = $cpuLimit C is too low - LoopMedic will use 60 C." }
elseif ($cpuLimit -gt 105) { Write-Host "Note: CpuMaxTempC = $cpuLimit C is above what most CPUs reach - LoopMedic will use the CPU's own max instead." }

# ---- the task: starts at boot as SYSTEM. LoopMedic.exe supervises the watchdog itself (restart in
#      seconds); the task is the second line: restart after 1 min, and a 5-minute "is it running?" check.
function Register-LoopMedicTask {
    $action = New-ScheduledTaskAction -Execute $Exe
    $triggers = @(
        (New-ScheduledTaskTrigger -AtStartup),
        (New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5)))
    $principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero) `
        -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew `
        -Priority 4   # normal, not the task default (below normal); LoopMedic.exe also raises itself to High
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $triggers -Principal $principal -Settings $settings `
        -Description 'LoopMedic by Jake. Powers the PC off if the AIO pump stops or the CPU overheats. Log: C:\ProgramData\LoopMedic\loopmedic.log' | Out-Null
    Start-ScheduledTask -TaskName $TaskName
}
function Start-Tray {
    if (-not (Test-Path $TrayExe)) { return }
    Set-ItemProperty -Path $RunKey -Name 'LoopMedicTray' -Value "`"$TrayExe`""
    # explorer.exe starts it as the signed-in user (not elevated), like a normal logon start.
    Start-Process explorer.exe -ArgumentList "`"$TrayExe`""
}
# The program files (not settings like mail.json, not records/logs) from one folder to another. Every copy is
# checked byte for byte, so a half-written file (antivirus, full disk) is caught before anything runs it.
$ProgramFiles = @('LoopMedic.exe', 'LoopMedic.exe.config', 'LoopMedicTray.exe', 'config.json', 'cpu-limits.json')
function Copy-Program([string]$From, [string]$To) {
    New-Item -ItemType Directory -Force (Join-Path $To 'lhm') | Out-Null
    $files = @($ProgramFiles | ForEach-Object { Join-Path $From $_ } | Where-Object { Test-Path -LiteralPath $_ }) +
             @(Get-ChildItem -LiteralPath (Join-Path $From 'lhm') -Filter '*.dll' -File -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName })
    foreach ($f in $files) {
        $t = Join-Path $To $f.Substring($From.TrimEnd('\').Length + 1)
        Copy-Item -LiteralPath $f $t -Force
        if ((Get-FileHash -LiteralPath $f).Hash -ne (Get-FileHash -LiteralPath $t).Hash) { throw "copy check failed for $t" }
    }
}
# The watchdog is up when it writes status.json with the new version after we started it.
function Wait-Watchdog([string]$Version, [datetime]$Since, [int]$Seconds = 60) {
    $until = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $until) {
        Start-Sleep -Seconds 1
        try {
            $fi = Get-Item -LiteralPath (Join-Path $Dest 'status.json') -ErrorAction Stop
            if ($fi.LastWriteTime -gt $Since -and [string](Get-Content -LiteralPath $fi.FullName -Raw | ConvertFrom-Json).version -eq $Version) { return $true }
        } catch { }
    }
    return $false
}

# ---- program files go in an admin-only folder: a SYSTEM task must not run files normal users can edit.
#      Safe update: the running version is only stopped once the new one is fully copied in next to it
#      (update-new\). If anything fails after that - a copy, the task, or the new watchdog not reporting in -
#      the previous version (update-previous\) is put back and started again, so the PC is never left unwatched.
Initialize-InstallFolder
$v = [Reflection.AssemblyName]::GetAssemblyName($exeFrom).Version
$newVersion = "$($v.Major).$($v.Minor).$($v.Build)"
$NewDir = Join-Path $Dest 'update-new'
$PrevDir = Join-Path $Dest 'update-previous'
Remove-FolderSafely $NewDir
New-Item -ItemType Directory "$NewDir\lhm" | Out-Null
Copy-Item $exeFrom "$NewDir\LoopMedic.exe"
if (Test-Path "$exeFrom.config") { Copy-Item "$exeFrom.config" "$NewDir\LoopMedic.exe.config" }
if ($trayFrom) { Copy-Item $trayFrom "$NewDir\LoopMedicTray.exe" }
Copy-Item (Join-Path $Src 'config.json') "$NewDir\config.json"
Copy-Item $limits "$NewDir\cpu-limits.json"
Copy-Item (Join-Path $lhmFrom '*.dll') "$NewDir\lhm"

$hadPrevious = Test-Path -LiteralPath $Exe
if ($hadPrevious) {
    Remove-FolderSafely $PrevDir
    Copy-Program $Dest $PrevDir
}

Stop-LoopMedic
try {
    Copy-Program $NewDir $Dest

    # ---- mail.json: email alerts (optional). Setup may have made one next to this script; otherwise a switched-off
    #      template is written once and then left alone (updates keep your mail settings). The watchdog encrypts a
    #      typed-in password as soon as it sees it, and locks the file to SYSTEM + Administrators.
    $mailDest = Join-Path $Dest 'mail.json'
    $mailNew = Join-Path $Src 'mail.json'
    # Locked to SYSTEM + Administrators BEFORE anything goes in it (it may hold a typed-in password). SIDs, not
    # names: "Administrators" is called something else on a non-English Windows.
    $mailIsNew = -not (Test-Path -LiteralPath $mailDest)
    if ($mailIsNew) { New-Item -ItemType File $mailDest | Out-Null }
    & icacls.exe $mailDest /inheritance:r /grant:r '*S-1-5-18:F' '*S-1-5-32-544:F' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Couldn't lock down $mailDest (icacls exit $LASTEXITCODE)." }
    if (Test-Path $mailNew) {
        Copy-Item $mailNew $mailDest -Force
        Remove-Item $mailNew -Force -ErrorAction SilentlyContinue
    } elseif ($mailIsNew) {
        @'
{
  "_read_me": "LoopMedic email alerts (optional). Fill in your mail server, set Enabled to true and save. Open this file in Notepad run as administrator. LoopMedic picks up the change within seconds - no restart. Type the password as plain text: LoopMedic encrypts it as soon as it sees it (a copied file is useless on another PC; on this PC the real protection is that this file is admin-only - use an app password). Then right-click the tray icon > Send a test email.",
  "_security": "starttls = port 587 (most providers). none = port 25 (a local relay with no encryption; the username and password are NOT sent). Port 465 (SSL) is not supported.",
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
  "MonthlyCheckup": false
}
'@ | Set-Content $mailDest -Encoding UTF8
    }

    # ---- board-fans.json: setup's answer about fans on an ASUS board's second sensor chip. Updates don't have one,
    #      so they keep what was chosen before.
    $boardNew = Join-Path $Src 'board-fans.json'
    if (Test-Path -LiteralPath $boardNew) {
        Copy-Item -LiteralPath $boardNew (Join-Path $Dest 'board-fans.json') -Force
        Remove-Item -LiteralPath $boardNew -Force -ErrorAction SilentlyContinue
    }

    # control\ is the one folder users may write: the tray app drops pause/test/cancel requests here.
    # The watchdog only ever reads dates out of these files.
    # Users: list the folder and create files in it, and change/delete the files inside - but not delete, rename or
    # re-attribute the folder itself. (Older installs gave Modify on the folder too: /remove drops that first.)
    # The watchdog never writes in here (its own "power off now" goes in the admin-only folder).
    New-Item -ItemType Directory -Force "$Dest\control" | Out-Null
    & icacls.exe "$Dest\control" /remove:g '*S-1-5-32-545' | Out-Null
    & icacls.exe "$Dest\control" /grant '*S-1-5-32-545:(RX,WD)' '*S-1-5-32-545:(OI)(IO)M' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Couldn't set the control folder's permissions (icacls exit $LASTEXITCODE)." }

    # ---- Event Viewer source (Windows Logs > Application > LoopMedic) ----
    try { if (-not [Diagnostics.EventLog]::SourceExists('LoopMedic')) { New-EventLog -LogName Application -Source 'LoopMedic' } }
    catch { Write-Host "Note: couldn't register the Event Viewer source ($($_.Exception.Message)); the log file still has everything." }

    # control\ is the one folder users may write: the tray app drops pause/test/cancel requests here.
    # Users: list the folder and create files in it, and change/delete the files inside - but not delete, rename or
    # re-attribute the folder itself. (Older installs gave Modify on the folder too: /remove drops that first.)
    # The watchdog never writes in here (its own "power off now" goes in the admin-only folder).
    New-Item -ItemType Directory -Force "$Dest\control" | Out-Null
    & icacls.exe "$Dest\control" /remove:g '*S-1-5-32-545' | Out-Null
    & icacls.exe "$Dest\control" /grant '*S-1-5-32-545:(RX,WD)' '*S-1-5-32-545:(OI)(IO)M' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Couldn't set the control folder's permissions (icacls exit $LASTEXITCODE)." }

    # ---- Event Viewer source (Windows Logs > Application > LoopMedic) ----
    try { if (-not [Diagnostics.EventLog]::SourceExists('LoopMedic')) { New-EventLog -LogName Application -Source 'LoopMedic' } }
    catch { Write-Host "Note: couldn't register the Event Viewer source ($($_.Exception.Message)); the log file still has everything." }

    $started = Get-Date
    Register-LoopMedicTask
    if (-not (Wait-Watchdog $newVersion $started)) {
        if ($hadPrevious) { throw "the new watchdog ($newVersion) didn't report in within 60 s" }
        Write-Host "WARNING: LoopMedic is installed but hasn't reported in yet - check $Dest\loopmedic.log." -ForegroundColor Yellow
    }
}
catch {
    $why = $_.Exception.Message
    if (-not $hadPrevious) { throw "Install failed: $why" }
    Write-Host "Update failed ($why) - putting the previous version back..." -ForegroundColor Yellow
    try {
        Stop-LoopMedic
        Copy-Program $PrevDir $Dest
        Register-LoopMedicTask
        Start-Tray
    }
    catch { throw "The update failed ($why) and the previous version couldn't be put back ($($_.Exception.Message)). LoopMedic is NOT running - run Install.bat from the release folder." }
    throw "The update failed ($why). Your previous LoopMedic was put back and is running again."
}
Remove-FolderSafely $NewDir

if (Test-Path $TrayExe) {
    $trayStart = Get-Date
    Start-Tray
    Write-Host 'Tray app installed (starts at logon).'
    # The tray checks in every 5 s (control\tray.json). Not checking in isn't an install failure - protection
    # doesn't depend on it - but say so: without it, a power-off countdown shows only the plain Windows message.
    $trayIn = $false
    for ($i = 0; $i -lt 20 -and -not $trayIn; $i++) {
        Start-Sleep -Seconds 1
        $tj = Get-Item -LiteralPath "$Dest\control\tray.json" -ErrorAction SilentlyContinue
        $trayIn = $tj -and $tj.LastWriteTime -gt $trayStart
    }
    if (-not $trayIn) { Write-Host 'Note: the tray app hasn''t checked in yet (fine if nobody is signed in). Protection is running either way.' -ForegroundColor Yellow }
}

Write-Host "LoopMedic $newVersion installed and started. Latest log lines:"
Get-Content "$Dest\loopmedic.log" -Tail 4 -ErrorAction SilentlyContinue
