# Start Celery workers + beat (Windows 开发)
# Run from project root:
#   .\scripts\start_celery.ps1
#
# 四队列隔离（两进程，均为 solo）:
#   worker-loop  → oversell.loop   （仅 run_once）
#   worker-portal→ profit + heavy + light
#
# Requires: Redis at 127.0.0.1:6379
#           pip install -r requirements-portal.txt

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Py = Join-Path $Root ".venv\Scripts\python.exe"
if (Test-Path $Py) {
    $UseVenv = $true
} else {
    $Py = "py"
    $UseVenv = $false
}

function Stop-ExistingCelery {
    Write-Host "[celery] stopping previous celery worker/beat for this project..."
    Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Where-Object {
            $_.Name -match '^(python|py)(\.exe)?$' -and
            $_.CommandLine -and
            $_.CommandLine -match 'celery' -and
            $_.CommandLine -match 'multi_platform_project'
        } |
        ForEach-Object {
            Write-Host "  kill pid=$($_.ProcessId)"
            Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
        }
    Start-Sleep -Seconds 1
}

Stop-ExistingCelery

Write-Host "[celery] heal profit-daily-trend schedule (Mexico City daily)..."
& $Py manage.py bootstrap_profit_beat
if ($LASTEXITCODE -ne 0) {
    Write-Host "[celery] WARN bootstrap_profit_beat failed (exit=$LASTEXITCODE)"
}

Write-Host "[celery] align Beat PeriodicTask queue routes..."
& $Py manage.py bootstrap_celery_beat_queues
if ($LASTEXITCODE -ne 0) {
    Write-Host "[celery] WARN bootstrap_celery_beat_queues failed (exit=$LASTEXITCODE)"
}

Write-Host "[celery] purge Redis backlog (optional cleanup)..."
try {
    & $Py -c @"
from multi_platform_project.celery import app
from urllib.parse import urlparse
from redis import Redis
from django.conf import settings

purged = app.control.purge()
u = urlparse(settings.CELERY_BROKER_URL)
r = Redis(
    host=u.hostname or '127.0.0.1',
    port=u.port or 6379,
    db=int((u.path or '/0').strip('/') or 0),
)
ua = r.delete('unacked', 'unacked_index')
print('purged_messages', purged, 'cleared_unacked', ua)
"@
} catch {
    Write-Host "[celery] WARN purge skipped: $_"
}

Write-Host "[celery] project=$Root"
Write-Host "[celery] worker-loop:  -Q oversell.loop --pool=solo"
Write-Host "[celery] worker-portal: -Q oversell.profit,oversell.heavy,oversell.light --pool=solo"
Write-Host "[celery] beat: DatabaseScheduler"

if ($UseVenv) {
    $loopArgs = @(
        "-m", "celery", "-A", "multi_platform_project", "worker",
        "-l", "info", "--pool=solo",
        "-Q", "oversell.loop",
        "-n", "worker-loop@%h"
    )
    $portalArgs = @(
        "-m", "celery", "-A", "multi_platform_project", "worker",
        "-l", "info", "--pool=solo",
        "-Q", "oversell.profit,oversell.heavy,oversell.light",
        "-n", "worker-portal@%h"
    )
    $beatArgs = @(
        "-m", "celery", "-A", "multi_platform_project", "beat",
        "-l", "info", "--scheduler", "django_celery_beat.schedulers:DatabaseScheduler"
    )
} else {
    $loopArgs = @(
        "-3.12", "-m", "celery", "-A", "multi_platform_project", "worker",
        "-l", "info", "--pool=solo",
        "-Q", "oversell.loop",
        "-n", "worker-loop@%h"
    )
    $portalArgs = @(
        "-3.12", "-m", "celery", "-A", "multi_platform_project", "worker",
        "-l", "info", "--pool=solo",
        "-Q", "oversell.profit,oversell.heavy,oversell.light",
        "-n", "worker-portal@%h"
    )
    $beatArgs = @(
        "-3.12", "-m", "celery", "-A", "multi_platform_project", "beat",
        "-l", "info", "--scheduler", "django_celery_beat.schedulers:DatabaseScheduler"
    )
}

$workerLoop = Start-Process -PassThru -NoNewWindow -FilePath $Py -ArgumentList $loopArgs
Start-Sleep -Seconds 1
$workerPortal = Start-Process -PassThru -NoNewWindow -FilePath $Py -ArgumentList $portalArgs
Start-Sleep -Seconds 1
$beat = Start-Process -PassThru -NoNewWindow -FilePath $Py -ArgumentList $beatArgs

Write-Host "[celery] worker-loop pid=$($workerLoop.Id) worker-portal pid=$($workerPortal.Id) beat pid=$($beat.Id)"
Write-Host "[celery] Press Ctrl+C to stop all processes"
try {
    Wait-Process -Id @($workerLoop.Id, $workerPortal.Id, $beat.Id)
} finally {
    foreach ($p in @($workerLoop, $workerPortal, $beat)) {
        if ($p -and -not $p.HasExited) {
            Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
        }
    }
}
