"""防超卖定时任务启停（Celery Beat + django-celery-beat）。

网页「开始/停止轮询」会启用/禁用 PeriodicTask；
真正执行依赖独立进程（Linux 生产见 scripts/start_celery_linux.sh）：
  celery -A multi_platform_project worker -Q oversell.loop -c 1 -l info
  celery -A multi_platform_project beat -l info
"""

from __future__ import annotations

from typing import Any

from . import config as cfg
from .db import get_cursor, init_db, set_cursor
from .runner import JOB_LAST_STATUS, JOB_LOOP_INTERVAL_MIN, JOB_LOOP_MODE

# django-celery-beat PeriodicTask 固定名称
PERIODIC_TASK_NAME = "oversell-loop"
CELERY_TASK_NAME = "oversell.run_once"

_WORKER_HINT = (
    "请确保已启动 Celery：Linux 用 scripts/start_celery_linux.sh；"
    "开发 Windows 用 scripts/start_celery.ps1（loop 与 profit/heavy/light 分 Worker）"
)


def _setup_django() -> None:
    import os
    import sys
    from pathlib import Path

    # project root: .../multi_platform_project
    root = Path(__file__).resolve().parents[3]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "multi_platform_project.settings")
    import django

    # Do not touch django.apps before setup(); django.setup() is idempotent.
    django.setup()


def _get_or_create_interval(minutes: float):
    from django_celery_beat.models import IntervalSchedule

    every = max(1, int(round(float(minutes))))
    schedule, _ = IntervalSchedule.objects.get_or_create(
        every=every,
        period=IntervalSchedule.MINUTES,
    )
    return schedule, every


def is_running() -> bool:
    """Beat 周期任务是否已启用（不等于本轮是否正在跑）。"""
    _setup_django()
    from django_celery_beat.models import PeriodicTask

    return PeriodicTask.objects.filter(
        name=PERIODIC_TASK_NAME, enabled=True
    ).exists()


def status_snapshot() -> dict[str, Any]:
    _setup_django()
    from django_celery_beat.models import PeriodicTask

    task = PeriodicTask.objects.filter(name=PERIODIC_TASK_NAME).first()
    enabled = bool(task and task.enabled)
    interval = float(cfg.POLL_INTERVAL_MINUTES)
    if task and task.interval_id:
        try:
            interval = float(task.interval.every)
        except Exception:
            pass
    else:
        try:
            interval = float(
                get_cursor(JOB_LOOP_INTERVAL_MIN, str(cfg.POLL_INTERVAL_MINUTES))
                or cfg.POLL_INTERVAL_MINUTES
            )
        except ValueError:
            interval = float(cfg.POLL_INTERVAL_MINUTES)

    return {
        "controller_running": enabled,
        "scheduler": "celery_beat",
        "interval_minutes": interval,
        "stop_requested": False,
        "periodic_task": PERIODIC_TASK_NAME,
        "celery_task": CELERY_TASK_NAME,
        "enabled": enabled,
        "last_run_at": (
            task.last_run_at.isoformat() if task and task.last_run_at else None
        ),
        "total_run_count": int(task.total_run_count) if task else 0,
    }


def start_loop(interval_minutes: float | None = None) -> dict[str, Any]:
    """启用 Beat 周期任务（不启动 worker/beat 进程本身）。"""
    _setup_django()
    from django.utils import timezone
    from django_celery_beat.models import PeriodicTask

    from multi_platform_project.celery_queues import QUEUE_LOOP

    minutes = max(1.0, float(interval_minutes or cfg.POLL_INTERVAL_MINUTES))
    init_db()
    schedule, every = _get_or_create_interval(minutes)

    existing = PeriodicTask.objects.filter(name=PERIODIC_TASK_NAME).first()
    already_on = bool(
        existing
        and existing.enabled
        and existing.interval_id
        and int(existing.interval.every) == every
    )
    if already_on:
        snap = status_snapshot()
        return {
            "ok": True,
            "started": False,
            "created": False,
            "message": f"Celery Beat 轮询已在运行（每 {every} 分钟）",
            "hint": _WORKER_HINT,
            "hint_worker": _WORKER_HINT,
            **snap,
        }

    task, created = PeriodicTask.objects.update_or_create(
        name=PERIODIC_TASK_NAME,
        defaults={
            "task": CELERY_TASK_NAME,
            "queue": QUEUE_LOOP,
            "interval": schedule,
            "crontab": None,
            "solar": None,
            "clocked": None,
            "enabled": True,
            "one_off": False,
            "description": "TikTok 防超卖轮询（多店拉单→库存→标签→动作）",
        },
    )
    PeriodicTask.objects.filter(pk=task.pk).update(enabled=True)

    set_cursor(JOB_LOOP_MODE, "loop")
    set_cursor(JOB_LOOP_INTERVAL_MIN, str(every))

    snap = status_snapshot()
    if created:
        msg = f"已创建 Celery Beat 任务，每 {every} 分钟一轮"
    else:
        msg = f"已启用 Celery Beat 轮询，每 {every} 分钟一轮"

    return {
        "ok": True,
        "started": True,
        "created": created,
        "message": msg,
        "hint": _WORKER_HINT,
        "hint_worker": _WORKER_HINT,
        "updated_at": timezone.now().isoformat(),
        **snap,
    }


def stop_loop() -> dict[str, Any]:
    """禁用 Beat 周期任务。"""
    _setup_django()
    from django_celery_beat.models import PeriodicTask

    updated = PeriodicTask.objects.filter(name=PERIODIC_TASK_NAME, enabled=True).update(
        enabled=False
    )
    set_cursor(JOB_LOOP_MODE, "stopped")
    if (get_cursor(JOB_LAST_STATUS) or "") == "running":
        # 不强制改 running：本轮可能还在 worker 里跑完；仅标记调度已关
        pass

    snap = status_snapshot()
    if updated:
        msg = "已停止 Celery Beat 轮询（本轮若在执行会跑完）"
    else:
        msg = "当前没有启用中的 Beat 轮询"
    return {
        "ok": True,
        "stopped": bool(updated),
        "message": msg,
        **snap,
    }
