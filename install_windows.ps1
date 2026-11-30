# Installs Zoom Room Alarm for the current Windows user. No admin rights needed.
# Run it by double-clicking "Install on Windows.cmd".
param([switch]$NoTest)

$ErrorActionPreference = 'Continue'
$src  = Split-Path -Parent $MyInvocation.MyCommand.Path
$dest = Join-Path $env:LOCALAPPDATA 'ZoomRoomAlarm'

function Fail($message) {
    Write-Host ""
    Write-Host "ERROR: $message" -ForegroundColor Red
    exit 1
}

function Get-Python {
    $candidates = @()
    $launcher = Get-Command py -ErrorAction SilentlyContinue
    if ($launcher) { $candidates += ,@($launcher.Source, '-3') }
    foreach ($name in 'python', 'python3') {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if ($cmd -and $cmd.Source -notlike '*\WindowsApps\*') { $candidates += ,@($cmd.Source) }
    }
    Get-ChildItem "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe" -ErrorAction SilentlyContinue |
        Sort-Object FullName -Descending | ForEach-Object { $candidates += ,@($_.FullName) }
    foreach ($cand in $candidates) {
        $exe = $cand[0]
        $rest = @($cand | Select-Object -Skip 1)
        $ok = & $exe @rest -c "import sys; print(sys.version_info >= (3, 9))" 2>$null
        if ($ok -eq 'True') { return ,$cand }
    }
    return $null
}

Write-Host "Zoom Room Alarm: installing to $dest"

$python = Get-Python
if (-not $python) {
    Write-Host "Python 3 was not found. Installing it with winget (one time, about a minute)..."
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        Fail "Install Python 3 from https://www.python.org/downloads/windows/ (tick 'Add python.exe to PATH'), then run this installer again."
    }
    & winget install --id Python.Python.3.12 -e --scope user --silent --accept-package-agreements --accept-source-agreements
    $python = Get-Python
    if (-not $python) {
        Fail "Python did not install. Install it from https://www.python.org/downloads/windows/ and run this installer again."
    }
}
$pyExe  = $python[0]
$pyArgs = @($python | Select-Object -Skip 1)
Write-Host "Using Python: $pyExe"

# Stop a copy that is already running, so its files can be replaced.
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" |
    Where-Object { $_.CommandLine -like '*zoom_room_alarm*' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

New-Item -ItemType Directory -Force -Path $dest | Out-Null
Copy-Item -Path (Join-Path $src 'zoom_room_alarm.py') -Destination (Join-Path $dest 'zoom_room_alarm.py') -Force

$venvPy = Join-Path $dest '.venv\Scripts\python.exe'
$venvPyw = Join-Path $dest '.venv\Scripts\pythonw.exe'
$script = Join-Path $dest 'zoom_room_alarm.py'
if (-not (Test-Path $venvPy)) {
    Write-Host "Creating a private Python environment..."
    & $pyExe @pyArgs -m venv (Join-Path $dest '.venv')
    if (-not (Test-Path $venvPy)) { Fail "Could not create the Python environment." }
}
Write-Host "Installing libraries (sounddevice, numpy, pycaw, pystray, pillow)..."
& $venvPy -m pip install --disable-pip-version-check -q --upgrade sounddevice numpy pycaw pystray pillow
if ($LASTEXITCODE -ne 0) { Fail "Could not install the sound libraries. Check the internet connection and run again." }

# Small helper files next to the script.
@'
@echo off
rem Rings the alarm for 3 seconds on the laptop's built-in speakers.
"%~dp0.venv\Scripts\python.exe" "%~dp0zoom_room_alarm.py" --test
'@ | Set-Content -Path (Join-Path $dest 'Test alarm.cmd') -Encoding ASCII

@'
@echo off
rem Starts the alarm in the background (does nothing if it is already running).
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0zoom_room_alarm.py"
'@ | Set-Content -Path (Join-Path $dest 'Start alarm.cmd') -Encoding ASCII

@'
@echo off
rem Stops the alarm until the next login.
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name='pythonw.exe'\" | Where-Object { $_.CommandLine -like '*zoom_room_alarm*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
echo Zoom Room Alarm stopped.
'@ | Set-Content -Path (Join-Path $dest 'Stop alarm.cmd') -Encoding ASCII

@'
@echo off
rem One-time setup of alerts on your phone (free ntfy app).
"%~dp0.venv\Scripts\python.exe" "%~dp0zoom_room_alarm.py" --phone-setup
pause
'@ | Set-Content -Path (Join-Path $dest 'Phone setup.cmd') -Encoding ASCII

@'
@echo off
rem Removes Zoom Room Alarm completely.
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name='pythonw.exe'\" | Where-Object { $_.CommandLine -like '*zoom_room_alarm*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
del "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Zoom Room Alarm.lnk" 2>nul
cd /d "%TEMP%"
echo Zoom Room Alarm removed. & rmdir /s /q "%LOCALAPPDATA%\ZoomRoomAlarm"
'@ | Set-Content -Path (Join-Path $dest 'Uninstall.cmd') -Encoding ASCII

# Start at every login.
$startup = [Environment]::GetFolderPath('Startup')
$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut((Join-Path $startup 'Zoom Room Alarm.lnk'))
$link.TargetPath = $venvPyw
$link.Arguments = "`"$script`""
$link.WorkingDirectory = $dest
$link.Description = 'Rings the laptop speakers when Zoom moves you to another room while you are away'
$link.Save()

# Start it now.
Start-Process -FilePath $venvPyw -ArgumentList "`"$script`"" -WorkingDirectory $dest

Write-Host ""
& $venvPy $script --status
if (-not $NoTest) {
    Write-Host ""
    Write-Host "Playing a 3-second test alarm on the laptop speakers..."
    & $venvPy $script --test
}
Write-Host ""
Write-Host "Done. Zoom Room Alarm is running and will start by itself at every login." -ForegroundColor Green
Write-Host "Its files (Test alarm, Stop alarm, Uninstall) are in: $dest"
Write-Host "Want alerts on your phone too? Double-click 'Phone setup.cmd' in that folder."
