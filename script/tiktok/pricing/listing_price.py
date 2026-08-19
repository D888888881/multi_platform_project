"""锚定链接与当前价（近 N 天订单推断）。"""

from __future__ import annotations

import os
import sys
from datetime import date, timedelta
from pathlib import Path
from statistics import median
from typing import Any

_ORDER_DIR = Path(__file__).resolve().parent.parent
_PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(_ORDER_DIR) not in sys.path:
    sys.path.insert(0, str(_ORDER_DIR))
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "multi_platform_project.settings")

from oversell.inventory_zero import rank_listings_for_local_sku  # noqa: E402

from . import config as cfg


def _setup_django() -> None:
    import django

    django.setup()


def get_anchor_listing(
    shop_id: str,
    local_sku: str,
    *,
    lookback_days: int | None = None,
) -> dict[str, Any] | None:
    """销量 Top1 链接 + 近 N 天订单中位单价。"""
    _setup_django()
    from oversell_app.models import OrderLine

    days = lookback_days or cfg.LISTING_LOOKBACK_DAYS
    ranked = rank_listings_for_local_sku(
        shop_id, local_sku, lookback_days=days
    )
    if not ranked:
        return None

    anchor = ranked[0]
    pid = anchor["product_id"]
    sid = anchor["sku_id"]
    seller = anchor["seller_sku"]
    start = (date.today() - timedelta(days=max(1, days))).isoformat()

    qs = (
        OrderLine.objects.filter(
            shop_id=shop_id,
            product_id=pid,
            sku_id=sid,
            create_date__gte=start,
        )
        .exclude(status__in=("CANCELLED", "已取消"))
        .values("origin_sale_price_mxn", "qty")
    )
    unit_prices: list[float] = []
    for row in qs:
        try:
            origin = float(row.get("origin_sale_price_mxn") or 0)
            qty = int(row.get("qty") or 1)
        except (TypeError, ValueError):
            continue
        if origin <= 0:
            continue
        q = max(1, qty)
        unit_prices.append(origin / q)

    if not unit_prices:
        # 放宽到同 local_sku 任意链接
        qs2 = (
            OrderLine.objects.filter(
                shop_id=shop_id,
                local_sku=local_sku,
                create_date__gte=start,
            )
            .exclude(status__in=("CANCELLED", "已取消"))
            .values("origin_sale_price_mxn", "qty")
        )
        for row in qs2:
            try:
                origin = float(row.get("origin_sale_price_mxn") or 0)
                qty = int(row.get("qty") or 1)
            except (TypeError, ValueError):
                continue
            if origin <= 0:
                continue
            unit_prices.append(origin / max(1, qty))

    if not unit_prices:
        return None

    return {
        "product_id": pid,
        "sku_id": sid,
        "seller_sku": seller,
        "sold_qty": int(anchor.get("sold_qty") or 0),
        "current_price_mxn": round(float(median(unit_prices)), 2),
    }
