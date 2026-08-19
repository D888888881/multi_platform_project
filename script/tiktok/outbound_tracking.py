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
        _merge(fetch_lingxing_outbound_index(start_time, end_time, verbose=verbose), "领星(3账号)")
    if fetch_xinhong:
        _merge(fetch_xinhong_outbound_index(start_time, end_time, verbose=verbose), "芯宏(3号仓)")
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
