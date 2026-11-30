# Installer safe-update test (run as admin): fresh install, a good update, then a broken update that must be
# rolled back. Uses a scratch folder in %TEMP% and a scratch task (LoopMedic-InstallTest) only - never the real
# install. The "watchdog" is a stub that writes status.json (or exits at once); it never reads sensors or
# powers anything off. Takes about 2 minutes.
$ErrorActionPreference = 'Stop'
$b = Join-Path $env:TEMP ('loopmedic-installer-test-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
New-Item -ItemType Directory $b | Out-Null
$repo = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$task = 'LoopMedic-InstallTest'
$dest = Join-Path $b 'dest'
$csc = 'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$results = @()
function Check($ok, $what) { $script:results += ("{0}  {1}" -f $(if ($ok) { 'PASS' } else { 'FAIL' }), $what) }

$stub = @'
using System; using System.IO; using System.Reflection; using System.Threading;
[assembly: AssemblyVersion("VER.0")]
class P { static int Main() {
    string d = Path.GetDirectoryName(Assembly.GetEntryAssembly().Location);
    File.AppendAllText(Path.Combine(d, "loopmedic.log"), DateTime.Now.ToString("s") + " stub VER (MODE) started" + Environment.NewLine);
    if ("MODE" == "broken") return 1;
    for (;;) { File.WriteAllText(Path.Combine(d, "status.json"), "{\"version\":\"VER\",\"state\":\"WATCHING\"}"); Thread.Sleep(1000); }
} }
'@
function New-Source($name, $ver, $mode) {
    $s = Join-Path $b $name
    New-Item -ItemType Directory -Force "$s\lhm" | Out-Null
    $stub.Replace('VER', $ver).Replace('MODE', $mode) | Set-Content "$s\stub.cs"
    & $csc /nologo /out:"$s\LoopMedic.exe" "$s\stub.cs" | Out-Null
    Copy-Item "$repo\config.json", "$repo\cpu-limits.json", "$repo\Install-LoopMedic.ps1" $s
    'not a real dll' | Set-Content "$s\lhm\LibreHardwareMonitorLib.dll"
    return $s
}
function Get-Status { try { (Get-Content "$dest\status.json" -Raw | ConvertFrom-Json).version } catch { '<none>' } }
function Get-ExeVersion($p) { $v = [Reflection.AssemblyName]::GetAssemblyName($p).Version; "$($v.Major).$($v.Minor).$($v.Build)" }

try {
    $s1 = New-Source 'src-1' '9.9.1' 'good'
    $s2 = New-Source 'src-2' '9.9.2' 'good'
    $s3 = New-Source 'src-3' '9.9.3' 'broken'

    # A) fresh install
    $err = $null
    try { & "$s1\Install-LoopMedic.ps1" -InstallDir $dest -TaskName $task *> "$b\a.txt" } catch { $err = $_.Exception.Message }
    Check (-not $err) "A fresh install succeeds ($err)"
    Check ((Get-Status) -eq '9.9.1') "A status reports 9.9.1 (got $(Get-Status))"
    Check (-not (Test-Path "$dest\update-new")) "A staging folder cleaned up"

    # B) good update
    $err = $null
    try { & "$s2\Install-LoopMedic.ps1" -InstallDir $dest -TaskName $task *> "$b\b.txt" } catch { $err = $_.Exception.Message }
    Check (-not $err) "B good update succeeds ($err)"
    Check ((Get-Status) -eq '9.9.2') "B status reports 9.9.2 (got $(Get-Status))"
    Check ((Get-ExeVersion "$dest\update-previous\LoopMedic.exe") -eq '9.9.1') "B previous version kept in update-previous"

    # C) broken update: the new watchdog never reports in -> roll back to 9.9.2
    $err = $null
    $t0 = Get-Date
    try { & "$s3\Install-LoopMedic.ps1" -InstallDir $dest -TaskName $task *> "$b\c.txt" } catch { $err = $_.Exception.Message }
    Check ($err -like '*previous LoopMedic was put back*') "C broken update reports a rollback ($err)"
    Check ((Get-ExeVersion "$dest\LoopMedic.exe") -eq '9.9.2') "C installed exe is 9.9.2 again"
    Start-Sleep -Seconds 4
    $fresh = (Get-Item "$dest\status.json").LastWriteTime -gt $t0
    Check ((Get-Status) -eq '9.9.2' -and $fresh) "C 9.9.2 is running again and reporting (got $(Get-Status), fresh=$fresh)"
    Check ([bool](Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue)) "C task is registered again"
    Check ((Get-Content "$dest\loopmedic.log" -Raw) -like '*stub 9.9.3 (broken) started*') "C the broken version really was tried"
}
finally {
    # clean up: the scratch task, and only processes running from the scratch folder
    if (Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue) {
        Stop-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $task -Confirm:$false
    }
    Get-Process -Name LoopMedic -ErrorAction SilentlyContinue | Where-Object { $_.Path -like "$b\*" } |
        ForEach-Object { Stop-Process -Id $_.Id -Force }
}
$results
"(run folder: $b)"
if ($results -like 'FAIL*') { exit 1 }
