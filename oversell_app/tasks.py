"""Celery 任务：防超卖一轮流水线 + 后置增量毛利。"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from celery import shared_task
from celery.utils.log import get_task_logger
from django.core.cache import cache

logger = get_task_logger(__name__)

_TIKTOK_DIR = Path(__file__).resolve().parents[1] / "script" / "tiktok"
if str(_TIKTOK_DIR) not in sys.path:
    sys.path.insert(0, str(_TIKTOK_DIR))

LOCK_KEY = "oversell:run_once:lock"
LOCK_TTL_SECONDS = 45 * 60

PROFIT_LOCK_KEY = "profit:run_recent:lock"
PROFIT_LOCK_TTL_SECONDS = 60 * 60
# 防超卖后置：短锁，一轮啃一批缺口店（默认 30 并发），应在数分钟内结束
AFTER_OVERSELL_LOCK_TTL_SECONDS = 20 * 60
# 门户异步多店：较低并发，降低 Open API / 连接打满风险
PORTAL_PROFIT_MAX_WORKERS = 3
# running 超过该分钟无进度更新视为僵死
PROFIT_JOB_STALE_MINUTES = 45


def _profit_lock_heartbeat(token: str, *, ttl: int | None = None) -> None:
    """续期毛利互斥锁（持有者校验）。"""
    if cache.get(PROFIT_LOCK_KEY) == token:
        cache.set(
            PROFIT_LOCK_KEY,
            token,
            timeout=int(ttl if ttl is not None else PROFIT_LOCK_TTL_SECONDS),
        )


def mark_stale_profit_jobs(*, minutes: int | None = None) -> int:
    """将长时间无更新的 queued/running 任务标为失败。"""
    from datetime import timedelta

    from django.utils import timezone
    from oversell_app.models import ProfitJob

    mins = int(minutes if minutes is not None else PROFIT_JOB_STALE_MINUTES)
    cutoff = timezone.now() - timedelta(minutes=max(5, mins))
    qs = ProfitJob.objects.filter(
        status__in=ProfitJob.ACTIVE_STATUSES,
        updated_at__lt=cutoff,
    )
    n = 0
    now = timezone.now()
    for job in qs.iterator():
        job.status = ProfitJob.ST_FAILED
        job.error = (
            job.error
            or f"任务超时无进度（>{mins} 分钟），已自动标记失败；可重新发起计算"
        )
        job.message = "已超时失败"
        job.finished_at = now
        job.updated_at = now
        job.save(
            update_fields=[
                "status",
                "error",
                "message",
                "finished_at",
                "updated_at",
            ]
        )
        n += 1
    return n


def _shop_result_summary(result: dict[str, Any]) -> dict[str, Any]:
    return {
        "shop_id": str(result.get("shop_id") or ""),
        "ok": bool(result.get("ok", not result.get("error"))),
        "written": int(result.get("written") or 0),
        "profit_sum": float(result.get("profit_sum") or 0),
        "sales_sum": float(result.get("sales_sum") or 0),
        "error": str(result.get("error") or "")[:500],
    }


@shared_task(
    name="profit.run_portal_job",
    bind=True,
    ignore_result=False,
    soft_time_limit=120 * 60,
    time_limit=130 * 60,
)
def profit_run_portal_job(self, job_id: int) -> dict[str, Any]:
    """门户异步毛利：共享 PROFIT_LOCK，按店更新 ProfitJob 进度。"""
    from django.utils import timezone
    from oversell_app.models import ProfitJob
    from profit.sync import recompute_many_shops

    mark_stale_profit_jobs()
    try:
        job = ProfitJob.objects.get(pk=int(job_id))
    except ProfitJob.DoesNotExist:
        logger.error("[profit] portal job #%s 不存在", job_id)
        return {"ok": False, "error": "job not found"}

    if job.status in (
        ProfitJob.ST_SUCCEEDED,
        ProfitJob.ST_FAILED,
        ProfitJob.ST_CANCELLED,
    ):
        return {"ok": True, "skipped": True, "reason": "already_finished", "job_id": job.id}

    token = f"portal:{job.id}:{self.request.id or 'manual'}"
    acquired = cache.add(PROFIT_LOCK_KEY, token, timeout=PROFIT_LOCK_TTL_SECONDS)
    if not acquired:
        holder = cache.get(PROFIT_LOCK_KEY)
        now = timezone.now()
        job.status = ProfitJob.ST_FAILED
        job.error = f"另有毛利任务进行中（holder={holder}），请稍后再试"
        job.message = "未能获取计算锁"
        job.finished_at = now
        job.updated_at = now
        job.celery_task_id = str(self.request.id or "")
        job.save(
            update_fields=[
                "status",
                "error",
                "message",
                "finished_at",
                "updated_at",
                "celery_task_id",
            ]
        )
        return {"ok": False, "skipped": True, "reason": "lock_busy", "job_id": job.id}

    now = timezone.now()
    job.status = ProfitJob.ST_RUNNING
    job.started_at = job.started_at or now
    job.updated_at = now
    job.message = "开始计算"
    job.celery_task_id = str(self.request.id or "")
    job.shop_results = []
    job.done_shops = 0
    job.failed_shops = 0
    job.save(
        update_fields=[
            "status",
            "started_at",
            "updated_at",
            "message",
            "celery_task_id",
            "shop_results",
            "done_shops",
            "failed_shops",
        ]
    )

    shop_ids = [str(s).strip() for s in (job.shop_ids or []) if str(s).strip()]

    if job.cancel_requested:
        now_ts = timezone.now()
        job.status = ProfitJob.ST_CANCELLED
        job.message = "已取消（任务开始前）"
        job.finished_at = now_ts
        job.updated_at = now_ts
        job.save(
            update_fields=["status", "message", "finished_at", "updated_at"]
        )
        if cache.get(PROFIT_LOCK_KEY) == token:
            cache.delete(PROFIT_LOCK_KEY)
        return {"ok": True, "cancelled": True, "job_id": job.id}

    def _should_cancel() -> bool:
        return bool(
            ProfitJob.objects.filter(pk=job.id, cancel_requested=True).exists()
        )

    def _on_progress(event: dict[str, Any]) -> None:
        _profit_lock_heartbeat(token)
        ev = str(event.get("event") or "")
        sid = str(event.get("shop_id") or "")
        fresh = ProfitJob.objects.filter(pk=job.id).first()
        if fresh is None:
            return
        now_ts = timezone.now()
        if ev == "prep_start":
            if not fresh.cancel_requested:
                fresh.message = (
                    "准备共享出库索引（芯宏/领星/蓝舸，店铺进度尚未开始）…"
                )
                fresh.updated_at = now_ts
                fresh.save(update_fields=["message", "updated_at"])
            return
        if ev == "prep_step":
            msg = str(event.get("message") or "").strip()
            if msg and not fresh.cancel_requested:
                fresh.message = msg
            fresh.updated_at = now_ts
            fresh.save(update_fields=["message", "updated_at"])
            return
        if ev == "shop_start":
            fresh.current_shop_id = sid
            if not fresh.cancel_requested:
                fresh.message = f"计算中 {sid}（{event.get('index')}/{event.get('total')}）"
            fresh.updated_at = now_ts
            fresh.save(
                update_fields=["current_shop_id", "message", "updated_at"]
            )
            return
        if ev == "shop_done":
            result = event.get("result") if isinstance(event.get("result"), dict) else {}
            summary = _shop_result_summary(result or {"shop_id": sid})
            results = list(fresh.shop_results or [])
            results.append(summary)
            fresh.shop_results = results
            fresh.done_shops = len(results)
            fresh.failed_shops = sum(1 for r in results if not r.get("ok"))
            fresh.current_shop_id = sid
            fresh.message = (
                f"已完成 {fresh.done_shops}/{fresh.total_shops}"
                + (f"（失败 {fresh.failed_shops}）" if fresh.failed_shops else "")
            )
            fresh.updated_at = now_ts
            fresh.save(
                update_fields=[
                    "shop_results",
                    "done_shops",
                    "failed_shops",
                    "current_shop_id",
                    "message",
                    "updated_at",
                ]
            )
            return
        if ev == "cancelled":
            fresh.message = "正在取消…"
            fresh.updated_at = now_ts
            fresh.save(update_fields=["message", "updated_at"])

    try:
        logger.info(
            "[profit] portal job #%s start shops=%s %s~%s",
            job.id,
            len(shop_ids),
            job.start_date,
            job.end_date,
        )
        result = recompute_many_shops(
            shop_ids,
            job.start_date,
            job.end_date,
            fetch_alliance=bool(job.fetch_alliance),
            use_open_api=True,
            max_workers=min(PORTAL_PROFIT_MAX_WORKERS, max(1, len(shop_ids))),
            verbose=True,
            force_full_outbound=bool(job.force_full_outbound),
            trigger="portal",
            progress_callback=_on_progress,
            should_cancel=_should_cancel,
            portal_job_id=int(job.id),
        )
        fresh = ProfitJob.objects.get(pk=job.id)
        if fresh.status not in ProfitJob.ACTIVE_STATUSES:
            return {
                "ok": True,
                "skipped": True,
                "reason": "already_terminal",
                "job_id": job.id,
                "status": fresh.status,
            }
        now_ts = timezone.now()
        fresh.finished_at = now_ts
        fresh.updated_at = now_ts
        fresh.current_shop_id = ""
        if result.get("cancelled") or fresh.cancel_requested:
            fresh.status = ProfitJob.ST_CANCELLED
            fresh.message = (
                f"已取消：完成 {fresh.done_shops}/{fresh.total_shops}"
                f"（失败 {fresh.failed_shops}）"
            )
            fresh.error = ""
        elif int(result.get("failed_count") or 0) > 0:
            fresh.status = ProfitJob.ST_FAILED
            fresh.message = (
                f"完成但有失败：{fresh.done_shops}/{fresh.total_shops}，"
                f"失败 {result.get('failed_count')}"
            )
            fresh.error = f"failed_count={result.get('failed_count')}"
        else:
            fresh.status = ProfitJob.ST_SUCCEEDED
            fresh.message = (
                f"计算完成：{fresh.done_shops} 店，"
                f"写入 {result.get('written')} 单，"
                f"毛利 {result.get('profit_sum')}"
            )
            fresh.error = ""
        fresh.save(
            update_fields=[
                "status",
                "message",
                "error",
                "finished_at",
                "updated_at",
                "current_shop_id",
            ]
        )
        logger.info(
            "[profit] portal job #%s done status=%s written=%s",
            job.id,
            fresh.status,
            result.get("written"),
        )
        return {
            "ok": fresh.status == ProfitJob.ST_SUCCEEDED,
            "job_id": job.id,
            "status": fresh.status,
            "written": result.get("written"),
            "failed_count": result.get("failed_count"),
            "cancelled": bool(result.get("cancelled")),
        }
    except Exception as exc:
        from celery.exceptions import SoftTimeLimitExceeded

        logger.exception("[profit] portal job #%s 失败", job.id)
        now_ts = timezone.now()
        msg = "计算异常中断（已完成店铺结果已保留）"
        if isinstance(exc, SoftTimeLimitExceeded):
            msg = "计算超时中断（已完成店铺结果已保留，可缩小区间或分批重试）"
        ProfitJob.objects.filter(pk=job.id).update(
            status=ProfitJob.ST_FAILED,
            error=str(exc)[:1000],
            message=msg,
            finished_at=now_ts,
            updated_at=now_ts,
            current_shop_id="",
        )
        raise
    finally:
        if cache.get(PROFIT_LOCK_KEY) == token:
            cache.delete(PROFIT_LOCK_KEY)
            logger.info("[profit] 已释放毛利锁 portal job #%s", job_id)


def _mexico_today():
    from datetime import datetime
    from zoneinfo import ZoneInfo

    return datetime.now(ZoneInfo("America/Mexico_City")).date()


def _list_tiktok_shop_ids() -> list[str]:
    from oversell_app.models import Shop

    return list(
        Shop.objects.filter(enabled=True, platform="tiktok")
        .order_by("shop_id")
        .values_list("shop_id", flat=True)
    )


def _shops_needing_yesterday_profit(shop_ids: list[str], yesterday: str) -> list[str]:
    """昨日有订单但无毛利行的店铺。"""
    from oversell_app.models import OrderLine, ProfitOrder

    cancelled = ("CANCELLED", "已取消")
    need: list[str] = []
    for sid in shop_ids:
        has_profit = ProfitOrder.objects.filter(
            shop_id=sid, create_date=yesterday
        ).exists()
        if has_profit:
            continue
        has_orders = (
            OrderLine.objects.filter(shop_id=sid, create_date=yesterday)
            .exclude(status__in=cancelled)
            .exists()
        )
        if has_orders:
            need.append(sid)
    return need


def _backfill_yesterday_if_needed(
    shop_ids: list[str],
    *,
    use_open_api: bool,
) -> dict[str, Any]:
    """若昨日缺毛利且有订单，仅补算昨日（realtime）。"""
    from datetime import timedelta

    from profit.sync import recompute_many_shops

    today = _mexico_today()
    yesterday = (today - timedelta(days=1)).isoformat()
    need = _shops_needing_yesterday_profit(shop_ids, yesterday)
    if not need:
        return {"skipped": True, "reason": "yesterday_ok", "date": yesterday}

    logger.info("[profit] 补算昨日空缺 shops=%s date=%s", need, yesterday)
    result = recompute_many_shops(
        need,
        yesterday,
        yesterday,
        fetch_alliance=True,
        use_open_api=use_open_api,
        verbose=True,
        force_full_outbound=False,
        trigger="realtime",
    )
    return {
        "skipped": False,
        "date": yesterday,
        "shop_count": len(need),
        "written": result.get("written"),
        "profit_sum": result.get("profit_sum"),
    }


def _run_profit_recompute(
    *,
    lookback_days: int,
    use_open_api: bool,
    lock_token: str,
    source_label: str,
    backfill_yesterday: bool = False,
) -> dict[str, Any]:
    from datetime import timedelta

    from profit.sync import recompute_many_shops

    acquired = cache.add(PROFIT_LOCK_KEY, lock_token, timeout=PROFIT_LOCK_TTL_SECONDS)
    if not acquired:
        logger.warning("[profit] 跳过 %s（另有毛利任务进行中）", source_label)
        return {"ok": True, "skipped": True, "reason": "previous_run_in_progress"}

    days = max(1, int(lookback_days or 1))
    end_d = _mexico_today()
    start_d = end_d - timedelta(days=days - 1)
    start_date = start_d.isoformat()
    end_date = end_d.isoformat()

    shop_ids = _list_tiktok_shop_ids()
    if not shop_ids:
        if cache.get(PROFIT_LOCK_KEY) == lock_token:
            cache.delete(PROFIT_LOCK_KEY)
        return {"ok": True, "skipped": True, "reason": "no_shops"}

    try:
        logger.info(
            "[profit] %s shops=%s %s~%s use_open_api=%s",
            source_label,
            shop_ids,
            start_date,
            end_date,
            use_open_api,
        )
        result = recompute_many_shops(
            shop_ids,
            start_date,
            end_date,
            fetch_alliance=True,
            use_open_api=use_open_api,
            verbose=True,
            force_full_outbound=False,
            trigger="realtime",
        )
        backfill: dict[str, Any] = {"skipped": True, "reason": "disabled"}
        if backfill_yesterday:
            backfill = _backfill_yesterday_if_needed(shop_ids, use_open_api=False)
        logger.info(
            "[profit] %s 完成 written=%s profit_sum=%s backfill=%s",
            source_label,
            result.get("written"),
            result.get("profit_sum"),
            backfill,
        )
        return {
            "ok": bool(result.get("ok", True)),
            "skipped": False,
            "start_date": start_date,
            "end_date": end_date,
            "shop_count": len(shop_ids),
            "use_open_api": use_open_api,
            "written": result.get("written"),
            "profit_sum": result.get("profit_sum"),
            "sales_sum": result.get("sales_sum"),
            "failed_count": result.get("failed_count"),
            "yesterday_backfill": backfill,
        }
    except Exception:
        logger.exception("[profit] %s 失败", source_label)
        raise
    finally:
        if cache.get(PROFIT_LOCK_KEY) == lock_token:
            cache.delete(PROFIT_LOCK_KEY)


@shared_task(
    name="profit.run_after_oversell",
    bind=True,
    ignore_result=False,
    soft_time_limit=50 * 60,
    time_limit=60 * 60,
)
def profit_run_after_oversell(self) -> dict[str, Any]:
    """防超卖完成后（延迟投递）：增量重算今日毛利，走 profit 队列，不占用 loop worker。"""
    parent = str(self.request.id or "scheduled")
    return run_profit_after_oversell(parent)


def run_profit_after_oversell(parent_token: str) -> dict[str, Any]:
    """增量重算墨西哥今日毛利（缺口店分批；OrderLine 为准，不拉 TikTok 订单 API）。"""
    from profit.sync import recompute_after_oversell

    lock_token = f"{parent_token}:after_oversell"
    ttl = AFTER_OVERSELL_LOCK_TTL_SECONDS
    acquired = cache.add(PROFIT_LOCK_KEY, lock_token, timeout=ttl)
    if not acquired:
        holder = cache.get(PROFIT_LOCK_KEY)
        logger.warning(
            "[profit] 跳过防超卖后置毛利（另有毛利任务进行中 holder=%s）",
            holder,
        )
        return {
            "ok": True,
            "skipped": True,
            "reason": "previous_run_in_progress",
            "holder": holder,
        }

    def _on_progress(_event: dict[str, Any]) -> None:
        _profit_lock_heartbeat(lock_token, ttl=ttl)

    try:
        result = recompute_after_oversell(
            verbose=True,
            progress_callback=_on_progress,
        )
        logger.info(
            "[profit] 防超卖后置毛利 完成 skipped=%s written=%s "
            "batch=%s pending=%s need=%s",
            result.get("skipped"),
            result.get("written"),
            len(result.get("batch_shops") or []),
            result.get("pending_shops"),
            result.get("need_shops"),
        )
        return result
    except Exception:
        logger.exception("[profit] 防超卖后置毛利失败")
        raise
    finally:
        if cache.get(PROFIT_LOCK_KEY) == lock_token:
            cache.delete(PROFIT_LOCK_KEY)


def _fill_missing_days_in_window(
    shop_ids: list[str],
    *,
    lookback_days: int = 7,
    use_open_api: bool = False,
) -> dict[str, Any]:
    """近 N 天（不含今日）按日补空缺毛利，供近7日趋势一日一更。"""
    from datetime import timedelta

    from profit.sync import recompute_many_shops

    today = _mexico_today()
    days = max(1, int(lookback_days or 7))
    filled: list[dict[str, Any]] = []
    # 昨日往前共 days-1 天（今日由防超卖同频更新）
    for i in range(1, days):
        day = (today - timedelta(days=i)).isoformat()
        need = _shops_needing_yesterday_profit(shop_ids, day)
        if not need:
            continue
        logger.info("[profit] 日趋势补算 date=%s shops=%s", day, need)
        result = recompute_many_shops(
            need,
            day,
            day,
            fetch_alliance=True,
            use_open_api=use_open_api,
            verbose=True,
            force_full_outbound=False,
            trigger="realtime",
        )
        filled.append(
            {
                "date": day,
                "shop_count": len(need),
                "written": result.get("written"),
                "profit_sum": result.get("profit_sum"),
            }
        )
    return {
        "ok": True,
        "filled_days": len(filled),
        "items": filled,
        "mexico_today": today.isoformat(),
    }


def _daily_trend_job(*, lookback_days: int = 7, token: str = "manual") -> dict[str, Any]:
    """近 N 日趋势补缺（不含今日）。同一墨西哥日只真正执行一次。"""
    mexico_day = _mexico_today().isoformat()
    day_guard = f"profit:daily_trend:done:{mexico_day}"
    # 日级去重：避免 Beat 误触发 / 多 beat 进程重复入队
    if not cache.add(day_guard, token, timeout=36 * 3600):
        logger.info("[profit] 日趋势今日已跑过，跳过 mexico_today=%s", mexico_day)
        return {
            "ok": True,
            "skipped": True,
            "reason": "already_ran_today",
            "mexico_today": mexico_day,
            "task_id": token,
        }

    acquired = cache.add(PROFIT_LOCK_KEY, token, timeout=PROFIT_LOCK_TTL_SECONDS)
    if not acquired:
        # 放行日级 guard，允许稍后重试
        cache.delete(day_guard)
        logger.warning("[profit] 跳过日趋势补算（另有毛利任务进行中）")
        return {"ok": True, "skipped": True, "reason": "previous_run_in_progress"}

    shop_ids = _list_tiktok_shop_ids()
    try:
        if not shop_ids:
            return {
                "ok": True,
                "skipped": True,
                "reason": "no_shops",
                "task_id": token,
                "mexico_today": mexico_day,
            }
        result = _fill_missing_days_in_window(
            shop_ids, lookback_days=lookback_days, use_open_api=False
        )
        result["task_id"] = token
        result["skipped"] = False
        return result
    except Exception:
        cache.delete(day_guard)
        logger.exception("[profit] 日趋势补算失败")
        raise
    finally:
        if cache.get(PROFIT_LOCK_KEY) == token:
            cache.delete(PROFIT_LOCK_KEY)


@shared_task(
    name="profit.run_recent",
    bind=True,
    ignore_result=False,
    soft_time_limit=55 * 60,
    time_limit=60 * 60,
)
def profit_run_recent(self, lookback_days: int = 7) -> dict:
    """兼容旧 Beat 名：日更近 N 日趋势补缺（不含今日高频）。"""
    token = self.request.id or "manual"
    return _daily_trend_job(lookback_days=lookback_days, token=token)


@shared_task(
    name="profit.run_daily_trend",
    bind=True,
    ignore_result=False,
    soft_time_limit=55 * 60,
    time_limit=60 * 60,
)
def profit_run_daily_trend(self, lookback_days: int = 7) -> dict:
    """近 7 日销售趋势：每天跑一次，补历史空缺日（今日仍由防超卖后置更新）。"""
    token = self.request.id or "manual"
    return _daily_trend_job(lookback_days=lookback_days, token=token)


@shared_task(
    name="profit.refresh_exchange_rate",
    ignore_result=False,
    soft_time_limit=60,
    time_limit=90,
)
def profit_refresh_exchange_rate() -> dict:
    """每日自动刷新 MXN→CNY 汇率写入公式配置。"""
    from profit.exchange_rate import ExchangeRateError, refresh_exchange_rate

    try:
        result = refresh_exchange_rate(updated_by="daily_beat")
        logger.info(
            "[profit] 汇率已更新 %.6f (prev=%.6f source=%s)",
            float(result.get("exchange_rate") or 0),
            float(result.get("previous_rate") or 0),
            result.get("source"),
        )
        return {"ok": True, **result}
    except ExchangeRateError as exc:
        logger.error("[profit] 汇率更新失败: %s", exc)
        return {"ok": False, "error": str(exc)}


@shared_task(
    name="oversell.run_once",
    bind=True,
    ignore_result=False,
    soft_time_limit=55 * 60,
    time_limit=65 * 60,
)
def oversell_run_once(self) -> dict:
    """
    Beat 周期：防超卖一轮 → 后置增量毛利（复用本轮入库的 OrderLine）。
    """
    token = self.request.id or "manual"
    acquired = cache.add(LOCK_KEY, token, timeout=LOCK_TTL_SECONDS)
    if not acquired:
        holder = cache.get(LOCK_KEY)
        logger.warning(
            "[oversell] 上一轮仍在执行，跳过本次 Beat 触发（holder=%s）",
            holder,
        )
        return {
            "ok": True,
            "skipped": True,
            "reason": "previous_run_in_progress",
            "holder": holder,
        }

    profit_result: dict[str, Any] = {"skipped": True, "reason": "not_scheduled"}
    try:
        from oversell.runner import run_once

        logger.info("[oversell] Celery 开始一轮 task_id=%s", token)
        run_once(verbose=True, skip_profit=True)
        logger.info("[oversell] Celery 本轮超卖完成 task_id=%s", token)
    except Exception:
        logger.exception("[oversell] Celery 本轮失败 task_id=%s", token)
        raise
    finally:
        # 超卖结束后立刻放锁，避免后置毛利（可跑很久）一直挡住下一轮 Beat
        if cache.get(LOCK_KEY) == token:
            cache.delete(LOCK_KEY)
            logger.info("[oversell] 已释放超卖锁 task_id=%s", token)

    try:
        from multi_platform_project.celery_queues import QUEUE_PROFIT
        from oversell import config as oversell_cfg

        delay = max(0, int(getattr(oversell_cfg, "PROFIT_AFTER_OVERSELL_DELAY_SEC", 120) or 0))
        async_res = profit_run_after_oversell.apply_async(
            countdown=delay,
            queue=QUEUE_PROFIT,
        )
        profit_result = {
            "scheduled": True,
            "delay_sec": delay,
            "queue": QUEUE_PROFIT,
            "celery_task_id": str(async_res.id or ""),
        }
        logger.info(
            "[oversell] 已投递后置毛利 delay=%ss queue=%s task_id=%s parent=%s",
            delay,
            QUEUE_PROFIT,
            async_res.id,
            token,
        )
    except Exception:
        logger.exception("[oversell] 投递后置毛利失败 task_id=%s", token)
        profit_result = {"scheduled": False, "error": "enqueue_failed"}

    return {
        "ok": True,
        "skipped": False,
        "task_id": token,
        "profit": profit_result,
    }


@shared_task(
    name="oversell.selling_price_sync",
    bind=True,
    ignore_result=False,
    soft_time_limit=20 * 60,
    time_limit=25 * 60,
)
def selling_price_sync_task(self, which: str = "all") -> dict:
    """同步飞书限价表 / 物流表（可被 Beat 或门户触发）。"""
    from oversell.selling_price.sync import (
        sync_all,
        sync_logistics_from_feishu,
        sync_price_from_feishu,
    )

    which_n = str(which or "all").strip().lower()
    logger.info("[selling_price] sync start which=%s task_id=%s", which_n, self.request.id)
    try:
        if which_n == "price":
            out = {"ok": False, "price": sync_price_from_feishu(updated_by="celery")}
            out["ok"] = bool(out["price"].get("ok"))
        elif which_n == "logistics":
            out = {"ok": False, "logistics": sync_logistics_from_feishu()}
            out["ok"] = bool(out["logistics"].get("ok"))
        else:
            out = sync_all(updated_by="celery")
        logger.info("[selling_price] sync done ok=%s", out.get("ok"))
        return out
    except Exception:
        logger.exception("[selling_price] sync failed")
        raise


CATALOG_LOCK_KEY = "oversell:product_catalog:lock"
CATALOG_LOCK_TTL_SECONDS = 90 * 60


def _run_product_catalog(mode: str, token: str) -> dict[str, Any]:
    acquired = cache.add(CATALOG_LOCK_KEY, token, timeout=CATALOG_LOCK_TTL_SECONDS)
    if not acquired:
        holder = cache.get(CATALOG_LOCK_KEY)
        logger.warning("[catalog] 上一轮仍在执行，跳过 mode=%s holder=%s", mode, holder)
        return {
            "ok": True,
            "skipped": True,
            "reason": "previous_run_in_progress",
            "holder": holder,
            "mode": mode,
        }
    try:
        from oversell.product_catalog import sync_all_shops

        logger.info("[catalog] 开始 mode=%s task_id=%s", mode, token)
        result = sync_all_shops(mode=mode, verbose=True)
        logger.info(
            "[catalog] 完成 mode=%s ok=%s skus=%s task_id=%s",
            mode,
            result.get("ok"),
            result.get("skus"),
            token,
        )
        return {"ok": bool(result.get("ok")), "skipped": False, "task_id": token, **result}
    except Exception:
        logger.exception("[catalog] 失败 mode=%s task_id=%s", mode, token)
        raise
    finally:
        if cache.get(CATALOG_LOCK_KEY) == token:
            cache.delete(CATALOG_LOCK_KEY)


@shared_task(
    name="oversell.sync_product_catalog_full",
    bind=True,
    ignore_result=False,
    soft_time_limit=80 * 60,
    time_limit=90 * 60,
)
def sync_product_catalog_full(self) -> dict:
    """日更：TikTok Product 全量拉品 → 挂本地 SKU。"""
    token = self.request.id or "manual-full"
    return _run_product_catalog("full", token)


@shared_task(
    name="oversell.sync_product_catalog_incremental",
    bind=True,
    ignore_result=False,
    soft_time_limit=50 * 60,
    time_limit=55 * 60,
)
def sync_product_catalog_incremental(self) -> dict:
    """按 watermark 增量拉品。"""
    token = self.request.id or "manual-incr"
    return _run_product_catalog("incremental", token)


SKU_ALIAS_SYNC_LOCK_KEY = "oversell:sku_alias_sync:lock"


@shared_task(
    name="oversell.sync_sku_alias_feishu",
    bind=True,
    ignore_result=False,
    soft_time_limit=10 * 60,
    time_limit=15 * 60,
)
def sync_sku_alias_feishu(self) -> dict:
    """每日：飞书表覆盖多产品映射，并写变更记录。"""
    token = self.request.id or "manual-alias"
    if not cache.add(SKU_ALIAS_SYNC_LOCK_KEY, token, timeout=15 * 60):
        return {"ok": True, "skipped": True, "reason": "previous_run_in_progress"}
    try:
        from oversell.sku_alias_sync import sync_alias_from_feishu

        res = sync_alias_from_feishu(updated_by="feishu-sync")
        logger.info("[sku_alias_sync] %s", res)
        return res
    finally:
        if cache.get(SKU_ALIAS_SYNC_LOCK_KEY) == token:
            cache.delete(SKU_ALIAS_SYNC_LOCK_KEY)


WAREHOUSE_PRODUCT_LOCK_KEY = "oversell:warehouse_product_sync:lock"


@shared_task(
    name="oversell.sync_warehouse_products",
    bind=True,
    ignore_result=False,
    soft_time_limit=20 * 60,
    time_limit=25 * 60,
)
def sync_warehouse_products(self) -> dict:
    """蓝舸/芯宏/领星 SKU 主数据 → 产品管理（本地 SKU 白名单），新上架 SKU 自动入库。"""
    token = self.request.id or "manual-wh-products"
    if not cache.add(WAREHOUSE_PRODUCT_LOCK_KEY, token, timeout=30 * 60):
        return {"ok": True, "skipped": True, "reason": "previous_run_in_progress"}
    try:
        from profit.product_catalog import sync_all_warehouses

        stats = sync_all_warehouses(updated_by="beat", verbose=False)
        try:
            from profit.cost_catalog import invalidate_cost_cache

            invalidate_cost_cache()
        except Exception:
            pass
        logger.info(
            "[warehouse_products] 新增=%s 更新=%s 失败仓=%s",
            stats.get("created"),
            stats.get("updated"),
            list((stats.get("errors") or {}).keys()),
        )
        return {"ok": not stats.get("errors"), "skipped": False, **stats}
    finally:
        if cache.get(WAREHOUSE_PRODUCT_LOCK_KEY) == token:
            cache.delete(WAREHOUSE_PRODUCT_LOCK_KEY)


# ---------------------------------------------------------------------------
# 蓝舸库存同步（与防超卖主轮询解耦）
# ---------------------------------------------------------------------------

STOCK_SYNC_LOCK_KEY = "oversell:stock_sync:lock"
STOCK_SYNC_LOCK_TTL_SECONDS = 90 * 60
STOCK_JOB_STALE_MINUTES = 45


def mark_stale_stock_sync_jobs(*, minutes: int | None = None) -> int:
    """将长时间无更新的 queued/running 库存任务标为失败。"""
    from datetime import timedelta

    from django.utils import timezone
    from oversell_app.models import StockSyncJob

    mins = int(minutes if minutes is not None else STOCK_JOB_STALE_MINUTES)
    cutoff = timezone.now() - timedelta(minutes=max(10, mins))
    qs = StockSyncJob.objects.filter(
        status__in=StockSyncJob.ACTIVE_STATUSES,
        updated_at__lt=cutoff,
    )
    n = 0
    now = timezone.now()
    for job in qs.iterator():
        job.status = StockSyncJob.ST_FAILED
        job.error = (
            job.error
            or f"任务超时无进度（>{mins} 分钟），已自动标记失败；可重新发起同步"
        )
        job.message = "已超时失败"
        job.finished_at = now
        job.updated_at = now
        job.save(
            update_fields=[
                "status",
                "error",
                "message",
                "finished_at",
                "updated_at",
            ]
        )
        n += 1
    return n


def _stock_phase_pct(
    phase: str,
    *,
    done: int,
    total: int,
    skip_replenish: bool,
) -> float:
    """按阶段映射整体进度百分比。"""
    ratio = 0.0
    if total > 0:
        ratio = max(0.0, min(1.0, float(done) / float(total)))
    if skip_replenish:
        ranges = {
            "queued": (0.0, 0.0),
            "fetch": (0.0, 50.0),
            "fetch_lingxing": (0.0, 50.0),
            "fetch_xinhong": (0.0, 50.0),
            "replenish": (50.0, 50.0),
            "write": (50.0, 70.0),
            "write_lingxing": (50.0, 70.0),
            "write_xinhong": (50.0, 70.0),
            "metrics": (70.0, 100.0),
            "done": (100.0, 100.0),
        }
    else:
        ranges = {
            "queued": (0.0, 0.0),
            "fetch": (0.0, 35.0),
            "fetch_lingxing": (0.0, 50.0),
            "fetch_xinhong": (0.0, 50.0),
            "replenish": (35.0, 80.0),
            "write": (80.0, 88.0),
            "write_lingxing": (80.0, 88.0),
            "write_xinhong": (80.0, 88.0),
            "metrics": (88.0, 100.0),
            "done": (100.0, 100.0),
        }
    lo, hi = ranges.get(phase, (0.0, 100.0))
    return round(lo + (hi - lo) * ratio, 1)


def enqueue_stock_sync_job(
    *,
    force: bool = True,
    skip_replenish: bool = True,
    recompute: bool = True,
    trigger: str = "portal",
    stock_source: str = "langex",
    created_by: str = "",
    created_by_user_id: int | None = None,
    only_if_needed: bool = False,
) -> dict[str, Any]:
    """
    创建 StockSyncJob 并投递 Celery。
    stock_source: langex | lingxing | xinhong
    only_if_needed=True 时：未到对账周期则跳过（供防超卖轮询调用）。
    """
    from django.utils import timezone
    from oversell.stock import (
        lingxing_stock_baseline_needs_sync,
        stock_baseline_needs_sync,
        xinhong_stock_baseline_needs_sync,
    )
    from oversell_app.models import StockSyncJob

    mark_stale_stock_sync_jobs()
    src = str(stock_source or "langex").strip().lower()
    if src not in ("langex", "lingxing", "xinhong", "replenish"):
        src = "langex"

    if only_if_needed:
        if src == "langex":
            due = stock_baseline_needs_sync(force=force)
        elif src == "lingxing":
            due = lingxing_stock_baseline_needs_sync(force=force)
        else:
            due = xinhong_stock_baseline_needs_sync(force=force)
        if not due:
            return {
                "ok": True,
                "enqueued": False,
                "skipped": True,
                "reason": "not_due",
                "job": None,
            }

    active = (
        StockSyncJob.objects.filter(status__in=StockSyncJob.ACTIVE_STATUSES)
        .order_by("-id")
        .first()
    )
    if active is not None:
        return {
            "ok": True,
            "enqueued": False,
            "skipped": True,
            "reason": "already_running",
            "job": active,
        }

    if cache.get(STOCK_SYNC_LOCK_KEY):
        return {
            "ok": True,
            "enqueued": False,
            "skipped": True,
            "reason": "lock_busy",
            "job": None,
        }

    job = StockSyncJob.objects.create(
        status=StockSyncJob.ST_QUEUED,
        phase=StockSyncJob.PHASE_QUEUED,
        progress_pct=0.0,
        force=bool(force),
        skip_replenish=bool(skip_replenish),
        recompute=bool(recompute),
        stock_source=src,
        trigger=str(trigger or "portal")[:32],
        message="已排队，等待 Worker 执行",
        created_by=str(created_by or "")[:64],
        created_by_user_id=created_by_user_id,
        updated_at=timezone.now(),
    )
    async_result = oversell_run_stock_sync_job.delay(job.id)
    job.celery_task_id = str(async_result.id or "")
    job.updated_at = timezone.now()
    job.save(update_fields=["celery_task_id", "updated_at"])
    return {
        "ok": True,
        "enqueued": True,
        "skipped": False,
        "reason": "",
        "job": job,
    }


def enqueue_pending_replenish_job(
    *,
    trigger: str = "portal",
    created_by: str = "",
    created_by_user_id: int | None = None,
    local_skus: list[str] | None = None,
    execute_filter: str | None = None,
    scope_q: str | None = None,
) -> dict[str, Any]:
    """创建待补货推送任务（StockSyncJob stock_source=replenish）。"""
    from django.utils import timezone
    from oversell.replenish import count_pending_replenish, list_pending_replenish_executable_skus

    from oversell_app.models import StockSyncJob

    mark_stale_stock_sync_jobs()
    sku_keys = [str(s).strip() for s in (local_skus or []) if str(s).strip()]
    if not sku_keys and execute_filter:
        sku_keys = list_pending_replenish_executable_skus(
            q=str(scope_q or ""),
            execute_filter=str(execute_filter or "not_executed"),
        )
    pending_n = len(sku_keys) if sku_keys else count_pending_replenish()
    if pending_n <= 0:
        return {
            "ok": True,
            "enqueued": False,
            "skipped": True,
            "reason": "no_pending",
            "job": None,
        }

    active = (
        StockSyncJob.objects.filter(status__in=StockSyncJob.ACTIVE_STATUSES)
        .order_by("-id")
        .first()
    )
    if active is not None:
        return {
            "ok": True,
            "enqueued": False,
            "skipped": True,
            "reason": "already_running",
            "job": active,
        }

    if cache.get(STOCK_SYNC_LOCK_KEY):
        return {
            "ok": True,
            "enqueued": False,
            "skipped": True,
            "reason": "lock_busy",
            "job": None,
        }

    result_payload: dict[str, Any] = {}
    if sku_keys:
        result_payload["local_skus"] = sku_keys
    if execute_filter:
        result_payload["execute_filter"] = str(execute_filter)
    if scope_q:
        result_payload["scope_q"] = str(scope_q)

    job = StockSyncJob.objects.create(
        status=StockSyncJob.ST_QUEUED,
        phase=StockSyncJob.PHASE_QUEUED,
        progress_pct=0.0,
        force=False,
        skip_replenish=True,
        recompute=False,
        stock_source="replenish",
        trigger=str(trigger or "portal")[:32],
        message=f"待补货推送排队（{pending_n} 个 SKU）",
        result=result_payload,
        created_by=str(created_by or "")[:64],
        created_by_user_id=created_by_user_id,
        updated_at=timezone.now(),
    )
    async_result = oversell_run_stock_sync_job.delay(job.id)
    job.celery_task_id = str(async_result.id or "")
    job.updated_at = timezone.now()
    job.save(update_fields=["celery_task_id", "updated_at"])
    return {
        "ok": True,
        "enqueued": True,
        "skipped": False,
        "reason": "",
        "job": job,
    }


@shared_task(
    name="oversell.run_stock_sync_job",
    bind=True,
    ignore_result=False,
    soft_time_limit=80 * 60,
    time_limit=90 * 60,
)
def oversell_run_stock_sync_job(self, job_id: int) -> dict[str, Any]:
    """异步蓝舸同步：独立锁，按阶段更新 StockSyncJob 进度。"""
    from django.utils import timezone
    from oversell.compute import recompute_all_metrics
    from oversell.stock import sync_langex_stock_baseline, sync_lingxing_stock_baseline, sync_xinhong_stock_baseline
    from oversell_app.models import SkuMetrics, StockSnapshot, StockSyncJob

    mark_stale_stock_sync_jobs()
    try:
        job = StockSyncJob.objects.get(pk=int(job_id))
    except StockSyncJob.DoesNotExist:
        logger.error("[stock-sync] job #%s 不存在", job_id)
        return {"ok": False, "error": "job not found"}

    if job.status in (
        StockSyncJob.ST_SUCCEEDED,
        StockSyncJob.ST_FAILED,
        StockSyncJob.ST_CANCELLED,
    ):
        return {
            "ok": True,
            "skipped": True,
            "reason": "already_finished",
            "job_id": job.id,
        }

    token = f"stock:{job.id}:{self.request.id or 'manual'}"
    acquired = cache.add(
        STOCK_SYNC_LOCK_KEY, token, timeout=STOCK_SYNC_LOCK_TTL_SECONDS
    )
    if not acquired:
        holder = cache.get(STOCK_SYNC_LOCK_KEY)
        now = timezone.now()
        job.status = StockSyncJob.ST_FAILED
        job.error = f"另有库存同步进行中（holder={holder}），请稍后再试"
        job.message = "未能获取同步锁"
        job.finished_at = now
        job.updated_at = now
        job.celery_task_id = str(self.request.id or "")
        job.save(
            update_fields=[
                "status",
                "error",
                "message",
                "finished_at",
                "updated_at",
                "celery_task_id",
            ]
        )
        return {"ok": False, "skipped": True, "reason": "lock_busy", "job_id": job.id}

    skip_replenish = bool(job.skip_replenish)
    stock_source = str(getattr(job, "stock_source", None) or "langex").lower()
    is_lingxing = stock_source == "lingxing"
    is_xinhong = stock_source == "xinhong"
    is_replenish = stock_source == "replenish"

    if is_replenish:
        import socket

        try:
            from langex_open_api import resolve_langex_secret_file

            sp = resolve_langex_secret_file()
            logger.info(
                "[stock-sync] replenish job #%s host=%s celery=%s langex_secret=%s exists=%s",
                job.id,
                socket.gethostname(),
                str(getattr(self.request, "hostname", "") or ""),
                sp,
                sp.exists(),
            )
        except Exception as exc:
            logger.warning("[stock-sync] replenish langex path probe failed: %s", exc)

    now = timezone.now()
    job.status = StockSyncJob.ST_RUNNING
    job.started_at = job.started_at or now
    job.updated_at = now
    if is_replenish:
        start_msg = "开始执行待补货推送"
    elif is_lingxing:
        start_msg = "开始同步领星库存（刘林/刘林二号仓/孙总/美妆2号仓）"
    elif is_xinhong:
        start_msg = "开始同步芯宏库存（美妆3号仓）"
    else:
        start_msg = "开始同步蓝舸库存"
    job.message = start_msg
    job.phase = StockSyncJob.PHASE_FETCH
    job.progress_pct = 0.0
    job.celery_task_id = str(self.request.id or "")
    job.save(
        update_fields=[
            "status",
            "started_at",
            "updated_at",
            "message",
            "phase",
            "progress_pct",
            "celery_task_id",
        ]
    )

    def _should_cancel() -> bool:
        return bool(
            StockSyncJob.objects.filter(pk=job.id, cancel_requested=True).exists()
        )

    def _heartbeat() -> None:
        if cache.get(STOCK_SYNC_LOCK_KEY) == token:
            cache.set(
                STOCK_SYNC_LOCK_KEY,
                token,
                timeout=STOCK_SYNC_LOCK_TTL_SECONDS,
            )

    def _on_progress(event: dict[str, Any]) -> None:
        _heartbeat()
        fresh = StockSyncJob.objects.filter(pk=job.id).first()
        if fresh is None:
            return
        phase = str(event.get("phase") or fresh.phase or "fetch")
        done = int(event.get("done") or 0)
        total = int(event.get("total") or 0)
        msg = str(event.get("message") or "")[:512]
        pct = _stock_phase_pct(
            phase, done=done, total=total or 1, skip_replenish=skip_replenish
        )
        fresh.phase = phase[:16]
        fresh.done_units = max(0, done)
        fresh.total_units = max(0, total)
        fresh.progress_pct = pct
        # 已点取消：保留「取消中」语义，避免进度回调盖掉取消文案
        if fresh.cancel_requested:
            base = "取消请求已提交，等待当前步骤结束…"
            fresh.message = (f"{base} {msg}" if msg else base)[:512]
        elif msg:
            fresh.message = msg
        fresh.updated_at = timezone.now()
        fresh.save(
            update_fields=[
                "phase",
                "done_units",
                "total_units",
                "progress_pct",
                "message",
                "updated_at",
            ]
        )

    try:
        logger.info(
            "[stock-sync] job #%s start source=%s force=%s skip_replenish=%s trigger=%s",
            job.id,
            stock_source,
            job.force,
            job.skip_replenish,
            job.trigger,
        )
        empty_sync = {
            "upserted": 0,
            "pruned": 0,
            "skipped": 0,
            "changed_skus": [],
            "replenish_increases": 0,
            "replenish_skus": 0,
            "replenish_links": 0,
            "cancelled": False,
        }
        if is_replenish:
            from oversell.replenish import apply_pending_replenish, count_pending_replenish

            local_skus = list((job.result or {}).get("local_skus") or [])
            n_before = count_pending_replenish()

            def _on_replenish(ev: dict[str, Any]) -> None:
                _on_progress(
                    {
                        "phase": "replenish",
                        "done": int(ev.get("done") or 0),
                        "total": int(ev.get("total") or 1),
                        "message": str(ev.get("message") or "补货推送中…"),
                    }
                )

            _on_progress(
                {
                    "phase": "replenish",
                    "message": f"待补货 {n_before} 个 SKU，先拉蓝舸实时库存…",
                    "done": 0,
                    "total": max(1, n_before),
                }
            )
            from oversell import config as oversell_cfg
            from oversell.rule_settings import ensure_runtime_config

            ensure_runtime_config()
            logger.info(
                "[stock-sync] replenish job #%s DRY_RUN=%s (portal rule config)",
                job.id,
                bool(getattr(oversell_cfg, "DRY_RUN", True)),
            )
            effective_dry = bool(getattr(oversell_cfg, "DRY_RUN", True))
            replenish_info = apply_pending_replenish(
                local_skus=local_skus or None,
                dry_run=effective_dry,
                verbose=True,
                progress_callback=_on_replenish,
                should_cancel=_should_cancel,
                refresh_live_langex=True,
                job_id=int(job.id),
            )
            job.result = {
                **(dict(job.result or {})),
                "dry_run_effective": effective_dry,
            }
            job.updated_at = timezone.now()
            job.save(update_fields=["result", "updated_at"])
            if replenish_info.get("cancelled") or _should_cancel():
                now_ts = timezone.now()
                fresh = StockSyncJob.objects.get(pk=job.id)
                fresh.status = StockSyncJob.ST_CANCELLED
                fresh.phase = StockSyncJob.PHASE_DONE
                fresh.message = "已取消"
                fresh.finished_at = now_ts
                fresh.updated_at = now_ts
                fresh.result = {"cancelled": True, "stock_source": "replenish"}
                fresh.save(
                    update_fields=[
                        "status",
                        "phase",
                        "message",
                        "finished_at",
                        "updated_at",
                        "result",
                    ]
                )
                return {"ok": False, "cancelled": True, "job_id": job.id}
            sync_info = dict(empty_sync)
            lingxing_info = dict(empty_sync)
            xinhong_info = dict(empty_sync)
            live_err = str(replenish_info.get("live_fetch_error") or "").strip()
            if replenish_info.get("ok") is False and live_err:
                now_ts = timezone.now()
                fresh = StockSyncJob.objects.get(pk=job.id)
                fresh.status = StockSyncJob.ST_FAILED
                fresh.phase = StockSyncJob.PHASE_DONE
                fresh.progress_pct = float(fresh.progress_pct or 0)
                fresh.message = "拉取蓝舸实时库存失败，未推送"
                fresh.error = live_err[:512]
                fresh.result = {
                    "stock_source": "replenish",
                    "live_fetch_error": live_err,
                    "skipped_precheck": list(
                        replenish_info.get("skipped_precheck") or []
                    )[:50],
                }
                fresh.finished_at = now_ts
                fresh.updated_at = now_ts
                fresh.save(
                    update_fields=[
                        "status",
                        "phase",
                        "progress_pct",
                        "message",
                        "error",
                        "result",
                        "finished_at",
                        "updated_at",
                    ]
                )
                try:
                    from oversell.feishu_notify import notify_manual_inventory_action

                    notify_manual_inventory_action(
                        action="replenish",
                        ok=False,
                        created_by=str(job.created_by or ""),
                        result=replenish_info,
                        job_id=job.id,
                    )
                except Exception as exc:
                    logger.warning("[stock-sync] 补货飞书通知失败: %s", exc)
                return {"ok": False, "job_id": job.id, "error": live_err}
            from oversell.feishu_notify import (
                count_replenish_live_success_links,
                notify_manual_inventory_action,
            )

            repl_dry = bool(replenish_info.get("dry_run"))
            live_ok_links = count_replenish_live_success_links(
                replenish_info, dry_run=repl_dry
            )
            had_push = bool(replenish_info.get("items")) and int(
                replenish_info.get("sku_count") or 0
            ) > 0
            repl_cancelled = bool(replenish_info.get("cancelled"))
            repl_partial_skus = int(replenish_info.get("partial_skus") or 0)
            repl_failed_skus = int(replenish_info.get("failed_skus") or 0)
            repl_success_skus = int(replenish_info.get("success_skus") or 0)
            if repl_dry:
                repl_ok = (
                    not repl_cancelled
                    and repl_success_skus > 0
                    and repl_partial_skus == 0
                    and repl_failed_skus == 0
                )
            else:
                repl_ok = (
                    not repl_cancelled
                    and repl_partial_skus == 0
                    and repl_failed_skus == 0
                    and live_ok_links > 0
                )
            live_write_failed = (
                not repl_dry and not repl_cancelled and had_push and live_ok_links == 0
            )

            result = {
                "ok": not live_write_failed,
                "stock_source": "replenish",
                "dry_run": repl_dry,
                "replenish_skus": int(replenish_info.get("sku_count") or 0),
                "replenish_links": int(replenish_info.get("link_updates") or 0),
                "replenish_live_ok_links": live_ok_links,
                "replenish_success_skus": repl_success_skus,
                "replenish_partial_skus": repl_partial_skus,
                "replenish_failed_skus": repl_failed_skus,
                "replenish_partial_success": bool(replenish_info.get("partial_success")),
                "pending_cleared": int(replenish_info.get("pending_cleared") or 0),
                "attempts_recorded": int(replenish_info.get("attempts_recorded") or 0),
                "delta_capped": int(replenish_info.get("delta_capped") or 0),
                "live_fetch": bool(replenish_info.get("live_fetch")),
                "live_fetch_error": replenish_info.get("live_fetch_error"),
                "skipped_precheck": list(replenish_info.get("skipped_precheck") or [])[
                    :50
                ],
            }
            if live_write_failed:
                msg = (
                    f"实改失败：已推送 {result['replenish_skus']} 个 SKU，"
                    f"但 TikTok 链接实改成功 0 条（计划 {result['replenish_links']} 条）"
                )
                job_error = (
                    "实改完成但未有任何链接写入 TikTok 成功，请查调整日志与 Excel 明细"
                )
                job_status = StockSyncJob.ST_FAILED
            else:
                msg = (
                    f"待补货推送完成：全成功 {result['replenish_success_skus']}、"
                    f"部分成功 {result['replenish_partial_skus']}、"
                    f"全失败 {result['replenish_failed_skus']} / "
                    f"{result['replenish_skus']} SKU，"
                    f"链接实改成功 {live_ok_links}；"
                    f"清除待补标记 {result['pending_cleared']} 个"
                )
                job_error = ""
                job_status = StockSyncJob.ST_SUCCEEDED
            if result["dry_run"]:
                msg += "（演练 DRY_RUN：未改线上，清单内显示「演练成功」）"
            if result["delta_capped"]:
                msg += f"；delta 重算收窄 {result['delta_capped']} 个"
            if result["live_fetch_error"]:
                msg += f"；实时库存拉取异常：{result['live_fetch_error']}"
            now_ts = timezone.now()
            fresh = StockSyncJob.objects.get(pk=job.id)
            fresh.status = job_status
            fresh.phase = StockSyncJob.PHASE_DONE
            fresh.progress_pct = 100.0
            fresh.message = msg[:512]
            fresh.error = job_error[:512]
            fresh.result = result
            fresh.finished_at = now_ts
            fresh.updated_at = now_ts
            fresh.save(
                update_fields=[
                    "status",
                    "phase",
                    "progress_pct",
                    "message",
                    "error",
                    "result",
                    "finished_at",
                    "updated_at",
                ]
            )
            try:
                notify_manual_inventory_action(
                    action="replenish",
                    ok=repl_ok,
                    dry_run=repl_dry,
                    created_by=str(job.created_by or ""),
                    result=replenish_info,
                    job_id=job.id,
                )
            except Exception as exc:
                logger.warning("[stock-sync] 补货飞书通知失败: %s", exc)
            return {
                "ok": not live_write_failed,
                "job_id": job.id,
                "result": result,
            }
        if is_lingxing:
            sync_info = dict(empty_sync)
            lingxing_info = sync_lingxing_stock_baseline(
                force=bool(job.force),
                prune_missing=True,
                verbose=True,
                progress_callback=_on_progress,
                should_cancel=_should_cancel,
            )
            xinhong_info = dict(empty_sync)
        elif is_xinhong:
            sync_info = dict(empty_sync)
            lingxing_info = dict(empty_sync)
            xinhong_info = sync_xinhong_stock_baseline(
                force=bool(job.force),
                prune_missing=True,
                verbose=True,
                progress_callback=_on_progress,
                should_cancel=_should_cancel,
            )
        else:
            lingxing_info = dict(empty_sync)
            xinhong_info = dict(empty_sync)
            sync_info = sync_langex_stock_baseline(
                force=bool(job.force),
                prune_missing=True,
                skip_replenish=skip_replenish,
                verbose=True,
                progress_callback=_on_progress,
                should_cancel=_should_cancel,
            )

        primary = (
            lingxing_info
            if is_lingxing
            else xinhong_info
            if is_xinhong
            else sync_info
        )
        if primary.get("cancelled") or _should_cancel():
            now_ts = timezone.now()
            fresh = StockSyncJob.objects.get(pk=job.id)
            fresh.status = StockSyncJob.ST_CANCELLED
            fresh.phase = StockSyncJob.PHASE_DONE
            fresh.message = "已取消"
            fresh.progress_pct = float(fresh.progress_pct or 0)
            fresh.finished_at = now_ts
            fresh.updated_at = now_ts
            fresh.result = {
                "cancelled": True,
                "stock_source": stock_source,
                "upserted": int(sync_info.get("upserted") or 0),
                "upserted_lingxing": int(lingxing_info.get("upserted") or 0),
                "upserted_xinhong": int(xinhong_info.get("upserted") or 0),
                "changed": len(list(primary.get("changed_skus") or [])),
            }
            fresh.save(
                update_fields=[
                    "status",
                    "phase",
                    "message",
                    "progress_pct",
                    "finished_at",
                    "updated_at",
                    "result",
                ]
            )
            return {
                "ok": False,
                "cancelled": True,
                "job_id": job.id,
            }

        changed = list(
            dict.fromkeys(
                list(sync_info.get("changed_skus") or [])
                + list(lingxing_info.get("changed_skus") or [])
                + list(xinhong_info.get("changed_skus") or [])
            )
        )
        metrics_rows = 0
        if bool(job.recompute) and changed:
            _on_progress(
                {
                    "phase": "metrics",
                    "done": 0,
                    "total": 1,
                    "message": (
                        f"重算指标（变化 {len(changed)} 个 SKU）…"
                        if changed
                        else "无需重算指标"
                    ),
                }
            )
            if changed:
                rows = recompute_all_metrics(
                    only_skus=changed, force_all=False, verbose=True
                )
                metrics_rows = len(rows or [])
            _on_progress(
                {
                    "phase": "metrics",
                    "done": 1,
                    "total": 1,
                    "message": f"指标重算完成 {metrics_rows} 条",
                }
            )

        from oversell import config as oversell_cfg
        from oversell.db import get_cursor

        result = {
            "ok": True,
            "stock_source": stock_source,
            "upserted": int(sync_info.get("upserted") or 0),
            "upserted_lingxing": int(lingxing_info.get("upserted") or 0),
            "upserted_xinhong": int(xinhong_info.get("upserted") or 0),
            "pruned": int(sync_info.get("pruned") or 0),
            "pruned_lingxing": int(lingxing_info.get("pruned") or 0),
            "pruned_xinhong": int(xinhong_info.get("pruned") or 0),
            "skipped": int(sync_info.get("skipped") or 0),
            "skipped_lingxing": int(lingxing_info.get("skipped") or 0),
            "skipped_xinhong": int(xinhong_info.get("skipped") or 0),
            "changed": len(changed),
            "metrics_rows": metrics_rows,
            "replenish_skipped": skip_replenish,
            "replenish_increases": int(sync_info.get("replenish_increases") or 0),
            "replenish_skus": int(sync_info.get("replenish_skus") or 0),
            "replenish_links": int(sync_info.get("replenish_links") or 0),
            "sku_total": SkuMetrics.objects.count(),
            "stock_sku_total": StockSnapshot.objects.count(),
            "stock_langex_total": StockSnapshot.objects.filter(
                source="langex"
            ).count(),
            "stock_lingxing_total": StockSnapshot.objects.filter(
                source__in=("lingxing", "langex+lingxing")
            ).count(),
            "stock_synced_at": get_cursor(oversell_cfg.STOCK_BASELINE_CURSOR, "")
            or None,
            "stock_lingxing_synced_at": get_cursor(
                oversell_cfg.LINGXING_STOCK_BASELINE_CURSOR, ""
            )
            or None,
            "stock_xinhong_synced_at": get_cursor(
                oversell_cfg.XINHONG_STOCK_BASELINE_CURSOR, ""
            )
            or None,
        }
        n_inc = int(result["replenish_increases"])
        if is_lingxing:
            msg = (
                f"领星三账号同步 {result['upserted_lingxing']} 个 SKU"
                f"（变化 {result['changed']}），"
                f"清理 {result['pruned_lingxing']}；指标重算 {metrics_rows} 条"
            )
        elif is_xinhong:
            msg = (
                f"芯宏同步 {result['upserted_xinhong']} 个 SKU"
                f"（变化 {result['changed']}），"
                f"清理 {result['pruned_xinhong']}；指标重算 {metrics_rows} 条"
            )
        else:
            msg = (
                f"蓝舸同步 {result['upserted']} 个 SKU"
                f"（变化 {result['changed']}），"
                f"清理 {result['pruned']}；指标重算 {metrics_rows} 条；"
                f"待补货队列 {n_inc} 个"
            )

        try:
            from oversell.stock_zero_list import detect_stock_zero_events

            zero_info = detect_stock_zero_events(verbose=False)
            if int(zero_info.get("created") or 0) > 0:
                result["stock_zero_created"] = int(zero_info.get("created") or 0)
        except Exception:
            pass

        now_ts = timezone.now()
        fresh = StockSyncJob.objects.get(pk=job.id)
        fresh.status = StockSyncJob.ST_SUCCEEDED
        fresh.phase = StockSyncJob.PHASE_DONE
        fresh.progress_pct = 100.0
        fresh.message = msg[:512]
        fresh.error = ""
        fresh.result = result
        fresh.finished_at = now_ts
        fresh.updated_at = now_ts
        fresh.save(
            update_fields=[
                "status",
                "phase",
                "progress_pct",
                "message",
                "error",
                "result",
                "finished_at",
                "updated_at",
            ]
        )
        logger.info("[stock-sync] job #%s succeeded upserted=%s", job.id, result["upserted"])
        try:
            from portal_api.tianyan_views import (
                _inventory_kpis,
                invalidate_inventory_kpis_cache,
            )

            invalidate_inventory_kpis_cache()
            _inventory_kpis(force=True)
        except Exception:
            logger.exception("[stock-sync] 预热首页库存 KPI 缓存失败")
        return {"ok": True, "job_id": job.id, **result}
    except Exception as exc:
        logger.exception("[stock-sync] job #%s 失败", job.id)
        now_ts = timezone.now()
        StockSyncJob.objects.filter(pk=job.id).update(
            status=StockSyncJob.ST_FAILED,
            phase=StockSyncJob.PHASE_DONE,
            error=str(exc)[:1024],
            message="同步失败",
            finished_at=now_ts,
            updated_at=now_ts,
        )
        return {"ok": False, "job_id": job.id, "error": str(exc)}
    finally:
        if cache.get(STOCK_SYNC_LOCK_KEY) == token:
            cache.delete(STOCK_SYNC_LOCK_KEY)
            logger.info("[stock-sync] 已释放锁 job #%s", job_id)


ADJUST_JOB_STALE_MINUTES = 45


def mark_stale_inventory_adjust_jobs(*, minutes: int | None = None) -> int:
    from datetime import timedelta

    from django.utils import timezone
    from oversell_app.models import InventoryAdjustJob

    mins = int(minutes if minutes is not None else ADJUST_JOB_STALE_MINUTES)
    cutoff = timezone.now() - timedelta(minutes=max(5, mins))
    qs = InventoryAdjustJob.objects.filter(
        status__in=InventoryAdjustJob.ACTIVE_STATUSES,
        updated_at__lt=cutoff,
    )
    n = 0
    now = timezone.now()
    for job in qs:
        job.status = InventoryAdjustJob.ST_FAILED
        job.phase = InventoryAdjustJob.PHASE_DONE
        job.error = (job.error or "任务超时未完成，已标记失败")[:1024]
        job.message = "超时失败"
        job.finished_at = now
        job.updated_at = now
        job.save(
            update_fields=[
                "status",
                "phase",
                "error",
                "message",
                "finished_at",
                "updated_at",
            ]
        )
        n += 1
    return n


def enqueue_inventory_adjust_job(
    *,
    message_id: int,
    dry_run: bool = True,
    auto: bool = False,
    trigger: str = "portal",
    created_by: str = "",
    created_by_user_id: int | None = None,
) -> dict[str, Any]:
    """为一条门户消息创建调库存 Job 并投递 Celery（与 run_once 解耦）。"""
    from django.utils import timezone
    from oversell_app.models import InventoryAdjustJob, PortalMessage

    mark_stale_inventory_adjust_jobs()
    mid = int(message_id)
    msg = PortalMessage.objects.filter(pk=mid).first()
    if msg is None:
        return {
            "ok": False,
            "enqueued": False,
            "reason": "message_not_found",
            "job": None,
        }
    if msg.msg_type != PortalMessage.MSG_COMMAND:
        return {
            "ok": False,
            "enqueued": False,
            "reason": "not_command",
            "job": None,
        }
    if (msg.category or "oversell") == "pricing":
        return {
            "ok": False,
            "enqueued": False,
            "reason": "pricing_sync_only",
            "job": None,
        }
    if msg.status in (PortalMessage.ST_EXECUTED, PortalMessage.ST_DISMISSED):
        return {
            "ok": False,
            "enqueued": False,
            "reason": f"message_already_{msg.status}",
            "job": None,
        }
    if auto and msg.status == PortalMessage.ST_FAILED:
        return {
            "ok": False,
            "enqueued": False,
            "reason": "message_failed_manual_retry_only",
            "job": None,
        }
    if auto:
        from oversell.messages import message_auto_adjust_blocked

        if message_auto_adjust_blocked(msg):
            return {
                "ok": False,
                "enqueued": False,
                "reason": "auto_adjust_blocked",
                "job": None,
            }

    if auto:
        from oversell.messages import message_fresh_for_auto_execute

        fresh_ok, fresh_reason = message_fresh_for_auto_execute(msg)
        if not fresh_ok:
            return {
                "ok": False,
                "enqueued": False,
                "reason": fresh_reason,
                "job": None,
            }

    active = (
        InventoryAdjustJob.objects.filter(
            message_id=mid,
            status__in=InventoryAdjustJob.ACTIVE_STATUSES,
        )
        .order_by("-id")
        .first()
    )
    if active is not None:
        return {
            "ok": True,
            "enqueued": False,
            "skipped": True,
            "reason": "already_running",
            "job": active,
        }

    payload = dict(msg.payload or {})
    keep_top_n = None
    avail = None
    try:
        if payload.get("keep_top_n") is not None:
            keep_top_n = int(payload["keep_top_n"])
    except (TypeError, ValueError):
        keep_top_n = None
    try:
        if payload.get("avail") is not None:
            avail = int(payload["avail"])
    except (TypeError, ValueError):
        avail = None

    job = InventoryAdjustJob.objects.create(
        status=InventoryAdjustJob.ST_QUEUED,
        phase=InventoryAdjustJob.PHASE_QUEUED,
        progress_pct=0.0,
        message_id=mid,
        local_sku=str(msg.local_sku or "")[:128],
        keep_top_n=keep_top_n,
        avail=avail,
        dry_run=bool(dry_run),
        auto=bool(auto),
        trigger=str(trigger or "portal")[:32],
        message="已排队，等待 Worker 执行调库存",
        created_by=str(created_by or "")[:64],
        created_by_user_id=created_by_user_id,
        updated_at=timezone.now(),
    )
    payload["adjust_job_id"] = job.id
    payload["adjust_queued"] = True
    msg.payload = payload
    msg.updated_at = timezone.now()
    msg.save(update_fields=["payload", "updated_at"])

    async_result = oversell_run_inventory_adjust_job.delay(job.id)
    job.celery_task_id = str(async_result.id or "")
    job.updated_at = timezone.now()
    job.save(update_fields=["celery_task_id", "updated_at"])
    return {
        "ok": True,
        "enqueued": True,
        "skipped": False,
        "reason": "",
        "job": job,
    }


@shared_task(
    name="oversell.run_inventory_adjust_job",
    bind=True,
    ignore_result=False,
    soft_time_limit=25 * 60,
    time_limit=30 * 60,
)
def oversell_run_inventory_adjust_job(self, job_id: int) -> dict[str, Any]:
    """异步执行一条消息的库存调整（店间并行写在 inventory_zero 内）。"""
    from django.utils import timezone
    from oversell.execute_message import execute_oversell_message
    from oversell_app.models import InventoryAdjustJob, PortalMessage

    mark_stale_inventory_adjust_jobs()
    try:
        job = InventoryAdjustJob.objects.get(pk=int(job_id))
    except InventoryAdjustJob.DoesNotExist:
        logger.error("[inv-adjust] job #%s 不存在", job_id)
        return {"ok": False, "error": "job not found"}

    if job.status in (
        InventoryAdjustJob.ST_SUCCEEDED,
        InventoryAdjustJob.ST_FAILED,
        InventoryAdjustJob.ST_CANCELLED,
    ):
        return {
            "ok": True,
            "skipped": True,
            "reason": "already_finished",
            "job_id": job.id,
        }

    # 同消息互斥：避免双 Worker 同时改同一消息
    lock_key = f"oversell:inventory_adjust:msg:{job.message_id}"
    token = f"adj:{job.id}:{self.request.id or 'manual'}"
    acquired = cache.add(lock_key, token, timeout=30 * 60)
    if not acquired:
        holder = cache.get(lock_key)
        now = timezone.now()
        job.status = InventoryAdjustJob.ST_FAILED
        job.phase = InventoryAdjustJob.PHASE_DONE
        job.error = f"同消息任务锁占用 holder={holder}"[:1024]
        job.message = "未获取执行锁"
        job.finished_at = now
        job.updated_at = now
        job.save(
            update_fields=[
                "status",
                "phase",
                "error",
                "message",
                "finished_at",
                "updated_at",
            ]
        )
        return {"ok": False, "job_id": job.id, "error": "lock_busy"}

    try:
        now = timezone.now()
        job.status = InventoryAdjustJob.ST_RUNNING
        job.phase = InventoryAdjustJob.PHASE_PLAN
        job.progress_pct = 5.0
        job.started_at = job.started_at or now
        job.message = "开始调库存…"
        job.updated_at = now
        job.save(
            update_fields=[
                "status",
                "phase",
                "progress_pct",
                "started_at",
                "message",
                "updated_at",
            ]
        )

        msg = PortalMessage.objects.filter(pk=job.message_id).first()
        if msg is None:
            raise RuntimeError(f"message #{job.message_id} not found")

        if job.auto:
            from oversell.messages import message_fresh_for_auto_execute

            fresh_ok, fresh_reason = message_fresh_for_auto_execute(msg)
            if not fresh_ok:
                raise RuntimeError(
                    f"auto_execute_blocked:{fresh_reason} "
                    f"(msg #{msg.id} 非 24h 内正常待办，不自动调库存)"
                )

        def _on_progress(ev: dict[str, Any]) -> None:
            if job.cancel_requested:
                return
            phase = str(ev.get("phase") or InventoryAdjustJob.PHASE_APPLY)
            done = int(ev.get("done") or 0)
            total = max(1, int(ev.get("total") or 1))
            if phase == "plan":
                pct = 5.0 + 15.0 * (done / total)
            else:
                pct = 20.0 + 75.0 * (done / total)
            InventoryAdjustJob.objects.filter(pk=job.id).update(
                phase=phase[:16],
                progress_pct=round(min(99.0, pct), 1),
                done_units=done,
                total_units=total,
                message=str(ev.get("message") or "")[:512],
                updated_at=timezone.now(),
            )
            cache.set(lock_key, token, timeout=30 * 60)

        result = execute_oversell_message(
            msg,
            dry_run=bool(job.dry_run),
            auto=bool(job.auto),
            progress_callback=_on_progress,
            log_meta={
                "inventory_adjust_job_id": job.id,
                "message_id": job.message_id,
                "trigger": job.trigger or ("oversell_loop" if job.auto else "portal"),
                "created_by": job.created_by,
                "created_by_user_id": job.created_by_user_id,
            },
        )
        from oversell.inventory_zero import inventory_adjust_terminal_ok

        ok = inventory_adjust_terminal_ok(result)
        partial = bool(result.get("partial_success"))
        now_ts = timezone.now()
        fresh = InventoryAdjustJob.objects.get(pk=job.id)
        fresh.status = (
            InventoryAdjustJob.ST_SUCCEEDED if ok else InventoryAdjustJob.ST_FAILED
        )
        fresh.phase = InventoryAdjustJob.PHASE_DONE
        fresh.progress_pct = 100.0 if ok else float(fresh.progress_pct or 0)
        kept_n = len(result.get("kept") or [])
        zero_n = len(result.get("zeroed") or result.get("to_zero") or [])
        if ok and partial:
            fresh.message = (
                f"部分成功：API 成功 {int(result.get('success_api_count') or 0)} · "
                f"失败 {int(result.get('failed_api_count') or 0)} · "
                f"保留 {kept_n} · 调零 {zero_n}"
            )[:512]
        elif ok:
            fresh.message = f"调库存完成：保留 {kept_n}，调零 {zero_n}"[:512]
        else:
            fresh.message = f"调库存失败：{result.get('error') or '未知'}"[:512]
        fresh.error = (
            ""
            if ok and not partial
            else (str(result.get("error") or "") if partial or not ok else "")[:1024]
        )
        fresh.result = {
            "ok": ok,
            "partial_success": partial,
            "local_sku": result.get("local_sku"),
            "kept": len(result.get("kept") or []),
            "zeroed": len(result.get("zeroed") or result.get("to_zero") or []),
            "dry_run": bool(result.get("dry_run")),
            "auto": bool(job.auto),
            "note": result.get("note"),
            "error": result.get("error"),
        }
        fresh.finished_at = now_ts
        fresh.updated_at = now_ts
        fresh.save(
            update_fields=[
                "status",
                "phase",
                "progress_pct",
                "message",
                "error",
                "result",
                "finished_at",
                "updated_at",
            ]
        )
        logger.info(
            "[inv-adjust] job #%s msg=%s ok=%s sku=%s",
            job.id,
            job.message_id,
            ok,
            job.local_sku,
        )
        return {"ok": ok, "job_id": job.id, **fresh.result}
    except Exception as exc:
        logger.exception("[inv-adjust] job #%s 失败", job.id)
        now_ts = timezone.now()
        InventoryAdjustJob.objects.filter(pk=job.id).update(
            status=InventoryAdjustJob.ST_FAILED,
            phase=InventoryAdjustJob.PHASE_DONE,
            error=str(exc)[:1024],
            message="调库存异常失败",
            finished_at=now_ts,
            updated_at=now_ts,
        )
        return {"ok": False, "job_id": job.id, "error": str(exc)}
    finally:
        if cache.get(lock_key) == token:
            cache.delete(lock_key)
            logger.info("[inv-adjust] 已释放消息锁 job #%s", job_id)


BULK_ZERO_LOCK_KEY = "oversell:bulk_zero_links:lock"
BULK_ZERO_LOCK_TTL_SECONDS = 45 * 60
BULK_ZERO_STALE_MINUTES = 50


def mark_stale_bulk_zero_jobs(*, minutes: int | None = None) -> int:
    from datetime import timedelta

    from django.utils import timezone
    from oversell_app.models import BulkZeroLinksJob

    mins = int(minutes if minutes is not None else BULK_ZERO_STALE_MINUTES)
    cutoff = timezone.now() - timedelta(minutes=max(5, mins))
    n = 0
    now = timezone.now()
    for job in BulkZeroLinksJob.objects.filter(
        status__in=BulkZeroLinksJob.ACTIVE_STATUSES,
        updated_at__lt=cutoff,
    ):
        job.status = BulkZeroLinksJob.ST_FAILED
        job.phase = BulkZeroLinksJob.PHASE_DONE
        job.error = (job.error or "任务超时未完成，已标记失败")[:1024]
        job.message = "超时失败"
        job.finished_at = now
        job.updated_at = now
        job.save(
            update_fields=[
                "status",
                "phase",
                "error",
                "message",
                "finished_at",
                "updated_at",
            ]
        )
        n += 1
    return n


def enqueue_bulk_zero_links_job(
    *,
    mode: str = "empty",
    local_sku: str = "",
    limit_skus: int = 500,
    dry_run: bool = False,
    trigger: str = "portal",
    created_by: str = "",
    created_by_user_id: int | None = None,
    selected_links: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    from django.utils import timezone
    from oversell_app.models import BulkZeroLinksJob

    mark_stale_bulk_zero_jobs()
    mode_s = str(mode or BulkZeroLinksJob.MODE_EMPTY).strip().lower()
    if mode_s not in (BulkZeroLinksJob.MODE_EMPTY, BulkZeroLinksJob.MODE_ONE):
        return {
            "ok": False,
            "enqueued": False,
            "reason": "invalid_mode",
            "job": None,
        }
    sku = str(local_sku or "").strip()
    if mode_s == BulkZeroLinksJob.MODE_ONE and not sku:
        return {
            "ok": False,
            "enqueued": False,
            "reason": "local_sku_required",
            "job": None,
        }

    active = (
        BulkZeroLinksJob.objects.filter(status__in=BulkZeroLinksJob.ACTIVE_STATUSES)
        .order_by("-id")
        .first()
    )
    if active is not None:
        return {
            "ok": True,
            "enqueued": False,
            "skipped": True,
            "reason": "already_running",
            "job": active,
        }

    if cache.get(BULK_ZERO_LOCK_KEY):
        return {
            "ok": True,
            "enqueued": False,
            "skipped": True,
            "reason": "lock_busy",
            "job": None,
        }

    result_init: dict[str, Any] = {}
    if selected_links:
        cleaned: list[dict[str, str]] = []
        for row in selected_links:
            sh = str(row.get("shop_id") or "").strip()
            pid = str(row.get("product_id") or "").strip()
            sid = str(row.get("sku_id") or "").strip()
            if sh and pid and sid:
                cleaned.append(
                    {"shop_id": sh, "product_id": pid, "sku_id": sid}
                )
        if cleaned:
            result_init["_selected_links"] = cleaned

    job = BulkZeroLinksJob.objects.create(
        status=BulkZeroLinksJob.ST_QUEUED,
        phase=BulkZeroLinksJob.PHASE_QUEUED,
        progress_pct=0.0,
        mode=mode_s,
        local_sku=sku[:128],
        limit_skus=min(max(int(limit_skus or 500), 1), 2000),
        dry_run=bool(dry_run),
        trigger=str(trigger or "portal")[:32],
        message="已排队，等待 Worker 执行调零",
        created_by=str(created_by or "")[:64],
        created_by_user_id=created_by_user_id,
        result=result_init,
        updated_at=timezone.now(),
    )
    async_result = oversell_run_bulk_zero_links_job.delay(job.id)
    job.celery_task_id = str(async_result.id or "")
    job.updated_at = timezone.now()
    job.save(update_fields=["celery_task_id", "updated_at"])
    return {
        "ok": True,
        "enqueued": True,
        "skipped": False,
        "reason": "",
        "job": job,
    }


@shared_task(
    name="oversell.run_bulk_zero_links_job",
    bind=True,
    ignore_result=False,
    soft_time_limit=40 * 60,
    time_limit=45 * 60,
)
def oversell_run_bulk_zero_links_job(self, job_id: int) -> dict[str, Any]:
    from django.utils import timezone
    from oversell.sku_links import (
        zero_links_for_empty_stock_skus,
        zero_links_for_local_sku,
    )
    from oversell_app.models import BulkZeroLinksJob

    mark_stale_bulk_zero_jobs()
    try:
        job = BulkZeroLinksJob.objects.get(pk=int(job_id))
    except BulkZeroLinksJob.DoesNotExist:
        logger.error("[bulk-zero] job #%s 不存在", job_id)
        return {"ok": False, "error": "job not found"}

    if job.status in (
        BulkZeroLinksJob.ST_SUCCEEDED,
        BulkZeroLinksJob.ST_FAILED,
        BulkZeroLinksJob.ST_CANCELLED,
    ):
        return {
            "ok": True,
            "skipped": True,
            "reason": "already_finished",
            "job_id": job.id,
        }

    token = f"bulkzero:{job.id}:{self.request.id or 'manual'}"
    acquired = cache.add(
        BULK_ZERO_LOCK_KEY, token, timeout=BULK_ZERO_LOCK_TTL_SECONDS
    )
    if not acquired:
        holder = cache.get(BULK_ZERO_LOCK_KEY)
        now = timezone.now()
        job.status = BulkZeroLinksJob.ST_FAILED
        job.phase = BulkZeroLinksJob.PHASE_DONE
        job.error = f"全局调零锁占用 holder={holder}"[:1024]
        job.message = "未获取执行锁"
        job.finished_at = now
        job.updated_at = now
        job.save(
            update_fields=[
                "status",
                "phase",
                "error",
                "message",
                "finished_at",
                "updated_at",
            ]
        )
        return {"ok": False, "job_id": job.id, "error": "lock_busy"}

    try:
        now = timezone.now()
        job.status = BulkZeroLinksJob.ST_RUNNING
        job.phase = BulkZeroLinksJob.PHASE_PLAN
        job.progress_pct = 2.0
        job.started_at = job.started_at or now
        job.message = "开始调零…"
        job.updated_at = now
        job.save(
            update_fields=[
                "status",
                "phase",
                "progress_pct",
                "started_at",
                "message",
                "updated_at",
            ]
        )

        def _should_cancel() -> bool:
            try:
                fresh = BulkZeroLinksJob.objects.filter(pk=job.id).only(
                    "cancel_requested"
                ).first()
                return bool(fresh and fresh.cancel_requested)
            except Exception:
                return False

        def _on_progress(ev: dict[str, Any]) -> None:
            if _should_cancel():
                return
            phase = str(ev.get("phase") or BulkZeroLinksJob.PHASE_APPLY)
            done = int(ev.get("done") or 0)
            total = max(1, int(ev.get("total") or 1))
            if phase == "plan":
                pct = 5.0 + 25.0 * (done / total)
            else:
                pct = 30.0 + 65.0 * (done / total)
            BulkZeroLinksJob.objects.filter(pk=job.id).update(
                phase=phase[:16],
                progress_pct=round(min(99.0, pct), 1),
                done_units=done,
                total_units=total,
                message=str(ev.get("message") or "")[:512],
                updated_at=timezone.now(),
            )
            cache.set(BULK_ZERO_LOCK_KEY, token, timeout=BULK_ZERO_LOCK_TTL_SECONDS)

        job_log_meta = {
            "bulk_zero_job_id": job.id,
            "trigger": job.trigger or "portal",
            "created_by": job.created_by,
            "created_by_user_id": job.created_by_user_id,
        }
        if job.mode == BulkZeroLinksJob.MODE_ONE:
            selected = (job.result or {}).get("_selected_links")
            link_filter = selected if isinstance(selected, list) and selected else None
            result = zero_links_for_local_sku(
                job.local_sku,
                dry_run=bool(job.dry_run),
                require_empty_community=True,
                skip_already_zero=True,
                link_filter=link_filter,
                progress_callback=_on_progress,
                log_meta=job_log_meta,
            )
        else:
            result = zero_links_for_empty_stock_skus(
                dry_run=bool(job.dry_run),
                limit_skus=int(job.limit_skus or 500),
                skip_already_zero=True,
                progress_callback=_on_progress,
                should_cancel=_should_cancel,
                log_meta=job_log_meta,
            )

        ok = bool(result.get("ok"))
        cancelled = bool(result.get("cancelled"))
        now_ts = timezone.now()
        fresh = BulkZeroLinksJob.objects.get(pk=job.id)
        if cancelled:
            fresh.status = BulkZeroLinksJob.ST_CANCELLED
            fresh.message = "已取消"
        elif ok:
            fresh.status = BulkZeroLinksJob.ST_SUCCEEDED
            if job.mode == BulkZeroLinksJob.MODE_ONE:
                fresh.message = (
                    f"{job.local_sku} 调零完成：链接 {result.get('link_update_count')}，"
                    f"成功 {result.get('success_count')}，"
                    f"已是0跳过 {result.get('skipped_already_zero_count') or 0}"
                )[:512]
            else:
                msg = (
                    f"零库存调零完成：共同体 {result.get('sku_count')}，"
                    f"链接 {result.get('link_update_count')}，"
                    f"成功 {result.get('success_count')}，"
                    f"已是0跳过 {result.get('skipped_already_zero_count') or 0}"
                )
                if result.get("truncated"):
                    msg += f"；已截断 limit={result.get('limit_skus')}"
                fresh.message = msg[:512]
        else:
            fresh.status = BulkZeroLinksJob.ST_FAILED
            fresh.message = f"调零失败：{result.get('error') or '未知'}"[:512]
        fresh.phase = BulkZeroLinksJob.PHASE_DONE
        fresh.progress_pct = 100.0 if ok and not cancelled else float(fresh.progress_pct or 0)
        fresh.error = "" if ok else str(result.get("error") or "failed")[:1024]
        # 精简 result，避免塞满 api_results
        fresh.result = {
            "ok": ok,
            "cancelled": cancelled,
            "mode": job.mode,
            "local_sku": result.get("local_sku") or job.local_sku,
            "sku_count": result.get("sku_count"),
            "link_update_count": result.get("link_update_count"),
            "success_count": result.get("success_count"),
            "skipped_count": result.get("skipped_count"),
            "skipped_already_zero_count": result.get("skipped_already_zero_count"),
            "incomplete_count": result.get("incomplete_count"),
            "truncated": result.get("truncated"),
            "warning": result.get("warning"),
            "error": result.get("error"),
            "dry_run": result.get("dry_run"),
        }
        fresh.finished_at = now_ts
        fresh.updated_at = now_ts
        fresh.save(
            update_fields=[
                "status",
                "phase",
                "progress_pct",
                "message",
                "error",
                "result",
                "finished_at",
                "updated_at",
            ]
        )
        logger.info(
            "[bulk-zero] job #%s mode=%s ok=%s links=%s",
            job.id,
            job.mode,
            ok,
            result.get("link_update_count"),
        )
        if not cancelled and not bool(job.dry_run):
            try:
                from oversell.feishu_notify import notify_manual_inventory_action

                notify_manual_inventory_action(
                    action="bulk_zero",
                    ok=bool(ok),
                    cancelled=cancelled,
                    dry_run=bool(job.dry_run),
                    created_by=str(job.created_by or ""),
                    result=result,
                    job_id=job.id,
                    mode=str(job.mode or ""),
                    local_sku=str(job.local_sku or ""),
                )
            except Exception as exc:
                logger.warning("[bulk-zero] 飞书通知失败: %s", exc)
        return {"ok": ok, "job_id": job.id, **fresh.result}
    except Exception as exc:
        logger.exception("[bulk-zero] job #%s 失败", job.id)
        now_ts = timezone.now()
        BulkZeroLinksJob.objects.filter(pk=job.id).update(
            status=BulkZeroLinksJob.ST_FAILED,
            phase=BulkZeroLinksJob.PHASE_DONE,
            error=str(exc)[:1024],
            message="调零异常失败",
            finished_at=now_ts,
            updated_at=now_ts,
        )
        return {"ok": False, "job_id": job.id, "error": str(exc)}
    finally:
        if cache.get(BULK_ZERO_LOCK_KEY) == token:
            cache.delete(BULK_ZERO_LOCK_KEY)
            logger.info("[bulk-zero] 已释放锁 job #%s", job_id)


PENDING_ADD_INV_LOCK_KEY = "oversell:pending_add_inv_scan:lock"
PENDING_ADD_INV_LOCK_TTL_SECONDS = 100 * 60
PENDING_ADD_INV_STALE_MINUTES = 110


def mark_stale_pending_add_inv_jobs(*, minutes: int | None = None) -> int:
    from datetime import timedelta

    from django.utils import timezone
    from oversell_app.models import PendingAddInvScanJob

    mins = int(minutes if minutes is not None else PENDING_ADD_INV_STALE_MINUTES)
    cutoff = timezone.now() - timedelta(minutes=max(5, mins))
    n = 0
    now = timezone.now()
    for job in PendingAddInvScanJob.objects.filter(
        status__in=PendingAddInvScanJob.ACTIVE_STATUSES,
        updated_at__lt=cutoff,
    ):
        job.status = PendingAddInvScanJob.ST_FAILED
        job.phase = PendingAddInvScanJob.PHASE_DONE
        job.error = (job.error or "任务超时未完成，已标记失败")[:1024]
        job.message = "超时失败"
        job.finished_at = now
        job.updated_at = now
        job.save(
            update_fields=[
                "status",
                "phase",
                "error",
                "message",
                "finished_at",
                "updated_at",
            ]
        )
        n += 1
    return n


def _serialize_pending_add_inv_job(job) -> dict[str, Any]:
    return {
        "id": job.id,
        "status": job.status,
        "phase": job.phase,
        "progress_pct": float(job.progress_pct or 0),
        "total_units": int(job.total_units or 0),
        "done_units": int(job.done_units or 0),
        "trigger": job.trigger or "",
        "message": job.message or "",
        "error": job.error or "",
        "result": job.result or {},
        "cancel_requested": bool(job.cancel_requested),
        "celery_task_id": job.celery_task_id or "",
        "created_by": job.created_by or "",
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "updated_at": job.updated_at.isoformat() if job.updated_at else None,
    }


def enqueue_pending_add_inv_scan_job(
    *,
    trigger: str = "portal",
    created_by: str = "",
    created_by_user_id: int | None = None,
) -> dict[str, Any]:
    from django.core.cache import cache
    from django.utils import timezone
    from oversell_app.models import PendingAddInvScanJob

    mark_stale_pending_add_inv_jobs()

    active = (
        PendingAddInvScanJob.objects.filter(
            status__in=PendingAddInvScanJob.ACTIVE_STATUSES
        )
        .order_by("-id")
        .first()
    )
    if active is not None:
        return {
            "ok": True,
            "enqueued": False,
            "reason": "already_running",
            "job": _serialize_pending_add_inv_job(active),
        }

    token = f"pending-add-inv-{timezone.now().timestamp()}"
    if not cache.add(PENDING_ADD_INV_LOCK_KEY, token, PENDING_ADD_INV_LOCK_TTL_SECONDS):
        running = (
            PendingAddInvScanJob.objects.filter(
                status__in=PendingAddInvScanJob.ACTIVE_STATUSES
            )
            .order_by("-id")
            .first()
        )
        return {
            "ok": True,
            "enqueued": False,
            "reason": "lock_busy",
            "job": _serialize_pending_add_inv_job(running) if running else None,
        }

    job = PendingAddInvScanJob.objects.create(
        status=PendingAddInvScanJob.ST_QUEUED,
        phase=PendingAddInvScanJob.PHASE_QUEUED,
        trigger=str(trigger or "portal"),
        created_by=str(created_by or ""),
        created_by_user_id=created_by_user_id,
    )
    async_result = oversell_run_pending_add_inv_scan_job.delay(job.id)
    job.celery_task_id = str(async_result.id or "")
    job.save(update_fields=["celery_task_id", "updated_at"])
    return {
        "ok": True,
        "enqueued": True,
        "job": _serialize_pending_add_inv_job(job),
    }


@shared_task(
    name="oversell.run_pending_add_inv_scan_job",
    bind=True,
    ignore_result=False,
    soft_time_limit=90 * 60,
    time_limit=120 * 60,
)
def oversell_run_pending_add_inv_scan_job(self, job_id: int) -> dict[str, Any]:
    from django.core.cache import cache
    from django.utils import timezone
    from oversell_app.models import PendingAddInvScanJob
    from oversell.pending_add_inventory import run_pending_add_inv_pipeline

    mark_stale_pending_add_inv_jobs()
    try:
        job = PendingAddInvScanJob.objects.get(pk=int(job_id))
    except PendingAddInvScanJob.DoesNotExist:
        return {"ok": False, "error": "job_not_found", "job_id": job_id}

    if job.status in (
        PendingAddInvScanJob.ST_SUCCEEDED,
        PendingAddInvScanJob.ST_FAILED,
        PendingAddInvScanJob.ST_CANCELLED,
    ):
        return {"ok": True, "job_id": job.id, "status": job.status, "skipped": True}

    token = cache.get(PENDING_ADD_INV_LOCK_KEY)
    if not token:
        token = f"pending-add-inv-{job.id}"
        cache.set(PENDING_ADD_INV_LOCK_KEY, token, PENDING_ADD_INV_LOCK_TTL_SECONDS)

    now = timezone.now()
    job.status = PendingAddInvScanJob.ST_RUNNING
    job.phase = PendingAddInvScanJob.PHASE_REFRESH
    job.started_at = job.started_at or now
    job.message = "刷新有库存 SKU 线上库存…"
    job.updated_at = now
    job.save(
        update_fields=["status", "phase", "started_at", "message", "updated_at"]
    )

    def _progress(phase: str, done: int, total: int, msg: str) -> None:
        phase_s = str(phase or PendingAddInvScanJob.PHASE_SCAN)
        if phase_s == PendingAddInvScanJob.PHASE_REFRESH:
            pct = round(70.0 * done / max(1, total), 1)
        else:
            pct = round(70.0 + 30.0 * done / max(1, total), 1)
        PendingAddInvScanJob.objects.filter(pk=job.id).update(
            phase=phase_s,
            progress_pct=min(99.9, pct),
            total_units=max(int(total), 1),
            done_units=int(done),
            message=str(msg or "")[:512],
            updated_at=timezone.now(),
        )

    def _cancelled() -> bool:
        return bool(
            PendingAddInvScanJob.objects.filter(
                pk=job.id, cancel_requested=True
            ).exists()
        )

    try:
        payload = run_pending_add_inv_pipeline(
            progress_cb=_progress,
            cancel_check=_cancelled,
            force_refresh=True,
        )
        fresh = PendingAddInvScanJob.objects.get(pk=job.id)
        if fresh.cancel_requested:
            fresh.status = PendingAddInvScanJob.ST_CANCELLED
            fresh.message = "已取消"
            fresh.result = {}
        else:
            fresh.status = PendingAddInvScanJob.ST_SUCCEEDED
            refresh = (payload.get("summary") or {}).get("refresh") or {}
            fresh.message = (
                f"完成：刷新 {refresh.get('products_refreshed', refresh.get('links_refreshed', 0))} 个商品 / "
                f"{refresh.get('links_refreshed', 0)} 条链接"
                + (
                    f"（全量刷新，忽略近{refresh.get('fresh_hours', 48)}h缓存）"
                    if refresh.get("force_refresh")
                    else f"，跳过 {refresh.get('skipped_fresh_links', 0)} 条近48h已刷新"
                )
                + f"；待加库存 {payload.get('summary', {}).get('zero_link_skus', 0)} 个 SKU / "
                f"{payload.get('summary', {}).get('zero_links', 0)} 条链接"
            )
        fresh.phase = PendingAddInvScanJob.PHASE_DONE
        fresh.progress_pct = 100.0
        fresh.result = payload
        fresh.finished_at = timezone.now()
        fresh.updated_at = fresh.finished_at
        fresh.save()
        return {"ok": True, "job_id": job.id, "result": payload}
    except RuntimeError as exc:
        if str(exc) == "cancelled":
            PendingAddInvScanJob.objects.filter(pk=job.id).update(
                status=PendingAddInvScanJob.ST_CANCELLED,
                phase=PendingAddInvScanJob.PHASE_DONE,
                message="已取消",
                finished_at=timezone.now(),
                updated_at=timezone.now(),
            )
            return {"ok": False, "job_id": job.id, "cancelled": True}
        raise
    except Exception as exc:
        now_ts = timezone.now()
        PendingAddInvScanJob.objects.filter(pk=job.id).update(
            status=PendingAddInvScanJob.ST_FAILED,
            phase=PendingAddInvScanJob.PHASE_DONE,
            error=str(exc)[:1024],
            message="扫描异常失败",
            finished_at=now_ts,
            updated_at=now_ts,
        )
        return {"ok": False, "job_id": job.id, "error": str(exc)}
    finally:
        if cache.get(PENDING_ADD_INV_LOCK_KEY) == token:
            cache.delete(PENDING_ADD_INV_LOCK_KEY)
            logger.info("[pending-add-inv] 已释放锁 job #%s", job_id)


@shared_task(
    name="oversell.scan_listing_seller_mismatch",
    ignore_result=False,
    soft_time_limit=15 * 60,
    time_limit=20 * 60,
)
def oversell_scan_listing_seller_mismatch(limit: int = 2000) -> dict[str, Any]:
    """定期扫描：商品目录 local_sku 与 seller 命名跨共同体不一致。"""
    from oversell.link_guard_audit import scan_seller_catalog_mismatches

    return scan_seller_catalog_mismatches(limit=int(limit or 2000))


@shared_task(
    name="oversell.fix_listing_local_sku_conflicts",
    ignore_result=False,
    soft_time_limit=30 * 60,
    time_limit=40 * 60,
)
def oversell_fix_listing_local_sku_conflicts(
    *,
    dry_run: bool = False,
    limit: int = 5000,
    fix_maps: bool = True,
) -> dict[str, Any]:
    """修正 Map/目录中跨共同体错标（以 seller 命名为准）。"""
    from oversell.link_guard_audit import fix_listing_local_sku_from_naming

    return fix_listing_local_sku_from_naming(
        dry_run=bool(dry_run),
        limit=int(limit or 5000),
        fix_maps=bool(fix_maps),
    )


FINANCE_SETTLEMENT_JOB_STALE_MINUTES = 45


def mark_stale_finance_settlement_jobs(*, minutes: int | None = None) -> int:
    """将长时间无更新的结算单导出任务标为失败。"""
    from datetime import timedelta

    from django.utils import timezone
    from oversell_app.models import FinanceSettlementExportJob

    mins = int(minutes if minutes is not None else FINANCE_SETTLEMENT_JOB_STALE_MINUTES)
    cutoff = timezone.now() - timedelta(minutes=max(10, mins))
    qs = FinanceSettlementExportJob.objects.filter(
        status__in=FinanceSettlementExportJob.ACTIVE_STATUSES,
        updated_at__lt=cutoff,
    )
    n = 0
    now = timezone.now()
    for job in qs.iterator():
        job.status = FinanceSettlementExportJob.ST_FAILED
        job.error = (
            job.error
            or f"任务超时无进度（>{mins} 分钟），已自动标记失败；可重新发起导出"
        )
        job.message = "已超时失败"
        job.finished_at = now
        job.updated_at = now
        job.save(
            update_fields=[
                "status",
                "error",
                "message",
                "finished_at",
                "updated_at",
            ]
        )
        n += 1
    return n


@shared_task(
    name="finance.run_settlement_export_job",
    bind=True,
    ignore_result=False,
    soft_time_limit=90 * 60,
    time_limit=100 * 60,
)
def finance_run_settlement_export_job(self, job_id: int) -> dict[str, Any]:
    """异步导出结算单按订单明细 Excel。"""
    from pathlib import Path

    from django.conf import settings
    from django.db.models import F
    from django.utils import timezone
    from oversell_app.models import FinanceSettlementExportJob, Shop
    from finance.settlement_api import (
        build_settlement_orders_workbook,
        run_settlement_export_for_shops,
    )
    from tiktok_open_api_client import TikTokOpenAPIClient

    mark_stale_finance_settlement_jobs()
    try:
        job = FinanceSettlementExportJob.objects.get(pk=int(job_id))
    except FinanceSettlementExportJob.DoesNotExist:
        logger.error("[finance-settlement] job #%s 不存在", job_id)
        return {"ok": False, "error": "job not found"}

    if job.status in (
        FinanceSettlementExportJob.ST_SUCCEEDED,
        FinanceSettlementExportJob.ST_FAILED,
        FinanceSettlementExportJob.ST_CANCELLED,
    ):
        return {
            "ok": True,
            "skipped": True,
            "reason": "already_finished",
            "job_id": job.id,
        }

    def _open_client(shop_id: str):
        client = TikTokOpenAPIClient.from_shop(shop_id)
        if not client.shop_cipher:
            client.ensure_ready()
        return client

    def _should_cancel() -> bool:
        try:
            fresh = FinanceSettlementExportJob.objects.filter(pk=job.id).only(
                "cancel_requested"
            ).first()
            return bool(fresh and fresh.cancel_requested)
        except Exception:
            return False

    if _should_cancel():
        fin = timezone.now()
        FinanceSettlementExportJob.objects.filter(pk=job.id).update(
            status=FinanceSettlementExportJob.ST_CANCELLED,
            message="已取消",
            finished_at=fin,
            updated_at=fin,
        )
        return {"ok": False, "job_id": job.id, "cancelled": True}

    now = timezone.now()
    job.status = FinanceSettlementExportJob.ST_RUNNING
    job.started_at = job.started_at or now
    job.message = "开始拉取结算单…"
    job.updated_at = now
    job.save(
        update_fields=["status", "started_at", "message", "updated_at"]
    )

    shop_pairs: list[tuple[str, str]] = []
    for sid in list(job.shop_ids or []):
        sid = str(sid or "").strip()
        if not sid:
            continue
        shop = Shop.objects.filter(pk=sid).first()
        shop_pairs.append((sid, (shop.name if shop else None) or sid))

    def _on_shop_start(shop_id: str) -> None:
        FinanceSettlementExportJob.objects.filter(pk=job.id).update(
            current_shop_id=str(shop_id or "")[:64],
            message=f"正在处理 {shop_id}…",
            updated_at=timezone.now(),
        )

    def _on_shop_progress(ev: dict[str, Any]) -> None:
        if _should_cancel():
            return
        total = int(ev.get("total_statements") or 0)
        done = int(ev.get("done_statements") or 0)
        if total > 0:
            fresh = FinanceSettlementExportJob.objects.filter(pk=job.id).only(
                "total_statements"
            ).first()
            prev_total = int(fresh.total_statements or 0) if fresh else 0
            FinanceSettlementExportJob.objects.filter(pk=job.id).update(
                total_statements=max(prev_total, total),
                done_statements=done,
                message=(
                    f"{ev.get('shop_id')}: 结算单 {done}/{total}"
                )[:512],
                updated_at=timezone.now(),
            )

    def _on_shop_done(item: dict[str, Any]) -> None:
        if _should_cancel():
            return
        ok = bool(item.get("ok"))
        FinanceSettlementExportJob.objects.filter(pk=job.id).update(
            done_shops=F("done_shops") + 1,
            failed_shops=F("failed_shops") + (0 if ok else 1),
            message=(
                f"已完成 {item.get('shop_id')}"
                + ("" if ok else "（失败）")
            )[:512],
            updated_at=timezone.now(),
        )

    try:
        rows, warnings, _workers, total_stmts = run_settlement_export_for_shops(
            shop_pairs,
            settle_start=job.settle_start,
            settle_end=job.settle_end,
            open_client=_open_client,
            on_shop_start=_on_shop_start,
            on_shop_progress=_on_shop_progress,
            on_shop_done=_on_shop_done,
            should_cancel=_should_cancel,
        )
        if _should_cancel():
            FinanceSettlementExportJob.objects.filter(pk=job.id).update(
                status=FinanceSettlementExportJob.ST_CANCELLED,
                message="已取消",
                finished_at=timezone.now(),
                updated_at=timezone.now(),
            )
            return {"ok": False, "job_id": job.id, "cancelled": True}

        scope_label = (
            f"全店 ({len(shop_pairs)} 店)"
            if job.is_all_shops
            else (job.shop_id or "")
        )
        exported_at = timezone.now().astimezone(
            __import__("zoneinfo").ZoneInfo("America/Mexico_City")
        ).strftime("%Y-%m-%d %H:%M:%S")
        wb = build_settlement_orders_workbook(
            settle_start=job.settle_start,
            settle_end=job.settle_end,
            rows=rows,
            exported_at=exported_at,
            scope_label=scope_label,
        )
        rel_dir = Path("finance_settlement")
        abs_dir = Path(settings.MEDIA_ROOT) / rel_dir
        abs_dir.mkdir(parents=True, exist_ok=True)
        filename = f"settlement_{job.id}_{job.settle_start}_{job.settle_end}.xlsx"
        abs_path = abs_dir / filename
        wb.save(abs_path)
        rel_path = str(rel_dir / filename).replace("\\", "/")
        total_amount = round(
            sum(float(r.get("settlement_amount") or 0) for r in rows),
            4,
        )
        currency = "MXN"
        for r in rows:
            cur = str(r.get("currency") or "").strip()
            if cur:
                currency = cur
                break
        fin = timezone.now()
        FinanceSettlementExportJob.objects.filter(pk=job.id).update(
            status=FinanceSettlementExportJob.ST_SUCCEEDED,
            file_path=rel_path,
            row_count=len(rows),
            total_amount=total_amount,
            currency=currency,
            total_statements=max(int(total_stmts or 0), int(job.total_statements or 0)),
            warnings=list(warnings or [])[:100],
            message=f"导出完成，共 {len(rows)} 行",
            error="",
            finished_at=fin,
            updated_at=fin,
        )
        return {"ok": True, "job_id": job.id, "rows": len(rows)}
    except Exception as exc:
        logger.exception("[finance-settlement] job #%s failed", job.id)
        fin = timezone.now()
        FinanceSettlementExportJob.objects.filter(pk=job.id).update(
            status=FinanceSettlementExportJob.ST_FAILED,
            error=str(exc)[:1024],
            message="导出失败",
            finished_at=fin,
            updated_at=fin,
        )
        return {"ok": False, "job_id": job.id, "error": str(exc)}