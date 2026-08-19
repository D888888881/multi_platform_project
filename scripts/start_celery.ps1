# Start Celery worker + beat (Windows)
# Run from project root:
#   .\scripts\start_celery.ps1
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

Write-Host "[celery] purge Redis backlog (old profit.run_daily_trend flood)..."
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
# control.purge 只清默认 list；残留 unacked 也会被 worker 重放
ua = r.delete('unacked', 'unacked_index')
print('purged_messages', purged, 'cleared_unacked', ua, 'queue_len', r.llen('celery'))
"@
} catch {
    Write-Host "[celery] WARN purge skipped: $_"
}

Write-Host "[celery] project=$Root"
Write-Host "[celery] beat tasks: oversell-loop (8min) + profit-daily-trend (墨西哥城每天 01:10)"
Write-Host "[celery] starting worker(--pool=solo) + beat(DatabaseScheduler)"

if ($UseVenv) {
    $workerArgs = @("-m", "celery", "-A", "multi_platform_project", "worker", "-l", "info", "--pool=solo")
    $beatArgs = @("-m", "celery", "-A", "multi_platform_project", "beat", "-l", "info", "--scheduler", "django_celery_beat.schedulers:DatabaseScheduler")
} else {
    $workerArgs = @("-3.12", "-m", "celery", "-A", "multi_platform_project", "worker", "-l", "info", "--pool=solo")
    $beatArgs = @("-3.12", "-m", "celery", "-A", "multi_platform_project", "beat", "-l", "info", "--scheduler", "django_celery_beat.schedulers:DatabaseScheduler")
}

$worker = Start-Process -PassThru -NoNewWindow -FilePath $Py -ArgumentList $workerArgs
Start-Sleep -Seconds 1
$beat = Start-Process -PassThru -NoNewWindow -FilePath $Py -ArgumentList $beatArgs

Write-Host "[celery] worker pid=$($worker.Id) beat pid=$($beat.Id)"
Write-Host "[celery] Press Ctrl+C to stop both processes"
try {
    Wait-Process -Id @($worker.Id, $beat.Id)
} finally {
    foreach ($p in @($worker, $beat)) {
        if ($p -and -not $p.HasExited) {
            Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
        }
    }
}
