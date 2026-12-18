"""库存货盘槽位：展示与同步用的统一维度（蓝舸 + 领星四账号 + 芯宏美妆3号）。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# 领星密钥.txt 中的账号 label → 货盘 key
LINGXING_LABEL_TO_SLOT: dict[str, str] = {
    "刘林": "liulin",
    "刘林二号仓": "liulin2",
    "孙总": "sun",
    "美妆2号仓": "mz2",
}

ALL_LINGXING_SLOT_KEYS: tuple[str, ...] = ("liulin", "liulin2", "sun", "mz2")


@dataclass(frozen=True)
class WarehouseSlot:
    key: str
    label: str
    source: str  # langex | lingxing | xinhong


WAREHOUSE_SLOTS: tuple[WarehouseSlot, ...] = (
    WarehouseSlot("langex", "蓝舸", "langex"),
    WarehouseSlot("liulin", "刘林货盘", "lingxing"),
    WarehouseSlot("liulin2", "刘林2号货盘", "lingxing"),
    WarehouseSlot("sun", "孙总货盘", "lingxing"),
    WarehouseSlot("mz2", "美妆2号货盘", "lingxing"),
    WarehouseSlot("mz3", "美妆3号货盘", "xinhong"),
)

WAREHOUSE_SLOT_BY_KEY: dict[str, WarehouseSlot] = {s.key: s for s in WAREHOUSE_SLOTS}


def lingxing_label_to_slot_key(label: str) -> str | None:
    return LINGXING_LABEL_TO_SLOT.get(str(label or "").strip())


_LINGXING_ACCOUNT_ALIASES: dict[str, str] = {
    "刘林2号仓": "刘林二号仓",
}


def normalize_lingxing_account_label(raw: Any) -> str:
    """
    仅接受明确的领星账号名（刘林/刘林二号仓/孙总/美妆2号仓），其余（含「领星」、仓库编码）返回空。
    用于避免把不确定的仓库值写进 MapTracking。
    """
    w = str(raw or "").strip()
    w = _LINGXING_ACCOUNT_ALIASES.get(w, w)
    return w if w in LINGXING_LABEL_TO_SLOT else ""


def empty_warehouse_avail() -> dict[str, int]:
    return {s.key: 0 for s in WAREHOUSE_SLOTS}


def merge_warehouse_avail(
    existing: dict[str, Any] | None,
    patch: dict[str, Any] | None,
) -> dict[str, int]:
    out = empty_warehouse_avail()
    if existing:
        for k in out:
            if k in existing:
                out[k] = int(existing.get(k) or 0)
    if patch:
        for k, v in patch.items():
            key = str(k).strip()
            if key in out:
                out[key] = int(v or 0)
    return out


def lingxing_avail_from_slots(slots: dict[str, int] | None) -> int:
    data = slots or {}
    return sum(int(data.get(k) or 0) for k in ALL_LINGXING_SLOT_KEYS)


def combined_avail_from_slots(slots: dict[str, int] | None) -> int:
    data = slots or {}
    return sum(int(data.get(s.key) or 0) for s in WAREHOUSE_SLOTS)


def slots_from_legacy_columns(
    langex: int | None,
    lingxing: int | None,
    xinhong: int | None,
) -> dict[str, int]:
    """旧三列字段 → 六货盘（领星无法拆分，归入刘林货盘展示兜底）。"""
    out = empty_warehouse_avail()
    out["langex"] = int(langex or 0)
    out["liulin"] = int(lingxing or 0)
    out["mz3"] = int(xinhong or 0)
    return out


def resolve_warehouse_slots_for_snapshot(
    *,
    langex_avail: int | None,
    lingxing_avail: int | None,
    xinhong_avail: int | None,
    warehouse_avail: dict[str, Any] | None,
) -> dict[str, int]:
    """
    KPI/展示：优先 warehouse_avail 中已拆分的货盘；
    JSON 缺字段或滞后时，用 langex_avail / lingxing_avail / xinhong_avail 列补全。
    """
    la = int(langex_avail or 0)
    li = int(lingxing_avail or 0)
    xh = int(xinhong_avail or 0)
    wh = warehouse_avail if isinstance(warehouse_avail, dict) else {}

    out = empty_warehouse_avail()
    for slot in WAREHOUSE_SLOTS:
        out[slot.key] = int(wh.get(slot.key) or 0)

    lx_in_wh = sum(out[k] for k in ALL_LINGXING_SLOT_KEYS)

    if la > 0 and out["langex"] <= 0:
        out["langex"] = la
    if xh > 0 and out["mz3"] <= 0:
        out["mz3"] = xh

    lx_in_wh = sum(out[k] for k in ALL_LINGXING_SLOT_KEYS)
    if li > 0 and lx_in_wh <= 0:
        out["liulin"] = li

    return out


def warehouse_breakdown_ready(warehouse_avail: dict[str, Any] | None) -> bool:
    """是否已有领星四货盘或芯宏 mz3 的拆分数据（非仅蓝舸）。"""
    wh = warehouse_avail if isinstance(warehouse_avail, dict) else {}
    if sum(int(wh.get(k) or 0) for k in ALL_LINGXING_SLOT_KEYS) > 0:
        return True
    return int(wh.get("mz3") or 0) > 0


def warehouse_slots_for_api() -> list[dict[str, str]]:
    return [{"key": s.key, "label": s.label, "source": s.source} for s in WAREHOUSE_SLOTS]
