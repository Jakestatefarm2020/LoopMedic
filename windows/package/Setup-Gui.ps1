<#
LoopMedic GUI Setup Wizard (WinForms, Carbon theme) - dot-sourced by Setup-LoopMedic.ps1.
Follows all setup UX rules: one setting per step, no express/auto-accept, live fastest-first fan list.
#>
function Start-LoopMedicGui {
    param([string]$Here)

    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing
    Add-Type -AssemblyName System.Security
    [System.Windows.Forms.Application]::EnableVisualStyles()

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

    $form = New-Object Windows.Forms.Form
    $form.Text = 'LoopMedic Setup'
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
        Add-Type -MemberDefinition '[DllImport("dwmapi.dll")] public static extern int DwmSetWindowAttribute(IntPtr h, int a, ref int v, int s);' -Name Dwm -Namespace LmSetup -ErrorAction SilentlyContinue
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
    }

    # Helper to probe sensors once PawnIO + build are ready
    function Ensure-Sensors {
        if ($st.Lhm) { return }
        Add-Type -Path (Join-Path $Here 'lhm\LibreHardwareMonitorLib.dll')
        $c = New-Object LibreHardwareMonitor.Hardware.Computer
        $c.IsCpuEnabled = $true; $c.IsMotherboardEnabled = $true; $c.IsControllerEnabled = $false
        $c.Open()
        $st.Lhm = $c
        $null = Get-LhmSensors $c
        Start-Sleep -Milliseconds 900
        $all = Get-LhmSensors $c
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

    $fanTimer = New-Object Windows.Forms.Timer
    $fanTimer.Interval = 1000

    # Controls shared across pages
    $p1Log = $null; $p1InstallPawn = $null
    $rbAio = $null; $rbAir = $null
    $lvFans = $null; $chkNoPump = $null; $lblFanWarn = $null
    $txtLimit = $null; $cmbChips = $null; $chkEarly = $null
    $chkSmtp = $null; $txtServer = $null; $txtPort = $null; $txtUser = $null; $txtPass = $null; $txtTo = $null; $chkMonthly = $null
    $chkNtfy = $null; $txtNtfySrv = $null; $txtNtfyTopic = $null
    $chkDisc = $null; $txtDiscUrl = $null; $lblAlertRes = $null
    $p6Log = $null

    function Build-MailDoc {
        $d = [ordered]@{
            _read_me = 'LoopMedic alerts. Edit as administrator; LoopMedic picks up changes within seconds.'
            Enabled = $chkSmtp.Checked
            Server = $txtServer.Text.Trim()
            Port = $(try { [int]$txtPort.Text.Trim() } catch { 587 })
            Security = 'starttls'
            Username = $txtUser.Text.Trim()
            Password = ''
            PasswordProtected = $(if ($chkSmtp.Checked -and $txtPass.Text) {
                [Convert]::ToBase64String([Security.Cryptography.ProtectedData]::Protect([Text.Encoding]::UTF8.GetBytes($txtPass.Text), [Text.Encoding]::UTF8.GetBytes('LoopMedic mail v1'), 'LocalMachine'))
            } else { '' })
            From = $txtUser.Text.Trim()
            To = $(if ($txtTo.Text.Trim()) { $txtTo.Text.Trim() } else { $txtUser.Text.Trim() })
            MonthlyCheckup = $chkMonthly.Checked
            NtfyEnabled = $chkNtfy.Checked
            NtfyServer = $(if ($txtNtfySrv.Text.Trim()) { $txtNtfySrv.Text.Trim() } else { 'https://ntfy.sh' })
            NtfyTopic = ''
            NtfyTopicProtected = $(if ($chkNtfy.Checked -and $txtNtfyTopic.Text.Trim()) {
                [Convert]::ToBase64String([Security.Cryptography.ProtectedData]::Protect([Text.Encoding]::UTF8.GetBytes($txtNtfyTopic.Text.Trim()), [Text.Encoding]::UTF8.GetBytes('LoopMedic mail v1'), 'LocalMachine'))
            } else { '' })
            DiscordEnabled = $chkDisc.Checked
            DiscordWebhook = ''
            DiscordWebhookProtected = $(if ($chkDisc.Checked -and $txtDiscUrl.Text.Trim()) {
                [Convert]::ToBase64String([Security.Cryptography.ProtectedData]::Protect([Text.Encoding]::UTF8.GetBytes($txtDiscUrl.Text.Trim()), [Text.Encoding]::UTF8.GetBytes('LoopMedic mail v1'), 'LocalMachine'))
            } else { '' })
        }
        return $d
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

            $p1InstallPawn = New-Btn 'Install PawnIO' 0 150 $false
            $p1InstallPawn.Top = 290; $p1InstallPawn.Visible = $false
            $p1InstallPawn.Add_Click({
                $bundled = Join-Path $Here 'pawnio\PawnIO_setup.exe'
                if (Test-Path $bundled) {
                    $sig = Get-AuthenticodeSignature $bundled
                    if ($sig.Status -eq 'Valid' -and $sig.SignerCertificate.Subject -match 'CN=namazso\.eu') {
                        $p1Log.AppendText("Running included PawnIO installer (signature verified)...`r`n")
                        $p = Start-Process -FilePath $bundled -ArgumentList '-install', '-silent' -Wait -PassThru
                        if ($p.ExitCode -eq 3010) {
                            $p1Log.AppendText("PawnIO installed; Windows wants a restart. Restart and run Install.bat again.`r`n")
                            return
                        }
                    }
                }
                $pawn = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\PawnIO' -ErrorAction SilentlyContinue
                if ($pawn) {
                    $st.PawnOk = $true; $p1InstallPawn.Visible = $false; $btnNext.Enabled = $true
                    $p1Log.AppendText("PawnIO $($pawn.DisplayVersion) installed.`r`n")
                }
            })
            $body.Controls.Add($p1InstallPawn)

            $form.Add_Shown({
                if ($st.Built) { return }
                $p1Log.AppendText("Unblocking files and building LoopMedic...`r`n")
                [Windows.Forms.Application]::DoEvents()
                Get-ChildItem $Here -Recurse -File | Unblock-File
                & (Join-Path $Here 'build.ps1') | Out-Null
                if ((Test-Path (Join-Path $Here 'bin\LoopMedic.exe')) -and (Test-Path (Join-Path $Here 'bin\LoopMedicTray.exe'))) {
                    $st.Built = $true
                    $p1Log.AppendText("Built bin\LoopMedic.exe and bin\LoopMedicTray.exe.`r`n")
                } else {
                    $p1Log.AppendText("Build failed.`r`n"); $btnNext.Enabled = $false; return
                }
                $pawn = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\PawnIO' -ErrorAction SilentlyContinue
                if ($pawn) {
                    $st.PawnOk = $true
                    $p1Log.AppendText("PawnIO $($pawn.DisplayVersion) is installed.`r`n")
                } else {
                    $btnNext.Enabled = $false; $p1InstallPawn.Visible = $true
                    $p1Log.AppendText("PawnIO is not installed. Click 'Install PawnIO' below.`r`n")
                }
            })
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

            $fanTimer.Add_Tick({
                try {
                    $null = Get-LhmSensors $st.Lhm
                    for ($i = 0; $i -lt $lvFans.Items.Count; $i++) {
                        $f = $lvFans.Items[$i].Tag
                        $lvFans.Items[$i].SubItems[1].Text = ('{0:N0} rpm' -f [double]$f.Value)
                    }
                } catch { }
            })
            $fanTimer.Start()
        }
        elseif ($n -eq 4) {
            $lblStep.Text = 'Step 4 of 6 - CPU Temperature Limit & Early Warning'
            $limits = Get-Content (Join-Path $Here 'cpu-limits.json') -Raw | ConvertFrom-Json
            $match = $limits.chips | Where-Object { $st.CpuHw.Name -match $_.match } | Select-Object -First 1
            $sugTrip = if ($match) { if ($match.runsAtLimit) { [double]$match.tjmax } else { [double]$match.tjmax - 5 } } else { [double]$limits.fallbackTripC }
            $st.HotSec = if ($match -and $match.runsAtLimit -and $match.hotSeconds) { [int]$match.hotSeconds } else { 30 }

            $lCpu = New-Object Windows.Forms.Label; $lCpu.SetBounds(0, 0, 560, 40)
            $tNow = if ($st.CpuTemp) { '{0:N1} C' -f $st.CpuTemp.Value } else { 'not found' }
            $lCpu.Text = "CPU: $($st.CpuHw.Name)  (now $tNow)`r`nSuggested trip limit: $sugTrip C held for $($st.HotSec) s"
            $body.Controls.Add($lCpu)

            $lLim = New-Object Windows.Forms.Label; $lLim.SetBounds(0, 52, 220, 22); $lLim.Text = 'CPU limit (60-105 C, e.g. 85):'
            $txtLimit = New-Object Windows.Forms.TextBox; $txtLimit.SetBounds(225, 49, 90, 24)
            $txtLimit.BackColor = $cCard; $txtLimit.ForeColor = $cText; $txtLimit.Text = "$sugTrip"
            $body.Controls.AddRange(@($lLim, $txtLimit))

            $lPick = New-Object Windows.Forms.Label; $lPick.SetBounds(0, 88, 220, 22); $lPick.Text = 'Or pick CPU family from table:'
            $cmbChips = New-Object Windows.Forms.ComboBox; $cmbChips.SetBounds(225, 85, 320, 24)
            $cmbChips.DropDownStyle = 'DropDownList'; $cmbChips.BackColor = $cCard; $cmbChips.ForeColor = $cText
            [void]$cmbChips.Items.Add('(use typed limit)')
            foreach ($ch in $limits.chips) { [void]$cmbChips.Items.Add("$($ch.family) (Tjmax $($ch.tjmax) C)") }
            $cmbChips.SelectedIndex = 0
            $cmbChips.Add_SelectedIndexChanged({
                if ($cmbChips.SelectedIndex -gt 0) {
                    $ch = $limits.chips[$cmbChips.SelectedIndex - 1]
                    $txtLimit.Text = if ($ch.runsAtLimit) { "$($ch.tjmax)" } else { "$([double]$ch.tjmax - 5)" }
                }
            })
            $body.Controls.AddRange(@($lPick, $cmbChips))

            $chkEarly = New-Object Windows.Forms.CheckBox; $chkEarly.SetBounds(0, 140, 560, 44)
            $chkEarly.Text = "Turn on experimental early warning (learns baseline over 5 days; warns if pump slows 12%)"
            $chkEarly.Checked = $st.Early
            $body.Controls.Add($chkEarly)
        }
        elseif ($n -eq 5) {
            $lblStep.Text = 'Step 5 of 6 - Optional Alerts (ntfy, Discord, Email)'
            $chkNtfy = New-Object Windows.Forms.CheckBox; $chkNtfy.SetBounds(0, 0, 560, 22); $chkNtfy.Text = 'ntfy phone push (free, no account - install ntfy app and subscribe to topic)'; $chkNtfy.Font = $fBold
            $txtNtfySrv = New-Object Windows.Forms.TextBox; $txtNtfySrv.SetBounds(20, 26, 200, 22); $txtNtfySrv.BackColor = $cCard; $txtNtfySrv.ForeColor = $cText; $txtNtfySrv.Text = 'https://ntfy.sh'
            $txtNtfyTopic = New-Object Windows.Forms.TextBox; $txtNtfyTopic.SetBounds(228, 26, 220, 22); $txtNtfyTopic.BackColor = $cCard; $txtNtfyTopic.ForeColor = $cText
            $btnGen = New-Btn 'Random topic' 456 104 $false; $btnGen.Top = 24; $btnGen.Height = 24
            $btnGen.Add_Click({ $txtNtfyTopic.Text = 'loopmedic-' + [guid]::NewGuid().ToString('N').Substring(0, 12); $chkNtfy.Checked = $true })
            $body.Controls.AddRange(@($chkNtfy, $txtNtfySrv, $txtNtfyTopic, $btnGen))

            $chkDisc = New-Object Windows.Forms.CheckBox; $chkDisc.SetBounds(0, 62, 560, 22); $chkDisc.Text = 'Discord webhook URL'; $chkDisc.Font = $fBold
            $txtDiscUrl = New-Object Windows.Forms.TextBox; $txtDiscUrl.SetBounds(20, 88, 540, 22); $txtDiscUrl.BackColor = $cCard; $txtDiscUrl.ForeColor = $cText
            $body.Controls.AddRange(@($chkDisc, $txtDiscUrl))

            $chkSmtp = New-Object Windows.Forms.CheckBox; $chkSmtp.SetBounds(0, 124, 560, 22); $chkSmtp.Text = 'Email (SMTP)'; $chkSmtp.Font = $fBold
            $txtServer = New-Object Windows.Forms.TextBox; $txtServer.SetBounds(20, 150, 200, 22); $txtServer.BackColor = $cCard; $txtServer.ForeColor = $cText; $txtServer.Text = 'smtp.gmail.com'
            $txtPort = New-Object Windows.Forms.TextBox; $txtPort.SetBounds(228, 150, 60, 22); $txtPort.BackColor = $cCard; $txtPort.ForeColor = $cText; $txtPort.Text = '587'
            $txtUser = New-Object Windows.Forms.TextBox; $txtUser.SetBounds(296, 150, 264, 22); $txtUser.BackColor = $cCard; $txtUser.ForeColor = $cText
            $txtPass = New-Object Windows.Forms.TextBox; $txtPass.SetBounds(20, 180, 200, 22); $txtPass.BackColor = $cCard; $txtPass.ForeColor = $cText; $txtPass.UseSystemPasswordChar = $true
            $txtTo = New-Object Windows.Forms.TextBox; $txtTo.SetBounds(228, 180, 332, 22); $txtTo.BackColor = $cCard; $txtTo.ForeColor = $cText
            $chkMonthly = New-Object Windows.Forms.CheckBox; $chkMonthly.SetBounds(20, 210, 400, 22); $chkMonthly.Text = 'Also send monthly 6-line checkup report'
            $body.Controls.AddRange(@($chkSmtp, $txtServer, $txtPort, $txtUser, $txtPass, $txtTo, $chkMonthly))

            $btnTestAlert = New-Btn 'Send test alert' 0 140 $false; $btnTestAlert.Top = 246
            $lblAlertRes = New-Object Windows.Forms.Label; $lblAlertRes.SetBounds(150, 250, 410, 44); $lblAlertRes.ForeColor = $cDim
            $btnTestAlert.Add_Click({
                $d = Build-MailDoc
                $td = Join-Path ([IO.Path]::GetTempPath()) ('LoopMedic-mail-test-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
                New-Item -ItemType Directory -Force $td | Out-Null
                $d | ConvertTo-Json | Set-Content (Join-Path $td 'mail.json') -Encoding UTF8
                $res = & (Join-Path $Here 'bin\LoopMedic.exe') --test-mail --root $td --no-eventlog 2>&1 | Out-String
                $code = $LASTEXITCODE
                Remove-Item $td -Recurse -Force -ErrorAction SilentlyContinue
                $lblAlertRes.ForeColor = if ($code -eq 0) { $cGreen } else { $cAmber }
                $lblAlertRes.Text = $res.Trim()
            })
            $body.Controls.AddRange(@($btnTestAlert, $lblAlertRes))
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
        }
    }

    $btnBack.Add_Click({ if ($st.Page -gt 1) { Show-Page ($st.Page - 1) } })
    $btnNext.Add_Click({
        if ($st.Page -eq 1) { Show-Page 2; return }
        if ($st.Page -eq 2) { $st.Air = $rbAir.Checked; Show-Page 3; return }
        if ($st.Page -eq 3) {
            if ($chkNoPump.Checked) { $st.PumpId = ''; $st.PumpName = '' }
            elseif ($lvFans.SelectedItems.Count -gt 0) {
                $f = $lvFans.SelectedItems[0].Tag
                $v = [double]$f.Value
                if (-not $st.Air -and $v -lt 500) { $lblFanWarn.Text = 'That sensor reads under 500 rpm - pick your pump header or check temperature-only.'; return }
                if ($st.Air -and $v -le 150) { $lblFanWarn.Text = 'That fan reads 0 rpm - pick a spinning CPU fan or check temperature-only.'; return }
                $st.PumpId = $f.Identifier.ToString(); $st.PumpName = $f.Name; $st.PumpRpm = $v
            }
            Show-Page 4; return
        }
        if ($st.Page -eq 4) {
            $v = -1; $num = $txtLimit.Text.Trim() -replace '\s*[cC]$', ''
            if (-not ([int]::TryParse($num, [ref]$v) -and $v -ge 60 -and $v -le 105)) {
                [Windows.Forms.MessageBox]::Show('Enter a CPU temperature limit between 60 and 105 C.', 'LoopMedic Setup') | Out-Null
                return
            }
            $st.MaxTemp = $v; $st.Early = $chkEarly.Checked
            Show-Page 5; return
        }
        if ($st.Page -eq 5) {
            $mailHere = Join-Path $Here 'mail.json'
            if ($chkSmtp.Checked -or $chkNtfy.Checked -or $chkDisc.Checked) {
                (Build-MailDoc) | ConvertTo-Json | Set-Content $mailHere -Encoding UTF8
            } else { Remove-Item $mailHere -Force -ErrorAction SilentlyContinue }
            Show-Page 6; return
        }
        if ($st.Page -eq 6) {
            if ($st.Installed) { $form.Close(); return }
            $btnBack.Enabled = $false; $btnNext.Enabled = $false
            $cfgPath = Join-Path $Here 'config.json'
            $cfg = Get-Content $cfgPath -Raw | ConvertFrom-Json
            $cfg.PumpSensorId = $st.PumpId
            $cfg.CpuTempSensorId = if ($st.CpuTemp) { $st.CpuTemp.Identifier.ToString() } else { '' }
            $cfg.CpuMaxTempC = $st.MaxTemp
            $cfg | Add-Member -NotePropertyName CoolerType -NotePropertyValue $(if ($st.Air) { 'air' } else { 'aio' }) -Force
            $cfg | Add-Member -NotePropertyName EarlyWarning -NotePropertyValue $st.Early -Force
            if ($st.Air) { $cfg.PumpMinRpm = [int][Math]::Max(160, [Math]::Min(250, [Math]::Floor($st.PumpRpm * 0.6))) }
            if ($st.HotSec -gt 0) { $cfg | Add-Member -NotePropertyName CpuHotSeconds -NotePropertyValue $st.HotSec -Force }
            $cfg | Add-Member -NotePropertyName CpuName -NotePropertyValue ([string]$st.CpuHw.Name) -Force
            $cfg | ConvertTo-Json | Set-Content $cfgPath -Encoding UTF8

            $p6Log.AppendText("Running safe dry-run test...`r`n")
            [Windows.Forms.Application]::DoEvents()
            $guard = Join-Path $Here 'bin\LoopMedic.exe'
            $testRoot = Join-Path ([IO.Path]::GetTempPath()) ('LoopMedic-setup-test-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
            New-Item -ItemType Directory -Force $testRoot | Out-Null
            Copy-Item $cfgPath, (Join-Path $Here 'cpu-limits.json') $testRoot
            try {
                if ($st.PumpId) {
                    $proc = Start-Process -FilePath $guard -ArgumentList '--worker', '--root', $testRoot, '--dry-run', '--no-eventlog', '--simulate-pump', '0', '--simulate-healthy', '22', '--duration', '70' -NoNewWindow -PassThru
                    while (-not $proc.HasExited) { [Windows.Forms.Application]::DoEvents(); Start-Sleep -Milliseconds 200 }
                    Start-Sleep -Seconds 2
                    $tl = Get-Content (Join-Path $testRoot 'loopmedic.log') -Raw -ErrorAction SilentlyContinue
                    if (-not ($tl -match 'DRY RUN - trip' -and $tl -match 'WOULD POWER OFF NOW')) {
                        $p6Log.AppendText("TEST FAILED - not installing. See $testRoot`r`n"); $btnBack.Enabled = $true; $btnNext.Enabled = $true; return
                    }
                    $p6Log.AppendText("TEST PASSED: LoopMedic reacted to a stopped cooler.`r`n")
                } else {
                    & $guard --worker --root $testRoot --once --no-eventlog | Out-Null
                }
            } finally { Remove-Item $testRoot -Recurse -Force -ErrorAction SilentlyContinue }

            $p6Log.AppendText("Installing service and tray icon...`r`n")
            [Windows.Forms.Application]::DoEvents()
            & (Join-Path $Here 'Install-LoopMedic.ps1') | Out-Null
            $st.Installed = $true
            $p6Log.AppendText("Done. LoopMedic is running (look for the green shield in the system tray).`r`n")
            $btnNext.Text = 'Finish'; $btnNext.Enabled = $true
        }
    })

    Show-Page 1
    [void]$form.ShowDialog()
    if ($st.Lhm) { try { $st.Lhm.Close() } catch { } }
}
