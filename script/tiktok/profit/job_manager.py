"""毛利定时任务启停（Celery Beat + django-celery-beat）。

今日实时毛利：由防超卖后置任务同频更新。
近 7 日趋势：本模块注册的日更任务补历史空缺。
"""

from __future__ import annotations

from typing import Any

PERIODIC_TASK_NAME = "profit-daily-trend"
# 兼容旧名：若仍存在则一并停用/迁移
LEGACY_PERIODIC_TASK_NAME = "profit-loop"
CELERY_TASK_NAME = "profit.run_daily_trend"
LEGACY_CELERY_TASK_NAME = "profit.run_recent"
FX_PERIODIC_TASK_NAME = "profit-daily-exchange-rate"
FX_CELERY_TASK_NAME = "profit.refresh_exchange_rate"
DEFAULT_LOOKBACK_DAYS = 7
# 与 CELERY_TIMEZONE / 业务日一致：墨西哥城 01:10（勿用 UTC crontab，
# 在 CELERY_ENABLE_UTC=False 时会反复被判定 due，刷爆队列）
DEFAULT_CRONTAB_TZ = "America/Mexico_City"
DEFAULT_CRONTAB_HOUR = 1
DEFAULT_CRONTAB_MINUTE = 10
# 汇率日更略早于趋势任务，保证当日毛利用到新汇率
FX_CRONTAB_HOUR = 0
FX_CRONTAB_MINUTE = 30


def _setup_django() -> None:
    import os
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    tiktok_dir = root / "script" / "tiktok"
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    if str(tiktok_dir) not in sys.path:
        sys.path.insert(0, str(tiktok_dir))

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "multi_platform_project.settings")
    import django

    django.setup()


def _get_or_create_daily_crontab(
    *,
    hour: int = DEFAULT_CRONTAB_HOUR,
    minute: int = DEFAULT_CRONTAB_MINUTE,
    tz: str = DEFAULT_CRONTAB_TZ,
):
    from django_celery_beat.models import CrontabSchedule

    schedule, _ = CrontabSchedule.objects.get_or_create(
        minute=str(minute),
        hour=str(hour),
        day_of_week="*",
        day_of_month="*",
        month_of_year="*",
        timezone=tz,
    )
    return schedule


def is_running() -> bool:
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
    schedule_desc = "daily"
    if task and task.crontab_id:
        try:
            c = task.crontab
            schedule_desc = f"cron {c.hour}:{c.minute} {c.timezone}"
        except Exception:
            pass
    return {
        "controller_running": enabled,
        "scheduler": "celery_beat",
        "schedule": schedule_desc,
        "interval_minutes": 24 * 60,
        "periodic_task": PERIODIC_TASK_NAME,
        "celery_task": CELERY_TASK_NAME,
        "enabled": enabled,
        "last_run_at": (
            task.last_run_at.isoformat() if task and task.last_run_at else None
        ),
        "total_run_count": int(task.total_run_count) if task else 0,
    }


def heal_schedule(*, lookback_days: int = DEFAULT_LOOKBACK_DAYS) -> dict[str, Any]:
    """修复错误 crontab（如 UTC）并重置异常 run 计数，避免启动时连环调度。"""
    _setup_django()
    from django.utils import timezone
    from django_celery_beat.models import PeriodicTask, PeriodicTasks

    from multi_platform_project.celery_queues import QUEUE_PROFIT

    days = max(2, int(lookback_days or DEFAULT_LOOKBACK_DAYS))
    crontab = _get_or_create_daily_crontab()

    PeriodicTask.objects.filter(name=LEGACY_PERIODIC_TASK_NAME).update(enabled=False)

    task, created = PeriodicTask.objects.update_or_create(
        name=PERIODIC_TASK_NAME,
        defaults={
            "task": CELERY_TASK_NAME,
            "queue": QUEUE_PROFIT,
            "interval": None,
            "crontab": crontab,
            "solar": None,
            "clocked": None,
            "enabled": True,
            "one_off": False,
            "kwargs": f'{{"lookback_days": {days}}}',
            "description": (
                f"近 {days} 日销售趋势补缺（每天一次 "
                f"{DEFAULT_CRONTAB_TZ} "
                f"{DEFAULT_CRONTAB_HOUR:02d}:{DEFAULT_CRONTAB_MINUTE:02d}；"
                "今日毛利由防超卖同频更新）"
            ),
        },
    )
    # 防止历史错误调度留下的天文数字 total_run_count / 过期 last_run 触发追赶
    PeriodicTask.objects.filter(pk=task.pk).update(
        total_run_count=0,
        last_run_at=timezone.now(),
        enabled=True,
    )
    PeriodicTasks.update_changed()
    snap = status_snapshot()
    return {
        "ok": True,
        "created": created,
        "healed": True,
        "message": "已修复 profit-daily-trend 为墨西哥城日更，并重置调度状态",
        "lookback_days": days,
        "fx": ensure_exchange_rate_beat(enable=True),
        **snap,
    }


def ensure_exchange_rate_beat(*, enable: bool = True) -> dict[str, Any]:
    """注册/启用每日 MXN→CNY 汇率刷新 Beat。"""
    _setup_django()
    from django_celery_beat.models import PeriodicTask, PeriodicTasks

    from multi_platform_project.celery_queues import QUEUE_PROFIT

    crontab = _get_or_create_daily_crontab(
        hour=FX_CRONTAB_HOUR,
        minute=FX_CRONTAB_MINUTE,
        tz=DEFAULT_CRONTAB_TZ,
    )
    task, created = PeriodicTask.objects.update_or_create(
        name=FX_PERIODIC_TASK_NAME,
        defaults={
            "task": FX_CELERY_TASK_NAME,
            "queue": QUEUE_PROFIT,
            "interval": None,
            "crontab": crontab,
            "solar": None,
            "clocked": None,
            "enabled": enable,
            "one_off": False,
            "kwargs": "{}",
            "description": (
                f"每日刷新毛利用 MXN→CNY 汇率（{DEFAULT_CRONTAB_TZ} "
                f"{FX_CRONTAB_HOUR:02d}:{FX_CRONTAB_MINUTE:02d}）"
            ),
        },
    )
    PeriodicTasks.update_changed()
    return {
        "ok": True,
        "created": created,
        "enabled": bool(task.enabled),
        "periodic_task": FX_PERIODIC_TASK_NAME,
        "celery_task": FX_CELERY_TASK_NAME,
        "schedule": (
            f"cron {FX_CRONTAB_HOUR}:{FX_CRONTAB_MINUTE:02d} {DEFAULT_CRONTAB_TZ}"
        ),
    }


def start_loop(
    interval_minutes: float | None = None,
    *,
    lookback_days: int = DEFAULT_LOOKBACK_DAYS,
    enable: bool = True,
) -> dict[str, Any]:
    """注册/启用近7日趋势「每天一次」Beat 任务。"""
    _setup_django()
    from django.utils import timezone
    from django_celery_beat.models import PeriodicTask, PeriodicTasks

    from multi_platform_project.celery_queues import QUEUE_PROFIT

    days = max(2, int(lookback_days or DEFAULT_LOOKBACK_DAYS))
    crontab = _get_or_create_daily_crontab()

    PeriodicTask.objects.filter(name=LEGACY_PERIODIC_TASK_NAME).update(enabled=False)

    task, created = PeriodicTask.objects.update_or_create(
        name=PERIODIC_TASK_NAME,
        defaults={
            "task": CELERY_TASK_NAME,
            "queue": QUEUE_PROFIT,
            "interval": None,
            "crontab": crontab,
            "solar": None,
            "clocked": None,
            "enabled": enable,
            "one_off": False,
            "kwargs": f'{{"lookback_days": {days}}}',
            "description": (
                f"近 {days} 日销售趋势补缺（每天一次 "
                f"{DEFAULT_CRONTAB_TZ} "
                f"{DEFAULT_CRONTAB_HOUR:02d}:{DEFAULT_CRONTAB_MINUTE:02d}；"
                "今日毛利由防超卖同频更新）"
            ),
        },
    )
    # 若曾被错误 UTC crontab 刷跑，顺带复位
    if int(task.total_run_count or 0) > 1000:
        PeriodicTask.objects.filter(pk=task.pk).update(
            total_run_count=0,
            last_run_at=timezone.now(),
        )
    if enable:
        PeriodicTask.objects.filter(pk=task.pk).update(enabled=True)
    PeriodicTasks.update_changed()

    fx = ensure_exchange_rate_beat(enable=enable)

    snap = status_snapshot()
    msg = (
        f"已{'创建' if created else '更新'}近7日趋势日更任务"
        if enable
        else "已注册近7日趋势日更任务（当前未启用）"
    )
    return {
        "ok": True,
        "started": enable,
        "created": created,
        "message": msg,
        "lookback_days": days,
        "updated_at": timezone.now().isoformat(),
        "fx": fx,
        **snap,
    }


def stop_loop() -> dict[str, Any]:
    _setup_django()
    from django_celery_beat.models import PeriodicTask

    updated = PeriodicTask.objects.filter(
        name__in=(PERIODIC_TASK_NAME, LEGACY_PERIODIC_TASK_NAME), enabled=True
    ).update(enabled=False)
    snap = status_snapshot()
    msg = (
        "已停止毛利日更 Beat 任务"
        if updated
        else "当前没有启用中的毛利日更任务"
    )
    return {"ok": True, "stopped": bool(updated), "message": msg, **snap}
