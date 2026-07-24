$ErrorActionPreference = "SilentlyContinue"

function Stop-ByPort {
    param([int]$Port)
    $listener = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($listener) {
        Write-Host "Stopping process on port $Port (PID $($listener.OwningProcess))"
        Stop-Process -Id $listener.OwningProcess -Force -ErrorAction SilentlyContinue
    }
}

Write-Host "Stopping local market-analytics and gateway by ports..."
Stop-ByPort -Port 8000
Stop-ByPort -Port 8080

Write-Host "Stopping cron workers..."
Get-CimInstance Win32_Process |
    Where-Object { $_.CommandLine -match "app\.options_raw_cron" } |
    ForEach-Object {
        Write-Host "Stopping cron PID $($_.ProcessId)"
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    }

Write-Host "Local stack stop command completed."
