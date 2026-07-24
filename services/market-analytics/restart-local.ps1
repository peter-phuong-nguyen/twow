param(
    [int]$Port = 8000
)

$serviceRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$pythonCandidates = @(
    (Get-Command python -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -ErrorAction SilentlyContinue),
    "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe"
) | Where-Object {
    $_ -and
    (Test-Path $_) -and
    ($_ -notlike "*\WindowsApps\python.exe")
}

if (-not $pythonCandidates) {
    throw "Python was not found. Install Python 3.11+ or update restart-local.ps1 with the correct path."
}

$pythonExe = @($pythonCandidates)[0]
$listener = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1

if ($listener) {
    $processId = $listener.OwningProcess
    Write-Host "Stopping process on port $Port (PID $processId)..."
    Stop-Process -Id $processId -Force
}

Set-Location $serviceRoot
Write-Host "Starting market-analytics on http://localhost:$Port using $pythonExe"
& $pythonExe -m uvicorn app.main:app --host 0.0.0.0 --port $Port