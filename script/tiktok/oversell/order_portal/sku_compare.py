"""限价管理「链接对比」：完全复用订单信息页数据（按本地 SKU + 高低价筛选）。"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from django.db.models import Q

from oversell_app.models import OrderLine, ProfitOrder

from .price_limit import STATUS_ABOVE, STATUS_BELOW, STATUS_MATCH, PriceLimitResult
from .service import (
    _compute_limit_for_order,
    _lines_by_order,
    _load_unit_prices,
    _operator_names,
    _sale_amounts,
    _shop_names,
    _sku_qty_for_order,
)

MX_TZ = ZoneInfo("America/Mexico_City")


def mexico_today() -> str:
    return datetime.now(MX_TZ).date().isoformat()


def _norm_day(raw: str | None, *, fallback: str = "") -> str:
    s = str(raw or "").strip()[:10]
    if not s:
        return fallback
    return s


def _candidate_pairs(
    local_skus: list[str],
    *,
    start: str,
    end: str,
    shop_ids: list[str] | None,
) -> set[tuple[str, str]]:
    skus = [str(s).strip() for s in local_skus if str(s).strip()]
    if not skus:
        return set()

    line_qs = OrderLine.objects.filter(local_sku__in=skus)
    if start:
        line_qs = line_qs.filter(create_date__gte=start)
    if end:
        line_qs = line_qs.filter(create_date__lte=end)
    if shop_ids is not None:
        line_qs = line_qs.filter(shop_id__in=shop_ids)
    pairs = {
        (str(a), str(b))
        for a, b in line_qs.values_list("shop_id", "order_id")
        if a and b
    }

    profit_q = Q(local_sku__in=skus)
    # 组合出库：cost_parts 含 SKU（仅补漏，避免漏单）
    for sku in skus:
        profit_q |= Q(cost_parts__icontains=sku)

    profit_qs = ProfitOrder.objects.filter(profit_q).exclude(
        langex_pack_state="未匹配"
    )
    if start:
        profit_qs = profit_qs.filter(create_date__gte=start)
    if end:
        profit_qs = profit_qs.filter(create_date__lte=end)
    if shop_ids is not None:
        profit_qs = profit_qs.filter(shop_id__in=shop_ids)
    pairs |= {
        (str(a), str(b))
        for a, b in profit_qs.values_list("shop_id", "order_id")
        if a and b
    }
    return pairs


def _load_profits(pairs: set[tuple[str, str]]) -> list[ProfitOrder]:
    if not pairs:
        return []
    shop_ids = {a for a, _ in pairs}
    order_ids = {b for _, b in pairs}
    rows = list(
        ProfitOrder.objects.filter(
            shop_id__in=shop_ids, order_id__in=order_ids
        ).exclude(langex_pack_state="未匹配")
    )
    wanted = pairs
    return [p for p in rows if (str(p.shop_id), str(p.order_id)) in wanted]


def _order_belongs_to_sku(
    p: ProfitOrder,
    lines: list[OrderLine],
    sku: str,
    *,
    qty_map: dict[str, int] | None = None,
) -> bool:
    sku = str(sku or "").strip()
    if not sku:
        return False
    if str(p.local_sku or "").strip() == sku:
        return True
    for ln in lines:
        if str(ln.local_sku or "").strip() == sku:
            return True
    qm = qty_map
    if qm is None:
        qm = _sku_qty_for_order(p.shop_id, p.order_id, profit=p, lines=lines)
    if sku in qm:
        return True
    parts = str(p.cost_parts or "")
    return sku in parts


def _scan_orders_for_skus(
    local_skus: list[str],
    *,
    start: str,
    end: str,
    shop_ids: list[str] | None,
) -> tuple[
    list[tuple[ProfitOrder, PriceLimitResult, list[OrderLine], set[str]]],
    dict[str, dict[str, int]],
]:
    """
    一次扫描：返回 [(profit, limit, lines, touched_skus), ...] 与按 SKU 汇总计数。
    """
    skus = [str(s).strip() for s in local_skus if str(s).strip()]
    counts = {
        s: {"low_count": 0, "high_count": 0, "priced_link_count": 0} for s in skus
    }
    if not skus:
        return [], counts

    pairs = _candidate_pairs(skus, start=start, end=end, shop_ids=shop_ids)
    profits = _load_profits(pairs)
    profits = [
        p
        for p in profits
        if (not start or str(p.create_date or "") >= start)
        and (not end or str(p.create_date or "") <= end)
    ]
    if not profits:
        return [], counts

    profits.sort(
        key=lambda x: (str(x.create_date or ""), str(x.order_id)), reverse=True
    )
    line_pairs = [(str(p.shop_id), str(p.order_id)) for p in profits]
    lines_map = _lines_by_order(line_pairs)

    # 预热限价：只用订单行/profit 上已有 local_sku，避免对每单再 expand
    price_keys: set[str] = set(skus)
    for p in profits:
        if p.local_sku:
            price_keys.add(str(p.local_sku).strip())
        lines = lines_map.get((p.shop_id, p.order_id), [])
        for ln in lines:
            if ln.local_sku:
                price_keys.add(str(ln.local_sku).strip())
    price_cache = _load_unit_prices({k for k in price_keys if k})
    sku_set = set(skus)

    scanned: list[tuple[ProfitOrder, PriceLimitResult, list[OrderLine], set[str]]] = []
    for p in profits:
        lines = lines_map.get((p.shop_id, p.order_id), [])
        qty_map = _sku_qty_for_order(p.shop_id, p.order_id, profit=p, lines=lines)
        touched = {
            s
            for s in skus
            if _order_belongs_to_sku(p, lines, s, qty_map=qty_map)
        }
        if not touched:
            continue
        # 补齐 price_cache 里可能缺的映射 SKU
        missing = [s for s in qty_map if s not in price_cache]
        if missing:
            price_cache.update(_load_unit_prices(set(missing)))
        _, _, sale = _sale_amounts(
            origin=p.origin_sale_price_mxn,
            discount=p.seller_discount_mxn,
            net=p.net_sales_mxn,
        )
        lim = _compute_limit_for_order(
            p.shop_id,
            p.order_id,
            sale,
            profit=p,
            lines=lines,
            price_cache=price_cache,
            pack_state=p.langex_pack_state,
            tracking=p.tracking_id,
        )
        scanned.append((p, lim, lines, touched))
        for s in touched:
            if s not in sku_set:
                continue
            if lim.status == STATUS_BELOW:
                counts[s]["low_count"] += 1
                counts[s]["priced_link_count"] += 1
            elif lim.status == STATUS_ABOVE:
                counts[s]["high_count"] += 1
                counts[s]["priced_link_count"] += 1
            elif lim.status == STATUS_MATCH:
                counts[s]["priced_link_count"] += 1
    return scanned, counts


def batch_sku_order_price_flags(
    local_skus: list[str],
    *,
    start: str = "",
    end: str = "",
    shop_ids: list[str] | None = None,
) -> dict[str, dict[str, int]]:
    """与订单信息页同一套限价结果，按本地 SKU 汇总低于/高于订单数。"""
    today = mexico_today()
    start = _norm_day(start, fallback=today)
    end = _norm_day(end, fallback=start)
    _, counts = _scan_orders_for_skus(
        local_skus, start=start, end=end, shop_ids=shop_ids
    )
    return counts


def _line_images(lines: list[OrderLine]) -> list[str]:
    imgs: list[str] = []
    for ln in lines:
        url = str(getattr(ln, "image_url", "") or "").strip()
        if url and url not in imgs:
            imgs.append(url)
    return imgs


def _outbound_text(p: ProfitOrder, lines: list[OrderLine]) -> str:
    qty_map = _sku_qty_for_order(p.shop_id, p.order_id, profit=p, lines=lines)
    if qty_map:
        return "；".join(f"{sku}×{qty}" for sku, qty in qty_map.items())
    return str(p.local_sku or "") or "—"


def _slim_row(
    p: ProfitOrder,
    lim: PriceLimitResult,
    lines: list[OrderLine],
    *,
    shop_name: str,
    operator_name: str,
    fallback_sku: str,
) -> dict[str, Any]:
    origin, _discount, sale = _sale_amounts(
        origin=p.origin_sale_price_mxn,
        discount=p.seller_discount_mxn,
        net=p.net_sales_mxn,
    )
    lim_d = lim.to_dict()
    return {
        "shop_id": p.shop_id,
        "shop_name": shop_name,
        "operator_name": operator_name,
        "order_id": p.order_id,
        "product_images": _line_images(lines),
        "outbound_sku_text": _outbound_text(p, lines),
        "origin_sale_price_mxn": origin,
        "order_sale_price_mxn": sale,
        "min_sale_price_limit": lim_d.get("min_sale_price_limit"),
        "below_price_amount": lim_d.get("below_price_amount"),
        "above_price_amount": lim_d.get("above_price_amount"),
        "price_limit_status": lim_d.get("price_limit_status"),
        "create_date": p.create_date or "",
        "create_time": p.create_time or "",
        "local_sku": (p.local_sku or fallback_sku or ""),
    }


def list_sku_order_price_compare(
    local_sku: str,
    *,
    side: str = "low",
    start: str = "",
    end: str = "",
    shop_ids: list[str] | None = None,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    """弹窗明细：单次扫描限价，精简字段返回。"""
    sku = str(local_sku or "").strip()
    today = mexico_today()
    start = _norm_day(start, fallback=today)
    end = _norm_day(end, fallback=start)
    side_n = (side or "low").strip().lower()
    if side_n == "high":
        want = STATUS_ABOVE
    elif side_n == "equal":
        want = STATUS_MATCH
    else:
        want = STATUS_BELOW
        side_n = "low"

    empty = {
        "local_sku": sku,
        "side": side_n,
        "start": start,
        "end": end,
        "items": [],
        "orders": [],
        "links": [],
        "low_count": 0,
        "high_count": 0,
        "priced_link_count": 0,
        "total": 0,
        "page": 1,
        "page_size": page_size,
        "note": "数据来自订单信息（同一限价口径）",
        "source": "order_portal",
        "limit_price_mxn": None,
        "product_name": "",
    }
    if not sku:
        empty["note"] = "缺少 local_sku"
        return empty

    scanned, counts = _scan_orders_for_skus(
        [sku], start=start, end=end, shop_ids=shop_ids
    )
    flags = counts.get(sku) or {
        "low_count": 0,
        "high_count": 0,
        "priced_link_count": 0,
    }

    matched = [
        (p, lim, lines) for p, lim, lines, touched in scanned if sku in touched and lim.status == want
    ]
    total = len(matched)
    page = max(1, int(page or 1))
    page_size = min(100, max(1, int(page_size or 50)))
    start_i = (page - 1) * page_size
    page_rows = matched[start_i : start_i + page_size]

    sids = list({p.shop_id for p, _, _ in page_rows})
    names = _shop_names(sids)
    ops = _operator_names(sids)

    items = [
        _slim_row(
            p,
            lim,
            lines,
            shop_name=names.get(p.shop_id, p.shop_id),
            operator_name=ops.get(p.shop_id, ""),
            fallback_sku=sku,
        )
        for p, lim, lines in page_rows
    ]

    return {
        "local_sku": sku,
        "side": side_n,
        "start": start,
        "end": end,
        "items": items,
        "orders": items,
        "links": items,
        "low_count": int(flags.get("low_count") or 0),
        "high_count": int(flags.get("high_count") or 0),
        "priced_link_count": int(flags.get("priced_link_count") or 0),
        "total": total,
        "page": page,
        "page_size": page_size,
        "note": "数据来自订单信息（同一限价口径 · 默认墨西哥业务日）",
        "source": "order_portal",
        "limit_price_mxn": None,
        "product_name": "",
    }
