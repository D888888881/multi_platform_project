"""用防超卖已入库的 OrderLine 对比飞书限价（不二次拉单）。"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from statistics import median
from typing import Any

from django.db.models import Count

from oversell_app.models import OrderLine, ShopListingSku

from . import config as sp_cfg


CANCELLED = ("CANCELLED", "已取消")
UNPAID = ("UNPAID", "ON_HOLD", "待付款", "挂起")


def _lookback_start(days: int | None = None) -> str:
    d = days if days is not None else sp_cfg.ORDER_COMPARE_LOOKBACK_DAYS
    return (date.today() - timedelta(days=max(1, int(d)))).isoformat()


def _unit_price_from_single_sku_orders(
    local_sku: str,
    *,
    shop_ids: list[str] | None = None,
    lookback_days: int | None = None,
) -> dict[tuple[str, str, str], dict[str, Any]]:
    """
    返回 {(shop_id, product_id, sku_id): agg}。
    仅使用「该订单只有一种 sku_id」的行，避免订单级原价摊到多行失真。
    """
    start = _lookback_start(lookback_days)
    qs = (
        OrderLine.objects.filter(create_date__gte=start)
        .exclude(status__in=CANCELLED + UNPAID)
        .exclude(product_id="")
        .exclude(sku_id="")
    )
    if local_sku:
        qs = qs.filter(local_sku=local_sku)
    if shop_ids is not None:
        qs = qs.filter(shop_id__in=shop_ids)

    # 订单内 sku 种数
    order_sku_counts = {
        (r["shop_id"], r["order_id"]): int(r["n"])
        for r in (
            qs.values("shop_id", "order_id")
            .annotate(n=Count("sku_id", distinct=True))
            .filter(n=1)
        )
    }
    if not order_sku_counts:
        return {}

    allowed_orders = set(order_sku_counts.keys())
    buckets: dict[tuple[str, str, str], list[float]] = defaultdict(list)
    meta: dict[tuple[str, str, str], dict[str, Any]] = {}

    for row in qs.values(
        "shop_id",
        "order_id",
        "product_id",
        "sku_id",
        "seller_sku",
        "product_name",
        "qty",
        "origin_sale_price_mxn",
        "create_date",
        "local_sku",
    ):
        key_ord = (row["shop_id"], row["order_id"])
        if key_ord not in allowed_orders:
            continue
        try:
            origin = float(row.get("origin_sale_price_mxn") or 0)
            qty = int(row.get("qty") or 1)
        except (TypeError, ValueError):
            continue
        if origin <= 0:
            continue
        unit = origin / max(1, qty)
        link = (
            str(row["shop_id"]),
            str(row["product_id"]),
            str(row["sku_id"]),
        )
        buckets[link].append(unit)
        m = meta.setdefault(
            link,
            {
                "shop_id": link[0],
                "product_id": link[1],
                "sku_id": link[2],
                "seller_sku": str(row.get("seller_sku") or ""),
                "product_name": str(row.get("product_name") or ""),
                "local_sku": str(row.get("local_sku") or local_sku or ""),
                "last_order_date": str(row.get("create_date") or ""),
                "order_count": 0,
            },
        )
        m["order_count"] = int(m.get("order_count") or 0) + 1
        if str(row.get("create_date") or "") >= str(m.get("last_order_date") or ""):
            m["last_order_date"] = str(row.get("create_date") or "")
            m["seller_sku"] = str(row.get("seller_sku") or m["seller_sku"])
            m["product_name"] = str(row.get("product_name") or m["product_name"])

    out: dict[tuple[str, str, str], dict[str, Any]] = {}
    for link, prices in buckets.items():
        if not prices:
            continue
        m = dict(meta.get(link) or {})
        m["unit_price_mxn"] = round(float(median(prices)), 2)
        m["min_price_mxn"] = round(min(prices), 2)
        m["max_price_mxn"] = round(max(prices), 2)
        m["sample_count"] = len(prices)
        out[link] = m
    return out


def classify_links_for_sku(
    local_sku: str,
    limit_price: float | None,
    *,
    shop_ids: list[str] | None = None,
    lookback_days: int | None = None,
) -> dict[str, Any]:
    """低价 / 高价 / 持平链接（相对飞书限价）。"""
    eps = float(sp_cfg.PRICE_EQUAL_EPS)
    agg = _unit_price_from_single_sku_orders(
        local_sku,
        shop_ids=shop_ids,
        lookback_days=lookback_days,
    )
    low: list[dict[str, Any]] = []
    high: list[dict[str, Any]] = []
    equal: list[dict[str, Any]] = []
    if limit_price is None or float(limit_price) <= 0:
        return {
            "limit_price_mxn": limit_price,
            "low": [],
            "high": [],
            "equal": [],
            "low_count": 0,
            "high_count": 0,
            "priced_link_count": 0,
            "lookback_days": lookback_days or sp_cfg.ORDER_COMPARE_LOOKBACK_DAYS,
            "note": "无限价，无法对比",
        }

    limit = float(limit_price)
    for item in agg.values():
        p = float(item["unit_price_mxn"])
        row = {
            **item,
            "limit_price_mxn": limit,
            "diff_mxn": round(p - limit, 2),
        }
        if p < limit - eps:
            low.append(row)
        elif p > limit + eps:
            high.append(row)
        else:
            equal.append(row)

    low.sort(key=lambda x: x["unit_price_mxn"])
    high.sort(key=lambda x: -x["unit_price_mxn"])
    return {
        "limit_price_mxn": limit,
        "low": low,
        "high": high,
        "equal": equal,
        "low_count": len(low),
        "high_count": len(high),
        "priced_link_count": len(low) + len(high) + len(equal),
        "lookback_days": lookback_days or sp_cfg.ORDER_COMPARE_LOOKBACK_DAYS,
        "note": "成交价来自防超卖已入库订单（单 SKU 订单），非二次拉单",
    }


def batch_price_flags(
    local_skus: list[str],
    limit_map: dict[str, float | None],
    *,
    shop_ids: list[str] | None = None,
    lookback_days: int | None = None,
) -> dict[str, dict[str, int]]:
    """批量：每个 SKU 的 low/high/priced 计数（列表页用）。"""
    start = _lookback_start(lookback_days)
    eps = float(sp_cfg.PRICE_EQUAL_EPS)
    result = {
        s: {"low_count": 0, "high_count": 0, "priced_link_count": 0}
        for s in local_skus
    }
    if not local_skus:
        return result

    qs = (
        OrderLine.objects.filter(
            local_sku__in=local_skus,
            create_date__gte=start,
        )
        .exclude(status__in=CANCELLED + UNPAID)
        .exclude(product_id="")
        .exclude(sku_id="")
    )
    if shop_ids is not None:
        qs = qs.filter(shop_id__in=shop_ids)

    # 一次取出明细，在内存判断「单 SKU 订单」，避免二次 annotate 往返
    raw_rows = list(
        qs.values(
            "local_sku",
            "shop_id",
            "order_id",
            "product_id",
            "sku_id",
            "qty",
            "origin_sale_price_mxn",
        )
    )
    order_sku_ids: dict[tuple[str, str], set[str]] = defaultdict(set)
    for row in raw_rows:
        order_sku_ids[(str(row["shop_id"]), str(row["order_id"]))].add(
            str(row["sku_id"] or "")
        )
    allowed = {k for k, ids in order_sku_ids.items() if len(ids) == 1}
    buckets: dict[str, dict[tuple[str, str, str], list[float]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for row in raw_rows:
        key = (str(row["shop_id"]), str(row["order_id"]))
        if key not in allowed:
            continue
        try:
            origin = float(row.get("origin_sale_price_mxn") or 0)
            qty = int(row.get("qty") or 1)
        except (TypeError, ValueError):
            continue
        if origin <= 0:
            continue
        sku = str(row["local_sku"] or "")
        link = (str(row["shop_id"]), str(row["product_id"]), str(row["sku_id"]))
        buckets[sku][link].append(origin / max(1, qty))

    for sku, links in buckets.items():
        limit = limit_map.get(sku)
        priced = 0
        low = 0
        high = 0
        for prices in links.values():
            if not prices:
                continue
            p = float(median(prices))
            priced += 1
            if limit is None or float(limit) <= 0:
                continue
            lim = float(limit)
            if p < lim - eps:
                low += 1
            elif p > lim + eps:
                high += 1
        result[sku] = {
            "low_count": low,
            "high_count": high,
            "priced_link_count": priced,
        }
    return result


def listing_count_map(local_skus: list[str]) -> dict[str, int]:
    if not local_skus:
        return {}
    rows = (
        ShopListingSku.objects.filter(local_sku__in=local_skus, is_active=True)
        .values("local_sku")
        .annotate(n=Count("id"))
    )
    return {str(r["local_sku"]): int(r["n"]) for r in rows}
