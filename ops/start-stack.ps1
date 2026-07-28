param(
    [switch]$Build,
    [switch]$Foreground,
    [switch]$RunCronOnce,
    [switch]$TryInstallDocker = $true,
    [int]$DockerStartupTimeoutSeconds = 120,
    [int]$DockerStartupPollSeconds = 2
)

$ErrorActionPreference = "Stop"

$opsRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$startAllPath = Join-Path $opsRoot "start-all.ps1"
$startLocalPath = Join-Path $opsRoot "start-local-stack.ps1"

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

function Test-VirtualizationPrerequisites {
    try {
        $processors = @(Get-CimInstance Win32_Processor -ErrorAction Stop)
        if (-not $processors -or $processors.Count -eq 0) {
            return $true
        }

        $firmwareEnabled = $processors | Where-Object {
            $_.VirtualizationFirmwareEnabled -eq $true
        }
        $slatEnabled = $processors | Where-Object {
            $_.SecondLevelAddressTranslationExtensions -eq $true
        }

        return ($firmwareEnabled.Count -gt 0 -and $slatEnabled.Count -gt 0)
    } catch {
        # If host capability cannot be detected, do not block Docker path.
        return $true
    }
}

function Install-DockerDesktop {
    $winget = Get-Command winget -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $winget) {
        Write-Warning "winget is not available. Cannot auto-install Docker Desktop."
        return $false
    }

    Write-Host "Installing Docker Desktop via winget..."
    & $winget.Source install -e --id Docker.DockerDesktop --accept-package-agreements --accept-source-agreements
    if ($LASTEXITCODE -ne 0) {
        Write-Warning "Docker Desktop install command failed."
        return $false
    }

    return $true
}

function Start-DockerDesktopApp {
    $desktopExe = "C:\Program Files\Docker\Docker\Docker Desktop.exe"
    if (Test-Path $desktopExe) {
        Write-Host "Launching Docker Desktop..."
        Start-Process -FilePath $desktopExe | Out-Null
        return
    }

    Write-Warning "Docker Desktop executable not found at expected location."
}

function Wait-DockerReady {
    param(
        [string]$DockerExe,
        [int]$TimeoutSeconds,
        [int]$PollSeconds
    )

    if (-not $DockerExe) {
        return $false
    }

    $timeoutSeconds = [Math]::Max($TimeoutSeconds, 5)
    $pollSeconds = [Math]::Max($PollSeconds, 1)
    $deadline = (Get-Date).AddSeconds($timeoutSeconds)

    while ((Get-Date) -lt $deadline) {
        if (Test-DockerReady -DockerExe $DockerExe) {
            return $true
        }

        Start-Sleep -Seconds $pollSeconds
    }

    return (Test-DockerReady -DockerExe $DockerExe)
}

$dockerExe = Resolve-DockerExe
$dockerReady = Test-DockerReady -DockerExe $dockerExe
$virtualizationReady = Test-VirtualizationPrerequisites

if (-not $virtualizationReady) {
    Write-Warning "Virtualization support required by Docker Desktop was not detected on this machine. Falling back to local stack startup."
    & $startLocalPath -RunCronOnce:$RunCronOnce
    exit $LASTEXITCODE
}

if (-not $dockerReady -and $TryInstallDocker -and -not $dockerExe) {
    $installed = Install-DockerDesktop
    if ($installed) {
        $dockerExe = Resolve-DockerExe
    }
}

if (-not $dockerReady -and $dockerExe) {
    Start-DockerDesktopApp
    Write-Host "Waiting for Docker to become ready (timeout: ${DockerStartupTimeoutSeconds}s)..."
    $dockerReady = Wait-DockerReady -DockerExe $dockerExe -TimeoutSeconds $DockerStartupTimeoutSeconds -PollSeconds $DockerStartupPollSeconds
}

if ($dockerReady) {
    Write-Host "Docker is ready. Starting full stack with containers..."
    & $startAllPath -Build:$Build -Foreground:$Foreground
    exit $LASTEXITCODE
}

Write-Warning "Docker is not ready. Falling back to local stack startup."
& $startLocalPath -RunCronOnce:$RunCronOnce
exit $LASTEXITCODE
