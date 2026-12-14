<#
LoopMedic GUI Setup Wizard (WinForms, Carbon theme) - dot-sourced by Setup-LoopMedic.ps1.
Follows all setup UX rules: one setting per step, no express/auto-accept, live fastest-first fan list.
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
        try { if ($ui.p1Log -and $st.Page -eq 1) { $ui.p1Log.AppendText("Problem: $msg`r`n") } } catch { }
        try { if ($ui.p6Log -and $st.Page -eq 6) { $ui.p6Log.AppendText("Problem: $msg`r`n"); $btnBack.Enabled = $true } } catch { }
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
    $form.Size = New-Object Drawing.Size(620, 500)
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
    $hdr.Controls.Add($lblStep)

    # Footer buttons
    $ftr = New-Object Windows.Forms.Panel
    $ftr.SetBounds(0, 412, 620, 52)
    $ftr.BackColor = $cAlt
    $form.Controls.Add($ftr)

    function New-Btn($txt, $x, $w, $primary) {
        $b = New-Object Windows.Forms.Button
        $b.SetBounds($x, 10, $w, 30)
        $b.Text = $txt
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

    $btnBack = New-Btn 'Back' 388 90 $false
    $btnNext = New-Btn 'Next' 488 104 $true
    $ftr.Controls.AddRange(@($btnBack, $btnNext))

    $body = New-Object Windows.Forms.Panel
    $body.SetBounds(20, 68, 566, 334)
    $body.BackColor = $cBg
    $form.Controls.Add($body)

    # State
    $st = @{
        Page = 1; Built = $false; PawnOk = $false; Lhm = $null
        Air = $false; PumpId = ''; PumpName = ''; PumpRpm = 0
        CpuHw = $null; CpuTemp = $null; MaxTemp = 85; HotSec = 30; Early = $false
        Fans = @(); FanRows = @(); Installed = $false
        Board = ''; All = @(); BoardAnswer = ''; BoardAskedFor = $null
    }

    # Helper to probe sensors once PawnIO + build are ready
    function Ensure-Sensors {
        if ($st.Lhm) { return }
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
        } catch { }
    })

    function Build-MailDoc {
        $d = [ordered]@{
            _read_me = 'LoopMedic alerts. Edit as administrator; LoopMedic picks up changes within seconds.'
            Enabled = $ui.chkSmtp.Checked
            Server = $ui.txtServer.Text.Trim()
            Port = $(try { [int]$ui.txtPort.Text.Trim() } catch { 587 })
            Security = 'starttls'
            Username = $ui.txtUser.Text.Trim()
            Password = ''
            PasswordProtected = $(if ($ui.chkSmtp.Checked -and $ui.txtPass.Text) {
                [Convert]::ToBase64String([Security.Cryptography.ProtectedData]::Protect([Text.Encoding]::UTF8.GetBytes($ui.txtPass.Text), [Text.Encoding]::UTF8.GetBytes('LoopMedic mail v1'), 'LocalMachine'))
            } else { '' })
            From = $ui.txtUser.Text.Trim()
            To = $(if ($ui.txtTo.Text.Trim()) { $ui.txtTo.Text.Trim() } else { $ui.txtUser.Text.Trim() })
            MonthlyCheckup = $ui.chkMonthly.Checked
            NtfyEnabled = $ui.chkNtfy.Checked
            NtfyServer = $(if ($ui.txtNtfySrv.Text.Trim()) { $ui.txtNtfySrv.Text.Trim() } else { 'https://ntfy.sh' })
            NtfyTopic = ''
            NtfyTopicProtected = $(if ($ui.chkNtfy.Checked -and $ui.txtNtfyTopic.Text.Trim()) {
                [Convert]::ToBase64String([Security.Cryptography.ProtectedData]::Protect([Text.Encoding]::UTF8.GetBytes($ui.txtNtfyTopic.Text.Trim()), [Text.Encoding]::UTF8.GetBytes('LoopMedic mail v1'), 'LocalMachine'))
            } else { '' })
            DiscordEnabled = $ui.chkDisc.Checked
            DiscordWebhook = ''
            DiscordWebhookProtected = $(if ($ui.chkDisc.Checked -and $ui.txtDiscUrl.Text.Trim()) {
                [Convert]::ToBase64String([Security.Cryptography.ProtectedData]::Protect([Text.Encoding]::UTF8.GetBytes($ui.txtDiscUrl.Text.Trim()), [Text.Encoding]::UTF8.GetBytes('LoopMedic mail v1'), 'LocalMachine'))
            } else { '' })
        }
        return $d
    }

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

    function Show-Page([int]$n) {
        $fanTimer.Stop()
        $st.Page = $n
        $body.Controls.Clear()
        $btnBack.Enabled = ($n -gt 1 -and -not $st.Installed)
        $btnNext.Enabled = $true
        $btnNext.Text = if ($n -eq 6) { 'Test & Install' } else { 'Next' }

        if ($n -eq 1) {
            $lblStep.Text = 'Step 1 of 6 - Build & Sensor Driver (PawnIO)'
            $info = New-Object Windows.Forms.Label; $info.SetBounds(0, 0, 560, 40)
            $info.Text = 'LoopMedic builds from its included source code using the Windows C# compiler, and checks for the PawnIO sensor driver.'
            $body.Controls.Add($info)

            $p1Log = New-Object Windows.Forms.TextBox; $p1Log.SetBounds(0, 48, 560, 230)
            $p1Log.Multiline = $true; $p1Log.ReadOnly = $true; $p1Log.ScrollBars = 'Vertical'
            $p1Log.BackColor = $cCard; $p1Log.ForeColor = $cText; $p1Log.BorderStyle = 'FixedSingle'; $p1Log.Font = $fMono
            $body.Controls.Add($p1Log)
            $ui.p1Log = $p1Log

            $p1InstallPawn = New-Btn 'Install PawnIO' 0 150 $false
            $p1InstallPawn.Top = 290; $p1InstallPawn.Visible = $false
            $p1InstallPawn.Add_Click({
                $bundled = Find-Asset 'pawnio\PawnIO_setup.exe'
                if (Test-Path $bundled) {
                    $sig = Get-AuthenticodeSignature $bundled
                    if ($sig.Status -eq 'Valid' -and $sig.SignerCertificate.Subject -match 'CN=namazso\.eu') {
                        $ui.p1Log.AppendText("Running included PawnIO installer (signature verified)...`r`n")
                        $p = Start-Process -FilePath $bundled -ArgumentList '-install', '-silent' -Wait -PassThru
                        if ($p.ExitCode -eq 3010) {
                            $ui.p1Log.AppendText("PawnIO installed; Windows wants a restart. Restart and run Install.bat again.`r`n")
                            return
                        }
                    }
                }
                $pawn = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\PawnIO' -ErrorAction SilentlyContinue
                if ($pawn) {
                    $st.PawnOk = $true; $ui.p1InstallPawn.Visible = $false; $btnNext.Enabled = $true
                    $ui.p1Log.AppendText("PawnIO $($pawn.DisplayVersion) installed.`r`n")
                }
            })
            $body.Controls.Add($p1InstallPawn)
            $ui.p1InstallPawn = $p1InstallPawn
            if ($st.Built) {
                $p1Log.AppendText("Build ready.`r`n")
                if ($st.PawnOk) { $p1Log.AppendText("PawnIO is installed.`r`n") }
            }
        }
        elseif ($n -eq 2) {
            Ensure-Sensors
            $lblStep.Text = 'Step 2 of 6 - Your CPU Cooler'
            $q = New-Object Windows.Forms.Label; $q.SetBounds(0, 0, 560, 26); $q.Font = $fBold; $q.Text = 'What cools your CPU?'
            $body.Controls.Add($q)

            $rbAio = New-Object Windows.Forms.RadioButton; $rbAio.SetBounds(10, 40, 540, 30)
            $rbAio.Text = 'An AIO or custom water loop (it has a pump)'; $rbAio.Checked = (-not $st.Air)
            $rbAir = New-Object Windows.Forms.RadioButton; $rbAir.SetBounds(10, 78, 540, 30)
            $rbAir.Text = 'An air cooler (a heatsink with a fan)'; $rbAir.Checked = $st.Air
            $body.Controls.AddRange(@($rbAio, $rbAir))
            $ui.rbAio = $rbAio; $ui.rbAir = $rbAir
        }
        elseif ($n -eq 3) {
            $lblStep.Text = if ($st.Air) { 'Step 3 of 6 - Pick Your CPU Fan (Live)' } else { 'Step 3 of 6 - Pick Your Pump (Live)' }
            $what = if ($st.Air) { 'CPU fan' } else { 'pump' }
            $q = New-Object Windows.Forms.Label; $q.SetBounds(0, 0, 560, 24)
            $q.Text = "Live motherboard fan speeds (fastest on top). Select your ${what}:"
            $body.Controls.Add($q)

            $lvFans = New-Object Windows.Forms.ListView; $lvFans.SetBounds(0, 30, 560, 225)
            $lvFans.View = 'Details'; $lvFans.FullRowSelect = $true; $lvFans.MultiSelect = $false; $lvFans.HeaderStyle = 'Nonclickable'
            $lvFans.BackColor = $cCard; $lvFans.ForeColor = $cText; $lvFans.BorderStyle = 'FixedSingle'; $lvFans.OwnerDraw = $true
            [void]$lvFans.Columns.Add('Header', 340); [void]$lvFans.Columns.Add('Speed', 216)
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
                $fg = New-Object Drawing.SolidBrush($(if ($sel) { $cCyan } else { $cText }))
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
            if ($lvFans.SelectedItems.Count -eq 0 -and $lvFans.Items.Count -gt 0) { $lvFans.Items[0].Selected = $true }
            $body.Controls.Add($lvFans)

            $chkNoPump = New-Object Windows.Forms.CheckBox; $chkNoPump.SetBounds(0, 265, 560, 24)
            $chkNoPump.Text = "My $what is not on a motherboard header (CPU temperature-only protection)"
            $body.Controls.Add($chkNoPump)

            $lblFanWarn = New-Object Windows.Forms.Label; $lblFanWarn.SetBounds(0, 294, 560, 34); $lblFanWarn.ForeColor = $cAmber
            $body.Controls.Add($lblFanWarn)
            $ui.lvFans = $lvFans; $ui.chkNoPump = $chkNoPump; $ui.lblFanWarn = $lblFanWarn
            $fanTimer.Start()
        }
        elseif ($n -eq 4) {
            $lblStep.Text = 'Step 4 of 6 - CPU Temperature Limit & Early Warning'
            $limits = Get-Content (Find-Asset 'cpu-limits.json') -Raw | ConvertFrom-Json
            $st.Limits = $limits
            $match = $limits.chips | Where-Object { $st.CpuHw.Name -match $_.match } | Select-Object -First 1
            $sugTrip = if ($match) { if ($match.runsAtLimit) { [double]$match.tjmax } else { [double]$match.tjmax - 5 } } else { [double]$limits.fallbackTripC }
            $st.HotSec = if ($match -and $match.runsAtLimit -and $match.hotSeconds) { [int]$match.hotSeconds } else { 30 }

            $lCpu = New-Object Windows.Forms.Label; $lCpu.SetBounds(0, 0, 560, 40)
            $tNow = if ($st.CpuTemp) { '{0:N1} C' -f $st.CpuTemp.Value } else { 'not found' }
            $lCpu.Text = "CPU: $($st.CpuHw.Name)  (now $tNow)`r`nSuggested trip limit: $sugTrip C held for $($st.HotSec) s"
            $body.Controls.Add($lCpu)

            $lLim = New-Object Windows.Forms.Label; $lLim.SetBounds(0, 52, 220, 22); $lLim.Text = 'CPU limit (60-105 C, e.g. 85):'
            $txtLimit = New-Box 225 49 90 "$sugTrip"
            $body.Controls.Add($lLim)

            $lPick = New-Object Windows.Forms.Label; $lPick.SetBounds(0, 88, 220, 22); $lPick.Text = 'Or pick CPU family from table:'
            $cmbChips = New-Object Windows.Forms.ComboBox; $cmbChips.SetBounds(225, 85, 320, 24)
            $cmbChips.DropDownStyle = 'DropDownList'; $cmbChips.BackColor = $cCard; $cmbChips.ForeColor = $cText
            [void]$cmbChips.Items.Add('(use typed limit)')
            foreach ($ch in $limits.chips) { [void]$cmbChips.Items.Add("$($ch.family) (Tjmax $($ch.tjmax) C)") }
            $cmbChips.SelectedIndex = 0
            $cmbChips.Add_SelectedIndexChanged({
                if ($ui.cmbChips.SelectedIndex -gt 0) {
                    $ch = $st.Limits.chips[$ui.cmbChips.SelectedIndex - 1]
                    $ui.txtLimit.Text = if ($ch.runsAtLimit) { "$($ch.tjmax)" } else { "$([double]$ch.tjmax - 5)" }
                }
            })
            $body.Controls.AddRange(@($lPick, $cmbChips))

            $chkEarly = New-Object Windows.Forms.CheckBox; $chkEarly.SetBounds(0, 140, 560, 44)
            $chkEarly.Text = "Turn on experimental early warning (learns baseline over 5 days; warns if pump slows 12%)"
            $chkEarly.Checked = $st.Early
            $body.Controls.Add($chkEarly)
            $ui.txtLimit = $txtLimit; $ui.cmbChips = $cmbChips; $ui.chkEarly = $chkEarly
        }
        elseif ($n -eq 5) {
            $lblStep.Text = 'Step 5 of 6 - Optional Alerts (ntfy, Discord, Email)'
            function Add-Hint($x, $y, $w, $t) { $l = New-Object Windows.Forms.Label; $l.SetBounds($x, $y, $w, 15); $l.Font = $fSub; $l.ForeColor = $cDim; $l.Text = $t; $body.Controls.Add($l) }
            $chkNtfy = New-Object Windows.Forms.CheckBox; $chkNtfy.SetBounds(0, 0, 560, 22); $chkNtfy.Text = 'ntfy phone push (free, no account - install ntfy app and subscribe to topic)'; $chkNtfy.Font = $fBold
            Add-Hint 20 22 190 'Server'; Add-Hint 228 22 200 'Topic'
            $txtNtfySrv = New-Box 20 38 200 'https://ntfy.sh'
            $txtNtfyTopic = New-Box 228 38 220 ''
            $btnGen = New-Btn 'Random topic' 456 104 $false; $btnGen.Top = 37; $btnGen.Height = 25
            $btnGen.Add_Click({ $ui.txtNtfyTopic.Text = 'loopmedic-' + [guid]::NewGuid().ToString('N').Substring(0, 24); $ui.chkNtfy.Checked = $true })
            $body.Controls.AddRange(@($chkNtfy, $btnGen))

            $chkDisc = New-Object Windows.Forms.CheckBox; $chkDisc.SetBounds(0, 72, 560, 22); $chkDisc.Text = 'Discord webhook URL'; $chkDisc.Font = $fBold
            $txtDiscUrl = New-Box 20 96 540 ''
            $body.Controls.Add($chkDisc)

            $chkSmtp = New-Object Windows.Forms.CheckBox; $chkSmtp.SetBounds(0, 130, 560, 22); $chkSmtp.Text = 'Email (SMTP)'; $chkSmtp.Font = $fBold
            Add-Hint 20 152 180 'SMTP server'; Add-Hint 228 152 55 'Port'; Add-Hint 296 152 200 'Username'
            $txtServer = New-Box 20 168 200 'smtp.gmail.com'
            $txtPort = New-Box 228 168 60 '587'
            $txtUser = New-Box 296 168 264 ''
            Add-Hint 20 196 180 'Password / app password'; Add-Hint 228 196 240 'Send alerts to (blank = username)'
            $txtPass = New-Box 20 212 200 '' $true
            $txtTo = New-Box 228 212 332 ''
            $chkMonthly = New-Object Windows.Forms.CheckBox; $chkMonthly.SetBounds(20, 244, 400, 22); $chkMonthly.Text = 'Also send monthly 6-line checkup report'
            $body.Controls.AddRange(@($chkSmtp, $chkMonthly))

            $btnTestAlert = New-Btn 'Send test alert' 0 140 $false; $btnTestAlert.Top = 276
            $lblAlertRes = New-Object Windows.Forms.Label; $lblAlertRes.SetBounds(150, 280, 410, 44); $lblAlertRes.ForeColor = $cDim
            $btnTestAlert.Add_Click({
                $d = Build-MailDoc
                $td = Join-Path ([IO.Path]::GetTempPath()) ('LoopMedic-mail-test-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
                New-Item -ItemType Directory -Force $td | Out-Null
                $d | ConvertTo-Json | Set-Content (Join-Path $td 'mail.json') -Encoding UTF8
                $res = & (Find-Asset 'bin\LoopMedic.exe') --test-mail --root $td --no-eventlog 2>&1 | Out-String
                $code = $LASTEXITCODE
                Remove-Item $td -Recurse -Force -ErrorAction SilentlyContinue
                $ui.lblAlertRes.ForeColor = if ($code -eq 0) { $cGreen } else { $cAmber }
                $ui.lblAlertRes.Text = $res.Trim()
            })
            $body.Controls.AddRange(@($btnTestAlert, $lblAlertRes))
            $ui.chkNtfy = $chkNtfy; $ui.txtNtfySrv = $txtNtfySrv; $ui.txtNtfyTopic = $txtNtfyTopic
            $ui.chkDisc = $chkDisc; $ui.txtDiscUrl = $txtDiscUrl
            $ui.chkSmtp = $chkSmtp; $ui.txtServer = $txtServer; $ui.txtPort = $txtPort
            $ui.txtUser = $txtUser; $ui.txtPass = $txtPass; $ui.txtTo = $txtTo; $ui.chkMonthly = $chkMonthly
            $ui.lblAlertRes = $lblAlertRes
        }
        elseif ($n -eq 6) {
            $lblStep.Text = 'Step 6 of 6 - Run Safe Test & Install'
            $q = New-Object Windows.Forms.Label; $q.SetBounds(0, 0, 560, 42)
            $q.Text = "Ready to run the 70-second safe dry-run test (nothing powers off) and install LoopMedic + tray icon so it starts automatically?"
            $body.Controls.Add($q)
            $p6Log = New-Object Windows.Forms.TextBox; $p6Log.SetBounds(0, 48, 560, 276)
            $p6Log.Multiline = $true; $p6Log.ReadOnly = $true; $p6Log.ScrollBars = 'Vertical'
            $p6Log.BackColor = $cCard; $p6Log.ForeColor = $cText; $p6Log.BorderStyle = 'FixedSingle'; $p6Log.Font = $fMono
            $body.Controls.Add($p6Log)
            $ui.p6Log = $p6Log
        }
    }

    $btnBack.Add_Click({ if ($st.Page -gt 1) { Show-Page ($st.Page - 1) } })
    $btnNext.Add_Click({
        if ($st.Page -eq 1) { Show-Page 2; return }
        if ($st.Page -eq 2) { $st.Air = $ui.rbAir.Checked; Show-Page 3; return }
        if ($st.Page -eq 3) {
            if ($ui.chkNoPump.Checked) { $st.PumpId = ''; $st.PumpName = '' }
            elseif ($ui.lvFans.SelectedItems.Count -gt 0) {
                $f = $ui.lvFans.SelectedItems[0].Tag
                $v = [double]$f.Value
                if (-not $st.Air -and $v -lt 500) { $ui.lblFanWarn.Text = 'That sensor reads under 500 rpm - pick your pump header or check temperature-only.'; return }
                if ($st.Air -and $v -le 150) { $ui.lblFanWarn.Text = 'That fan reads 0 rpm - pick a spinning CPU fan or check temperature-only.'; return }
                $st.PumpId = $f.Identifier.ToString(); $st.PumpName = $f.Name; $st.PumpRpm = $v
            }
            if ($st.BoardAskedFor -ne "pump:$($st.PumpId)") {   # not again after Back, unless another pump was picked
                $st.BoardAnswer = ''
                $ask = Get-BoardFanAsk $st.Board $st.All $st.PumpId $(if ($st.CpuTemp) { $st.CpuTemp.Identifier.ToString() })
                if ($ask) { $st.BoardAnswer = Show-BoardFanAsk $ask }
                $st.BoardAskedFor = "pump:$($st.PumpId)"
            }
            Show-Page 4; return
        }
        if ($st.Page -eq 4) {
            $v = -1; $num = $ui.txtLimit.Text.Trim() -replace '\s*[cC]$', ''
            if (-not ([int]::TryParse($num, [ref]$v) -and $v -ge 60 -and $v -le 105)) {
                [Windows.Forms.MessageBox]::Show('Enter a CPU temperature limit between 60 and 105 C.', 'LoopMedic Setup') | Out-Null
                return
            }
            $st.MaxTemp = $v; $st.Early = $ui.chkEarly.Checked
            Show-Page 5; return
        }
        if ($st.Page -eq 5) {
            if (-not $Mock) {
                $mailHere = Join-Path $Here 'mail.json'
                if ($ui.chkSmtp.Checked -or $ui.chkNtfy.Checked -or $ui.chkDisc.Checked) {
                    (Build-MailDoc) | ConvertTo-Json | Set-Content $mailHere -Encoding UTF8
                } else { Remove-Item $mailHere -Force -ErrorAction SilentlyContinue }
            }
            Show-Page 6; return
        }
        if ($st.Page -eq 6) {
            if ($st.Installed) { $form.Close(); return }
            $btnBack.Enabled = $false; $btnNext.Enabled = $false
            $cfgSrc = Find-Asset 'config.template.json'
            if (-not (Test-Path $cfgSrc)) { $cfgSrc = Find-Asset 'config.json' }
            $cfgOutDir = if ($Mock) {
                $md = Join-Path ([IO.Path]::GetTempPath()) ('LoopMedic-mock-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
                New-Item -ItemType Directory -Force $md | Out-Null
                $md
            } else { $Here }
            $cfgPath = Join-Path $cfgOutDir 'config.json'
            $cfg = Get-Content $cfgSrc -Raw | ConvertFrom-Json
            $cfg.PumpSensorId = $st.PumpId
            $cfg.CpuTempSensorId = if ($st.CpuTemp) { $st.CpuTemp.Identifier.ToString() } else { '' }
            $cfg.CpuMaxTempC = $st.MaxTemp
            $cfg | Add-Member -NotePropertyName CoolerType -NotePropertyValue $(if ($st.Air) { 'air' } else { 'aio' }) -Force
            $cfg | Add-Member -NotePropertyName EarlyWarning -NotePropertyValue $st.Early -Force
            if ($st.Air) { $cfg.PumpMinRpm = [int][Math]::Max(160, [Math]::Min(250, [Math]::Floor($st.PumpRpm * 0.6))) }
            if ($st.HotSec -gt 0) { $cfg | Add-Member -NotePropertyName CpuHotSeconds -NotePropertyValue $st.HotSec -Force }
            $cfg | Add-Member -NotePropertyName CpuName -NotePropertyValue ([string]$st.CpuHw.Name) -Force
            $cfg | ConvertTo-Json | Set-Content $cfgPath -Encoding UTF8
            Save-BoardFanAnswer $cfgOutDir $st.BoardAnswer

            $ui.p6Log.AppendText("Running safe dry-run test...`r`n")
            [Windows.Forms.Application]::DoEvents()
            $guard = Find-Asset 'bin\LoopMedic.exe'
            $testRoot = Join-Path ([IO.Path]::GetTempPath()) ('LoopMedic-setup-test-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
            New-Item -ItemType Directory -Force $testRoot | Out-Null
            Copy-Item $cfgPath, (Find-Asset 'cpu-limits.json') $testRoot
            try {
                if ($st.PumpId) {
                    $proc = Start-Process -FilePath $guard -ArgumentList '--worker', '--root', $testRoot, '--dry-run', '--no-eventlog', '--simulate-pump', '0', '--simulate-healthy', '22', '--duration', '70' -NoNewWindow -PassThru
                    while (-not $proc.HasExited) { [Windows.Forms.Application]::DoEvents(); Start-Sleep -Milliseconds 200 }
                    Start-Sleep -Seconds 2
                    $tl = Get-Content (Join-Path $testRoot 'loopmedic.log') -Raw -ErrorAction SilentlyContinue
                    if (-not ($tl -match 'DRY RUN - trip' -and $tl -match 'WOULD POWER OFF NOW')) {
                        $ui.p6Log.AppendText("TEST FAILED - not installing. See $testRoot`r`n"); $btnBack.Enabled = $true; $btnNext.Enabled = $true; return
                    }
                    $ui.p6Log.AppendText("TEST PASSED: LoopMedic reacted to a stopped cooler.`r`n")
                } else {
                    & $guard --worker --root $testRoot --once --no-eventlog | Out-Null
                }
            } finally { Remove-Item $testRoot -Recurse -Force -ErrorAction SilentlyContinue }

            if ($Mock) {
                $st.Installed = $true
                $ui.p6Log.AppendText("Mock install complete! Saved preview config to $cfgPath (your live LoopMedic install was NOT touched).`r`n")
                $btnNext.Text = 'Finish'; $btnNext.Enabled = $true
                return
            }
            $ui.p6Log.AppendText("Installing service and tray icon...`r`n")
            [Windows.Forms.Application]::DoEvents()
            & (Find-Asset 'Install-LoopMedic.ps1') | Out-Null
            $st.Installed = $true
            $ui.p6Log.AppendText("Done. LoopMedic is running (look for the green shield in the system tray).`r`n")
            $btnNext.Text = 'Finish'; $btnNext.Enabled = $true
        }
    })

    $form.Add_Shown({
        if ($st.Built) { return }
        $exe = Find-Asset 'bin\LoopMedic.exe'
        $tray = Find-Asset 'bin\LoopMedicTray.exe'
        if ($Mock -and (Test-Path $exe) -and (Test-Path $tray)) {
            $st.Built = $true
            $ui.p1Log.AppendText("Mock mode: using existing LoopMedic.exe and LoopMedicTray.exe.`r`n")
        } else {
            $ui.p1Log.AppendText("Unblocking files and building LoopMedic...`r`n")
            [Windows.Forms.Application]::DoEvents()
            $buildError = $null
            try {
                Get-ChildItem $Here -Recurse -File | Unblock-File
                & (Find-Asset 'build.ps1') | Out-Null
            } catch { $buildError = $_.Exception.Message }
            if ($buildError) { $ui.p1Log.AppendText("$buildError`r`n") }
            if (-not $buildError -and (Test-Path $exe) -and (Test-Path $tray)) {
                $st.Built = $true
                $ui.p1Log.AppendText("Built bin\LoopMedic.exe and bin\LoopMedicTray.exe.`r`n")
            } else {
                $ui.p1Log.AppendText("Build failed.`r`n"); $btnNext.Enabled = $false; return
            }
        }
        $pawn = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\PawnIO' -ErrorAction SilentlyContinue
        if ($pawn) {
            $st.PawnOk = $true
            $ui.p1Log.AppendText("PawnIO $($pawn.DisplayVersion) is installed.`r`n")
        } else {
            $btnNext.Enabled = $false; $ui.p1InstallPawn.Visible = $true
            $ui.p1Log.AppendText("PawnIO is not installed. Click 'Install PawnIO' below.`r`n")
        }
    })

    Show-Page 1
    [void]$form.ShowDialog()
    if ($st.Lhm) { try { $st.Lhm.Close() } catch { } }
}
