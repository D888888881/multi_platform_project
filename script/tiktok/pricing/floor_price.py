"""保本价（降价底线）：gross_profit=0 反推 MXN 售价。"""

from __future__ import annotations

from typing import Any

from . import config as cfg

# 复用毛利公式常量与仓费
from tk_profit_calc import (  # noqa: E402
    EXCHANGE_RATE,
    REFUND_RATE,
    AD_SHOP_RATE,
    PLATFORM_COMMISSION_RATE,
    LAST_MILE_RATE,
    IVA_RATE,
    ISR_RATE,
    calc_oms_warehouse_fees,
    load_purchase_and_headway_price,
    load_sku_weight,
    load_storage_fee_coefficient,
)

DEFAULT_WAREHOUSE = "蓝舸仓"
_floor_cache: dict[str, tuple[float, dict[str, float]]] = {}


def _gross_profit_mxn_at_price(
    price_mxn: float,
    *,
    local_sku: str,
    purchase_price: dict[str, float],
    headway_price: dict[str, float],
    sku_weight_map: dict[str, float],
    storage_coeff: dict[str, float],
    qty: int = 1,
) -> float:
    """单件售价 price_mxn 下的毛利（CNY）。"""
    if price_mxn <= 0:
        return -1e9

    p = float(price_mxn)
    r = float(EXCHANGE_RATE)
    sales = p * r

    refund_mxn = p * REFUND_RATE
    platform_commission = p * PLATFORM_COMMISSION_RATE * r
    influencer_commission = p * cfg.AFFILIATE_RATE_ASSUME * r
    influencer_ad_commission = p * cfg.AFFILIATE_AD_RATE_ASSUME * r
    last_mile_fee = sales * LAST_MILE_RATE

    tax_base_mxn = p - refund_mxn
    iva_tax = (tax_base_mxn / 1.16 * IVA_RATE) * r
    isr_tax = (tax_base_mxn / 1.16 * ISR_RATE) * r

    platform_net_receipt = (
        sales
        - refund_mxn * r
        - platform_commission
        - influencer_commission
        - influencer_ad_commission
        - last_mile_fee
        - iva_tax
        - isr_tax
    )

    ad_fee = sales * AD_SHOP_RATE
    weight_kg = float(sku_weight_map.get(local_sku, 0.0) or 0.0)
    wh = calc_oms_warehouse_fees(
        DEFAULT_WAREHOUSE,
        local_sku,
        weight_kg,
        qty,
        sales,
        sku_weight_map,
        storage_coeff,
    )
    warehouse_op_fee = float(wh["warehouse_op_fee_cny"])
    warehouse_storage_fee = float(wh["warehouse_storage_fee"])

    unit_purchase = float(purchase_price.get(local_sku, 0.0) or 0.0)
    unit_headway = float(headway_price.get(local_sku, 0.0) or 0.0)

    gross_profit = (
        platform_net_receipt
        - ad_fee
        - warehouse_op_fee
        - warehouse_storage_fee
        - unit_purchase * qty
        - unit_headway * qty
    )
    return gross_profit / r  # 返回 MXN 口径毛利便于理解


def calc_floor_price_mxn(
    local_sku: str,
    *,
    purchase_price: dict[str, float] | None = None,
    headway_price: dict[str, float] | None = None,
    sku_weight_map: dict[str, float] | None = None,
    storage_coeff: dict[str, float] | None = None,
    hi: float = 5000.0,
) -> float | None:
    """
    二分法求 gross_profit=0 的最低 MXN 售价。
    无采购价时返回 None。
    """
    if purchase_price is None or headway_price is None:
        purchase_price, headway_price = load_purchase_and_headway_price()
    if sku_weight_map is None:
        sku_weight_map = load_sku_weight()
    if storage_coeff is None:
        storage_coeff = load_storage_fee_coefficient()

    unit_purchase = float(purchase_price.get(local_sku, 0.0) or 0.0)
    unit_headway = float(headway_price.get(local_sku, 0.0) or 0.0)
    if unit_purchase <= 0 and unit_headway <= 0:
        return None

    kwargs: dict[str, Any] = {
        "local_sku": local_sku,
        "purchase_price": purchase_price,
        "headway_price": headway_price,
        "sku_weight_map": sku_weight_map,
        "storage_coeff": storage_coeff,
    }

    if _gross_profit_mxn_at_price(hi, **kwargs) < 0:
        hi = 20000.0
        if _gross_profit_mxn_at_price(hi, **kwargs) < 0:
            return None

    lo = 0.01
    for _ in range(48):
        mid = (lo + hi) / 2.0
        gp = _gross_profit_mxn_at_price(mid, **kwargs)
        if gp >= 0:
            hi = mid
        else:
            lo = mid
    return round(hi, 2)


def load_cost_tables() -> tuple[
    dict[str, float], dict[str, float], dict[str, float], dict[str, float]
]:
    """进程内缓存成本表（runner 批量用）。"""
    global _floor_cache
    key = "tables"
    purchase, headway = load_purchase_and_headway_price()
    weights = load_sku_weight()
    storage = load_storage_fee_coefficient()
    return purchase, headway, weights, storage
