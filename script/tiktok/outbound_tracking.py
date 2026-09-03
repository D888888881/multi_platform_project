"""出库 tracking_id → 本地 SKU / 海外仓 统一索引。"""

from __future__ import annotations

from typing import Any

from langex_outbound import fetch_langex_outbound_index
from lingxing_outbound import fetch_lingxing_outbound_index
from xinhong_outbound import fetch_xinhong_outbound_index

INVALID_TRACKING_VALUES = frozenset({"", "暂无订单", "-", "N/A", "None", "null"})


def normalize_tracking_id(tracking_id: str | None) -> str | None:
    if tracking_id is None:
        return None
    tid = str(tracking_id).strip()
    if not tid or tid in INVALID_TRACKING_VALUES:
        return None
    return tid.upper()


def build_tracking_index(
    start_time: str,
    end_time: str,
    *,
    langex_start_date: str | None = None,
    langex_end_date: str | None = None,
    fetch_lingxing: bool = True,
    fetch_xinhong: bool = True,
    fetch_langex: bool = True,
    verbose: bool = True,
) -> dict[str, dict[str, Any]]:
    """
    从三个平台拉取出库数据，构建 tracking_id → 匹配信息 索引。

    返回 dict[normalized_tracking_id] = {
        "tracking_id": 原始运单号,
        "local_sku": 本地 SKU,
        "warehouse": 海外仓名称,
        "source": lingxing | xinhong | langex,
    }
    """
    index: dict[str, dict[str, Any]] = {}

    def _merge(entries: list[dict[str, Any]], label: str) -> None:
        added = 0
        for entry in entries:
            key = normalize_tracking_id(entry.get("tracking_id"))
            if not key or not entry.get("local_sku"):
                continue
            if key in index:
                continue
            index[key] = entry
            added += 1
        if verbose:
            print(f"[出库索引] {label}: 新增 {added} 条，累计 {len(index)} 条")

    if fetch_lingxing:
        try:
            _merge(
                fetch_lingxing_outbound_index(start_time, end_time, verbose=verbose),
                "领星(3账号)",
            )
        except Exception as exc:
            if verbose:
                print(f"⚠️ [出库索引] 领星拉取失败，已跳过: {exc}")
    if fetch_xinhong:
        try:
            _merge(
                fetch_xinhong_outbound_index(start_time, end_time, verbose=verbose),
                "芯宏(3号仓)",
            )
        except Exception as exc:
            if verbose:
                print(f"⚠️ [出库索引] 芯宏 OMS 拉取失败，已跳过: {exc}")
    if fetch_langex:
        langex_start = langex_start_date or start_time[:10]
        langex_end = langex_end_date or end_time[:10]
        try:
            from langex_pack_state import merge_pack_entries_into_index

            langex_entries = fetch_langex_outbound_index(
                langex_start, langex_end, verbose=verbose
            )
            added = merge_pack_entries_into_index(index, langex_entries)
            if verbose:
                print(f"[出库索引] 蓝舸仓: 新增 {added} 键，累计 {len(index)} 键")
        except Exception as exc:
            if verbose:
                print(f"⚠️ [出库索引] 蓝舸仓拉取失败，已跳过: {exc}")

    if verbose:
        print(f"[出库索引] 构建完成，共 {len(index)} 个有效 tracking_id")
    return index


def lookup_outbound_match(
    tracking_id: str | None,
    tracking_index: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    key = normalize_tracking_id(tracking_id)
    if not key:
        return None
    return tracking_index.get(key)


def lookup_outbound_match_for_order(
    order: dict[str, Any] | None,
    tracking_index: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    """先物流 tracking；未命中再按 TikTok 平台单号（芯宏等平台单索引）。"""
    if not tracking_index or not isinstance(order, dict):
        return None
    match = lookup_outbound_match(order.get("tracking_id"), tracking_index)
    if match:
        return match
    for key in ("main_order_id", "order_id"):
        oid = str(order.get(key) or "").strip()
        if not oid:
            continue
        if oid in tracking_index:
            return tracking_index[oid]
        oid_n = normalize_tracking_id(oid)
        if oid_n and oid_n in tracking_index:
            return tracking_index[oid_n]
    return None
