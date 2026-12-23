<#
LoopMedic GUI Setup Wizard (WinForms, Carbon theme) - dot-sourced by Setup-LoopMedic.ps1.
Follows all setup UX rules: no express/auto-accept, live fastest-first fan list, nothing picked for the user.
Anything that takes time runs in its own process (Invoke-Tool), so the window never freezes and can be closed.
#>
function Start-LoopMedicGui {
    param([string]$Here, [switch]$Mock)

    function Find-Asset([string]$rel) {
        $p1 = Join-Path $Here $rel
        if (Test-Path $p1) { return $p1 }
        $p2 = Join-Path (Split-Path $Here) $rel
        if (Test-Path $p2) { return $p2 }
        return $p1
    }

    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing
    Add-Type -AssemblyName System.Security
    [System.Windows.Forms.Application]::EnableVisualStyles()
    # An error in a step shows a plain message instead of .NET's "Unhandled exception" box, whose Continue button
    # skipped the rest of the step and let setup carry on into more errors.
    try { [Windows.Forms.Application]::SetUnhandledExceptionMode([Windows.Forms.UnhandledExceptionMode]::CatchException) } catch { }
    [Windows.Forms.Application]::add_ThreadException({
        param($s, $e)
        $msg = $e.Exception.Message
        $st.Busy = ''; $st.Cancel = $false
        try { if ($ui.p1Log -and $st.Page -eq 1) { $ui.p1Log.AppendText("Problem: $msg`r`n") } } catch { }
        try { if ($ui.p6Log -and $st.Page -eq 6) { $ui.p6Log.AppendText("Problem: $msg`r`n"); $btnBack.Enabled = $true; $btnNext.Enabled = $true } } catch { }
        [Windows.Forms.MessageBox]::Show("Setup hit a problem and stopped this step:`n`n$msg`n`n" +
            'Nothing is installed until step 6 says Done. Close setup and run Install.bat again; if it keeps happening, ' +
            'report it on the LoopMedic GitHub page with this message.', 'LoopMedic Setup', 'OK', 'Error') | Out-Null
    })

    $cBg     = [Drawing.Color]::FromArgb(10, 11, 13)
    $cCard   = [Drawing.Color]::FromArgb(20, 22, 26)
    $cAlt    = [Drawing.Color]::FromArgb(15, 17, 21)
    $cLine   = [Drawing.Color]::FromArgb(36, 40, 48)
    $cText   = [Drawing.Color]::FromArgb(234, 237, 242)
    $cDim    = [Drawing.Color]::FromArgb(130, 140, 158)
    $cCyan   = [Drawing.Color]::FromArgb(26, 228, 255)
    $cGreen  = [Drawing.Color]::FromArgb(76, 194, 107)
    $cAmber  = [Drawing.Color]::FromArgb(240, 168, 48)

    $fHead  = New-Object Drawing.Font('Segoe UI Semibold', 15, [Drawing.FontStyle]::Regular, [Drawing.GraphicsUnit]::Pixel)
    $fSub   = New-Object Drawing.Font('Segoe UI', 12, [Drawing.FontStyle]::Regular, [Drawing.GraphicsUnit]::Pixel)
    $fBody  = New-Object Drawing.Font('Segoe UI', 12.5, [Drawing.FontStyle]::Regular, [Drawing.GraphicsUnit]::Pixel)
    $fBold  = New-Object Drawing.Font('Segoe UI Semibold', 12.5, [Drawing.FontStyle]::Regular, [Drawing.GraphicsUnit]::Pixel)
    $fMono  = New-Object Drawing.Font('Consolas', 11.5, [Drawing.FontStyle]::Regular, [Drawing.GraphicsUnit]::Pixel)

    try {
        Add-Type -MemberDefinition '[DllImport("shell32.dll")] public static extern int SetCurrentProcessExplicitAppUserModelID([MarshalAs(UnmanagedType.LPWStr)] string id);' -Name Sh -Namespace LmSetup -ErrorAction SilentlyContinue
        [LmSetup.Sh]::SetCurrentProcessExplicitAppUserModelID('LoopMedic.Setup') | Out-Null
    } catch { }

    $form = New-Object Windows.Forms.Form
    $form.Text = if ($Mock) { 'LoopMedic Setup (Mock Preview - Live Sensors)' } else { 'LoopMedic Setup' }
    $form.Size = New-Object Drawing.Size(620, 540)
    $form.StartPosition = 'CenterScreen'
    $form.FormBorderStyle = 'FixedDialog'
    $form.MaximizeBox = $false
    $form.BackColor = $cBg
    $form.ForeColor = $cText
    $form.Font = $fBody
    $icoPath = Join-Path $Here 'loopmedic.ico'
    if (Test-Path $icoPath) { $form.Icon = New-Object Drawing.Icon($icoPath) }
    try {
        Add-Type -MemberDefinition '[DllImport("dwmapi.dll")] public static extern int DwmSetWindowAttribute(IntPtr h, int a, ref int v, int s); [DllImport("kernel32.dll")] public static extern IntPtr GetConsoleWindow(); [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int c);' -Name Dwm -Namespace LmSetup -ErrorAction SilentlyContinue
        $cw = [LmSetup.Dwm]::GetConsoleWindow()
        if ($cw -ne [IntPtr]::Zero) { [LmSetup.Dwm]::ShowWindow($cw, 0) | Out-Null }
        $form.Add_HandleCreated({ $d = 1; [LmSetup.Dwm]::DwmSetWindowAttribute($form.Handle, 20, [ref]$d, 4) | Out-Null })
    } catch { }

    # Header
    $hdr = New-Object Windows.Forms.Panel
    $hdr.SetBounds(0, 0, 620, 56)
    $hdr.BackColor = $cAlt
    $form.Controls.Add($hdr)
    $pic = New-Object Windows.Forms.PictureBox
    $pic.SetBounds(18, 12, 32, 32)
    $pic.BackColor = $cAlt
    $pic.Add_Paint({
        param($s, $e)
        $g = $e.Graphics; $g.SmoothingMode = 'AntiAlias'
        $sh = [Drawing.PointF[]]@(
            (New-Object Drawing.PointF 16,3), (New-Object Drawing.PointF 26,7), (New-Object Drawing.PointF 26,15),
            (New-Object Drawing.PointF 23,23), (New-Object Drawing.PointF 16,28),
            (New-Object Drawing.PointF 9,23), (New-Object Drawing.PointF 6,15), (New-Object Drawing.PointF 6,7), (New-Object Drawing.PointF 16,3)
        )
        $p1 = New-Object Drawing.Pen($cText, 2.0); $p1.LineJoin = 'Round'
        $g.DrawLines($p1, $sh); $p1.Dispose()
        $pl = [Drawing.PointF[]]@(
            (New-Object Drawing.PointF 8,16.5), (New-Object Drawing.PointF 11.5,16.5), (New-Object Drawing.PointF 13.5,11),
            (New-Object Drawing.PointF 16.5,21), (New-Object Drawing.PointF 19.5,14.5), (New-Object Drawing.PointF 21,16.5), (New-Object Drawing.PointF 24,16.5)
        )
        $p2 = New-Object Drawing.Pen($cCyan, 2.0); $p2.LineJoin = 'Round'; $p2.StartCap = 'Round'; $p2.EndCap = 'Round'
        $g.DrawLines($p2, $pl); $p2.Dispose()
    })
    $hdr.Controls.Add($pic)
    $lblTitle = New-Object Windows.Forms.Label
    $lblTitle.SetBounds(58, 10, 360, 22)
    $lblTitle.Font = $fHead
    $lblTitle.Text = 'LoopMedic Setup'
    $hdr.Controls.Add($lblTitle)

    $lblStep = New-Object Windows.Forms.Label
    $lblStep.SetBounds(58, 32, 420, 16)
    $lblStep.Font = $fSub
    $lblStep.ForeColor = $cDim
    $lblStep.UseMnemonic = $false
    $hdr.Controls.Add($lblStep)

    # Footer buttons
    $ftr = New-Object Windows.Forms.Panel
    $ftr.SetBounds(0, 452, 620, 52)
    $ftr.BackColor = $cAlt
    $form.Controls.Add($ftr)

    function New-Btn($txt, $x, $w, $primary) {
        $b = New-Object Windows.Forms.Button
        $b.SetBounds($x, 10, $w, 30)
        $b.Text = $txt; $b.UseMnemonic = $false
        $b.FlatStyle = 'Flat'
        $b.FlatAppearance.BorderSize = 1
        $b.FlatAppearance.BorderColor = if ($primary) { $cCyan } else { $cLine }
        $b.BackColor = if ($primary) { $cCyan } else { $cCard }
        $b.ForeColor = if ($primary) { $cBg } else { $cText }
        $b.Font = $fBold
        $b.Cursor = [Windows.Forms.Cursors]::Hand
        return $b
    }
    function New-Box($x, $y, $w, $txt, $pw = $false) {
        $wrap = New-Object Windows.Forms.Panel
        $wrap.SetBounds($x, $y, $w, 24)
        $wrap.BackColor = $cLine
        $inner = New-Object Windows.Forms.Panel
        $inner.SetBounds(1, 1, $w - 2, 22)
        $inner.BackColor = $cCard
        $wrap.Controls.Add($inner)
        $tb = New-Object Windows.Forms.TextBox
        $tb.SetBounds(6, 3, $w - 14, 18)
        $tb.BorderStyle = 'None'
        $tb.BackColor = $cCard; $tb.ForeColor = $cText; $tb.Text = $txt
        if ($pw) { $tb.UseSystemPasswordChar = $true }
        $inner.Controls.Add($tb)
        $body.Controls.Add($wrap)
        return $tb
    }

    function New-Text($x, $y, $w, $h, $txt, $color = $cText, $font = $fBody) {
        $l = New-Object Windows.Forms.Label
        $l.SetBounds($x, $y, $w, $h); $l.UseMnemonic = $false
        $l.Font = $font; $l.ForeColor = $color; $l.Text = $txt
        $body.Controls.Add($l)
        return $l
    }
    function New-LogBox($y, $h) {
        $b = New-Object Windows.Forms.TextBox; $b.SetBounds(0, $y, 560, $h)
        $b.Multiline = $true; $b.ReadOnly = $true; $b.ScrollBars = 'Vertical'
        $b.BackColor = $cCard; $b.ForeColor = $cText; $b.BorderStyle = 'FixedSingle'; $b.Font = $fMono
        $body.Controls.Add($b)
        return $b
    }

    $btnBack = New-Btn 'Back' 388 90 $false
    $btnNext = New-Btn 'Next' 488 104 $true
    # a cyan button that can't be pressed yet must not look as if it can
    $btnNext.Add_EnabledChanged({
        $btnNext.BackColor = if ($btnNext.Enabled) { $cCyan } else { $cCard }
        $btnNext.FlatAppearance.BorderColor = if ($btnNext.Enabled) { $cCyan } else { $cLine }
    })
    $ftr.Controls.AddRange(@($btnBack, $btnNext))

    $body = New-Object Windows.Forms.Panel
    $body.SetBounds(20, 68, 566, 374)
    $body.BackColor = $cBg
    $form.Controls.Add($body)

    # State. Pages 1-6 are the six steps; 7 = "keep your settings?" and 9 = "nothing to watch" (both part of step 2).
    $st = @{
        Page = 1; Built = $false; PawnOk = $false; PawnTried = $false; Lhm = $null
        Air = $false; PumpId = ''; PumpName = ''; PumpRpm = 0; NoPump = $false; Picked = $false
        CpuHw = $null; CpuTemp = $null; MaxTemp = 85; HotSec = 30; Early = $false; LimitText = ''; Family = 0
        Fans = @(); FanRows = @(); Installed = $false
        Board = ''; All = @(); BoardAnswer = ''; BoardAskedFor = $null; BoardSteps = @()
        InstallDir = 'C:\ProgramData\LoopMedic'; OldDir = 'C:\ProgramData\PumpGuard'   # PumpGuard = LoopMedic's old name
        Old = $null; OldPump = $null; OldNote = ''; Keep = $null; OldMail = $null; Al = $null
        Busy = ''; Cancel = $false      # Busy: what the window is waiting for ('' = nothing)
    }

    # ---- running things without freezing the window ----
    function Join-Args([string[]]$List) {   # Start-Process doesn't quote: a user name with a space would split the path
        return (($List | ForEach-Object { if ($_ -match '\s') { '"' + ($_ -replace '(\\+)$', '$1$1') + '"' } else { $_ } }) -join ' ')
    }
    function Set-Busy([string]$What) { $st.Busy = $What; $st.Cancel = $false; $btnBack.Enabled = $false; $btnNext.Enabled = $false }
    # Runs one program and waits, with the window alive. Closing the window stops it (see FormClosing).
    # $OnTick gets the seconds so far. Returns the exit code, everything it printed and whether it was stopped.
    function Invoke-Tool([string]$File, [string[]]$List, [scriptblock]$OnTick) {
        $out = [IO.Path]::GetTempFileName(); $err = [IO.Path]::GetTempFileName()
        try {
            $proc = Start-Process -FilePath $File -ArgumentList (Join-Args $List) -NoNewWindow -PassThru -RedirectStandardOutput $out -RedirectStandardError $err
            $null = $proc.Handle    # without this, Windows PowerShell can't read the exit code later
            $t0 = [DateTime]::UtcNow
            while (-not $proc.HasExited) {
                [Windows.Forms.Application]::DoEvents()
                if ($st.Cancel) { try { $proc.Kill(); [void]$proc.WaitForExit(5000) } catch { }; break }
                if ($OnTick) { & $OnTick ([int]([DateTime]::UtcNow - $t0).TotalSeconds) }
                Start-Sleep -Milliseconds 80
            }
            $text = (@($out, $err) | ForEach-Object { Get-Content -LiteralPath $_ -ErrorAction SilentlyContinue }) -join "`r`n"
            return [pscustomobject]@{ Code = $(if ($st.Cancel) { -1 } else { $proc.ExitCode }); Text = $text.Trim(); Cancelled = [bool]$st.Cancel }
        } finally { Remove-Item -LiteralPath $out, $err -Force -ErrorAction SilentlyContinue }
    }
    function Invoke-Script([string]$File, [scriptblock]$OnTick) {
        return Invoke-Tool (Join-Path $PSHOME 'powershell.exe') @('-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', $File) $OnTick
    }

    # ---- settings from an earlier install: only from a folder an administrator owns ----
    function Read-OldSettings($Temps) {
        foreach ($dir in $st.InstallDir, $st.OldDir) {
            $p = Join-Path $dir 'config.json'
            if (-not (Test-Path -LiteralPath $p) -or -not (Test-TrustedFolder $dir)) { continue }
            try {
                $old = Get-Content -LiteralPath $p -Raw | ConvertFrom-Json
                $what = if ([string]$old.CoolerType -eq 'air') { 'CPU fan' } else { 'pump' }
                $pump = if ($old.PumpSensorId) { $st.Fans | Where-Object { $_.Identifier.ToString() -eq $old.PumpSensorId } | Select-Object -First 1 }
                $minSpin = if ($what -eq 'pump') { 500 } else { 160 }
                if ($old.CpuName -and $old.CpuName -ne $st.CpuHw.Name) { $st.OldNote = 'LoopMedic is already installed, but your CPU has changed. Please choose the settings again.' }
                elseif ($old.PumpSensorId -and -not ($pump -and [double]$pump.Value -ge $minSpin)) { $st.OldNote = "LoopMedic is already installed, but your saved $what is missing or not spinning. Please choose the settings again." }
                elseif ($pump -or ([double]$old.CpuMaxTempC -gt 0 -and $st.CpuTemp)) {
                    $st.Old = $old; $st.OldPump = $pump
                    if ($old.CpuTempSensorId) {
                        $t = $Temps | Where-Object { $_.Identifier.ToString() -eq $old.CpuTempSensorId } | Select-Object -First 1
                        if ($t) { $st.CpuTemp = $t }
                    }
                }
            } catch { }
            break
        }
        try {
            $m = Join-Path $st.InstallDir 'mail.json'
            if ((Test-Path -LiteralPath $m) -and (Test-TrustedFolder $st.InstallDir)) { $st.OldMail = Get-Content -LiteralPath $m -Raw | ConvertFrom-Json }
        } catch { }
    }

    # ---- CPU limit: the same table the watchdog uses ----
    function Get-Limits {
        if (-not $st.Limits) { $st.Limits = Get-Content (Find-Asset 'cpu-limits.json') -Raw | ConvertFrom-Json }
        return $st.Limits
    }
    function Get-Advice($Chip) {
        if (-not $Chip) {
            $f = [double](Get-Limits).fallbackTripC
            return @{ Trip = $f; Hot = 30; Why = "This CPU isn't in LoopMedic's list, so $f C is the safe default. If you know your CPU's family, pick it below." }
        }
        $tj = [double]$Chip.tjmax
        if ($Chip.runsAtLimit) {
            $hs = if ($Chip.hotSeconds) { [int]$Chip.hotSeconds } else { 30 }
            return @{ Trip = $tj; Hot = $hs; Why = "$($Chip.family): the maker's maximum is $tj C, and these CPUs are designed to run right at it under heavy load. That's why LoopMedic waits $hs seconds." }
        }
        return @{ Trip = $tj - 5; Hot = 30; Why = "$($Chip.family): the maker's maximum is $tj C. Normal heavy use stays below $($tj - 5) C, so staying there means cooling has failed." }
    }
    function Get-MatchedChip { return ((Get-Limits).chips | Where-Object { [string]$st.CpuHw.Name -match $_.match } | Select-Object -First 1) }

    # ---- alerts: what the user typed survives Back, and an earlier install's alerts are the starting point ----
    function Initialize-Alerts {
        if ($st.Al) { return }
        $o = $st.OldMail
        function Old($k, $def) { if ($o -and $null -ne $o.$k -and "$($o.$k)" -ne '') { $o.$k } else { $def } }
        $st.Al = @{
            Ntfy = [bool](Old 'NtfyEnabled' $false); NtfyServer = [string](Old 'NtfyServer' 'https://ntfy.sh'); Topic = ''
            Disc = [bool](Old 'DiscordEnabled' $false); Webhook = ''
            Smtp = [bool](Old 'Enabled' $false); Server = [string](Old 'Server' 'smtp.gmail.com'); Port = [string](Old 'Port' '587')
            User = [string](Old 'Username' ''); Pass = ''; To = [string](Old 'To' ''); Monthly = [bool](Old 'MonthlyCheckup' $false)
        }
        if ($st.Al.Server -eq 'smtp.example.com') { $st.Al.Server = 'smtp.gmail.com' }    # the switched-off template
    }
    function Test-OldSecret([string]$Name) { return [bool]($st.OldMail -and ($st.OldMail.$Name -or $st.OldMail."${Name}Protected")) }
    function Save-Alerts {
        $st.Al = @{
            Ntfy = $ui.chkNtfy.Checked; NtfyServer = $ui.txtNtfySrv.Text.Trim(); Topic = $ui.txtNtfyTopic.Text.Trim()
            Disc = $ui.chkDisc.Checked; Webhook = $ui.txtDiscUrl.Text.Trim()
            Smtp = $ui.chkSmtp.Checked; Server = $ui.txtServer.Text.Trim(); Port = $ui.txtPort.Text.Trim(); User = $ui.txtUser.Text.Trim()
            Pass = $ui.txtPass.Text; To = $ui.txtTo.Text.Trim(); Monthly = $ui.chkMonthly.Checked
        }
    }
    # What's missing or wrong in the alert settings, in plain words ('' = fine).
    function Get-AlertProblem {
        $a = $st.Al
        if ($a.Ntfy) {
            if ($a.NtfyServer -and $a.NtfyServer -notmatch '^https?://') { return 'The ntfy server must start with https://' }
            if (-not $a.Topic -and -not (Test-OldSecret 'NtfyTopic')) { return 'ntfy is ticked but has no topic. Press "Random topic", or untick ntfy.' }
        }
        if ($a.Disc) {
            if (-not $a.Webhook -and -not (Test-OldSecret 'DiscordWebhook')) { return 'Discord is ticked but has no webhook address. Paste it in, or untick Discord.' }
            if ($a.Webhook -and $a.Webhook -notmatch '^https://') { return 'The Discord webhook address must start with https://' }
        }
        if ($a.Smtp) {
            $port = 0
            if (-not $a.Server) { return 'Email is ticked but has no mail server. Fill it in, or untick Email.' }
            if (-not ([int]::TryParse($a.Port, [ref]$port) -and $port -ge 1 -and $port -le 65535)) { return 'The email port must be a number. Most providers use 587.' }
            if ($port -eq 465) { return 'Port 465 is not supported. Use 587, which most providers also offer.' }
            if (-not $a.User) { return 'Email is ticked but has no user name. That is usually your email address.' }
        }
        return ''
    }
    function Protect-Text([string]$Text) {
        return [Convert]::ToBase64String([Security.Cryptography.ProtectedData]::Protect([Text.Encoding]::UTF8.GetBytes($Text), [Text.Encoding]::UTF8.GetBytes('LoopMedic mail v1'), 'LocalMachine'))
    }
    function Build-MailDoc {
        $a = $st.Al; $o = $st.OldMail
        $port = 587; [void][int]::TryParse($a.Port, [ref]$port)
        # a new secret is encrypted; a blank box keeps the one from the earlier install
        $sec = @{}
        foreach ($p in @(@('Password', $a.Smtp, $a.Pass), @('NtfyTopic', $a.Ntfy, $a.Topic), @('DiscordWebhook', $a.Disc, $a.Webhook))) {
            $k = $p[0]
            if ($p[1] -and $p[2]) { $sec[$k] = ''; $sec["${k}Protected"] = Protect-Text $p[2] }
            else { $sec[$k] = $(if ($o -and $o.$k) { [string]$o.$k } else { '' }); $sec["${k}Protected"] = $(if ($o -and $o."${k}Protected") { [string]$o."${k}Protected" } else { '' }) }
        }
        $sameUser = $o -and $o.Username -eq $a.User
        return [ordered]@{
            _read_me = 'LoopMedic alerts. Edit as administrator; LoopMedic picks up changes within seconds.'
            Enabled = $a.Smtp; Server = $a.Server; Port = $port
            Security = $(if ($port -eq 25 -and $o -and $o.Security -eq 'none') { 'none' } else { 'starttls' })
            Username = $a.User; Password = $sec.Password; PasswordProtected = $sec.PasswordProtected
            From = $(if ($sameUser -and $o.From) { [string]$o.From } else { $a.User })
            To = $(if ($a.To) { $a.To } else { $a.User })
            MonthlyCheckup = $a.Monthly
            NtfyEnabled = $a.Ntfy; NtfyServer = $(if ($a.NtfyServer) { $a.NtfyServer } else { 'https://ntfy.sh' })
            NtfyTopic = $sec.NtfyTopic; NtfyTopicProtected = $sec.NtfyTopicProtected
            DiscordEnabled = $a.Disc; DiscordWebhook = $sec.DiscordWebhook; DiscordWebhookProtected = $sec.DiscordWebhookProtected
        }
    }

    # Helper to probe sensors once PawnIO + build are ready
    function Ensure-Sensors {
        if ($st.Lhm) { return }
        $form.Cursor = [Windows.Forms.Cursors]::WaitCursor
        try {
        Add-Type -Path (Find-Asset 'lhm\LibreHardwareMonitorLib.dll')
        $c = New-Object LibreHardwareMonitor.Hardware.Computer
        $c.IsCpuEnabled = $true; $c.IsMotherboardEnabled = $true; $c.IsControllerEnabled = $false
        $c.Open()
        $st.Lhm = $c
        $null = Get-LhmSensors $c
        Start-Sleep -Milliseconds 900
        $all = Get-LhmSensors $c
        $st.All = $all
        $st.Board = [string]($c.Hardware | Where-Object { $_.HardwareType.ToString() -eq 'Motherboard' } | Select-Object -First 1).Name
        $st.CpuHw = $c.Hardware | Where-Object { $_.HardwareType.ToString() -eq 'Cpu' } | Select-Object -First 1
        $st.Fans = @($all | Where-Object { $_.SensorType.ToString() -eq 'Fan' -and $_.Hardware.HardwareType.ToString() -ne 'Cpu' } |
            Sort-Object -Property @{ Expression = { [double]$_.Value }; Descending = $true })
        $temps = @($all | Where-Object { $_.SensorType.ToString() -eq 'Temperature' -and $_.Hardware.HardwareType.ToString() -eq 'Cpu' })
        $st.CpuTemp = $temps | Where-Object { $_.Name -match 'Tctl|Tdie' } | Select-Object -First 1
        if (-not $st.CpuTemp) { $st.CpuTemp = $temps | Where-Object { $_.Name -match 'Package' } | Select-Object -First 1 }
        if (-not $st.CpuTemp) { $st.CpuTemp = $temps | Where-Object { $_.Name -match 'Core Max' } | Select-Object -First 1 }
        } finally { $form.Cursor = [Windows.Forms.Cursors]::Default }
        Read-OldSettings $temps
    }
    function Get-LhmSensors($c) {
        $l = @()
        foreach ($h in $c.Hardware) { $h.Update(); $l += $h.Sensors; foreach ($s in $h.SubHardware) { $s.Update(); $l += $s.Sensors } }
        return $l
    }

    $ui = @{}
    $fanTimer = New-Object Windows.Forms.Timer
    $fanTimer.Interval = 1000
    $fanTimer.Add_Tick({
        try {
            if ($st.Page -ne 3 -or -not $ui.lvFans -or -not $st.Lhm) { return }
            $null = Get-LhmSensors $st.Lhm
            $lv = $ui.lvFans
            for ($i = 0; $i -lt $lv.Items.Count; $i++) {
                $f = $lv.Items[$i].Tag
                $lv.Items[$i].SubItems[1].Text = ('{0:N0} rpm' -f [double]$f.Value)
            }
            if ($st.Fans.Count) { Update-FanPage }
        } catch { }
    })

    # ASUS: something spinning on the board's second sensor chip? The same question the tray would ask, in a window of
    # its own after the pump is picked. Returns the answer ('' = closed without one, so the tray asks later).
    function Show-BoardFanAsk($ask) {
        $d = New-Object Windows.Forms.Form
        $d.Text = 'LoopMedic Setup'; $d.FormBorderStyle = 'FixedDialog'; $d.MaximizeBox = $false; $d.MinimizeBox = $false
        $d.StartPosition = 'CenterParent'; $d.BackColor = $cBg; $d.ForeColor = $cText; $d.Font = $fBody; $d.ShowInTaskbar = $false
        if ($form.Icon) { $d.Icon = $form.Icon }
        $d.Add_HandleCreated({ $v = 1; try { [LmSetup.Dwm]::DwmSetWindowAttribute($this.Handle, 20, [ref]$v, 4) | Out-Null } catch { } })
        $d.Tag = ''
        $w = 464
        function Add-Text($t, $font, $color, $y) {
            $l = New-Object Windows.Forms.Label; $l.Font = $font; $l.ForeColor = $color; $l.Text = $t
            $l.MaximumSize = New-Object Drawing.Size($w, 0); $l.AutoSize = $true; $l.Location = New-Object Drawing.Point(18, $y)
            $d.Controls.Add($l)
            return ($y + $l.PreferredHeight)
        }
        $y = (Add-Text $ask.Title $fHead $cText 16) + 8
        $y = (Add-Text $ask.Text $fBody $cText $y) + 8
        if ($ask.More) { $y = (Add-Text $ask.More $fSub $cDim $y) + 8 }
        $y += 8
        $n = $ask.Choices.Count; $bw = [int](($w - 8 * ($n - 1)) / $n)
        for ($i = 0; $i -lt $n; $i++) {
            $b = New-Btn $ask.Choices[$i][1] (18 + $i * ($bw + 8)) $bw $false
            $b.Top = $y; $b.Tag = $ask.Choices[$i][0]
            $b.Add_Click({ $f = $this.FindForm(); $f.Tag = $this.Tag; $f.Close() })
            $d.Controls.Add($b)
        }
        $d.ClientSize = New-Object Drawing.Size(500, ($y + 46))
        [void]$d.ShowDialog($form)
        $answer = [string]$d.Tag
        $d.Dispose()
        if ($answer -eq 'move') {
            $i = 0
            $steps = ($ask.Steps | ForEach-Object { $i++; "$i. $_" }) -join "`n`n"
            [void][Windows.Forms.MessageBox]::Show($form, "When setup is done:`n`n$steps", 'LoopMedic Setup', 'OK', 'Information')
        }
        return $answer
    }

    # Asked once per pump choice (not again after Back, unless another pump was picked).
    function Invoke-BoardFanAsk {
        if ($st.BoardAskedFor -eq "pump:$($st.PumpId)") { return }
        $st.BoardAnswer = ''; $st.BoardSteps = @()
        $ask = Get-BoardFanAsk $st.Board $st.All $st.PumpId $(if ($st.CpuTemp) { $st.CpuTemp.Identifier.ToString() })
        if ($ask) {
            $st.BoardAnswer = Show-BoardFanAsk $ask
            if ($st.BoardAnswer -eq 'move') { $st.BoardSteps = @($ask.Steps) }
        }
        $st.BoardAskedFor = "pump:$($st.PumpId)"
    }

    # Step 3: Next needs a choice. Ticking "not on a header" clears the picked fan; picking a fan unticks it.
    function Update-FanPage {
        $what = if ($st.Air) { 'CPU fan' } else { 'pump' }
        $picked = $ui.lvFans.SelectedItems.Count -gt 0
        $btnNext.Enabled = $picked -or $ui.chkNoPump.Checked
        $msg = ''
        if ($ui.chkNoPump.Checked) {
            if (-not $st.CpuTemp) { $msg = "LoopMedic can't read this CPU's temperature, so it needs a $what to watch. Please pick one."; $btnNext.Enabled = $false }
        } elseif ($picked) {
            $v = [double]$ui.lvFans.SelectedItems[0].Tag.Value
            if ($st.Air -and $v -le 150) {
                $msg = 'That fan is not spinning right now. If it is your CPU fan, it probably stops when the PC is idle ("zero RPM" or "fan stop" mode), and LoopMedic ' +
                       'would see that as a dead fan. Turn that mode off in the BIOS or your fan app and run setup again, pick another fan, or tick the box above.'
                $btnNext.Enabled = $false
            } elseif (-not $st.Air -and $v -lt 500) {
                $msg = 'That one is under 500 rpm, so it is not a running pump. Pick the one your pump is plugged into, or tick the box above.'
                $btnNext.Enabled = $false
            } elseif (-not $st.Air -and $v -lt 1000) { $msg = "That's slow for a pump. Please check it isn't a case fan." }
            elseif ($st.Air -and $v -lt 300) { $msg = 'That fan is very slow. Make sure it never stops completely when the PC is idle.' }
        } elseif (-not $st.Air -and $st.Fans.Count -gt 0 -and -not ($st.Fans | Where-Object { [double]$_.Value -ge 1000 })) {
            $msg = 'None of these is spinning at pump speed. Some coolers only report their pump over USB to their own app. If yours does, tick the box above.'
        }
        if ($ui.lblFanWarn.Text -ne $msg) { $ui.lblFanWarn.Text = $msg }
        $ui.lvFans.Invalidate()
    }
    function Update-LimitText {
        $chip = if ($ui.cmbChips.SelectedIndex -gt 0) { (Get-Limits).chips[$ui.cmbChips.SelectedIndex - 1] } else { Get-MatchedChip }
        $adv = Get-Advice $chip
        $st.HotSec = $adv.Hot       # belongs to the CPU family, not to the number typed
        $ui.lblHot.Text = "C or hotter for $($adv.Hot) seconds."
        $ui.lblWhy.Text = $adv.Why
        return $adv
    }

    function Show-Page([int]$n) {
        $fanTimer.Stop()
        $st.Page = $n
        $body.Controls.Clear()
        $btnBack.Enabled = ($n -gt 1 -and -not $st.Installed)
        $btnNext.Enabled = $true
        $btnNext.Text = if ($n -eq 6) { 'Test & Install' } else { 'Next' }
        $what = if ($st.Air) { 'CPU fan' } else { 'pump' }

        if ($n -eq 1) {
            $lblStep.Text = 'Step 1 of 6 - Getting ready'
            $null = New-Text 0 0 560 40 'Setup is putting LoopMedic together on this PC and checking for PawnIO, the small driver it needs to read your fan speeds and temperature.'
            $ui.p1Log = New-LogBox 48 230
            $ui.p1Info = New-Text 0 290 400 76 '' $cDim $fSub
            $b = New-Btn 'Install PawnIO' 410 150 $true
            $b.Top = 290; $b.Visible = $false
            $b.Add_Click({ Install-PawnIO })
            $body.Controls.Add($b); $ui.p1InstallPawn = $b
            if ($st.Built) { $ui.p1Log.AppendText("LoopMedic is ready.`r`n"); Update-DriverState }
        }
        elseif ($n -eq 9) {
            $lblStep.Text = "Step 2 of 6 - Setup can't continue"
            $null = New-Text 0 0 560 26 "LoopMedic can't find anything to watch on this PC." $cAmber $fBold
            $null = New-Text 0 34 560 150 ("It found no fan speeds and no CPU temperature, so it couldn't protect this PC. Nothing has been installed.`r`n`r`n" +
                "If you just installed PawnIO, restart the PC and run Install.bat again. If it still finds nothing, this motherboard probably isn't supported yet. " +
                "Please report it on the LoopMedic GitHub page.")
            $btnNext.Enabled = $false
        }
        elseif ($n -eq 7) {
            $lblStep.Text = 'Step 2 of 6 - Your current settings'
            $o = $st.Old; $oldAir = [string]$o.CoolerType -eq 'air'
            $null = New-Text 0 0 560 24 'LoopMedic is already installed with these settings:' $cText $fBold
            $hot = Get-KeptHotSeconds $o (Get-Limits) ([string]$st.CpuHw.Name)
            $lines = @("Cooler:   $(if ($oldAir) { 'air cooler' } else { 'AIO or water loop' })",
                "$(if ($oldAir) { 'CPU fan' } else { 'Pump' }):   $(if ($st.OldPump) { '{0} ({1:N0} rpm now)' -f $st.OldPump.Name, [double]$st.OldPump.Value } else { 'none, CPU temperature only' })",
                "CPU limit:   $(if ([double]$o.CpuMaxTempC -gt 0) { "$($o.CpuMaxTempC) C for $hot seconds" } else { 'the suggested one for your CPU' })",
                "Early warning:   $(if ($o.EarlyWarning) { 'on' } else { 'off' })")
            $null = New-Text 10 32 550 92 ($lines -join "`r`n")
            $null = New-Text 0 134 560 24 'Keep these settings?' $cText $fBold
            $r1 = New-Object Windows.Forms.RadioButton; $r1.SetBounds(10, 162, 540, 28); $r1.Text = 'Yes, keep them'; $r1.Checked = ($st.Keep -eq $true)
            $r2 = New-Object Windows.Forms.RadioButton; $r2.SetBounds(10, 194, 540, 28); $r2.Text = 'No, choose again'; $r2.Checked = ($st.Keep -eq $false)
            $go = { $btnNext.Enabled = $ui.rbKeep.Checked -or $ui.rbNew.Checked }
            $ui.rbKeep = $r1; $ui.rbNew = $r2
            $r1.Add_CheckedChanged($go); $r2.Add_CheckedChanged($go)
            $body.Controls.AddRange(@($r1, $r2))
            & $go
        }
        elseif ($n -eq 2) {
            $lblStep.Text = 'Step 2 of 6 - Your CPU cooler'
            $y = 0
            if ($st.OldNote) { $null = New-Text 0 0 560 40 $st.OldNote $cAmber; $y = 48 }
            $null = New-Text 0 $y 560 26 'What cools your CPU?' $cText $fBold
            $rbAio = New-Object Windows.Forms.RadioButton; $rbAio.SetBounds(10, ($y + 40), 540, 30)
            $rbAio.Text = 'A liquid cooler: an all-in-one (AIO) or a custom water loop. It has a pump.'; $rbAio.Checked = (-not $st.Air)
            $rbAir = New-Object Windows.Forms.RadioButton; $rbAir.SetBounds(10, ($y + 78), 540, 30)
            $rbAir.Text = 'An air cooler: a metal heatsink with a fan on it.'; $rbAir.Checked = $st.Air
            $body.Controls.AddRange(@($rbAio, $rbAir))
            $ui.rbAio = $rbAio; $ui.rbAir = $rbAir
        }
        elseif ($n -eq 3) {
            $lblStep.Text = "Step 3 of 6 - Pick your $what"
            $null = New-Text 0 0 560 24 "Fan speeds on your motherboard, live (fastest on top). Which one is your ${what}?"

            $lvFans = New-Object Windows.Forms.ListView; $lvFans.SetBounds(0, 30, 560, 225)
            $lvFans.View = 'Details'; $lvFans.FullRowSelect = $true; $lvFans.MultiSelect = $false; $lvFans.HeaderStyle = 'Nonclickable'
            $lvFans.BackColor = $cCard; $lvFans.ForeColor = $cText; $lvFans.BorderStyle = 'FixedSingle'; $lvFans.OwnerDraw = $true
            [void]$lvFans.Columns.Add('Fan connector', 340); [void]$lvFans.Columns.Add('Speed', 218)
            $lvFans.Add_DrawColumnHeader({
                param($s, $e)
                $b = New-Object Drawing.SolidBrush($cAlt); $e.Graphics.FillRectangle($b, $e.Bounds); $b.Dispose()
                $p = New-Object Drawing.Pen($cLine); $e.Graphics.DrawLine($p, $e.Bounds.Left, $e.Bounds.Bottom - 1, $e.Bounds.Right, $e.Bounds.Bottom - 1); $p.Dispose()
                $tb = New-Object Drawing.SolidBrush($cDim)
                $e.Graphics.DrawString($e.Header.Text, $fSub, $tb, $e.Bounds.X + 8, $e.Bounds.Y + 4)
                $tb.Dispose()
            })
            $lvFans.Add_DrawItem({ param($s, $e); $e.DrawDefault = $false })
            $lvFans.Add_DrawSubItem({
                param($s, $e)
                $sel = $e.Item.Selected
                $bg = New-Object Drawing.SolidBrush($(if ($sel) { [Drawing.Color]::FromArgb(30, 42, 56) } else { $cCard }))
                $e.Graphics.FillRectangle($bg, $e.Bounds); $bg.Dispose()
                $fg = New-Object Drawing.SolidBrush($(if ($sel) { $cCyan } elseif ($ui.chkNoPump -and $ui.chkNoPump.Checked) { $cDim } else { $cText }))
                $e.Graphics.DrawString($e.SubItem.Text, $fBody, $fg, $e.Bounds.X + 8, $e.Bounds.Y + 4)
                $fg.Dispose()
            })
            foreach ($f in $st.Fans) {
                $it = New-Object Windows.Forms.ListViewItem($f.Name)
                [void]$it.SubItems.Add(('{0:N0} rpm' -f [double]$f.Value))
                $it.Tag = $f
                [void]$lvFans.Items.Add($it)
                if ($st.PumpId -and $f.Identifier.ToString() -eq $st.PumpId) { $it.Selected = $true }
            }
            # Nothing is picked for the user: the fastest fan is often a case fan.
            $body.Controls.Add($lvFans)

            $chkNoPump = New-Object Windows.Forms.CheckBox; $chkNoPump.SetBounds(0, 263, 560, 24); $chkNoPump.UseMnemonic = $false
            $chkNoPump.Text = "My $what isn't in this list. Watch the CPU temperature only."
            $chkNoPump.Checked = $st.NoPump
            $body.Controls.Add($chkNoPump)
            $ui.lblFanWarn = New-Text 0 292 560 80 '' $cAmber
            $ui.lvFans = $lvFans; $ui.chkNoPump = $chkNoPump
            $lvFans.Add_SelectedIndexChanged({ if ($ui.lvFans.SelectedItems.Count -gt 0) { $ui.chkNoPump.Checked = $false }; Update-FanPage })
            $chkNoPump.Add_CheckedChanged({ if ($ui.chkNoPump.Checked) { $ui.lvFans.SelectedItems.Clear() }; Update-FanPage })
            if ($st.Fans.Count -eq 0) {
                $chkNoPump.Checked = $true; $chkNoPump.Enabled = $false
                $null = Update-FanPage
                $ui.lblFanWarn.Text = 'No fan speeds were found on this motherboard, so LoopMedic will watch the CPU temperature only.'
            } else { Update-FanPage }
            $fanTimer.Start()
        }
        elseif ($n -eq 4) {
            $lblStep.Text = 'Step 4 of 6 - CPU temperature limit'
            if (-not $st.CpuTemp) {
                $null = New-Text 0 0 560 60 "LoopMedic can't read this CPU's temperature, so it can only watch your $what. If the $what keeps spinning but the CPU overheats, LoopMedic won't notice." $cAmber
                $y = 76
            } else {
                $null = New-Text 0 0 560 22 "$($st.CpuHw.Name), now at $('{0:N0}' -f [double]$st.CpuTemp.Value) C" $cDim
                $null = New-Text 0 38 246 22 'Power the PC off if the CPU stays at' $cText $fBold
                $ui.txtLimit = New-Box 246 35 52 ''
                $ui.lblHot = New-Text 306 38 254 22 '' $cText $fBold
                $ui.lblWhy = New-Text 0 70 560 54 '' $cDim
                $null = New-Text 0 134 246 22 'Wrong CPU family? Pick yours:'
                $cmb = New-Object Windows.Forms.ComboBox; $cmb.SetBounds(246, 131, 314, 24)
                $cmb.DropDownStyle = 'DropDownList'; $cmb.BackColor = $cCard; $cmb.ForeColor = $cText
                [void]$cmb.Items.Add('(use the one setup found)')
                foreach ($ch in (Get-Limits).chips) { [void]$cmb.Items.Add([string]$ch.family) }
                $cmb.SelectedIndex = $st.Family
                $body.Controls.Add($cmb); $ui.cmbChips = $cmb
                $null = New-Text 0 164 560 20 "Your own limit can be from 60 to 105. This check can't be turned off." $cDim $fSub
                $adv = Update-LimitText
                $ui.txtLimit.Text = if ($st.LimitText) { $st.LimitText } else { "$($adv.Trip)" }
                $cmb.Add_SelectedIndexChanged({ $a = Update-LimitText; $ui.txtLimit.Text = "$($a.Trip)" })
                $y = 200
            }
            $ui.chkEarly = $null
            if ($st.PumpId) {       # it watches a speed: nothing to offer when only the temperature is watched
                $c = New-Object Windows.Forms.CheckBox; $c.SetBounds(0, $y, 560, 24); $c.Font = $fBold; $c.UseMnemonic = $false
                $c.Text = "Also warn me if the $what slowly gets weaker (experimental)"; $c.Checked = $st.Early
                $body.Controls.Add($c); $ui.chkEarly = $c
                $null = New-Text 18 ($y + 26) 540 54 ("LoopMedic learns your ${what}'s normal speed for about 5 days, then shows a warning if it runs 12% slower for 3 days. " +
                    'It never powers the PC off for this. It may give false warnings.') $cDim
            }
        }
        elseif ($n -eq 5) {
            Initialize-Alerts; $a = $st.Al
            $lblStep.Text = 'Step 5 of 6 - Alerts (optional)'
            $null = New-Text 0 0 560 20 'Get a message when something goes wrong. To skip this, leave the boxes empty and press Next.' $cDim $fSub
            function Add-Hint($x, $y, $w, $t) { $null = New-Text $x $y $w 15 $t $cDim $fSub }
            function Add-Check($x, $y, $w, $t, $on, $font = $fBold) {
                $c = New-Object Windows.Forms.CheckBox; $c.SetBounds($x, $y, $w, 22); $c.UseMnemonic = $false; $c.Font = $font; $c.Text = $t; $c.Checked = $on
                $body.Controls.Add($c); return $c
            }
            $keepIt = ' (saved, blank = keep)'
            $ui.chkNtfy = Add-Check 0 24 560 'Phone notification with the free ntfy app (subscribe to the same topic in the app)' $a.Ntfy
            Add-Hint 20 46 190 'Server'; Add-Hint 228 46 228 "Topic$(if (Test-OldSecret 'NtfyTopic') { $keepIt })"
            $ui.txtNtfySrv = New-Box 20 62 200 $a.NtfyServer
            $ui.txtNtfyTopic = New-Box 228 62 220 $a.Topic
            $btnGen = New-Btn 'Random topic' 456 104 $false; $btnGen.Top = 61; $btnGen.Height = 25
            $btnGen.Add_Click({ $ui.txtNtfyTopic.Text = 'loopmedic-' + [guid]::NewGuid().ToString('N').Substring(0, 24); $ui.chkNtfy.Checked = $true })
            $body.Controls.Add($btnGen)

            $ui.chkDisc = Add-Check 0 96 560 "Discord message: webhook address$(if (Test-OldSecret 'DiscordWebhook') { $keepIt })" $a.Disc
            $ui.txtDiscUrl = New-Box 20 120 540 $a.Webhook

            $ui.chkSmtp = Add-Check 0 154 560 'Email' $a.Smtp
            Add-Hint 20 176 180 'Mail server'; Add-Hint 228 176 60 'Port'; Add-Hint 296 176 260 'User name (usually your email address)'
            $ui.txtServer = New-Box 20 192 200 $a.Server
            $ui.txtPort = New-Box 228 192 60 $a.Port
            $ui.txtUser = New-Box 296 192 264 $a.User
            Add-Hint 20 220 204 "App password$(if (Test-OldSecret 'Password') { $keepIt })"; Add-Hint 228 220 330 'Send alerts to (blank = your user name)'
            $ui.txtPass = New-Box 20 236 200 $a.Pass $true
            $ui.txtTo = New-Box 228 236 332 $a.To
            Add-Hint 20 264 540 'Gmail, Outlook and most big providers need an app password here, not your normal one.'
            $ui.chkMonthly = Add-Check 20 282 400 'Also email a short monthly checkup' $a.Monthly $fBody

            $btnTestAlert = New-Btn 'Send test alert' 0 140 $false; $btnTestAlert.Top = 318
            $btnTestAlert.Add_Click({ Send-TestAlert })
            $r = New-Object Windows.Forms.TextBox; $r.SetBounds(150, 312, 410, 58); $r.Multiline = $true; $r.ReadOnly = $true
            $r.Add_TextChanged({ $ui.lblAlertRes.ScrollBars = if ($ui.lblAlertRes.Text.Length -gt 190) { 'Vertical' } else { 'None' } })
            $r.BackColor = $cBg; $r.ForeColor = $cDim; $r.BorderStyle = 'None'; $r.TabStop = $false
            $body.Controls.AddRange(@($btnTestAlert, $r))
            $ui.btnTestAlert = $btnTestAlert; $ui.lblAlertRes = $r
        }
        elseif ($n -eq 6) {
            $lblStep.Text = 'Step 6 of 6 - Test and install'
            $first = if ($st.PumpId) { "First comes a safe test that pretends your $what has stopped. Nothing powers off." } else { 'First comes a quick check that your CPU temperature can be read.' }
            $null = New-Text 0 0 560 58 "That's all the questions. $first Then LoopMedic installs itself and starts with Windows. $(if ($st.PumpId) { 'It takes about two minutes.' } else { 'It takes about a minute.' })"
            $null = New-Text 0 62 560 56 ('Good to know: in a real emergency you get a 30-second countdown (5 seconds if the CPU is already too hot), and you can cancel it. ' +
                'After that the PC powers off at once and unsaved work is lost.') $cAmber
            $ui.lblProg = New-Text 0 124 560 20 '' $cDim
            $bar = New-Object Windows.Forms.ProgressBar; $bar.SetBounds(0, 146, 560, 10); $bar.Style = 'Continuous'; $bar.Maximum = 100
            $body.Controls.Add($bar); $ui.bar = $bar
            $ui.p6Log = New-LogBox 166 204
        }
    }

    # ---- step 1: the driver ----
    function Get-PawnIOEntry { return (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\PawnIO' -ErrorAction SilentlyContinue) }
    function Update-DriverState {
        $pawn = Get-PawnIOEntry
        $st.PawnOk = [bool]$pawn
        $ui.p1InstallPawn.Visible = -not $st.PawnOk
        $btnNext.Enabled = $st.Built -and $st.PawnOk
        if ($st.PawnOk) { $ui.p1Log.AppendText("PawnIO $($pawn.DisplayVersion) is installed.`r`nReady. Press Next.`r`n"); $ui.p1Info.Text = '' }
        elseif (-not $st.PawnTried) {
            $ui.p1Log.AppendText("PawnIO isn't installed yet. Press Install PawnIO.`r`n")
            $ui.p1Info.Text = 'PawnIO is a small, signed, open-source driver (pawnio.eu). Fan apps such as FanControl use it too. Its official installer is included.'
        }
    }
    function Install-PawnIO {
        $st.PawnTried = $true
        Set-Busy 'PawnIO is being installed. Please wait a moment.'; $ui.p1InstallPawn.Enabled = $false
        $restart = $false
        try {
            $bundled = Find-Asset 'pawnio\PawnIO_setup.exe'
            if (Test-Path $bundled) {
                $sig = Get-AuthenticodeSignature $bundled
                if ($sig.Status -eq 'Valid' -and $sig.SignerCertificate.Subject -match 'CN=namazso\.eu') {
                    $ui.p1Log.AppendText("Running the included PawnIO installer (signature checked)...`r`n")
                    $r = Invoke-Tool $bundled @('-install', '-silent')
                    if ($r.Code -eq 3010) { $restart = $true }
                    elseif (-not (Get-PawnIOEntry)) { $ui.p1Log.AppendText("The installer finished with code $($r.Code), but PawnIO isn't there.`r`n") }
                } else { $ui.p1Log.AppendText("The included installer failed its signature check ($($sig.Status)), so it wasn't run.`r`n") }
            } else { $ui.p1Log.AppendText("The included PawnIO installer is missing from this folder.`r`n") }
            if (-not $restart -and -not (Get-PawnIOEntry) -and (Get-Command winget.exe -ErrorAction SilentlyContinue)) {
                $ui.p1Log.AppendText("Trying Windows' own app installer (winget)...`r`n")
                $null = Invoke-Tool 'winget.exe' @('install', '--id', 'namazso.PawnIO', '--exact', '--silent', '--accept-source-agreements', '--accept-package-agreements')
            }
        } finally { $st.Busy = ''; $ui.p1InstallPawn.Enabled = $true }
        if ($restart) {
            $ui.p1InstallPawn.Visible = $false
            $ui.p1Log.AppendText("PawnIO is installed, but Windows needs a restart first.`r`nRestart the PC, then run Install.bat again.`r`n")
            return
        }
        Update-DriverState
        if (-not $st.PawnOk) { $ui.p1Log.AppendText("PawnIO couldn't be installed. Get it from https://pawnio.eu, then run Install.bat again.`r`n") }
    }

    # ---- step 5: the test alert ----
    function Send-TestAlert {
        Save-Alerts
        $res = $ui.lblAlertRes; $res.ForeColor = $cAmber
        if (-not ($st.Al.Ntfy -or $st.Al.Disc -or $st.Al.Smtp)) { $res.Text = 'Tick ntfy, Discord or Email first.'; return }
        $bad = Get-AlertProblem
        if ($bad) { $res.Text = $bad; return }
        $td = Join-Path ([IO.Path]::GetTempPath()) ('LoopMedic-mail-test-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
        Set-Busy 'alert'; $ui.btnTestAlert.Enabled = $false
        $res.ForeColor = $cDim; $res.Text = 'Sending...'
        try {
            New-Item -ItemType Directory -Force $td | Out-Null
            Build-MailDoc | ConvertTo-Json | Set-Content (Join-Path $td 'mail.json') -Encoding UTF8
            $r = Invoke-Tool (Find-Asset 'bin\LoopMedic.exe') @('--test-mail', '--root', $td, '--no-eventlog')
        } finally { Remove-Item -LiteralPath $td -Recurse -Force -ErrorAction SilentlyContinue; $st.Busy = '' }
        if ($r.Cancelled) { $form.Close(); return }
        $res.ForeColor = if ($r.Code -eq 0) { $cGreen } else { $cAmber }
        $res.Text = if ($r.Code -eq 0) { "$($r.Text)`r`nCheck that it arrived (look in spam too)." } else { $r.Text }
        $ui.btnTestAlert.Enabled = $true; $btnBack.Enabled = $true; $btnNext.Enabled = $true
    }

    # ---- step 6: test, then install ----
    function Add-Log([string]$t) { $ui.p6Log.AppendText("$t`r`n") }
    function Stop-Install([string]$Headline) {      # not installed: say so, and let the user go back or try again
        $ui.bar.Style = 'Continuous'; $ui.bar.Value = 0
        $ui.lblProg.ForeColor = $cAmber; $ui.lblProg.Text = $Headline
        $st.Busy = ''; $btnBack.Enabled = $true; $btnNext.Enabled = $true; $btnNext.Text = 'Try again'
    }
    function Start-TestAndInstall {
        Set-Busy 'test'
        $ui.p6Log.Clear(); $ui.lblProg.ForeColor = $cDim
        $what = if ($st.Air) { 'CPU fan' } else { 'pump' }
        $cfgSrc = Find-Asset 'config.template.json'
        if (-not (Test-Path $cfgSrc)) { $cfgSrc = Find-Asset 'config.json' }
        $outDir = if ($Mock) {
            $md = Join-Path ([IO.Path]::GetTempPath()) ('LoopMedic-mock-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
            New-Item -ItemType Directory -Force $md | Out-Null
            $md
        } else { $Here }
        $cfgPath = Join-Path $outDir 'config.json'
        $cfg = Get-Content $cfgSrc -Raw | ConvertFrom-Json
        if ($st.Keep) { Copy-KeptSettings $cfg $st.Old }
        $cfg.PumpSensorId = $st.PumpId
        $cfg.CpuTempSensorId = if ($st.CpuTemp) { $st.CpuTemp.Identifier.ToString() } else { '' }
        $cfg.CpuMaxTempC = $st.MaxTemp
        $cfg | Add-Member -NotePropertyName CoolerType -NotePropertyValue $(if ($st.Air) { 'air' } else { 'aio' }) -Force
        $cfg | Add-Member -NotePropertyName EarlyWarning -NotePropertyValue ([bool]$st.Early) -Force
        # CPU fans idle much slower than pumps (the same numbers as the text setup)
        if (-not $st.Keep) { $cfg.PumpMinRpm = if ($st.Air) { [int][Math]::Max(160, [Math]::Min(250, [Math]::Floor($(if ($st.PumpId) { $st.PumpRpm } else { 400 }) * 0.6))) } else { 500 } }
        $cfg | Add-Member -NotePropertyName CpuHotSeconds -NotePropertyValue $st.HotSec -Force
        $cfg | Add-Member -NotePropertyName CpuName -NotePropertyValue ([string]$st.CpuHw.Name) -Force
        $cfg | ConvertTo-Json | Set-Content $cfgPath -Encoding UTF8

        Add-Log "Watching: $(if ($st.PumpId) { "$($st.PumpName) as your $what" } else { 'the CPU temperature only' })$(if ($st.MaxTemp -gt 0) { ", CPU limit $($st.MaxTemp) C for $($st.HotSec) seconds" })."
        $testRoot = Join-Path ([IO.Path]::GetTempPath()) ('LoopMedic-setup-test-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
        New-Item -ItemType Directory -Force $testRoot | Out-Null
        Copy-Item $cfgPath, (Find-Asset 'cpu-limits.json') $testRoot
        $guard = Find-Asset 'bin\LoopMedic.exe'
        try {
            if ($st.PumpId) {
                Add-Log "Testing: pretending your $what has stopped (nothing will power off)..."
                $r = Invoke-Tool $guard @('--worker', '--root', $testRoot, '--dry-run', '--no-eventlog', '--simulate-pump', '0', '--simulate-healthy', '22', '--duration', '70') {
                    param($sec)
                    $ui.bar.Value = [Math]::Min(100, [int]($sec * 100 / 72))
                    $left = [Math]::Max(0, 72 - $sec)
                    $t = if ($left -gt 0) { "Safe test: about $left seconds left" } else { 'Safe test: finishing...' }
                    if ($ui.lblProg.Text -ne $t) { $ui.lblProg.Text = $t }
                }
                if (-not $r.Cancelled) { Start-Sleep -Seconds 2 }    # the power-off helper writes its last line a moment later
                $tl = "$(Get-Content (Join-Path $testRoot 'loopmedic.log') -Raw -ErrorAction SilentlyContinue)"
                $ok = $tl -match 'DRY RUN - trip' -and $tl -match 'WOULD POWER OFF NOW'
            } else {
                Add-Log 'Checking that the CPU temperature can be read...'
                $ui.lblProg.Text = 'Checking the CPU temperature...'
                $r = Invoke-Tool $guard @('--worker', '--root', $testRoot, '--once', '--no-eventlog')
                $tl = "$(Get-Content (Join-Path $testRoot 'loopmedic.log') -Raw -ErrorAction SilentlyContinue)"
                $ok = $r.Code -eq 0
            }
        } finally { Remove-Item -LiteralPath $testRoot -Recurse -Force -ErrorAction SilentlyContinue }
        if ($r.Cancelled) { $st.Busy = ''; $form.Close(); return }
        if (-not $ok) {
            $detail = if ($tl.Trim()) { $tl.Trim() } else { $r.Text }
            Add-Log 'TEST FAILED, so nothing was installed. What LoopMedic wrote:'
            Add-Log (($detail -split "`r?`n" | Select-Object -Last 25) -join "`r`n")
            try { $detail | Set-Content (Join-Path $outDir 'setup-test-log.txt') -Encoding UTF8; Add-Log "Saved as setup-test-log.txt in $outDir. Please attach it if you report this on GitHub." } catch { }
            Stop-Install 'The test failed. LoopMedic was not installed.'
            return
        }
        Add-Log 'TEST PASSED.'
        $ui.bar.Value = 100

        if ($Mock) {
            $st.Installed = $true; $st.Busy = ''
            Add-Log "Mock install complete! Saved preview config to $cfgPath (your live LoopMedic install was NOT touched)."
            $btnNext.Text = 'Finish'; $btnNext.Enabled = $true
            return
        }
        Set-Busy 'LoopMedic is being installed. Please wait, it takes about a minute.'
        Add-Log 'Installing...'
        $ui.lblProg.Text = 'Installing: usually under a minute'; $ui.bar.Style = 'Marquee'
        # These two go next to the installer, which takes them along. Never left behind here.
        $mailHere = Join-Path $Here 'mail.json'; $boardHere = Join-Path $Here 'board-fans.json'
        try {
            Remove-Item -LiteralPath $mailHere -Force -ErrorAction SilentlyContinue
            $was = $st.OldMail -and ($st.OldMail.Enabled -or $st.OldMail.NtfyEnabled -or $st.OldMail.DiscordEnabled)
            if ($st.Al.Smtp -or $st.Al.Ntfy -or $st.Al.Disc -or $was) { Build-MailDoc | ConvertTo-Json | Set-Content $mailHere -Encoding UTF8 }
            Save-BoardFanAnswer $Here $st.BoardAnswer
            $r = Invoke-Script (Find-Asset 'Install-LoopMedic.ps1')
        } finally { Remove-Item -LiteralPath $mailHere, $boardHere -Force -ErrorAction SilentlyContinue }
        if ($r.Text) { Add-Log $r.Text }
        if ($r.Code -ne 0) { Stop-Install 'The install failed. The reason is below.'; return }

        # Installed. Is it really protecting? (It needs a few seconds after its start.)
        $state = ''; $why = ''
        for ($i = 0; $i -lt 60; $i++) {
            try {
                $s = Get-Content -LiteralPath (Join-Path $st.InstallDir 'status.json') -Raw -ErrorAction Stop | ConvertFrom-Json
                $state = [string]$s.state; $why = @($s.degraded) -join ' '
            } catch { }
            if ($state -and $state -ne 'STARTING') { break }
            [Windows.Forms.Application]::DoEvents(); Start-Sleep -Milliseconds 500
        }
        $st.Installed = $true; $st.Busy = ''
        $ui.bar.Style = 'Continuous'; $ui.bar.Value = 100
        if (-not $state -or $r.Text -match "hasn't reported in yet") {
            $ui.lblProg.ForeColor = $cAmber; $ui.lblProg.Text = "Installed, but LoopMedic hasn't started reporting yet."
            Add-Log "LoopMedic is installed but hasn't reported in. Restart the PC. If its icon isn't green after that, look in $($st.InstallDir)\loopmedic.log."
        } elseif ($state -eq 'DEGRADED') {
            $ui.lblProg.ForeColor = $cAmber; $ui.lblProg.Text = 'Installed, but LoopMedic needs your attention.'
            Add-Log "LoopMedic is running but reports a problem: $why"
        } else {
            $ui.lblProg.ForeColor = $cGreen; $ui.lblProg.Text = 'Done. LoopMedic is running.'
            Add-Log 'Done. LoopMedic is running.'
        }
        Add-Log 'Look for the shield icon near the clock. It may be hidden behind the ^ arrow. Click it to see live readings.'
        if ($st.BoardSteps.Count) { Add-Log 'Moving that plug:'; $i = 0; foreach ($x in $st.BoardSteps) { $i++; Add-Log "$i. $x" } }
        $btnNext.Text = 'Finish'; $btnNext.Enabled = $true
    }

    # What's typed on a page is kept, whichever way the user leaves it.
    function Save-Page {
        if ($st.Page -eq 2) { if ($st.Air -ne $ui.rbAir.Checked) { $st.Air = $ui.rbAir.Checked; $st.PumpId = ''; $st.PumpName = ''; $st.NoPump = $false } }
        elseif ($st.Page -eq 3) {
            $st.NoPump = $ui.chkNoPump.Checked
            if ($ui.lvFans.SelectedItems.Count -gt 0) {
                $f = $ui.lvFans.SelectedItems[0].Tag
                $st.PumpId = $f.Identifier.ToString(); $st.PumpName = $f.Name; $st.PumpRpm = [double]$f.Value
            } else { $st.PumpId = ''; $st.PumpName = ''; $st.PumpRpm = 0; $st.Early = $false }
        }
        elseif ($st.Page -eq 4) {
            if ($st.CpuTemp) { $st.LimitText = $ui.txtLimit.Text.Trim(); $st.Family = $ui.cmbChips.SelectedIndex }
            if ($ui.chkEarly) { $st.Early = $ui.chkEarly.Checked }
        }
        elseif ($st.Page -eq 5) { Save-Alerts }
        elseif ($st.Page -eq 7) { $st.Keep = if ($ui.rbKeep.Checked) { $true } elseif ($ui.rbNew.Checked) { $false } else { $null } }
    }
    $btnBack.Add_Click({
        Save-Page
        $to = switch ($st.Page) { 2 { if ($st.Old) { 7 } else { 1 } } 5 { if ($st.Keep) { 7 } else { 4 } } 7 { 1 } 9 { 1 } default { $st.Page - 1 } }
        if ($to -ge 1) { Show-Page $to }
    })
    $btnNext.Add_Click({
        Save-Page
        switch ($st.Page) {
            1 {
                Ensure-Sensors
                if ($st.Fans.Count -eq 0 -and -not $st.CpuTemp) { Show-Page 9 } elseif ($st.Old) { Show-Page 7 } else { Show-Page 2 }
            }
            7 {
                if (-not $st.Keep) { Show-Page 2; return }
                $o = $st.Old
                $st.Air = [string]$o.CoolerType -eq 'air'; $st.Early = [bool]$o.EarlyWarning
                $st.PumpId = if ($st.OldPump) { $st.OldPump.Identifier.ToString() } else { '' }
                $st.PumpName = if ($st.OldPump) { $st.OldPump.Name } else { '' }
                $st.PumpRpm = if ($st.OldPump) { [double]$st.OldPump.Value } else { 0 }
                if (-not $st.CpuTemp) { $st.MaxTemp = 0; $st.HotSec = 30 }
                elseif ([double]$o.CpuMaxTempC -gt 0) { $st.MaxTemp = [double]$o.CpuMaxTempC; $st.HotSec = Get-KeptHotSeconds $o (Get-Limits) ([string]$st.CpuHw.Name) }
                else { $adv = Get-Advice (Get-MatchedChip); $st.MaxTemp = $adv.Trip; $st.HotSec = $adv.Hot }
                Invoke-BoardFanAsk
                Show-Page 5
            }
            2 { Show-Page 3 }
            3 { Invoke-BoardFanAsk; Show-Page 4 }
            4 {
                if ($st.CpuTemp) {
                    $v = -1; $num = $st.LimitText -replace '\s*[cC]$', ''
                    if (-not ([int]::TryParse($num, [ref]$v) -and $v -ge 60 -and $v -le 105)) {
                        [Windows.Forms.MessageBox]::Show($form, 'The CPU limit must be a number from 60 to 105.', 'LoopMedic Setup') | Out-Null
                        return
                    }
                    $st.MaxTemp = $v
                } else { $st.MaxTemp = 0; $st.HotSec = 30 }
                Show-Page 5
            }
            5 {
                $bad = Get-AlertProblem
                if ($bad) { $ui.lblAlertRes.ForeColor = $cAmber; $ui.lblAlertRes.Text = $bad; return }
                Show-Page 6
            }
            6 { if ($st.Installed) { $form.Close() } else { Start-TestAndInstall } }
        }
    })

    # Closing the window really stops setup. During the install itself it can't be closed (half an install is worse).
    $form.Add_FormClosing({
        param($s, $e)
        if (-not $st.Busy -or $e.CloseReason -eq 'WindowsShutDown') { return }
        $e.Cancel = $true
        if ($st.Cancel) { return }
        if ($st.Busy -notin 'build', 'test', 'alert') { [Windows.Forms.MessageBox]::Show($form, $st.Busy, 'LoopMedic Setup', 'OK', 'Information') | Out-Null; return }
        if ([Windows.Forms.MessageBox]::Show($form, 'Stop setup? LoopMedic has not been installed.', 'LoopMedic Setup', 'YesNo', 'Question') -eq 'Yes') { $st.Cancel = $true }
    })

    $form.Add_Shown({
        if ($st.Built) { return }
        $exe = Find-Asset 'bin\LoopMedic.exe'
        $tray = Find-Asset 'bin\LoopMedicTray.exe'
        if ($Mock -and (Test-Path $exe) -and (Test-Path $tray)) {
            $st.Built = $true
            $ui.p1Log.AppendText("Mock mode: using existing LoopMedic.exe and LoopMedicTray.exe.`r`n")
        } else {
            $ui.p1Log.AppendText("Putting LoopMedic together from its source code. This takes a few seconds...`r`n")
            Set-Busy 'build'
            Get-ChildItem $Here -Recurse -File | Unblock-File -ErrorAction SilentlyContinue
            $r = Invoke-Script (Find-Asset 'build.ps1')
            $st.Busy = ''
            if ($r.Cancelled) { $form.Close(); return }
            if ($r.Code -ne 0 -or -not (Test-Path $exe) -or -not (Test-Path $tray)) {
                $ui.p1Log.AppendText("$($r.Text)`r`nThat didn't work, so setup can't continue. Nothing was installed. Please report the lines above on the LoopMedic GitHub page.`r`n")
                return
            }
            $st.Built = $true
            $ui.p1Log.AppendText("LoopMedic is ready.`r`n")
        }
        Update-DriverState
    })

    Show-Page 1
    $btnNext.Enabled = $false       # until the build and the driver check are done
    [void]$form.ShowDialog()
    if ($st.Lhm) { try { $st.Lhm.Close() } catch { } }
}
