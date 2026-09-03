"""薄封装：复用 tk_profit_calc 计算引擎，不重写公式。"""

from __future__ import annotations

import sys
from pathlib import Path

_ORDER_DIR = Path(__file__).resolve().parent.parent
if str(_ORDER_DIR) not in sys.path:
    sys.path.insert(0, str(_ORDER_DIR))

from tk_profit_calc import (  # noqa: E402
    build_cancelled_profit_row,
    build_no_outbound_profit_row,
    build_unmapped_profit_row,
    calc_profit_row,
    load_purchase_and_headway_price,
    load_sku_weight,
    load_storage_fee_coefficient,
)

__all__ = [
    "calc_profit_row",
    "build_cancelled_profit_row",
    "build_unmapped_profit_row",
    "build_no_outbound_profit_row",
    "load_purchase_and_headway_price",
    "load_sku_weight",
    "load_storage_fee_coefficient",
]
