"""调价计划生成。"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from oversell import config as oversell_cfg

from . import config as cfg
from .floor_price import calc_floor_price_mxn
from .velocity import compute_velocity


@dataclass
class PricePlan:
    shop_id: str
    local_sku: str
    sales_tag: str
    life_tag: str
    avail: int
    v: float
    days_left: float | None
    target_v: float
    target_days: float
    deviation: float | None
    current_price_mxn: float
    floor_price_mxn: float
    new_price_mxn: float
    step_pct: float
    level: str
    action: str
    message: str
    product_id: str
    sku_id: str
    seller_sku: str
    scenario: str = ""
    auto_execute: bool = False


def _pick_cut_step(deviation: float) -> tuple[float, str]:
    """卖太慢 → 降价幅度。"""
    d = abs(float(deviation))
    for threshold, step, level in cfg.CUT_STEPS:
        if d >= threshold:
            return min(step, cfg.MAX_CUT_PCT), level
    return 0.0, "hold"


def _raise_tight_inventory(v: float, days_left: float | None) -> tuple[float, str] | None:
    """
    场景 A：V > 10 且可卖 ≤ 60 天 → 库存紧张，按可卖天数阶梯涨价。
    """
    if v <= cfg.TIGHT_V_THRESHOLD:
        return None
    if days_left is None or days_left > cfg.TIGHT_INVENTORY_DAYS:
        return None
    for max_days, step, level in cfg.TIGHT_RAISE_STEPS:
        if days_left <= max_days:
            return min(step, cfg.MAX_RAISE_PCT), level
    return None


def _raise_hot_long_runway(
    tag: str,
    v: float,
    days_left: float | None,
) -> tuple[float, str] | None:
    """
    场景 B：畅销 + 可卖 > 100 天 → 温和微调涨价（不大幅伤销量）。
    """
    if tag != "畅销":
        return None
    if days_left is None or days_left <= cfg.HOT_LONG_RUNWAY_DAYS:
        return None
    if v < cfg.HOT_LONG_RUNWAY_MIN_V:
        return None
    return cfg.HOT_LONG_RUNWAY_RAISE_PCT, "hot_gentle"


def _build_raise_plan(
    *,
    shop_id: str,
    sku: str,
    tag: str,
    life: str,
    avail: int,
    v: float,
    days_left: float | None,
    vel: dict[str, float | None],
    deviation: float | None,
    current: float,
    floor: float,
    listing: dict[str, Any],
    step_pct: float,
    level: str,
    scenario: str,
    message: str,
) -> PricePlan:
    new_price = round(current * (1.0 + step_pct), 2)
    return PricePlan(
        shop_id=shop_id,
        local_sku=sku,
        sales_tag=tag,
        life_tag=life,
        avail=avail,
        v=v,
        days_left=days_left,
        target_v=float(vel.get("target_v") or 0),
        target_days=float(vel.get("target_days") or 0),
        deviation=float(deviation) if deviation is not None else None,
        current_price_mxn=current,
        floor_price_mxn=float(floor),
        new_price_mxn=new_price,
        step_pct=step_pct,
        level=level,
        action="ADJUST_PRICE_RAISE",
        message=message,
        product_id=str(listing.get("product_id") or ""),
        sku_id=str(listing.get("sku_id") or ""),
        seller_sku=str(listing.get("seller_sku") or ""),
        scenario=scenario,
        auto_execute=False,
    )


def plan_for_sku(
    shop_id: str,
    metrics_row: dict[str, Any],
    listing: dict[str, Any],
    *,
    floor_price_mxn: float | None,
    purchase_price: dict[str, float] | None = None,
    headway_price: dict[str, float] | None = None,
    sku_weight_map: dict[str, float] | None = None,
    storage_coeff: dict[str, float] | None = None,
) -> PricePlan | None:
    sku = str(metrics_row.get("local_sku") or "").strip()
    if not sku:
        return None

    avail = int(metrics_row.get("avail") or 0)
    if avail <= 0:
        return None

    tag = str(metrics_row.get("sales_tag") or "")
    life = str(metrics_row.get("life_tag") or "")
    v = float(metrics_row.get("v") or 0)
    d_raw = metrics_row.get("days_left")
    days_left = float(d_raw) if d_raw is not None else None

    vel = compute_velocity(metrics_row)
    deviation = vel["deviation"]

    current = float(listing.get("current_price_mxn") or 0)
    if current <= 0:
        return None

    floor = floor_price_mxn
    if floor is None:
        floor = calc_floor_price_mxn(
            sku,
            purchase_price=purchase_price,
            headway_price=headway_price,
            sku_weight_map=sku_weight_map,
            storage_coeff=storage_coeff,
        )
    if floor is None or floor <= 0:
        return None

    common = dict(
        shop_id=shop_id,
        sku=sku,
        tag=tag,
        life=life,
        avail=avail,
        v=v,
        days_left=days_left,
        vel=vel,
        deviation=deviation,
        current=current,
        floor=float(floor),
        listing=listing,
    )

    # ── 涨价：场景 A 库存紧张（优先）────────────────────────────
    tight = _raise_tight_inventory(v, days_left)
    if tight is not None:
        step_pct, level = tight
        return _build_raise_plan(
            **common,
            step_pct=step_pct,
            level=level,
            scenario="tight_inventory",
            message=(
                f"库存紧张：日销 V={v:.1f}>{cfg.TIGHT_V_THRESHOLD:.0f}，"
                f"可卖 {days_left:.0f} 天≤{cfg.TIGHT_INVENTORY_DAYS:.0f} 天，"
                f"建议涨价 {step_pct:.0%} 控速 "
                f"MX${current:.2f} → MX${round(current * (1 + step_pct), 2):.2f}"
                f"（保本 MX${floor:.2f}）"
            ),
        )

    # ── 涨价：场景 B 畅销 + 库存充裕（温和）──────────────────────
    gentle = _raise_hot_long_runway(tag, v, days_left)
    if gentle is not None:
        step_pct, level = gentle
        return _build_raise_plan(
            **common,
            step_pct=step_pct,
            level=level,
            scenario="hot_long_runway",
            message=(
                f"畅销充裕：标签={tag}，可卖 {days_left:.0f} 天>"
                f"{cfg.HOT_LONG_RUNWAY_DAYS:.0f} 天，"
                f"建议温和涨价 {step_pct:.0%}（避免大幅伤销量） "
                f"MX${current:.2f} → MX${round(current * (1 + step_pct), 2):.2f}"
                f"（保本 MX${floor:.2f}）"
            ),
        )

    # ── 降价：卖太慢（偏差落后）────────────────────────────────
    if deviation is None or deviation >= -cfg.DEAD_ZONE:
        return None

    # 库存紧张时不降价；畅销快断货也不降
    if days_left is not None and v > cfg.TIGHT_V_THRESHOLD and days_left <= cfg.TIGHT_INVENTORY_DAYS:
        return None
    if (
        tag == "畅销"
        and days_left is not None
        and days_left <= oversell_cfg.HOT_WARN_DAYS
    ):
        return None

    step_pct, level = _pick_cut_step(float(deviation))
    if step_pct <= 0:
        return None

    new_price = round(current * (1.0 - step_pct), 2)
    new_price = max(new_price, float(floor))
    if new_price >= current - cfg.AT_FLOOR_EPSILON_MXN:
        if tag == "滞销":
            return None
        new_price = float(floor)
    if new_price > current * (1.0 - 0.005):
        return None

    actual_pct = 1.0 - new_price / current
    return PricePlan(
        shop_id=shop_id,
        local_sku=sku,
        sales_tag=tag,
        life_tag=life,
        avail=avail,
        v=v,
        days_left=days_left,
        target_v=float(vel.get("target_v") or 0),
        target_days=float(vel.get("target_days") or 0),
        deviation=float(deviation),
        current_price_mxn=current,
        floor_price_mxn=float(floor),
        new_price_mxn=new_price,
        step_pct=step_pct,
        level=level,
        action="ADJUST_PRICE_CUT",
        scenario="slow_velocity",
        message=(
            f"卖太慢：V={v:.2f} 目标V={vel.get('target_v', 0):.2f} "
            f"偏差={deviation:+.0%}，建议降价 {actual_pct:.0%} "
            f"MX${current:.2f} → MX${new_price:.2f}（保本 MX${floor:.2f}）"
        ),
        product_id=str(listing.get("product_id") or ""),
        sku_id=str(listing.get("sku_id") or ""),
        seller_sku=str(listing.get("seller_sku") or ""),
        auto_execute=False,
    )


def plan_to_dict(plan: PricePlan) -> dict[str, Any]:
    return asdict(plan)
