"""本地库存：蓝舸基线/定期对账 + 新订单扣减（与打标签分离）。"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

_ORDER_DIR = Path(__file__).resolve().parent.parent
if str(_ORDER_DIR) not in sys.path:
    sys.path.insert(0, str(_ORDER_DIR))

from langex_open_api import fetch_langex_stock_map

from . import config as cfg
from .db import (
    apply_stock_deduct,
    apply_stock_restore,
    bulk_upsert_stock,
    get_cursor,
    init_db,
    list_orders_need_stock_restore,
    list_orders_pending_stock_deduct,
    mark_all_mapped_orders_stock_deducted,
    set_cursor,
)

ProgressCb = Callable[[dict[str, Any]], None]
CancelCb = Callable[[], bool]


def _baseline_is_stale(existing: str) -> bool:
    hours = max(0, int(cfg.STOCK_RECONCILE_HOURS))
    if hours <= 0:
        return False
    try:
        ts = datetime.fromisoformat(existing)
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        age = datetime.now(tz=timezone.utc) - ts.astimezone(timezone.utc)
        return age >= timedelta(hours=hours)
    except ValueError:
        return True


def stock_baseline_needs_sync(*, force: bool = False) -> bool:
    """是否需要从蓝舸重新拉全量（首次 / force / 超过对账周期）。"""
    init_db()
    existing = get_cursor(cfg.STOCK_BASELINE_CURSOR, "")
    if force or not existing:
        return True
    return _baseline_is_stale(existing)


def sync_langex_stock_baseline(
    *,
    force: bool = False,
    prune_missing: bool | None = None,
    skip_replenish: bool = False,
    verbose: bool = True,
    progress_callback: ProgressCb | None = None,
    should_cancel: CancelCb | None = None,
) -> dict[str, int | list[str] | bool]:
    """
    从蓝舸拉 avail 写入本地。

    - 首次 / force / 超过 STOCK_RECONCILE_HOURS：全量覆盖
    - force 或 prune_missing=True：删除本次拉取中不存在的本地残留 SKU（对齐蓝舸清单）
    - skip_replenish=True：只更新本地基线数量；仍会识别增量 SKU 并写入结果统计，不向 TikTok 推补货
      （门户默认；轮询/Beat 亦如此）
    - skip_replenish=False：在写新基线前，仅对 avail 相对上次基线增加的 SKU 推 TikTok 补货
    - 全量同步后：已支付/在途等已映射订单标 stock_deducted（避免历史单再扣）
    - 未支付已映射订单不打标，留给本地预扣（蓝舸 avail 尚未占用未支付）
    - 未到对账周期则跳过，靠新订单本地扣减

    返回: upserted/pruned/skipped/changed_skus/replenish_*/cancelled
    """
    init_db()
    cursor_key = cfg.STOCK_BASELINE_CURSOR
    existing = get_cursor(cursor_key, "")
    stale = bool(existing) and _baseline_is_stale(existing)
    # 只要真正拉了蓝舸，默认清理本地残留；可显式 prune_missing=False 关闭
    do_prune = True if prune_missing is None else bool(prune_missing)

    def _emit(event: dict[str, Any]) -> None:
        if progress_callback:
            try:
                progress_callback(event)
            except Exception:
                pass

    def _cancelled() -> bool:
        return bool(should_cancel and should_cancel())

    if existing and not force and not stale:
        if verbose:
            print(
                f"[oversell] 跳过蓝舸库存拉取（基线={existing}，"
                f"{cfg.STOCK_RECONCILE_HOURS}h 内已对账；"
                "--full-stock 可强制）"
            )
        _emit(
            {
                "phase": "done",
                "message": "未到对账周期，已跳过",
                "done": 1,
                "total": 1,
            }
        )
        return {
            "upserted": 0,
            "pruned": 0,
            "skipped": 1,
            "changed_skus": [],
            "replenish_increases": 0,
            "replenish_skus": 0,
            "replenish_links": 0,
            "cancelled": False,
        }

    if _cancelled():
        return {
            "upserted": 0,
            "pruned": 0,
            "skipped": 0,
            "changed_skus": [],
            "replenish_increases": 0,
            "replenish_skus": 0,
            "replenish_links": 0,
            "cancelled": True,
        }

    if verbose:
        if force:
            mode = "强制重同步"
        elif not existing:
            mode = "首次基线同步"
        else:
            mode = f"定期对账(>{cfg.STOCK_RECONCILE_HOURS}h)"
        print(f"[oversell] 蓝舸库存{mode}...")

    _emit({"phase": "fetch", "message": "正在从蓝舸拉取库存…", "done": 0, "total": 1})

    def _on_fetch(ev: dict[str, Any]) -> None:
        _emit(
            {
                "phase": "fetch",
                "done": int(ev.get("done") or 0),
                "total": int(ev.get("total") or 1),
                "message": str(ev.get("message") or "拉取蓝舸库存…"),
            }
        )

    stock = fetch_langex_stock_map(
        remain_only=False,
        page_workers=cfg.PAGE_WORKERS,
        verbose=verbose,
        progress_callback=_on_fetch,
    )

    if _cancelled():
        return {
            "upserted": 0,
            "pruned": 0,
            "skipped": 0,
            "changed_skus": [],
            "replenish_increases": 0,
            "replenish_skus": 0,
            "replenish_links": 0,
            "cancelled": True,
        }

    # 对比旧基线，供门户只重算脏 SKU
    from oversell_app.models import StockSnapshot

    old_avail: dict[str, int] = {}
    for loc, la, av in StockSnapshot.objects.values_list(
        "local_sku", "langex_avail", "avail"
    ):
        sku = str(loc or "").strip()
        if not sku:
            continue
        if la is not None:
            old_avail[sku] = int(la)
        else:
            old_avail[sku] = int(av or 0)

    changed_skus: list[str] = []
    for sku, info in stock.items():
        new_a = int((info or {}).get("avail") or 0)
        if sku not in old_avail or int(old_avail[sku]) != new_a:
            changed_skus.append(sku)

    replenish_summary: dict[str, Any] = {
        "increases_detected": 0,
        "sku_count": 0,
        "link_updates": 0,
        "skipped": 1 if skip_replenish else 0,
    }
    # 精确识别相对上次基线 avail 增加的 SKU（补货只推这些；无增量只写本地数量）
    from .replenish import apply_langex_replenish, detect_langex_increases

    increases_preview = detect_langex_increases(stock)
    n_inc = len(increases_preview)
    replenish_summary["increases_detected"] = n_inc

    if skip_replenish:
        if verbose:
            print(
                f"[oversell] 跳过 TikTok 补货推送（skip_replenish=True）；"
                f"本轮检测到待补货增量 SKU {n_inc} 个（相对补货水位；仅写本地数量）"
            )
        _emit(
            {
                "phase": "replenish",
                "message": (
                    f"未勾选补货：增量 {n_inc} 个 SKU 只同步本地数量，不推 TikTok"
                ),
                "done": 1,
                "total": 1,
            }
        )
    else:
        # 先按旧 langex_avail 检测增量并推送 TikTok，再写入新基线
        def _on_replenish(ev: dict[str, Any]) -> None:
            _emit(
                {
                    "phase": "replenish",
                    "done": int(ev.get("done") or 0),
                    "total": int(ev.get("total") or 1),
                    "message": str(ev.get("message") or "补货推送中…"),
                    "current_sku": str(ev.get("current_sku") or ""),
                }
            )

        _emit(
            {
                "phase": "replenish",
                "message": f"检测到增量 {n_inc} 个 SKU，开始按店补货…",
                "done": 0,
                "total": max(1, n_inc),
            }
        )
        replenish_summary = apply_langex_replenish(
            stock,
            verbose=verbose,
            progress_callback=_on_replenish,
            should_cancel=should_cancel,
            force=True,  # 门户勾选「同时推送补货」才走到这里
        )
        if replenish_summary.get("cancelled"):
            return {
                "upserted": 0,
                "pruned": 0,
                "skipped": 0,
                "changed_skus": changed_skus,
                "replenish_increases": int(
                    replenish_summary.get("increases_detected") or 0
                ),
                "replenish_skus": int(replenish_summary.get("sku_count") or 0),
                "replenish_links": int(replenish_summary.get("link_updates") or 0),
                "cancelled": True,
            }

    if _cancelled():
        return {
            "upserted": 0,
            "pruned": 0,
            "skipped": 0,
            "changed_skus": changed_skus,
            "replenish_increases": int(replenish_summary.get("increases_detected") or 0),
            "replenish_skus": int(replenish_summary.get("sku_count") or 0),
            "replenish_links": int(replenish_summary.get("link_updates") or 0),
            "cancelled": True,
        }

    _emit(
        {
            "phase": "write",
            "message": f"写入本地基线 {len(stock)} 个 SKU…",
            "done": 0,
            "total": 1,
        }
    )
    rows = [
        {
            "local_sku": sku,
            "avail": int(info.get("avail") or 0),
            "langex_avail": int(info.get("avail") or 0),
            "lock_qty": int(info.get("lock") or 0),
            "broken": int(info.get("broken") or 0),
            "source": "langex",
        }
        for sku, info in stock.items()
    ]
    bulk_upsert_stock(rows)

    pruned = 0
    if do_prune and stock:
        from oversell_app.models import SkuMetrics

        pulled = set(stock.keys())
        gone = list(
            StockSnapshot.objects.exclude(local_sku__in=pulled).values_list(
                "local_sku", flat=True
            )
        )
        if gone:
            pruned = len(gone)
            StockSnapshot.objects.filter(local_sku__in=gone).delete()
            SkuMetrics.objects.filter(local_sku__in=gone).delete()
            if verbose:
                print(f"[oversell] 已清理蓝舸已不存在的本地 SKU {pruned} 个")

    marked = mark_all_mapped_orders_stock_deducted()
    now = datetime.now(tz=timezone.utc).isoformat()
    set_cursor(cursor_key, now)
    _emit(
        {
            "phase": "write",
            "message": f"已写入 {len(rows)} 个 SKU，清理 {pruned}",
            "done": 1,
            "total": 1,
        }
    )

    if verbose:
        print(
            f"[oversell] 库存基线 bulk 写入 {len(rows)} 个 SKU；"
            f"变化 {len(changed_skus)}；清理残留 {pruned}；"
            f"已支付历史单标已扣减 {marked} 条；未支付留给预扣"
        )
    return {
        "upserted": len(rows),
        "pruned": int(pruned),
        "skipped": 0,
        "changed_skus": changed_skus,
        "replenish_increases": int(replenish_summary.get("increases_detected") or 0),
        "replenish_skus": int(replenish_summary.get("sku_count") or 0),
        "replenish_links": int(replenish_summary.get("link_updates") or 0),
        "cancelled": False,
    }


def deduct_stock_for_new_orders(*, verbose: bool = True) -> dict[str, int | set[str]]:
    """
    新订单扣减（含未支付预占）/ 取消回加。与打标签完全独立。
    UNPAID→PAID 不重复扣（stock_deducted + 扣减日志幂等）。
    """
    init_db()
    pending = list_orders_pending_stock_deduct(cfg.CANCELLED_STATUSES)
    restored_candidates = list_orders_need_stock_restore(cfg.CANCELLED_STATUSES)

    deducted = 0
    unpaid_deducted = 0
    skipped = 0
    dirty_skus: set[str] = set()
    for row in pending:
        if apply_stock_deduct(row):
            deducted += 1
            dirty_skus.add(str(row["local_sku"]))
            if cfg.is_unpaid_status(row.get("status")):
                unpaid_deducted += 1
        else:
            skipped += 1

    restored = 0
    for row in restored_candidates:
        if apply_stock_restore(row):
            restored += 1
            dirty_skus.add(str(row["local_sku"]))

    from .sku_alias import expand_skus_to_communities

    dirty_skus = expand_skus_to_communities(dirty_skus)

    if verbose:
        print(
            f"[oversell] 本地库存扣减: 新扣 {deducted} 条"
            f"（其中未支付预占 {unpaid_deducted}），"
            f"跳过/已扣 {skipped} 条，取消回加 {restored} 条 "
            f"（待处理 {len(pending)}）"
        )
    return {
        "deducted": deducted,
        "unpaid_deducted": unpaid_deducted,
        "skipped": skipped,
        "restored": restored,
        "dirty_skus": dirty_skus,
    }
