"""门户订单信息 / 订单详情（只读，复用超卖轮巡落库）。"""

from .price_limit import compute_price_limit_from_parts, format_price_limit_formula

__all__ = [
    "apply_operator_shop_scope",
    "build_order_detail",
    "compute_price_limit_from_parts",
    "export_orders_workbook",
    "format_price_limit_formula",
    "list_orders",
    "summarize_orders",
]


def __getattr__(name: str):
    if name in {
        "apply_operator_shop_scope",
        "build_order_detail",
        "export_orders_workbook",
        "list_orders",
        "summarize_orders",
    }:
        from . import service

        return getattr(service, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
