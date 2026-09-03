"""领星 OMS 出库状态 → 蓝舸口径文案。"""

from __future__ import annotations

from typing import Any

from langex_pack_state import (
    LANGEX_PACK_STATE_OUTBOUNDED,
    LANGEX_PACK_STATE_OUTBOUNDING,
    LANGEX_PACK_STATE_PENDING,
    LANGEX_PACK_STATE_UNSUBMITTED,
    LANGEX_PACK_STATE_VOIDED,
    normalize_langex_pack_state,
)

# Open API OutboundOrderVO.status
# 0-新建（草稿）；2-仓库处理中；3-已出库；4-已取消；5-异常；7-获取面单异常
LINGXING_OUTBOUND_STATUS_MAP: dict[int, str] = {
    0: LANGEX_PACK_STATE_UNSUBMITTED,
    2: LANGEX_PACK_STATE_OUTBOUNDING,
    3: LANGEX_PACK_STATE_OUTBOUNDED,
    4: LANGEX_PACK_STATE_VOIDED,
    5: "异常",
    7: "异常",
}


def _coerce_int(raw: Any) -> int | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw
    s = str(raw).strip()
    if s.isdigit():
        return int(s)
    return None


def _parse_lingxing_status_text(text: str) -> str:
    t = normalize_langex_pack_state(text)
    if not t:
        return ""
    if t in {LANGEX_PACK_STATE_VOIDED, "已取消", "取消"}:
        return LANGEX_PACK_STATE_VOIDED
    if "草稿" in t or t == "新建":
        return LANGEX_PACK_STATE_UNSUBMITTED
    if any(k in t for k in ("待提交", "待获取面单", "获取中", "待处理", "待审核")):
        return LANGEX_PACK_STATE_PENDING
    if any(k in t for k in ("仓库处理", "处理中", "拣货", "打包", "待出库", "出库中")):
        return LANGEX_PACK_STATE_OUTBOUNDING
    if any(k in t for k in ("已出库", "已发货", "出库完成")):
        return LANGEX_PACK_STATE_OUTBOUNDED
    if "异常" in t or "面单" in t:
        return "异常"
    return t


def parse_lingxing_pack_state(record: dict[str, Any]) -> str:
    """领星 pageList / detail → pack_state。"""
    code = _coerce_int(record.get("status"))
    if code is not None:
        mapped = LINGXING_OUTBOUND_STATUS_MAP.get(code)
        if mapped:
            sub_name = str(record.get("substateName") or "")
            sub_code = _coerce_int(record.get("substate"))
            if code in (0, 2):
                if sub_code == 20 or "待提交" in sub_name:
                    return LANGEX_PACK_STATE_PENDING
                if any(k in sub_name for k in ("待获取面单", "获取中", "待处理")):
                    return LANGEX_PACK_STATE_PENDING
            return mapped

    for key in ("statusName", "substateName", "status_name"):
        raw = record.get(key)
        if _coerce_int(raw) is not None:
            continue
        parsed = _parse_lingxing_status_text(str(raw or ""))
        if parsed:
            return parsed
    return ""
