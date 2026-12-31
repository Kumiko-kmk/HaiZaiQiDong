$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

$VenvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$PythonCandidates = @(@{ Command = $VenvPython; Args = @() })
if ($env:MOUSE_SKETCH_PYTHON) {
    $PythonCandidates += @{ Command = $env:MOUSE_SKETCH_PYTHON; Args = @() }
}
$PythonCandidates += @(
    @{ Command = (Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\python.exe"); Args = @() },
    @{ Command = (Join-Path $env:LOCALAPPDATA "Programs\Python\Python311\python.exe"); Args = @() },
    @{ Command = "py"; Args = @("-3.12") },
    @{ Command = "py"; Args = @("-3.11") },
    @{ Command = "py"; Args = @("-3.10") },
    @{ Command = "python"; Args = @() }
)

$PythonCmd = $null
$PythonArgs = @()
foreach ($candidate in $PythonCandidates) {
    try {
        $CandidateArgs = $candidate.Args
        & $candidate.Command @CandidateArgs scripts\check_env.py --interpreter 2>$null
        if ($LASTEXITCODE -ne 0) { continue }
        $PythonCmd = $candidate.Command
        $PythonArgs = $candidate.Args
        break
    } catch {
        continue
    }
}

if (-not $PythonCmd) {
    throw "Python 3.10-3.12 x64 with Tcl/Tk not found. Install Python 3.12 x64 and try again."
}

Write-Host "Using interpreter: $PythonCmd $PythonArgs"

if (Test-Path $VenvPython) {
    $VenvValid = $false
    try {
        & $VenvPython scripts\check_env.py --interpreter 2>$null
        $VenvValid = $LASTEXITCODE -eq 0
    } catch {
        $VenvValid = $false
    }
    if (-not $VenvValid) {
        $Backup = ".venv.previous-" + [guid]::NewGuid().ToString("N")
        Write-Host "Moving incompatible virtual environment to $Backup"
        Rename-Item -LiteralPath (Join-Path $ProjectRoot ".venv") -NewName $Backup
    }
}

if (-not (Test-Path $VenvPython)) {
    & $PythonCmd @PythonArgs -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw "Failed to create virtual environment." }
}

& $VenvPython -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) { throw "Failed to upgrade pip." }
& $VenvPython -m pip install -r requirements-dev.txt
if ($LASTEXITCODE -ne 0) { throw "Failed to install dependencies." }
& $VenvPython scripts\check_env.py --build
if ($LASTEXITCODE -ne 0) { throw "Environment check failed." }

Write-Host ""
Write-Host "Environment ready."
Write-Host "Run:    .\.venv\Scripts\python.exe main.py"
Write-Host "Build:  .\scripts\build.ps1"
