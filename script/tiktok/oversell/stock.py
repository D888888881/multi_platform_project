"""本地库存：蓝舸基线/定期对账 + 新订单扣减（与打标签分离）。"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

_ORDER_DIR = Path(__file__).resolve().parent.parent
if str(_ORDER_DIR) not in sys.path:
    sys.path.insert(0, str(_ORDER_DIR))

from langex_open_api import fetch_langex_portal_age_by_sku, fetch_langex_stock_map
from lingxing_open_api import fetch_lingxing_stock_age_by_slot, fetch_lingxing_stock_by_slot
from xinhong_open_api import fetch_xinhong_age_by_sku, fetch_xinhong_stock_map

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
    _stock_source_from_parts,
)

ProgressCb = Callable[[dict[str, Any]], None]
CancelCb = Callable[[], bool]


def _merge_multi_source_age(
    sku: str,
    *,
    langex_avail: int = 0,
    lingxing_slot_avails: dict[str, int] | None = None,
    xinhong_avail: int = 0,
    langex_age_map: dict[str, dict[str, Any]] | None = None,
    age_by_slot: dict[str, dict[str, dict[str, Any]]] | None = None,
    xinhong_age_map: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """蓝舸 + 领星分货盘 + 芯宏 库龄按库存量合并。"""
    from oversell.stock_age import merge_age_parts
    from oversell.warehouse_slots import ALL_LINGXING_SLOT_KEYS

    parts: list[tuple[int, dict[str, Any] | None]] = []
    la = max(0, int(langex_avail or 0))
    if la > 0 and langex_age_map:
        age = langex_age_map.get(sku)
        if age:
            parts.append((la, age))
    wh = lingxing_slot_avails or {}
    if age_by_slot:
        for slot_key in ALL_LINGXING_SLOT_KEYS:
            qty = int(wh.get(slot_key) or 0)
            if qty <= 0:
                continue
            age = (age_by_slot.get(slot_key) or {}).get(sku)
            if age:
                parts.append((qty, age))
    xh = max(0, int(xinhong_avail or 0))
    if xh > 0 and xinhong_age_map:
        age = xinhong_age_map.get(sku)
        if age:
            parts.append((xh, age))
    if not parts:
        return None
    return merge_age_parts(parts)


def _combined_avail_from_snapshot(
    langex: int | None,
    lingxing: int | None,
    xinhong: int | None = None,
) -> int:
    return int(langex or 0) + int(lingxing or 0) + int(xinhong or 0)


def _prune_langex_stock_missing(pulled: set[str], *, verbose: bool) -> tuple[int, int]:
    """蓝舸侧 prune：不在本次拉取中的 SKU 清零 langex_avail；仅当三分量都无库存时删除。"""
    from oversell_app.models import SkuMetrics, StockSnapshot

    cleared = 0
    deleted = 0
    to_update: list[StockSnapshot] = []
    to_delete: list[str] = []
    for obj in StockSnapshot.objects.exclude(local_sku__in=pulled):
        lg = int(obj.langex_avail or 0)
        lx = int(obj.lingxing_avail or 0)
        xh = int(obj.xinhong_avail or 0)
        if lg <= 0:
            continue
        obj.langex_avail = 0
        from oversell.warehouse_slots import merge_warehouse_avail

        wh = merge_warehouse_avail(getattr(obj, "warehouse_avail", None), {"langex": 0})
        obj.warehouse_avail = wh
        obj.avail = lx + xh
        obj.source = _stock_source_from_parts(0, lx, xh, fallback="langex")
        to_update.append(obj)
        cleared += 1
        if lx <= 0 and xh <= 0:
            to_delete.append(obj.local_sku)
    if to_update:
        StockSnapshot.objects.bulk_update(
            to_update,
            ["langex_avail", "warehouse_avail", "avail", "source", "updated_at"],
            batch_size=500,
        )
    if to_delete:
        deleted = len(to_delete)
        StockSnapshot.objects.filter(local_sku__in=to_delete).delete()
        SkuMetrics.objects.filter(local_sku__in=to_delete).delete()
    if verbose and (cleared or deleted):
        print(
            f"[oversell] 蓝舸 prune：清零 langex {cleared} 个，"
            f"删除无库存 SKU {deleted} 个"
        )
    return cleared, deleted


def _prune_lingxing_stock_missing(pulled: set[str], *, verbose: bool) -> tuple[int, int]:
    """领星侧 prune：不在本次拉取中的 SKU 清零 lingxing_avail；仅当三分量都无库存时删除。"""
    from oversell_app.models import SkuMetrics, StockSnapshot

    cleared = 0
    deleted = 0
    to_update: list[StockSnapshot] = []
    to_delete: list[str] = []
    for obj in StockSnapshot.objects.exclude(local_sku__in=pulled):
        lg = int(obj.langex_avail or 0)
        lx = int(obj.lingxing_avail or 0)
        xh = int(obj.xinhong_avail or 0)
        if lx <= 0:
            continue
        obj.lingxing_avail = 0
        from oversell.warehouse_slots import ALL_LINGXING_SLOT_KEYS, merge_warehouse_avail

        wh = merge_warehouse_avail(
            getattr(obj, "warehouse_avail", None),
            {k: 0 for k in ALL_LINGXING_SLOT_KEYS},
        )
        obj.warehouse_avail = wh
        obj.avail = lg + xh
        obj.source = _stock_source_from_parts(lg, 0, xh, fallback="lingxing")
        to_update.append(obj)
        cleared += 1
        if lg <= 0 and xh <= 0:
            to_delete.append(obj.local_sku)
    if to_update:
        StockSnapshot.objects.bulk_update(
            to_update,
            ["lingxing_avail", "warehouse_avail", "avail", "source", "updated_at"],
            batch_size=500,
        )
    if to_delete:
        deleted = len(to_delete)
        StockSnapshot.objects.filter(local_sku__in=to_delete).delete()
        SkuMetrics.objects.filter(local_sku__in=to_delete).delete()
    if verbose and (cleared or deleted):
        print(
            f"[oversell] 领星 prune：清零 lingxing {cleared} 个，"
            f"删除无库存 SKU {deleted} 个"
        )
    return cleared, deleted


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


def lingxing_stock_baseline_needs_sync(*, force: bool = False) -> bool:
    """是否需要从领星重新拉全量。"""
    init_db()
    existing = get_cursor(cfg.LINGXING_STOCK_BASELINE_CURSOR, "")
    if force or not existing:
        return True
    return _baseline_is_stale(existing)


def xinhong_stock_baseline_needs_sync(*, force: bool = False) -> bool:
    """是否需要从芯宏重新拉全量。"""
    init_db()
    existing = get_cursor(cfg.XINHONG_STOCK_BASELINE_CURSOR, "")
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
    - skip_replenish：保留参数兼容；同步永不推 TikTok，只对真增量打待补标记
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
        "pending_marked": 0,
        "pending_updated": 0,
        "pending_cleared": 0,
    }
    from .replenish import mark_pending_replenish_from_langex_sync

    pending_stats = mark_pending_replenish_from_langex_sync(stock)
    replenish_summary["pending_marked"] = int(pending_stats.get("marked") or 0)
    replenish_summary["pending_updated"] = int(pending_stats.get("updated") or 0)
    replenish_summary["pending_cleared"] = int(pending_stats.get("cleared") or 0)
    from .replenish import (
        count_pending_replenish,
        count_pending_replenish_eligible,
    )

    n_pending = count_pending_replenish()
    marked_new = int(pending_stats.get("marked") or 0)
    if marked_new > 0:
        list_ne = count_pending_replenish(execute_filter="not_executed")
        list_eligible = count_pending_replenish_eligible(
            execute_filter="not_executed"
        )
        from .feishu_notify import notify_pending_replenish_new_skus

        notify_pending_replenish_new_skus(
            new_total=marked_new,
            new_eligible=int(pending_stats.get("new_eligible") or 0),
            new_ineligible=int(pending_stats.get("new_ineligible") or 0),
            list_not_executed_total=list_ne,
            list_not_executed_eligible=list_eligible,
            list_not_executed_ineligible=max(0, list_ne - list_eligible),
        )
    replenish_summary["increases_detected"] = n_pending

    _emit(
        {
            "phase": "replenish",
            "message": (
                f"待补货：新增 {pending_stats.get('marked', 0)}、"
                f"更新 {pending_stats.get('updated', 0)}、"
                f"清除 {pending_stats.get('cleared', 0)}；"
                f"当前合计 {n_pending} 个 SKU"
            ),
            "done": 1,
            "total": 1,
        }
    )
    if verbose:
        print(
            f"[oversell] 蓝舸同步待补标记：新增 {pending_stats.get('marked', 0)}、"
            f"更新 {pending_stats.get('updated', 0)}、"
            f"清除 {pending_stats.get('cleared', 0)}；"
            f"队列合计 {n_pending} 个 SKU（不自动推 TikTok）"
        )

    if skip_replenish is False and verbose:
        print(
            "[oversell] 提示：补货已与库存同步解耦，请使用门户「待补货清单 → 执行补货」"
        )

    if _cancelled():
        return {
            "upserted": 0,
            "pruned": 0,
            "skipped": 0,
            "changed_skus": changed_skus,
            "replenish_increases": int(replenish_summary.get("increases_detected") or 0),
            "replenish_skus": 0,
            "replenish_links": 0,
            "pending_marked": int(replenish_summary.get("pending_marked") or 0),
            "cancelled": True,
        }

    _emit(
        {
            "phase": "fetch_age",
            "message": "拉取蓝舸门户库龄…",
            "done": 0,
            "total": 1,
        }
    )
    age_map = fetch_langex_portal_age_by_sku(
        page_workers=cfg.PAGE_WORKERS,
        verbose=verbose,
    )
    xinhong_age_map = fetch_xinhong_age_by_sku(verbose=False)
    existing_rows = {
        s.local_sku: s
        for s in StockSnapshot.objects.filter(local_sku__in=list(stock.keys())).only(
            "local_sku", "xinhong_avail", "lingxing_avail", "warehouse_avail"
        )
    }

    _emit(
        {
            "phase": "write",
            "message": f"写入本地基线 {len(stock)} 个 SKU…",
            "done": 0,
            "total": 1,
        }
    )
    rows = []
    for sku, info in stock.items():
        row = {
            "local_sku": sku,
            "langex_avail": int(info.get("avail") or 0),
            "warehouse_slots": {"langex": int(info.get("avail") or 0)},
            "lock_qty": int(info.get("lock") or 0),
            "broken": int(info.get("broken") or 0),
            "source": "langex",
        }
        old = existing_rows.get(sku)
        merged_age = _merge_multi_source_age(
            sku,
            langex_avail=int(info.get("avail") or 0),
            xinhong_avail=int(old.xinhong_avail or 0) if old else 0,
            langex_age_map=age_map,
            xinhong_age_map=xinhong_age_map,
        )
        if merged_age:
            row.update(merged_age)
        rows.append(row)
    bulk_upsert_stock(rows)

    pruned = 0
    if do_prune and stock:
        cleared, deleted = _prune_langex_stock_missing(set(stock.keys()), verbose=verbose)
        pruned = cleared + deleted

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
        "replenish_skus": 0,
        "replenish_links": 0,
        "pending_marked": int(replenish_summary.get("pending_marked") or 0),
        "pending_updated": int(replenish_summary.get("pending_updated") or 0),
        "pending_cleared": int(replenish_summary.get("pending_cleared") or 0),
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


def sync_lingxing_stock_baseline(
    *,
    force: bool = False,
    prune_missing: bool | None = None,
    verbose: bool = True,
    progress_callback: ProgressCb | None = None,
    should_cancel: CancelCb | None = None,
) -> dict[str, int | list[str] | bool]:
    """
    从领星 OMS（三账号）拉可用库存写入本地。

    - 写入 lingxing_avail；avail = langex_avail + lingxing_avail（跨平台叠加）
    - 领星多账号同 SKU：拉取阶段已累加
    - 不参与蓝舸补货水位
    """
    init_db()
    from oversell_app.models import StockSnapshot

    cursor_key = cfg.LINGXING_STOCK_BASELINE_CURSOR
    existing = get_cursor(cursor_key, "")
    stale = bool(existing) and _baseline_is_stale(existing)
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
                f"[oversell] 跳过领星库存拉取（基线={existing}，"
                f"{cfg.STOCK_RECONCILE_HOURS}h 内已对账）"
            )
        return {
            "upserted": 0,
            "pruned": 0,
            "skipped": 1,
            "changed_skus": [],
            "cancelled": False,
        }

    if _cancelled():
        return {
            "upserted": 0,
            "pruned": 0,
            "skipped": 0,
            "changed_skus": [],
            "cancelled": True,
        }

    _emit({"phase": "fetch_lingxing", "message": "拉取领星四货盘库存…", "done": 0, "total": 1})
    by_slot = fetch_lingxing_stock_by_slot(verbose=verbose)
    age_by_slot = fetch_lingxing_stock_age_by_slot(verbose=verbose)
    langex_age_map = fetch_langex_portal_age_by_sku(
        page_workers=cfg.PAGE_WORKERS,
        verbose=verbose,
    )
    xinhong_age_map = fetch_xinhong_age_by_sku(verbose=False)
    from oversell.warehouse_slots import ALL_LINGXING_SLOT_KEYS

    all_skus: set[str] = set()
    for slot_map in by_slot.values():
        all_skus |= set(slot_map.keys())
    # 兼容：合并 map 供 prune 与 changed 检测
    stock: dict[str, dict[str, Any]] = {}
    for sku in all_skus:
        total = 0
        for slot_key in ALL_LINGXING_SLOT_KEYS:
            total += int((by_slot.get(slot_key, {}).get(sku) or {}).get("avail") or 0)
        if total:
            stock[sku] = {"avail": total}
    if _cancelled():
        return {
            "upserted": 0,
            "pruned": 0,
            "skipped": 0,
            "changed_skus": [],
            "cancelled": True,
        }

    changed_skus: list[str] = []
    existing_rows = {
        s.local_sku: s
        for s in StockSnapshot.objects.filter(source="lingxing").only(
            "local_sku", "lingxing_avail", "langex_avail", "avail"
        )
    }
    # 也包含跨平台 SKU（在领星 pull 里但 source 为 merged）
    if all_skus:
        from django.db.models.functions import Lower

        lows = [s.lower() for s in all_skus]
        for s in StockSnapshot.objects.annotate(_l=Lower("local_sku")).filter(_l__in=lows):
            existing_rows.setdefault(s.local_sku, s)

    for sku in all_skus:
        new_lx = sum(
            int((by_slot.get(slot_key, {}).get(sku) or {}).get("avail") or 0)
            for slot_key in ALL_LINGXING_SLOT_KEYS
        )
        old = existing_rows.get(sku)
        if old is None:
            if new_lx != 0:
                changed_skus.append(sku)
            continue
        old_combined = _combined_avail_from_snapshot(
            old.langex_avail, old.lingxing_avail, old.xinhong_avail
        )
        new_combined = _combined_avail_from_snapshot(old.langex_avail, new_lx, old.xinhong_avail)
        if old_combined != new_combined:
            changed_skus.append(sku)

    rows = []
    for sku in all_skus:
        wh_patch = {
            slot_key: int((by_slot.get(slot_key, {}).get(sku) or {}).get("avail") or 0)
            for slot_key in ALL_LINGXING_SLOT_KEYS
        }
        lx_total = sum(wh_patch.values())
        old = existing_rows.get(sku)
        if lx_total <= 0 and old is None:
            continue
        info = by_slot.get("liulin", {}).get(sku) or next(
            (by_slot[s].get(sku) for s in ALL_LINGXING_SLOT_KEYS if by_slot.get(s, {}).get(sku)),
            {},
        )
        row: dict[str, Any] = {
            "local_sku": sku,
            "lingxing_avail": lx_total,
            "warehouse_slots": wh_patch,
            "lock_qty": int(info.get("lock") or 0) if isinstance(info, dict) else 0,
            "broken": int(info.get("broken") or 0) if isinstance(info, dict) else 0,
            "source": "lingxing",
        }
        age_parts: list[tuple[int, dict[str, Any] | None]] = []
        lg_qty = int((old.langex_avail if old else 0) or 0)
        xh_qty = int((old.xinhong_avail if old else 0) or 0)
        merged_age = _merge_multi_source_age(
            sku,
            langex_avail=lg_qty,
            lingxing_slot_avails=wh_patch,
            xinhong_avail=xh_qty,
            langex_age_map=langex_age_map,
            age_by_slot=age_by_slot,
            xinhong_age_map=xinhong_age_map,
        )
        if merged_age:
            row.update(merged_age)
        rows.append(row)
    bulk_upsert_stock(rows)

    pruned = 0
    if do_prune and stock:
        cleared, deleted = _prune_lingxing_stock_missing(all_skus, verbose=verbose)
        pruned = cleared + deleted

    now = datetime.now(tz=timezone.utc).isoformat()
    set_cursor(cursor_key, now)
    _emit(
        {
            "phase": "write_lingxing",
            "message": f"领星库存写入 {len(rows)} 个 SKU，清理 {pruned}",
            "done": 1,
            "total": 1,
        }
    )
    if verbose:
        slot_summary = []
        for slot_key in ALL_LINGXING_SLOT_KEYS:
            slot_map = by_slot.get(slot_key) or {}
            total = sum(int(v.get("avail") or 0) for v in slot_map.values())
            slot_summary.append(f"{slot_key}={total}")
        print(
            f"[oversell] 领星库存 bulk 写入 {len(rows)} 个 SKU；"
            f"变化 {len(changed_skus)}；清理残留 {pruned}；"
            f"货盘件数 {' '.join(slot_summary)}"
        )
    return {
        "upserted": len(rows),
        "pruned": int(pruned),
        "skipped": 0,
        "changed_skus": changed_skus,
        "cancelled": False,
    }


def _prune_xinhong_stock_missing(pulled: set[str], *, verbose: bool) -> tuple[int, int]:
    """芯宏侧 prune：不在本次拉取中的 SKU 清零 xinhong_avail；仅当三分量都无库存时删除。"""
    from oversell_app.models import SkuMetrics, StockSnapshot

    cleared = 0
    deleted = 0
    to_update: list[StockSnapshot] = []
    to_delete: list[str] = []
    for obj in StockSnapshot.objects.exclude(local_sku__in=pulled):
        lg = int(obj.langex_avail or 0)
        lx = int(obj.lingxing_avail or 0)
        xh = int(obj.xinhong_avail or 0)
        if xh <= 0:
            continue
        obj.xinhong_avail = 0
        from oversell.warehouse_slots import merge_warehouse_avail

        wh = merge_warehouse_avail(getattr(obj, "warehouse_avail", None), {"mz3": 0})
        obj.warehouse_avail = wh
        obj.avail = lg + lx
        obj.source = _stock_source_from_parts(lg, lx, 0, fallback="xinhong")
        to_update.append(obj)
        cleared += 1
        if lg <= 0 and lx <= 0:
            to_delete.append(obj.local_sku)
    if to_update:
        StockSnapshot.objects.bulk_update(
            to_update,
            ["xinhong_avail", "warehouse_avail", "avail", "source", "updated_at"],
            batch_size=500,
        )
    if to_delete:
        deleted = len(to_delete)
        StockSnapshot.objects.filter(local_sku__in=to_delete).delete()
        SkuMetrics.objects.filter(local_sku__in=to_delete).delete()
    if verbose and (cleared or deleted):
        print(
            f"[oversell] 芯宏 prune：清零 xinhong {cleared} 个，"
            f"删除无库存 SKU {deleted} 个"
        )
    return cleared, deleted


def sync_xinhong_stock_baseline(
    *,
    force: bool = False,
    prune_missing: bool | None = None,
    verbose: bool = True,
    progress_callback: ProgressCb | None = None,
    should_cancel: CancelCb | None = None,
) -> dict[str, int | list[str] | bool]:
    """
    从芯宏 WMS 拉可用库存写入本地。

    - 写入 xinhong_avail；avail = langex + lingxing + xinhong
    - 不参与蓝舸补货水位
    """
    init_db()
    from oversell_app.models import StockSnapshot

    cursor_key = cfg.XINHONG_STOCK_BASELINE_CURSOR
    existing = get_cursor(cursor_key, "")
    stale = bool(existing) and _baseline_is_stale(existing)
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
                f"[oversell] 跳过芯宏库存拉取（基线={existing}，"
                f"{cfg.STOCK_RECONCILE_HOURS}h 内已对账）"
            )
        return {
            "upserted": 0,
            "pruned": 0,
            "skipped": 1,
            "changed_skus": [],
            "cancelled": False,
        }

    if _cancelled():
        return {
            "upserted": 0,
            "pruned": 0,
            "skipped": 0,
            "changed_skus": [],
            "cancelled": True,
        }

    _emit({"phase": "fetch_xinhong", "message": "拉取芯宏 WMS 库存…", "done": 0, "total": 1})
    stock = fetch_xinhong_stock_map(verbose=verbose)
    if _cancelled():
        return {
            "upserted": 0,
            "pruned": 0,
            "skipped": 0,
            "changed_skus": [],
            "cancelled": True,
        }

    _emit({"phase": "fetch_xinhong_age", "message": "拉取芯宏库龄…", "done": 0, "total": 1})
    xinhong_age_map = fetch_xinhong_age_by_sku(verbose=verbose)
    langex_age_map = fetch_langex_portal_age_by_sku(
        page_workers=cfg.PAGE_WORKERS,
        verbose=False,
    )

    existing_rows = {
        s.local_sku: s
        for s in StockSnapshot.objects.filter(source="xinhong").only(
            "local_sku",
            "xinhong_avail",
            "langex_avail",
            "lingxing_avail",
            "avail",
            "warehouse_avail",
        )
    }
    if stock:
        from django.db.models.functions import Lower

        lows = [s.lower() for s in stock]
        for s in StockSnapshot.objects.annotate(_l=Lower("local_sku")).filter(_l__in=lows):
            existing_rows.setdefault(s.local_sku, s)

    need_lx_age = any(
        int(getattr(r, "lingxing_avail", 0) or 0) > 0 for r in existing_rows.values()
    )
    age_by_slot = (
        fetch_lingxing_stock_age_by_slot(verbose=False) if need_lx_age else None
    )

    changed_skus: list[str] = []
    for sku, info in stock.items():
        old = existing_rows.get(sku)
        new_xh = int(info.get("avail") or 0)
        if old is None:
            if new_xh != 0:
                changed_skus.append(sku)
            continue
        old_combined = _combined_avail_from_snapshot(
            old.langex_avail, old.lingxing_avail, old.xinhong_avail
        )
        new_combined = _combined_avail_from_snapshot(
            old.langex_avail, old.lingxing_avail, new_xh
        )
        if old_combined != new_combined:
            changed_skus.append(sku)

    rows = []
    for sku, info in stock.items():
        row = {
            "local_sku": sku,
            "xinhong_avail": int(info.get("avail") or 0),
            "warehouse_slots": {"mz3": int(info.get("avail") or 0)},
            "lock_qty": int(info.get("lock") or 0),
            "broken": int(info.get("broken") or 0),
            "source": "xinhong",
        }
        old = existing_rows.get(sku)
        wh_patch = (
            (old.warehouse_avail if isinstance(getattr(old, "warehouse_avail", None), dict) else None)
            or {}
        )
        merged_age = _merge_multi_source_age(
            sku,
            langex_avail=int(old.langex_avail or 0) if old else 0,
            lingxing_slot_avails=wh_patch,
            xinhong_avail=int(info.get("avail") or 0),
            langex_age_map=langex_age_map,
            age_by_slot=age_by_slot,
            xinhong_age_map=xinhong_age_map,
        )
        if merged_age:
            row.update(merged_age)
        rows.append(row)
    bulk_upsert_stock(rows)

    pruned = 0
    if do_prune and stock:
        cleared, deleted = _prune_xinhong_stock_missing(set(stock.keys()), verbose=verbose)
        pruned = cleared + deleted

    now = datetime.now(tz=timezone.utc).isoformat()
    set_cursor(cursor_key, now)
    _emit(
        {
            "phase": "write_xinhong",
            "message": f"芯宏库存写入 {len(rows)} 个 SKU，清理 {pruned}",
            "done": 1,
            "total": 1,
        }
    )
    if verbose:
        print(
            f"[oversell] 芯宏库存 bulk 写入 {len(rows)} 个 SKU；"
            f"变化 {len(changed_skus)}；清理残留 {pruned}"
        )
    return {
        "upserted": len(rows),
        "pruned": int(pruned),
        "skipped": 0,
        "changed_skus": changed_skus,
        "cancelled": False,
    }
