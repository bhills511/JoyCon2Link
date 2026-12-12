# Build a Windows 10 x64 folder you can copy and run.
# Run this ON Windows. PyInstaller cannot cross-compile from Linux.
#
#   powershell -ExecutionPolicy Bypass -File scripts\build_windows.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\build_windows.ps1 -Python C:\Path\to\python.exe
#
# If -Python is omitted, the script uses py.exe, python on PATH, or a normal
# per-user install of 64-bit CPython 3.11 or newer. If none of those exist it
# downloads CPython 3.12.10 x64 from python.org into .python-build\ (the
# standard installer, then the embeddable package if that install fails).
# That copy is not added to PATH.

param(
    [string]$Python
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

Set-Location (Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path))
$RepoRoot = (Get-Location).Path

function Test-UsablePython([string]$Exe) {
    if (-not $Exe) { return $null }
    if (-not (Test-Path -LiteralPath $Exe)) { return $null }
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $info = & $Exe -c "import struct,sys; print(sys.version_info[0]); print(sys.version_info[1]); print(struct.calcsize('P')*8); print(sys.executable)"
        if ($LASTEXITCODE -ne 0 -or -not $info) { return $null }
        $lines = @($info)
        if ($lines.Count -lt 4) { return $null }
        $major = [int]$lines[0]
        $minor = [int]$lines[1]
        $bits = [int]$lines[2]
        if ($major -lt 3 -or ($major -eq 3 -and $minor -lt 11)) { return $null }
        if ($bits -ne 64) { return $null }
        return $lines[3].Trim()
    } catch {
        return $null
    } finally {
        $ErrorActionPreference = $previous
    }
}

function Install-EmbeddablePython([string]$Dest, [string]$Version) {
    $zip = Join-Path $env:TEMP "python-$Version-embed-amd64.zip"
    $url = "https://www.python.org/ftp/python/$Version/python-$Version-embed-amd64.zip"
    Write-Host "Downloading embeddable CPython $Version x64..."
    Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing
    if (Test-Path $Dest) { Remove-Item -Recurse -Force $Dest }
    New-Item -ItemType Directory -Force -Path $Dest | Out-Null
    Expand-Archive -LiteralPath $zip -DestinationPath $Dest -Force
    $pth = Join-Path $Dest "python312._pth"
    @(
        "python312.zip",
        ".",
        "Lib\site-packages",
        "import site"
    ) | Set-Content -LiteralPath $pth -Encoding ASCII
    $getPip = Join-Path $env:TEMP "get-pip.py"
    Invoke-WebRequest -Uri "https://bootstrap.pypa.io/get-pip.py" -OutFile $getPip -UseBasicParsing
    $pythonExe = Join-Path $Dest "python.exe"
    & $pythonExe $getPip
    if ($LASTEXITCODE -ne 0) { throw "get-pip.py failed for the embeddable Python." }
    $usable = Test-UsablePython $pythonExe
    if (-not $usable) { throw "Embeddable CPython $Version did not start." }
    return $usable
}

function Install-CPython312 {
    $version = "3.12.10"
    $dest = Join-Path $RepoRoot ".python-build"
    $pythonExe = Join-Path $dest "python.exe"
    $already = Test-UsablePython $pythonExe
    if ($already) {
        Write-Host "Using previously downloaded Python: $already"
        return $already
    }

    New-Item -ItemType Directory -Force -Path $dest | Out-Null
    $installer = Join-Path $env:TEMP "python-$version-amd64.exe"
    $url = "https://www.python.org/ftp/python/$version/python-$version-amd64.exe"
    Write-Host "No 64-bit CPython 3.11+ found. Downloading CPython $version x64..."
    Invoke-WebRequest -Uri $url -OutFile $installer -UseBasicParsing

    $installArgs = @(
        "/quiet",
        "InstallAllUsers=0",
        "PrependPath=0",
        "Include_launcher=0",
        "Include_test=0",
        "Include_pip=1",
        "Include_tcltk=1",
        "Shortcuts=0",
        "AssociateFiles=0",
        "TargetDir=$dest"
    )
    Write-Host "Installing CPython $version into $dest (PATH is not changed)..."
    $proc = Start-Process -FilePath $installer -ArgumentList $installArgs -Wait -PassThru
    $usable = Test-UsablePython $pythonExe
    if (($proc.ExitCode -eq 0 -or $proc.ExitCode -eq 3010) -and $usable) {
        return $usable
    }

    Write-Host "Standard installer exited $($proc.ExitCode). Falling back to the embeddable package."
    return Install-EmbeddablePython $dest $version
}

function Find-Python([string]$Explicit) {
    if ($Explicit) {
        $usable = Test-UsablePython $Explicit
        if (-not $usable) {
            throw "Python at '$Explicit' is missing or is not 64-bit CPython 3.11 or newer."
        }
        return $usable
    }

    $candidates = New-Object System.Collections.Generic.List[string]
    $py = Get-Command py -ErrorAction SilentlyContinue
    if ($py) {
        $previous = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        try {
            $fromLauncher = & py -3 -c "import sys; print(sys.executable)"
            if ($LASTEXITCODE -eq 0 -and $fromLauncher) {
                $candidates.Add((@($fromLauncher)[-1]).Trim())
            }
        } catch {
        } finally {
            $ErrorActionPreference = $previous
        }
    }
    foreach ($name in @("python", "python3")) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if ($cmd -and $cmd.Source) { $candidates.Add($cmd.Source) }
    }
    foreach ($path in @(
            "$env:LocalAppData\Programs\Python\Python312\python.exe",
            "$env:LocalAppData\Programs\Python\Python311\python.exe",
            "$env:LocalAppData\Programs\Python\Python313\python.exe",
            "$env:ProgramFiles\Python312\python.exe",
            "$env:ProgramFiles\Python311\python.exe",
            "$env:ProgramFiles\Python313\python.exe"
        )) {
        $candidates.Add($path)
    }

    foreach ($candidate in $candidates) {
        $usable = Test-UsablePython $candidate
        if ($usable) { return $usable }
    }
    return Install-CPython312
}

$Py = Find-Python $Python
Write-Host "Using Python: $Py"

& $Py -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) { throw "pip upgrade failed" }
& $Py -m pip install -e ".[win,dev]" pyinstaller
if ($LASTEXITCODE -ne 0) { throw "dependency install failed" }

if (-not (Test-Path "firmware\rtl8821c_fw.bin")) {
    & $Py scripts\download_firmware.py
    if ($LASTEXITCODE -ne 0) { throw "firmware download failed" }
}

& $Py -m pytest
if ($LASTEXITCODE -ne 0) { throw "tests failed" }

& $Py -m PyInstaller --noconfirm --clean --onedir --noconsole --name JoyCon2Link `
    --collect-all bumble `
    --collect-all libusb_package `
    --collect-all usb1 `
    --collect-all vgamepad `
    --collect-all PySide6 `
    --collect-all hid `
    --collect-submodules winrt `
    --add-data "firmware;firmware" `
    --add-data "joycon2link.toml;." `
    src\joycon2link\__main__.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

Copy-Item -Force joycon2link.toml dist\JoyCon2Link\joycon2link.toml
if (Test-Path dist\JoyCon2Link\firmware) {
    Remove-Item -Recurse -Force dist\JoyCon2Link\firmware
}
Copy-Item -Recurse firmware dist\JoyCon2Link\firmware

@"
@echo off
cd /d "%~dp0"
JoyCon2Link.exe %*
"@ | Set-Content -Encoding ASCII dist\JoyCon2Link\run.bat

Write-Host ""
Write-Host "Built dist\JoyCon2Link\JoyCon2Link.exe"
Write-Host "Copy that whole folder to the Windows 10 PC. ViGEmBus still has to be installed once (see README)."
