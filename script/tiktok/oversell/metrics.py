"""标签与指标：加权日销 V、可卖天数 days_left（按天，非周）。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Iterable

from . import config as cfg


@dataclass
class SkuMetrics:
    local_sku: str
    avail: int
    sold_3d: float
    sold_7d: float
    sold_14d: float
    v: float
    days_left: float | None  # avail / V；V=0 时为 None（无穷）
    sales_tag: str  # 畅销/正常/滞销/暂无库存（清尾为手动独立状态，不在此字段）
    life_tag: str  # 新品/中品/老品
    first_sale_date: str | None
    v_band: str
    days_band: str


def daily_avg(total: float, days: int) -> float:
    if days <= 0:
        return 0.0
    return float(total) / days


def weighted_velocity(sold_3d: float, sold_7d: float, sold_14d: float = 0) -> float:
    """
    SKU 加权日销 V（标签 / 可卖天数）：
    V = 0.5*(近3天/3) + 0.3*(近7天/7) + 0.2*(近14天/14)
    权重按 config 归一。
    """
    s3 = daily_avg(sold_3d, 3)
    s7 = daily_avg(sold_7d, 7)
    s14 = daily_avg(sold_14d, 14)
    w3 = float(cfg.WEIGHT_3D)
    w7 = float(cfg.WEIGHT_7D)
    w14 = float(cfg.WEIGHT_14D)
    total_w = w3 + w7 + w14
    if total_w <= 1e-12:
        w3, w7, w14, total_w = 0.5, 0.3, 0.2, 1.0
    return (w3 / total_w) * s3 + (w7 / total_w) * s7 + (w14 / total_w) * s14


def days_left(avail: int | float, v: float) -> float | None:
    """可卖天数 = avail / V。V≈0 返回 None（视为无穷）。"""
    if v is None or v <= 1e-9:
        return None
    return float(avail) / float(v)


def v_band(v: float) -> str:
    if v >= cfg.V_HOT:
        return "高销"
    if v >= cfg.V_MID_HIGH:
        return "中高"
    if v >= cfg.V_MID:
        return "中销"
    if v >= cfg.V_LOW:
        return "低销"
    return "极低"


def days_band(d: float | None) -> str:
    """周转按天分档：98 / 182 / 364。"""
    if d is None:
        return "积压"
    if d <= cfg.DAYS_HEALTHY:
        return "健康"
    if d <= cfg.DAYS_LONG:
        return "偏长"
    if d <= cfg.DAYS_TOO_LONG:
        return "过长"
    return "积压"


def life_tag(first_sale: date | None, today: date | None = None) -> str:
    today = today or date.today()
    if first_sale is None:
        return "新品"  # 无销售记录：按新品观察
    age = (today - first_sale).days
    if age <= cfg.LIFE_NEW_DAYS:
        return "新品"
    if age <= cfg.LIFE_MID_DAYS:
        return "中品"
    return "老品"


def sales_tag_from_bands(v: float, d: float | None) -> str:
    """
    交叉矩阵（天数版）；清尾已改为运营手动状态，不再自动产出。
              ≤98     98~182    182~364    >364/∞
    V≥20      畅销     正常       滞销       滞销
    5≤V<20    正常     正常       滞销       滞销
    2≤V<5     正常     滞销       滞销       滞销
    0.5≤V<2   滞销     滞销       滞销       滞销
    V<0.5     滞销     滞销       滞销       滞销
    """
    vb = v_band(v)
    db = days_band(d)

    if vb == "极低" or db == "积压":
        return "滞销"
    if vb == "高销" and db == "健康":
        return "畅销"
    if vb == "高销" and db == "偏长":
        return "正常"
    if vb == "高销" and db == "过长":
        return "滞销"
    if vb == "中高" and db in {"健康", "偏长"}:
        return "正常"
    if vb == "中高" and db == "过长":
        return "滞销"
    if vb == "中销" and db == "健康":
        return "正常"
    if vb == "中销":
        return "滞销"
    if vb == "低销":
        return "滞销"
    return "滞销"


def normalize_sales_tag(tag: str | None) -> str:
    """销量标签：畅销/正常/滞销/暂无库存/停售；历史「清尾」并入滞销。"""
    t = (tag or "").strip()
    if t == "清尾":
        return "滞销"
    if t in {"畅销", "正常", "滞销", "暂无库存", "停售"}:
        return t
    return t


def parse_date(value: str | date | None) -> date | None:
    if value is None:
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    text = str(value).strip()[:10]
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def inventory_managed_product_tag(product_tag: str | None) -> bool:
    """纳入库存预警/滞销管理的自定义标签：主推、新品、清货、未填标签。"""
    custom = (product_tag or "").strip()
    if not custom:
        return True
    return custom in {"主推", "新品", "清货"}


def adjust_sales_tag_for_product_tag(sales_tag: str, product_tag: str | None) -> str:
    """系统销量标签需尊重产品信息里的自定义标签。"""
    tag = normalize_sales_tag(sales_tag)
    custom = (product_tag or "").strip()
    if not custom:
        return tag
    if custom == "停售":
        return "停售"
    if custom == "清货":
        return "滞销"
    if custom == "新品" and tag == "畅销":
        return "正常"
    return tag


def compute_sku_metrics(
    local_sku: str,
    *,
    avail: int,
    sold_3d: float,
    sold_7d: float,
    sold_14d: float,
    first_sale_date: str | date | None = None,
    today: date | None = None,
    apply_safety_buffer: bool = True,
    product_tag: str | None = None,
) -> SkuMetrics:
    today = today or date.today()
    v = weighted_velocity(sold_3d, sold_7d, sold_14d)
    raw_avail = int(avail)
    decision_avail = (
        effective_avail(raw_avail, v) if apply_safety_buffer else raw_avail
    )
    d = days_left(decision_avail, v)
    first = parse_date(first_sale_date)
    custom = (product_tag or "").strip()
    if raw_avail <= 0:
        final_tag = "停售" if custom == "停售" else "暂无库存"
    else:
        base_tag = normalize_sales_tag(sales_tag_from_bands(v, d))
        final_tag = adjust_sales_tag_for_product_tag(base_tag, product_tag)
    return SkuMetrics(
        local_sku=local_sku,
        avail=decision_avail,  # 标签/动作用含缓冲后的可卖库存
        sold_3d=float(sold_3d),
        sold_7d=float(sold_7d),
        sold_14d=float(sold_14d),
        v=round(v, 4),
        days_left=None if d is None else round(d, 2),
        sales_tag=final_tag,
        life_tag=life_tag(first, today),
        first_sale_date=first.isoformat() if first else None,
        v_band=v_band(v),
        days_band=days_band(d),
    )


def effective_avail(raw_avail: int, v: float = 0.0) -> int:
    """防超卖决策库存 = 真库存 − max(固定件数缓冲, V×天数缓冲)。"""
    import math

    units = max(0, int(cfg.STOCK_SAFETY_BUFFER_UNITS))
    days = max(0.0, float(cfg.STOCK_SAFETY_BUFFER_DAYS))
    day_buf = int(math.ceil(max(0.0, float(v)) * days)) if days > 0 else 0
    buf = max(units, day_buf)
    return max(0, int(raw_avail) - buf)


def window_sums(
    daily_qty: dict[str, float],
    today: date | None = None,
) -> tuple[float, float, float]:
    """daily_qty: {YYYY-MM-DD: qty} → (sold_3d, sold_7d, sold_14d)。"""
    today = today or date.today()
    s3 = s7 = s14 = 0.0
    for i in range(14):
        day = (today - timedelta(days=i)).isoformat()
        qty = float(daily_qty.get(day, 0) or 0)
        if i < 3:
            s3 += qty
        if i < 7:
            s7 += qty
        s14 += qty
    return s3, s7, s14


def sum_range(
    rows: Iterable[tuple[str, float]],
    start: date,
    end: date,
) -> float:
    total = 0.0
    for day_s, qty in rows:
        d = parse_date(day_s)
        if d is None:
            continue
        if start <= d <= end:
            total += float(qty)
    return total
