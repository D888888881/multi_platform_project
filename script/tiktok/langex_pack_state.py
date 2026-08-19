"""蓝舸出库状态：毛利 / 首页 / 榜单 / 防超卖计入口径。"""

from __future__ import annotations

from typing import Any

# 出库模块状态（Open API pack.state）
LANGEX_PACK_STATE_UNSUBMITTED = "未提交"
LANGEX_PACK_STATE_PENDING = "待处理"
LANGEX_PACK_STATE_OUTBOUNDING = "出库中"
LANGEX_PACK_STATE_OUTBOUNDED = "已出库"
LANGEX_PACK_STATE_VOIDED = "已作废"

# TikTok 已付款但匹配不到蓝舸出库单
LANGEX_PACK_STATE_UNMATCHED = "未匹配"
# 有出库匹配但接口未带回 state（旧缓存等）
LANGEX_PACK_STATE_UNKNOWN = "未知"

# 已作废、未提交不计入毛利 / 首页 / 榜单 / 防超卖映射
LANGEX_PACK_STATES_EXCLUDED = frozenset(
    {
        LANGEX_PACK_STATE_UNSUBMITTED,
        LANGEX_PACK_STATE_VOIDED,
    }
)

LANGEX_PACK_STATES = (
    LANGEX_PACK_STATE_UNSUBMITTED,
    LANGEX_PACK_STATE_PENDING,
    LANGEX_PACK_STATE_OUTBOUNDING,
    LANGEX_PACK_STATE_OUTBOUNDED,
    LANGEX_PACK_STATE_VOIDED,
)

# 明细筛选可选（含合成状态）
LANGEX_PACK_STATE_FILTER_CHOICES = (
    *LANGEX_PACK_STATES,
    LANGEX_PACK_STATE_UNMATCHED,
    LANGEX_PACK_STATE_UNKNOWN,
)


def normalize_langex_pack_state(raw: Any) -> str:
    return str(raw or "").strip()


def _normalize_tracking_key(raw: Any) -> str | None:
    try:
        from outbound_tracking import normalize_tracking_id
    except ImportError:
        tid = str(raw or "").strip()
        return tid.upper() if tid else None
    return normalize_tracking_id(raw)


def pack_lookup_keys(entry: dict[str, Any]) -> list[str]:
    """一条出库记录可注册的 lookup 键：运单 / 物流单 / TikTok 订单号。"""
    keys: list[str] = []
    seen: set[str] = set()
    for raw in (
        entry.get("tracking_id"),
        entry.get("waybill_no"),
        entry.get("track_no"),
    ):
        key = _normalize_tracking_key(raw)
        if key and key not in seen:
            seen.add(key)
            keys.append(key)
    order_no = str(entry.get("order_no") or "").strip()
    if order_no and order_no not in seen:
        seen.add(order_no)
        keys.append(order_no)
    return keys


def pack_index_row(entry: dict[str, Any]) -> dict[str, Any]:
    """出库条目 → tracking_index 行。"""
    state = normalize_langex_pack_state(
        entry.get("state") or entry.get("pack_state")
    )
    return {
        "tracking_id": str(entry.get("tracking_id") or ""),
        "track_no": str(entry.get("track_no") or ""),
        "waybill_no": str(entry.get("waybill_no") or ""),
        "order_no": str(entry.get("order_no") or ""),
        "local_sku": str(entry.get("local_sku") or ""),
        "warehouse": str(entry.get("warehouse") or "蓝舸仓"),
        "source": str(entry.get("source") or "langex"),
        "state": state,
        "pack_state": state,
        "pack_id": entry.get("pack_id"),
    }


def merge_pack_entries_into_index(
    index: dict[str, dict[str, Any]],
    entries: list[dict[str, Any]],
) -> int:
    """把出库条目按多键写入 lookup index，返回新增键数。"""
    added = 0
    for entry in entries:
        row = pack_index_row(entry)
        if not row.get("local_sku"):
            continue
        for key in pack_lookup_keys(entry):
            if key in index:
                continue
            index[key] = row
            added += 1
    return added


def resolve_langex_pack_state(
    tracking_id: str | None,
    tracking_index: dict[str, dict[str, Any]] | None,
    *,
    order_id: str | None = None,
) -> str:
    """
    解析蓝舸出库状态（tracking 优先，其次 TikTok 订单号）。
    - 无出库匹配 → 未匹配
    - 有匹配且有 state → 原样
    - 有匹配无 state → 未知
    """
    if not tracking_index:
        return LANGEX_PACK_STATE_UNMATCHED
    try:
        from outbound_tracking import lookup_outbound_match
    except ImportError:
        lookup_outbound_match = None  # type: ignore[assignment]

    match: dict[str, Any] | None = None
    if lookup_outbound_match is not None:
        match = lookup_outbound_match(tracking_id, tracking_index)
    oid = str(order_id or "").strip()
    if match is None and oid:
        match = tracking_index.get(oid)
    if match is None:
        return LANGEX_PACK_STATE_UNMATCHED
    state = normalize_langex_pack_state(
        match.get("state") or match.get("pack_state")
    )
    if state:
        return state
    return LANGEX_PACK_STATE_UNKNOWN


def is_langex_pack_counted(state: str | None) -> bool:
    """毛利/首页/榜单：排除已作废、未提交。"""
    return normalize_langex_pack_state(state) not in LANGEX_PACK_STATES_EXCLUDED


def is_langex_pack_mappable(state: str | None) -> bool:
    """防超卖 tracking→SKU：排除已作废、未提交。"""
    return is_langex_pack_counted(state)
