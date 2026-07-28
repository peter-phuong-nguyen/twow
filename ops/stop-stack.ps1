param(
    [switch]$RemoveVolumes,
    [switch]$ForceContainerStop
)

$ErrorActionPreference = "Stop"

$opsRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$stopAllPath = Join-Path $opsRoot "stop-all.ps1"
$stopLocalPath = Join-Path $opsRoot "stop-local-stack.ps1"

function Resolve-DockerExe {
    $command = Get-Command docker -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($command -and $command.Source -and (Test-Path $command.Source)) {
        return $command.Source
    }

    $candidates = @(
        "C:\Program Files\Docker\Docker\resources\bin\docker.exe",
        "C:\Program Files\Docker\Docker\resources\docker.exe"
    )

    foreach ($candidate in $candidates) {
        if (Test-Path $candidate) {
            return $candidate
        }
    }

    return $null
}

function Test-DockerReady {
    param([string]$DockerExe)

    if (-not $DockerExe) {
        return $false
    }

    try {
        & $DockerExe info --format "{{.ServerVersion}}" 2>$null | Out-Null
    } catch {
        return $false
    }

    return ($LASTEXITCODE -eq 0)
}

$dockerExe = Resolve-DockerExe
$dockerReady = Test-DockerReady -DockerExe $dockerExe
$runningInVSCode = [bool]$env:VSCODE_PID

if ($runningInVSCode -and -not $ForceContainerStop) {
    Write-Host "VS Code session detected. Skipping container stop to keep Docker running across reloads."
} elseif ($dockerReady) {
    Write-Host "Stopping containerized stack..."
    & $stopAllPath -RemoveVolumes:$RemoveVolumes
} else {
    Write-Host "Docker not ready, skipping container stop."
}

Write-Host "Stopping local stack processes..."
& $stopLocalPath

Write-Host "Stack stop command completed."
