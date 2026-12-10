"""限价看板聚合：全 SKU 底表 + 库存/销量/限价/到货/上架。"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from django.db.models import Q
from django.utils import timezone

from oversell_app.models import (
    LangexProduct,
    PurchaseHeadwayCost,
    SellingPriceSyncState,
    ShopListingSku,
    SkuLogisticsShipment,
    SkuMetrics,
    SkuSellingPriceLimit,
    StockSnapshot,
)

from . import config as sp_cfg
from .compare import batch_price_flags, classify_links_for_sku


def _serialize_sync(key: str) -> dict[str, Any]:
    obj = SellingPriceSyncState.objects.filter(pk=key).first()
    if not obj:
        return {
            "source_key": key,
            "last_ok": False,
            "last_error": "",
            "last_finished_at": None,
            "last_upserted": 0,
            "last_row_count": 0,
            "last_stats": {},
        }
    return {
        "source_key": obj.source_key,
        "spreadsheet_token": obj.spreadsheet_token,
        "sheet_id": obj.sheet_id,
        "last_ok": obj.last_ok,
        "last_error": obj.last_error,
        "last_started_at": obj.last_started_at.isoformat() if obj.last_started_at else None,
        "last_finished_at": (
            obj.last_finished_at.isoformat() if obj.last_finished_at else None
        ),
        "last_upserted": obj.last_upserted,
        "last_row_count": obj.last_row_count,
        "last_stats": obj.last_stats or {},
    }


def sync_status_payload() -> dict[str, Any]:
    return {
        "price": _serialize_sync(SellingPriceSyncState.KEY_PRICE),
        "logistics": _serialize_sync(SellingPriceSyncState.KEY_LOGISTICS),
        "eta_months": sp_cfg.ETA_MONTHS,
        "order_lookback_days": sp_cfg.ORDER_COMPARE_LOOKBACK_DAYS,
        "pre_sale_divisor": 0.6,
    }


def _all_local_skus() -> list[str]:
    """产品主数据 ∪ 库存 ∪ 限价表 = 全量 SKU（默认全展示）。"""
    skus: set[str] = set()
    skus.update(
        PurchaseHeadwayCost.objects.exclude(local_sku="")
        .values_list("local_sku", flat=True)
    )
    skus.update(
        StockSnapshot.objects.exclude(local_sku="")
        .values_list("local_sku", flat=True)
    )
    skus.update(
        SkuSellingPriceLimit.objects.exclude(local_sku="")
        .values_list("local_sku", flat=True)
    )
    return sorted(s for s in skus if s)


def _logistics_summary_map(skus: list[str]) -> dict[str, dict[str, Any]]:
    """
    按 SKU 聚合多批次物流：
    - 下一票（eta>=今天，取最近；若无未来批次则取最近历史）
    - batch_count / open_batch_count
    - in_transit_qty：未来批次件数合计
    - arrival_14d_qty：eta 落在 [今天, 今天+14] 的件数合计
    """
    if not skus:
        return {}
    today = date.today()
    end_14 = today + timedelta(days=14)
    qs = (
        SkuLogisticsShipment.objects.filter(local_sku__in=skus)
        .exclude(local_sku="")
        .order_by("local_sku", "eta_at", "depart_at", "id")
    )
    buckets: dict[str, list[Any]] = defaultdict(list)
    for row in qs:
        buckets[row.local_sku].append(row)

    out: dict[str, dict[str, Any]] = {}
    for sku, rows in buckets.items():
        batch_count = len(rows)
        open_rows = [r for r in rows if r.eta_at and r.eta_at >= today]
        past_rows = [r for r in rows if r.eta_at and r.eta_at < today]
        next_row = None
        if open_rows:
            next_row = min(
                open_rows,
                key=lambda r: (r.eta_at or date.max, r.depart_at or date.max, r.id),
            )
        elif past_rows:
            next_row = max(
                past_rows,
                key=lambda r: (r.eta_at or date.min, r.depart_at or date.min, r.id),
            )
        elif rows:
            next_row = rows[-1]

        in_transit = sum(
            float(r.qty or r.piece_qty or 0) for r in open_rows
        )
        arrival_14d = sum(
            float(r.qty or r.piece_qty or 0)
            for r in rows
            if r.eta_at and today <= r.eta_at <= end_14
        )
        latest_arrival = None
        for r in rows:
            d = r.eta_at or r.depart_at
            if d is None:
                continue
            if latest_arrival is None or d > latest_arrival:
                latest_arrival = d

        out[sku] = {
            "depart_at": (
                next_row.depart_at.isoformat()
                if next_row and next_row.depart_at
                else None
            ),
            "eta_at": (
                next_row.eta_at.isoformat() if next_row and next_row.eta_at else None
            ),
            "eta_is_default": bool(next_row.eta_is_default) if next_row else False,
            "next_batch_qty": (
                float(next_row.qty or next_row.piece_qty or 0) if next_row else 0
            ),
            "batch_count": batch_count,
            "open_batch_count": len(open_rows),
            "in_transit_qty": in_transit,
            "arrival_14d_qty": arrival_14d,
            "latest_arrival_date": (
                latest_arrival.isoformat() if latest_arrival else None
            ),
            "raw_sku": (next_row.raw_sku if next_row else "") or "",
        }
    return out


def _daily_sales_map(
    skus: list[str],
    *,
    days: int = 14,
) -> dict[str, dict[str, float]]:
    """仅查指定 SKU 的日销（避免全表扫描）。列表页默认不调用。"""
    if not skus:
        return {}
    from django.db.models import Sum

    from oversell import config as oversell_cfg
    from oversell_app.models import OrderLine

    start = (date.today() - timedelta(days=days)).isoformat()
    excluded = set(oversell_cfg.CANCELLED_STATUSES) | set(
        getattr(oversell_cfg, "UNPAID_STATUSES", ()) or ()
    )
    qs = (
        OrderLine.objects.filter(
            local_sku__in=skus,
            create_date__gte=start,
        )
        .exclude(local_sku="")
    )
    if excluded:
        qs = qs.exclude(status__in=list(excluded))
    rows = (
        qs.values("local_sku", "create_date")
        .annotate(qty=Sum("qty"))
        .order_by("local_sku", "create_date")
    )
    out: dict[str, dict[str, float]] = defaultdict(dict)
    for r in rows:
        sku = str(r.get("local_sku") or "")
        d = str(r.get("create_date") or "")[:10]
        if not sku or not d:
            continue
        out[sku][d] = float(r.get("qty") or 0)
    return out


def _trend_from_sold7(sold_7d: float | None) -> list[float]:
    """无日明细时用 7 日销均摊画火花线（仅示意，避免再扫订单）。"""
    if sold_7d is None:
        return [0.0] * 7
    avg = max(0.0, float(sold_7d)) / 7.0
    return [avg] * 7


def _listing_counts(skus: list[str]) -> dict[str, int]:
    if not skus:
        return {}
    from django.db.models import Count

    rows = (
        ShopListingSku.objects.filter(local_sku__in=skus, is_active=True)
        .exclude(product_id="")
        .exclude(sku_id="")
        .values("local_sku")
        .annotate(n=Count("shop_id", distinct=True))
    )
    return {str(r["local_sku"]): int(r["n"]) for r in rows}


def _sku_variants(sku: str) -> list[str]:
    """SKU 变体：去前导零 / 补零，便于对齐蓝舸与飞书货号。"""
    s = str(sku or "").strip()
    if not s:
        return []
    out: list[str] = [s]
    stripped = s.lstrip("0")
    if stripped and stripped != s:
        out.append(stripped)
    if s.isdigit():
        for n in (4, 5, 6):
            padded = s.zfill(n)
            if padded != s:
                out.append(padded)
    # 去重保序
    seen: set[str] = set()
    uniq: list[str] = []
    for x in out:
        if x in seen:
            continue
        seen.add(x)
        uniq.append(x)
    return uniq


def _resolve_map(sku: str, mapping: dict[str, Any]) -> Any | None:
    for key in _sku_variants(sku):
        hit = mapping.get(key)
        if hit is not None:
            return hit
    return None


def _pack_info(
    *,
    size_cm: str,
    weight: float,
    length: float,
    width: float,
    height: float,
) -> str:
    size = (size_cm or "").strip()
    if not size and (length or width or height):
        size = f"{length:g}*{width:g}*{height:g}"
    parts: list[str] = []
    if size:
        parts.append(size)
    if weight and weight > 0:
        parts.append(f"{weight:g}kg")
    return " · ".join(parts) if parts else ""


_FILTER_OPTIONS_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}
_FILTER_OPTIONS_TTL_SEC = 120.0


def _filter_options_cached() -> dict[str, list[str]]:
    import time as _time

    now = _time.time()
    cached = _FILTER_OPTIONS_CACHE.get("data")
    if cached and now - float(_FILTER_OPTIONS_CACHE.get("ts") or 0) < _FILTER_OPTIONS_TTL_SEC:
        return cached
    data = {
        "project_groups": sorted(
            {
                *(
                    PurchaseHeadwayCost.objects.exclude(project_group="")
                    .values_list("project_group", flat=True)
                    .distinct()
                ),
                *(
                    SkuSellingPriceLimit.objects.exclude(project_group="")
                    .values_list("project_group", flat=True)
                    .distinct()
                ),
            }
        ),
        "product_tags": list(
            PurchaseHeadwayCost.objects.exclude(product_tag="")
            .values_list("product_tag", flat=True)
            .distinct()
            .order_by("product_tag")[:200]
        ),
        "statuses": sorted(
            {
                *(
                    PurchaseHeadwayCost.objects.exclude(product_status="")
                    .values_list("product_status", flat=True)
                    .distinct()
                ),
                *(
                    SkuSellingPriceLimit.objects.exclude(status="")
                    .values_list("status", flat=True)
                    .distinct()
                ),
            }
        ),
    }
    _FILTER_OPTIONS_CACHE["ts"] = now
    _FILTER_OPTIONS_CACHE["data"] = data
    return data


def list_board(
    *,
    q: str = "",
    skus: list[str] | None = None,
    project_group: str = "",
    product_tag: str = "",
    status: str = "",
    has_price: str = "",
    has_low: str = "",
    has_high: str = "",
    arrival_soon: str = "",
    page: int = 1,
    page_size: int = 20,
    shop_ids: list[str] | None = None,
) -> dict[str, Any]:
    """
    列表分页在后端完成：先筛 SKU 再 slice，再只对当前页补齐库存/物流/高低价。
    默认「仅有限价」走限价表快路径，避免每次加载全量 3k+ SKU。
    """
    sku_filter = [str(s).strip() for s in (skus or []) if str(s).strip()]
    qn = (q or "").strip().lower()
    need_flag_filter = has_low in ("1", "true") or has_high in ("1", "true")

    # ---- 候选 SKU（尽量在 DB 侧缩小）----
    if has_price == "1":
        price_qs = SkuSellingPriceLimit.objects.exclude(
            selling_price_mxn__isnull=True
        ).exclude(selling_price_mxn__lte=0)
        if project_group:
            price_qs = price_qs.filter(project_group=project_group)
        if status:
            price_qs = price_qs.filter(status=status)
        if sku_filter:
            sku_q = Q()
            for s in sku_filter:
                sku_q |= (
                    Q(local_sku__iexact=s)
                    | Q(multi_sku__iexact=s)
                    | Q(tk_sku__iexact=s)
                    | Q(local_sku__icontains=s)
                )
            price_qs = price_qs.filter(sku_q)
        if qn:
            price_qs = price_qs.filter(
                Q(local_sku__icontains=qn)
                | Q(multi_sku__icontains=qn)
                | Q(tk_sku__icontains=qn)
                | Q(product_name__icontains=qn)
            )
        filtered = list(price_qs.order_by("local_sku").values_list("local_sku", flat=True))
        if product_tag:
            tag_skus = set(
                PurchaseHeadwayCost.objects.filter(
                    local_sku__in=filtered, product_tag=product_tag
                ).values_list("local_sku", flat=True)
            )
            filtered = [s for s in filtered if s in tag_skus]
        priced_total = len(filtered)
        prices = {
            p.local_sku: p
            for p in SkuSellingPriceLimit.objects.filter(local_sku__in=filtered)
        }
    else:
        all_skus = _all_local_skus()
        # 轻量 values 索引，避免加载全量 ORM 大对象
        costs_lite = {
            c["local_sku"]: c
            for c in PurchaseHeadwayCost.objects.filter(local_sku__in=all_skus).values(
                "local_sku",
                "project_group",
                "product_tag",
                "product_status",
                "product_name",
                "spu",
            )
        }
        prices = {
            p.local_sku: p
            for p in SkuSellingPriceLimit.objects.filter(local_sku__in=all_skus)
        }
        sku_filter_l = {s.lower() for s in sku_filter}
        filtered = []
        for sku in all_skus:
            price = prices.get(sku)
            cost = costs_lite.get(sku)
            if sku_filter_l:
                aliases = {
                    sku.lower(),
                    ((price.multi_sku if price else "") or "").lower(),
                    ((price.tk_sku if price else "") or "").lower(),
                }
                if not (sku_filter_l & aliases) and not any(
                    s in sku.lower() for s in sku_filter_l
                ):
                    continue
            if project_group:
                pg = (price.project_group if price and price.project_group else "") or (
                    (cost or {}).get("project_group") or ""
                )
                if pg != project_group:
                    continue
            if product_tag:
                if ((cost or {}).get("product_tag") or "") != product_tag:
                    continue
            if status:
                st = (price.status if price and price.status else "") or (
                    (cost or {}).get("product_status") or ""
                )
                if st != status:
                    continue
            if has_price == "0":
                sp = price.selling_price_mxn if price else None
                if sp is not None and float(sp) > 0:
                    continue
            if qn:
                name = (
                    (price.product_name if price else "")
                    or ((cost or {}).get("product_name") or "")
                ).lower()
                blob = " ".join(
                    [
                        sku.lower(),
                        name,
                        (price.multi_sku if price else "") or "",
                        (price.tk_sku if price else "") or "",
                        ((cost or {}).get("spu") or ""),
                    ]
                ).lower()
                if qn not in blob:
                    continue
            filtered.append(sku)
        priced_set = {
            s
            for s in filtered
            if s in prices
            and prices[s].selling_price_mxn is not None
            and float(prices[s].selling_price_mxn) > 0
        }
        filtered.sort(key=lambda s: (0 if s in priced_set else 1, s))
        priced_total = len(priced_set)

    if arrival_soon in ("1", "true", "yes"):
        end = date.today() + timedelta(days=sp_cfg.ARRIVAL_ALERT_DAYS)
        soon = set(
            SkuLogisticsShipment.objects.filter(
                eta_at__gte=date.today(),
                eta_at__lte=end,
            )
            .exclude(local_sku="")
            .values_list("local_sku", flat=True)
        )
        filtered = [s for s in filtered if s in soon]

    # 高低价筛：仅对候选做 flags（可能较慢；默认筛选不会走这里）
    if need_flag_filter and filtered:
        limit_map_all = {
            s: (prices[s].selling_price_mxn if s in prices else None) for s in filtered
        }
        # 缺价对象补齐
        missing = [s for s in filtered if s not in prices]
        if missing:
            for p in SkuSellingPriceLimit.objects.filter(local_sku__in=missing):
                prices[p.local_sku] = p
                limit_map_all[p.local_sku] = p.selling_price_mxn
        flags_all = batch_price_flags(filtered, limit_map_all, shop_ids=shop_ids)
        if has_low in ("1", "true"):
            filtered = [s for s in filtered if flags_all.get(s, {}).get("low_count", 0) > 0]
        if has_high in ("1", "true"):
            filtered = [
                s for s in filtered if flags_all.get(s, {}).get("high_count", 0) > 0
            ]

    total = len(filtered)
    page = max(1, int(page or 1))
    page_size = min(100, max(1, int(page_size or 20)))
    start_i = (page - 1) * page_size
    page_skus = filtered[start_i : start_i + page_size]

    # ---- 仅当前页补齐 ----
    if page_skus:
        for p in SkuSellingPriceLimit.objects.filter(local_sku__in=page_skus):
            prices[p.local_sku] = p
    costs = {
        c.local_sku: c
        for c in PurchaseHeadwayCost.objects.filter(local_sku__in=page_skus)
    }
    metrics = {m.local_sku: m for m in SkuMetrics.objects.filter(local_sku__in=page_skus)}
    stocks = {s.local_sku: s for s in StockSnapshot.objects.filter(local_sku__in=page_skus)}
    lx_keys: set[str] = set()
    for s in page_skus:
        lx_keys.update(_sku_variants(s))
    langex = {
        p.local_sku: p
        for p in LangexProduct.objects.filter(local_sku__in=list(lx_keys))
    }
    logistics_map = _logistics_summary_map(page_skus)
    list_counts = _listing_counts(page_skus)
    limit_map = {
        s: (prices[s].selling_price_mxn if s in prices else None) for s in page_skus
    }
    flags = batch_price_flags(page_skus, limit_map, shop_ids=shop_ids)

    today = date.today()
    # 近 7 日键：今天 → 6 天前（与表头从近到远一致）
    day_keys = [(today - timedelta(days=i)).isoformat() for i in range(7)]
    # 仅当前页拉真实日销，避免全表扫描
    daily_map = _daily_sales_map(page_skus, days=7)

    items: list[dict[str, Any]] = []
    for sku in page_skus:
        cost = costs.get(sku) or _resolve_map(sku, costs)
        price = prices.get(sku) or _resolve_map(sku, prices)
        m = metrics.get(sku)
        st = stocks.get(sku)
        lx = _resolve_map(sku, langex)
        lg = logistics_map.get(sku) or {}
        fl = flags.get(sku) or {}

        selling = price.selling_price_mxn if price else None
        pre_sale = (
            round(float(selling) / 0.6, 2) if selling and float(selling) > 0 else None
        )
        weight = float(lx.weight_kg) if lx and lx.weight_kg else float(
            cost.weight_kg if cost else 0
        )
        length = float(lx.length_cm) if lx else 0.0
        width = float(lx.width_cm) if lx else 0.0
        height = float(lx.height_cm) if lx else 0.0
        size_cm = (cost.size_cm if cost and cost.size_cm else "") or ""
        if not size_cm and (length or width or height):
            size_cm = f"{length:g}*{width:g}*{height:g}"
        pack = _pack_info(
            size_cm=size_cm,
            weight=weight,
            length=length,
            width=width,
            height=height,
        )

        v = float(m.v) if m and m.v is not None else None
        forecast_7d = round(v * 7, 2) if v is not None else None
        # 列表页用 SkuMetrics，避免再扫订单日销全表
        sold_7 = float(m.sold_7d) if m and m.sold_7d is not None else None
        sold_14 = float(m.sold_14d) if m and m.sold_14d is not None else None
        sold_yesterday = (
            round(float(m.sold_3d) / 3.0, 2)
            if m and m.sold_3d is not None
            else None
        )
        by_day = daily_map.get(sku) or {}
        daily_sales_7d = [
            {"date": k, "qty": float(by_day.get(k) or 0)} for k in day_keys
        ]
        # 火花线按时间正序（旧→新）便于读趋势；日列仍用 day_keys（新→旧）
        trend_7d = [float(by_day.get(k) or 0) for k in reversed(day_keys)]
        if not any(trend_7d) and sold_7:
            trend_7d = _trend_from_sold7(sold_7)

        over_age_qty = int(st.age_qty_90_plus) if st else 0

        image_url = ""
        cost_id = None
        if cost is not None:
            cost_id = cost.id
            if cost.image_file or cost.image_key:
                image_url = f"/api/tiktok/selling-price/image/{cost.id}/"

        items.append(
            {
                "local_sku": sku,
                "cost_id": cost_id,
                "image_url": image_url,
                "multi_sku": (price.multi_sku if price else "") or sku,
                "tk_sku": (price.tk_sku if price else "") or "",
                "product_name": (
                    (price.product_name if price else "")
                    or (cost.product_name if cost else "")
                    or (lx.product_name if lx else "")
                    or ""
                ),
                "project_group": (
                    (price.project_group if price else "")
                    or (cost.project_group if cost else "")
                    or ""
                ),
                "product_tag": (cost.product_tag if cost else "") or "",
                "spu": (cost.spu if cost else "") or "",
                "spu_name": (cost.spu_name if cost else "") or "",
                "status": (
                    (price.status if price else "")
                    or (cost.product_status if cost else "")
                    or ""
                ),
                "weight_kg": weight,
                "length_cm": length,
                "width_cm": width,
                "height_cm": height,
                "size_cm": size_cm,
                "pack_info": pack,
                "avail": (
                    int(st.avail)
                    if st is not None
                    else (int(m.avail) if m and m.avail is not None else None)
                ),
                "lock_qty": int(st.lock_qty) if st else 0,
                "broken": int(st.broken) if st else 0,
                "over_age_qty": over_age_qty,
                "stock_age_days": (
                    float(st.stock_age_days)
                    if st and st.stock_age_days is not None
                    else None
                ),
                "storage_fee_today": None,
                "sold_yesterday": sold_yesterday,
                "sold_7d": sold_7,
                "sold_14d": sold_14,
                "daily_sales_7d": daily_sales_7d,
                "trend_7d": trend_7d,
                "arrival_14d_qty": lg.get("arrival_14d_qty") or 0,
                "latest_arrival_date": lg.get("latest_arrival_date"),
                "batch_count": int(lg.get("batch_count") or 0),
                "open_batch_count": int(lg.get("open_batch_count") or 0),
                "next_batch_qty": lg.get("next_batch_qty") or 0,
                "logistics_in_transit_qty": lg.get("in_transit_qty") or 0,
                "forecast_7d": forecast_7d,
                "days_left": (
                    float(m.days_left) if m and m.days_left is not None else None
                ),
                "sales_tag": (m.sales_tag if m else "") or "",
                "cost_cny": (
                    price.cost_cny
                    if price and price.cost_cny is not None
                    else (float(cost.purchase_price) if cost else None)
                ),
                "headway_cny": float(cost.headway_price) if cost else None,
                "selling_price_mxn": selling,
                "pre_sale_price_mxn": pre_sale,
                "price_changed_at": (
                    price.price_changed_at.isoformat()
                    if price and price.price_changed_at
                    else None
                ),
                "price_synced_at": (
                    price.synced_at.isoformat()
                    if price and price.synced_at
                    else (price.updated_at.isoformat() if price else None)
                ),
                "depart_at": lg.get("depart_at"),
                "eta_at": lg.get("eta_at"),
                "eta_is_default": lg.get("eta_is_default"),
                "listing_count": int(list_counts.get(sku) or 0),
                "low_count": int(fl.get("low_count") or 0),
                "high_count": int(fl.get("high_count") or 0),
                "priced_link_count": int(fl.get("priced_link_count") or 0),
                "source": (price.source if price else "") or "",
                "in_transit_qty": (
                    price.in_transit_qty
                    if price and price.in_transit_qty is not None
                    else lg.get("in_transit_qty")
                ),
            }
        )

    return {
        "items": items,
        "total": total,
        "priced_total": priced_total,
        "page": page,
        "page_size": page_size,
        "day_keys": day_keys,
        "filter_options": _filter_options_cached(),
        "sync": sync_status_payload(),
    }


def get_price_links(
    local_sku: str,
    *,
    side: str = "low",
    shop_ids: list[str] | None = None,
) -> dict[str, Any]:
    sku = (local_sku or "").strip()
    limit_obj = SkuSellingPriceLimit.objects.filter(pk=sku).first()
    limit = limit_obj.selling_price_mxn if limit_obj else None
    if limit is None:
        cost = PurchaseHeadwayCost.objects.filter(local_sku=sku).first()
        # 无限价时仍返回结构
        _ = cost
    data = classify_links_for_sku(sku, limit, shop_ids=shop_ids)
    side_n = (side or "low").strip().lower()
    if side_n == "high":
        links = data.get("high") or []
    elif side_n == "equal":
        links = data.get("equal") or []
    else:
        links = data.get("low") or []
    name = ""
    if limit_obj:
        name = limit_obj.product_name or ""
    if not name:
        c = PurchaseHeadwayCost.objects.filter(local_sku=sku).first()
        name = (c.product_name if c else "") or ""
    return {
        "local_sku": sku,
        "side": side_n,
        "limit_price_mxn": limit,
        "product_name": name,
        "links": links,
        "low_count": data.get("low_count") or 0,
        "high_count": data.get("high_count") or 0,
        "priced_link_count": data.get("priced_link_count") or 0,
        "lookback_days": data.get("lookback_days"),
        "note": data.get("note") or "",
    }


def get_shop_listing_modal(
    local_sku: str,
    *,
    team: str = "",
    allowed_shop_ids: list[str] | set[str] | None = None,
) -> dict[str, Any]:
    """已上架 + 未上架店铺弹窗。"""
    from oversell.missing_shops import get_sku_missing_shops
    from oversell_app.models import Shop

    base = get_sku_missing_shops(
        local_sku,
        team=team,
        allowed_shop_ids=allowed_shop_ids,
    )
    if not base.get("ok"):
        return base

    sku = str(local_sku or "").strip()
    from oversell.sku_links import _AliasIndex

    alias = _AliasIndex()
    members = list(alias.members(sku))
    missing_ids = {str(x.get("shop_id")) for x in (base.get("missing_shops") or [])}

    listed_qs = (
        ShopListingSku.objects.filter(
            local_sku__in=members or [sku],
            is_active=True,
            product_status__iexact="ACTIVATE",
        )
        .exclude(product_id="")
        .exclude(sku_id="")
    )
    if allowed_shop_ids is not None:
        listed_qs = listed_qs.filter(shop_id__in=list(allowed_shop_ids))

    listed_rows_raw = list(
        listed_qs.values("shop_id", "seller_sku", "product_id", "sku_id", "product_title")
        .distinct()
    )
    shop_ids = {str(r["shop_id"]) for r in listed_rows_raw}
    shop_map = {
        str(s.shop_id): s
        for s in Shop.objects.filter(shop_id__in=list(shop_ids))
    }
    listed_items: list[dict[str, Any]] = []
    seen_shop: set[str] = set()
    for r in listed_rows_raw:
        sid = str(r["shop_id"])
        if sid in seen_shop:
            continue
        seen_shop.add(sid)
        sh = shop_map.get(sid)
        listed_items.append(
            {
                "shop_id": sid,
                "shop_name": (sh.name if sh else "") or "",
                "team": (sh.team if sh else "") or "",
                "team_label": (
                    dict(Shop.TEAM_CHOICES).get(sh.team, "") if sh else ""
                )
                or "—",
                "seller_sku": r.get("seller_sku") or "",
                "product_title": r.get("product_title") or "",
                "status": "listed",
            }
        )

    missing_items = []
    for m in base.get("missing_shops") or []:
        missing_items.append({**m, "status": "missing"})

    return {
        **base,
        "listed_shops": listed_items,
        "shops": listed_items + missing_items,
        "listed_shop_count": len(listed_items),
        "missing_shop_count": len(missing_items),
    }


def update_sku_price_info(
    *,
    local_sku: str,
    selling_price_mxn: float | None = None,
    product_name: str | None = None,
    project_group: str | None = None,
    product_tag: str | None = None,
    spu: str | None = None,
    spu_name: str | None = None,
    new_local_sku: str | None = None,
    updated_by: str = "",
) -> dict[str, Any]:
    """编辑限价及相关主数据（写限价表 + 成本目录）。"""
    sku = (local_sku or "").strip()
    if not sku:
        raise ValueError("local_sku 必填")

    target = (new_local_sku or "").strip() or sku
    if target != sku:
        raise ValueError("暂不支持直接改货号主键，请保持 SKU 不变（可改名称/SPU/限价）")

    now = timezone.now()

    price = SkuSellingPriceLimit.objects.filter(pk=sku).first()
    if price is None:
        price = SkuSellingPriceLimit(local_sku=sku)
    if selling_price_mxn is not None:
        try:
            new_f = float(selling_price_mxn)
        except (TypeError, ValueError) as exc:
            raise ValueError("selling_price_mxn 无效") from exc
        old = price.selling_price_mxn
        if old is None or abs(float(old) - new_f) > 1e-6:
            price.price_changed_at = now
        price.selling_price_mxn = new_f
    if product_name is not None:
        price.product_name = str(product_name)[:512]
    if project_group is not None:
        price.project_group = str(project_group)[:64]
    price.source = SkuSellingPriceLimit.SOURCE_PORTAL
    price.updated_by = updated_by or "portal"
    price.updated_at = now
    price.synced_at = now
    price.save()

    cost = PurchaseHeadwayCost.objects.filter(local_sku=sku).first()
    if cost is None:
        cost = PurchaseHeadwayCost(local_sku=sku)
    if product_name is not None:
        cost.product_name = str(product_name)[:256]
    if project_group is not None:
        cost.project_group = str(project_group)[:64]
    if product_tag is not None:
        cost.product_tag = str(product_tag)[:64]
    if spu is not None:
        cost.spu = str(spu)[:64]
    if spu_name is not None:
        cost.spu_name = str(spu_name)[:256]
    cost.updated_by = updated_by or "portal"
    cost.updated_at = now
    cost.save()

    return {
        "local_sku": sku,
        "selling_price_mxn": price.selling_price_mxn,
        "price_changed_at": (
            price.price_changed_at.isoformat() if price.price_changed_at else None
        ),
        "product_name": cost.product_name,
        "project_group": cost.project_group,
        "product_tag": cost.product_tag,
        "spu": cost.spu,
        "image_url": (
            f"/api/tiktok/selling-price/image/{cost.id}/"
            if (cost.image_file or cost.image_key)
            else ""
        ),
        "cost_id": cost.id,
    }


def upload_sku_image(
    *,
    local_sku: str,
    file_bytes: bytes,
    filename: str = "",
    updated_by: str = "",
) -> dict[str, Any]:
    """上传/替换产品图，写入 PurchaseHeadwayCost.image_file。"""
    import re
    import uuid
    from pathlib import Path

    from django.conf import settings
    from django.utils import timezone as dj_tz

    sku = (local_sku or "").strip()
    if not sku:
        raise ValueError("local_sku 必填")
    if not file_bytes:
        raise ValueError("图片文件为空")
    if len(file_bytes) > 8 * 1024 * 1024:
        raise ValueError("图片不能超过 8MB")

    name = (filename or "upload.jpg").lower()
    ext = Path(name).suffix.lower()
    allowed = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
    if ext not in allowed:
        # 按魔数兜底
        if file_bytes[:3] == b"\xff\xd8\xff":
            ext = ".jpg"
        elif file_bytes[:8] == b"\x89PNG\r\n\x1a\n":
            ext = ".png"
        elif file_bytes[:4] == b"RIFF" and file_bytes[8:12] == b"WEBP":
            ext = ".webp"
        elif file_bytes[:6] in (b"GIF87a", b"GIF89a"):
            ext = ".gif"
        else:
            raise ValueError("仅支持 jpg/png/webp/gif")

    safe_sku = re.sub(r"[^\w.\-]+", "_", sku)[:48] or "sku"
    rel = f"sku_info_images/{safe_sku}_{uuid.uuid4().hex[:10]}{ext}"
    dest = Path(settings.MEDIA_ROOT) / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(file_bytes)

    now = dj_tz.now()
    cost = PurchaseHeadwayCost.objects.filter(local_sku=sku).first()
    if cost is None:
        cost = PurchaseHeadwayCost(local_sku=sku)
    cost.image_file = rel
    cost.updated_by = updated_by or "portal"
    cost.updated_at = now
    cost.save()

    return {
        "local_sku": sku,
        "cost_id": cost.id,
        "image_url": f"/api/tiktok/selling-price/image/{cost.id}/",
        "image_file": rel,
    }


def _alert_cost_enrich(skus: list[str]) -> dict[str, dict[str, Any]]:
    """告警卡片：图片 / 标签 / 名称。"""
    if not skus:
        return {}
    out: dict[str, dict[str, Any]] = {}
    for c in PurchaseHeadwayCost.objects.filter(local_sku__in=skus):
        out[c.local_sku] = {
            "image_url": (
                f"/api/tiktok/selling-price/image/{c.id}/"
                if (c.image_file or c.image_key)
                else ""
            ),
            "product_tag": c.product_tag or "",
            "product_name": c.product_name or "",
            "project_group": c.project_group or "",
            "product_status": c.product_status or "",
            "spu": c.spu or "",
        }
    return out


def list_alerts() -> dict[str, Any]:
    today = date.today()
    arrival_end = today + timedelta(days=sp_cfg.ARRIVAL_ALERT_DAYS)

    # 到货：按 SKU 聚合多批次（件数合计 + 最近一票 ETA）
    ship_rows = list(
        SkuLogisticsShipment.objects.filter(
            eta_at__gte=today,
            eta_at__lte=arrival_end,
        )
        .exclude(local_sku="")
        .order_by("eta_at", "id")
        .values(
            "local_sku",
            "raw_sku",
            "product_name",
            "depart_at",
            "eta_at",
            "eta_is_default",
            "qty",
            "piece_qty",
        )
    )
    arrival_bucket: dict[str, dict[str, Any]] = {}
    for row in ship_rows:
        sku = str(row.get("local_sku") or "").strip()
        if not sku:
            continue
        qty = float(row.get("qty") or row.get("piece_qty") or 0)
        cur = arrival_bucket.get(sku)
        if cur is None:
            arrival_bucket[sku] = {
                "local_sku": sku,
                "raw_sku": row.get("raw_sku") or sku,
                "product_name": row.get("product_name") or "",
                "depart_at": row.get("depart_at"),
                "eta_at": row.get("eta_at"),
                "eta_is_default": bool(row.get("eta_is_default")),
                "qty": qty,
                "batch_count": 1,
            }
        else:
            cur["qty"] = float(cur.get("qty") or 0) + qty
            cur["batch_count"] = int(cur.get("batch_count") or 0) + 1
            # 保留更近的 ETA
            eta = row.get("eta_at")
            if eta and (cur.get("eta_at") is None or eta < cur["eta_at"]):
                cur["eta_at"] = eta
                cur["depart_at"] = row.get("depart_at")
                cur["eta_is_default"] = bool(row.get("eta_is_default"))
                if row.get("product_name"):
                    cur["product_name"] = row.get("product_name")

    arrivals = sorted(
        arrival_bucket.values(),
        key=lambda x: (x.get("eta_at") or date.max, x.get("local_sku") or ""),
    )
    arrival_skus = [str(a["local_sku"]) for a in arrivals]
    arrival_costs = _alert_cost_enrich(arrival_skus)
    for a in arrivals:
        meta = arrival_costs.get(a["local_sku"]) or {}
        a["image_url"] = meta.get("image_url") or ""
        a["product_tag"] = meta.get("product_tag") or ""
        a["project_group"] = meta.get("project_group") or ""
        a["product_status"] = meta.get("product_status") or ""
        if not a.get("product_name"):
            a["product_name"] = meta.get("product_name") or ""
        if a.get("depart_at"):
            a["depart_at"] = a["depart_at"].isoformat()
        if a.get("eta_at"):
            a["eta_at"] = a["eta_at"].isoformat()

    since = timezone.now() - timedelta(days=sp_cfg.PRICE_UPDATE_ALERT_DAYS)
    price_updates = list(
        SkuSellingPriceLimit.objects.filter(
            Q(price_changed_at__gte=since)
            | Q(price_changed_at__isnull=True, synced_at__gte=since)
        )
        .exclude(selling_price_mxn__isnull=True)
        .order_by("-price_changed_at", "-synced_at")[:200]
        .values(
            "local_sku",
            "product_name",
            "selling_price_mxn",
            "project_group",
            "status",
            "price_changed_at",
            "synced_at",
            "updated_by",
            "source",
        )
    )
    price_skus = [str(p["local_sku"]) for p in price_updates]
    price_costs = _alert_cost_enrich(price_skus)
    for p in price_updates:
        changed = p.get("price_changed_at") or p.get("synced_at")
        if p.get("price_changed_at"):
            p["price_changed_at"] = p["price_changed_at"].isoformat()
        if p.get("synced_at"):
            p["synced_at"] = p["synced_at"].isoformat()
        p["changed_at"] = changed.isoformat() if changed else None
        meta = price_costs.get(str(p["local_sku"])) or {}
        p["image_url"] = meta.get("image_url") or ""
        p["product_tag"] = meta.get("product_tag") or ""
        p["product_status"] = meta.get("product_status") or p.get("status") or ""
        if not p.get("product_name"):
            p["product_name"] = meta.get("product_name") or ""
        if not p.get("project_group"):
            p["project_group"] = meta.get("project_group") or ""

    return {
        "arrival_alerts": arrivals,
        "arrival_alert_days": sp_cfg.ARRIVAL_ALERT_DAYS,
        "arrival_sku_count": len(arrivals),
        "price_update_alerts": price_updates,
        "price_update_alert_days": sp_cfg.PRICE_UPDATE_ALERT_DAYS,
        "price_update_sku_count": len(price_updates),
    }
