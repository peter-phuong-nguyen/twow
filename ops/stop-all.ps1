param(
    [switch]$RemoveVolumes
)

$ErrorActionPreference = "Stop"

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

    throw "Docker CLI was not found. Install Docker Desktop or add docker.exe to PATH."
}

$opsRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $opsRoot

$dockerExe = Resolve-DockerExe

$composeArgs = @("compose", "down")

if ($RemoveVolumes) {
    $composeArgs += "-v"
}

Write-Host "Stopping full stack via docker compose..."
& $dockerExe @composeArgs

Write-Host "Stack stop command completed."
