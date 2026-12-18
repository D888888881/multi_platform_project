"""订单列表 / 详情 / 合计聚合（只读 DB）。"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from django.db.models import Q, Sum

from oversell_app.models import (
    OrderLine,
    ProfitOrder,
    PurchaseHeadwayCost,
    RunCursor,
    Shop,
    SkuMetrics,
    SkuSellingPriceLimit,
    StockSnapshot,
)

from . import config as cfg
from .price_limit import (
    STATUS_UNCOMPUTABLE,
    PriceLimitResult,
    compute_price_limit_from_parts,
)


def _shop_names(shop_ids: list[str]) -> dict[str, str]:
    if not shop_ids:
        return {}
    return {
        str(s.shop_id): (s.name or s.shop_id)
        for s in Shop.objects.filter(shop_id__in=shop_ids)
    }


def _operator_names(shop_ids: list[str]) -> dict[str, str]:
    """店铺 → 运营展示名（有绑定则取）。"""
    out: dict[str, str] = {}
    if not shop_ids:
        return out
    try:
        from accounts.models import ShopAssignment

        qs = (
            ShopAssignment.objects.filter(shop_id__in=shop_ids)
            .select_related("user", "user__operator_profile")
            .order_by("shop_id", "id")
        )
        for row in qs:
            sid = str(getattr(row, "shop_id", "") or "")
            if not sid or sid in out:
                continue
            profile = getattr(getattr(row, "user", None), "operator_profile", None)
            name = (
                (getattr(profile, "display_name", None) or "")
                or getattr(getattr(row, "user", None), "username", "")
                or ""
            )
            if name:
                out[sid] = str(name)
    except Exception:
        pass
    return out


def shop_ids_for_operator(operator_user_id: int | str | None) -> list[str] | None:
    """
    按运营用户解析绑定店铺。
    None = 未指定运营；[] = 指定了但无绑定店。
    """
    if operator_user_id is None or str(operator_user_id).strip() == "":
        return None
    try:
        uid = int(operator_user_id)
    except (TypeError, ValueError):
        return []
    try:
        from accounts.models import ShopAssignment

        return [
            str(sid).strip()
            for sid in ShopAssignment.objects.filter(user_id=uid)
            .values_list("shop_id", flat=True)
            .distinct()
            if str(sid or "").strip()
        ]
    except Exception:
        return []


def apply_operator_shop_scope(
    shop_ids: list[str] | None,
    operator_user_id: int | str | None,
) -> list[str] | None:
    """在可见店铺范围内再按运营绑定店求交。"""
    op_shops = shop_ids_for_operator(operator_user_id)
    if op_shops is None:
        return shop_ids
    if shop_ids is None:
        return op_shops
    allowed = set(op_shops)
    return [s for s in shop_ids if s in allowed]


def _job_freshness() -> dict[str, str]:
    keys = (
        "oversell_job_last_start",
        "oversell_job_last_end",
        "oversell_job_last_status",
        "oversell_job_last_error",
        "oversell_job_last_duration_sec",
    )
    cursors = {
        c.key: c.value
        for c in RunCursor.objects.filter(key__in=keys)
    }
    return {
        "job_last_start": cursors.get("oversell_job_last_start") or "",
        "job_last_end": cursors.get("oversell_job_last_end") or "",
        "job_last_status": cursors.get("oversell_job_last_status") or "",
        "job_last_error": cursors.get("oversell_job_last_error") or "",
        "job_last_duration_sec": cursors.get("oversell_job_last_duration_sec") or "",
    }


def _parse_cost_parts(cost_parts: str) -> dict[str, int]:
    out: dict[str, int] = {}
    raw = str(cost_parts or "").strip()
    if not raw:
        return out
    for seg in raw.split("+"):
        piece = seg.strip()
        if not piece or "×" not in piece:
            continue
        sku_part, _, qraw = piece.rpartition("×")
        sku = str(sku_part).strip()
        if not sku or not str(qraw).strip().isdigit():
            continue
        q = max(1, int(qraw))
        out[sku] = out.get(sku, 0) + q
    return out


def _sale_amounts(
    *,
    origin: float | None,
    discount: float | None,
    net: float | None,
) -> tuple[float | None, float | None, float | None]:
    o = None if origin is None else float(origin)
    d = None if discount is None else float(discount)
    if net is not None:
        n = float(net)
    elif o is not None:
        n = round(o - (d or 0.0), 2)
    else:
        n = None
    return o, d, n


def _sku_qty_for_order(
    shop_id: str,
    order_id: str,
    *,
    profit: ProfitOrder | None = None,
    lines: list[OrderLine] | None = None,
) -> dict[str, int]:
    """优先 cost_parts / 已映射 local_sku 行。"""
    if profit is not None:
        parts = _parse_cost_parts(getattr(profit, "cost_parts", "") or "")
        if parts:
            return parts
        local = str(getattr(profit, "local_sku", "") or "").strip()
        if local:
            return {local: max(1, int(getattr(profit, "qty", 1) or 1))}

    qty: dict[str, int] = {}
    for ln in lines or []:
        local = str(getattr(ln, "local_sku", "") or "").strip()
        if not local:
            continue
        qty[local] = qty.get(local, 0) + max(1, int(getattr(ln, "qty", 1) or 1))
    if qty:
        return qty
    return {}


def _price_value(raw: Any) -> float | None:
    try:
        if raw is None:
            return None
        v = float(raw)
        return v if v > 0 else None
    except (TypeError, ValueError):
        return None


def _load_unit_prices(skus: set[str]) -> dict[str, float | None]:
    """
    复用限价管理价格表 SkuSellingPriceLimit。

    订单映射 SKU 常与表主键不完全一致，例如：
    - 订单 local_sku=TK-TX-XDG1 → 表 multi_sku=TK-TX-XDG1 / local_sku=TX-XDG1
    - 订单 local_sku=TK-AFS-xxx → 表 tk_sku=TK-AFS-xxx
    因此按 local_sku / multi_sku / tk_sku 依次匹配（与限价看板检索口径一致）。
    """
    if not skus:
        return {}
    wanted = {str(s).strip() for s in skus if str(s).strip()}
    out: dict[str, float | None] = {s: None for s in wanted}
    if not wanted:
        return out

    # 1) 主键精确命中
    for r in SkuSellingPriceLimit.objects.filter(local_sku__in=list(wanted)).values(
        "local_sku", "selling_price_mxn"
    ):
        sku = str(r["local_sku"])
        out[sku] = _price_value(r.get("selling_price_mxn"))

    missing = [s for s, v in out.items() if v is None]
    if not missing:
        return out

    # 2) multi_sku / tk_sku 精确命中（批量）
    from django.db.models import Q

    q = Q()
    for s in missing:
        q |= Q(multi_sku__iexact=s) | Q(tk_sku__iexact=s) | Q(local_sku__iexact=s)
    rows = list(
        SkuSellingPriceLimit.objects.filter(q)
        .exclude(selling_price_mxn__isnull=True)
        .exclude(selling_price_mxn__lte=0)
        .values("local_sku", "multi_sku", "tk_sku", "selling_price_mxn")
    )
    # 建立别名 → 价格
    alias_price: dict[str, float] = {}
    for r in rows:
        price = _price_value(r.get("selling_price_mxn"))
        if price is None:
            continue
        for key in (
            str(r.get("local_sku") or "").strip(),
            str(r.get("multi_sku") or "").strip(),
            str(r.get("tk_sku") or "").strip(),
        ):
            if not key:
                continue
            # 大小写不敏感索引
            alias_price.setdefault(key, price)
            alias_price.setdefault(key.upper(), price)

    for s in missing:
        hit = alias_price.get(s) or alias_price.get(s.upper())
        if hit is not None:
            out[s] = hit
            continue
        # 3) 弱兜底：去掉常见 TK- 前缀再匹配一次
        alt = s[3:] if s.upper().startswith("TK-") else ""
        if alt:
            hit = alias_price.get(alt) or alias_price.get(alt.upper())
            if hit is None:
                row = (
                    SkuSellingPriceLimit.objects.filter(
                        Q(local_sku__iexact=alt)
                        | Q(multi_sku__iexact=alt)
                        | Q(tk_sku__iexact=alt)
                        | Q(local_sku__iexact=s)
                        | Q(multi_sku__iexact=s)
                        | Q(tk_sku__iexact=s)
                    )
                    .exclude(selling_price_mxn__isnull=True)
                    .exclude(selling_price_mxn__lte=0)
                    .values("selling_price_mxn")
                    .first()
                )
                if row:
                    hit = _price_value(row.get("selling_price_mxn"))
            if hit is not None:
                out[s] = hit
    return out


def _tracking_placeholder(tracking: str | None) -> bool:
    tid = str(tracking or "").strip()
    if not tid:
        return True
    return tid in {"暂无订单", "暂无出货记录", "-", "—", "无"}


def _outbound_unmatched(
    *,
    pack_state: str | None = None,
    tracking: str | None = None,
) -> bool:
    """蓝舸未匹配或无有效运单：不算限价销售 / 限价差额。"""
    st = str(pack_state or "").strip()
    if st == "未匹配":
        return True
    return _tracking_placeholder(tracking)


def _strip_sale_diff(result: PriceLimitResult) -> PriceLimitResult:
    """保留限价标准（若有），清空限价销售与差额。"""
    result.low_price_sale = ""
    result.below_price_amount = None
    result.above_price_amount = None
    # 未出库匹配时不参与低于/高于限价筛选
    result.status = STATUS_UNCOMPUTABLE
    return result


def _compute_limit_for_order(
    shop_id: str,
    order_id: str,
    order_sale_price: float | None,
    *,
    profit: ProfitOrder | None = None,
    lines: list[OrderLine] | None = None,
    price_cache: dict[str, float | None] | None = None,
    pack_state: str | None = None,
    tracking: str | None = None,
) -> PriceLimitResult:
    sku_qty = _sku_qty_for_order(shop_id, order_id, profit=profit, lines=lines)
    if not sku_qty:
        return PriceLimitResult()
    if price_cache is None:
        prices = _load_unit_prices(set(sku_qty.keys()))
    else:
        missing = [s for s in sku_qty if s not in price_cache]
        if missing:
            price_cache.update(_load_unit_prices(set(missing)))
        prices = {s: price_cache.get(s) for s in sku_qty}
    result = compute_price_limit_from_parts(sku_qty, prices, order_sale_price)
    # 出库未匹配 / 暂无运单：不算限价销售与差额
    if _outbound_unmatched(pack_state=pack_state, tracking=tracking):
        return _strip_sale_diff(result)
    return result


def _metrics_map(skus: set[str]) -> dict[str, dict[str, Any]]:
    if not skus:
        return {}
    out: dict[str, dict[str, Any]] = {}
    for m in SkuMetrics.objects.filter(local_sku__in=list(skus)):
        out[m.local_sku] = {
            "local_sku": m.local_sku,
            "avail": m.avail,
            "v": m.v,
            "days_left": m.days_left,
            "sales_tag": m.sales_tag or "",
            "life_tag": m.life_tag or "",
            "sold_3d": m.sold_3d,
            "sold_7d": m.sold_7d,
            "sold_14d": m.sold_14d,
            "is_clearance": bool(m.is_clearance),
            "is_stockout": bool(m.is_stockout),
        }
    stock = {
        s.local_sku: s
        for s in StockSnapshot.objects.filter(local_sku__in=list(skus))
    }
    for sku in skus:
        base = out.setdefault(
            sku,
            {
                "local_sku": sku,
                "avail": None,
                "v": None,
                "days_left": None,
                "sales_tag": "",
                "life_tag": "",
                "sold_3d": None,
                "sold_7d": None,
                "sold_14d": None,
                "is_clearance": False,
                "is_stockout": False,
            },
        )
        st = stock.get(sku)
        if st is not None:
            base["stock_avail"] = st.avail
            base["langex_avail"] = st.langex_avail
            base["lock_qty"] = int(getattr(st, "lock_qty", 0) or 0)
            if base.get("avail") is None:
                base["avail"] = st.avail
        else:
            base.setdefault("stock_avail", None)
            base.setdefault("langex_avail", None)
            base.setdefault("lock_qty", 0)
    return out


def _image_map(skus: set[str]) -> dict[str, str]:
    """local_sku → 限价/成本目录产品图 URL。"""
    if not skus:
        return {}
    out: dict[str, str] = {}
    for c in PurchaseHeadwayCost.objects.filter(local_sku__in=list(skus)).only(
        "id", "local_sku", "image_file", "image_key"
    ):
        if c.image_file or c.image_key:
            out[str(c.local_sku)] = f"/api/tiktok/selling-price/image/{c.id}/"
    return out


def _exchange_rate() -> float:
    try:
        from profit.formula_settings import load_rates

        rates = load_rates(use_cache=True)
        return float(rates.get("exchange_rate") or 0) or 0.0
    except Exception:
        return 0.0


# 寄样品：净销售≈0（与 tk_profit_calc.is_sample_order 同口径）
_SAMPLE_NET_EPS = 0.01


def _is_sample_sale(
    sale: float | None,
    origin: float | None = None,
    discount: float | None = None,
) -> bool:
    if sale is not None:
        return float(sale) <= _SAMPLE_NET_EPS
    if origin is not None:
        return (float(origin) - float(discount or 0)) <= _SAMPLE_NET_EPS
    return False


def _order_type_label(
    sale: float | None,
    origin: float | None = None,
    discount: float | None = None,
) -> str:
    return "寄样品" if _is_sample_sale(sale, origin, discount) else "正常订单"


def _apply_order_type_filter(qs, order_type: str):
    """
    订单类型筛选。
    默认（空 / 正常订单）：只看净销售 > 0.01 的正常单。
    """
    ot = (order_type or "").strip()
    if ot in {"__all__", "all", "全部"}:
        return qs
    if ot in {"寄样品", "样品订单", "样品", "sample"}:
        return qs.filter(net_sales_mxn__lte=_SAMPLE_NET_EPS)
    # 默认：正常订单
    return qs.filter(net_sales_mxn__gt=_SAMPLE_NET_EPS)


def _profit_qs(
    *,
    shop_ids: list[str] | None,
    start: str,
    end: str,
    q: str,
    status: str,
    langex_pack_state: str,
    order_type: str = "",
):
    qs = ProfitOrder.objects.all()
    if shop_ids is not None:
        qs = qs.filter(shop_id__in=shop_ids)
    if start:
        qs = qs.filter(create_date__gte=start)
    if end:
        qs = qs.filter(create_date__lte=end)
    if status:
        qs = qs.filter(status=status)
    pack = (langex_pack_state or "").strip()
    if pack in {"", "__matched__", "matched", "已匹配"}:
        # 默认：蓝舸已匹配（排除未匹配）
        qs = qs.exclude(langex_pack_state="未匹配")
    elif pack in {"__all__", "all", "全部"}:
        pass
    elif pack:
        qs = qs.filter(langex_pack_state=pack)
    qs = _apply_order_type_filter(qs, order_type)
    if q:
        qs = qs.filter(
            Q(order_id__icontains=q)
            | Q(seller_sku__icontains=q)
            | Q(local_sku__icontains=q)
            | Q(tracking_id__icontains=q)
            | Q(cost_parts__icontains=q)
        )
    return qs.order_by("-create_date", "-order_id")


def _lines_by_order(
    pairs: list[tuple[str, str]],
) -> dict[tuple[str, str], list[OrderLine]]:
    if not pairs:
        return {}
    shop_ids = {p[0] for p in pairs}
    order_ids = {p[1] for p in pairs}
    out: dict[tuple[str, str], list[OrderLine]] = defaultdict(list)
    for ln in OrderLine.objects.filter(
        shop_id__in=shop_ids, order_id__in=order_ids
    ):
        key = (str(ln.shop_id), str(ln.order_id))
        if key in {(a, b) for a, b in pairs} or True:
            out[(str(ln.shop_id), str(ln.order_id))].append(ln)
    # 仅保留请求的 pair
    wanted = set(pairs)
    return {k: v for k, v in out.items() if k in wanted}


def _lookup_outbound_order_nos(keys: set[str]) -> dict[str, str]:
    """tracking / 平台单号 → 出库单号（MapTracking）。"""
    cleaned = {str(k or "").strip() for k in keys if str(k or "").strip()}
    if not cleaned:
        return {}
    from oversell_app.models import MapTracking

    if not any(f.name == "outbound_order_no" for f in MapTracking._meta.get_fields()):
        return {}
    out: dict[str, str] = {}
    for tid, no in MapTracking.objects.filter(tracking_id__in=cleaned).values_list(
        "tracking_id", "outbound_order_no"
    ):
        val = str(no or "").strip()
        if val:
            out[str(tid)] = val
    return out


def _resolve_outbound_order_number(
    p: ProfitOrder,
    *,
    map_nos: dict[str, str] | None = None,
) -> str:
    direct = str(getattr(p, "outbound_order_number", "") or "").strip()
    if direct:
        return direct
    nos = map_nos or {}
    for key in (p.tracking_id, p.order_id):
        k = str(key or "").strip()
        if k and nos.get(k):
            return nos[k]
    return ""


def _row_from_profit(
    p: ProfitOrder,
    *,
    lines: list[OrderLine],
    limit: PriceLimitResult,
    metrics: dict[str, dict[str, Any]],
    shop_name: str,
    operator_name: str,
    image_map: dict[str, str] | None = None,  # noqa: ARG001 — 兼容旧调用，已改用 line.image_url
    exchange_rate: float = 0.0,
    outbound_order_number: str | None = None,
) -> dict[str, Any]:
    origin, discount, sale = _sale_amounts(
        origin=p.origin_sale_price_mxn,
        discount=p.seller_discount_mxn,
        net=p.net_sales_mxn,
    )
    sku_qty = _sku_qty_for_order(p.shop_id, p.order_id, profit=p, lines=lines)
    primary_sku = next(iter(sku_qty.keys()), str(p.local_sku or "") or "")
    m = metrics.get(primary_sku) or {}
    avail = m.get("avail")
    days_left = m.get("days_left")
    lock_qty = int(m.get("lock_qty") or 0)

    if sku_qty:
        days_vals = [
            metrics[s]["days_left"]
            for s in sku_qty
            if s in metrics and metrics[s].get("days_left") is not None
        ]
        if days_vals:
            days_left = min(float(x) for x in days_vals)
        avail_vals = [
            metrics[s]["avail"]
            for s in sku_qty
            if s in metrics and metrics[s].get("avail") is not None
        ]
        if avail_vals:
            avail = min(int(x) for x in avail_vals)
        lock_qty = sum(
            int(metrics[s].get("lock_qty") or 0)
            for s in sku_qty
            if s in metrics
        )

    seller_skus = sorted(
        {
            str(ln.seller_sku or "").strip()
            for ln in lines
            if str(ln.seller_sku or "").strip()
        }
        or ({str(p.seller_sku or "").strip()} - {""})
    )
    local_skus = list(sku_qty.keys()) or (
        [str(p.local_sku)] if p.local_sku else []
    )

    # 订单信息 / 出库 SKU 文案
    info_parts: list[str] = []
    if lines:
        seen: set[str] = set()
        for ln in lines:
            seller = str(ln.seller_sku or "").strip() or "—"
            name = str(ln.product_name or "").strip()
            qn = max(1, int(ln.qty or 1))
            key = f"{seller}|{name}|{qn}"
            if key in seen:
                continue
            seen.add(key)
            if name:
                info_parts.append(f"{seller}（{name}）×{qn}")
            else:
                info_parts.append(f"{seller}×{qn}")
    elif p.seller_sku:
        info_parts.append(
            f"{p.seller_sku}×{max(1, int(p.qty or 1))}"
            + (f"（{p.product_name}）" if p.product_name else "")
        )
    order_info_text = "；".join(info_parts) if info_parts else (p.product_name or "—")
    outbound_sku_text = (
        "；".join(f"{sku}×{qty}" for sku, qty in sku_qty.items())
        if sku_qty
        else (p.local_sku or "—")
    )
    total_qty = int(p.qty or sum(sku_qty.values()) or 1)

    # 仅展示 TikTok Open API 落库的 sku_image
    imgs: list[str] = []
    for ln in lines:
        url = str(getattr(ln, "image_url", "") or "").strip()
        if url and url not in imgs:
            imgs.append(url)

    sales_cny = float(p.sales or 0)
    ad_fee = float(p.ad_fee or 0)
    gp = float(p.gross_profit or 0)
    profit_margin = round(gp / sales_cny * 100, 2) if sales_cny > 1e-9 else None
    roi = round(sales_cny / ad_fee, 2) if ad_fee > 1e-9 else None
    fx = float(exchange_rate or 0)
    profit_mxn = round(gp / fx, 2) if fx > 1e-9 else None

    # 税款合计 / 尾程合计（展示用）
    tax_total = round(float(p.iva_tax or 0) + float(p.isr_tax or 0), 2)
    last_mile_total = round(
        float(p.last_mile_fee or 0) + float(p.last_mile_extra_fee or 0), 2
    )

    lim = limit.to_dict()
    order_type = _order_type_label(sale, origin, discount)
    outbound_parts = (
        [f"{sku}×{qty}" for sku, qty in sku_qty.items()]
        if sku_qty
        else ([p.local_sku] if p.local_sku else [])
    )
    return {
        "shop_id": p.shop_id,
        "shop_name": shop_name,
        "operator_name": operator_name,
        "order_id": p.order_id,
        "create_date": p.create_date or "",
        "create_time": p.create_time or "",
        "order_type": order_type,
        "status": p.status or "",
        "langex_pack_state": p.langex_pack_state or "",
        "order_info_text": order_info_text,
        "outbound_sku_text": outbound_sku_text,
        "outbound_sku_parts": outbound_parts,
        "tracking_id": p.tracking_id or "",
        "outbound_order_number": (
            str(outbound_order_number or "").strip()
            or _resolve_outbound_order_number(p)
        ),
        "seller_sku": " / ".join(seller_skus) if seller_skus else (p.seller_sku or ""),
        "local_sku": " / ".join(local_skus) if local_skus else (p.local_sku or ""),
        "local_skus": local_skus,
        "sku_qty": sku_qty,
        "qty": total_qty,
        "product_name": p.product_name or "",
        "product_images": imgs,
        "warehouse": p.warehouse or "",
        "origin_sale_price_mxn": origin,
        "seller_discount_mxn": discount,
        "order_sale_price_mxn": sale,
        # 一期无独立实付字段，与折后销售对齐展示（缺则 —）
        "user_payment_amount_mxn": sale,
        "avail": avail,
        "lock_qty": lock_qty,
        "days_left": days_left,
        "sales_tag": m.get("sales_tag") or "",
        "advertising_fee": ad_fee,
        "influencer_commission": float(p.influencer_commission or 0),
        "influencer_ad_commission": float(p.influencer_ad_commission or 0),
        "platform_commission": float(p.platform_commission or 0),
        "last_mile_fee": last_mile_total,
        "tax_total": tax_total,
        "platform_net_receipt": float(p.platform_net_receipt or 0),
        "order_roi": roi,
        "profit_margin": profit_margin,
        "gross_profit_mxn": profit_mxn,
        "gross_profit_rmb": gp,
        "purchase_cost_total": float(p.purchase_cost_total or 0),
        "headway_cost_total": float(p.headway_cost_total or 0),
        "warehousing_fee": 0.0,
        "outbound_fee": float(p.warehouse_op_fee or 0),
        "storage_fee": float(p.warehouse_storage_fee or 0),
        "sales_cny": sales_cny,
        "gross_profit": gp,
        "exchange_rate": fx or None,
        **lim,
    }


def list_orders(
    *,
    shop_ids: list[str] | None,
    start: str = "",
    end: str = "",
    q: str = "",
    status: str = "",
    langex_pack_state: str = "",
    price_limit_status: str = "",
    order_type: str = "",
    page: int = 1,
    page_size: int = 25,
) -> dict[str, Any]:
    page = max(1, int(page or 1))
    page_size = min(max(int(page_size or 25), 1), 100)
    qs = _profit_qs(
        shop_ids=shop_ids,
        start=start,
        end=end,
        q=q,
        status=status,
        langex_pack_state=langex_pack_state,
        order_type=order_type,
    )
    price_filter = (price_limit_status or "").strip()
    price_cache: dict[str, float | None] = {}
    truncated = False

    if price_filter:
        # 需在内存中算限价再筛
        cap = max(100, int(cfg.LIST_SCAN_CAP))
        candidates = list(qs[: cap + 1])
        if len(candidates) > cap:
            truncated = True
            candidates = candidates[:cap]
        need_lines = [
            (str(p.shop_id), str(p.order_id))
            for p in candidates
            if not _parse_cost_parts(getattr(p, "cost_parts", "") or "")
            and not str(getattr(p, "local_sku", "") or "").strip()
        ]
        lines_map = _lines_by_order(need_lines) if need_lines else {}
        # 预热限价 SKU
        all_skus: set[str] = set()
        for p in candidates:
            all_skus |= set(
                _sku_qty_for_order(
                    p.shop_id,
                    p.order_id,
                    profit=p,
                    lines=lines_map.get((p.shop_id, p.order_id), []),
                ).keys()
            )
        price_cache.update(_load_unit_prices(all_skus))

        matched: list[tuple[ProfitOrder, PriceLimitResult, list[OrderLine]]] = []
        for p in candidates:
            lines = lines_map.get((p.shop_id, p.order_id), [])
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
            if lim.status == price_filter:
                matched.append((p, lim, lines))

        total = len(matched)
        total_pages = max(1, (total + page_size - 1) // page_size) if total else 1
        if page > total_pages:
            page = total_pages
        offset = (page - 1) * page_size
        page_rows = matched[offset : offset + page_size]
        # 展示用：补拉本页 OrderLine（卖家 SKU / 品名 / 图）
        display_pairs = [(str(p.shop_id), str(p.order_id)) for p, _, _ in page_rows]
        display_lines = _lines_by_order(display_pairs)
        skus_page: set[str] = set()
        enriched: list[tuple[ProfitOrder, PriceLimitResult, list]] = []
        for p, lim, lines in page_rows:
            full_lines = display_lines.get((p.shop_id, p.order_id), lines)
            skus_page |= set(
                _sku_qty_for_order(
                    p.shop_id, p.order_id, profit=p, lines=full_lines
                ).keys()
            )
            enriched.append((p, lim, full_lines))
        metrics = _metrics_map(skus_page)
        fx = _exchange_rate()
        sids = list({p.shop_id for p, _, _ in enriched})
        names = _shop_names(sids)
        ops = _operator_names(sids)
        map_keys: set[str] = set()
        for p, _, _ in enriched:
            if p.tracking_id:
                map_keys.add(str(p.tracking_id).strip())
            if p.order_id:
                map_keys.add(str(p.order_id).strip())
        map_nos = _lookup_outbound_order_nos(map_keys)
        items = [
            _row_from_profit(
                p,
                lines=lines,
                limit=lim,
                metrics=metrics,
                shop_name=names.get(p.shop_id, p.shop_id),
                operator_name=ops.get(p.shop_id, ""),
                exchange_rate=fx,
                outbound_order_number=_resolve_outbound_order_number(
                    p, map_nos=map_nos
                ),
            )
            for p, lim, lines in enriched
        ]
    else:
        total = qs.count()
        total_pages = max(1, (total + page_size - 1) // page_size) if total else 1
        if page > total_pages:
            page = total_pages
        offset = (page - 1) * page_size
        page_profits = list(qs[offset : offset + page_size])
        pairs = [(str(p.shop_id), str(p.order_id)) for p in page_profits]
        lines_map = _lines_by_order(pairs)
        all_skus = set()
        for p in page_profits:
            all_skus |= set(
                _sku_qty_for_order(
                    p.shop_id,
                    p.order_id,
                    profit=p,
                    lines=lines_map.get((p.shop_id, p.order_id), []),
                ).keys()
            )
        price_cache.update(_load_unit_prices(all_skus))
        metrics = _metrics_map(all_skus)
        fx = _exchange_rate()
        sids = list({p.shop_id for p in page_profits})
        names = _shop_names(sids)
        ops = _operator_names(sids)
        map_keys = set()
        for p in page_profits:
            if p.tracking_id:
                map_keys.add(str(p.tracking_id).strip())
            if p.order_id:
                map_keys.add(str(p.order_id).strip())
        map_nos = _lookup_outbound_order_nos(map_keys)
        items = []
        for p in page_profits:
            lines = lines_map.get((p.shop_id, p.order_id), [])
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
            items.append(
                _row_from_profit(
                    p,
                    lines=lines,
                    limit=lim,
                    metrics=metrics,
                    shop_name=names.get(p.shop_id, p.shop_id),
                    operator_name=ops.get(p.shop_id, ""),
                    exchange_rate=fx,
                    outbound_order_number=_resolve_outbound_order_number(
                        p, map_nos=map_nos
                    ),
                )
            )

    return {
        "items": items,
        "count": len(items),
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "truncated": truncated,
        "price_limit_config": {
            "multi_piece_qty_threshold": cfg.MULTI_PIECE_QTY_THRESHOLD,
            "multi_piece_limit_discount_mxn": cfg.MULTI_PIECE_LIMIT_DISCOUNT_MXN,
        },
        **_job_freshness(),
    }


ORDER_EXPORT_COLUMNS: list[tuple[str, str]] = [
    ("order_id", "平台订单号"),
    ("shop_name", "所属店铺"),
    ("operator_name", "运营所属人"),
    ("order_type", "订单类型"),
    ("status", "订单状态"),
    ("langex_pack_state", "蓝舸仓库出库状态"),
    ("order_info_text", "订单信息"),
    ("create_time", "用户下单时间"),
    ("create_date", "下单日期"),
    ("outbound_sku_text", "出库SKU"),
    ("tracking_id", "物流追踪号"),
    ("outbound_order_number", "出库单号"),
    ("avail", "可用库存"),
    ("lock_qty", "锁定库存"),
    ("days_left", "可销售天数"),
    ("origin_sale_price_mxn", "订单总原价"),
    ("order_sale_price_mxn", "订单总销售金额"),
    ("min_sale_price_limit", "限价标准"),
    ("low_price_sale", "限价销售"),
    ("price_limit_status", "限价状态"),
    ("price_limit_diff", "限价差额"),
    ("user_payment_amount_mxn", "订单用户支付金额"),
    ("advertising_fee", "订单广告费"),
    ("influencer_commission", "达人佣金"),
    ("platform_commission", "平台佣金"),
    ("last_mile_fee", "平台尾程"),
    ("tax_total", "税款"),
    ("platform_net_receipt", "订单总回款"),
    ("order_roi", "ROI"),
    ("profit_margin", "订单利润率"),
    ("gross_profit_mxn", "订单利润/MXN"),
    ("gross_profit_rmb", "订单利润/RMB"),
    ("purchase_cost_total", "订单总成本"),
    ("headway_cost_total", "订单总头程"),
    ("warehousing_fee", "订单总入库费"),
    ("outbound_fee", "订单总出库费"),
    ("storage_fee", "订单总仓储费"),
]


def _export_cell_value(row: dict[str, Any], key: str) -> Any:
    if key == "price_limit_diff":
        status = str(row.get("price_limit_status") or "")
        if status == "低于限价":
            v = row.get("below_price_amount")
            return f"-{v}" if v is not None else ""
        if status == "高于限价":
            v = row.get("above_price_amount")
            return f"+{v}" if v is not None else ""
        if status == "符合限价":
            return 0
        return ""
    val = row.get(key)
    if val is None:
        return ""
    if isinstance(val, float):
        return round(val, 4)
    return val


def export_orders_workbook(
    *,
    shop_ids: list[str] | None,
    start: str = "",
    end: str = "",
    q: str = "",
    status: str = "",
    langex_pack_state: str = "",
    price_limit_status: str = "",
    order_type: str = "",
    max_rows: int = 10000,
):
    """
    按当前筛选导出订单 Excel（须指定日期区间）。
    返回 (workbook, meta)。
    """
    from openpyxl import Workbook

    start_s = (start or "").strip()
    end_s = (end or "").strip()
    if not start_s or not end_s:
        raise ValueError("导出必须指定开始与结束日期")

    cap = max(1, min(int(max_rows or 10000), 20000))
    items: list[dict[str, Any]] = []
    truncated = False
    page = 1
    page_size = 100
    total = 0
    while len(items) < cap:
        data = list_orders(
            shop_ids=shop_ids,
            start=start_s,
            end=end_s,
            q=q,
            status=status,
            langex_pack_state=langex_pack_state,
            price_limit_status=price_limit_status,
            order_type=order_type,
            page=page,
            page_size=page_size,
        )
        total = int(data.get("total") or 0)
        batch = list(data.get("items") or [])
        if data.get("truncated"):
            truncated = True
        if not batch:
            break
        remain = cap - len(items)
        items.extend(batch[:remain])
        if len(batch) < page_size:
            break
        total_pages = int(data.get("total_pages") or 1)
        if page >= total_pages:
            break
        page += 1
    if total > len(items):
        truncated = True

    wb = Workbook()
    ws = wb.active
    ws.title = "订单信息"
    ws.append([label for _, label in ORDER_EXPORT_COLUMNS])
    for row in items:
        ws.append([_export_cell_value(row, key) for key, _ in ORDER_EXPORT_COLUMNS])

    ws2 = wb.create_sheet("导出说明")
    ws2.append(["开始日期", start_s])
    ws2.append(["结束日期", end_s])
    ws2.append(["导出条数", len(items)])
    ws2.append(["匹配总数", total])
    ws2.append(["是否截断", "是" if truncated else "否"])
    ws2.append(["搜索", (q or "").strip()])
    ws2.append(["订单状态", (status or "").strip() or "全部"])
    ws2.append(["订单类型", (order_type or "").strip() or "正常订单（默认）"])
    ws2.append(["出库状态", (langex_pack_state or "").strip() or "已匹配（默认）"])
    ws2.append(["销售限价", (price_limit_status or "").strip() or "全部"])

    meta = {
        "count": len(items),
        "total": total,
        "truncated": truncated,
        "start": start_s,
        "end": end_s,
        "filename": f"orders_{start_s}_{end_s}.xlsx",
    }
    return wb, meta


def summarize_orders(
    *,
    shop_ids: list[str] | None,
    start: str = "",
    end: str = "",
    q: str = "",
    status: str = "",
    langex_pack_state: str = "",
    price_limit_status: str = "",
    order_type: str = "",
) -> dict[str, Any]:
    """当前筛选合计。带限价筛选时与 list 同口径扫描。"""
    qs = _profit_qs(
        shop_ids=shop_ids,
        start=start,
        end=end,
        q=q,
        status=status,
        langex_pack_state=langex_pack_state,
        order_type=order_type,
    )
    price_filter = (price_limit_status or "").strip()
    agg = qs.aggregate(
        origin_sum=Sum("origin_sale_price_mxn"),
        discount_sum=Sum("seller_discount_mxn"),
        sale_sum=Sum("net_sales_mxn"),
        ad_sum=Sum("ad_fee"),
    )
    base_count = qs.count()
    origin_sum = float(agg["origin_sum"] or 0)
    discount_sum = float(agg["discount_sum"] or 0)
    sale_sum = float(agg["sale_sum"] or 0)
    ad_sum = float(agg["ad_sum"] or 0)
    if sale_sum == 0 and origin_sum:
        sale_sum = round(origin_sum - discount_sum, 2)

    below_sum = 0.0
    above_sum = 0.0
    status_counts = {
        "低于限价": 0,
        "符合限价": 0,
        "高于限价": 0,
        "无法计算": 0,
    }
    truncated = False
    effective_count = base_count

    # 扫描限价差额（有上限）；优先用 ProfitOrder.cost_parts，少查 OrderLine
    cap = max(100, int(cfg.LIST_SCAN_CAP))
    rows = list(qs[: cap + 1])
    if len(rows) > cap:
        truncated = True
        rows = rows[:cap]
    need_lines: list[tuple[str, str]] = []
    for p in rows:
        if not _parse_cost_parts(getattr(p, "cost_parts", "") or "") and not str(
            getattr(p, "local_sku", "") or ""
        ).strip():
            need_lines.append((str(p.shop_id), str(p.order_id)))
    lines_map = _lines_by_order(need_lines) if need_lines else {}
    skus: set[str] = set()
    for p in rows:
        skus |= set(
            _sku_qty_for_order(
                p.shop_id,
                p.order_id,
                profit=p,
                lines=lines_map.get((p.shop_id, p.order_id), []),
            ).keys()
        )
    price_cache = _load_unit_prices(skus)

    filtered_origin = 0.0
    filtered_sale = 0.0
    filtered_count = 0
    below_filtered = 0.0
    above_filtered = 0.0
    for p in rows:
        lines = lines_map.get((p.shop_id, p.order_id), [])
        origin, discount, sale = _sale_amounts(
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
        status_counts[lim.status] = status_counts.get(lim.status, 0) + 1
        if lim.below_price_amount:
            below_sum += float(lim.below_price_amount)
        if lim.above_price_amount:
            above_sum += float(lim.above_price_amount)
        if price_filter and lim.status != price_filter:
            continue
        filtered_count += 1
        filtered_origin += float(origin or 0)
        filtered_sale += float(sale or 0)
        below_filtered += float(lim.below_price_amount or 0)
        above_filtered += float(lim.above_price_amount or 0)

    if price_filter:
        effective_count = filtered_count
        origin_sum = round(filtered_origin, 2)
        sale_sum = round(filtered_sale, 2)
        below_sum = below_filtered
        above_sum = above_filtered

    return {
        "count": effective_count,
        "scanned": len(rows),
        "truncated": truncated,
        "origin_sale_price_sum": round(origin_sum, 2),
        "order_sale_price_sum": round(sale_sum, 2),
        "below_price_sum": round(below_sum, 2),
        "above_price_sum": round(above_sum, 2),
        "advertising_fee_sum": round(ad_sum, 2),
        "price_limit_status_counts": status_counts,
        "price_limit_config": {
            "multi_piece_qty_threshold": cfg.MULTI_PIECE_QTY_THRESHOLD,
            "multi_piece_limit_discount_mxn": cfg.MULTI_PIECE_LIMIT_DISCOUNT_MXN,
        },
        **_job_freshness(),
    }


def build_order_detail(shop_id: str, order_id: str) -> dict[str, Any] | None:
    shop_id = str(shop_id or "").strip()
    order_id = str(order_id or "").strip()
    if not shop_id or not order_id:
        return None

    profit = ProfitOrder.objects.filter(shop_id=shop_id, order_id=order_id).first()
    lines = list(
        OrderLine.objects.filter(shop_id=shop_id, order_id=order_id).order_by(
            "line_key"
        )
    )
    if profit is None and not lines:
        return None

    origin = discount = sale = None
    if profit is not None:
        origin, discount, sale = _sale_amounts(
            origin=profit.origin_sale_price_mxn,
            discount=profit.seller_discount_mxn,
            net=profit.net_sales_mxn,
        )
    elif lines:
        # 订单级金额常写在首行
        origins = [float(x.origin_sale_price_mxn) for x in lines if x.origin_sale_price_mxn]
        discounts = [
            float(x.seller_discount_mxn) for x in lines if x.seller_discount_mxn
        ]
        origin = origins[0] if origins else None
        discount = discounts[0] if discounts else None
        if origin is not None:
            sale = round(origin - (discount or 0.0), 2)

    lim = _compute_limit_for_order(
        shop_id,
        order_id,
        sale,
        profit=profit,
        lines=lines,
        pack_state=(profit.langex_pack_state if profit else None),
        tracking=(profit.tracking_id if profit else None),
    )
    sku_qty = _sku_qty_for_order(shop_id, order_id, profit=profit, lines=lines)
    metrics = _metrics_map(set(sku_qty.keys()) | {str(ln.local_sku) for ln in lines if ln.local_sku})

    names = _shop_names([shop_id])
    ops = _operator_names([shop_id])

    line_rows = []
    for ln in lines:
        local = str(ln.local_sku or "").strip()
        m = metrics.get(local) or {}
        line_rows.append(
            {
                "line_key": ln.line_key,
                "seller_sku": ln.seller_sku or "",
                "local_sku": local,
                "map_status": ln.map_status or "",
                "qty": int(ln.qty or 1),
                "tracking_id": ln.tracking_id or "",
                "product_id": ln.product_id or "",
                "sku_id": ln.sku_id or "",
                "product_name": ln.product_name or "",
                "status": ln.status or "",
                "paid_at": ln.paid_at or "",
                "recipient_state": ln.recipient_state or "",
                "recipient_city": ln.recipient_city or "",
                "stock_deducted": bool(ln.stock_deducted),
                "avail": m.get("avail"),
                "days_left": m.get("days_left"),
                "sales_tag": m.get("sales_tag") or "",
            }
        )

    oversell_skus = []
    for sku, qty in sku_qty.items():
        m = metrics.get(sku) or {"local_sku": sku}
        oversell_skus.append({**m, "order_qty": qty})

    profit_block: dict[str, Any] | None = None
    if profit is not None:
        profit_block = {
            "seller_sku": profit.seller_sku or "",
            "local_sku": profit.local_sku or "",
            "cost_parts": profit.cost_parts or "",
            "qty": profit.qty,
            "status": profit.status or "",
            "langex_pack_state": profit.langex_pack_state or "",
            "tracking_id": profit.tracking_id or "",
            "warehouse": profit.warehouse or "",
            "origin_sale_price_mxn": profit.origin_sale_price_mxn,
            "seller_discount_mxn": profit.seller_discount_mxn,
            "net_sales_mxn": profit.net_sales_mxn,
            "sales": profit.sales,
            "refund": profit.refund,
            "platform_commission": profit.platform_commission,
            "influencer_commission": profit.influencer_commission,
            "influencer_ad_commission": profit.influencer_ad_commission,
            "last_mile_fee": profit.last_mile_fee,
            "last_mile_extra_fee": profit.last_mile_extra_fee,
            "iva_tax": profit.iva_tax,
            "isr_tax": profit.isr_tax,
            "platform_net_receipt": profit.platform_net_receipt,
            "ad_fee": profit.ad_fee,
            "warehouse_op_fee": profit.warehouse_op_fee,
            "warehouse_storage_fee": profit.warehouse_storage_fee,
            "purchase_cost_total": profit.purchase_cost_total,
            "headway_cost_total": profit.headway_cost_total,
            "gross_profit": profit.gross_profit,
            "calc_version": profit.calc_version or "",
            "computed_at": profit.computed_at.isoformat() if profit.computed_at else None,
        }

    head_line = lines[0] if lines else None
    return {
        "shop_id": shop_id,
        "shop_name": names.get(shop_id, shop_id),
        "operator_name": ops.get(shop_id, ""),
        "order_id": order_id,
        "create_date": (profit.create_date if profit else "")
        or (head_line.create_date if head_line else ""),
        "create_time": (profit.create_time if profit else "")
        or (head_line.paid_at if head_line else ""),
        "status": (profit.status if profit else "")
        or (head_line.status if head_line else ""),
        "langex_pack_state": (profit.langex_pack_state if profit else "") or "",
        "tracking_id": (profit.tracking_id if profit else "")
        or (head_line.tracking_id if head_line else ""),
        "recipient_state": (head_line.recipient_state if head_line else "") or "",
        "recipient_city": (head_line.recipient_city if head_line else "") or "",
        "product_name": (profit.product_name if profit else "")
        or (head_line.product_name if head_line else ""),
        "origin_sale_price_mxn": origin,
        "seller_discount_mxn": discount,
        "order_sale_price_mxn": sale,
        "lines": line_rows,
        "oversell_skus": oversell_skus,
        "price_limit": lim.to_dict(),
        "profit": profit_block,
        "price_limit_config": {
            "multi_piece_qty_threshold": cfg.MULTI_PIECE_QTY_THRESHOLD,
            "multi_piece_limit_discount_mxn": cfg.MULTI_PIECE_LIMIT_DISCOUNT_MXN,
        },
        **_job_freshness(),
    }
