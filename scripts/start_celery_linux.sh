#!/usr/bin/env bash
# Linux 生产：四队列 Celery Worker + Beat
# 用法（项目根目录）:
#   chmod +x scripts/start_celery_linux.sh
#   ./scripts/start_celery_linux.sh
#
# 环境变量（可选）:
#   CELERY_LOOP_CONCURRENCY=1
#   CELERY_PROFIT_CONCURRENCY=2
#   CELERY_HEAVY_CONCURRENCY=2
#   CELERY_LIGHT_CONCURRENCY=2
#   CELERY_PURGE=1          # 启动前 purge 队列（慎用生产）
#   CELERY_LOG_DIR=./logs/celery

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

PY="${ROOT}/.venv/bin/python"
if [[ ! -x "$PY" ]]; then
  PY="$(command -v python3 || command -v python)"
fi

APP="multi_platform_project"
LOG_DIR="${CELERY_LOG_DIR:-$ROOT/logs/celery}"
mkdir -p "$LOG_DIR"

LOOP_C="${CELERY_LOOP_CONCURRENCY:-1}"
PROFIT_C="${CELERY_PROFIT_CONCURRENCY:-2}"
HEAVY_C="${CELERY_HEAVY_CONCURRENCY:-2}"
LIGHT_C="${CELERY_LIGHT_CONCURRENCY:-2}"

worker_common=(
  -m celery -A "$APP" worker
  -l info
  --prefetch-multiplier=1
  --hostname
)

stop_existing() {
  echo "[celery] stopping previous workers/beat for $APP..."
  pkill -f "celery -A ${APP} worker" 2>/dev/null || true
  pkill -f "celery -A ${APP} beat" 2>/dev/null || true
  sleep 1
}

bootstrap_beat() {
  echo "[celery] bootstrap profit beat + queue routes..."
  "$PY" manage.py bootstrap_profit_beat || echo "[celery] WARN bootstrap_profit_beat failed"
  "$PY" manage.py bootstrap_celery_beat_queues || echo "[celery] WARN bootstrap_celery_beat_queues failed"
}

maybe_purge() {
  if [[ "${CELERY_PURGE:-0}" == "1" ]]; then
    echo "[celery] purging queues..."
    "$PY" -c "from ${APP}.celery import app; print('purged', app.control.purge())"
  fi
}

start_worker() {
  local name="$1"
  local queue="$2"
  local concurrency="$3"
  local logfile="$LOG_DIR/worker-${name}.log"
  echo "[celery] starting worker ${name} queue=${queue} -c ${concurrency} -> ${logfile}"
  nohup "$PY" "${worker_common[@]}" "worker-${name}@%h" \
    -Q "$queue" \
    -c "$concurrency" \
    >>"$logfile" 2>&1 &
  echo $! >"$LOG_DIR/worker-${name}.pid"
}

start_beat() {
  local logfile="$LOG_DIR/beat.log"
  echo "[celery] starting beat -> ${logfile}"
  nohup "$PY" -m celery -A "$APP" beat -l info \
    --scheduler django_celery_beat.schedulers:DatabaseScheduler \
    >>"$logfile" 2>&1 &
  echo $! >"$LOG_DIR/beat.pid"
}

stop_existing
bootstrap_beat
maybe_purge

start_worker loop oversell.loop "$LOOP_C"
start_worker profit oversell.profit "$PROFIT_C"
start_worker heavy oversell.heavy "$HEAVY_C"
start_worker light oversell.light "$LIGHT_C"
start_beat

echo "[celery] started:"
echo "  loop   pid=$(cat "$LOG_DIR/worker-loop.pid")   queue=oversell.loop   -c ${LOOP_C}"
echo "  profit pid=$(cat "$LOG_DIR/worker-profit.pid") queue=oversell.profit -c ${PROFIT_C}"
echo "  heavy  pid=$(cat "$LOG_DIR/worker-heavy.pid")  queue=oversell.heavy  -c ${HEAVY_C}"
echo "  light  pid=$(cat "$LOG_DIR/worker-light.pid")  queue=oversell.light  -c ${LIGHT_C}"
echo "  beat   pid=$(cat "$LOG_DIR/beat.pid")"
echo "[celery] logs: $LOG_DIR"
echo "[celery] stop: pkill -f 'celery -A ${APP}'"
