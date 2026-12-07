"""Celery 多队列：loop / profit / heavy / light（Linux 生产 + 开发多 Worker）。"""

from __future__ import annotations

QUEUE_LOOP = "oversell.loop"
QUEUE_PROFIT = "oversell.profit"
QUEUE_HEAVY = "oversell.heavy"
QUEUE_LIGHT = "oversell.light"

ALL_QUEUES: tuple[str, ...] = (
    QUEUE_LOOP,
    QUEUE_PROFIT,
    QUEUE_HEAVY,
    QUEUE_LIGHT,
)

# Linux prefork Worker 默认并发（可用环境变量在启动脚本里覆盖）
WORKER_LOOP_CONCURRENCY = 1
WORKER_PROFIT_CONCURRENCY = 2
WORKER_HEAVY_CONCURRENCY = 2
WORKER_LIGHT_CONCURRENCY = 2

# Celery 任务名 → 队列
CELERY_TASK_ROUTES: dict[str, dict[str, str]] = {
    # loop：仅防超卖轮询
    "oversell.run_once": {"queue": QUEUE_LOOP},
    # profit：毛利 / 汇率
    "profit.run_portal_job": {"queue": QUEUE_PROFIT},
    "profit.run_after_oversell": {"queue": QUEUE_PROFIT},
    "profit.run_recent": {"queue": QUEUE_PROFIT},
    "profit.run_daily_trend": {"queue": QUEUE_PROFIT},
    "profit.refresh_exchange_rate": {"queue": QUEUE_PROFIT},
    # heavy：门户长任务 + 拉品 + 库存同步
    "oversell.run_pending_add_inv_scan_job": {"queue": QUEUE_HEAVY},
    "oversell.run_stock_sync_job": {"queue": QUEUE_HEAVY},
    "oversell.run_bulk_zero_links_job": {"queue": QUEUE_HEAVY},
    "finance.run_settlement_export_job": {"queue": QUEUE_HEAVY},
    "oversell.sync_product_catalog_full": {"queue": QUEUE_HEAVY},
    "oversell.sync_product_catalog_incremental": {"queue": QUEUE_HEAVY},
    "oversell.fix_listing_local_sku_conflicts": {"queue": QUEUE_HEAVY},
    # light：调库存 Job、短扫描
    "oversell.run_inventory_adjust_job": {"queue": QUEUE_LIGHT},
    "oversell.scan_listing_seller_mismatch": {"queue": QUEUE_LIGHT},
}

# django-celery-beat PeriodicTask.task → queue（bootstrap 写入 DB）
BEAT_TASK_QUEUE: dict[str, str] = {
    "oversell.run_once": QUEUE_LOOP,
    "profit.run_daily_trend": QUEUE_PROFIT,
    "profit.refresh_exchange_rate": QUEUE_PROFIT,
    "oversell.sync_product_catalog_full": QUEUE_HEAVY,
    "oversell.sync_product_catalog_incremental": QUEUE_HEAVY,
    "oversell.scan_listing_seller_mismatch": QUEUE_LIGHT,
}


def build_celery_task_queues():
    from kombu import Exchange, Queue

    return tuple(
        Queue(name, Exchange(name, type="direct"), routing_key=name)
        for name in ALL_QUEUES
    )


def queue_for_celery_task(task_name: str) -> str | None:
    route = CELERY_TASK_ROUTES.get(str(task_name or "").strip())
    if route:
        return route.get("queue")
    return None
