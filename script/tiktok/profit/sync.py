"""按店重算毛利并 upsert 到 ProfitOrder。"""

from __future__ import annotations

import os
import sys
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

_ORDER_DIR = Path(__file__).resolve().parent.parent
_PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(_ORDER_DIR) not in sys.path:
    sys.path.insert(0, str(_ORDER_DIR))
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "multi_platform_project.settings")

from outbound_tracking import normalize_tracking_id  # noqa: E402
from tk_open_api_alliance import get_alliance_order_index_open_api  # noqa: E402

from .engine import (  # noqa: E402
    build_cancelled_profit_row,
    build_unmapped_profit_row,
    build_no_outbound_profit_row,
    calc_profit_row,
    load_purchase_and_headway_price,
    load_sku_weight,
    load_storage_fee_coefficient,
)

def _calc_version() -> str:
    try:
        from profit.formula_settings import load_rates

        return str(load_rates().get("version_label") or "v1")
    except Exception:
        return "v1"


CALC_VERSION = "v1"
# OrderLine 未映射 local_sku：写入 ProfitOrder 但 sales/毛利为 0，聚合时排除
PROFIT_CALC_VERSION_UNMAPPED = "v1-unmapped"
PROFIT_CALC_VERSION_NO_OUTBOUND = "v1-no-outbound"
PROFIT_CALC_VERSIONS_EXCLUDED = frozenset(
    {PROFIT_CALC_VERSION_UNMAPPED, PROFIT_CALC_VERSION_NO_OUTBOUND}
)
PROFIT_TRIGGER_PORTAL = "portal"


def _profit_strict_outbound_match(trigger: str) -> bool:
    """门户毛利核算须出库匹配；防超卖/定时路径有 tracking 即可先算毛利。"""
    return str(trigger or "").strip().lower() == PROFIT_TRIGGER_PORTAL


def _order_has_tracking(order: dict[str, Any]) -> bool:
    from outbound_tracking import normalize_tracking_id

    return bool(normalize_tracking_id(str(order.get("tracking_id") or "")))


def _setup_django() -> None:
    import django

    django.setup()


def _is_cancelled(status: str) -> bool:
    s = (status or "").strip()
    if s in {"CANCELLED", "已取消"}:
        return True
    return s.upper() == "CANCELLED"


def _normalize_tk_order_status(status: str | None) -> str:
    from tk_open_api_orders import map_open_api_status

    return map_open_api_status(status)


def _is_unpaid(status: str) -> bool:
    """未付款：保留订单，销售额/毛利不计入。"""
    s = (status or "").strip()
    if s in {"UNPAID", "ON_HOLD", "待付款", "挂起"}:
        return True
    return s.upper() in {"UNPAID", "ON_HOLD"}


def _order_line_is_mapped(order: dict[str, Any]) -> bool:
    """
    OrderLine 是否已映射本地 SKU。
    仅认 DB 映射结果（order_line_mapped），且 local_sku 须为货盘内真实 SKU（组合须逐段合法）。
    """
    if order.get("order_line_mapped") is not True:
        return False
    try:
        from oversell.sku_alias import is_valid_persisted_local_sku

        hint = str(order.get("local_sku_hint") or order.get("local_sku") or "").strip()
        if hint and is_valid_persisted_local_sku(hint):
            return True
    except Exception:
        pass
    return False


def _order_line_local_is_mapped(local_sku: str) -> bool:
    try:
        from oversell.sku_alias import is_valid_persisted_local_sku

        return is_valid_persisted_local_sku(str(local_sku or "").strip())
    except Exception:
        return bool(str(local_sku or "").strip())


def _order_has_outbound_match(
    order: dict[str, Any], tracking_index: dict[str, dict]
) -> bool:
    """Tracking / 订单号是否在出库索引中命中（未命中 → 出库状态「未匹配」）。"""
    from langex_pack_state import LANGEX_PACK_STATE_UNMATCHED, resolve_langex_pack_state

    state = resolve_langex_pack_state(
        order.get("tracking_id"),
        tracking_index,
        order_id=order.get("main_order_id"),
    )
    return state != LANGEX_PACK_STATE_UNMATCHED


def _tracking_index_from_db() -> dict[str, dict]:
    from oversell_app.models import MapTracking
    from langex_pack_state import warehouse_label_for_source

    has_outbound_qty = any(
        f.name == "outbound_qty" for f in MapTracking._meta.get_fields()
    )
    out: dict[str, dict] = {}
    rows = MapTracking.objects.values_list(
        "tracking_id",
        "local_sku",
        "pack_state",
        "source",
        "outbound_qty" if has_outbound_qty else "pack_state",
        "outbound_warehouse",
    )
    for row in rows:
        tid, local, pack_state, source, outbound_qty, outbound_wh = row
        if not has_outbound_qty:
            outbound_qty = None
        tid_n = normalize_tracking_id(tid)
        if tid_n and local:
            src = source or "db"
            wh_label = warehouse_label_for_source(src)
            if src == "lingxing" and outbound_wh:
                wh_label = outbound_wh
            item: dict[str, Any] = {
                "local_sku": local,
                "warehouse": wh_label,
                "source": src,
                "state": str(pack_state or "").strip(),
                "pack_state": str(pack_state or "").strip(),
            }
            if outbound_qty is not None and int(outbound_qty) > 0:
                item["outbound_qty"] = int(outbound_qty)
            out[tid_n] = item
    return out


def _profit_prep_emit(progress_callback: Any | None, message: str) -> None:
    if not callable(progress_callback):
        return
    try:
        progress_callback({"event": "prep_step", "message": message})
    except Exception:
        pass


def _refresh_partner_warehouse_outbound(
    index: dict[str, dict],
    start_date: str,
    end_date: str,
    *,
    verbose: bool = False,
    should_cancel: Any | None = None,
    progress_callback: Any | None = None,
) -> None:
    """
    毛利重算时刷新芯宏 / 领星出库（含 pack_state），避免 MapTracking 缓存空状态 → 未知。
    芯宏/领星与 oversell 映射任务共用游标，仅增量拉「游标−重叠 ~ 今天」。
    蓝舸仍走 plan_outbound_fetches 缺口逻辑。
    """
    if not start_date or not end_date:
        return
    from datetime import date

    def _abort() -> bool:
        if not callable(should_cancel):
            return False
        try:
            return bool(should_cancel())
        except Exception:
            return False

    profit_start: date | None = None
    profit_end: date | None = None
    try:
        if start_date:
            profit_start = date.fromisoformat(str(start_date)[:10])
        if end_date:
            profit_end = date.fromisoformat(str(end_date)[:10])
    except ValueError:
        profit_start = profit_end = None

    from langex_pack_state import merge_pack_entries_into_index, pack_index_row
    from lingxing_outbound import fetch_lingxing_outbound_index
    from oversell import config as cfg
    from oversell.db import bulk_upsert_tracking_maps, get_cursor, set_cursor
    from oversell.mapper import _date_range_to_datetime, _resolve_outbound_window
    from xinhong_outbound import fetch_xinhong_outbound_index

    end = date.today()
    written_rows: list[dict[str, Any]] = []

    partner_sources: list[tuple[str, str, Any]] = [
        (
            "芯宏",
            cfg.XINHONG_OUTBOUND_LAST_DATE,
            lambda st, et: fetch_xinhong_outbound_index(st, et, verbose=verbose),
        ),
        (
            "领星",
            cfg.LINGXING_OUTBOUND_LAST_DATE,
            lambda st, et: fetch_lingxing_outbound_index(
                st, et, persist_tracking_maps=False, verbose=verbose
            ),
        ),
    ]

    def _fetch_partner(label: str, cursor_key: str, fetcher: Any) -> tuple[str, list, str, Any]:
        from django.db import close_old_connections

        close_old_connections()
        try:
            start_d, end_d, mode = _resolve_outbound_window(
                cursor_key=cursor_key,
                end=end,
                force_full=False,
                lookback_days=None,
            )
            if profit_start and profit_end:
                start_d = max(start_d, profit_start)
                end_d = min(end_d, profit_end, date.today())
            if start_d > end_d:
                return label, [], "skip_range", None
            st, et = _date_range_to_datetime(start_d, end_d)
            last_raw = get_cursor(cursor_key, "")
            try:
                entries = fetcher(st, et)
            except Exception as exc:
                return label, [], "fetch_failed", exc
            return label, entries, mode, (start_d, end_d, last_raw, cursor_key)
        finally:
            close_old_connections()

    partner_jobs = list(partner_sources)
    parallel_partner = bool(getattr(cfg, "OUTBOUND_WAREHOUSE_PARALLEL", True))
    partner_results: list[tuple[str, list, str, Any]] = []

    if parallel_partner and len(partner_jobs) > 1:
        from concurrent.futures import ThreadPoolExecutor, as_completed

        with ThreadPoolExecutor(max_workers=len(partner_jobs)) as pool:
            futs = {
                pool.submit(_fetch_partner, label, cursor_key, fetcher): label
                for label, cursor_key, fetcher in partner_jobs
            }
            for fut in as_completed(futs):
                partner_results.append(fut.result())
    else:
        for label, cursor_key, fetcher in partner_jobs:
            partner_results.append(_fetch_partner(label, cursor_key, fetcher))

    for label, _cursor_key, _fetcher in partner_sources:
        if _abort():
            return
        match = next((r for r in partner_results if r[0] == label), None)
        if not match:
            continue
        _, entries, mode_or_skip, meta = match
        if mode_or_skip == "skip_range":
            if verbose:
                print(f"[profit] {label}出库跳过（与毛利区间无交集）")
            _profit_prep_emit(progress_callback, f"准备出库索引：{label} 与计算区间无交集，已跳过")
            continue
        if mode_or_skip == "fetch_failed":
            if verbose:
                print(f"[profit] {label}出库刷新失败（沿用 MapTracking）: {meta}")
            continue
        start_d, end_d, last_raw, cursor_key = meta
        if verbose:
            print(
                f"[profit] {label}出库{mode_or_skip}: {start_d.isoformat()} ~ {end_d.isoformat()}"
                + (f"（游标={last_raw}）" if last_raw and mode_or_skip == "增量" else "")
            )
        _profit_prep_emit(
            progress_callback,
            f"准备出库索引：{label} {start_d}~{end_d}（{mode_or_skip}）…",
        )
        added = merge_pack_entries_into_index(index, entries, overwrite=True)
        for entry in entries:
            tid = normalize_tracking_id(entry.get("tracking_id"))
            local = str(entry.get("local_sku") or "").strip()
            if not tid or not local:
                continue
            pack_state = str(
                entry.get("pack_state") or entry.get("state") or ""
            ).strip()
            outbound_qty = entry.get("outbound_qty")
            try:
                from langex_pack_state import resolve_outbound_order_no

                outbound_order_no = resolve_outbound_order_no(entry)
            except Exception:
                outbound_order_no = str(
                    entry.get("outbound_order_no")
                    or entry.get("outbound_order_code")
                    or entry.get("pack_code")
                    or ""
                ).strip()
            written_rows.append(
                {
                    "tracking_id": tid,
                    "local_sku": local,
                    "source": str(entry.get("source") or "langex"),
                    "warehouse": str(entry.get("warehouse") or ""),
                    "pack_state": pack_state,
                    "outbound_qty": outbound_qty,
                    "outbound_order_no": outbound_order_no,
                }
            )
            oid = str(entry.get("order_no") or "").strip()
            if oid and oid != tid:
                index[oid] = pack_index_row(entry)
                written_rows.append(
                    {
                        "tracking_id": oid,
                        "local_sku": local,
                        "source": str(entry.get("source") or "langex"),
                        "warehouse": str(entry.get("warehouse") or ""),
                        "pack_state": pack_state,
                        "outbound_qty": outbound_qty,
                        "outbound_order_no": outbound_order_no,
                    }
                )
        if verbose and entries:
            print(f"[profit] {label}出库刷新 {len(entries)} 条，索引新增 {added} 键")
        try:
            set_cursor(cursor_key, end_d.isoformat())
            if verbose:
                print(f"[profit] {label}出库游标 → {end_d.isoformat()}")
        except Exception as exc:
            if verbose:
                print(f"[profit] {label}出库游标写入失败: {exc}")

    if written_rows:
        try:
            n = bulk_upsert_tracking_maps(written_rows)
            if verbose:
                print(f"[profit] 芯宏/领星 MapTracking 回写 {n} 条")
        except Exception as exc:
            if verbose:
                print(f"[profit] 芯宏/领星 MapTracking 回写失败: {exc}")


def _reconcile_langex_jmx_waybills_for_orders(
    index: dict[str, dict],
    orders: list[dict[str, Any]],
    *,
    verbose: bool = False,
    chunk_size: int = 40,
) -> None:
    """
    蓝舸面单号（常见 JMX 前缀）在 MapTracking 误标芯宏时，按 waybillNo 精确纠偏。

    导出/重算的「仓库」来自索引行的 warehouse（由 source 推导），须在芯宏 enrich 之前执行。
    """
    if not orders:
        return
    from langex_open_api import fetch_langex_outbound_entries_by_waybills
    from langex_pack_state import merge_pack_entries_into_index, pack_index_row, warehouse_label_for_source
    from oversell.db import bulk_upsert_tracking_maps

    need: list[str] = []
    seen: set[str] = set()
    for order in orders:
        raw = str(order.get("tracking_id") or "").strip()
        tid = normalize_tracking_id(raw) or raw
        if not tid or not tid.upper().startswith("JMX"):
            continue
        if tid in seen:
            continue
        seen.add(tid)
        row = index.get(tid) or {}
        src = str(row.get("source") or "").strip().lower()
        if src == "langex":
            continue
        need.append(tid)

    if not need:
        return

    written: list[dict[str, Any]] = []
    hits = 0
    for i in range(0, len(need), max(1, int(chunk_size))):
        batch = need[i : i + chunk_size]
        try:
            entries = fetch_langex_outbound_entries_by_waybills(batch, verbose=False)
        except Exception as exc:
            if verbose:
                print(f"[profit] 蓝舸 JMX waybill 纠偏失败: {exc}")
            continue
        for entry in entries:
            entry = dict(entry)
            entry["source"] = "langex"
            entry.setdefault("warehouse", warehouse_label_for_source("langex"))
            merge_pack_entries_into_index(index, [entry], overwrite=True)
            tid = normalize_tracking_id(entry.get("tracking_id"))
            if tid:
                index[tid] = pack_index_row(entry)
            hits += 1
            try:
                from langex_pack_state import resolve_outbound_order_no

                _out_no = resolve_outbound_order_no(entry)
            except Exception:
                _out_no = str(entry.get("outbound_order_no") or entry.get("pack_code") or "").strip()
            written.append(
                {
                    "tracking_id": str(entry.get("tracking_id") or "").strip(),
                    "local_sku": str(entry.get("local_sku") or "").strip(),
                    "source": "langex",
                    "pack_state": str(
                        entry.get("pack_state") or entry.get("state") or ""
                    ).strip()[:32],
                    "outbound_qty": entry.get("outbound_qty"),
                    "outbound_order_no": _out_no,
                }
            )
    if written:
        try:
            bulk_upsert_tracking_maps(written)
        except Exception as exc:
            if verbose:
                print(f"[profit] 蓝舸 JMX MapTracking 回写失败: {exc}")
    if verbose and need:
        print(
            f"[profit] 蓝舸 JMX waybill 纠偏：请求 {len(need)} 单，"
            f"蓝舸命中 {hits}，回写 {len(written)} 条"
        )


def _enrich_xinhong_outbound_for_orders(
    index: dict[str, dict],
    orders: list[dict[str, Any]],
    start_date: str,
    end_date: str,
    *,
    verbose: bool = False,
) -> None:
    """芯宏出库：tracking / 平台单索引命中 + 已映射卖家 SKU → 命名规则件数，不打详情 API。"""
    from outbound_tracking import lookup_outbound_match_for_order, normalize_tracking_id
    from xinhong_outbound import (
        _lookup_seller_mapped_local,
        _ship_qty_from_seller_sku,
    )

    if not orders or not start_date or not end_date:
        return
    need: list[dict[str, str]] = []
    seen: set[str] = set()
    patched_rows: list[dict[str, Any]] = []
    for order in orders:
        oid = str(order.get("main_order_id") or "").strip()
        if not oid or oid in seen:
            continue
        seen.add(oid)
        seller = str(order.get("sku") or order.get("seller_sku") or "").strip()
        shop_id = str(
            order.get("shop_id") or order.get("shop_name") or ""
        ).strip()
        mapped_local = _lookup_seller_mapped_local(seller, shop_id=shop_id)
        match = lookup_outbound_match_for_order(order, index)
        if match and mapped_local:
            match_src = str(match.get("source") or "").strip().lower()
            # 索引命中来自蓝舸/领星时，不得按芯宏逻辑改 source 或覆盖本地 SKU
            if match_src in ("langex", "lingxing"):
                continue
            named_qty = _ship_qty_from_seller_sku(seller)
            cur_qty = int(match.get("outbound_qty") or 0)
            cur_local = str(match.get("local_sku") or "").strip()
            if cur_qty >= named_qty and cur_local == mapped_local:
                continue
            entry = {
                **match,
                "tracking_id": str(order.get("tracking_id") or match.get("tracking_id") or "").strip(),
                "local_sku": mapped_local,
                "outbound_qty": named_qty,
                "source": "xinhong",
                "order_no": oid,
            }
            from langex_pack_state import merge_pack_entries_into_index, pack_index_row

            merge_pack_entries_into_index(index, [entry], overwrite=True)
            index[oid] = pack_index_row(entry)
            tid = normalize_tracking_id(entry.get("tracking_id"))
            if tid:
                index[tid] = pack_index_row(entry)
            for map_tid in (tid, oid):
                if map_tid and mapped_local:
                    patched_rows.append(
                        {
                            "tracking_id": map_tid,
                            "local_sku": mapped_local,
                            "source": "xinhong",
                            "pack_state": str(
                                entry.get("pack_state") or entry.get("state") or ""
                            ).strip(),
                            "outbound_qty": named_qty,
                        }
                    )
            continue
        oq = int((match or {}).get("outbound_qty") or 0)
        if oq > 1:
            continue
        need.append(
            {
                "order_id": oid,
                "seller_sku": seller,
                "shop_id": shop_id,
                "tracking_id": str(order.get("tracking_id") or "").strip(),
            }
        )
    if patched_rows:
        try:
            from oversell.db import bulk_upsert_tracking_maps

            bulk_upsert_tracking_maps(patched_rows)
        except Exception as exc:
            if verbose:
                print(f"[profit] 芯宏已映射 MapTracking 回写失败: {exc}")
    if not need:
        return
    from langex_pack_state import merge_pack_entries_into_index, pack_index_row

    patched_from_index: list[dict[str, Any]] = []
    for hint in need:
        oid = str(hint.get("order_id") or "").strip()
        seller = str(hint.get("seller_sku") or "").strip()
        shop_id = str(hint.get("shop_id") or "").strip()
        order_stub = {
            "main_order_id": oid,
            "tracking_id": hint.get("tracking_id") or "",
            "sku": seller,
            "shop_id": shop_id,
        }
        match = lookup_outbound_match_for_order(order_stub, index)
        if not match:
            continue
        entry = dict(match)
        if not entry.get("order_no"):
            entry["order_no"] = oid
        merge_pack_entries_into_index(index, [entry], overwrite=True)
        if oid:
            index[oid] = pack_index_row(entry)
        tid = normalize_tracking_id(entry.get("tracking_id"))
        if tid:
            index[tid] = pack_index_row(entry)
        local = str(entry.get("local_sku") or "").strip()
        if not local:
            continue
        pack_state = str(entry.get("pack_state") or entry.get("state") or "").strip()
        outbound_qty = entry.get("outbound_qty")
        row_source = str(entry.get("source") or match.get("source") or "xinhong").strip()
        for map_tid in (tid, oid):
            if not map_tid:
                continue
            patched_from_index.append(
                {
                    "tracking_id": map_tid,
                    "local_sku": local,
                    "source": row_source,
                    "warehouse": str(entry.get("warehouse") or ""),
                    "pack_state": pack_state,
                    "outbound_qty": outbound_qty,
                }
            )
    if patched_from_index:
        try:
            from oversell.db import bulk_upsert_tracking_maps

            bulk_upsert_tracking_maps(patched_from_index)
            if verbose:
                print(
                    f"[profit] 芯宏平台单/tracking 本地索引匹配 {len(patched_from_index)} 条"
                )
        except Exception as exc:
            if verbose:
                print(f"[profit] 芯宏平台单 MapTracking 回写失败: {exc}")


def _build_profit_tracking_index(
    start_date: str,
    end_date: str,
    *,
    verbose: bool = False,
    overlap_days: int = 0,
    force_full_outbound: bool = False,
    should_cancel: Any | None = None,
    progress_callback: Any | None = None,
) -> dict[str, dict] | None:
    """
    毛利用出库索引：
    - 始终以 MapTracking 为底（跨次缓存）
    - 相对「已覆盖出库日」只拉缺口；上月已完成单默认 overlap=0
    - 例：已覆盖 6/1–7，再算 6/2–8 → 只拉 6/8
    """
    from oversell.db import bulk_upsert_tracking_maps
    from langex_outbound import fetch_langex_outbound_index

    from .outbound_coverage import expand_coverage, plan_outbound_fetches

    def _abort() -> bool:
        if not callable(should_cancel):
            return False
        try:
            return bool(should_cancel())
        except Exception:
            return False

    _profit_prep_emit(progress_callback, "准备出库索引：加载 MapTracking…")
    index = _tracking_index_from_db()
    _profit_prep_emit(
        progress_callback,
        f"准备出库索引：MapTracking {len(index)} 条，刷新伙伴仓/蓝舸缺口…",
    )
    if not start_date or not end_date:
        return index
    if _abort():
        return None

    _refresh_partner_warehouse_outbound(
        index,
        start_date,
        end_date,
        verbose=verbose,
        should_cancel=should_cancel,
        progress_callback=progress_callback,
    )
    if _abort():
        return None

    plan = plan_outbound_fetches(
        start_date,
        end_date,
        overlap_days=overlap_days,
        force_full=force_full_outbound,
    )
    gaps: list = plan["gaps"] or []
    if plan["skip_fetch"]:
        if verbose:
            cov = plan["covered"]
            cov_txt = (
                ", ".join(f"{a}~{b}" for a, b in cov[:5])
                + ("…" if len(cov) > 5 else "")
                if cov
                else "无"
            )
            print(
                f"[profit] 蓝舸出库缺口为空（已覆盖 {cov_txt}），"
                f"完全复用 MapTracking（{len(index)} 条），跳过蓝舸 API"
            )
        return index

    if verbose:
        gap_txt = ", ".join(f"{a}~{b}" for a, b in gaps)
        print(f"[profit] 蓝舸出库增量拉取缺口: {gap_txt}")

    from langex_pack_state import merge_pack_entries_into_index, pack_lookup_keys

    written_rows: list[dict[str, Any]] = []
    langex_hits = 0
    fetched_ok: list = []
    for gap_i, (gap_start, gap_end) in enumerate(gaps, start=1):
        if _abort():
            return None
        _profit_prep_emit(
            progress_callback,
            f"准备出库索引：蓝舸 {gap_i}/{len(gaps)} "
            f"{gap_start.isoformat()}~{gap_end.isoformat()}…",
        )
        try:
            entries = fetch_langex_outbound_index(
                gap_start.isoformat(),
                gap_end.isoformat(),
                page_workers=20,
                verbose=verbose,
            )
        except Exception as exc:
            if verbose:
                print(f"[profit] 蓝舸出库拉取失败 {gap_start}~{gap_end}: {exc}")
            continue

        for entry in entries:
            pack_state = str(entry.get("state") or entry.get("pack_state") or "").strip()
            langex_hits += merge_pack_entries_into_index(index, [entry])
            tid = ""
            for key in pack_lookup_keys(entry):
                if key and not str(key).isdigit():
                    tid = key
                    break
            if not tid:
                keys = pack_lookup_keys(entry)
                tid = keys[0] if keys else ""
            local = str(entry.get("local_sku") or "").strip()
            if not tid or not local:
                continue
            try:
                from langex_pack_state import resolve_outbound_order_no

                outbound_order_no = resolve_outbound_order_no(entry)
            except Exception:
                outbound_order_no = str(
                    entry.get("outbound_order_no") or entry.get("pack_code") or ""
                ).strip()
            written_rows.append(
                {
                    "tracking_id": tid,
                    "local_sku": local,
                    "source": "langex",
                    "pack_state": pack_state,
                    "outbound_order_no": outbound_order_no,
                }
            )
        # 拉成功即记覆盖：与店铺无关，下一店/下次不再重拉该日
        fetched_ok.append((gap_start, gap_end))
        try:
            expand_coverage([(gap_start, gap_end)])
            if verbose:
                print(f"[profit] 出库覆盖已标记 {gap_start}~{gap_end}")
        except Exception as exc:
            if verbose:
                print(f"[profit] 出库覆盖写入失败（不影响本轮）: {exc}")

    if written_rows:
        try:
            n = bulk_upsert_tracking_maps(written_rows)
            if verbose:
                print(
                    f"[profit] 蓝舸增量命中 {langex_hits}，回写 MapTracking {n}；"
                    f"索引合计 {len(index)}"
                )
        except Exception as exc:
            if verbose:
                print(f"[profit] MapTracking 回写失败（覆盖已记，下次可跳过拉仓）: {exc}")
    elif verbose and fetched_ok:
        print(f"[profit] 缺口区间无出库记录；索引合计 {len(index)}")
    elif verbose:
        print(f"[profit] 未拉取到出库；索引合计 {len(index)}")

    return index


def _learn_seller_maps_from_profits(
    profit_rows: list[dict[str, Any]],
    *,
    shop_id: str,
) -> None:
    """tracking 命中后回写 seller→local，纠正 TK-xxx-2PCS 等错误字典。"""
    from oversell.db import bump_seller_sku_map

    seen: set[tuple[str, str]] = set()
    for row in profit_rows:
        seller = str(row.get("seller_sku") or row.get("sku") or "").strip()
        local = str(row.get("local_sku") or "").strip()
        if not seller or not local or seller == local:
            continue
        key = (seller, local)
        if key in seen:
            continue
        seen.add(key)
        try:
            bump_seller_sku_map(seller, local, shop_id=shop_id)
        except Exception:
            pass


def _shop_timezone_offset(shop_id: str) -> int:
    try:
        from oversell_app.models import Shop

        shop = Shop.objects.filter(pk=shop_id).only("timezone_offset_hours").first()
        if shop is not None:
            return int(shop.timezone_offset_hours)
    except Exception:
        pass
    return -6


def _db_order_enrichment(
    shop_id: str,
    start_date: str,
    end_date: str,
) -> dict[str, dict[str, Any]]:
    """按 order_id 汇总 DB 侧 tracking / local_sku / 已有 payment（若有）。"""
    from oversell_app.models import OrderLine

    qs = OrderLine.objects.filter(shop_id=shop_id)
    if start_date:
        qs = qs.filter(create_date__gte=start_date)
    if end_date:
        qs = qs.filter(create_date__lte=end_date)
    qs = qs.order_by("order_id", "line_key")

    by_order: dict[str, list[Any]] = defaultdict(list)
    for row in qs:
        by_order[row.order_id].append(row)

    out: dict[str, dict[str, Any]] = {}
    for order_id, lines in by_order.items():
        origin = None
        discount = None
        tracking = ""
        local_sku = ""
        for l in lines:
            if origin is None and l.origin_sale_price_mxn is not None:
                origin = float(l.origin_sale_price_mxn)
            if discount is None and l.seller_discount_mxn is not None:
                discount = float(l.seller_discount_mxn)
            if not tracking:
                t = normalize_tracking_id(l.tracking_id)
                if t:
                    tracking = t
            if not local_sku and l.local_sku:
                local_sku = str(l.local_sku)
        mapped = any(
            _order_line_local_is_mapped(str(l.local_sku or "")) for l in lines
        )
        out[order_id] = {
            "origin": origin,
            "discount": discount,
            "tracking": tracking,
            "local_sku": local_sku,
            "order_line_mapped": mapped,
            "lines": lines,
        }
    return out


def _attach_local_sku_fallbacks(
    orders: list[dict[str, Any]],
    *,
    shop_id: str,
) -> None:
    """为订单补 local_sku_hint / seller_sku_map_local，供毛利解析。"""
    from oversell.db import load_seller_sku_dict

    seller_map = load_seller_sku_dict(shop_id=shop_id)
    # 无店级映射时再试全局（兼容旧数据）
    if not seller_map:
        seller_map = load_seller_sku_dict(shop_id=None)

    for o in orders:
        seller = str(o.get("sku") or o.get("seller_sku") or "").strip()
        if seller and seller in seller_map:
            o["seller_sku_map_local"] = seller_map[seller]
        hint = str(o.get("local_sku_hint") or "").strip()
        if not hint and seller and seller in seller_map:
            o["local_sku_hint"] = seller_map[seller]


def _orders_from_db(
    shop_id: str,
    start_date: str,
    end_date: str,
) -> list[dict[str, Any]]:
    """
    从 OrderLine 聚合为订单级扁平结构（对齐 flatten_open_api_order）。
    金额：优先订单行上的 origin/discount；多行时取首行非空金额。
    注意：历史行若未写入 payment，金额会为 0 —— 重算应优先走 Open API。
    """
    enrichment = _db_order_enrichment(shop_id, start_date, end_date)
    flat: list[dict[str, Any]] = []
    for order_id, info in enrichment.items():
        lines = info["lines"]
        first = lines[0]
        qty = sum(int(l.qty or 1) for l in lines)
        flat.append(
            {
                "shop_name": shop_id,
                "main_order_id": order_id,
                "sku": str(first.seller_sku or ""),
                "quantity": qty if qty > 0 else 1,
                "main_order_origin_sale_price": float(info["origin"] or 0.0),
                "seller_discount_total": float(info["discount"] or 0.0),
                "create_time": first.paid_at or first.create_date or "",
                "create_date": first.create_date or "",
                "product_name": first.product_name or "",
                "tracking_id": info["tracking"] or "暂无订单",
                "order_status": _normalize_tk_order_status(first.status or ""),
                "weight_kg": 0.0,
                "image_url": "",
                "local_sku_hint": info["local_sku"],
                "order_line_mapped": bool(info.get("order_line_mapped")),
            }
        )
    _attach_local_sku_fallbacks(flat, shop_id=shop_id)
    return flat


def _orders_from_open_api(
    shop_id: str,
    start_date: str,
    end_date: str,
    *,
    verbose: bool = True,
) -> list[dict[str, Any]]:
    """
    与 Excel 毛利脚本一致：Open API 拉单 + payment 金额。
    再用 DB OrderLine 补 tracking / local_sku（若 API 侧暂无）。
    """
    from transfer_time import generate_tiktok_time_range
    from tk_open_api_orders import flatten_open_api_order, get_all_orders_open_api

    tz_off = _shop_timezone_offset(shop_id)
    time_range = generate_tiktok_time_range(start_date, end_date, utc_offset_hours=tz_off)
    if verbose:
        print(f"[profit] Open API 拉单 shop={shop_id} {start_date}~{end_date}")
    raw = get_all_orders_open_api(
        time_range,
        shop_label=shop_id,
        shop_id=shop_id,
        page_size=50,
        print_result=verbose,
    )
    flat = [flatten_open_api_order(item, shop_id) for item in raw]
    for o in flat:
        o["create_date"] = _normalize_create_date(str(o.get("create_time") or ""))

    enrichment = _db_order_enrichment(shop_id, start_date, end_date)
    for o in flat:
        oid = str(o.get("main_order_id") or "")
        info = enrichment.get(oid)
        if not info:
            continue
        # tracking：API 可能是「暂无订单」，优先用 DB 已映射的运单
        api_tid = normalize_tracking_id(o.get("tracking_id"))
        if info["tracking"] and not api_tid:
            o["tracking_id"] = info["tracking"]
        if info["local_sku"]:
            o["local_sku_hint"] = info["local_sku"]
        o["order_line_mapped"] = bool(info.get("order_line_mapped"))
    for o in flat:
        if "order_line_mapped" not in o:
            o["order_line_mapped"] = False
    _attach_local_sku_fallbacks(flat, shop_id=shop_id)
    return flat


def _backfill_orderline_payment(shop_id: str, orders: list[dict[str, Any]]) -> int:
    """把 Open API 金额写回 OrderLine，供后续 DB 侧复用。"""
    from django.utils import timezone
    from oversell_app.models import OrderLine

    by_id = {
        str(o.get("main_order_id") or ""): o
        for o in orders
        if o.get("main_order_id")
    }
    if not by_id:
        return 0
    qs = list(
        OrderLine.objects.filter(shop_id=shop_id, order_id__in=list(by_id.keys()))
    )
    now = timezone.now()
    to_update: list[Any] = []
    for row in qs:
        src = by_id.get(row.order_id)
        if not src:
            continue
        origin = float(src.get("main_order_origin_sale_price") or 0)
        discount = float(src.get("seller_discount_total") or 0)
        changed = False
        if row.origin_sale_price_mxn != origin:
            row.origin_sale_price_mxn = origin
            changed = True
        if row.seller_discount_mxn != discount:
            row.seller_discount_mxn = discount
            changed = True
        if changed:
            row.updated_at = now
            to_update.append(row)
    if to_update:
        OrderLine.objects.bulk_update(
            to_update,
            fields=["origin_sale_price_mxn", "seller_discount_mxn", "updated_at"],
            batch_size=500,
        )
    return len(to_update)


def _normalize_create_date(create_time: str, create_date: str = "") -> str:
    """统一为 YYYY-MM-DD，避免 format_ts 产出的 2026/7/18 截断成 2026-7-18 。"""
    raw = (create_date or create_time or "").strip()
    if not raw:
        return ""
    # 取日期段
    date_part = raw.split()[0].replace("/", "-")
    try:
        parts = date_part.split("-")
        if len(parts) == 3:
            y, m, d = int(parts[0]), int(parts[1]), int(parts[2])
            return f"{y:04d}-{m:02d}-{d:02d}"
    except (TypeError, ValueError):
        pass
    return date_part[:10]


def _row_to_profit_fields(row: dict[str, Any], shop_id: str) -> dict[str, Any]:
    create_time = str(row.get("create_time") or "")
    create_date = _normalize_create_date(
        create_time, str(row.get("create_date") or "")
    )
    return {
        "shop_id": shop_id,
        "order_id": str(row.get("main_order_id") or ""),
        "seller_sku": str(row.get("seller_sku") or row.get("sku") or ""),
        "local_sku": str(row.get("local_sku") or ""),
        "cost_parts": str(row.get("cost_parts") or "")[:512],
        "qty": int(
            row.get("physical_qty") or row.get("quantity") or 1
        ),
        "status": _normalize_tk_order_status(str(row.get("order_status") or "")),
        "create_time": create_time,
        "create_date": create_date,
        "tracking_id": str(row.get("tracking_id") or ""),
        "product_name": str(row.get("product_name") or "")[:512],
        "warehouse": str(row.get("海外仓") or ""),
        "langex_pack_state": str(row.get("langex_pack_state") or ""),
        "outbound_order_number": str(row.get("outbound_order_number") or "")[:128],
        "origin_sale_price_mxn": float(row.get("main_order_origin_sale_price") or 0),
        "seller_discount_mxn": float(row.get("seller_discount_total") or 0),
        "net_sales_mxn": float(row.get("net_sales_mxn") or 0),
        "sales": float(row.get("sales") or 0),
        "refund": float(row.get("refund") or 0),
        "platform_commission": float(row.get("platform_commission") or 0),
        "influencer_commission": float(row.get("influencer_commission") or 0),
        "influencer_ad_commission": float(row.get("influencer_ad_commission") or 0),
        "last_mile_fee": float(row.get("last_mile_fee") or 0),
        "last_mile_extra_fee": float(row.get("last_mile_extra_fee") or 0),
        "iva_tax": float(row.get("iva_tax") or 0),
        "isr_tax": float(row.get("isr_tax") or 0),
        "platform_net_receipt": float(row.get("platform_net_receipt") or 0),
        "ad_fee": float(row.get("ad_fee") or 0),
        "warehouse_op_fee": float(row.get("warehouse_op_fee") or 0),
        "warehouse_storage_fee": float(row.get("warehouse_storage_fee") or 0),
        "purchase_cost_total": float(row.get("purchase_cost_total") or 0),
        "headway_cost_total": float(row.get("headway_cost_total") or 0),
        "gross_profit": float(row.get("gross_profit") or 0),
        "calc_version": str(row.get("calc_version") or _calc_version()),
    }


def bulk_upsert_profit_orders(rows: list[dict[str, Any]]) -> int:
    if not rows:
        return 0
    from django.utils import timezone
    from oversell_app.models import ProfitOrder

    now = timezone.now()
    keys = [(r["shop_id"], r["order_id"]) for r in rows]
    existing = {
        (o.shop_id, o.order_id): o
        for o in ProfitOrder.objects.filter(
            shop_id__in={k[0] for k in keys},
            order_id__in={k[1] for k in keys},
        )
    }
    to_create: list[ProfitOrder] = []
    to_update: list[ProfitOrder] = []
    has_outbound_order_number = any(
        f.name == "outbound_order_number" for f in ProfitOrder._meta.get_fields()
    )
    update_fields = [
        "seller_sku",
        "local_sku",
        "cost_parts",
        "qty",
        "status",
        "create_time",
        "create_date",
        "tracking_id",
        "product_name",
        "warehouse",
        "langex_pack_state",
        "origin_sale_price_mxn",
        "seller_discount_mxn",
        "net_sales_mxn",
        "sales",
        "refund",
        "platform_commission",
        "influencer_commission",
        "influencer_ad_commission",
        "last_mile_fee",
        "last_mile_extra_fee",
        "iva_tax",
        "isr_tax",
        "platform_net_receipt",
        "ad_fee",
        "warehouse_op_fee",
        "warehouse_storage_fee",
        "purchase_cost_total",
        "headway_cost_total",
        "gross_profit",
        "calc_version",
        "computed_at",
        "updated_at",
    ]
    if has_outbound_order_number:
        update_fields.insert(update_fields.index("langex_pack_state"), "outbound_order_number")
    for r in rows:
        key = (r["shop_id"], r["order_id"])
        payload = {**r, "computed_at": now, "updated_at": now}
        if not has_outbound_order_number:
            payload.pop("outbound_order_number", None)
        obj = existing.get(key)
        if obj is None:
            to_create.append(ProfitOrder(**payload))
            continue
        for f in update_fields:
            setattr(obj, f, payload[f])
        to_update.append(obj)
    if to_create:
        ProfitOrder.objects.bulk_create(to_create, batch_size=500)
    if to_update:
        ProfitOrder.objects.bulk_update(to_update, fields=update_fields, batch_size=500)
    return len(rows)


def recompute_shop_profit(
    shop_id: str,
    start_date: str,
    end_date: str,
    *,
    fetch_alliance: bool = True,
    use_open_api: bool = True,
    verbose: bool = True,
    tracking_index: dict[str, dict] | None = None,
    purchase_price: dict[str, float] | None = None,
    headway_price: dict[str, float] | None = None,
    sku_weight_map: dict[str, float] | None = None,
    storage_coeff: dict[str, float] | None = None,
    force_full_outbound: bool = False,
    trigger: str = "realtime",
    portal_job_id: int | None = None,
) -> dict[str, Any]:
    """
    重算毛利并写入 ProfitOrder。

    默认从 Open API 拉单（含 payment），与 Excel 版 tk_profit_calc 一致。
    历史 OrderLine 若无 origin_sale_price，仅用 DB 会导致销售额=0，
    毛利≈ -warehouse_op_fee_cny（默认约 -3.92），看起来像「全是仓操作费」。
    多店并发时可传入共享的 tracking_index / 成本表，避免重复拉蓝舸。
    蓝舸出库按已覆盖日期增量拉取（上月已完成单无 overlap）；force_full_outbound 可强制重拉。
    """
    _setup_django()

    if not start_date or not end_date:
        end = datetime.now().date()
        start = end - timedelta(days=14)
        start_date = start.isoformat()
        end_date = end.isoformat()

    source = "db"
    orders: list[dict[str, Any]] = []
    if use_open_api:
        try:
            orders = _orders_from_open_api(
                shop_id, start_date, end_date, verbose=verbose
            )
            source = "open_api"
            backfilled = _backfill_orderline_payment(shop_id, orders)
            if verbose and backfilled:
                print(f"[profit] 已回填 OrderLine payment {backfilled} 行")
        except Exception as e:
            if verbose:
                print(f"[profit] Open API 拉单失败，回退 DB: {e}")
            orders = []

    if not orders:
        orders = _orders_from_db(shop_id, start_date, end_date)
        source = "db"
        missing_pay = sum(
            1
            for o in orders
            if float(o.get("main_order_origin_sale_price") or 0) <= 0
            and not _is_cancelled(str(o.get("order_status")))
        )
        if missing_pay and verbose:
            print(
                f"[profit] 警告: DB 中 {missing_pay} 笔有效单无销售额，"
                "毛利会接近 -仓操作费；请用 Open API 重算或重新 ingest 订单"
            )

    if verbose:
        print(
            f"[profit] shop={shop_id} 订单 {len(orders)} 条 "
            f"({start_date}~{end_date}) source={source}"
        )

    if tracking_index is None:
        tracking_index = _build_profit_tracking_index(
            start_date,
            end_date,
            verbose=verbose,
            overlap_days=0,
            force_full_outbound=force_full_outbound,
        )
    if storage_coeff is None:
        storage_coeff = load_storage_fee_coefficient()
    if purchase_price is None or headway_price is None:
        purchase_price, headway_price = load_purchase_and_headway_price()
    if sku_weight_map is None:
        sku_weight_map = load_sku_weight()
    refund_rate_ctx = None
    try:
        from profit.refund_rate_catalog import build_refund_rate_context

        refund_rate_ctx = build_refund_rate_context()
    except Exception:
        refund_rate_ctx = None
        if verbose:
            print(
                f"[profit] shop={shop_id} 成本表 SKU={len(purchase_price)} "
                f"重量表={len(sku_weight_map)} tracking索引={len(tracking_index)}"
                + (
                    f" 退货率月={getattr(refund_rate_ctx.get('latest_month'), 'label', '') or '默认'}"
                    if refund_rate_ctx
                    else ""
                )
            )

    for o in orders:
        o.setdefault("shop_id", shop_id)

    _reconcile_langex_jmx_waybills_for_orders(
        tracking_index,
        orders,
        verbose=verbose,
    )
    _enrich_xinhong_outbound_for_orders(
        tracking_index,
        orders,
        start_date,
        end_date,
        verbose=verbose,
    )

    alliance: dict[str, dict] = {}
    if fetch_alliance:
        active_ids = [
            o["main_order_id"]
            for o in orders
            if o.get("main_order_id") and not _is_cancelled(str(o.get("order_status")))
        ]
        if active_ids:
            try:
                alliance = get_alliance_order_index_open_api(
                    active_ids, shop_id=shop_id
                )
            except Exception as e:
                if verbose:
                    print(f"[profit] 联盟佣金拉取失败，按 0 处理: {e}")
                alliance = {}

    profit_rows: list[dict[str, Any]] = []
    cancelled = 0
    unmapped = 0
    no_outbound = 0
    tracking_only = 0
    strict_outbound = _profit_strict_outbound_match(trigger)

    # 店铺级佣金 / 账号费（优先于全局公式佣金率）
    shop_commission_rate: float | None = None
    account_fee_total = 0.0
    try:
        from oversell_app.models import Shop

        shop_obj = Shop.objects.filter(pk=shop_id).first()
        if shop_obj is not None:
            shop_commission_rate = shop_obj.effective_shop_commission_rate(
                as_of=end_date
            )
            if shop_obj.need_account_fee and float(shop_obj.account_fee_cny or 0) > 0:
                account_fee_total = float(shop_obj.account_fee_cny)
            if verbose:
                print(
                    f"[profit] shop={shop_id} 佣金率={shop_commission_rate} "
                    f"(exempt={shop_obj.is_commission_exempt(as_of=end_date)}) "
                    f"账号费={'开' if shop_obj.need_account_fee else '关'}"
                    f"/{account_fee_total}"
                )
    except Exception as e:
        if verbose:
            print(f"[profit] 读取店铺经营配置失败，回落全局公式: {e}")

    for order in orders:
        st = str(order.get("order_status") or "")
        if _is_cancelled(st):
            cancelled += 1
            profit_rows.append(build_cancelled_profit_row(order, tracking_index))
        elif _is_unpaid(st):
            # 与取消单同样置零金额，但保留未付款状态
            profit_rows.append(build_cancelled_profit_row(order, tracking_index))
        elif not _order_line_is_mapped(order):
            unmapped += 1
            profit_rows.append(build_unmapped_profit_row(order, tracking_index))
        elif not _order_has_outbound_match(order, tracking_index):
            if not strict_outbound and _order_has_tracking(order):
                tracking_only += 1
                profit_rows.append(
                    calc_profit_row(
                        order,
                        alliance,
                        storage_coeff,
                        purchase_price,
                        headway_price,
                        sku_weight_map,
                        tracking_index,
                        platform_commission_rate=shop_commission_rate,
                        refund_rate_ctx=refund_rate_ctx,
                    )
                )
            else:
                no_outbound += 1
                profit_rows.append(build_no_outbound_profit_row(order, tracking_index))
        else:
            profit_rows.append(
                calc_profit_row(
                    order,
                    alliance,
                    storage_coeff,
                    purchase_price,
                    headway_price,
                    sku_weight_map,
                    tracking_index,
                    platform_commission_rate=shop_commission_rate,
                    refund_rate_ctx=refund_rate_ctx,
                )
            )

    # 账号费：均摊到已付款且出库可计入的有效单（未付款/取消/已作废/未提交不摊）
    if account_fee_total > 0:
        from langex_pack_state import is_langex_pack_counted, resolve_langex_pack_state

        active_rows = [
            r
            for r in profit_rows
            if not _is_cancelled(str(r.get("order_status")))
            and not _is_unpaid(str(r.get("order_status")))
            and _order_line_is_mapped(r)
            and is_langex_pack_counted(
                r.get("langex_pack_state")
                or resolve_langex_pack_state(
                    r.get("tracking_id"),
                    tracking_index,
                    order_id=r.get("main_order_id"),
                )
            )
        ]
        n = max(1, len(active_rows))
        share = account_fee_total / n
        for r in active_rows:
            r["account_fee"] = round(share, 4)
            r["gross_profit"] = round(float(r.get("gross_profit") or 0) - share, 4)

    payload = [_row_to_profit_fields(r, shop_id) for r in profit_rows if r.get("main_order_id")]
    written = bulk_upsert_profit_orders(payload)
    _learn_seller_maps_from_profits(profit_rows, shop_id=shop_id)
    from langex_pack_state import is_langex_pack_counted

    counted = [
        r
        for r in payload
        if str(r.get("calc_version") or "") not in PROFIT_CALC_VERSIONS_EXCLUDED
        and is_langex_pack_counted(r.get("langex_pack_state"))
        and not _is_cancelled(str(r.get("status") or ""))
        and not _is_unpaid(str(r.get("status") or ""))
    ]
    profit_sum = sum(float(r.get("gross_profit") or 0) for r in counted)
    sales_sum = sum(float(r.get("net_sales_mxn") or 0) for r in counted)
    active_count = max(0, len(payload) - int(cancelled))
    _upsert_compute_run(
        shop_id=shop_id,
        start_date=start_date,
        end_date=end_date,
        order_count=len(payload),
        active_order_count=active_count,
        cancelled_count=int(cancelled),
        profit_sum=profit_sum,
        sales_sum=sales_sum,
        source=str(source or ""),
        trigger=str(trigger or "realtime"),
        portal_job_id=portal_job_id,
    )
    if verbose:
        extra = (
            f"，tracking先算 {tracking_only}" if tracking_only else ""
        )
        print(
            f"[profit] 写入 {written} 条（取消 {cancelled}，未映射 {unmapped}，"
            f"出库未匹配 {no_outbound}{extra}），"
            f"净销售合计 {sales_sum:.2f} MXN，毛利合计 {profit_sum:.2f}"
            + (
                f" [模式={'门户严格' if strict_outbound else '防超卖/定时'}]"
                if strict_outbound or tracking_only
                else ""
            )
        )
    return {
        "total": len(payload),
        "cancelled": cancelled,
        "unmapped": unmapped,
        "no_outbound": no_outbound,
        "tracking_only": tracking_only,
        "strict_outbound": strict_outbound,
        "written": written,
        "profit_sum": round(profit_sum, 4),
        "sales_sum": round(sales_sum, 4),
        "source": source,
        "trigger": str(trigger or "realtime"),
        "start_date": start_date,
        "end_date": end_date,
        "shop_id": shop_id,
    }


def recompute_many_shops(
    shop_ids: list[str],
    start_date: str,
    end_date: str,
    *,
    fetch_alliance: bool = True,
    use_open_api: bool = True,
    max_workers: int = 6,
    verbose: bool = True,
    force_full_outbound: bool = False,
    trigger: str = "realtime",
    progress_callback: Any | None = None,
    should_cancel: Any | None = None,
    portal_job_id: int | None = None,
) -> dict[str, Any]:
    """
    多店毛利核算；蓝舸出库与成本表只拉一次（出库按日期缺口增量）。

    progress_callback(event) 可选，event 形如:
      {"event":"shop_start"|"shop_done"|"cancelled", "shop_id", "index", "total", "result"?}
    should_cancel() -> bool：为 True 时在店与店之间停止（已完成店保留）。
    """
    from concurrent.futures import ThreadPoolExecutor, as_completed
    from threading import Lock

    from django.db import close_old_connections

    _setup_django()
    shop_ids = [str(s).strip() for s in shop_ids if str(s).strip()]
    if not shop_ids:
        return {
            "ok": False,
            "items": [],
            "shop_count": 0,
            "written": 0,
            "profit_sum": 0.0,
            "sales_sum": 0.0,
            "start_date": start_date,
            "end_date": end_date,
            "error": "no shops",
            "cancelled": False,
        }

    if verbose:
        print(f"[profit] 多店并发计算 shops={len(shop_ids)} {start_date}~{end_date}")

    purchase_price, headway_price = load_purchase_and_headway_price()
    sku_weight_map = load_sku_weight()
    storage_coeff = load_storage_fee_coefficient()
    refund_rate_ctx = None
    try:
        from profit.refund_rate_catalog import build_refund_rate_context

        refund_rate_ctx = build_refund_rate_context()
    except Exception:
        refund_rate_ctx = None

    def _one(sid: str) -> dict[str, Any]:
        close_old_connections()
        try:
            return recompute_shop_profit(
                sid,
                start_date,
                end_date,
                fetch_alliance=fetch_alliance,
                use_open_api=use_open_api,
                verbose=verbose,
                tracking_index=tracking_index,
                purchase_price=purchase_price,
                headway_price=headway_price,
                sku_weight_map=sku_weight_map,
                storage_coeff=storage_coeff,
                force_full_outbound=force_full_outbound,
                trigger=trigger,
                portal_job_id=portal_job_id,
            )
        except Exception as exc:
            return {
                "shop_id": sid,
                "ok": False,
                "error": str(exc),
                "written": 0,
                "profit_sum": 0.0,
                "sales_sum": 0.0,
                "start_date": start_date,
                "end_date": end_date,
            }
        finally:
            close_old_connections()

    items: list[dict[str, Any]] = []
    workers = max(1, min(int(max_workers), len(shop_ids)))
    cancelled = False
    cb_lock = Lock()
    done_idx = {"n": 0}

    def _emit(event: dict[str, Any]) -> None:
        if not callable(progress_callback):
            return
        try:
            progress_callback(event)
        except Exception:
            pass

    def _cancelled() -> bool:
        if not callable(should_cancel):
            return False
        try:
            return bool(should_cancel())
        except Exception:
            return False

    def _return_cancelled_early() -> dict[str, Any]:
        _emit(
            {
                "event": "cancelled",
                "shop_id": "",
                "index": 0,
                "total": len(shop_ids),
            }
        )
        return {
            "ok": False,
            "items": [],
            "shop_count": len(shop_ids),
            "workers": 0,
            "written": 0,
            "profit_sum": 0.0,
            "sales_sum": 0.0,
            "start_date": start_date,
            "end_date": end_date,
            "failed_count": 0,
            "cancelled": True,
            "done_count": 0,
        }

    _emit(
        {
            "event": "prep_start",
            "shop_id": "",
            "index": 0,
            "total": len(shop_ids),
        }
    )
    if _cancelled():
        return _return_cancelled_early()

    # 共享资源（线程只读）：蓝舸只按缺口拉一次
    tracking_index = _build_profit_tracking_index(
        start_date,
        end_date,
        verbose=verbose,
        overlap_days=0,
        force_full_outbound=force_full_outbound,
        should_cancel=should_cancel,
        progress_callback=progress_callback,
    )
    if tracking_index is None or _cancelled():
        return _return_cancelled_early()

    # 顺序提交 + 有限并发：便于取消与进度；as_completed 回收结果
    with ThreadPoolExecutor(max_workers=workers) as pool:
        pending: dict[Any, str] = {}
        submit_i = 0
        while submit_i < len(shop_ids) or pending:
            if _cancelled():
                cancelled = True
                # 不再提交新店；等待已在飞的任务结束
                while pending:
                    fut = next(iter(pending))
                    sid = pending.pop(fut)
                    result = fut.result()
                    items.append(result)
                    done_idx["n"] += 1
                    _emit(
                        {
                            "event": "shop_done",
                            "shop_id": sid,
                            "index": done_idx["n"],
                            "total": len(shop_ids),
                            "result": result,
                        }
                    )
                break

            while submit_i < len(shop_ids) and len(pending) < workers:
                if _cancelled():
                    break
                sid = shop_ids[submit_i]
                submit_i += 1
                _emit(
                    {
                        "event": "shop_start",
                        "shop_id": sid,
                        "index": submit_i,
                        "total": len(shop_ids),
                    }
                )
                pending[pool.submit(_one, sid)] = sid

            if not pending:
                break

            # 等任意一个完成
            for fut in as_completed(list(pending.keys()), timeout=None):
                sid = pending.pop(fut)
                result = fut.result()
                items.append(result)
                with cb_lock:
                    done_idx["n"] += 1
                    n = done_idx["n"]
                _emit(
                    {
                        "event": "shop_done",
                        "shop_id": sid,
                        "index": n,
                        "total": len(shop_ids),
                        "result": result,
                    }
                )
                break  # 回到外层检查取消并继续提交

    if cancelled:
        _emit(
            {
                "event": "cancelled",
                "shop_id": "",
                "index": done_idx["n"],
                "total": len(shop_ids),
            }
        )

    items.sort(key=lambda x: str(x.get("shop_id") or ""))
    written = sum(int(i.get("written") or 0) for i in items)
    profit_sum = sum(float(i.get("profit_sum") or 0) for i in items)
    sales_sum = sum(float(i.get("sales_sum") or 0) for i in items)
    failed = [i for i in items if i.get("error") or i.get("ok") is False]
    return {
        "ok": (not failed) and (not cancelled),
        "items": items,
        "shop_count": len(shop_ids),
        "workers": workers,
        "written": written,
        "profit_sum": round(profit_sum, 4),
        "sales_sum": round(sales_sum, 4),
        "start_date": start_date,
        "end_date": end_date,
        "failed_count": len(failed),
        "cancelled": cancelled,
        "done_count": len(items),
    }


def _upsert_compute_run(
    *,
    shop_id: str,
    start_date: str,
    end_date: str,
    order_count: int,
    active_order_count: int,
    cancelled_count: int,
    profit_sum: float,
    sales_sum: float,
    source: str,
    trigger: str = "realtime",
    portal_job_id: int | None = None,
) -> None:
    from django.utils import timezone

    from oversell_app.models import ProfitComputeRun

    now = timezone.now()
    trig = str(trigger or ProfitComputeRun.TRIGGER_REALTIME).strip() or (
        ProfitComputeRun.TRIGGER_REALTIME
    )
    defaults: dict[str, Any] = {
        "order_count": order_count,
        "active_order_count": active_order_count,
        "cancelled_count": cancelled_count,
        "profit_sum": round(float(profit_sum), 4),
        "sales_sum": round(float(sales_sum), 4),
        "source": source or "",
        "calc_version": _calc_version(),
        "computed_at": now,
        "updated_at": now,
    }
    if portal_job_id is not None:
        defaults["portal_job_id"] = int(portal_job_id)
    ProfitComputeRun.objects.update_or_create(
        shop_id=shop_id,
        start_date=start_date,
        end_date=end_date,
        trigger=trig,
        defaults=defaults,
    )


# 防超卖后置毛利：仅墨西哥「今日」，与防超卖同频
AFTER_OVERSELL_LOOKBACK_DAYS = 1
# 每轮啃缺口最大的 N 家店；与并发对齐（workers 不会超过本轮店铺数）
AFTER_OVERSELL_BATCH_SHOPS = 30
AFTER_OVERSELL_MAX_WORKERS = 30
# 实时路径默认不拉联盟（门户「计算毛利」仍会拉）；极大缩短单店耗时
AFTER_OVERSELL_FETCH_ALLIANCE = False
# OrderLine 比 ProfitOrder 多出至少这么多单才视为「需要刷新」（小缺口跳过，减轮询耗时）
AFTER_OVERSELL_GAP_THRESHOLD = 3


def shops_needing_today_profit_refresh(
    shop_ids: list[str],
    day: str,
    *,
    gap_threshold: int = AFTER_OVERSELL_GAP_THRESHOLD,
) -> list[tuple[str, int, int]]:
    """
    返回需要刷新今日毛利的店铺，按缺口降序。
    每项: (shop_id, missing_count, orderline_orders)
    """
    _setup_django()
    from django.db.models import Count
    from oversell_app.models import OrderLine, ProfitOrder

    ids = [str(s).strip() for s in shop_ids if str(s).strip()]
    if not ids or not day:
        return []
    cancelled = ("CANCELLED", "已取消")
    ol_map = {
        str(r["shop_id"]): int(r["n"] or 0)
        for r in (
            OrderLine.objects.filter(shop_id__in=ids, create_date=day)
            .exclude(status__in=cancelled)
            .values("shop_id")
            .annotate(n=Count("order_id", distinct=True))
        )
    }
    po_map = {
        str(r["shop_id"]): int(r["n"] or 0)
        for r in (
            ProfitOrder.objects.filter(shop_id__in=ids, create_date=day)
            .values("shop_id")
            .annotate(n=Count("id"))
        )
    }
    thr = max(1, int(gap_threshold or 1))
    need: list[tuple[str, int, int]] = []
    for sid in ids:
        orders = int(ol_map.get(sid, 0))
        profits = int(po_map.get(sid, 0))
        missing = orders - profits
        if orders > 0 and missing >= thr:
            need.append((sid, missing, orders))
    need.sort(key=lambda x: (-x[1], -x[2], x[0]))
    return need


def recompute_after_oversell(
    shop_ids: list[str] | None = None,
    *,
    lookback_days: int = AFTER_OVERSELL_LOOKBACK_DAYS,
    verbose: bool = True,
    batch_shops: int = AFTER_OVERSELL_BATCH_SHOPS,
    fetch_alliance: bool | None = None,
    max_workers: int = AFTER_OVERSELL_MAX_WORKERS,
    progress_callback: Any | None = None,
) -> dict[str, Any]:
    """
    防超卖一轮结束后增量毛利：复用 OrderLine / MapTracking，不重复拉 TikTok 订单。

    策略（修复「一轮全店拖十几小时、早算的店再也刷不到」）：
    - 只重算「今日 OrderLine 明显多于 ProfitOrder」的店
    - 每轮最多 batch_shops 家，下一轮防超卖继续啃缺口
    - 默认不拉联盟佣金（快）；完整佣金仍可由门户计算补齐
    """
    from datetime import date, timedelta

    from oversell_app.models import Shop

    _setup_django()
    days = max(1, int(lookback_days or AFTER_OVERSELL_LOOKBACK_DAYS))
    end_d = date.today()
    try:
        from datetime import datetime
        from zoneinfo import ZoneInfo

        end_d = datetime.now(ZoneInfo("America/Mexico_City")).date()
    except Exception:
        pass
    start_d = end_d - timedelta(days=days - 1)
    start_date = start_d.isoformat()
    end_date = end_d.isoformat()

    if shop_ids is None:
        shop_ids = list(
            Shop.objects.filter(enabled=True, platform="tiktok")
            .order_by("shop_id")
            .values_list("shop_id", flat=True)
        )
    shop_ids = [str(s).strip() for s in shop_ids if str(s).strip()]
    if not shop_ids:
        return {
            "ok": True,
            "skipped": True,
            "reason": "no_shops",
            "start_date": start_date,
            "end_date": end_date,
        }

    need = shops_needing_today_profit_refresh(shop_ids, end_date)
    if not need:
        if verbose:
            print(f"[profit] 防超卖后置毛利：今日无缺口，跳过 {end_date}")
        return {
            "ok": True,
            "skipped": True,
            "reason": "all_fresh",
            "start_date": start_date,
            "end_date": end_date,
            "pending_shops": 0,
            "batch_shops": [],
        }

    limit = max(1, int(batch_shops or AFTER_OVERSELL_BATCH_SHOPS))
    batch = [sid for sid, _m, _o in need[:limit]]
    pending_left = max(0, len(need) - len(batch))
    do_alliance = (
        AFTER_OVERSELL_FETCH_ALLIANCE if fetch_alliance is None else bool(fetch_alliance)
    )
    workers = max(1, int(max_workers or AFTER_OVERSELL_MAX_WORKERS))

    if verbose:
        preview = ", ".join(
            f"{sid}(+{m})" for sid, m, _o in need[: min(5, len(need))]
        )
        print(
            f"[profit] 防超卖后置毛利 缺口店={len(need)} 本轮={len(batch)} "
            f"pending={pending_left} {start_date}~{end_date} "
            f"alliance={'on' if do_alliance else 'off'} "
            f"source=db | 优先: {preview}"
        )

    result = recompute_many_shops(
        batch,
        start_date,
        end_date,
        fetch_alliance=do_alliance,
        use_open_api=False,
        max_workers=workers,
        verbose=verbose,
        force_full_outbound=False,
        trigger="realtime",
        progress_callback=progress_callback,
    )
    result["skipped"] = False
    result["source"] = "after_oversell_db_incremental"
    result["trigger"] = "realtime"
    result["pending_shops"] = pending_left
    result["need_shops"] = len(need)
    result["batch_shops"] = batch
    result["fetch_alliance"] = do_alliance
    return result
