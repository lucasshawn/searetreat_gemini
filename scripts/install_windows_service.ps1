#Requires -RunAsAdministrator
<#
.SYNOPSIS
    Installs Sea Retreat as a Windows Service (SeaRetreatService) and maps searetreat.local.
#>
$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$PythonExe = (Get-Command python -ErrorAction Stop).Source
$ServiceName = "SeaRetreatService"
$Port = 8085
$LogDir = Join-Path $RepoRoot "logs"
$LogFile = Join-Path $LogDir "service.log"
$HostsPath = "$env:SystemRoot\System32\drivers\etc\hosts"

Write-Host "=== Sea Retreat Windows Service Installer ===" -ForegroundColor Cyan
Write-Host "Repo Root : $RepoRoot"
Write-Host "Python    : $PythonExe"

# 1. Configure searetreat.local in Windows hosts file
$HostsContent = Get-Content -Path $HostsPath -Raw -ErrorAction SilentlyContinue
if ($HostsContent -notmatch "(?m)^\s*127\.0\.0\.1\s+searetreat\.local\b") {
    Add-Content -Path $HostsPath -Value "`r`n127.0.0.1 searetreat.local"
    Write-Host "[OK] Added '127.0.0.1 searetreat.local' to hosts file." -ForegroundColor Green
} else {
    Write-Host "[OK] 'searetreat.local' already present in hosts file." -ForegroundColor Green
}

# 2. Ensure NSSM is installed
function Find-Nssm {
    $cmd = Get-Command nssm -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $candidates = Get-ChildItem -Path "$env:LOCALAPPDATA\Microsoft\WinGet\Packages", "$env:ProgramFiles", "${env:ProgramFiles(x86)}" -Filter "nssm.exe" -Recurse -ErrorAction SilentlyContinue
    if ($candidates) { return $candidates[0].FullName }
    return $null
}

$NssmExe = Find-Nssm
if (-not $NssmExe) {
    Write-Host "Installing NSSM via winget..." -ForegroundColor Yellow
    winget install --id NSSM.NSSM --accept-source-agreements --accept-package-agreements
    $NssmExe = Find-Nssm
}
if (-not $NssmExe) {
    throw "NSSM could not be found or installed. Please install NSSM manually and re-run."
}
Write-Host "[OK] NSSM found at: $NssmExe" -ForegroundColor Green

# 3. Prepare logs directory
New-Item -ItemType Directory -Path $LogDir -Force | Out-Null

# 4. Re-register SeaRetreatService
$Existing = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
if ($Existing) {
    Write-Host "Stopping existing $ServiceName..." -ForegroundColor Yellow
    & $NssmExe stop $ServiceName | Out-Null
    & $NssmExe remove $ServiceName confirm | Out-Null
}

Write-Host "Installing $ServiceName..." -ForegroundColor Cyan
& $NssmExe install $ServiceName $PythonExe "-m uvicorn src.web_app:app --host 127.0.0.1 --port $Port"
& $NssmExe set $ServiceName AppDirectory $RepoRoot
& $NssmExe set $ServiceName DisplayName "Sea Retreat P&L and Invoice Service"
& $NssmExe set $ServiceName Description "Local Web UI (searetreat.local:$Port) and automated P&L/Melio scheduler for 722 Milwaukee Dr."
& $NssmExe set $ServiceName Start SERVICE_AUTO_START
& $NssmExe set $ServiceName AppStdout $LogFile
& $NssmExe set $ServiceName AppStderr $LogFile
& $NssmExe set $ServiceName AppRotateFiles 1
& $NssmExe set $ServiceName AppRotateBytes 5242880

# 5. Start Service
Write-Host "Starting $ServiceName..." -ForegroundColor Cyan
& $NssmExe start $ServiceName
Start-Sleep -Seconds 3

$Svc = Get-Service -Name $ServiceName
Write-Host "Service Status: $($Svc.Status)" -ForegroundColor Green
Write-Host "Web UI URL    : http://searetreat.local:$Port" -ForegroundColor Green
