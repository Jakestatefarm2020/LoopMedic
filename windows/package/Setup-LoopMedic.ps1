<#
LoopMedic by Jake, (c) 2026 - guided setup. Start it with Install.bat (that asks for admin).
Steps: unblock files + build (build.ps1) -> check PawnIO driver -> pick the pump sensor ->
choose the CPU temperature limit -> safe test (no shutdown) -> install.
#>
param([switch]$Cli, [switch]$Mock, [string]$FakeSensors = '', [string]$OutRoot = '')
$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
if ($OutRoot) { $here = $OutRoot }

# Settings are only trusted from an install folder that belongs to an administrator (or SYSTEM) (a folder a standard
# user made first isn't LoopMedic's - the installer moves it aside).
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
function Show-Step([string]$t) { Write-Host ''; Write-Host "=== $t ===" -ForegroundColor Cyan }
function Exit-Setup([int]$code) { if (-not $script:isTest) { Write-Host ''; Read-Host 'Press Enter to close' | Out-Null }; exit $code }
function Read-YesNo([string]$q) {
    while ($true) {
        $a = (Read-Host "$q [Y/N]").Trim().ToUpper()
        if ($a -eq 'Y') { return $true }
        if ($a -eq 'N') { return $false }
    }
}
# ASUS boards with a second sensor chip (why: the BoardFans class in src\LoopMedic.cs). Is something spinning on it?
# Returns what to ask, or nothing. Both setups use this; the tray's BoardFanAsk says the same words (a test compares them).
function Get-BoardFanAsk([string]$Board, $Sensors, [string]$PumpId, [string]$CpuTempId) {
    if ($Board -notmatch '^ASUS') { return }
    $chip = @($Sensors | Where-Object { $_.Hardware.HardwareType.ToString() -eq 'EmbeddedController' })
    if ($CpuTempId -and ($chip | Where-Object { $_.Identifier.ToString() -eq $CpuTempId })) { return }   # always needed
    $on = @($chip | Where-Object { $_.SensorType.ToString() -eq 'Fan' -and [double]$_.Value -gt 0 })
    if ($on.Count -eq 0) { return }
    function Join-Names($l) { $l = @($l); if ($l.Count -lt 2) { "$l" } else { ($l[0..($l.Count - 2)] -join ', ') + ' and ' + $l[-1] } }
    $own = @($on | Where-Object { $_.Name -match 'chipset|VRM' })
    $plug = @($on | Where-Object { $_.Name -notmatch 'chipset|VRM' })
    $header = Join-Names @($plug | ForEach-Object { if ($_.Name -eq 'CPU Optional Fan') { 'CPU_OPT' } else { $_.Name } })
    $ownText = Join-Names @($own | ForEach-Object { $_.Name -creplace 'Fan', 'fan' -creplace 'Chipset', 'chipset' -creplace 'Heat Sink', 'heatsink' })
    $many = $on.Count -gt 1
    $isPump = [bool]($PumpId -and ($chip | Where-Object { $_.Identifier.ToString() -eq $PumpId }))
    $what = if ($isPump) { 'Your pump' } else { 'A fan' }
    $text = if ($plug.Count -gt 0) {
        "$what is plugged into $header. Checking this header can cause stutter on some ASUS boards. If you notice stutter, move the plug to another header."
    } else {
        "Checking your board's built-in $ownText can cause stutter on some ASUS boards. If you notice stutter, hide $(if ($many) { 'them' } else { 'it' }): " +
        "LoopMedic stops checking, and the $(if ($many) { 'fans keep' } else { 'fan keeps' }) working as before."
    }
    $more = if ($isPump) { "LoopMedic needs this reading to protect your PC, so it can't be hidden." }
            elseif ($plug.Count -gt 0 -and $own.Count -gt 0) { "Hiding also covers the built-in $ownText, which $(if ($own.Count -gt 1) { 'are' } else { 'is' }) checked the same way." }
            else { '' }
    $steps = if ($isPump) {
        "Shut the PC down first. Unplugging the pump while it's on makes LoopMedic power the PC off.",
        'Move the plug to another header. AIO_PUMP is best if you have it. The pump must run at full speed there.',
        'Start the PC and run Install.bat again right away. Until then LoopMedic still watches the old header.'
    } else {
        'Shut the PC down.',
        "Move the plug from $header to another fan header, such as CHA_FAN.",
        'Start the PC. LoopMedic notices by itself and stops checking the old header.'
    }
    $choices = @()
    if ($plug.Count -gt 0) { $choices += , @('move', "I'll move it") }
    if (-not $isPump) { $choices += , @('hide', $(if ($many) { 'Hide these fans' } else { 'Hide this fan' })) }
    $choices += , @('keep', 'Leave it alone')
    return [pscustomobject]@{ Title = "$Board detected"; Text = $text; More = $more; Steps = $steps; Choices = $choices }
}
# The answer goes next to the installer, which takes it along (like mail.json). No answer = the tray asks later.
function Save-BoardFanAnswer([string]$Folder, [string]$Answer) {
    $now = (Get-Date).ToString('o')
    [ordered]@{ answer = $(if ($Answer) { $Answer } else { $null }); at = $now; firstAt = $now } | ConvertTo-Json | Set-Content (Join-Path $Folder 'board-fans.json') -Encoding UTF8
}
# "Keep these settings": every saved setting is carried over, not just the ones setup asks about.
function Copy-KeptSettings($Cfg, $Old) {
    foreach ($p in $Cfg.PSObject.Properties) {
        $o = $Old.PSObject.Properties[$p.Name]
        if ($o -and $null -ne $o.Value) { $p.Value = $o.Value }
    }
}
# How long the CPU may sit at a kept limit. Setups before 2.5.6 could save 30 s for a chip that is designed to run
# at its limit and needs longer (cpu-limits.json: hotSeconds), so a kept limit at that chip's maximum gets the longer time.
function Get-KeptHotSeconds($Old, $Limits, [string]$CpuName) {
    $hot = [double]$Old.CpuHotSeconds
    if ($hot -le 0) { $hot = 30 }
    $m = $Limits.chips | Where-Object { $CpuName -match $_.match } | Select-Object -First 1
    if ($m -and $m.runsAtLimit -and $m.hotSeconds -and [double]$Old.CpuMaxTempC -ge [double]$m.tjmax) { $hot = [Math]::Max($hot, [double]$m.hotSeconds) }
    return $hot
}
function Get-PawnIO { Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\PawnIO' -ErrorAction SilentlyContinue }

# GitHub's green "Code > Download ZIP" button gives the source code without the sensor library (it isn't kept in git).
# Setup can't work from that, so say so plainly and point to the Releases page instead of failing at every step.
function Test-SourceDownload {
    foreach ($d in $here, (Split-Path $here)) {
        if (Test-Path (Join-Path $d 'lhm\LibreHardwareMonitorLib.dll')) { return $false }
    }
    return $true
}
$ReleasesUrl = 'https://github.com/Jakestatefarm2020/LoopMedic/releases/latest'
$SourceDownloadText = "This folder is LoopMedic's source code, not the installer.`n`n" +
    "GitHub's green 'Code > Download ZIP' button gives only the source, which is missing the sensor library LoopMedic needs. " +
    "Nothing has been installed.`n`nInstead, download LoopMedic.zip from the Releases page, unzip it and run Install.bat."

try {
    $isTest = [bool]$FakeSensors
    if (-not $isTest) {
        $admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
        if (-not $admin) { Write-Host 'Please start setup with Install.bat (it asks for admin).' -ForegroundColor Red; Exit-Setup 1 }
        if (Test-SourceDownload) {
            if ($Cli) {
                Write-Host $SourceDownloadText -ForegroundColor Yellow
                Write-Host $ReleasesUrl
                Exit-Setup 1
            }
            Add-Type -AssemblyName System.Windows.Forms
            $answer = [Windows.Forms.MessageBox]::Show($SourceDownloadText + "`n`nOpen the Releases page now?", 'LoopMedic Setup',
                'YesNo', 'Warning')
            # explorer.exe opens the page in the signed-in user's browser, not an admin one
            if ($answer -eq 'Yes') { Start-Process explorer.exe -ArgumentList $ReleasesUrl }
            exit 1
        }
        $guiScript = Join-Path $here 'Setup-Gui.ps1'
        if (-not $Cli -and (Test-Path $guiScript)) {
            . $guiScript
            Start-LoopMedicGui -Here $here -Mock:$Mock
            exit 0
        }
    }

    Write-Host 'LoopMedic setup: powers the PC off if the AIO pump (or CPU fan) stops or the CPU overheats.' -ForegroundColor White
    Write-Host 'by Jake' -ForegroundColor DarkGray

    if ($isTest) {
        $pawn = @{ DisplayVersion = 'test' }
    } else {
        # ---------------------------------------------------------------- 1
        Show-Step '1/6  Preparing files'
        Get-ChildItem $here -Recurse -File | Unblock-File
        Write-Host 'Files unblocked (Windows marks downloaded files as untrusted).'
        # Built here, from the source in src\ and tray\, with the C# compiler that's part of Windows:
        # no ready-made .exe is downloaded, and anyone can read exactly what runs.
        Write-Host 'Building LoopMedic from its source code (uses the compiler built into Windows)...'
        & (Join-Path $here 'build.ps1') | Out-Null
        if (-not (Test-Path (Join-Path $here 'bin\LoopMedic.exe')) -or -not (Test-Path (Join-Path $here 'bin\LoopMedicTray.exe'))) {
            Write-Host 'The build failed - see the messages above. Send them to whoever gave you this.' -ForegroundColor Red
            Exit-Setup 1
        }
        Write-Host 'Built bin\LoopMedic.exe and bin\LoopMedicTray.exe.' -ForegroundColor Green

        # ---------------------------------------------------------------- 2
        Show-Step '2/6  Sensor driver (PawnIO)'
        $pawn = Get-PawnIO
    }
    if ($pawn) {
        Write-Host "PawnIO $($pawn.DisplayVersion) is installed." -ForegroundColor Green
    } else {
        Write-Host 'PawnIO is not installed. LoopMedic needs it to read fan speeds and the CPU temperature.'
        Write-Host 'It is a small, signed, open-source driver (https://pawnio.eu), the same one'
        Write-Host 'LibreHardwareMonitor and FanControl use. Its official installer is included.'
        if (Read-YesNo 'Install PawnIO now?') {
            # 1) the bundled official installer, only if its signature is valid and from namazso
            $bundled = Join-Path $here 'pawnio\PawnIO_setup.exe'
            if (Test-Path $bundled) {
                $sig = Get-AuthenticodeSignature $bundled
                if ($sig.Status -eq 'Valid' -and $sig.SignerCertificate.Subject -match 'CN=namazso\.eu') {
                    Write-Host 'Running the included PawnIO installer (signature verified)...'
                    $p = Start-Process -FilePath $bundled -ArgumentList '-install', '-silent' -Wait -PassThru
                    Write-Host "Installer finished (code $($p.ExitCode))."
                    if ($p.ExitCode -eq 3010) {
                        Write-Host 'PawnIO is installed but Windows wants a restart. Restart the PC, then run Install.bat again.' -ForegroundColor Yellow
                        Exit-Setup 0
                    }
                    $pawn = Get-PawnIO
                } else {
                    Write-Host "The included installer failed its signature check ($($sig.Status)); not running it." -ForegroundColor Yellow
                }
            }
            # 2) fall back to winget (downloads the same official installer)
            if (-not $pawn -and (Get-Command winget -ErrorAction SilentlyContinue)) {
                Write-Host 'Trying winget instead...'
                & winget install --id namazso.PawnIO --exact --accept-source-agreements --accept-package-agreements
                $pawn = Get-PawnIO
            }
        }
        if (-not $pawn) {
            Write-Host 'Install PawnIO from https://pawnio.eu, then run Install.bat again.' -ForegroundColor Yellow
            Exit-Setup 1
        }
        Write-Host "PawnIO $($pawn.DisplayVersion) installed." -ForegroundColor Green
    }

    # ---------------------------------------------------------------- 3
    Show-Step '3/6  Your CPU cooler'
    if ($isTest) {
        $fdoc = Get-Content $FakeSensors -Raw | ConvertFrom-Json
        $c = [pscustomobject]@{
            Hardware = @(
                [pscustomobject]@{ HardwareType = 'Motherboard'; Name = $(if ($fdoc.boardName) { [string]$fdoc.boardName } else { 'Test Motherboard' }) },
                [pscustomobject]@{ HardwareType = 'Cpu'; Name = [string]$fdoc.cpuName }
            )
        }
        $c | Add-Member -MemberType ScriptMethod -Name Close -Value { }
        function Get-All {
            return @($fdoc.sensors | ForEach-Object {
                $hwType = $_.hw
                [pscustomobject]@{
                    Identifier = $_.id; Name = $_.name; SensorType = $_.type; Value = $_.value
                    Hardware = [pscustomobject]@{ HardwareType = $hwType; Name = if ($hwType -eq 'Cpu') { $fdoc.cpuName } else { 'SuperIO' } }
                }
            })
        }
        $all = Get-All
    } else {
        Add-Type -Path (Join-Path $here 'lhm\LibreHardwareMonitorLib.dll')
        $c = New-Object LibreHardwareMonitor.Hardware.Computer
        $c.IsCpuEnabled = $true
        $c.IsMotherboardEnabled = $true
        $c.IsControllerEnabled = $false   # leave USB coolers to their own app
        $c.Open()
        function Get-All {
            $l = @()
            foreach ($h in $c.Hardware) { $h.Update(); $l += $h.Sensors; foreach ($s in $h.SubHardware) { $s.Update(); $l += $s.Sensors } }
            return $l
        }
        $null = Get-All
        Start-Sleep -Seconds 2
        $all = Get-All
    }

    # Shows the fan list and asks; while it waits, the speeds update every second (change the pump speed in
    # your cooler app and watch the number move). A plain list + Read-Host if the console can't redraw.
    function Read-FanLive($fans, $guess, $what, $prompt) {
        function Show-Line($i, $redraw) {
            $f = $fans[$i]
            $text = '  {0,2}. {1,-24} {2,7:N0} rpm' -f ($i + 1), $f.Name, [double]$f.Value
            $hint = if ($i -eq $guess) { "   <- looks like the $what" } else { '' }
            Write-Host $text -NoNewline
            Write-Host $hint -ForegroundColor Green -NoNewline
            if ($redraw) { Write-Host (' ' * [Math]::Max(0, 20 - $hint.Length)) -NoNewline } else { Write-Host '' }
        }
        Write-Host 'Fan speeds on your motherboard (live):'
        for ($i = 0; $i -lt $fans.Count; $i++) { Show-Line $i $false }
        Write-Host "   0. My $what is not on a motherboard header (temperature-only protection)"
        $live = $true
        try { if ([Console]::IsInputRedirected -or [Console]::IsOutputRedirected) { $live = $false } } catch { $live = $false }
        if (-not $live) { return (Read-Host $prompt) }
        Write-Host "${prompt}: " -NoNewline
        $row = [Console]::CursorTop; $col = [Console]::CursorLeft
        $top = $row - $fans.Count - 1
        $buf = ''
        $next = (Get-Date).AddSeconds(1)
        while ($true) {
            while (-not [Console]::KeyAvailable) {
                if ((Get-Date) -ge $next) {
                    $next = (Get-Date).AddSeconds(1)
                    try {
                        $null = Get-All
                        for ($i = 0; $i -lt $fans.Count; $i++) { [Console]::SetCursorPosition(0, $top + $i); Show-Line $i $true }
                        [Console]::SetCursorPosition($col + $buf.Length, $row)
                    } catch { }
                }
                Start-Sleep -Milliseconds 50
            }
            $k = [Console]::ReadKey($true)
            if ($k.Key -eq 'Enter') { Write-Host ''; return $buf }
            if ($k.Key -eq 'Backspace') {
                if ($buf.Length -gt 0) { $buf = $buf.Substring(0, $buf.Length - 1); [Console]::SetCursorPosition($col + $buf.Length, $row); Write-Host ' ' -NoNewline; [Console]::SetCursorPosition($col + $buf.Length, $row) }
                continue
            }
            if ($k.KeyChar -match '^[0-9]$' -and $buf.Length -lt 3) { $buf += $k.KeyChar; Write-Host $k.KeyChar -NoNewline }
        }
    }

    $board = $c.Hardware | Where-Object { $_.HardwareType.ToString() -eq 'Motherboard' } | Select-Object -First 1
    $cpuHw = $c.Hardware | Where-Object { $_.HardwareType.ToString() -eq 'Cpu' } | Select-Object -First 1
    Write-Host "Motherboard: $($board.Name)"
    Write-Host "CPU:         $($cpuHw.Name)"
    Write-Host ''

    $fans = @($all | Where-Object { $_.SensorType.ToString() -eq 'Fan' -and $_.Hardware.HardwareType.ToString() -ne 'Cpu' } |
              Sort-Object -Property @{ Expression = { [double]$_.Value }; Descending = $true })   # fastest on top
    $temps = @($all | Where-Object { $_.SensorType.ToString() -eq 'Temperature' -and $_.Hardware.HardwareType.ToString() -eq 'Cpu' })
    $pump = $null
    $cpuTemp = $null
    $maxTemp = -1
    $air = $false     # air cooler mode: the CPU fan is watched instead of a pump (same rules)

    # Already installed? Offer to keep those settings if they still match this PC.
    $keep = $false
    # PumpGuard = LoopMedic's old name: an upgrade from it can keep its settings too
    $oldPath = if ($isTest) { '' } else {
        @('C:\ProgramData\LoopMedic\config.json', 'C:\ProgramData\PumpGuard\config.json') |
            Where-Object { (Test-Path $_) -and (Test-TrustedFolder (Split-Path $_)) } | Select-Object -First 1
    }
    if ($oldPath -and (Test-Path $oldPath)) {
        try {
            $old = Get-Content $oldPath -Raw | ConvertFrom-Json
            $oldAir = [string]$old.CoolerType -eq 'air'
            $oldWhat = if ($oldAir) { 'CPU fan' } else { 'Pump' }
            $oldPump = if ($old.PumpSensorId) { $fans | Where-Object { $_.Identifier.ToString() -eq $old.PumpSensorId } | Select-Object -First 1 } else { $null }
            $oldTemp = if ($old.CpuTempSensorId) { $temps | Where-Object { $_.Identifier.ToString() -eq $old.CpuTempSensorId } | Select-Object -First 1 } else { $null }
            $minSpin = if ($oldAir) { 160 } else { 500 }
            $pumpOk = (-not $old.PumpSensorId) -or ($oldPump -and [double]$oldPump.Value -ge $minSpin)
            $cpuOk = (-not $old.CpuName) -or ($old.CpuName -eq $cpuHw.Name)
            if ($pumpOk -and $cpuOk -and ($oldPump -or [double]$old.CpuMaxTempC -gt 0)) {
                Write-Host 'LoopMedic is already installed with these settings:' -ForegroundColor White
                Write-Host ("  Cooler: {0}" -f $(if ($oldAir) { 'air cooler' } else { 'AIO / water loop' }))
                Write-Host ("  {0}: {1}" -f $oldWhat, $(if ($oldPump) { "$($oldPump.Name) (reading {0:N0} rpm now)" -f $oldPump.Value } else { 'none (temperature only)' }))
                Write-Host ("  CPU limit: {0}" -f $(if ([double]$old.CpuMaxTempC -gt 0) { "$($old.CpuMaxTempC) C" } else { 'automatic (built-in table)' }))
                if (Read-YesNo 'Keep these settings?') {
                    $keep = $true; $pump = $oldPump; $cpuTemp = $oldTemp; $maxTemp = [double]$old.CpuMaxTempC; $air = $oldAir
                    if (-not $cpuTemp) { $maxTemp = 0 }
                }
            } elseif (-not $cpuOk) {
                Write-Host "Your CPU changed ($($old.CpuName) -> $($cpuHw.Name)), so let's pick the settings again." -ForegroundColor Yellow
            } else {
                Write-Host "Your saved $($oldWhat.ToLower()) sensor is missing or not spinning, so let's pick it again." -ForegroundColor Yellow
            }
        } catch { }
    }

    if (-not $keep) {
        Write-Host 'What cools your CPU?' -ForegroundColor White
        Write-Host '   1. An AIO or custom water loop (it has a pump)'
        Write-Host '   2. An air cooler (a heatsink with a fan)'
        while ($true) {
            $a = (Read-Host 'Number (press Enter for 1)').Trim()
            if ($a -eq '' -or $a -eq '1') { $air = $false; break }
            if ($a -eq '2') { $air = $true; break }
        }
        Write-Host ''
    }
    $what = if ($air) { 'CPU fan' } else { 'pump' }

    if ($keep) {
        # settings carried over
    } elseif ($fans.Count -eq 0) {
        Write-Host 'No motherboard fan sensors were found, so only the temperature check can be used.' -ForegroundColor Yellow
    } else {
        $guess = -1
        if ($air) {
            # best guess: a header named like the CPU fan (most boards just say "Fan #1", so often no guess)
            $named = @(for ($i = 0; $i -lt $fans.Count; $i++) { if ($fans[$i].Name -match 'cpu' -and [double]$fans[$i].Value -gt 150) { $i } })
            if ($named.Count -eq 1) { $guess = $named[0] }
        } else {
            # best guess: a header named like a pump, else the only one spinning at pump speeds
            $named = @(for ($i = 0; $i -lt $fans.Count; $i++) { if ($fans[$i].Name -match 'pump|aio' -and [double]$fans[$i].Value -ge 500) { $i } })
            $inRange = @(for ($i = 0; $i -lt $fans.Count; $i++) { $v = [double]$fans[$i].Value; if ($v -ge 1500 -and $v -le 4500) { $i } })
            if ($named.Count -eq 1) { $guess = $named[0] } elseif ($inRange.Count -eq 1) { $guess = $inRange[0] }
            if (-not ($fans | Where-Object { [double]$_.Value -ge 1000 -and [double]$_.Value -le 5000 })) {
                Write-Host 'None of the motherboard headers is spinning at pump speeds (1,000-5,000 rpm).' -ForegroundColor Yellow
                Write-Host 'Some AIO coolers only report the pump speed over USB to their own app, with no speed wire'
                Write-Host 'to the motherboard. If yours is one of them, choose 0: LoopMedic then protects with the'
                Write-Host 'CPU temperature only (still a real safety net, just a slower one).'
                Write-Host ''
            }
        }
        while ($true) {
            $n = -1
            $prompt = if ($guess -ge 0) { "Which number is your ${what}? (press Enter for $($guess + 1))" } else { "Which number is your ${what}?" }
            $ans = Read-FanLive $fans $guess $what $prompt
            if ([string]::IsNullOrWhiteSpace($ans) -and $guess -ge 0) { $ans = [string]($guess + 1) }
            if ([string]::IsNullOrWhiteSpace($ans)) { continue }   # no suggestion: Enter alone must not mean 0 (no pump)
            if (-not [int]::TryParse($ans.Trim(), [ref]$n)) { continue }
            if ($n -lt 0 -or $n -gt $fans.Count) { continue }
            if ($n -eq 0) { break }
            $cand = $fans[$n - 1]
            if ($air) {
                if ([double]$cand.Value -le 150) {
                    # A fan that stops at idle (zero-RPM / fan-stop mode) would look like a dead fan and trip.
                    Write-Host 'That fan reads 0 rpm right now. If it is your CPU fan, its "zero RPM" / "fan stop" mode is' -ForegroundColor Yellow
                    Write-Host 'probably on, so it stops when the PC is idle - LoopMedic would see that as a dead fan.' -ForegroundColor Yellow
                    Write-Host 'Turn fan stop off for the CPU fan (BIOS fan settings or your fan app), then run Install.bat again,' -ForegroundColor Yellow
                    Write-Host 'or pick another number (0 = temperature only).' -ForegroundColor Yellow
                    continue
                }
                if ([double]$cand.Value -lt 300) { Write-Host 'Note: that fan is running very slowly. Make sure it never stops completely at idle.' -ForegroundColor Yellow }
            } else {
                if ([double]$cand.Value -lt 500) {
                    Write-Host 'That sensor reads under 500 rpm right now - that is not a running pump. Pick the one your pump is on (or 0).' -ForegroundColor Yellow
                    continue
                }
                if ([double]$cand.Value -lt 1000) { Write-Host 'Note: that is slow for a pump. Double-check it is not a case fan.' -ForegroundColor Yellow }
            }
            $pump = $cand
            break
        }
    }

    # ASUS: something spinning on the board's second sensor chip? Same question as the tray would ask.
    $boardAnswer = ''
    $ask = Get-BoardFanAsk $board.Name $all $(if ($pump) { $pump.Identifier.ToString() }) $(if ($cpuTemp) { $cpuTemp.Identifier.ToString() })
    if ($ask) {
        Write-Host ''
        Write-Host $ask.Title -ForegroundColor Yellow
        Write-Host $ask.Text
        if ($ask.More) { Write-Host $ask.More -ForegroundColor DarkGray }
        for ($i = 0; $i -lt $ask.Choices.Count; $i++) { Write-Host "   $($i + 1). $($ask.Choices[$i][1])" }
        $n = 0
        while (-not ([int]::TryParse((Read-Host 'Number').Trim(), [ref]$n) -and $n -ge 1 -and $n -le $ask.Choices.Count)) { }
        $boardAnswer = $ask.Choices[$n - 1][0]
        if ($boardAnswer -eq 'move') {
            Write-Host 'When setup is done:' -ForegroundColor White
            for ($i = 0; $i -lt $ask.Steps.Count; $i++) { Write-Host "   $($i + 1). $($ask.Steps[$i])" }
        }
    }

    # ---------------------------------------------------------------- 4
    Show-Step '4/6  CPU temperature limit'
    # The same table the watchdog uses (cpu-limits.json): trip = max temp - 5 C, or the max itself held
    # longer for chips designed to sit at their limit. The temperature check can't be switched off.
    $limFile = Join-Path $here 'cpu-limits.json'
    if (-not (Test-Path $limFile)) { $limFile = Join-Path (Split-Path $PSScriptRoot) 'cpu-limits.json' }
    $limits = Get-Content $limFile -Raw | ConvertFrom-Json
    function Get-ChipAdvice($e) {
        $tj = [double]$e.tjmax
        if ($e.runsAtLimit) {
            $hs = if ($e.hotSeconds) { [double]$e.hotSeconds } else { 30 }
            return @{ Trip = $tj; Hot = $hs; Why = "$($e.family): the maker's maximum is $tj C, and these CPUs are designed to run right at it under heavy load. That's why LoopMedic waits $hs seconds." }
        }
        return @{ Trip = $tj - 5; Hot = 30; Why = "$($e.family): the maker's maximum is $tj C. Normal heavy use stays below $($tj - 5) C, so staying there means cooling has failed." }
    }
    $hotSeconds = 0
    if (-not $cpuTemp) {
        $cpuTemp = $temps | Where-Object { $_.Name -match 'Tctl|Tdie' } | Select-Object -First 1
        if (-not $cpuTemp) { $cpuTemp = $temps | Where-Object { $_.Name -match 'Package' } | Select-Object -First 1 }
        if (-not $cpuTemp) { $cpuTemp = $temps | Where-Object { $_.Name -match 'Core Max' } | Select-Object -First 1 }
    }
    if (-not $cpuTemp) {
        Write-Host 'No CPU temperature sensor found - the temperature backup can''t work on this PC.' -ForegroundColor Yellow
        $maxTemp = 0
    } elseif ($keep -and $maxTemp -gt 0) {
        $hotSeconds = Get-KeptHotSeconds $old $limits ([string]$cpuHw.Name)
        Write-Host "Keeping the CPU limit: $maxTemp C for $hotSeconds s"
    } else {
        $match = $limits.chips | Where-Object { $cpuHw.Name -match $_.match } | Select-Object -First 1
        if ($match) { $adv = Get-ChipAdvice $match }
        else { $adv = @{ Trip = [double]$limits.fallbackTripC; Hot = 30; Why = "This CPU isn't in LoopMedic's list, so $($limits.fallbackTripC) C is the safe default. If you know your CPU's family, pick it from the list." } }
        Write-Host ("CPU temperature now: {0:N1} C  ({1})" -f $cpuTemp.Value, $cpuTemp.Name)
        Write-Host "Suggested: power off if the CPU stays at $($adv.Trip) C or more for $($adv.Hot) s." -ForegroundColor White
        Write-Host $adv.Why
        Write-Host 'The temperature check can''t be turned off - it''s the backup if the pump reading ever fails.' -ForegroundColor DarkGray
        $maxTemp = -1
        while ($maxTemp -lt 0) {
            $a = Read-Host "Press Enter for $($adv.Trip), type your own limit (60-105), or L for a list"
            if ([string]::IsNullOrWhiteSpace($a)) { $maxTemp = $adv.Trip; $hotSeconds = $adv.Hot; break }
            if ($a.Trim() -eq 'l') {
                $chips = @($limits.chips)
                for ($i = 0; $i -lt $chips.Count; $i++) {
                    $x = Get-ChipAdvice $chips[$i]
                    Write-Host ('  {0,2}. {1,-28} max {2,3} C  -> trip {3} C for {4} s' -f ($i + 1), $chips[$i].family, $chips[$i].tjmax, $x.Trip, $x.Hot)
                }
                $p = 0
                if ([int]::TryParse((Read-Host 'Number (press Enter to go back)'), [ref]$p) -and $p -ge 1 -and $p -le $chips.Count) {
                    $x = Get-ChipAdvice $chips[$p - 1]
                    Write-Host $x.Why
                    $maxTemp = $x.Trip; $hotSeconds = $x.Hot
                }
                continue
            }
            $v = -1; $num = $a.Trim() -replace '\s*[cC]$', ''     # 80, 80c and 80 c all mean 80
            if ([int]::TryParse($num, [ref]$v) -and $v -ge 60 -and $v -le 105) { $maxTemp = $v; $hotSeconds = $adv.Hot }
        }
    }
    if (-not $pump -and -not $cpuTemp) {
        Write-Host 'No pump sensor and no CPU temperature sensor: there is nothing to watch. Setup stopped.' -ForegroundColor Red
        $c.Close(); Exit-Setup 1
    }
    $c.Close()

    # ---- optional: early warning (experimental)
    $early = $false
    if ($pump) {
        Write-Host ''
        Write-Host "EXPERIMENTAL: early warning for a $what slowing down." -ForegroundColor Yellow
        Write-Host "LoopMedic learns your $what's normal speed over about 5 days, then warns you (a notification, never a"
        Write-Host "power-off) if it runs 12% slower for 3 days. It has only been briefly tested and may give false warnings."
        $early = Read-YesNo 'Turn on the experimental early warning?'
    }

    $cfgPath = Join-Path $here 'config.json'
    $cfg = Get-Content $cfgPath -Raw | ConvertFrom-Json
    if ($keep) { Copy-KeptSettings $cfg $old }
    $cfg.PumpSensorId = if ($pump) { $pump.Identifier.ToString() } else { '' }
    $cfg.CpuTempSensorId = if ($cpuTemp) { $cpuTemp.Identifier.ToString() } else { '' }
    $cfg.CpuMaxTempC = $maxTemp
    $cfg | Add-Member -NotePropertyName CoolerType -NotePropertyValue $(if ($air) { 'air' } else { 'aio' }) -Force
    $cfg | Add-Member -NotePropertyName EarlyWarning -NotePropertyValue $early -Force
    if ($keep) {
        # carried over with the other settings
    } elseif ($air) {
        # CPU fans idle much slower than pumps: warn below 250 rpm (or 60% of what it reads now, if that's lower),
        # but always above the 150 rpm "stopped" line. The stopped rule itself is the same as for a pump.
        $fanNow = if ($pump) { [double]$pump.Value } else { 400 }
        $cfg.PumpMinRpm = [int][Math]::Max(160, [Math]::Min(250, [Math]::Floor($fanNow * 0.6)))
    } else { $cfg.PumpMinRpm = 500 }     # config.json may be left over from an earlier air-cooler run
    if ($hotSeconds -gt 0) { $cfg | Add-Member -NotePropertyName CpuHotSeconds -NotePropertyValue $hotSeconds -Force }
    # remembered so LoopMedic notices a CPU swap (a new CPU needs its own limit)
    $cfg | Add-Member -NotePropertyName CpuName -NotePropertyValue ([string]$cpuHw.Name) -Force
    $cfg | ConvertTo-Json | Set-Content $cfgPath -Encoding UTF8
    Save-BoardFanAnswer $here $boardAnswer
    Write-Host ''
    Write-Host "Saved: $what = $(if ($pump) { "$($pump.Name) [$($cfg.PumpSensorId)]" } else { 'none (temperature only)' }), CPU limit = $(if ($maxTemp -gt 0) { "$maxTemp C" } else { 'none' })" -ForegroundColor Green

    # ---------------------------------------------------------------- 5
    Show-Step '5/6  Email alerts (optional)'
    $mailLive = 'C:\ProgramData\LoopMedic\mail.json'
    $mailHere = Join-Path $here 'mail.json'
    Remove-Item $mailHere -Force -ErrorAction SilentlyContinue
    $mailOld = $null
    try { if ((Test-Path $mailLive) -and (Test-TrustedFolder (Split-Path $mailLive))) { $mailOld = Get-Content $mailLive -Raw | ConvertFrom-Json } } catch { }
    Write-Host 'LoopMedic can email you when it powers this PC off, when a warning starts or clears, if its self-test fails, and if it can''t protect this PC at all.'
    Write-Host 'This needs a mail server you can send through (SMTP), e.g. your email provider''s, with an app password.'
    $askMail = if ($mailOld -and $mailOld.Enabled) { "Email alerts are already on (to $($mailOld.To)). Change them?" }
               else { "Set up a mail server for alerts? You can do this later by editing $mailLive" }
    if (Read-YesNo $askMail) {
        Add-Type -AssemblyName System.Security
        while ($true) {
            $server = (Read-Host 'Mail server (e.g. smtp.gmail.com)').Trim()
            $portIn = (Read-Host 'Port (press Enter for 587)').Trim()
            $port = 587; if ($portIn) { [void][int]::TryParse($portIn, [ref]$port) }
            if ($port -eq 465) { Write-Host 'Port 465 (SSL) is not supported - most providers also offer 587.' -ForegroundColor Yellow; $port = 587 }
            $security = if ($port -eq 25 -and -not (Read-YesNo 'Use encryption (STARTTLS)? Say N only for a local relay')) { 'none' } else { 'starttls' }
            $user = (Read-Host 'User name (usually your email address)').Trim()
            $sec = Read-Host 'Password or app password (hidden)' -AsSecureString
            $plain = [Runtime.InteropServices.Marshal]::PtrToStringBSTR([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec))
            $to = (Read-Host "Send alerts to (press Enter for $user)").Trim(); if (-not $to) { $to = $user }
            $monthly = Read-YesNo 'Also email a short monthly checkup? (6 lines, once a month - proof LoopMedic is running and email works)'
            # encrypted for this PC only (the same way LoopMedic does it), so no plain password is ever written
            $prot = ''
            if ($plain) {
                $bytes = [Text.Encoding]::UTF8.GetBytes($plain)
                $prot = [Convert]::ToBase64String([Security.Cryptography.ProtectedData]::Protect($bytes, [Text.Encoding]::UTF8.GetBytes('LoopMedic mail v1'), 'LocalMachine'))
            }
            $plain = $null
            $mail = [ordered]@{
                _read_me = 'LoopMedic email alerts. Edit in Notepad run as administrator; LoopMedic picks up changes within seconds. To change the password, type it into Password as plain text - LoopMedic encrypts it straight away.'
                _security = 'starttls = port 587 (most providers). none = port 25 (a local relay with no encryption). Port 465 (SSL) is not supported.'
                _monthly = 'MonthlyCheckup true = a short report once a month (the subject says "all good" or "needs a look").'
                Enabled = $true; Server = $server; Port = $port; Security = $security; Username = $user; Password = ''
                PasswordProtected = $prot; From = $user; To = $to; MonthlyCheckup = [bool]$monthly }
            $mail | ConvertTo-Json | Set-Content $mailHere -Encoding UTF8
            Write-Host 'Sending a test email...'
            $mailTest = Join-Path ([IO.Path]::GetTempPath()) ('LoopMedic-mail-test-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
            New-Item -ItemType Directory -Force $mailTest | Out-Null
            Copy-Item $mailHere $mailTest
            $res = & (Join-Path $here 'bin\LoopMedic.exe') --test-mail --root $mailTest --no-eventlog 2>&1 | ForEach-Object { "$_" }
            $code = $LASTEXITCODE
            Remove-Item $mailTest -Recurse -Force -ErrorAction SilentlyContinue
            $res | ForEach-Object { Write-Host "  $_" }
            if ($code -eq 0) { Write-Host 'Check your inbox (and spam folder). Email alerts will be on after install.' -ForegroundColor Green; break }
            if (-not (Read-YesNo 'That did not work. Enter the settings again?')) {
                Write-Host "Kept anyway - fix them later in $mailLive (the reason is above)." -ForegroundColor Yellow
                break
            }
        }
    } else {
        Write-Host "Skipped. To set it up later, edit $mailLive (as administrator) and set Enabled to true."
    }

    if ($isTest) {
        Write-Host 'Test mode: config.json saved; skipping live install.'
        Exit-Setup 0
    }
    Write-Host ''
    Write-Host "That's all the questions." -ForegroundColor White
    Write-Host 'In a real emergency you get a 30-second countdown (5 seconds if the CPU is already too hot), and you can cancel it.'
    Write-Host 'After that the PC powers off at once and unsaved work is lost.' -ForegroundColor Yellow
    if (-not (Read-YesNo 'Run the safe test and install LoopMedic (and its tray icon) so it runs at every startup?')) {
        Remove-Item (Join-Path $here 'mail.json'), (Join-Path $here 'board-fans.json') -Force -ErrorAction SilentlyContinue
        Write-Host 'Not installed. Run Install.bat again whenever you are ready.'
        Exit-Setup 0
    }
    Write-Host 'You can leave it now: the test takes about 70 seconds and the install follows on its own.' -ForegroundColor DarkGray

    # ---------------------------------------------------------------- 6
    Show-Step '6/6  Safe test, then install'
    # The test runs in its own temp folder, so nothing is left behind here.
    $guard = Join-Path $here 'bin\LoopMedic.exe'
    $testRoot = Join-Path ([IO.Path]::GetTempPath()) ('LoopMedic-setup-test-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
    New-Item -ItemType Directory -Force $testRoot | Out-Null
    Copy-Item $cfgPath, (Join-Path $here 'cpu-limits.json') $testRoot
    try {
        if ($pump) {
            Write-Host "Pretending the $what spins, then stops (nothing will power off). This takes about 70 seconds..."
            $out = & $guard --worker --root $testRoot --dry-run --no-eventlog --simulate-pump 0 --simulate-healthy 22 --duration 70 2>&1 | ForEach-Object { "$_" }
            $out | ForEach-Object { Write-Host "  $_" }
            Start-Sleep -Seconds 2    # the power-off helper writes its last line a moment later
            $testLog = Get-Content (Join-Path $testRoot 'loopmedic.log') -Raw -ErrorAction SilentlyContinue
            if ($testLog -match 'DRY RUN - trip' -and $testLog -match 'WOULD POWER OFF NOW') {
                Write-Host "TEST PASSED: LoopMedic reacted to a dead $what." -ForegroundColor Green
            } else {
                Write-Host 'TEST FAILED: LoopMedic did not react. Not installing. Send the lines above to whoever gave you this.' -ForegroundColor Red
                Exit-Setup 1
            }
        } else {
            $out = & $guard --worker --root $testRoot --once --no-eventlog 2>&1 | ForEach-Object { "$_" }
            $code = $LASTEXITCODE
            $out | ForEach-Object { Write-Host "  $_" }
            if ($code -ne 0) {
                Write-Host "TEST FAILED: LoopMedic can't read the CPU temperature. Not installing. Send the lines above to whoever gave you this." -ForegroundColor Red
                Exit-Setup 1
            }
        }
    } finally {
        Remove-Item $testRoot -Recurse -Force -ErrorAction SilentlyContinue
    }

    if ($isTest) {
        Write-Host 'Test mode: config.json saved; skipping live install.'
        Exit-Setup 0
    }
    Write-Host ''
    & (Join-Path $here 'Install-LoopMedic.ps1')
    Write-Host ''
    Write-Host 'Done. LoopMedic is running.' -ForegroundColor Green
    Write-Host 'Look for the green shield in the system tray (it may be under the ^ arrow).'
    Write-Host 'Click it for live pump / CPU / fan readings; right-click > Run test to see the alarm pop-up.'
    Write-Host 'Log: C:\ProgramData\LoopMedic\loopmedic.log'
    Exit-Setup 0
} catch {
    Write-Host ''
    Write-Host "ERROR: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host $_.ScriptStackTrace
    Exit-Setup 1
}
