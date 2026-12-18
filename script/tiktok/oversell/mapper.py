"""Tracking / 卖家 SKU → 本地 SKU 映射。"""

from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

_ORDER_DIR = Path(__file__).resolve().parent.parent
if str(_ORDER_DIR) not in sys.path:
    sys.path.insert(0, str(_ORDER_DIR))

from langex_open_api import fetch_langex_outbound_index
from lingxing_open_api import fetch_lingxing_outbound_index
from outbound_tracking import normalize_tracking_id
from xinhong_outbound import fetch_xinhong_outbound_index

from . import config as cfg
from .db import (
    bump_seller_sku_map,
    bulk_upsert_tracking_maps,
    count_active_pending_maps,
    count_recent_pending_outbound,
    get_cursor,
    init_db,
    list_order_dates,
    list_pending_order_maps,
    load_tracking_maps,
    mark_cancelled_orders_skip_map,
    pending_outbound_row_recent,
    rebuild_seller_sku_maps_from_orders,
    set_cursor,
    update_order_create_date,
    update_order_map,
    update_order_map_status_only,
)


def _langex_tracking_keys(entries: list[dict]) -> set[str]:
    keys: set[str] = set()
    for entry in entries:
        for raw in (
            entry.get("tracking_id"),
            entry.get("waybill_no"),
            entry.get("track_no"),
        ):
            tid = normalize_tracking_id(raw)
            if tid:
                keys.add(tid)
    return keys


def _collect_langex_waybill_candidates(
    *,
    indexed_keys: set[str],
    recent_only: bool,
    max_lookups: int,
    verbose: bool,
) -> list[str]:
    """近期 pending 且不在本轮索引内的运单，带上限。"""
    cap = max(0, int(max_lookups))
    if cap <= 0:
        return []
    pending = list_pending_order_maps(for_outbound=True)
    waybills: list[str] = []
    seen_wb: set[str] = set()
    skipped_old = 0

    def _try_add(raw: str) -> bool:
        tid = normalize_tracking_id(raw) or ""
        if not tid or tid in indexed_keys or tid in seen_wb:
            return False
        seen_wb.add(tid)
        waybills.append(tid)
        return len(waybills) >= cap

    for row in pending:
        if recent_only and not pending_outbound_row_recent(
            row, max_days=cfg.PENDING_OUTBOUND_RECENT_DAYS
        ):
            skipped_old += 1
            continue
        if _try_add(str(row.get("tracking_id") or "")):
            break

    if len(waybills) < cap:
        try:
            init_db()
            from oversell_app.models import MapTracking

            for tid in (
                MapTracking.objects.filter(
                    source="xinhong", tracking_id__istartswith="JMX"
                )
                .values_list("tracking_id", flat=True)
                .order_by("-updated_at")[:50]
            ):
                if _try_add(str(tid)):
                    break
        except Exception:
            pass

    if verbose and (waybills or skipped_old):
        print(
            f"[oversell] 蓝舸 waybill 候选 {len(waybills)} 个"
            f"（上限 {cap}，近期过滤跳过 {skipped_old} 条 pending）"
        )
    return waybills


def apply_existing_maps(
    *,
    rebuild_seller_maps: bool = False,
    verbose: bool = True,
) -> set[str]:
    """
    映射回填优先级：

    1. 命名规则还原原 SKU + 多产品映射表 / 卖家字典
    2. tracking：仅单规格包裹可用；一单多品共用 tracking 时禁止整单覆盖
    3. tracking 与命名结果属同一共同体视为一致；跨共同体才忽略 tracking

    未支付无字典且无 tracking → unpaid_pending（不拉出库）
    """
    init_db()
    from collections import defaultdict

    from oversell_app.models import MapSellerSku

    from .sku_alias import (
        coerce_known_local_sku,
        community_id_of,
        ensure_alias_seeded,
        resolve_naming_to_local_sku,
    )

    ensure_alias_seeded()
    skipped_cancelled = mark_cancelled_orders_skip_map()
    rebuilt = (
        rebuild_seller_sku_maps_from_orders() if rebuild_seller_maps else 0
    )

    from .sku_naming import has_seller_mark_prefix

    seller_dict = {
        f"{m.shop_id}::{m.seller_sku}": m.local_sku
        for m in MapSellerSku.objects.all().only("shop_id", "seller_sku", "local_sku")
        if m.local_sku
        and not has_seller_mark_prefix(m.local_sku)
        and coerce_known_local_sku(m.local_sku)
    }

    pending_rows = list_pending_order_maps(for_outbound=False)
    tracking_ids = [
        normalize_tracking_id(r.get("tracking_id")) or ""
        for r in pending_rows
    ]
    tracking_dict = load_tracking_maps([t for t in tracking_ids if t])

    # 预解析命名结果，并标记「同 tracking 多规格」
    naming_resolved: dict[str, str | None] = {}
    naming_status: dict[str, str] = {}
    by_track: dict[str, set[str]] = defaultdict(set)

    for row in pending_rows:
        lk = row["line_key"]
        seller_sku = str(row.get("seller_sku") or "").strip()
        shop_id = str(row.get("shop_id") or cfg.DEFAULT_SHOP_ID)
        tid = normalize_tracking_id(row.get("tracking_id"))
        dict_key = f"{shop_id}::{seller_sku}" if seller_sku else ""

        local: str | None = None
        status = "pending"

        if dict_key and dict_key in seller_dict:
            local = str(seller_dict[dict_key])
            status = "seller_sku_cache"
        elif seller_sku:
            local, status = resolve_naming_to_local_sku(seller_sku)
            if not local:
                status = "pending"

        naming_resolved[lk] = local
        naming_status[lk] = status
        if tid and local:
            by_track[tid].add(local)

    multi_track_ids = {tid for tid, skus in by_track.items() if len(skus) > 1}

    def _same_pool(a: str, b: str) -> bool:
        if a == b:
            return True
        ia, ib = community_id_of(a), community_id_of(b)
        return bool(ia and ib and ia == ib)

    mapped = 0
    mapped_by_seller = 0
    mapped_by_naming = 0
    mapped_by_tracking = 0
    corrected = 0
    skipped_multi_track = 0
    unpaid_waiting = 0
    still_pending = 0
    dirty_skus: set[str] = set()

    for row in pending_rows:
        lk = row["line_key"]
        seller_sku = str(row.get("seller_sku") or "").strip()
        shop_id = str(row.get("shop_id") or cfg.DEFAULT_SHOP_ID)
        tid = normalize_tracking_id(row.get("tracking_id"))
        dict_key = f"{shop_id}::{seller_sku}" if seller_sku else ""

        named = naming_resolved.get(lk)
        status = naming_status.get(lk) or "pending"
        track_sku_raw = tracking_dict.get(tid) if tid else None
        track_sku = coerce_known_local_sku(track_sku_raw) if track_sku_raw else None
        local_sku: str | None = None
        map_status = "pending"

        if named:
            local_sku = named
            map_status = status
            # tracking 补充：同池一致则保持命名；跨池且非一单多品才允许纠偏
            if track_sku and not _same_pool(named, track_sku):
                if tid in multi_track_ids:
                    skipped_multi_track += 1
                else:
                    local_sku = track_sku
                    map_status = "tracking_correct"
                    if seller_sku:
                        bump_seller_sku_map(seller_sku, track_sku, shop_id=shop_id)
                        seller_dict[dict_key] = track_sku
        elif track_sku and tid not in multi_track_ids:
            local_sku = track_sku
            map_status = "tracking"
            if seller_sku:
                bump_seller_sku_map(seller_sku, track_sku, shop_id=shop_id)
                seller_dict[dict_key] = track_sku
        elif track_sku and tid in multi_track_ids:
            skipped_multi_track += 1

        if local_sku:
            update_order_map(lk, local_sku, map_status)
            mapped += 1
            dirty_skus.add(local_sku)
            if map_status == "seller_sku_cache":
                mapped_by_seller += 1
            elif map_status in {"naming_alias", "naming_base", "combo_zh"}:
                mapped_by_naming += 1
            elif map_status == "tracking":
                mapped_by_tracking += 1
            elif map_status == "tracking_correct":
                mapped_by_tracking += 1
                corrected += 1
        elif cfg.is_unpaid_status(row.get("status")):
            update_order_map_status_only(lk, cfg.MAP_STATUS_UNPAID_PENDING)
            unpaid_waiting += 1
        else:
            still_pending += 1

    if verbose:
        print(
            f"[oversell] 映射回填: 成功 {mapped} "
            f"(字典={mapped_by_seller}, 命名={mapped_by_naming}, "
            f"tracking={mapped_by_tracking}, 纠偏={corrected}, "
            f"多品同单跳过覆盖={skipped_multi_track})，"
            f"已支付仍待映射 {still_pending}，"
            f"未支付待字典 {unpaid_waiting}，"
            f"取消跳过 {skipped_cancelled}，字典重建 {rebuilt}，"
            f"字典大小 {len(seller_dict)}"
        )
        if still_pending:
            samples = list_pending_order_maps(for_outbound=True)[:15]
            print(f"[oversell] ⚠️ 已支付未映射 {still_pending} 条（样本最多15）:")
            for s in samples:
                print(
                    f"    - {s['line_key']} seller_sku={s.get('seller_sku') or '-'} "
                    f"tracking={s.get('tracking_id') or '-'} status={s.get('status')}"
                )
    return dirty_skus


def repair_create_dates(*, verbose: bool = True) -> int:
    """把历史错误日期（如 2026/7/1）修成 YYYY-MM-DD。"""
    init_db()
    fixed = 0
    for row in list_order_dates():
        cd = str(row["create_date"] or "")
        if len(cd) == 10 and cd[4] == "-" and cd[7] == "-":
            continue
        source = cd or str(row["paid_at"] or "")
        source = source.replace("/", "-").split()[0]
        try:
            parts = source.split("-")
            if len(parts) != 3:
                continue
            y, m, d = int(parts[0]), int(parts[1]), int(parts[2])
            new_d = f"{y:04d}-{m:02d}-{d:02d}"
        except Exception:
            continue
        update_order_create_date(row["line_key"], new_d)
        fixed += 1
    if verbose:
        print(f"[oversell] 修复 create_date {fixed} 条")
    return fixed


def _resolve_outbound_window(
    *,
    cursor_key: str,
    end: date,
    force_full: bool,
    lookback_days: int | None,
) -> tuple[date, date, str]:
    """按游标计算出库拉取日期窗口（首次全量 / 增量重叠）。"""
    last_date_raw = get_cursor(cursor_key, "")
    if force_full or not last_date_raw:
        days = lookback_days if lookback_days is not None else cfg.OUTBOUND_LOOKBACK_DAYS
        start = end - timedelta(days=days)
        return start, end, "全量"

    try:
        last = date.fromisoformat(last_date_raw[:10])
    except ValueError:
        days = lookback_days if lookback_days is not None else cfg.OUTBOUND_LOOKBACK_DAYS
        start = end - timedelta(days=days)
        return start, end, "全量(游标无效)"

    overlap = max(0, int(cfg.OUTBOUND_INCREMENTAL_OVERLAP_DAYS))
    start = last - timedelta(days=overlap)
    min_start = end - timedelta(days=cfg.OUTBOUND_LOOKBACK_DAYS)
    if start < min_start:
        start = min_start
    return start, end, "增量"


def _date_range_to_datetime(start: date, end: date) -> tuple[str, str]:
    return f"{start.isoformat()} 00:00:00", f"{end.isoformat()} 23:59:59"


def _entries_to_tracking_rows(entries: list[dict]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for entry in entries:
        tid = normalize_tracking_id(entry.get("tracking_id"))
        local_sku = str(entry.get("local_sku") or "").strip()
        if not tid or not local_sku:
            continue
        rows.append(
            {
                "tracking_id": tid,
                "local_sku": local_sku,
                "source": str(entry.get("source") or "langex"),
                "warehouse": str(entry.get("warehouse") or ""),
                "pack_state": str(
                    entry.get("state") or entry.get("pack_state") or ""
                ).strip(),
            }
        )
    return rows


def _refresh_one_outbound_source(
    label: str,
    cursor_key: str,
    *,
    end: date,
    force_full: bool,
    lookback_days: int | None,
    verbose: bool,
    langex_skip_page: bool = False,
) -> int:
    start, end_d, mode = _resolve_outbound_window(
        cursor_key=cursor_key,
        end=end,
        force_full=force_full,
        lookback_days=lookback_days,
    )
    if start > end_d:
        start = end_d

    last_raw = get_cursor(cursor_key, "")
    if verbose:
        print(
            f"[oversell] {label}出库{mode}: {start.isoformat()} ~ {end_d.isoformat()}"
            + (f"（游标={last_raw}）" if last_raw and mode == "增量" else "")
        )

    if label == "蓝舸":
        from langex_open_api import fetch_langex_outbound_entries_by_waybills

        entries: list[dict] = []
        if langex_skip_page:
            if verbose:
                print(
                    "[oversell] 蓝舸出库分页跳过（仅 stale pending），"
                    "仅有限 waybill 补查"
                )
        else:
            entries = fetch_langex_outbound_index(
                start.isoformat(),
                end_d.isoformat(),
                page_workers=cfg.PAGE_WORKERS,
                verbose=verbose,
            )
        indexed_keys = _langex_tracking_keys(entries)
        waybills = _collect_langex_waybill_candidates(
            indexed_keys=indexed_keys,
            recent_only=True,
            max_lookups=cfg.LANGEX_WAYBILL_LOOKUP_MAX_PER_RUN,
            verbose=verbose,
        )
        if waybills:
            extra = fetch_langex_outbound_entries_by_waybills(
                waybills,
                verbose=verbose,
            )
            if extra:
                entries.extend(extra)
                indexed_keys |= _langex_tracking_keys(extra)
                if verbose:
                    print(
                        f"[oversell] 蓝舸 waybill 补查追加 {len(extra)} 条"
                        f"（请求 {len(waybills)} 单）"
                    )
    elif label == "领星":
        st, et = _date_range_to_datetime(start, end_d)
        entries = fetch_lingxing_outbound_index(
            st,
            et,
            persist_tracking_maps=False,
            verbose=verbose,
        )
    elif label == "芯宏":
        st, et = _date_range_to_datetime(start, end_d)
        entries = fetch_xinhong_outbound_index(st, et, verbose=verbose)
    else:
        return 0

    written = bulk_upsert_tracking_maps(_entries_to_tracking_rows(entries))
    advance_cursor = not (label == "蓝舸" and langex_skip_page)
    if advance_cursor:
        set_cursor(cursor_key, end_d.isoformat())
    if verbose:
        cursor_note = end_d.isoformat() if advance_cursor else "（分页跳过，游标不变）"
        print(
            f"[oversell] {label} 出库映射写入 {written} 条，游标 → {cursor_note}"
        )
    return written


def refresh_outbound_maps(
    *,
    lookback_days: int | None = None,
    force_full: bool = False,
    verbose: bool = True,
) -> int:
    """
    拉三仓出库（蓝舸 Open API / 领星 Open API / 芯宏 OMS 网页），写入 tracking 映射。

    - 各仓独立游标；首次或 force_full：回看 OUTBOUND_LOOKBACK_DAYS（默认 14 天）
    - 之后增量：游标日起并重叠 OUTBOUND_INCREMENTAL_OVERLAP_DAYS 防漏
    - 无有效待映射订单时跳过拉取（--full-outbound 强制）
    """
    init_db()
    skipped_cancelled = mark_cancelled_orders_skip_map()
    if verbose and skipped_cancelled:
        print(f"[oversell] 取消单跳过映射 {skipped_cancelled} 条（无 tracking 属正常）")

    end = date.today()
    pending_active = count_active_pending_maps()
    recent_pending = count_recent_pending_outbound()
    any_cursor = any(
        get_cursor(key, "")
        for key in (
            cfg.LANGEX_OUTBOUND_LAST_DATE,
            cfg.LINGXING_OUTBOUND_LAST_DATE,
            cfg.XINHONG_OUTBOUND_LAST_DATE,
        )
    )

    if any_cursor and not force_full and pending_active == 0:
        if verbose:
            print(
                "[oversell] 无有效待映射订单，跳过三仓出库拉取"
                "（用 --full-outbound 可强制）"
            )
        return 0

    stale_only = pending_active > 0 and recent_pending == 0 and not force_full
    if verbose:
        print(
            f"[oversell] 三仓出库刷新（待映射={pending_active}，"
            f"近期={recent_pending}，仅老单={stale_only}）"
        )

    # MapTracking 以蓝舸为准（bulk_upsert_tracking_maps 来源优先级：蓝舸 > 领星 > 芯宏）
    sources: list[tuple[str, str]] = [
        ("领星", cfg.LINGXING_OUTBOUND_LAST_DATE),
        ("芯宏", cfg.XINHONG_OUTBOUND_LAST_DATE),
        ("蓝舸", cfg.LANGEX_OUTBOUND_LAST_DATE),
    ]
    jobs: list[tuple[str, str, bool]] = []
    for label, cursor_key in sources:
        if stale_only and label in ("领星", "芯宏"):
            if verbose:
                print(
                    f"[oversell] {label} 出库跳过（无近期待映射，"
                    f"不拉增量分页）"
                )
            continue
        langex_skip_page = stale_only and label == "蓝舸"
        jobs.append((label, cursor_key, langex_skip_page))

    total_written = 0
    parallel = bool(getattr(cfg, "OUTBOUND_WAREHOUSE_PARALLEL", True))

    def _run_one(job: tuple[str, str, bool]) -> tuple[str, int, Exception | None]:
        from django.db import close_old_connections

        label, cursor_key, langex_skip_page = job
        close_old_connections()
        try:
            n = _refresh_one_outbound_source(
                label,
                cursor_key,
                end=end,
                force_full=force_full,
                lookback_days=lookback_days,
                verbose=verbose,
                langex_skip_page=langex_skip_page,
            )
            return label, int(n), None
        except Exception as exc:
            return label, 0, exc
        finally:
            close_old_connections()

    if parallel and len(jobs) > 1:
        from concurrent.futures import ThreadPoolExecutor, as_completed

        if verbose:
            print(
                f"[oversell] 三仓出库并行拉取 workers={len(jobs)} "
                f"（{'/'.join(j[0] for j in jobs)}）"
            )
        with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
            futures = [pool.submit(_run_one, job) for job in jobs]
            for fut in as_completed(futures):
                label, n, exc = fut.result()
                total_written += n
                if exc is not None and verbose:
                    print(f"⚠️ [oversell] {label} 出库拉取失败，已跳过: {exc}")
    else:
        for job in jobs:
            label, n, exc = _run_one(job)
            total_written += n
            if exc is not None and verbose:
                print(f"⚠️ [oversell] {label} 出库拉取失败，已跳过: {exc}")

    if verbose:
        print(f"[oversell] 三仓出库映射合计写入 {total_written} 条")
    return total_written
