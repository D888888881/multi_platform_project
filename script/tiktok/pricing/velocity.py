"""目标日销与进度偏差。"""

from __future__ import annotations

from typing import Any

from . import config as cfg


def target_days_for_tag(sales_tag: str) -> int:
    return int(cfg.TARGET_DAYS_BY_TAG.get(sales_tag or "", cfg.DEFAULT_TARGET_DAYS))


def compute_velocity(row: dict[str, Any]) -> dict[str, float | None]:
    """
  返回 target_v, deviation, target_days。
  deviation = (V - target_V) / target_V；正=超进度，负=落后。
  """
    avail = max(0, int(row.get("avail") or 0))
    v = float(row.get("v") or 0)
    tag = str(row.get("sales_tag") or "")
    target_days = float(target_days_for_tag(tag))
    target_v = avail / max(target_days, 1.0)

    if target_v <= 1e-9:
        return {
            "target_days": target_days,
            "target_v": target_v,
            "deviation": None,
        }

    if v <= 1e-9:
        deviation = -1.0
    else:
        deviation = (v - target_v) / target_v

    return {
        "target_days": target_days,
        "target_v": round(target_v, 4),
        "deviation": round(deviation, 4),
    }
