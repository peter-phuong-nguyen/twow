param(
    [switch]$RunCronOnce,
    [string]$MongoHost = "localhost",
    [int]$MongoPort = 27017,
    [switch]$StartCronWithoutMongo
)

$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
$marketDir = Join-Path $repoRoot "services\market-analytics"
$gatewayDir = Join-Path $repoRoot "apps\api-gateway"

function Resolve-NodeInstallDir {
    $candidates = @(
        "C:\Program Files\nodejs",
        "C:\Program Files (x86)\nodejs"
    )

    foreach ($candidate in $candidates) {
        if (Test-Path $candidate) {
            return $candidate
        }
    }

    return $null
}

function Test-MongoAvailable {
    param(
        [string]$Server,
        [int]$Port
    )

    try {
        $client = New-Object System.Net.Sockets.TcpClient
        $async = $client.BeginConnect($Server, $Port, $null, $null)
        $connected = $async.AsyncWaitHandle.WaitOne(1200, $false)
        if (-not $connected) {
            return $false
        }

        $client.EndConnect($async)
        return $true
    } catch {
        return $false
    } finally {
        if ($client) {
            $client.Dispose()
        }
    }
}

function Stop-ProcessOnPort {
    param(
        [int]$Port
    )

    $listeners = @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
    if (-not $listeners -or $listeners.Count -eq 0) {
        return
    }

    foreach ($listener in $listeners) {
        $processId = $listener.OwningProcess
        if ($processId) {
            Write-Warning "Port $Port is already in use by PID $processId. Stopping it before restart."
            Stop-Process -Id $processId -Force -ErrorAction SilentlyContinue
        }
    }
}

Write-Host "Starting market-analytics..."
Start-Process powershell -ArgumentList @(
    "-NoExit",
    "-Command",
    "Set-Location '$marketDir'; .\restart-local.ps1"
)

Write-Host "Starting api-gateway..."
Stop-ProcessOnPort -Port 8080
$nodeInstallDir = Resolve-NodeInstallDir
$gatewayCommand = "Set-Location '$gatewayDir';"
if ($nodeInstallDir) {
    $gatewayCommand += "`$env:Path = '$nodeInstallDir;' + `$env:Path;"
}
$gatewayCommand += "if (-not (Test-Path 'node_modules')) { npm install }; npm run dev"

Start-Process powershell -ArgumentList @(
    "-NoExit",
    "-Command",
    $gatewayCommand
)

$mongoAvailable = Test-MongoAvailable -Server $MongoHost -Port $MongoPort
$canRunWorker = $StartCronWithoutMongo -or $mongoAvailable

if (-not $canRunWorker) {
    Write-Warning "MongoDB is not reachable at ${MongoHost}:$MongoPort. Skipping bulk worker startup."
}

if ($RunCronOnce -and $canRunWorker) {
    Write-Host "Running bulk worker once..."
    Set-Location $marketDir
    py -m app.bulk_worker --once
} elseif (-not $RunCronOnce -and $canRunWorker) {
    Write-Host "Starting bulk worker..."
    Start-Process powershell -ArgumentList @(
        "-NoExit",
        "-Command",
        "Set-Location '$marketDir'; py -m app.bulk_worker"
    )
}

Write-Host "Local stack start command completed."
