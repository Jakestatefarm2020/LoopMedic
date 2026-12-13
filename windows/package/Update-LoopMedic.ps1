# LoopMedic by Jake, (c) 2026
# Update in place, keeping your settings. The tray app starts this (as admin) after it has downloaded a new
# version and checked its signature; you can also run it yourself from an unzipped release folder.
#   1. builds the new version (build.ps1)
#   2. takes your current settings (C:\ProgramData\LoopMedic\config.json) and adds any setting the new
#      version introduced, with its default
#   3. installs (Install-LoopMedic.ps1): watchdog and tray restart on the new version
# It refuses a version that isn't newer than the installed one. -AllowDowngrade skips only that check, for a
# deliberate rollback (Install.bat from an older release works too). The tray never passes it.
param([switch]$AllowDowngrade)
$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
$dest = 'C:\ProgramData\LoopMedic'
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
$Host.UI.RawUI.WindowTitle = 'Updating LoopMedic'
try {
    if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'This needs to run as administrator.'
    }
    $current = Join-Path $dest 'config.json'
    if (-not (Test-Path $current)) { throw "LoopMedic isn't installed on this PC - run Install.bat instead." }
    if (-not (Test-TrustedFolder $dest)) { throw "$dest wasn't made by an administrator, so its settings can't be trusted - run Install.bat (and setup) instead." }

    # not older than what's installed (unless -AllowDowngrade)
    $m = Select-String -Path (Join-Path $here 'src\LoopMedic.cs') -Pattern 'public const string Version = "(\d+\.\d+\.\d+)";' | Select-Object -First 1
    if (-not $m) { throw "Can't read this package's version." }
    $newV = [version]$m.Matches[0].Groups[1].Value
    $exe = Join-Path $dest 'LoopMedic.exe'
    if ((Test-Path $exe) -and -not $AllowDowngrade) {
        $v = [Reflection.AssemblyName]::GetAssemblyName($exe).Version
        $nowV = New-Object Version $v.Major, $v.Minor, $v.Build
        if ($newV -le $nowV) { throw "This package is LoopMedic $newV, not newer than the installed $nowV. (Going back on purpose? Run this with -AllowDowngrade, or Install.bat from the older release.)" }
    }

    Write-Host 'Updating LoopMedic - your settings are kept.' -ForegroundColor Cyan
    Get-ChildItem $here -Recurse -File | Unblock-File

    Write-Host '1/3  Building...'
    # The compiler's temporary files go in this folder (admin-only during an update), not the user's Temp folder.
    $oldTemp = $env:TEMP; $oldTmp = $env:TMP
    $env:TEMP = $env:TMP = (New-Item -ItemType Directory -Force (Join-Path $here 'build-temp')).FullName
    try { & (Join-Path $here 'build.ps1') | Out-Null }
    finally { $env:TEMP = $oldTemp; $env:TMP = $oldTmp }
    foreach ($f in 'bin\LoopMedic.exe', 'bin\LoopMedicTray.exe') {
        if (-not (Test-Path (Join-Path $here $f))) { throw "Build failed: $f is missing." }
    }

    Write-Host '2/3  Keeping your settings...'
    $template = Join-Path $here 'config.json'      # the new version's defaults
    $mine = Get-Content $current -Raw | ConvertFrom-Json
    $defaults = Get-Content $template -Raw | ConvertFrom-Json
    foreach ($p in $defaults.PSObject.Properties) {
        if (-not ($mine.PSObject.Properties.Name -contains $p.Name)) {
            $mine | Add-Member -NotePropertyName $p.Name -NotePropertyValue $p.Value
            Write-Host "     new setting: $($p.Name) = $($p.Value)"
        }
    }
    $mine | ConvertTo-Json | Set-Content $template -Encoding UTF8

    Write-Host '3/3  Installing...'
    & (Join-Path $here 'Install-LoopMedic.ps1')
    Write-Host ''
    Write-Host 'LoopMedic is updated and running.' -ForegroundColor Green
    Start-Sleep 4
}
catch {
    Write-Host ''
    Write-Host "UPDATE FAILED: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host 'LoopMedic only stops the running version once the new one is fully copied in, and puts the previous version back if the new one fails to start - the message above says which happened.'
    Write-Host 'To update by hand: download LoopMedic.zip from the GitHub Releases page and run Install.bat.'
    Read-Host 'Press Enter to close'
    exit 1
}
