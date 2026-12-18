"""订单限价标准 / 差额计算（与 datashelper 口径对齐）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

from . import config as cfg

STATUS_UNCOMPUTABLE = "无法计算"
STATUS_BELOW = "低于限价"
STATUS_MATCH = "符合限价"
STATUS_ABOVE = "高于限价"

LOW_SALE_YES = "是"
LOW_SALE_NO = "否"
# 未匹配（无映射 / 无限价）时不填「限价销售」「限价差额」，前端显示 —
LOW_SALE_NA = ""


@dataclass
class PriceLimitLine:
    sku: str
    amount: int
    unit_price: float | None
    line_min_price: float | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "sku": self.sku,
            "amount": self.amount,
            "unitPrice": self.unit_price,
            "lineMinPrice": self.line_min_price,
        }


@dataclass
class PriceLimitResult:
    status: str = STATUS_UNCOMPUTABLE
    low_price_sale: str = ""
    min_sale_price_limit: float | None = None
    below_price_amount: float | None = None
    above_price_amount: float | None = None
    price_limit_formula: str | None = None
    detail_lines: list[PriceLimitLine] = field(default_factory=list)
    raw_limit: float | None = None
    multi_piece_discount: float = 0.0
    total_qty: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "price_limit_status": self.status,
            "low_price_sale": self.low_price_sale,
            "min_sale_price_limit": self.min_sale_price_limit,
            "below_price_amount": self.below_price_amount,
            "above_price_amount": self.above_price_amount,
            "price_limit_formula": self.price_limit_formula,
            "price_limit_detail_lines": [x.to_dict() for x in self.detail_lines],
            "raw_limit": self.raw_limit,
            "multi_piece_discount": self.multi_piece_discount,
            "total_qty": self.total_qty,
        }


def _fmt_num(n: float) -> str:
    if abs(n - round(n)) < 1e-9:
        return str(int(round(n)))
    text = f"{n:.2f}".rstrip("0").rstrip(".")
    return text or "0"


def format_price_limit_formula(
    parts: Sequence[tuple[float, int]],
    *,
    discount: float,
    result: float,
) -> str:
    """生成如 199×2-20=378 / 99+99-20=178 / 179=179。"""
    if not parts:
        return ""
    segs: list[str] = []
    for unit, qty in parts:
        u = _fmt_num(unit)
        if qty <= 1:
            segs.append(u)
        else:
            segs.append(f"{u}×{qty}")
    left = "+".join(segs)
    if discount > 0:
        left = f"{left}-{_fmt_num(discount)}"
    return f"{left}={_fmt_num(result)}"


def compute_price_limit_from_parts(
    sku_qty: Mapping[str, int] | Iterable[tuple[str, int]],
    unit_prices: Mapping[str, float | None],
    order_sale_price: float | None,
    *,
    qty_threshold: int | None = None,
    multi_discount: float | None = None,
    equal_eps: float | None = None,
) -> PriceLimitResult:
    """
    根据映射 SKU 件数与限价单价，计算订单限价标准与差额。

    - 无映射 SKU / 任一行无限价 → status=无法计算，且不填限价销售、限价差额
    - 仅完整匹配时才写 low_price_sale / below / above
    - total_qty >= threshold 时 raw_limit 再减 multi_discount（默认 2 件减 20）
    - diff = order_sale_price - min_sale_price_limit
    """
    threshold = int(
        cfg.MULTI_PIECE_QTY_THRESHOLD if qty_threshold is None else qty_threshold
    )
    discount_cfg = float(
        cfg.MULTI_PIECE_LIMIT_DISCOUNT_MXN
        if multi_discount is None
        else multi_discount
    )
    eps = float(cfg.PRICE_LIMIT_EQUAL_EPS if equal_eps is None else equal_eps)

    if isinstance(sku_qty, Mapping):
        items = [(str(k).strip(), int(v or 0)) for k, v in sku_qty.items()]
    else:
        items = [(str(k).strip(), int(v or 0)) for k, v in sku_qty]

    # 合并同 SKU，忽略空
    merged: dict[str, int] = {}
    for sku, qty in items:
        if not sku or qty <= 0:
            continue
        merged[sku] = merged.get(sku, 0) + max(1, int(qty))

    if not merged:
        return PriceLimitResult()

    lines: list[PriceLimitLine] = []
    formula_parts: list[tuple[float, int]] = []
    raw = 0.0
    total_qty = 0

    for sku, qty in merged.items():
        price = unit_prices.get(sku)
        if price is None:
            # 尝试大小写不敏感
            price = unit_prices.get(sku.upper())
            if price is None:
                for k, v in unit_prices.items():
                    if str(k).strip().upper() == sku.upper():
                        price = v
                        break
        if price is None:
            return PriceLimitResult(total_qty=sum(merged.values()))
        try:
            unit = float(price)
        except (TypeError, ValueError):
            return PriceLimitResult(total_qty=sum(merged.values()))
        if unit <= 0:
            return PriceLimitResult(total_qty=sum(merged.values()))

        line_min = round(unit * qty, 2)
        lines.append(
            PriceLimitLine(
                sku=sku,
                amount=qty,
                unit_price=round(unit, 2),
                line_min_price=line_min,
            )
        )
        formula_parts.append((unit, qty))
        raw += unit * qty
        total_qty += qty

    raw = round(raw, 2)
    discount = 0.0
    if total_qty >= max(1, threshold) and discount_cfg > 0:
        discount = round(float(discount_cfg), 2)
    limit = round(max(0.0, raw - discount), 2)
    formula = format_price_limit_formula(
        formula_parts, discount=discount, result=limit
    )

    if order_sale_price is None:
        # 有限价标准但无销售额：仍不算限价销售/差额
        return PriceLimitResult(
            status=STATUS_UNCOMPUTABLE,
            low_price_sale="",
            min_sale_price_limit=limit,
            below_price_amount=None,
            above_price_amount=None,
            price_limit_formula=formula,
            detail_lines=lines,
            raw_limit=raw,
            multi_piece_discount=discount,
            total_qty=total_qty,
        )

    try:
        sale = float(order_sale_price)
    except (TypeError, ValueError):
        return PriceLimitResult(
            status=STATUS_UNCOMPUTABLE,
            low_price_sale="",
            min_sale_price_limit=limit,
            below_price_amount=None,
            above_price_amount=None,
            price_limit_formula=formula,
            detail_lines=lines,
            raw_limit=raw,
            multi_piece_discount=discount,
            total_qty=total_qty,
        )

    diff = round(sale - limit, 2)
    if abs(diff) <= eps:
        return PriceLimitResult(
            status=STATUS_MATCH,
            low_price_sale=LOW_SALE_NO,
            min_sale_price_limit=limit,
            below_price_amount=0.0,
            above_price_amount=0.0,
            price_limit_formula=formula,
            detail_lines=lines,
            raw_limit=raw,
            multi_piece_discount=discount,
            total_qty=total_qty,
        )
    if diff < 0:
        below = round(abs(diff), 2)
        return PriceLimitResult(
            status=STATUS_BELOW,
            low_price_sale=LOW_SALE_YES,
            min_sale_price_limit=limit,
            below_price_amount=below,
            above_price_amount=0.0,
            price_limit_formula=formula,
            detail_lines=lines,
            raw_limit=raw,
            multi_piece_discount=discount,
            total_qty=total_qty,
        )
    return PriceLimitResult(
        status=STATUS_ABOVE,
        low_price_sale=LOW_SALE_NO,
        min_sale_price_limit=limit,
        below_price_amount=0.0,
        above_price_amount=round(diff, 2),
        price_limit_formula=formula,
        detail_lines=lines,
        raw_limit=raw,
        multi_piece_discount=discount,
        total_qty=total_qty,
    )


def result_to_dict(result: PriceLimitResult) -> dict[str, Any]:
    return result.to_dict()
