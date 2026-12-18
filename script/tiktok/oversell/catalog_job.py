"""Product 拉品定时任务启停（Celery Beat）。

全量：默认每周日北京时间 00:00（可在防超卖配置页调整）
增量：每 6 小时（0/6/12/18:40，北京时间；按 watermark_ts）
"""

from __future__ import annotations

import json
from typing import Any

FULL_PERIODIC_NAME = "product-catalog-full"
INCR_PERIODIC_NAME = "product-catalog-incremental"
FULL_CELERY_NAME = "oversell.sync_product_catalog_full"
INCR_CELERY_NAME = "oversell.sync_product_catalog_incremental"

DEFAULT_CRONTAB_TZ = "Asia/Shanghai"
FULL_HOUR = 0
FULL_MINUTE = 0
# cron：0=周日
FULL_DAY_OF_WEEK = "0"
# 增量：0/6/12/18 点
INCR_HOURS = "0,6,12,18"
INCR_MINUTE = 40

_DOW_LABELS = ("周日", "周一", "周二", "周三", "周四", "周五", "周六", "每天")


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


def _crontab(
    *,
    hour: str | int,
    minute: int,
    day_of_week: str = "*",
    tz: str = DEFAULT_CRONTAB_TZ,
):
    from django_celery_beat.models import CrontabSchedule

    schedule, _ = CrontabSchedule.objects.get_or_create(
        minute=str(minute),
        hour=str(hour),
        day_of_week=str(day_of_week),
        day_of_month="*",
        month_of_year="*",
        timezone=tz,
    )
    return schedule


def _day_of_week_label(dow: str) -> str:
    if dow == "*":
        return _DOW_LABELS[7]
    try:
        idx = int(dow)
        if 0 <= idx <= 6:
            return _DOW_LABELS[idx]
    except (TypeError, ValueError):
        pass
    return dow


def resolve_schedule_params(values: dict[str, Any] | None = None) -> dict[str, Any]:
    """从防超卖配置或 config 默认值解析 Beat 参数。"""
    if values is None:
        try:
            from oversell.rule_settings import load_values

            values = load_values(use_cache=False)
        except Exception:
            from . import config as cfg

            values = {
                "PRODUCT_CATALOG_FULL_ENABLED": cfg.PRODUCT_CATALOG_FULL_ENABLED,
                "PRODUCT_CATALOG_FULL_HOUR": cfg.PRODUCT_CATALOG_FULL_HOUR,
                "PRODUCT_CATALOG_FULL_MINUTE": cfg.PRODUCT_CATALOG_FULL_MINUTE,
                "PRODUCT_CATALOG_FULL_DAY_OF_WEEK": cfg.PRODUCT_CATALOG_FULL_DAY_OF_WEEK,
            }

    dow_raw = int(values.get("PRODUCT_CATALOG_FULL_DAY_OF_WEEK", FULL_DAY_OF_WEEK))
    dow = "*" if dow_raw >= 7 else str(max(0, min(6, dow_raw)))
    hour = int(values.get("PRODUCT_CATALOG_FULL_HOUR", FULL_HOUR))
    minute = int(values.get("PRODUCT_CATALOG_FULL_MINUTE", FULL_MINUTE))
    enabled = bool(values.get("PRODUCT_CATALOG_FULL_ENABLED", True))
    return {
        "full_enabled": enabled,
        "full_hour": max(0, min(23, hour)),
        "full_minute": max(0, min(59, minute)),
        "full_day_of_week": dow,
        "full_day_label": _day_of_week_label(dow),
        "timezone": DEFAULT_CRONTAB_TZ,
    }


def _full_schedule_text(params: dict[str, Any]) -> str:
    h = int(params["full_hour"])
    m = int(params["full_minute"])
    return (
        f"{params['full_day_label']} {h:02d}:{m:02d} {params['timezone']}"
    )


def apply_schedule_from_config(values: dict[str, Any] | None = None) -> dict[str, Any]:
    """按防超卖配置写入/更新 django-celery-beat 任务。"""
    params = resolve_schedule_params(values)
    return start_schedules(
        enable_full=bool(params["full_enabled"]),
        enable_incr=True,
        full_hour=params["full_hour"],
        full_minute=params["full_minute"],
        full_day_of_week=params["full_day_of_week"],
    )


def start_schedules(
    *,
    enable: bool = True,
    enable_full: bool | None = None,
    enable_incr: bool | None = None,
    full_hour: int | None = None,
    full_minute: int | None = None,
    full_day_of_week: str | None = None,
) -> dict[str, Any]:
    _setup_django()
    from django_celery_beat.models import PeriodicTask, PeriodicTasks

    from multi_platform_project.celery_queues import QUEUE_HEAVY

    params = resolve_schedule_params()
    if full_hour is not None:
        params["full_hour"] = int(full_hour)
    if full_minute is not None:
        params["full_minute"] = int(full_minute)
    if full_day_of_week is not None:
        params["full_day_of_week"] = str(full_day_of_week)
        params["full_day_label"] = _day_of_week_label(str(full_day_of_week))

    full_on = bool(enable if enable_full is None else enable_full)
    incr_on = bool(enable if enable_incr is None else enable_incr)

    full_sched = _crontab(
        hour=params["full_hour"],
        minute=params["full_minute"],
        day_of_week=params["full_day_of_week"],
    )
    incr_sched = _crontab(hour=INCR_HOURS, minute=INCR_MINUTE)

    full, full_created = PeriodicTask.objects.update_or_create(
        name=FULL_PERIODIC_NAME,
        defaults={
            "task": FULL_CELERY_NAME,
            "queue": QUEUE_HEAVY,
            "crontab": full_sched,
            "interval": None,
            "enabled": full_on,
            "kwargs": json.dumps({}),
            "description": "TikTok Product 全量拉品（防超卖配置可调）",
        },
    )
    incr, incr_created = PeriodicTask.objects.update_or_create(
        name=INCR_PERIODIC_NAME,
        defaults={
            "task": INCR_CELERY_NAME,
            "queue": QUEUE_HEAVY,
            "crontab": incr_sched,
            "interval": None,
            "enabled": incr_on,
            "kwargs": json.dumps({}),
            "description": "TikTok Product 增量拉品（水位）",
        },
    )
    PeriodicTasks.update_changed()
    ensure_warehouse_product_schedule(enabled=True)
    ensure_alias_sync_schedule(enabled=True)
    ensure_selling_price_schedule(enabled=True)
    sched_text = _full_schedule_text(params)
    return {
        "ok": True,
        "full": {
            "periodic_task": FULL_PERIODIC_NAME,
            "celery_task": FULL_CELERY_NAME,
            "enabled": full.enabled,
            "created": full_created,
            "schedule": sched_text,
        },
        "incremental": {
            "periodic_task": INCR_PERIODIC_NAME,
            "celery_task": INCR_CELERY_NAME,
            "enabled": incr.enabled,
            "created": incr_created,
            "schedule": f"cron {INCR_HOURS}:{INCR_MINUTE:02d} {DEFAULT_CRONTAB_TZ}",
        },
        "message": "product catalog beat registered",
    }


WH_PRODUCT_PERIODIC_NAME = "warehouse-product-sync"
WH_PRODUCT_CELERY_NAME = "oversell.sync_warehouse_products"


def ensure_warehouse_product_schedule(*, enabled: bool = True) -> dict[str, Any]:
    """蓝舸/芯宏/领星 SKU 主数据：每 4 小时（北京时间 0/4/8/12/16/20 点 20 分）同步到产品管理。"""
    _setup_django()
    from django_celery_beat.models import PeriodicTask, PeriodicTasks

    from multi_platform_project.celery_queues import QUEUE_HEAVY

    sched = _crontab(hour="0,4,8,12,16,20", minute=20)
    task, created = PeriodicTask.objects.update_or_create(
        name=WH_PRODUCT_PERIODIC_NAME,
        defaults={
            "task": WH_PRODUCT_CELERY_NAME,
            "queue": QUEUE_HEAVY,
            "crontab": sched,
            "interval": None,
            "enabled": enabled,
            "kwargs": json.dumps({}),
            "description": "蓝舸/芯宏/领星 SKU 主数据同步到产品管理（新上架 SKU 入白名单）",
        },
    )
    PeriodicTasks.update_changed()
    return {"periodic_task": task.name, "enabled": task.enabled, "created": created}


ALIAS_SYNC_PERIODIC_NAME = "sku-alias-feishu-sync"
ALIAS_SYNC_CELERY_NAME = "oversell.sync_sku_alias_feishu"


def ensure_alias_sync_schedule(*, enabled: bool = True) -> dict[str, Any]:
    """多产品映射：每天北京时间 00:00 从飞书表覆盖同步。"""
    _setup_django()
    from django_celery_beat.models import PeriodicTask, PeriodicTasks

    from multi_platform_project.celery_queues import QUEUE_HEAVY

    sched = _crontab(hour="0", minute=0)
    task, created = PeriodicTask.objects.update_or_create(
        name=ALIAS_SYNC_PERIODIC_NAME,
        defaults={
            "task": ALIAS_SYNC_CELERY_NAME,
            "queue": QUEUE_HEAVY,
            "crontab": sched,
            "interval": None,
            "enabled": enabled,
            "kwargs": json.dumps({}),
            "description": "飞书表 → 多产品映射（以表格为准覆盖，记录变更）",
        },
    )
    PeriodicTasks.update_changed()
    return {"periodic_task": task.name, "enabled": task.enabled, "created": created}


SELLING_PRICE_PERIODIC_NAME = "selling-price-feishu-sync"
SELLING_PRICE_CELERY_NAME = "oversell.selling_price_sync"


def ensure_selling_price_schedule(*, enabled: bool = True) -> dict[str, Any]:
    """限价管理：每天北京时间 00:00 从飞书同步限价表 + 物流表（限价更新 / 到货提醒依赖它）。"""
    _setup_django()
    from django_celery_beat.models import PeriodicTask, PeriodicTasks

    from multi_platform_project.celery_queues import QUEUE_HEAVY

    sched = _crontab(hour="0", minute=0)
    task, created = PeriodicTask.objects.update_or_create(
        name=SELLING_PRICE_PERIODIC_NAME,
        defaults={
            "task": SELLING_PRICE_CELERY_NAME,
            "queue": QUEUE_HEAVY,
            "crontab": sched,
            "interval": None,
            "enabled": enabled,
            "kwargs": json.dumps({"which": "all"}),
            "description": "飞书限价表/物流表 → 限价管理（限价更新提醒、到货提醒）",
        },
    )
    PeriodicTasks.update_changed()
    return {"periodic_task": task.name, "enabled": task.enabled, "created": created}


def stop_schedules() -> dict[str, Any]:
    _setup_django()
    from django_celery_beat.models import PeriodicTask, PeriodicTasks

    n = PeriodicTask.objects.filter(
        name__in=[FULL_PERIODIC_NAME, INCR_PERIODIC_NAME]
    ).update(enabled=False)
    PeriodicTasks.update_changed()
    return {"ok": True, "disabled": n, "message": "product catalog beat disabled"}


def status_snapshot() -> dict[str, Any]:
    _setup_django()
    from django_celery_beat.models import PeriodicTask
    from oversell_app.models import ProductCatalogSyncState, ShopListingSku

    params = resolve_schedule_params()

    def _one(name: str) -> dict[str, Any]:
        t = PeriodicTask.objects.filter(name=name).first()
        crontab = getattr(t, "crontab", None) if t else None
        live_schedule = None
        if crontab:
            live_schedule = (
                f"dow={crontab.day_of_week} "
                f"{crontab.hour}:{int(crontab.minute):02d} {crontab.timezone}"
            )
        return {
            "name": name,
            "enabled": bool(t and t.enabled),
            "last_run_at": t.last_run_at.isoformat() if t and t.last_run_at else None,
            "total_run_count": int(t.total_run_count) if t else 0,
            "live_schedule": live_schedule,
        }

    state = ProductCatalogSyncState.get_solo()
    return {
        "configured_full_schedule": _full_schedule_text(params),
        "configured_timezone": params["timezone"],
        "full": _one(FULL_PERIODIC_NAME),
        "incremental": _one(INCR_PERIODIC_NAME),
        "sync_state": {
            "last_mode": state.last_mode,
            "last_ok": state.last_ok,
            "last_full_at": state.last_full_at.isoformat() if state.last_full_at else None,
            "last_incremental_at": (
                state.last_incremental_at.isoformat() if state.last_incremental_at else None
            ),
            "watermark_ts": state.watermark_ts,
            "last_stats": state.last_stats,
            "last_error": state.last_error,
        },
        "listing_count": ShopListingSku.objects.filter(is_active=True).count(),
        "matched_count": ShopListingSku.objects.filter(
            is_active=True
        )
        .exclude(local_sku="")
        .count(),
    }
