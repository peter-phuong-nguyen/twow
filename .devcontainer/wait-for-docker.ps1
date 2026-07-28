param(
    [int]$TimeoutSeconds = 180,
    [int]$PollSeconds = 2
)

$ErrorActionPreference = "Stop"
$linuxPipe = "\\.\pipe\dockerDesktopLinuxEngine"
$windowsPipe = "\\.\pipe\dockerDesktopWindowsEngine"

function Test-DockerReady {
    try {
        docker info --format "{{.ServerVersion}}" 2>$null | Out-Null
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    }
}

function Start-DockerDesktop {
    $desktopProc = Get-Process -Name "Docker Desktop" -ErrorAction SilentlyContinue
    if ($desktopProc) {
        return $true
    }

    $desktopExe = "C:\Program Files\Docker\Docker\Docker Desktop.exe"
    if (Test-Path $desktopExe) {
        Start-Process -FilePath $desktopExe | Out-Null
        return $true
    }

    return $false
}

function Switch-ToLinuxEngine {
    $dockerCliExe = "C:\Program Files\Docker\Docker\DockerCli.exe"
    if (-not (Test-Path $dockerCliExe)) {
        return $false
    }

    try {
        & $dockerCliExe -SwitchLinuxEngine | Out-Null
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    }
}

if (Test-DockerReady) {
    Write-Host "[devcontainer] Docker is ready."
    exit 0
}

$launched = Start-DockerDesktop
if ($launched) {
    Write-Host "[devcontainer] Docker Desktop launch requested. Waiting for engine..."
} else {
    Write-Host "[devcontainer] Docker Desktop executable not found. Waiting for Docker engine..."
}

$poll = [Math]::Max($PollSeconds, 1)
$deadline = (Get-Date).AddSeconds([Math]::Max($TimeoutSeconds, 5))
$switchAttempted = $false

while ((Get-Date) -lt $deadline) {
    if (Test-DockerReady) {
        Write-Host "[devcontainer] Docker engine is ready."
        exit 0
    }

    if ((-not $switchAttempted) -and (-not (Test-Path $linuxPipe)) -and (Test-Path $windowsPipe)) {
        Write-Host "[devcontainer] Docker Desktop appears to be in Windows container mode. Requesting Linux engine..."
        if (Switch-ToLinuxEngine) {
            Write-Host "[devcontainer] Linux engine switch requested. Waiting for $linuxPipe..."
        } else {
            Write-Host "[devcontainer] Could not request Linux engine switch automatically."
        }
        $switchAttempted = $true
    }

    Start-Sleep -Seconds $poll
}

Write-Host "[devcontainer] Timed out waiting for Docker engine."
Write-Host "[devcontainer] Pipe status:"
Write-Host "[devcontainer]   $linuxPipe -> $(Test-Path $linuxPipe)"
Write-Host "[devcontainer]   $windowsPipe -> $(Test-Path $windowsPipe)"

try {
    $contextName = docker context show 2>$null
    if ($LASTEXITCODE -eq 0 -and $contextName) {
        Write-Host "[devcontainer] Current docker context: $contextName"
    }
} catch {
}

Write-Error "[devcontainer] Docker engine did not become ready within $TimeoutSeconds seconds. Verify Docker Desktop is running and set to Linux containers."
exit 1
