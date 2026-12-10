"""认证 / 注册审批 / 店铺绑定 / 首页统计 / 今日榜单。"""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import date, timedelta

from django.contrib.auth import authenticate, get_user_model, login, logout
from django.db.models import Count, F, Max, Q, Sum
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt, ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_http_methods

from accounts.authz import (
    can_view_all_shops,
    is_finance,
    is_super_admin,
    is_team_admin,
    require_login,
    require_operator_performance_config_admin,
    require_super_admin,
    require_super_or_finance,
    serialize_user,
    team_label,
    overview_visible_shop_ids,
    team_member_user_ids,
    user_team,
    visible_shop_ids,
)
from accounts.captcha_util import create_captcha, verify_captcha
from accounts.email_codes import issue_email_code, verify_email_code
from accounts.models import (
    OperatorProfile,
    ShopAssignment,
    ShopBindRequest,
)
from oversell_app.models import (
    OperatorPerformanceTarget,
    OrderLine,
    ProfitOrder,
    PurchaseHeadwayCost,
    Shop,
)
from portal_api.responses import fail, ok

User = get_user_model()

# 未付款：保留订单行，但不计入销售额 / 毛利
UNPAID_STATUSES = ("UNPAID", "ON_HOLD", "待付款", "挂起")
CANCELLED_STATUSES = ("CANCELLED", "已取消")
INACTIVE_ORDER_STATUSES = CANCELLED_STATUSES + UNPAID_STATUSES
# OrderLine 未映射 / 出库未匹配：ProfitOrder 仍写入，聚合时排除
PROFIT_CALC_VERSION_UNMAPPED = "v1-unmapped"
PROFIT_CALC_VERSION_NO_OUTBOUND = "v1-no-outbound"
PROFIT_CALC_VERSIONS_EXCLUDED = frozenset(
    {PROFIT_CALC_VERSION_UNMAPPED, PROFIT_CALC_VERSION_NO_OUTBOUND}
)

PROFIT_SKIP_LABELS = {
    "no_profit_row": "未跑毛利",
    "unmapped": "SKU未映射",
    "no_outbound": "出库未匹配",
    "pack_excluded": "出库不可计",
}


def _has_profit_tracking(tracking_id: str | None) -> bool:
    from . import tiktok_bridge  # noqa: F401
    from outbound_tracking import normalize_tracking_id

    return bool(normalize_tracking_id(str(tracking_id or "")))


def _profit_counted_q() -> Q:
    """
    首页 / 总览大盘毛利口径：
    出库未匹配但有物流 tracking 且已跑毛利（非 v1-no-outbound）的单计入；
    无 tracking、SKU 未映射、已作废/未提交仍排除。
    """
    from . import tiktok_bridge  # noqa: F401
    from langex_pack_state import LANGEX_PACK_STATE_UNMATCHED, LANGEX_PACK_STATES_EXCLUDED

    hard_excluded = LANGEX_PACK_STATES_EXCLUDED - {LANGEX_PACK_STATE_UNMATCHED}
    tracking_ok = ~Q(tracking_id="") & Q(tracking_id__isnull=False)
    return (
        ~Q(status__in=UNPAID_STATUSES)
        & ~Q(calc_version__in=PROFIT_CALC_VERSIONS_EXCLUDED)
        & ~Q(langex_pack_state__in=hard_excluded)
        & (~Q(langex_pack_state=LANGEX_PACK_STATE_UNMATCHED) | tracking_ok)
    )


def _profit_counts_toward_home(
    *,
    status: str | None,
    calc_version: str | None,
    langex_pack_state: str | None,
    tracking_id: str | None,
    order_line_mapped: bool = True,
) -> bool:
    if not order_line_mapped:
        return False
    if str(calc_version or "") in PROFIT_CALC_VERSIONS_EXCLUDED:
        return False
    if _is_unpaid_status(status):
        return False
    from . import tiktok_bridge  # noqa: F401
    from langex_pack_state import LANGEX_PACK_STATE_UNMATCHED, LANGEX_PACK_STATES_EXCLUDED

    pack = str(langex_pack_state or "").strip()
    if pack == LANGEX_PACK_STATE_UNMATCHED:
        return _has_profit_tracking(tracking_id)
    if pack in LANGEX_PACK_STATES_EXCLUDED:
        return False
    from langex_pack_state import is_langex_pack_counted

    return is_langex_pack_counted(pack)


def _profit_ready_meta(
    po: ProfitOrder | None,
    *,
    line_mapped: bool,
) -> tuple[bool, str]:
    """返回 (profit_ready, profit_skip_reason)。"""
    from . import tiktok_bridge  # noqa: F401
    from langex_pack_state import (
        LANGEX_PACK_STATE_UNMATCHED,
        is_langex_pack_counted,
    )

    if po is None:
        return False, "no_profit_row"
    if not line_mapped:
        return False, "unmapped"
    cv = str(po.calc_version or "")
    if cv == PROFIT_CALC_VERSION_UNMAPPED:
        return False, "unmapped"
    if cv == PROFIT_CALC_VERSION_NO_OUTBOUND:
        return False, "no_outbound"
    if cv in PROFIT_CALC_VERSIONS_EXCLUDED:
        return False, "unmapped"
    pack = str(getattr(po, "langex_pack_state", "") or "")
    if pack == LANGEX_PACK_STATE_UNMATCHED:
        return False, "no_outbound"
    if not is_langex_pack_counted(pack):
        return False, "pack_excluded"
    return True, ""


def _is_unpaid_status(status: str | None) -> bool:
    s = str(status or "").strip()
    if not s:
        return False
    if s in UNPAID_STATUSES:
        return True
    return s.upper() in {"UNPAID", "ON_HOLD"}


def _is_inactive_order_status(status: str | None) -> bool:
    s = str(status or "").strip()
    if not s:
        return False
    if s in INACTIVE_ORDER_STATUSES:
        return True
    return s.upper() in {"CANCELLED", "UNPAID", "ON_HOLD"}


def _profit_detail_active_only(request) -> bool:
    """毛利明细默认仅有效单；include_inactive=1 时含取消/未付。"""
    raw = (request.GET.get("include_inactive") or "").strip().lower()
    return raw not in ("1", "true", "yes")


def _sum_sales_excl_unpaid():
    """聚合销售额：未付款、未映射/无 tracking 出库未匹配等按 0；有 tracking 的未匹配计入。"""
    from django.db.models import Case, FloatField, Value, When

    return Sum(
        Case(
            When(_profit_counted_q(), then="sales"),
            default=Value(0.0),
            output_field=FloatField(),
        )
    )


def _sum_profit_excl_unpaid():
    """聚合毛利：未付款、未映射/无 tracking 出库未匹配等按 0；有 tracking 的未匹配计入。"""
    from django.db.models import Case, FloatField, Value, When

    return Sum(
        Case(
            When(_profit_counted_q(), then="gross_profit"),
            default=Value(0.0),
            output_field=FloatField(),
        )
    )


def _sum_refund_excl_unpaid():
    """聚合退款额：口径与销售额/毛利一致。"""
    from django.db.models import Case, FloatField, Value, When

    return Sum(
        Case(
            When(_profit_counted_q(), then="refund"),
            default=Value(0.0),
            output_field=FloatField(),
        )
    )


def _profit_metrics_for_row(row: dict) -> tuple[float, float, float, float]:
    """单行毛利口径：sales, profit, refund, return_qty。"""
    m = _profit_dim_row_metrics(row)
    return m["sales"], m["profit"], m["refund"], m["return_qty"]


def _profit_dim_row_metrics(row: dict) -> dict[str, float]:
    """单行产品维度口径（含销售货值、费用拆分）。"""
    zero = {
        "sales": 0.0,
        "profit": 0.0,
        "refund": 0.0,
        "return_qty": 0.0,
        "sales_value": 0.0,
        "affiliate_commission": 0.0,
        "last_mile_fee": 0.0,
        "tax_fee": 0.0,
    }
    if not _profit_counts_toward_home(
        status=row.get("status"),
        calc_version=row.get("calc_version"),
        langex_pack_state=row.get("langex_pack_state"),
        tracking_id=row.get("tracking_id"),
        order_line_mapped=True,
    ):
        return zero

    sales = float(row.get("sales") or 0)
    profit = float(row.get("gross_profit") or 0)
    refund = float(row.get("refund") or 0)
    qty = float(row.get("qty") or 0)
    return_qty = qty * refund / sales if sales > 0 else 0.0
    purchase = float(row.get("purchase_cost_total") or 0)
    headway = float(row.get("headway_cost_total") or 0)
    affiliate = float(row.get("influencer_commission") or 0) + float(
        row.get("influencer_ad_commission") or 0
    )
    last_mile = float(row.get("last_mile_fee") or 0) + float(
        row.get("last_mile_extra_fee") or 0
    )
    tax = float(row.get("iva_tax") or 0) + float(row.get("isr_tax") or 0)
    return {
        "sales": sales,
        "profit": profit,
        "refund": refund,
        "return_qty": return_qty,
        "sales_value": purchase + headway,
        "affiliate_commission": affiliate,
        "last_mile_fee": last_mile,
        "tax_fee": tax,
    }


def _sum_field_excl_unpaid(field_expr):
    """按与销售额相同口径聚合数值字段。"""
    from django.db.models import Case, FloatField, Value, When

    return Sum(
        Case(
            When(_profit_counted_q(), then=field_expr),
            default=Value(0.0),
            output_field=FloatField(),
        )
    )


def _pct_ratio(numerator: float, denominator: float) -> float | None:
    if denominator <= 0:
        return None
    return round(float(numerator) / float(denominator) * 100, 2)


def _apply_product_dim_derived(row: dict) -> dict:
    """由汇总值计算占比 / ROI / 毛利率等。"""
    sales = float(row.get("sales") or 0)
    profit = float(row.get("profit") or 0)
    refund = float(row.get("refund") or 0)
    sales_value = float(row.get("sales_value") or 0)
    affiliate = float(row.get("affiliate_commission") or 0)
    last_mile = float(row.get("last_mile_fee") or 0)
    tax = float(row.get("tax_fee") or 0)
    row["gross_margin_rate"] = _pct_ratio(profit, sales)
    row["refund_rate"] = _pct_ratio(refund, sales)
    row["roi"] = _pct_ratio(profit, sales_value)
    row["affiliate_commission_rate"] = _pct_ratio(affiliate, sales)
    row["last_mile_rate"] = _pct_ratio(last_mile, sales)
    row["tax_rate"] = _pct_ratio(tax, sales)
    row["sales_value_rate"] = _pct_ratio(sales_value, sales)
    turnover = row.get("inventory_turnover_days")
    if turnover is not None:
        row["inventory_turnover_days"] = round(float(turnover), 1)
    row.pop("_turnover_avail", None)
    row.pop("_turnover_weight", None)
    return row


def _aggregate_profit_by_local_sku(pq) -> dict[str, dict[str, float]]:
    """按 local_sku 汇总毛利字段（与首页 KPI 一致）。"""
    out: dict[str, dict[str, float]] = {}
    for row in pq.values(
        "local_sku",
        "status",
        "langex_pack_state",
        "calc_version",
        "tracking_id",
        "sales",
        "gross_profit",
        "refund",
        "qty",
        "purchase_cost_total",
        "headway_cost_total",
        "influencer_commission",
        "influencer_ad_commission",
        "last_mile_fee",
        "last_mile_extra_fee",
        "iva_tax",
        "isr_tax",
    ):
        key = str(row.get("local_sku") or "").strip() or "(未映射)"
        metrics = _profit_dim_row_metrics(row)
        bucket = out.setdefault(key, _empty_product_dim_metrics())
        for k, v in metrics.items():
            if k in bucket:
                bucket[k] = float(bucket[k]) + float(v)
    return out


def _empty_product_dim_metrics() -> dict[str, float | int]:
    return {
        "sales": 0.0,
        "profit": 0.0,
        "refund": 0.0,
        "return_qty": 0.0,
        "orders": 0,
        "sales_value": 0.0,
        "affiliate_commission": 0.0,
        "last_mile_fee": 0.0,
        "tax_fee": 0.0,
    }


def _round_product_dim_row(row: dict) -> dict:
    out = {
        **row,
        "sales": round(float(row.get("sales") or 0), 2),
        "profit": round(float(row.get("profit") or 0), 2),
        "refund": round(float(row.get("refund") or 0), 2),
        "return_qty": round(float(row.get("return_qty") or 0), 2),
        "orders": int(row.get("orders") or 0),
        "sales_value": round(float(row.get("sales_value") or 0), 2),
        "affiliate_commission": round(float(row.get("affiliate_commission") or 0), 2),
        "last_mile_fee": round(float(row.get("last_mile_fee") or 0), 2),
        "tax_fee": round(float(row.get("tax_fee") or 0), 2),
    }
    return _apply_product_dim_derived(out)


def _merge_product_dim_metrics(target: dict, source: dict) -> None:
    for key in (
        "sales",
        "profit",
        "refund",
        "return_qty",
        "orders",
        "sales_value",
        "affiliate_commission",
        "last_mile_fee",
        "tax_fee",
    ):
        target[key] = float(target.get(key) or 0) + float(source.get(key) or 0)


def _merge_turnover_weight(row: dict, turnover_days: float | None, weight: float) -> None:
    if turnover_days is None or weight <= 0:
        return
    row["_turnover_weight"] = float(row.get("_turnover_weight") or 0) + float(
        turnover_days
    ) * float(weight)
    row["_turnover_avail"] = float(row.get("_turnover_avail") or 0) + float(weight)


def _finalize_turnover(row: dict) -> None:
    avail = float(row.pop("_turnover_avail", 0) or 0)
    weight = float(row.pop("_turnover_weight", 0) or 0)
    row["inventory_turnover_days"] = round(weight / avail, 1) if avail > 0 else None


def _parse_home_date_range(
    request,
    *,
    default_end: str | None = None,
) -> tuple[str, str, str]:
    """解析首页日期区间（墨西哥业务日，不可选未来）。"""
    mexico_today = _mexico_today_str()
    start = (request.GET.get("start") or request.GET.get("start_date") or "").strip()
    end = (request.GET.get("end") or request.GET.get("end_date") or "").strip()
    day = (request.GET.get("date") or "").strip()
    if day and not start and not end:
        start = end = day
    if not end:
        end = default_end or mexico_today
    if not start:
        start = end
    if end > mexico_today:
        end = mexico_today
    if start > mexico_today:
        start = mexico_today
    if start > end:
        start, end = end, start
    return start, end, mexico_today


def _paginate_list(items: list, page: int, page_size: int) -> tuple[list, int]:
    total = len(items)
    if total <= 0:
        return [], 0
    page = max(1, int(page or 1))
    page_size = max(1, min(int(page_size or 50), 200))
    start_idx = (page - 1) * page_size
    return items[start_idx : start_idx + page_size], total


def _parse_list_page(request, *, default_page_size: int = 20) -> tuple[int, int]:
    try:
        page = max(int(request.GET.get("page") or 1), 1)
    except ValueError:
        page = 1
    try:
        page_size = min(
            max(int(request.GET.get("page_size") or default_page_size), 1), 100
        )
    except ValueError:
        page_size = default_page_size
    return page, page_size


def _list_page_response(items: list, *, page: int, page_size: int, total: int) -> dict:
    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
    }


def _build_product_dimension_stats(
    visible_ids: list[str] | None,
    start: str,
    end: str,
    *,
    dimension: str = "sku",
    page: int = 1,
    page_size: int = 50,
) -> dict:
    """SKU / SPU / 项目组维度经营汇总（日期区间，口径与首页 KPI 一致）。"""
    from collections import defaultdict

    dimension = str(dimension or "sku").strip().lower()
    if dimension not in {"sku", "spu", "project_group"}:
        dimension = "sku"

    cancelled = ("CANCELLED", "已取消")
    catalog = {
        str(r["local_sku"]): r
        for r in PurchaseHeadwayCost.objects.values(
            "local_sku", "spu", "spu_name", "project_group"
        )
    }

    ol = OrderLine.objects.filter(
        create_date__gte=start, create_date__lte=end
    ).exclude(status__in=cancelled)
    if visible_ids is not None:
        ol = ol.filter(shop_id__in=visible_ids)
    orders_by_sku = {
        str(r["local_sku"] or "").strip(): int(r["orders"] or 0)
        for r in ol.values("local_sku").annotate(orders=Count("order_id", distinct=True))
    }

    pq = ProfitOrder.objects.filter(create_date__gte=start, create_date__lte=end)
    if visible_ids is not None:
        pq = pq.filter(shop_id__in=visible_ids)
    profit_by_sku = _aggregate_profit_by_local_sku(pq)

    from oversell_app.models import SkuMetrics

    turnover_by_sku: dict[str, tuple[float | None, int]] = {}
    sku_keys = [k for k in set(orders_by_sku) | set(profit_by_sku) if k != "(未映射)"]
    if sku_keys:
        for m in SkuMetrics.objects.filter(local_sku__in=sku_keys).only(
            "local_sku", "days_left", "avail"
        ):
            avail = int(m.avail or 0)
            days = float(m.days_left) if m.days_left is not None and avail > 0 else None
            turnover_by_sku[str(m.local_sku)] = (days, avail)

    sku_metrics: dict[str, dict] = {}

    def sku_bucket(raw: str) -> str:
        s = str(raw or "").strip()
        return s if s else "(未映射)"

    for raw_sku, cnt in orders_by_sku.items():
        key = sku_bucket(raw_sku)
        bucket = sku_metrics.setdefault(key, _empty_product_dim_metrics())
        bucket["orders"] = int(cnt or 0)

    for key, metrics in profit_by_sku.items():
        bucket = sku_metrics.setdefault(key, _empty_product_dim_metrics())
        _merge_product_dim_metrics(bucket, metrics)

    sku_items: list[dict] = []
    for local_sku, metrics in sku_metrics.items():
        info = catalog.get(local_sku, {}) if local_sku != "(未映射)" else {}
        turnover_days, turnover_avail = turnover_by_sku.get(local_sku, (None, 0))
        sku_items.append(
            _round_product_dim_row(
                {
                    "local_sku": local_sku,
                    "spu": str(info.get("spu") or ""),
                    "spu_name": str(info.get("spu_name") or ""),
                    "project_group": str(info.get("project_group") or ""),
                    "inventory_turnover_days": turnover_days,
                    **metrics,
                    "_turnover_avail": turnover_avail,
                }
            )
        )
    sku_items.sort(key=lambda x: (x["sales"], x["orders"]), reverse=True)

    spu_agg: dict[str, dict] = {}
    pg_agg: dict[str, dict] = {}

    for item in sku_items:
        spu_key = str(item.get("spu") or "").strip() or "(未配置 SPU)"
        pg_key = str(item.get("project_group") or "").strip() or "(未配置项目组)"

        spu_row = spu_agg.setdefault(
            spu_key,
            {
                **_empty_product_dim_metrics(),
                "spu": spu_key if spu_key != "(未配置 SPU)" else "",
                "spu_name": "",
                "project_groups": set(),
                "sku_count": 0,
            },
        )
        spu_row["sales"] += item["sales"]
        spu_row["profit"] += item["profit"]
        spu_row["refund"] += item["refund"]
        spu_row["return_qty"] += item["return_qty"]
        spu_row["orders"] += item["orders"]
        spu_row["sales_value"] = float(spu_row.get("sales_value") or 0) + float(
            item.get("sales_value") or 0
        )
        spu_row["affiliate_commission"] = float(
            spu_row.get("affiliate_commission") or 0
        ) + float(item.get("affiliate_commission") or 0)
        spu_row["last_mile_fee"] = float(spu_row.get("last_mile_fee") or 0) + float(
            item.get("last_mile_fee") or 0
        )
        spu_row["tax_fee"] = float(spu_row.get("tax_fee") or 0) + float(
            item.get("tax_fee") or 0
        )
        spu_row["sku_count"] += 1
        _merge_turnover_weight(
            spu_row,
            item.get("inventory_turnover_days"),
            float(item.get("_turnover_avail") or item.get("sales") or 0),
        )
        if item.get("project_group"):
            spu_row["project_groups"].add(str(item["project_group"]))
        if not spu_row["spu_name"] and item.get("spu_name"):
            spu_row["spu_name"] = str(item["spu_name"])

        pg_row = pg_agg.setdefault(
            pg_key,
            {
                **_empty_product_dim_metrics(),
                "project_group": pg_key if pg_key != "(未配置项目组)" else "",
                "spu_count": set(),
                "sku_count": 0,
            },
        )
        pg_row["sales"] += item["sales"]
        pg_row["profit"] += item["profit"]
        pg_row["refund"] += item["refund"]
        pg_row["return_qty"] += item["return_qty"]
        pg_row["orders"] += item["orders"]
        pg_row["sales_value"] = float(pg_row.get("sales_value") or 0) + float(
            item.get("sales_value") or 0
        )
        pg_row["affiliate_commission"] = float(
            pg_row.get("affiliate_commission") or 0
        ) + float(item.get("affiliate_commission") or 0)
        pg_row["last_mile_fee"] = float(pg_row.get("last_mile_fee") or 0) + float(
            item.get("last_mile_fee") or 0
        )
        pg_row["tax_fee"] = float(pg_row.get("tax_fee") or 0) + float(
            item.get("tax_fee") or 0
        )
        pg_row["sku_count"] += 1
        _merge_turnover_weight(
            pg_row,
            item.get("inventory_turnover_days"),
            float(item.get("_turnover_avail") or item.get("sales") or 0),
        )
        if item.get("spu"):
            pg_row["spu_count"].add(str(item["spu"]))

    spu_items: list[dict] = []
    for _key, row in spu_agg.items():
        groups = row.pop("project_groups")
        sku_count = int(row.pop("sku_count") or 0)
        _finalize_turnover(row)
        if len(groups) == 1:
            pg_label = next(iter(groups))
        elif len(groups) > 1:
            pg_label = "多个项目组"
        else:
            pg_label = ""
        spu_items.append(
            _round_product_dim_row(
                {
                    "spu": row.pop("spu"),
                    "spu_name": row.pop("spu_name"),
                    "project_group": pg_label,
                    "sku_count": sku_count,
                    **row,
                }
            )
        )
    spu_items.sort(key=lambda x: (x["sales"], x["orders"]), reverse=True)

    pg_items: list[dict] = []
    for _key, row in pg_agg.items():
        spu_count = len(row.pop("spu_count"))
        sku_count = int(row.pop("sku_count") or 0)
        _finalize_turnover(row)
        pg_items.append(
            _round_product_dim_row(
                {
                    "project_group": row.pop("project_group"),
                    "spu_count": spu_count,
                    "sku_count": sku_count,
                    **row,
                }
            )
        )
    pg_items.sort(key=lambda x: (x["sales"], x["orders"]), reverse=True)

    def summarize(items: list[dict]) -> dict:
        base = _empty_product_dim_metrics()
        for item in items:
            _merge_product_dim_metrics(base, item)
            _merge_turnover_weight(
                base,
                item.get("inventory_turnover_days"),
                float(item.get("sales") or 0),
            )
        _finalize_turnover(base)
        return _round_product_dim_row(base)

    lists = {
        "sku": sku_items,
        "spu": spu_items,
        "project_group": pg_items,
    }
    active = lists[dimension]
    page_items, total = _paginate_list(active, page, page_size)
    return {
        "dimension": dimension,
        "items": page_items,
        "page": max(1, int(page or 1)),
        "page_size": max(1, min(int(page_size or 50), 200)),
        "total": total,
        "totals": summarize(active),
        "counts": {
            "sku": len(sku_items),
            "spu": len(spu_items),
            "project_group": len(pg_items),
        },
    }


def _money_for_display(
    status: str | None,
    sales: float,
    profit: float,
    *,
    langex_pack_state: str | None = None,
    calc_version: str | None = None,
    order_line_mapped: bool = True,
    tracking_id: str | None = None,
) -> tuple[float, float]:
    if not _profit_counts_toward_home(
        status=status,
        calc_version=calc_version,
        langex_pack_state=langex_pack_state,
        tracking_id=tracking_id,
        order_line_mapped=order_line_mapped,
    ):
        return 0.0, 0.0
    return float(sales or 0), float(profit or 0)


def _profit_detail_sort_spec(group_by: str, raw: str) -> tuple[str, bool]:
    """解析毛利明细 sort：-sales 降序；sales 升序。"""
    s = (raw or "").strip()
    if s.startswith("-"):
        desc, key = True, s[1:].strip()
    elif s.startswith("+"):
        desc, key = False, s[1:].strip()
    elif s:
        desc, key = False, s
    else:
        desc, key = True, ""
    shop_allowed = {"orders", "profit_orders", "sales", "gross_profit", "shop_id"}
    order_allowed = {"sales", "gross_profit", "create_date", "order_id", "shop_id"}
    allowed = shop_allowed if group_by == "shop" else order_allowed
    if key not in allowed:
        key = "sales" if group_by == "shop" else "order_id"
        desc = True
    return key, desc


def _shop_detail_sort_value(
    sid: str,
    *,
    sort_key: str,
    ol_by_shop: dict[str, int],
    profit_by_shop: dict[str, dict],
) -> float | int | str:
    pr = profit_by_shop.get(sid) or {}
    if sort_key == "orders":
        return int(ol_by_shop.get(sid) or 0)
    if sort_key == "profit_orders":
        return int(pr.get("profit_orders") or 0)
    if sort_key == "gross_profit":
        return float(pr.get("profit") or 0)
    if sort_key == "shop_id":
        return str(sid).lower()
    return float(pr.get("sales") or 0)


def _body(request) -> dict:
    try:
        return json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        return {}


@ensure_csrf_cookie
@require_GET
def auth_csrf(_request):
    return ok({"csrf": True})


@require_GET
def auth_captcha(_request):
    try:
        key, png = create_captcha()
    except Exception as e:
        return fail(f"验证码生成失败: {e}", status=500)
    b64 = base64.b64encode(png).decode("ascii")
    return ok({"captcha_key": key, "image_base64": f"data:image/png;base64,{b64}"})


@csrf_exempt
@require_http_methods(["POST"])
def auth_send_email_code(request):
    data = _body(request)
    email = str(data.get("email") or "").strip().lower()
    captcha_key = str(data.get("captcha_key") or "")
    captcha_code = str(data.get("captcha_code") or "")
    if not email or "@" not in email:
        return fail("请填写有效邮箱")
    if not verify_captcha(captcha_key, captcha_code):
        return fail("图片验证码错误或已过期")
    if User.objects.filter(email__iexact=email).exists():
        return fail("该邮箱已注册")
    try:
        issue_email_code(email)
    except Exception as e:
        return fail(f"邮件发送失败: {e}", status=500)
    return ok({"sent": True, "message": "验证码已发送到邮箱"})


@csrf_exempt
@require_http_methods(["POST"])
def auth_register(request):
    data = _body(request)
    username = str(data.get("username") or "").strip()
    password = str(data.get("password") or "")
    email = str(data.get("email") or "").strip().lower()
    display_name = str(data.get("display_name") or "").strip() or username
    operator_type = str(data.get("operator_type") or OperatorProfile.TYPE_GENERAL)
    team = str(data.get("team") or "").strip()
    email_code = str(data.get("email_code") or "").strip()
    captcha_key = str(data.get("captcha_key") or "")
    captcha_code = str(data.get("captcha_code") or "")

    valid_types = {c[0] for c in OperatorProfile.TYPE_CHOICES}
    if operator_type not in valid_types:
        return fail("无效的账号类型")
    if not username or len(username) < 3:
        return fail("用户名至少 3 位")
    if not password or len(password) < 6:
        return fail("密码至少 6 位")
    if not email or "@" not in email:
        return fail("请填写有效邮箱")
    if not verify_captcha(captcha_key, captcha_code):
        return fail("图片验证码错误或已过期")
    if not verify_email_code(email, email_code):
        return fail("邮箱验证码错误或已过期")
    if User.objects.filter(username__iexact=username).exists():
        return fail("用户名已存在")
    if User.objects.filter(email__iexact=email).exists():
        return fail("邮箱已注册")

    team_required = operator_type in (
        OperatorProfile.TYPE_SHOP,
        OperatorProfile.TYPE_GENERAL,
    )
    if team_required:
        if team not in (OperatorProfile.TEAM_HONGGE, OperatorProfile.TEAM_LIPING):
            return fail("请选择所属团队（TikTok团队 / 多平台团队）")
    else:
        team = ""

    # 财务类型：角色为 finance；其余为运营
    if operator_type == OperatorProfile.TYPE_FINANCE:
        role = OperatorProfile.ROLE_FINANCE
    else:
        role = OperatorProfile.ROLE_OPERATOR

    user = User.objects.create_user(
        username=username,
        email=email,
        password=password,
    )
    # 兼容 last_login NOT NULL 的库表
    user.is_active = False
    user.last_login = timezone.now()
    user.save(update_fields=["is_active", "last_login"])
    OperatorProfile.objects.create(
        user=user,
        role=role,
        operator_type=operator_type,
        team=team,
        status=OperatorProfile.ST_PENDING,
        display_name=display_name,
        updated_at=timezone.now(),
    )
    return ok(
        {
            "pending": True,
            "message": "注册已提交，请等待超级管理员审批通过后再登录",
        }
    )


@csrf_exempt
@require_http_methods(["POST"])
def auth_login(request):
    data = _body(request)
    username = str(data.get("username") or "").strip()
    password = str(data.get("password") or "")
    captcha_key = str(data.get("captcha_key") or "")
    captcha_code = str(data.get("captcha_code") or "")
    if not username or not password:
        return fail("请输入用户名和密码")
    if not verify_captcha(captcha_key, captcha_code):
        return fail("图片验证码错误或已过期")

    user = authenticate(request, username=username, password=password)
    if user is None:
        # 也可能是未激活：区分提示
        raw = User.objects.filter(username__iexact=username).first()
        if raw is not None:
            profile = getattr(raw, "operator_profile", None)
            if profile and profile.status == OperatorProfile.ST_PENDING:
                return fail("账号待超级管理员审批，暂不可登录")
            if profile and profile.status == OperatorProfile.ST_REJECTED:
                return fail(f"注册已被拒绝：{profile.reject_reason or '无理由'}")
            if not raw.is_active:
                if profile and profile.status == OperatorProfile.ST_APPROVED:
                    return fail("账号已禁用，请联系管理员")
                return fail("账号未激活")
        return fail("用户名或密码错误")

    profile = getattr(user, "operator_profile", None)
    if profile is None:
        return fail("账号缺少运营档案，请联系管理员")
    if profile.status != OperatorProfile.ST_APPROVED:
        return fail("账号未通过审批")

    login(request, user)
    return ok({"user": serialize_user(user)})


@csrf_exempt
@require_http_methods(["POST"])
def auth_logout(request):
    logout(request)
    return ok({"logged_out": True})


@require_GET
def auth_me(request):
    if not request.user.is_authenticated:
        return fail("未登录", status=401)
    profile = getattr(request.user, "operator_profile", None)
    if profile is None or profile.status != OperatorProfile.ST_APPROVED:
        return fail("账号未通过审批", status=403)
    return ok({"user": serialize_user(request.user)})


@csrf_exempt
@require_http_methods(["POST", "PATCH"])
@require_login
def auth_profile_update(request):
    """个人中心：更新显示名、邮箱、飞书接收人。"""
    from django.utils import timezone

    body = _body(request)
    profile = getattr(request.user, "operator_profile", None)
    if profile is None:
        return fail("无运营档案", status=400)

    update_fields: list[str] = []
    if "display_name" in body:
        name = str(body.get("display_name") or "").strip()[:64]
        if not name:
            return fail("显示名不能为空")
        profile.display_name = name
        update_fields.append("display_name")

    if "email" in body:
        email = str(body.get("email") or "").strip()[:254]
        request.user.email = email
        request.user.save(update_fields=["email"])

    if "feishu_notify_name" in body:
        name = str(body.get("feishu_notify_name") or "").strip()[:64]
        # 空则存空，序列化时回退 username
        profile.feishu_notify_name = name
        update_fields.append("feishu_notify_name")

    if "feishu_receive_ids" in body:
        raw = str(body.get("feishu_receive_ids") or "")
        parts: list[str] = []
        seen: set[str] = set()
        for chunk in raw.replace("\n", ",").replace(";", ",").split(","):
            s = chunk.strip()
            if not s or s in seen:
                continue
            seen.add(s)
            parts.append(s)
        profile.feishu_receive_ids = "\n".join(parts)
        update_fields.append("feishu_receive_ids")

    if "feishu_receive_id_type" in body:
        id_type = str(body.get("feishu_receive_id_type") or "open_id").strip()
        if id_type not in {"open_id", "user_id", "email"}:
            return fail("飞书接收人 ID 类型须为 open_id / user_id / email")
        profile.feishu_receive_id_type = id_type
        update_fields.append("feishu_receive_id_type")

    if update_fields:
        profile.updated_at = timezone.now()
        update_fields.append("updated_at")
        profile.save(update_fields=update_fields)

    return ok({"user": serialize_user(request.user)})


@require_GET
@require_super_admin
def auth_pending_registrations(request):
    page, page_size = _parse_list_page(request)
    qs = (
        OperatorProfile.objects.filter(status=OperatorProfile.ST_PENDING)
        .select_related("user")
        .order_by("id")
    )
    total = qs.count()
    offset = (page - 1) * page_size
    items = [
        {
            "user_id": p.user_id,
            "username": p.user.username,
            "email": p.user.email,
            "display_name": p.display_name,
            "operator_type": p.operator_type,
            "operator_type_label": dict(OperatorProfile.TYPE_CHOICES).get(
                p.operator_type, ""
            ),
            "role": p.role,
            "role_label": dict(OperatorProfile.ROLE_CHOICES).get(p.role, ""),
            "team": p.team or "",
            "team_label": p.team_label(),
            "created_at": p.created_at.isoformat() if p.created_at else None,
        }
        for p in qs[offset : offset + page_size]
    ]
    return ok(_list_page_response(items, page=page, page_size=page_size, total=total))


@require_GET
@require_super_admin
def auth_registration_history(request):
    """注册审批记录（已通过 / 已拒绝）。"""
    page, page_size = _parse_list_page(request)
    qs = (
        OperatorProfile.objects.filter(
            status__in=(OperatorProfile.ST_APPROVED, OperatorProfile.ST_REJECTED)
        )
        .exclude(reviewed_at__isnull=True)
        .select_related("user", "reviewed_by")
        .order_by("-reviewed_at", "-id")
    )
    total = qs.count()
    offset = (page - 1) * page_size
    items = []
    for p in qs[offset : offset + page_size]:
        reviewer = p.reviewed_by
        items.append(
            {
                "user_id": p.user_id,
                "username": p.user.username,
                "email": p.user.email,
                "display_name": p.display_name or p.user.username,
                "operator_type": p.operator_type,
                "operator_type_label": dict(OperatorProfile.TYPE_CHOICES).get(
                    p.operator_type, ""
                ),
                "status": p.status,
                "status_label": dict(OperatorProfile.STATUS_CHOICES).get(p.status, ""),
                "reject_reason": p.reject_reason,
                "reviewed_by": (
                    getattr(getattr(reviewer, "operator_profile", None), "display_name", None)
                    or (reviewer.username if reviewer else "")
                ),
                "reviewed_at": p.reviewed_at.isoformat() if p.reviewed_at else None,
                "created_at": p.created_at.isoformat() if p.created_at else None,
            }
        )
    return ok(_list_page_response(items, page=page, page_size=page_size, total=total))


@require_GET
@require_super_admin
def auth_users_list(request):
    """用户管理列表（超管）；待审批注册请走注册审批页，此处默认不含 pending。"""
    page, page_size = _parse_list_page(request)
    qs = (
        OperatorProfile.objects.select_related("user")
        .exclude(status=OperatorProfile.ST_PENDING)
        .order_by("-created_at", "id")
    )
    total = qs.count()
    offset = (page - 1) * page_size
    items = []
    for p in qs[offset : offset + page_size]:
        u = p.user
        shop_ids = list(
            ShopAssignment.objects.filter(user=u).values_list("shop_id", flat=True)
        )
        items.append(
            {
                "user_id": u.id,
                "username": u.username,
                "email": u.email or "",
                "display_name": p.display_name or u.username,
                "role": p.role,
                "role_label": dict(OperatorProfile.ROLE_CHOICES).get(p.role, ""),
                "operator_type": p.operator_type,
                "operator_type_label": dict(OperatorProfile.TYPE_CHOICES).get(
                    p.operator_type, ""
                ),
                "status": p.status,
                "status_label": dict(OperatorProfile.STATUS_CHOICES).get(p.status, ""),
                "is_active": bool(u.is_active),
                "is_super_admin": bool(p.is_super_admin),
                "is_team_admin": bool(p.is_team_admin),
                "team": p.team or "",
                "team_label": p.team_label(),
                "shop_ids": [str(x) for x in shop_ids],
                "shop_count": len(shop_ids),
                "created_at": p.created_at.isoformat() if p.created_at else None,
                "last_login": u.last_login.isoformat() if u.last_login else None,
            }
        )
    return ok(_list_page_response(items, page=page, page_size=page_size, total=total))


@csrf_exempt
@require_http_methods(["POST"])
@require_super_admin
def auth_user_set_active(request, user_id: int):
    """启用 / 禁用用户。"""
    data = _body(request)
    if "is_active" not in data:
        return fail("is_active required", status=400)
    want_active = bool(data.get("is_active"))
    if user_id == request.user.id:
        return fail("不能禁用或操作自己的账号", status=400)

    profile = (
        OperatorProfile.objects.select_related("user").filter(user_id=user_id).first()
    )
    if profile is None:
        return fail("用户不存在", status=404)
    if profile.is_super_admin:
        return fail("不能禁用超级管理员", status=400)
    if want_active and profile.status != OperatorProfile.ST_APPROVED:
        return fail("仅已通过审批的用户可以启用", status=400)

    profile.user.is_active = want_active
    profile.user.save(update_fields=["is_active"])
    profile.updated_at = timezone.now()
    profile.save(update_fields=["updated_at"])
    return ok(
        {
            "user_id": user_id,
            "is_active": bool(profile.user.is_active),
            "status": profile.status,
        }
    )


@csrf_exempt
@require_http_methods(["POST"])
@require_super_admin
def auth_user_delete(request, user_id: int):
    """删除用户（级联删除运营档案与店铺绑定）。"""
    if user_id == request.user.id:
        return fail("不能删除自己的账号", status=400)
    profile = (
        OperatorProfile.objects.select_related("user").filter(user_id=user_id).first()
    )
    if profile is None:
        user = User.objects.filter(pk=user_id).first()
        if user is None:
            return fail("用户不存在", status=404)
        if user.is_superuser:
            return fail("不能删除系统超管", status=400)
        username = user.username
        user.delete()
        return ok({"deleted": True, "user_id": user_id, "username": username})

    if profile.is_super_admin:
        return fail("不能删除超级管理员", status=400)
    username = profile.user.username
    profile.user.delete()
    return ok({"deleted": True, "user_id": user_id, "username": username})


@csrf_exempt
@require_http_methods(["POST"])
@require_super_admin
def auth_user_set_role(request, user_id: int):
    """超管分配角色：运营 / 团队管理员 / 财务（不可改超级管理员）。"""
    data = _body(request)
    role = str(data.get("role") or "").strip()
    team = str(data.get("team") or "").strip()
    valid_roles = {
        OperatorProfile.ROLE_OPERATOR,
        OperatorProfile.ROLE_TEAM_ADMIN,
        OperatorProfile.ROLE_FINANCE,
    }
    if role not in valid_roles:
        return fail("role 须为 operator / team_admin / finance", status=400)
    if user_id == request.user.id:
        return fail("不能修改自己的角色", status=400)

    profile = (
        OperatorProfile.objects.select_related("user").filter(user_id=user_id).first()
    )
    if profile is None:
        return fail("用户不存在", status=404)
    if profile.is_super_admin:
        return fail("不能修改超级管理员角色", status=400)

    if role == OperatorProfile.ROLE_TEAM_ADMIN:
        if team not in (OperatorProfile.TEAM_HONGGE, OperatorProfile.TEAM_LIPING):
            return fail("团队管理员须指定 team（hongge / liping）", status=400)
        profile.team = team
    elif role == OperatorProfile.ROLE_OPERATOR:
        if team in (OperatorProfile.TEAM_HONGGE, OperatorProfile.TEAM_LIPING):
            profile.team = team
    else:
        profile.team = ""

    profile.role = role
    profile.updated_at = timezone.now()
    profile.save(update_fields=["role", "team", "updated_at"])
    return ok(
        {
            "user_id": user_id,
            "role": profile.role,
            "role_label": dict(OperatorProfile.ROLE_CHOICES).get(profile.role, ""),
            "team": profile.team or "",
            "team_label": profile.team_label(),
        }
    )


@csrf_exempt
@require_http_methods(["POST"])
@require_super_admin
def auth_review_registration(request, user_id: int):
    data = _body(request)
    approve = bool(data.get("approve"))
    reason = str(data.get("reason") or "").strip()
    profile = (
        OperatorProfile.objects.select_related("user").filter(user_id=user_id).first()
    )
    if profile is None:
        return fail("用户不存在", status=404)
    if profile.status != OperatorProfile.ST_PENDING:
        return fail("该申请已处理")

    profile.reviewed_by = request.user
    profile.reviewed_at = timezone.now()
    profile.updated_at = timezone.now()
    if approve:
        profile.status = OperatorProfile.ST_APPROVED
        profile.reject_reason = ""
        profile.user.is_active = True
        profile.user.save(update_fields=["is_active"])
    else:
        profile.status = OperatorProfile.ST_REJECTED
        profile.reject_reason = reason or "未通过"
    profile.save()
    return ok({"user": serialize_user(profile.user), "status": profile.status})


@require_GET
@require_login
def auth_pending_counts(request):
    """待办数量：注册审批、店铺绑定申请（超管）。"""
    reg = 0
    shop = 0
    if is_super_admin(request.user):
        reg = OperatorProfile.objects.filter(status=OperatorProfile.ST_PENDING).count()
        shop = ShopBindRequest.objects.filter(status=ShopBindRequest.ST_PENDING).count()
    return ok({"pending_registrations": reg, "pending_shop_binds": shop})


# ---------- 店铺管理 / 绑定 ----------


def _shop_bind_status(shop_id: str) -> dict:
    asg = ShopAssignment.objects.filter(shop_id=shop_id).select_related("user").first()
    pending = (
        ShopBindRequest.objects.filter(shop_id=shop_id, status=ShopBindRequest.ST_PENDING)
        .order_by("-id")
        .first()
    )
    if asg:
        status = "bound"
        operator = {
            "user_id": asg.user_id,
            "username": asg.user.username,
            "display_name": getattr(asg.user, "operator_profile", None)
            and asg.user.operator_profile.display_name
            or asg.user.username,
        }
    else:
        status = "unbound"
        operator = None
    pending_info = None
    if pending:
        pending_info = {
            "id": pending.id,
            "action": pending.action,
            "user_id": pending.user_id,
            "username": pending.user.username,
            "created_at": pending.created_at.isoformat() if pending.created_at else None,
        }
        if pending.action == ShopBindRequest.ACTION_BIND:
            status = "pending_bind"
        elif pending.action == ShopBindRequest.ACTION_UNBIND:
            status = "pending_unbind"
    return {"bind_status": status, "operator": operator, "pending": pending_info}


def _shop_finance_fields(s: Shop) -> dict:
    exempt = s.is_commission_exempt()
    return {
        "team": s.team or "",
        "team_label": s.team_label(),
        "shop_commission_rate": float(s.shop_commission_rate or 0),
        "effective_shop_commission_rate": float(s.effective_shop_commission_rate()),
        "commission_exempt": exempt,
        "need_account_fee": bool(s.need_account_fee),
        "account_fee_cny": float(s.account_fee_cny or 0),
        "registered_at": s.registered_at.isoformat() if s.registered_at else None,
        "can_edit_finance_fields": False,  # filled per-request
    }


@require_GET
@require_login
def shops_manage_list(request):
    """店铺管理列表：运营看未绑定+自己的；超管/财务看全部。"""
    status_f = (request.GET.get("status") or "").strip()  # unbound/bound/pending_bind/...
    team_f = (request.GET.get("team") or "").strip()
    enabled_f = (request.GET.get("enabled") or "").strip()  # active / disabled / all
    q = (request.GET.get("q") or "").strip()
    try:
        page = max(int(request.GET.get("page") or 1), 1)
    except ValueError:
        return fail("page must be int", status=400)
    try:
        page_size = min(max(int(request.GET.get("page_size") or 20), 1), 100)
    except ValueError:
        return fail("page_size must be int", status=400)

    view_all = can_view_all_shops(request.user)
    if view_all:
        qs = Shop.objects.all().order_by("shop_id")
        if enabled_f == "disabled":
            qs = qs.filter(enabled=False)
        elif enabled_f in ("", "active"):
            qs = qs.filter(enabled=True)
        # enabled_f == "all" → 不过滤
    else:
        qs = Shop.objects.filter(enabled=True).order_by("shop_id")
    if q:
        qs = qs.filter(Q(shop_id__icontains=q) | Q(name__icontains=q))
    if team_f in {Shop.TEAM_HONGGE, Shop.TEAM_LIPING}:
        qs = qs.filter(team=team_f)

    my_shop_ids = list(
        ShopAssignment.objects.filter(user=request.user).values_list("shop_id", flat=True)
    )
    can_edit = is_super_admin(request.user) or is_finance(request.user)

    items_all = []
    for s in qs:
        meta = _shop_bind_status(s.shop_id)
        row = {
            "shop_id": s.shop_id,
            "name": s.name or s.shop_id,
            "platform": s.platform,
            "enabled": s.enabled,
            **meta,
            **_shop_finance_fields(s),
            "can_edit_finance_fields": can_edit,
        }
        if not view_all:
            # 运营：未绑定 / 待审绑定 / 自己的店
            if row["bind_status"] == "bound" and s.shop_id not in my_shop_ids:
                continue
            if row["bind_status"] == "pending_unbind" and s.shop_id not in my_shop_ids:
                if row.get("operator") and row["operator"]["user_id"] != request.user.id:
                    continue
        if status_f and row["bind_status"] != status_f:
            continue
        items_all.append(row)

    total = len(items_all)
    start = (page - 1) * page_size
    page_items = items_all[start : start + page_size]
    return ok(
        {
            "items": page_items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "my_shop_ids": my_shop_ids,
            "is_super_admin": is_super_admin(request.user),
            "can_edit_finance_fields": can_edit,
            "team_options": [
                {"value": Shop.TEAM_HONGGE, "label": "TikTok团队"},
                {"value": Shop.TEAM_LIPING, "label": "多平台团队"},
            ],
        }
    )


@csrf_exempt
@require_http_methods(["POST"])
@require_super_or_finance
def shops_update_finance(request):
    """
    超管/财务更新店铺经营字段：团队、店铺佣金、账号费用、注册时间。
    body: shop_id + 可选字段
    """
    data = _body(request)
    shop_id = str(data.get("shop_id") or "").strip()
    if not shop_id:
        return fail("需要 shop_id")
    shop = Shop.objects.filter(pk=shop_id).first()
    if shop is None:
        return fail("店铺不存在", status=404)

    updated: list[str] = []
    if "team" in data:
        team = str(data.get("team") or "").strip()
        if team and team not in {Shop.TEAM_HONGGE, Shop.TEAM_LIPING}:
            return fail("团队须为 hongge / liping 或留空")
        shop.team = team
        updated.append("team")

    if "shop_commission_rate" in data:
        try:
            rate = float(data.get("shop_commission_rate"))
        except (TypeError, ValueError):
            return fail("店铺佣金须为数字（如 0.06）")
        if not (0 <= rate <= 1):
            return fail("店铺佣金应在 0～1 之间（6% 填 0.06）")
        shop.shop_commission_rate = rate
        updated.append("shop_commission_rate")

    if "need_account_fee" in data:
        shop.need_account_fee = bool(data.get("need_account_fee"))
        updated.append("need_account_fee")

    if "account_fee_cny" in data:
        try:
            fee = float(data.get("account_fee_cny"))
        except (TypeError, ValueError):
            return fail("账号费用金额须为数字")
        if fee < 0:
            return fail("账号费用不能为负")
        shop.account_fee_cny = fee
        updated.append("account_fee_cny")

    if "registered_at" in data:
        raw = data.get("registered_at")
        if raw in (None, ""):
            shop.registered_at = None
        else:
            try:
                shop.registered_at = date.fromisoformat(str(raw)[:10])
            except ValueError:
                return fail("注册时间须为 YYYY-MM-DD")
        updated.append("registered_at")

    if not updated:
        return fail("未提供可更新字段")

    shop.updated_at = timezone.now()
    shop.save()
    return ok(
        {
            "shop_id": shop.shop_id,
            **_shop_finance_fields(shop),
            "can_edit_finance_fields": True,
            "updated_fields": updated,
            "message": "已保存店铺经营配置",
        }
    )


@csrf_exempt
@require_http_methods(["POST"])
@require_super_admin
def shops_set_enabled(request):
    """超管启用/停用店铺；停用后 Open API / 补货 / 调库存等不再处理该店。"""
    data = _body(request)
    shop_id = str(data.get("shop_id") or "").strip()
    if not shop_id:
        return fail("需要 shop_id")
    if "enabled" not in data:
        return fail("需要 enabled（true/false）")
    enabled = bool(data.get("enabled"))
    shop = Shop.objects.filter(pk=shop_id).first()
    if shop is None:
        return fail("店铺不存在", status=404)
    if shop.enabled == enabled:
        msg = "店铺已是启用状态" if enabled else "店铺已是停用状态"
        return ok({"shop_id": shop.shop_id, "enabled": shop.enabled, "message": msg})
    shop.enabled = enabled
    shop.updated_at = timezone.now()
    shop.save(update_fields=["enabled", "updated_at"])
    action = "启用" if enabled else "停用"
    return ok(
        {
            "shop_id": shop.shop_id,
            "enabled": shop.enabled,
            "message": f"已{action}店铺 {shop.shop_id}",
        }
    )


@csrf_exempt
@require_http_methods(["POST"])
@require_login
def shops_bind_request(request):
    """运营申请绑定/解绑。"""
    data = _body(request)
    shop_id = str(data.get("shop_id") or "").strip()
    action = str(data.get("action") or "").strip()
    reason = str(data.get("reason") or "").strip()
    if action not in {ShopBindRequest.ACTION_BIND, ShopBindRequest.ACTION_UNBIND}:
        return fail("action 必须是 bind 或 unbind")
    shop = Shop.objects.filter(pk=shop_id, enabled=True).first()
    if shop is None:
        return fail("店铺不存在", status=404)

    if ShopBindRequest.objects.filter(
        shop_id=shop_id, status=ShopBindRequest.ST_PENDING
    ).exists():
        return fail("该店铺已有待审批申请")

    asg = ShopAssignment.objects.filter(shop_id=shop_id).first()

    if action == ShopBindRequest.ACTION_BIND:
        if asg is not None:
            return fail("店铺已被绑定")
    else:
        if asg is None or asg.user_id != request.user.id:
            return fail("只能申请解绑自己绑定的店铺")

    req = ShopBindRequest.objects.create(
        shop_id=shop_id,
        user=request.user,
        action=action,
        reason=reason,
        status=ShopBindRequest.ST_PENDING,
        updated_at=timezone.now(),
    )
    return ok({"id": req.id, "status": req.status, "message": "已提交申请，等待管理员审批"})


@csrf_exempt
@require_http_methods(["POST"])
@require_super_admin
def shops_bind_review(request, request_id: int):
    data = _body(request)
    approve = bool(data.get("approve"))
    note = str(data.get("note") or "").strip()
    req = (
        ShopBindRequest.objects.select_related("user")
        .filter(pk=request_id)
        .first()
    )
    if req is None:
        return fail("申请不存在", status=404)
    if req.status != ShopBindRequest.ST_PENDING:
        return fail("申请已处理")

    req.reviewed_by = request.user
    req.reviewed_at = timezone.now()
    req.review_note = note
    req.updated_at = timezone.now()

    if not approve:
        req.status = ShopBindRequest.ST_REJECTED
        req.save()
        return ok({"status": req.status})

    if req.action == ShopBindRequest.ACTION_BIND:
        if ShopAssignment.objects.filter(shop_id=req.shop_id).exists():
            req.status = ShopBindRequest.ST_REJECTED
            req.review_note = "店铺已被他人绑定"
            req.save()
            return fail("店铺已被绑定")
        ShopAssignment.objects.create(
            shop_id=req.shop_id,
            user=req.user,
            assigned_by=request.user,
            note=note or "审批通过绑定",
            updated_at=timezone.now(),
        )
    else:
        deleted, _ = ShopAssignment.objects.filter(
            shop_id=req.shop_id, user=req.user
        ).delete()
        if not deleted:
            req.status = ShopBindRequest.ST_REJECTED
            req.review_note = "绑定关系不存在"
            req.save()
            return fail("绑定关系不存在")

    req.status = ShopBindRequest.ST_APPROVED
    req.save()
    return ok({"status": req.status})


@csrf_exempt
@require_http_methods(["POST"])
@require_super_admin
def shops_admin_assign(request):
    """超管主动分配店铺给运营或团队管理员。"""
    data = _body(request)
    shop_id = str(data.get("shop_id") or "").strip()
    user_id = data.get("user_id")
    note = str(data.get("note") or "").strip()
    if not shop_id or not user_id:
        return fail("需要 shop_id 与 user_id")
    shop = Shop.objects.filter(pk=shop_id, enabled=True).first()
    if shop is None:
        return fail("店铺不存在", status=404)
    user = User.objects.filter(pk=user_id).select_related("operator_profile").first()
    if user is None:
        return fail("用户不存在", status=404)
    profile = getattr(user, "operator_profile", None)
    if profile is None or profile.status != OperatorProfile.ST_APPROVED:
        return fail("只能分配给已审批通过的用户")
    if profile.role not in (
        OperatorProfile.ROLE_OPERATOR,
        OperatorProfile.ROLE_TEAM_ADMIN,
    ):
        return fail("只能分配给运营或团队管理员")
    if profile.role == OperatorProfile.ROLE_TEAM_ADMIN:
        shop_team = str(shop.team or "").strip()
        admin_team = str(profile.team or "").strip()
        if shop_team and admin_team and shop_team != admin_team:
            return fail("该店铺不属于该团队管理员的团队")

    # 取消相关 pending；若店已绑定他人则先解绑再分配
    ShopBindRequest.objects.filter(
        shop_id=shop_id, status=ShopBindRequest.ST_PENDING
    ).update(status=ShopBindRequest.ST_CANCELLED, updated_at=timezone.now())
    ShopAssignment.objects.filter(shop_id=shop_id).exclude(user=user).delete()

    obj, _ = ShopAssignment.objects.update_or_create(
        shop_id=shop_id,
        defaults={
            "user": user,
            "assigned_by": request.user,
            "note": note or "管理员分配",
            "updated_at": timezone.now(),
        },
    )
    return ok({"shop_id": obj.shop_id, "user_id": obj.user_id})


@csrf_exempt
@require_http_methods(["POST"])
@require_super_admin
def shops_admin_unbind(request):
    data = _body(request)
    shop_id = str(data.get("shop_id") or "").strip()
    if not shop_id:
        return fail("需要 shop_id")
    n, _ = ShopAssignment.objects.filter(shop_id=shop_id).delete()
    ShopBindRequest.objects.filter(
        shop_id=shop_id, status=ShopBindRequest.ST_PENDING
    ).update(status=ShopBindRequest.ST_CANCELLED, updated_at=timezone.now())
    if not n:
        return fail("该店铺当前未绑定")
    return ok({"unbound": True, "shop_id": shop_id})


@require_GET
@require_super_admin
def shops_operators_list(_request):
    qs = (
        OperatorProfile.objects.filter(
            status=OperatorProfile.ST_APPROVED,
            role__in=(
                OperatorProfile.ROLE_OPERATOR,
                OperatorProfile.ROLE_TEAM_ADMIN,
            ),
        )
        .select_related("user")
        .order_by("user__username")
    )
    items = []
    for p in qs:
        shop_ids = [
            str(sid)
            for sid in ShopAssignment.objects.filter(user=p.user).values_list(
                "shop_id", flat=True
            )
        ]
        items.append(
            {
                "user_id": p.user_id,
                "username": p.user.username,
                "display_name": p.display_name or p.user.username,
                "operator_type": p.operator_type,
                "role": p.role,
                "role_label": dict(OperatorProfile.ROLE_CHOICES).get(p.role, ""),
                "team": p.team or "",
                "team_label": p.team_label(),
                "shop_ids": shop_ids,
                "shop_id": shop_ids[0] if shop_ids else None,
            }
        )
    return ok({"items": items})


# ---------- 首页店铺数据 / 今日榜单 ----------


def _mexico_today_str() -> str:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    return datetime.now(ZoneInfo("America/Mexico_City")).date().isoformat()


def _mexico_today_date() -> date:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    return datetime.now(ZoneInfo("America/Mexico_City")).date()


def _today_str() -> str:
    return _mexico_today_str()


def _shop_day_stats(shop_id: str, day: str) -> dict:
    """单店今日统计（兼容）；批量场景请用 _shop_day_stats_batch。"""
    return _shop_day_stats_batch([shop_id], day).get(
        str(shop_id),
        {
            "orders": 0,
            "sales": 0.0,
            "profit": 0.0,
            "profit_ready": False,
            "sales_source": "none",
        },
    )


def _visible_shops_cache_tag(shop_ids: list[str] | None) -> str:
    """店铺范围压缩成短缓存标签（避免 Redis/Memcached 超长 key）。"""
    if shop_ids is None:
        return "all"
    raw = ",".join(sorted(str(s) for s in shop_ids if s))
    if not raw:
        return "none"
    return hashlib.md5(raw.encode("utf-8")).hexdigest()[:16]


def _empty_shop_day_stats() -> dict:
    return {
        "orders": 0,
        "sales": 0.0,
        "profit": 0.0,
        "refund": 0.0,
        "sales_value": 0.0,
        "refund_rate": None,
        "roi": None,
        "profit_ready": False,
        "sales_source": "none",
    }


def _shop_multi_day_stats_batch(
    shop_ids: list[str], days: list[str]
) -> dict[str, dict[str, dict]]:
    """
    多日批量统计：订单数来自 OrderLine 去重；销售额/毛利来自 ProfitOrder。
    一次 OrderLine + 一次 ProfitOrder 覆盖所有日期，避免按日重复扫表。
    返回 day → shop_id → stats。
    """
    ids = [str(s) for s in shop_ids if s]
    day_list = sorted({str(d)[:10] for d in days if d})
    out: dict[str, dict[str, dict]] = {
        day: {sid: _empty_shop_day_stats() for sid in ids} for day in day_list
    }
    if not ids or not day_list:
        return out

    cancelled = ("CANCELLED", "已取消")
    for row in (
        OrderLine.objects.filter(shop_id__in=ids, create_date__in=day_list)
        .exclude(status__in=cancelled)
        .values("shop_id", "create_date")
        .annotate(orders=Count("order_id", distinct=True))
    ):
        raw = row["create_date"]
        day = raw.isoformat()[:10] if hasattr(raw, "isoformat") else str(raw or "")[:10]
        sid = str(row["shop_id"])
        if day in out and sid in out[day]:
            out[day][sid]["orders"] = int(row["orders"] or 0)

    for row in (
        ProfitOrder.objects.filter(shop_id__in=ids, create_date__in=day_list)
        .values("shop_id", "create_date")
        .annotate(
            sales=_sum_sales_excl_unpaid(),
            profit=_sum_profit_excl_unpaid(),
            refund=_sum_refund_excl_unpaid(),
            sales_value=_sum_field_excl_unpaid(
                F("purchase_cost_total") + F("headway_cost_total")
            ),
            orders=Count("id"),
        )
    ):
        raw = row["create_date"]
        day = raw.isoformat()[:10] if hasattr(raw, "isoformat") else str(raw or "")[:10]
        sid = str(row["shop_id"])
        if day not in out or sid not in out[day]:
            continue
        profit_rows = int(row["orders"] or 0)
        if profit_rows <= 0:
            continue
        sales = float(row["sales"] or 0)
        profit = float(row["profit"] or 0)
        refund = float(row["refund"] or 0)
        sales_value = float(row["sales_value"] or 0)
        out[day][sid].update(
            {
                "sales": sales,
                "profit": profit,
                "refund": refund,
                "sales_value": sales_value,
                "refund_rate": _pct_ratio(refund, sales),
                "roi": _pct_ratio(profit, sales_value),
                "profit_ready": True,
                "sales_source": "profit",
                "_profit_rows": profit_rows,
            }
        )
    return out


def _shop_day_stats_batch(shop_ids: list[str], day: str) -> dict[str, dict]:
    """
    批量单日统计：订单数来自 OrderLine 去重；销售额/毛利来自 ProfitOrder。
    一次 OrderLine + 一次 ProfitOrder，避免按店 N+1。
    """
    day_n = str(day or "")[:10]
    return _shop_multi_day_stats_batch(shop_ids, [day_n]).get(day_n) or {
        str(s): _empty_shop_day_stats() for s in shop_ids if s
    }


def _profit_range_by_shop_batch(
    shop_ids: list[str], start: str, end: str
) -> dict[str, dict]:
    """批量区间毛利聚合：shop_id → {orders, sales, profit}。"""
    ids = [str(s) for s in shop_ids if s]
    out: dict[str, dict] = {
        sid: {"orders": 0, "sales": 0.0, "profit": 0.0} for sid in ids
    }
    if not ids:
        return out
    for row in (
        ProfitOrder.objects.filter(
            shop_id__in=ids, create_date__gte=start, create_date__lte=end
        )
        .values("shop_id")
        .annotate(
            sales=_sum_sales_excl_unpaid(),
            profit=_sum_profit_excl_unpaid(),
            orders=Count("id"),
        )
    ):
        sid = str(row["shop_id"])
        if sid not in out:
            continue
        out[sid] = {
            "orders": int(row["orders"] or 0),
            "sales": float(row["sales"] or 0),
            "profit": float(row["profit"] or 0),
        }
    return out


def _operator_by_shop_map(
    shop_ids: list[str] | None = None,
) -> dict[str, dict]:
    """
    shop_id → {user_id, display_name, username, operator_type, operator_type_label}
    同一店多绑定取第一条（与原先 .first() 一致）。
    """
    qs = ShopAssignment.objects.select_related("user", "user__operator_profile")
    if shop_ids is not None:
        qs = qs.filter(shop_id__in=shop_ids)
    out: dict[str, dict] = {}
    for asg in qs:
        sid = str(asg.shop_id)
        if sid in out:
            continue
        profile = getattr(asg.user, "operator_profile", None)
        op_type = profile.operator_type if profile else ""
        display_name = (profile.display_name if profile else "") or asg.user.username
        out[sid] = {
            "user_id": int(asg.user_id),
            "display_name": display_name or "—",
            "username": asg.user.username,
            "operator_type": op_type,
            "operator_type_label": (
                dict(OperatorProfile.TYPE_CHOICES).get(op_type, "") if profile else ""
            ),
        }
    return out


def _daily_trend_for_shops(shop_ids: list[str], start: str, end: str) -> list[dict]:
    """按 create_date 汇总可见店铺毛利；缺日补 0。

    shop_ids 为空列表时返回全 0（不回落成全店数据）。
    """
    from datetime import datetime as dt

    start_d = dt.strptime(start, "%Y-%m-%d").date()
    end_d = dt.strptime(end, "%Y-%m-%d").date()

    def _empty_days() -> list[dict]:
        out: list[dict] = []
        cur = start_d
        while cur <= end_d:
            out.append(
                {
                    "date": cur.isoformat(),
                    "sales": 0.0,
                    "profit": 0.0,
                    "orders": 0,
                    "sales_value": 0.0,
                    "refund": 0.0,
                    "profit_rate": None,
                    "refund_rate": None,
                    "roi": None,
                }
            )
            cur += timedelta(days=1)
        return out

    if not shop_ids:
        return _empty_days()

    from django.db.models import F

    by_day: dict[str, dict] = {}
    qs = ProfitOrder.objects.filter(
        shop_id__in=shop_ids,
        create_date__gte=start,
        create_date__lte=end,
    )
    sales_value_expr = F("purchase_cost_total") + F("headway_cost_total")
    for row in (
        qs.values("create_date")
        .annotate(
            sales=_sum_sales_excl_unpaid(),
            profit=_sum_profit_excl_unpaid(),
            refund=_sum_refund_excl_unpaid(),
            sales_value=_sum_field_excl_unpaid(sales_value_expr),
            orders=Count("id"),
        )
        .order_by("create_date")
    ):
        raw = row["create_date"]
        if hasattr(raw, "isoformat"):
            d = raw.isoformat()[:10]
        else:
            d = str(raw or "")[:10]
        if not d:
            continue
        sales = round(float(row["sales"] or 0), 2)
        profit = round(float(row["profit"] or 0), 2)
        refund = round(float(row["refund"] or 0), 2)
        sales_value = round(float(row["sales_value"] or 0), 2)
        by_day[d] = {
            "date": d,
            "sales": sales,
            "profit": profit,
            "orders": int(row["orders"] or 0),
            "sales_value": sales_value,
            "refund": refund,
            "profit_rate": _pct_ratio(profit, sales),
            "refund_rate": _pct_ratio(refund, sales),
            "roi": _pct_ratio(profit, sales_value),
        }

    out: list[dict] = []
    cur = start_d
    while cur <= end_d:
        key = cur.isoformat()
        out.append(
            by_day.get(
                key,
                {
                    "date": key,
                    "sales": 0.0,
                    "profit": 0.0,
                    "orders": 0,
                    "sales_value": 0.0,
                    "refund": 0.0,
                    "profit_rate": None,
                    "refund_rate": None,
                    "roi": None,
                },
            )
        )
        cur += timedelta(days=1)
    return out


@require_GET
@require_login
def home_shop_stats(request):
    """首页：关联店铺（或全店）指定业务日/近7天经营表 + 按日趋势。

    可选 query ``date``（YYYY-MM-DD，墨西哥业务日），默认今天；不可选未来日。
    """
    from django.core.cache import cache

    mexico_today = _mexico_today_str()
    raw_date = (request.GET.get("date") or "").strip()
    biz_date = raw_date or mexico_today
    if biz_date > mexico_today:
        biz_date = mexico_today

    biz_d = date.fromisoformat(biz_date)

    start_7 = (biz_d - timedelta(days=6)).isoformat()
    start_30 = (biz_d - timedelta(days=29)).isoformat()
    shop_ids = overview_visible_shop_ids(request.user)
    shops_qs = Shop.objects.filter(enabled=True)
    if shop_ids is not None:
        shops_qs = shops_qs.filter(shop_id__in=shop_ids)

    shop_list = list(shops_qs.order_by("shop_id"))
    visible_ids = [s.shop_id for s in shop_list]
    include_trend = str(request.GET.get("include_trend") or "1").strip().lower() not in {
        "0",
        "false",
        "no",
    }
    scope_tag = _visible_shops_cache_tag(visible_ids)
    # 今日业务日短缓存；历史日可缓存更久
    cache_ttl = 45 if biz_date == mexico_today else 180
    cache_key = (
        f"home:shop_stats:v3:{biz_date}:t{int(include_trend)}:{scope_tag}"
    )
    cached = cache.get(cache_key)
    if cached is not None:
        cached = dict(cached)
        cached["mexico_today"] = mexico_today
        cached["is_super_admin"] = is_super_admin(request.user)
        return ok(cached)

    yesterday = (biz_d - timedelta(days=1)).isoformat()
    lw_same_day = (biz_d - timedelta(days=7)).isoformat()
    multi_day = _shop_multi_day_stats_batch(
        visible_ids, [biz_date, yesterday, lw_same_day]
    )
    day_stats = multi_day.get(biz_date) or {}
    yday_stats = multi_day.get(yesterday) or {}
    lw_stats = multi_day.get(lw_same_day) or {}
    d7_stats = _profit_range_by_shop_batch(visible_ids, start_7, biz_date)
    op_by_shop = _operator_by_shop_map(visible_ids)

    rows = []
    operators_map: dict[int, dict] = {}
    for s in shop_list:
        sid = s.shop_id
        today_stats = day_stats.get(sid) or {}
        profit_7 = d7_stats.get(sid) or {}
        op = op_by_shop.get(sid)
        op_uid = int(op["user_id"]) if op else None
        op_name = op["display_name"] if op else "—"
        if op and op_uid is not None and op_uid not in operators_map:
            operators_map[op_uid] = {
                "user_id": op_uid,
                "display_name": op_name,
                "username": op["username"],
            }
        rows.append(
            {
                "shop_id": sid,
                "shop_name": s.name or sid,
                "operator": op_name,
                "operator_user_id": op_uid,
                "today_orders": int(today_stats.get("orders") or 0),
                "today_sales": round(float(today_stats.get("sales") or 0), 2),
                "today_profit": round(float(today_stats.get("profit") or 0), 2),
                "profit_ready": bool(today_stats.get("profit_ready")),
                "sales_source": today_stats.get("sales_source") or "none",
                "yesterday_orders": int((yday_stats.get(sid) or {}).get("orders") or 0),
                "yesterday_sales": round(float((yday_stats.get(sid) or {}).get("sales") or 0), 2),
                "yesterday_profit": round(float((yday_stats.get(sid) or {}).get("profit") or 0), 2),
                "d7_orders": int(profit_7.get("orders") or 0),
                "d7_sales": round(float(profit_7.get("sales") or 0), 2),
                "d7_profit": round(float(profit_7.get("profit") or 0), 2),
                "refund_rate": today_stats.get("refund_rate"),
                "roi": today_stats.get("roi"),
            }
        )

    totals = {
        "today_sales": round(sum(r["today_sales"] for r in rows), 2),
        "today_profit": round(sum(r["today_profit"] for r in rows), 2),
        "today_orders": sum(r["today_orders"] for r in rows),
        "yesterday_sales": round(sum(r["yesterday_sales"] for r in rows), 2),
        "yesterday_profit": round(sum(r["yesterday_profit"] for r in rows), 2),
        "yesterday_orders": sum(r["yesterday_orders"] for r in rows),
        "lw_same_day_sales": round(
            sum(float((lw_stats.get(sid) or {}).get("sales") or 0) for sid in visible_ids), 2
        ),
        "lw_same_day_profit": round(
            sum(float((lw_stats.get(sid) or {}).get("profit") or 0) for sid in visible_ids), 2
        ),
        "lw_same_day_orders": sum(
            int((lw_stats.get(sid) or {}).get("orders") or 0) for sid in visible_ids
        ),
    }
    profit_orders_today = int(
        sum(int((day_stats.get(sid) or {}).get("_profit_rows") or 0) for sid in visible_ids)
    )
    totals["profit_coverage_pct"] = round(
        profit_orders_today / totals["today_orders"] * 100, 1
    ) if totals["today_orders"] else 0.0
    totals["avg_order_sales"] = round(
        totals["today_sales"] / totals["today_orders"], 2
    ) if totals["today_orders"] else 0.0
    totals["sales_change_pct"] = round(
        (totals["today_sales"] - totals["yesterday_sales"]) / totals["yesterday_sales"] * 100,
        1,
    ) if totals["yesterday_sales"] else None
    totals["profit_change_pct"] = round(
        (totals["today_profit"] - totals["yesterday_profit"]) / totals["yesterday_profit"] * 100,
        1,
    ) if totals["yesterday_profit"] else None
    totals["orders_change_pct"] = round(
        (totals["today_orders"] - totals["yesterday_orders"]) / totals["yesterday_orders"] * 100,
        1,
    ) if totals["yesterday_orders"] else None
    totals["yesterday_profit_rate"] = round(
        totals["yesterday_profit"] / totals["yesterday_sales"] * 100, 1
    ) if totals["yesterday_sales"] else None
    totals["lw_same_day_profit_rate"] = round(
        totals["lw_same_day_profit"] / totals["lw_same_day_sales"] * 100, 1
    ) if totals["lw_same_day_sales"] else None
    # TikTok 总览另拉 performance_trend，可跳过这里的 7/30 日趋势以加速首屏
    daily_trend: list[dict] = []
    monthly_trend: list[dict] = []
    if include_trend:
        live_pt = {
            "date": biz_date,
            "sales": totals["today_sales"],
            "profit": totals["today_profit"],
            "orders": totals["today_orders"],
            "sales_value": round(
                sum(
                    float((day_stats.get(sid) or {}).get("sales_value") or 0)
                    for sid in visible_ids
                ),
                2,
            ),
            "refund": round(
                sum(
                    float((day_stats.get(sid) or {}).get("refund") or 0)
                    for sid in visible_ids
                ),
                2,
            ),
        }
        live_pt["profit_rate"] = _pct_ratio(live_pt["profit"], live_pt["sales"])
        live_pt["refund_rate"] = _pct_ratio(live_pt["refund"], live_pt["sales"])
        live_pt["roi"] = _pct_ratio(live_pt["profit"], live_pt["sales_value"])

        # 近 30 天一次聚合；「今天」历史段扫到昨天，业务日点用 live KPI 覆盖
        trend_end = yesterday if biz_date == mexico_today else biz_date
        if start_30 <= trend_end:
            monthly_trend = _daily_trend_for_shops(visible_ids, start_30, trend_end)
        else:
            monthly_trend = []
        monthly_trend = [
            p for p in monthly_trend if str(p.get("date") or "")[:10] != biz_date
        ]
        monthly_trend.append(dict(live_pt))
        daily_trend = [
            p for p in monthly_trend if str(p.get("date") or "")[:10] >= start_7
        ]

    operators = sorted(
        operators_map.values(),
        key=lambda x: (x["display_name"] or x["username"] or "").lower(),
    )

    payload = {
        "date": biz_date,
        "mexico_today": mexico_today,
        "is_super_admin": is_super_admin(request.user),
        "items": rows,
        "operators": operators,
        "daily_trend": daily_trend,
        "monthly_trend": monthly_trend,
        "totals": totals,
    }
    cache.set(cache_key, payload, cache_ttl)
    return ok(payload)


def _aggregate_trend_points(
    daily: list[dict], granularity: str
) -> list[dict]:
    """日趋势按周/月聚合；granularity=day 原样返回。"""
    if granularity == "day" or not daily:
        return daily
    buckets: dict[str, dict] = {}
    order: list[str] = []
    for p in daily:
        raw = str(p.get("date") or "")[:10]
        if not raw:
            continue
        d = date.fromisoformat(raw)
        if granularity == "week":
            key = (d - timedelta(days=d.weekday())).isoformat()
        else:
            key = d.replace(day=1).isoformat()
        if key not in buckets:
            buckets[key] = {
                "date": key,
                "sales": 0.0,
                "profit": 0.0,
                "orders": 0,
                "sales_value": 0.0,
                "refund": 0.0,
            }
            order.append(key)
        buckets[key]["sales"] += float(p.get("sales") or 0)
        buckets[key]["profit"] += float(p.get("profit") or 0)
        buckets[key]["orders"] += int(p.get("orders") or 0)
        buckets[key]["sales_value"] += float(p.get("sales_value") or 0)
        buckets[key]["refund"] += float(p.get("refund") or 0)
    out: list[dict] = []
    for key in sorted(order):
        row = buckets[key]
        profit = round(row["profit"], 2)
        sales = round(row["sales"], 2)
        refund = round(row["refund"], 2)
        sales_value = round(row["sales_value"], 2)
        out.append(
            {
                "date": row["date"],
                "sales": sales,
                "profit": profit,
                "orders": row["orders"],
                "sales_value": sales_value,
                "refund": refund,
                "profit_rate": _pct_ratio(profit, sales),
                "refund_rate": _pct_ratio(refund, sales),
                "roi": _pct_ratio(profit, sales_value),
            }
        )
    return out


def _trend_totals(points: list[dict]) -> dict:
    sales = round(sum(float(p.get("sales") or 0) for p in points), 2)
    profit = round(sum(float(p.get("profit") or 0) for p in points), 2)
    orders = sum(int(p.get("orders") or 0) for p in points)
    sales_value = round(sum(float(p.get("sales_value") or 0) for p in points), 2)
    refund = round(sum(float(p.get("refund") or 0) for p in points), 2)
    profit_rate = round(profit / sales * 100, 1) if sales > 0 else None
    refund_rate = round(refund / sales * 100, 1) if sales > 0 else None
    avg_order_sales = round(sales / orders, 2) if orders else 0.0
    roi = _pct_ratio(profit, sales_value)
    day_count = max(1, len(points))
    return {
        "sales": sales,
        "profit": profit,
        "orders": orders,
        "sales_value": sales_value,
        "refund": refund,
        "profit_rate": profit_rate,
        "refund_rate": refund_rate,
        "avg_order_sales": avg_order_sales,
        "roi": roi,
        "day_count": day_count,
    }


def _trend_daily_averages(points: list[dict], totals: dict) -> dict:
    """区间日均：金额/单量按天数均分；率类按有点的日简单平均。"""
    day_count = max(1, int(totals.get("day_count") or len(points) or 1))

    def _avg_rate(key: str) -> float | None:
        vals = [
            float(p[key])
            for p in points
            if p.get(key) is not None and str(p.get(key) or "") != ""
        ]
        if not vals:
            return totals.get(key)
        return round(sum(vals) / len(vals), 1)

    avg_order_vals = [
        round(float(p.get("sales") or 0) / int(p.get("orders") or 1), 2)
        for p in points
        if int(p.get("orders") or 0) > 0
    ]
    return {
        "sales": round(float(totals.get("sales") or 0) / day_count, 2),
        "profit": round(float(totals.get("profit") or 0) / day_count, 2),
        "orders": round(float(totals.get("orders") or 0) / day_count, 1),
        "refund": round(float(totals.get("refund") or 0) / day_count, 2),
        "profit_rate": _avg_rate("profit_rate"),
        "refund_rate": _avg_rate("refund_rate"),
        "roi": _avg_rate("roi"),
        "avg_order_sales": (
            round(sum(avg_order_vals) / len(avg_order_vals), 2)
            if avg_order_vals
            else totals.get("avg_order_sales")
        ),
        "day_count": day_count,
    }


def _apply_live_mexico_today(
    daily: list[dict], visible_ids: list[str], mexico_today: str
) -> None:
    """将 daily 中「今天」一点替换为与首页 KPI 一致的实时汇总。"""
    if not daily:
        return
    day_stats = _shop_day_stats_batch(visible_ids, mexico_today)
    live_sales = sum(float((day_stats.get(sid) or {}).get("sales") or 0) for sid in visible_ids)
    live_profit = sum(float((day_stats.get(sid) or {}).get("profit") or 0) for sid in visible_ids)
    live_orders = sum(int((day_stats.get(sid) or {}).get("orders") or 0) for sid in visible_ids)
    live_sv = round(
        sum(float((day_stats.get(sid) or {}).get("sales_value") or 0) for sid in visible_ids),
        2,
    )
    live_refund = round(
        sum(float((day_stats.get(sid) or {}).get("refund") or 0) for sid in visible_ids),
        2,
    )
    for p in daily:
        if str(p.get("date") or "")[:10] == mexico_today:
            p["sales"] = round(live_sales, 2)
            p["profit"] = round(live_profit, 2)
            p["orders"] = live_orders
            p["sales_value"] = live_sv
            p["refund"] = live_refund
            p["profit_rate"] = _pct_ratio(live_profit, live_sales)
            p["refund_rate"] = _pct_ratio(live_refund, live_sales)
            p["roi"] = _pct_ratio(live_profit, live_sv)
            break


def _month_start_iso(day_iso: str) -> str:
    return f"{str(day_iso)[:7]}-01"


def _month_bounds(period_month: str) -> tuple[str, str]:
    """YYYY-MM → (月初, 月末) ISO 日期。"""
    y, m = period_month.split("-")[:2]
    year, month = int(y), int(m)
    start = date(year, month, 1)
    if month == 12:
        end = date(year + 1, 1, 1) - timedelta(days=1)
    else:
        end = date(year, month + 1, 1) - timedelta(days=1)
    return start.isoformat(), end.isoformat()


def _operator_actual_for_range(
    shop_ids: list[str], start: str, end: str
) -> dict[int, dict]:
    """运营 user_id → 区间实际 {sales, profit, orders, shop_count}。"""
    op_by_shop = _operator_by_shop_map(shop_ids)
    range_stats = _profit_range_by_shop_batch(shop_ids, start, end)
    out: dict[int, dict] = {}
    for sid, stats in range_stats.items():
        op = op_by_shop.get(sid)
        if not op:
            continue
        uid = int(op["user_id"])
        row = out.setdefault(
            uid,
            {
                "user_id": uid,
                "display_name": op["display_name"],
                "username": op["username"],
                "sales": 0.0,
                "profit": 0.0,
                "orders": 0,
                "shop_count": 0,
            },
        )
        row["sales"] += float(stats.get("sales") or 0)
        row["profit"] += float(stats.get("profit") or 0)
        row["orders"] += int(stats.get("orders") or 0)
        row["shop_count"] += 1
    for row in out.values():
        row["sales"] = round(row["sales"], 2)
        row["profit"] = round(row["profit"], 2)
    return out


def _slice_daily_trend(daily: list[dict], start: str, end: str) -> list[dict]:
    start_n = str(start or "")[:10]
    end_n = str(end or "")[:10]
    return [
        p
        for p in daily
        if start_n <= str(p.get("date") or "")[:10] <= end_n
    ]


@require_GET
@require_login
def home_performance_trend(request):
    """业绩趋势：自定义区间 + 日/周/月粒度。"""
    from django.core.cache import cache

    mexico_today = _mexico_today_str()
    raw_start = (request.GET.get("start") or "").strip()
    raw_end = (request.GET.get("end") or "").strip()
    end = raw_end or mexico_today
    start = raw_start or end
    if end > mexico_today:
        end = mexico_today
    if start > mexico_today:
        start = mexico_today
    if start > end:
        start, end = end, start

    granularity = (request.GET.get("granularity") or "day").strip().lower()
    if granularity not in {"day", "week", "month"}:
        granularity = "day"

    shop_ids = overview_visible_shop_ids(request.user)
    shops_qs = Shop.objects.filter(enabled=True)
    if shop_ids is not None:
        shops_qs = shops_qs.filter(shop_id__in=shop_ids)
    visible_ids = [s.shop_id for s in shops_qs]
    scope_tag = _visible_shops_cache_tag(visible_ids)
    cache_ttl = 45 if end == mexico_today else 180
    cache_key = f"home:perf_trend:v2:{start}:{end}:{granularity}:{scope_tag}"
    cached = cache.get(cache_key)
    if cached is not None:
        cached = dict(cached)
        cached["mexico_today"] = mexico_today
        return ok(cached)

    span_days = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
    prev_end = date.fromisoformat(start) - timedelta(days=1)
    prev_start = prev_end - timedelta(days=span_days - 1)
    wow_end_d = date.fromisoformat(end) - timedelta(days=7)
    wow_start_d = date.fromisoformat(start) - timedelta(days=7)
    month_start = _month_start_iso(end) if start == end else start

    # 一次扫齐：主区间 + 环比 + 同比周 + 单日 MTD
    scan_start = min(
        start,
        prev_start.isoformat(),
        wow_start_d.isoformat(),
        month_start,
    )
    scan_end = max(end, prev_end.isoformat(), wow_end_d.isoformat())
    all_daily = _daily_trend_for_shops(visible_ids, scan_start, scan_end)
    if end == mexico_today or scan_end == mexico_today or mexico_today <= scan_end:
        if any(str(p.get("date") or "")[:10] == mexico_today for p in all_daily):
            _apply_live_mexico_today(all_daily, visible_ids, mexico_today)

    daily = _slice_daily_trend(all_daily, start, end)
    points = _aggregate_trend_points(daily, granularity)
    totals = _trend_totals(points)
    daily_avg = _trend_daily_averages(points, totals)
    daily_avg_basis = "range"
    daily_avg_range = {"start": start, "end": end}

    # 单天视图：日均展示该日所在自然月 MTD 日均（避免与当日/单日总量重复）
    if start == end:
        mtd_daily = _slice_daily_trend(all_daily, month_start, end)
        mtd_points = _aggregate_trend_points(mtd_daily, "day")
        mtd_totals = _trend_totals(mtd_points)
        daily_avg = _trend_daily_averages(mtd_points, mtd_totals)
        daily_avg_basis = "month_mtd"
        daily_avg_range = {"start": month_start, "end": end}

    prev_daily = _slice_daily_trend(
        all_daily, prev_start.isoformat(), prev_end.isoformat()
    )
    prev_points = _aggregate_trend_points(prev_daily, granularity)
    prev_totals = _trend_totals(prev_points)

    def _delta_pct(cur: float, prev: float) -> float | None:
        if prev <= 0:
            return None
        return round((cur - prev) / prev * 100, 1)

    def _delta_pp(cur: float | None, prev: float | None) -> float | None:
        if cur is None or prev is None:
            return None
        return round(float(cur) - float(prev), 1)

    def _delta_pct_optional(cur: float | None, prev: float | None) -> float | None:
        if cur is None or prev is None:
            return None
        return _delta_pct(float(cur), float(prev))

    def _delta_pct_abs_base(cur: float, prev: float) -> float | None:
        """退款等可能为负：分母取绝对值。"""
        base = abs(float(prev))
        if base <= 0:
            return None
        return round((float(cur) - float(prev)) / base * 100, 1)

    compare = {
        "sales_change_pct": _delta_pct(totals["sales"], prev_totals["sales"]),
        "profit_change_pct": _delta_pct(totals["profit"], prev_totals["profit"]),
        "orders_change_pct": _delta_pct(float(totals["orders"]), float(prev_totals["orders"])),
        "profit_rate_change_pp": _delta_pp(
            totals.get("profit_rate"), prev_totals.get("profit_rate")
        ),
        "roi_change_pct": _delta_pct_optional(totals.get("roi"), prev_totals.get("roi")),
        "avg_order_sales_change_pct": _delta_pct(
            float(totals.get("avg_order_sales") or 0),
            float(prev_totals.get("avg_order_sales") or 0),
        ),
        "refund_change_pct": _delta_pct_abs_base(
            float(totals.get("refund") or 0),
            float(prev_totals.get("refund") or 0),
        ),
        "refund_rate_change_pp": _delta_pp(
            totals.get("refund_rate"), prev_totals.get("refund_rate")
        ),
    }

    wow_daily = _slice_daily_trend(
        all_daily, wow_start_d.isoformat(), wow_end_d.isoformat()
    )
    wow_points = _aggregate_trend_points(wow_daily, granularity)
    wow_totals = _trend_totals(wow_points)
    compare_wow = {
        "sales_change_pct": _delta_pct(totals["sales"], wow_totals["sales"]),
        "profit_change_pct": _delta_pct(totals["profit"], wow_totals["profit"]),
        "orders_change_pct": _delta_pct(
            float(totals["orders"]), float(wow_totals["orders"])
        ),
        "profit_rate_change_pp": _delta_pp(
            totals.get("profit_rate"), wow_totals.get("profit_rate")
        ),
        "roi_change_pct": _delta_pct_optional(totals.get("roi"), wow_totals.get("roi")),
        "avg_order_sales_change_pct": _delta_pct(
            float(totals.get("avg_order_sales") or 0),
            float(wow_totals.get("avg_order_sales") or 0),
        ),
        "refund_change_pct": _delta_pct_abs_base(
            float(totals.get("refund") or 0),
            float(wow_totals.get("refund") or 0),
        ),
        "refund_rate_change_pp": _delta_pp(
            totals.get("refund_rate"), wow_totals.get("refund_rate")
        ),
        "ref_start": wow_start_d.isoformat(),
        "ref_end": wow_end_d.isoformat(),
    }

    payload = {
        "start": start,
        "end": end,
        "granularity": granularity,
        "mexico_today": mexico_today,
        "points": points,
        "totals": totals,
        "daily_avg": daily_avg,
        "daily_avg_basis": daily_avg_basis,
        "daily_avg_range": daily_avg_range,
        "compare": compare,
        "compare_wow": compare_wow,
    }
    cache.set(cache_key, payload, cache_ttl)
    return ok(payload)


@require_GET
@require_login
def home_operator_performance(request):
    """运营业绩完成度：按自然月汇总实际 vs 目标。"""
    mexico_today = _mexico_today_str()
    raw_period = (request.GET.get("period") or "").strip()
    raw_end = (request.GET.get("end") or request.GET.get("date") or "").strip()
    anchor = raw_end or mexico_today
    if anchor > mexico_today:
        anchor = mexico_today
    period = raw_period or anchor[:7]
    if len(period) != 7 or period[4] != "-":
        period = anchor[:7]

    month_start, month_end = _month_bounds(period)
    range_end = month_end if month_end <= mexico_today else mexico_today
    if range_end < month_start:
        range_end = month_start

    shop_ids = overview_visible_shop_ids(request.user)
    shops_qs = Shop.objects.filter(enabled=True)
    if shop_ids is not None:
        shops_qs = shops_qs.filter(shop_id__in=shop_ids)
    visible_ids = [s.shop_id for s in shops_qs]

    actual_map = _operator_actual_for_range(visible_ids, month_start, range_end)
    targets = {
        int(t.user_id): t
        for t in OperatorPerformanceTarget.objects.filter(period_month=period)
    }

    mine_only = str(request.GET.get("mine") or "").strip().lower() in (
        "1",
        "true",
        "yes",
    )
    scoped_ids = None if mine_only else team_member_user_ids(request.user)

    if mine_only:
        self_id = int(getattr(request.user, "id", 0) or 0)
        all_uids = {self_id} if self_id else set()
    elif scoped_ids is not None:
        all_uids = (
            {uid for uid in set(actual_map.keys()) | set(targets.keys()) if uid in scoped_ids}
            | scoped_ids
        )
    else:
        all_uids = set(actual_map.keys()) | set(targets.keys())
    items = []
    for uid in all_uids:
        actual = actual_map.get(uid) or {}
        tgt = targets.get(uid)
        target_sales = float(tgt.target_sales) if tgt else 0.0
        target_profit = float(tgt.target_profit) if tgt else 0.0
        target_orders = int(tgt.target_orders) if tgt else 0
        act_sales = float(actual.get("sales") or 0)
        act_profit = float(actual.get("profit") or 0)
        act_orders = int(actual.get("orders") or 0)

        def _pct(actual_val: float, target_val: float) -> float | None:
            if target_val <= 0:
                return None
            return round(actual_val / target_val * 100, 1)

        user_obj = User.objects.filter(pk=uid).select_related("operator_profile").first()
        if user_obj:
            profile = getattr(user_obj, "operator_profile", None)
            display_name = (profile.display_name if profile else "") or user_obj.username
            username = user_obj.username
        else:
            display_name = actual.get("display_name") or str(uid)
            username = actual.get("username") or str(uid)

        items.append(
            {
                "user_id": uid,
                "display_name": display_name or username,
                "username": username,
                "shop_count": int(actual.get("shop_count") or 0),
                "actual_sales": act_sales,
                "actual_profit": act_profit,
                "actual_orders": act_orders,
                "target_sales": target_sales,
                "target_profit": target_profit,
                "target_orders": target_orders,
                "sales_progress_pct": _pct(act_sales, target_sales),
                "profit_progress_pct": _pct(act_profit, target_profit),
                "orders_progress_pct": _pct(float(act_orders), float(target_orders)),
            }
        )

    items.sort(key=lambda x: (-(x["actual_sales"] or 0), x["display_name"] or ""))

    payload = {
        "period": period,
        "range_start": month_start,
        "range_end": range_end,
        "mexico_today": mexico_today,
        "items": items,
    }
    if is_team_admin(request.user):
        team = user_team(request.user)
        payload["team"] = team
        payload["team_label"] = team_label(team) if team else ""
    return ok(payload)


def _operator_performance_config_items(
    period: str,
    member_ids: set[int] | None,
    *,
    include_admin_user_id: int | None = None,
) -> list[dict]:
    targets = {
        int(t.user_id): t
        for t in OperatorPerformanceTarget.objects.filter(period_month=period)
    }
    ops: list[dict] = []
    seen: set[int] = set()

    if member_ids is None:
        for asg in ShopAssignment.objects.select_related(
            "user", "user__operator_profile"
        ).order_by("user_id"):
            uid = int(asg.user_id)
            if uid in seen:
                continue
            seen.add(uid)
            profile = getattr(asg.user, "operator_profile", None)
            tgt = targets.get(uid)
            ops.append(
                {
                    "user_id": uid,
                    "username": asg.user.username,
                    "display_name": (profile.display_name if profile else "")
                    or asg.user.username,
                    "team": (profile.team if profile else "") or "",
                    "team_label": profile.team_label() if profile else "",
                    "target_sales": float(tgt.target_sales) if tgt else 0,
                    "target_profit": float(tgt.target_profit) if tgt else 0,
                    "target_orders": int(tgt.target_orders) if tgt else 0,
                    "note": tgt.note if tgt else "",
                }
            )
    else:
        profiles = (
            OperatorProfile.objects.filter(
                user_id__in=member_ids,
                role=OperatorProfile.ROLE_OPERATOR,
                status=OperatorProfile.ST_APPROVED,
            )
            .select_related("user")
            .order_by("user_id")
        )
        for profile in profiles:
            uid = int(profile.user_id)
            if uid in seen:
                continue
            seen.add(uid)
            user_obj = profile.user
            tgt = targets.get(uid)
            ops.append(
                {
                    "user_id": uid,
                    "username": user_obj.username,
                    "display_name": profile.display_name or user_obj.username,
                    "team": profile.team or "",
                    "team_label": profile.team_label(),
                    "target_sales": float(tgt.target_sales) if tgt else 0,
                    "target_profit": float(tgt.target_profit) if tgt else 0,
                    "target_orders": int(tgt.target_orders) if tgt else 0,
                    "note": tgt.note if tgt else "",
                }
            )

        admin_uid = int(include_admin_user_id or 0)
        if admin_uid and admin_uid in member_ids and admin_uid not in seen:
            seen.add(admin_uid)
            user_obj = User.objects.filter(pk=admin_uid).select_related(
                "operator_profile"
            ).first()
            if user_obj:
                profile = getattr(user_obj, "operator_profile", None)
                tgt = targets.get(admin_uid)
                ops.append(
                    {
                        "user_id": admin_uid,
                        "username": user_obj.username,
                        "display_name": (profile.display_name if profile else "")
                        or user_obj.username,
                        "team": (profile.team if profile else "") or "",
                        "team_label": profile.team_label() if profile else "",
                        "target_sales": float(tgt.target_sales) if tgt else 0,
                        "target_profit": float(tgt.target_profit) if tgt else 0,
                        "target_orders": int(tgt.target_orders) if tgt else 0,
                        "note": tgt.note if tgt else "",
                    }
                )

    ops.sort(key=lambda x: (x["display_name"] or x["username"]).lower())
    return ops


@csrf_exempt
@require_http_methods(["GET", "POST"])
@require_operator_performance_config_admin
def operator_performance_config(request):
    """运营业绩目标配置（超管 / 财务 / 团队管理员）。"""
    mexico_today = _mexico_today_str()
    member_ids = team_member_user_ids(request.user)
    if request.method == "GET":
        period = (request.GET.get("period") or mexico_today[:7]).strip()
        if len(period) != 7:
            period = mexico_today[:7]
        admin_uid = (
            int(request.user.id)
            if member_ids is not None and is_team_admin(request.user)
            else None
        )
        ops = _operator_performance_config_items(
            period, member_ids, include_admin_user_id=admin_uid
        )
        payload: dict = {"period": period, "items": ops}
        if member_ids is not None:
            team = user_team(request.user)
            payload["team"] = team
            payload["team_label"] = team_label(team) if team else ""
            payload["scoped"] = True
        return ok(payload)

    try:
        body = json.loads(request.body.decode() or "{}")
    except json.JSONDecodeError:
        return fail("invalid json", status=400)

    period = str(body.get("period") or mexico_today[:7]).strip()
    if len(period) != 7 or period[4] != "-":
        return fail("period must be YYYY-MM", status=400)
    rows = body.get("items") or []
    if not isinstance(rows, list):
        return fail("items must be a list", status=400)

    who = serialize_user(request.user).get("display_name") or request.user.username
    saved = 0
    for row in rows:
        try:
            uid = int(row.get("user_id"))
        except (TypeError, ValueError):
            continue
        target_sales = float(row.get("target_sales") or 0)
        target_profit = float(row.get("target_profit") or 0)
        try:
            target_orders = int(row.get("target_orders") or 0)
        except (TypeError, ValueError):
            target_orders = 0
        note = str(row.get("note") or "")[:255]
        if member_ids is not None and uid not in member_ids:
            return fail(f"无权配置用户 {uid} 的业绩目标", status=403)
        if target_sales <= 0 and target_profit <= 0 and target_orders <= 0:
            OperatorPerformanceTarget.objects.filter(
                user_id=uid, period_month=period
            ).delete()
            continue
        OperatorPerformanceTarget.objects.update_or_create(
            user_id=uid,
            period_month=period,
            defaults={
                "target_sales": target_sales,
                "target_profit": target_profit,
                "target_orders": target_orders,
                "note": note,
                "updated_by": who,
                "updated_at": timezone.now(),
            },
        )
        saved += 1

    return ok({"period": period, "saved": saved})


@require_GET
@require_login
def home_product_dimension_stats(request):
    """首页：SKU / SPU / 项目组维度经营表（支持日期区间与分页）。"""
    start, end, mexico_today = _parse_home_date_range(request)
    dimension = (request.GET.get("dimension") or "sku").strip().lower()
    if dimension not in {"sku", "spu", "project_group"}:
        dimension = "sku"
    try:
        page = max(int(request.GET.get("page") or 1), 1)
    except ValueError:
        return fail("page must be an integer", status=400)
    try:
        page_size = min(max(int(request.GET.get("page_size") or 50), 1), 200)
    except ValueError:
        return fail("page_size must be an integer", status=400)

    shop_ids = overview_visible_shop_ids(request.user)
    shops_qs = Shop.objects.filter(enabled=True)
    if shop_ids is not None:
        shops_qs = shops_qs.filter(shop_id__in=shop_ids)
    visible_ids = list(shops_qs.values_list("shop_id", flat=True))

    payload = _build_product_dimension_stats(
        visible_ids,
        start,
        end,
        dimension=dimension,
        page=page,
        page_size=page_size,
    )
    return ok(
        {
            "start": start,
            "end": end,
            "mexico_today": mexico_today,
            **payload,
        }
    )


def _build_product_structure_charts(
    visible_ids: list[str] | None,
    start: str,
    end: str,
    *,
    dimension: str = "project_group",
    top_n: int = 10,
) -> dict:
    """首页紧凑卡：维度 Top + 库龄分档（件数/货值）。"""
    from oversell_app.models import PurchaseHeadwayCost, SkuMetrics, StockSnapshot
    from oversell.stock_age import (
        accumulate_age_chart_buckets,
        age_chart_bucket_label,
        age_from_listed_at,
        age_value_at_most_days,
        coarse_bucket_lines,
        empty_age_chart_bucket_values,
        empty_age_chart_buckets,
        normalize_age_batch_lines,
    )

    dimension = str(dimension or "project_group").strip().lower()
    if dimension not in {"sku", "spu", "project_group"}:
        dimension = "project_group"
    top_n = max(5, min(int(top_n or 10), 20))

    dim_payload = _build_product_dimension_stats(
        visible_ids,
        start,
        end,
        dimension=dimension,
        page=1,
        page_size=top_n,
    )
    top_items = list(dim_payload.get("items") or [])

    catalog = {
        str(r["local_sku"]): r
        for r in PurchaseHeadwayCost.objects.values(
            "local_sku",
            "spu",
            "spu_name",
            "project_group",
            "purchase_price",
            "headway_price",
            "total_cost",
            "listed_at",
            "weight_kg",
        )
    }
    metrics_by_sku = {
        str(r["local_sku"]): r
        for r in SkuMetrics.objects.values("local_sku", "v", "days_left", "avail")
    }
    snaps = list(
        StockSnapshot.objects.filter(avail__gt=0).only(
            "local_sku",
            "avail",
            "stock_age_days",
            "age_qty_0_30",
            "age_qty_31_60",
            "age_qty_61_90",
            "age_qty_90_plus",
            "age_batch_lines",
            "age_source",
        )
    )

    bucket_qty = empty_age_chart_buckets()
    bucket_value = empty_age_chart_bucket_values()
    age_weight_sum = 0.0
    age_qty_sum = 0
    aged_90_sku = 0
    aged_90_value = 0.0
    total_avail = 0
    total_value = 0.0

    sku_age: dict[str, dict] = {}
    for snap in snaps:
        sku = str(snap.local_sku)
        avail = int(snap.avail or 0)
        if avail <= 0:
            continue
        info = catalog.get(sku, {})
        unit_cost = float(info.get("total_cost") or 0) or (
            float(info.get("purchase_price") or 0) + float(info.get("headway_price") or 0)
        )
        stock_value = avail * unit_cost
        total_avail += avail
        total_value += stock_value

        age_days = snap.stock_age_days
        b0 = int(snap.age_qty_0_30 or 0)
        b1 = int(snap.age_qty_31_60 or 0)
        b2 = int(snap.age_qty_61_90 or 0)
        b3 = int(snap.age_qty_90_plus or 0)
        if age_days is None or (b0 + b1 + b2 + b3) <= 0:
            approx = age_from_listed_at(info.get("listed_at"), avail)
            if approx:
                age_days = approx["stock_age_days"]
                b0 = int(approx["age_qty_0_30"])
                b1 = int(approx["age_qty_31_60"])
                b2 = int(approx["age_qty_61_90"])
                b3 = int(approx["age_qty_90_plus"])
        if age_days is None:
            continue

        batch_lines = normalize_age_batch_lines(getattr(snap, "age_batch_lines", None))
        if not batch_lines and (b0 + b1 + b2 + b3) > 0:
            batch_lines = normalize_age_batch_lines(
                coarse_bucket_lines(b0, b1, b2, b3, age_days_fallback=float(age_days))
            )
        elif not batch_lines:
            batch_lines = normalize_age_batch_lines(
                [{"days": float(age_days), "qty": avail}]
            )

        sku_age[sku] = {
            "stock_age_days": float(age_days),
            "avail": avail,
            "stock_value": stock_value,
            "project_group": str(info.get("project_group") or "").strip() or "(未配置项目组)",
            "spu": str(info.get("spu") or "").strip() or "(未配置 SPU)",
        }
        w_sum, q_sum, a90_val, a90_qty = accumulate_age_chart_buckets(
            bucket_qty, bucket_value, batch_lines, unit_cost
        )
        age_weight_sum += w_sum
        age_qty_sum += q_sum
        if a90_qty > 0:
            aged_90_sku += 1
            aged_90_value += a90_val

    def dim_key_for_sku(sku: str) -> str:
        info = catalog.get(sku, {})
        if dimension == "sku":
            return sku
        if dimension == "spu":
            return str(info.get("spu") or "").strip() or "(未配置 SPU)"
        return str(info.get("project_group") or "").strip() or "(未配置项目组)"

    # 维度加权库龄（SPU/SKU 展示用）
    dim_age_acc: dict[str, list[float]] = {}
    # 项目组可卖周期：sum(avail) / sum(V)，避免库龄简单平均失真
    dim_sell_acc: dict[str, list[float]] = {}
    for sku, row in sku_age.items():
        key = dim_key_for_sku(sku)
        bucket = dim_age_acc.setdefault(key, [0.0, 0.0, 0.0, 0.0])  # age*qty, qty, value, avail
        bucket[0] += float(row["stock_age_days"]) * int(row["avail"])
        bucket[1] += int(row["avail"])
        bucket[2] += float(row["stock_value"])
        bucket[3] += int(row["avail"])
        if dimension == "project_group":
            avail_i = int(row["avail"])
            v = float((metrics_by_sku.get(sku) or {}).get("v") or 0)
            if avail_i > 0 and v > 0:
                sell = dim_sell_acc.setdefault(key, [0.0, 0.0])
                sell[0] += avail_i
                sell[1] += v

    enriched_top = []
    for item in top_items:
        if dimension == "sku":
            name = str(item.get("local_sku") or "") or "(未映射)"
        elif dimension == "spu":
            name = str(item.get("spu") or "").strip() or "(未配置 SPU)"
        else:
            name = str(item.get("project_group") or "").strip() or "(未配置项目组)"
        acc = dim_age_acc.get(name) or [0.0, 0.0, 0.0, 0.0]
        sell_acc = dim_sell_acc.get(name) or [0.0, 0.0]
        days_left = None
        if dimension == "project_group" and sell_acc[1] > 0:
            days_left = round(sell_acc[0] / sell_acc[1], 1)
        enriched_top.append(
            {
                "name": name,
                "sales": float(item.get("sales") or 0),
                "profit": float(item.get("profit") or 0),
                "orders": int(item.get("orders") or 0),
                "stock_age_days": round(acc[0] / acc[1], 1) if acc[1] > 0 else None,
                "days_left": days_left,
                "avail": int(acc[3]),
                "stock_value": round(acc[2], 2),
            }
        )

    avg_age = round(age_weight_sum / age_qty_sum, 1) if age_qty_sum > 0 else None
    fresh_60_value = age_value_at_most_days(bucket_value, max_days=60)
    fresh_60_pct = (
        round(fresh_60_value / total_value * 100, 1) if total_value > 0 else None
    )

    def bucket_list(mode: str) -> list[dict]:
        src = bucket_qty if mode == "qty" else bucket_value
        rows = []
        for key in bucket_qty:
            val = float(src[key])
            if val <= 0:
                continue
            rows.append({
                "name": age_chart_bucket_label(key),
                "value": round(val, 2 if mode == "value" else 0),
            })
        return rows

    return {
        "dimension": dimension,
        "kpis": {
            "avg_age_days": avg_age,
            "fresh_60_value_pct": fresh_60_pct,
            "fresh_60_value": round(fresh_60_value, 2),
            "aged_90_sku_count": aged_90_sku,
            "total_avail": total_avail,
            "total_value": round(total_value, 2),
        },
        "top": enriched_top,
        "age_buckets": {
            "qty": bucket_list("qty"),
            "value": bucket_list("value"),
        },
        "counts": dim_payload.get("counts") or {},
    }


@require_GET
@require_login
def home_product_structure_charts(request):
    """首页：产品结构 Top + 库龄分档图（放在业绩趋势/库存概览下方）。"""
    from django.core.cache import cache

    start, end, mexico_today = _parse_home_date_range(request)
    dimension = (request.GET.get("dimension") or "project_group").strip().lower()
    if dimension not in {"sku", "spu", "project_group"}:
        dimension = "project_group"
    try:
        top_n = int(request.GET.get("top_n") or 10)
    except ValueError:
        top_n = 10

    shop_ids = overview_visible_shop_ids(request.user)
    shops_qs = Shop.objects.filter(enabled=True)
    if shop_ids is not None:
        shops_qs = shops_qs.filter(shop_id__in=shop_ids)
    visible_ids = list(shops_qs.values_list("shop_id", flat=True))
    scope_tag = _visible_shops_cache_tag(visible_ids)
    cache_key = (
        f"home:product_structure:v2:{start}:{end}:{dimension}:{top_n}:{scope_tag}"
    )
    payload = cache.get(cache_key)
    if payload is None:
        payload = _build_product_structure_charts(
            visible_ids,
            start,
            end,
            dimension=dimension,
            top_n=top_n,
        )
        cache.set(cache_key, payload, 120)

    return ok(
        {
            "start": start,
            "end": end,
            "mexico_today": mexico_today,
            **payload,
        }
    )


_ORDER_GEO_EXCLUDED_STATUSES = frozenset(
    {
        "CANCELLED",
        "已取消",
        "UNPAID",
        "ON_HOLD",
        "待付款",
        "挂起",
    }
)


def _build_order_geo_distribution(
    shop_ids: list[str],
    start: str,
    end: str,
    *,
    metric: str = "orders",
) -> dict:
    """按墨西哥州聚合订单分布（OrderLine.recipient_state）。"""
    from collections import defaultdict

    from oversell.mx_state import normalize_mx_state, to_map_geo_name

    ids = [str(s) for s in shop_ids if s]
    metric = (metric or "orders").strip().lower()
    if metric not in {"orders", "sales"}:
        metric = "orders"

    order_state: dict[tuple[str, str], str] = {}
    order_city: dict[tuple[str, str], str] = {}
    total_orders = 0

    if ids:
        qs = (
            OrderLine.objects.filter(
                shop_id__in=ids,
                create_date__gte=start,
                create_date__lte=end,
            )
            .exclude(status__in=_ORDER_GEO_EXCLUDED_STATUSES)
            .values("shop_id", "order_id", "recipient_state", "recipient_city")
            .order_by("shop_id", "order_id")
        )
        seen: set[tuple[str, str]] = set()
        for row in qs.iterator(chunk_size=2000):
            key = (str(row["shop_id"]), str(row["order_id"]))
            if key in seen:
                continue
            seen.add(key)
            total_orders += 1
            raw_state = str(row.get("recipient_state") or "").strip()
            state = normalize_mx_state(raw_state) or normalize_mx_state(
                row.get("recipient_city")
            )
            if state:
                order_state[key] = state
            city = str(row.get("recipient_city") or "").strip()
            if city:
                order_city[key] = city

    sales_by_order: dict[tuple[str, str], float] = {}
    if ids and metric == "sales":
        for row in (
            ProfitOrder.objects.filter(
                shop_id__in=ids,
                create_date__gte=start,
                create_date__lte=end,
            )
            .filter(_profit_counted_q())
            .values("shop_id", "order_id", "sales")
        ):
            key = (str(row["shop_id"]), str(row["order_id"]))
            sales_by_order[key] = float(row.get("sales") or 0)

    by_state: dict[str, dict] = defaultdict(lambda: {"orders": 0, "sales": 0.0})
    mapped_orders = 0
    for key in order_state:
        state = order_state[key]
        mapped_orders += 1
        by_state[state]["orders"] += 1
        by_state[state]["sales"] += sales_by_order.get(key, 0.0)

    total_value = (
        float(mapped_orders)
        if metric == "orders"
        else round(sum(sales_by_order.get(k, 0) for k in order_state), 2)
    )

    regions: list[dict] = []
    for name, stats in by_state.items():
        orders = int(stats["orders"])
        sales = round(float(stats["sales"]), 2)
        value = orders if metric == "orders" else sales
        pct = round(value / total_value * 100, 1) if total_value > 0 else 0.0
        regions.append(
            {
                "name": name,
                "map_name": to_map_geo_name(name) or name,
                "orders": orders,
                "sales": sales,
                "value": value,
                "pct": pct,
            }
        )
    regions.sort(key=lambda x: (-float(x["value"]), x["name"]))

    map_data = [
        {"name": r["map_name"], "value": r["value"]}
        for r in regions
        if r.get("map_name") and r["value"] > 0
    ]
    coverage_pct = (
        round(mapped_orders / total_orders * 100, 1) if total_orders > 0 else None
    )

    return {
        "metric": metric,
        "total_orders": total_orders,
        "mapped_orders": mapped_orders,
        "geo_coverage_pct": coverage_pct,
        "total_value": total_value,
        "regions": regions,
        "map_data": map_data,
    }


_ORDER_PROFIT_SLICE_DEFS: tuple[tuple[str, str, str], ...] = (
    ("platform_commission", "平台佣金", "platform_commission"),
    ("influencer_commission", "达人佣金", "influencer_commission"),
    ("influencer_ad_commission", "达人广告佣金", "influencer_ad_commission"),
    ("last_mile", "尾程", "last_mile_combined"),
    ("iva_tax", "IVA", "iva_tax"),
    ("isr_tax", "ISR", "isr_tax"),
    ("ad_fee", "广告费", "ad_fee"),
    ("warehouse_op_fee", "操作费", "warehouse_op_fee"),
    ("refund", "退款", "refund"),
    ("warehouse_storage_fee", "仓储费", "warehouse_storage_fee"),
    ("purchase_cost_total", "采购费", "purchase_cost_total"),
    ("headway_cost_total", "头程", "headway_cost_total"),
)
# 费用列表始终展示（饼图仍仅含 amount>0）
_ORDER_PROFIT_ALWAYS_SHOW_SLICE_KEYS = frozenset(
    {"influencer_commission", "influencer_ad_commission"}
)


def _build_order_profit_breakdown(shop_ids: list[str], start: str, end: str) -> dict:
    """订单利润结构：与首页毛利口径一致，字段对齐毛利详情合计。"""
    ids = [str(s) for s in shop_ids if s]
    empty = {
        "income": 0.0,
        "expense": 0.0,
        "gross_profit": 0.0,
        "gross_margin_pct": None,
        "slices": [],
        "order_count": 0,
    }
    if not ids:
        return empty

    agg = ProfitOrder.objects.filter(
        shop_id__in=ids,
        create_date__gte=start,
        create_date__lte=end,
    ).aggregate(
        income=_sum_sales_excl_unpaid(),
        gross_profit=_sum_profit_excl_unpaid(),
        order_count=Count("id", filter=_profit_counted_q()),
        refund=_sum_field_excl_unpaid("refund"),
        platform_commission=_sum_field_excl_unpaid("platform_commission"),
        influencer_commission=_sum_field_excl_unpaid("influencer_commission"),
        influencer_ad_commission=_sum_field_excl_unpaid("influencer_ad_commission"),
        last_mile_fee=_sum_field_excl_unpaid("last_mile_fee"),
        last_mile_extra_fee=_sum_field_excl_unpaid("last_mile_extra_fee"),
        iva_tax=_sum_field_excl_unpaid("iva_tax"),
        isr_tax=_sum_field_excl_unpaid("isr_tax"),
        ad_fee=_sum_field_excl_unpaid("ad_fee"),
        warehouse_op_fee=_sum_field_excl_unpaid("warehouse_op_fee"),
        warehouse_storage_fee=_sum_field_excl_unpaid("warehouse_storage_fee"),
        purchase_cost_total=_sum_field_excl_unpaid("purchase_cost_total"),
        headway_cost_total=_sum_field_excl_unpaid("headway_cost_total"),
        platform_net_receipt=_sum_field_excl_unpaid("platform_net_receipt"),
    )

    income = round(float(agg.get("income") or 0), 2)
    gross_profit = round(float(agg.get("gross_profit") or 0), 2)
    last_mile_combined = round(
        float(agg.get("last_mile_fee") or 0) + float(agg.get("last_mile_extra_fee") or 0),
        2,
    )
    field_values = {
        **{
            k: round(float(agg.get(k) or 0), 2)
            for k in agg
            if k not in {"income", "gross_profit", "order_count"}
        },
        "last_mile_combined": last_mile_combined,
    }

    slices: list[dict] = []
    expense = 0.0
    for key, label, field_key in _ORDER_PROFIT_SLICE_DEFS:
        amount = round(abs(float(field_values.get(field_key) or 0)), 2)
        if amount <= 0 and key not in _ORDER_PROFIT_ALWAYS_SHOW_SLICE_KEYS:
            continue
        if amount > 0:
            expense += amount
        pct = round(amount / expense * 100, 2) if expense > 0 else 0.0  # will recalc below
        slices.append(
            {
                "key": key,
                "label": label,
                "amount": amount,
                "pct": 0.0,
            }
        )

    expense = round(sum(s["amount"] for s in slices if s["amount"] > 0), 2)
    for s in slices:
        s["pct"] = (
            round(s["amount"] / expense * 100, 2)
            if expense > 0 and s["amount"] > 0
            else 0.0
        )

    gross_margin_pct = _pct_ratio(gross_profit, income)

    return {
        "income": income,
        "expense": expense,
        "gross_profit": gross_profit,
        "gross_margin_pct": gross_margin_pct,
        "order_count": int(agg.get("order_count") or 0),
        "slices": slices,
        # 毛利详情另有「平台净入账」，非费用项，供前端提示
        "platform_net_receipt": round(float(agg.get("platform_net_receipt") or 0), 2),
    }


@require_GET
@require_login
def home_order_geo_distribution(request):
    """首页：订单地理分布（墨西哥州）。"""
    from django.core.cache import cache

    start, end, mexico_today = _parse_home_date_range(request)
    metric = (request.GET.get("metric") or "orders").strip().lower()

    shop_ids = overview_visible_shop_ids(request.user)
    shops_qs = Shop.objects.filter(enabled=True)
    if shop_ids is not None:
        shops_qs = shops_qs.filter(shop_id__in=shop_ids)
    visible_ids = list(shops_qs.values_list("shop_id", flat=True))
    scope_tag = _visible_shops_cache_tag(visible_ids)
    cache_key = f"home:order_geo:v3:{start}:{end}:{metric}:{scope_tag}"
    payload = cache.get(cache_key)
    if payload is None:
        payload = _build_order_geo_distribution(
            visible_ids, start, end, metric=metric
        )
        cache.set(cache_key, payload, 120)

    return ok(
        {
            "start": start,
            "end": end,
            "mexico_today": mexico_today,
            **payload,
        }
    )


@require_GET
@require_login
def home_order_profit_breakdown(request):
    """首页：订单利润结构（费用饼图 + 收入/支出/毛利/毛利率）。"""
    from django.core.cache import cache

    start, end, mexico_today = _parse_home_date_range(request)

    shop_ids = overview_visible_shop_ids(request.user)
    shops_qs = Shop.objects.filter(enabled=True)
    if shop_ids is not None:
        shops_qs = shops_qs.filter(shop_id__in=shop_ids)
    visible_ids = list(shops_qs.values_list("shop_id", flat=True))
    scope_tag = _visible_shops_cache_tag(visible_ids)
    cache_key = f"home:order_profit:v3:{start}:{end}:{scope_tag}"
    payload = cache.get(cache_key)
    if payload is None:
        payload = _build_order_profit_breakdown(visible_ids, start, end)
        cache.set(cache_key, payload, 120)

    return ok(
        {
            "start": start,
            "end": end,
            "mexico_today": mexico_today,
            **payload,
        }
    )


def _build_stock_age_detail(
    *,
    bucket: str = "",
    q: str = "",
    page: int = 1,
    page_size: int = 50,
) -> dict:
    """全 SKU 库龄批次明细（与首页库龄结构图同一分档规则）。"""
    from oversell_app.models import PurchaseHeadwayCost, StockSnapshot
    from oversell.stock_age import (
        age_chart_bucket_key,
        age_chart_bucket_label,
        age_chart_bucket_options,
        age_from_listed_at,
        coarse_bucket_lines,
        normalize_age_batch_lines,
        valid_age_chart_bucket_key,
    )

    bucket_key = str(bucket or "").strip()
    if bucket_key and not valid_age_chart_bucket_key(bucket_key):
        bucket_key = ""
    needle = str(q or "").strip().lower()
    page = max(1, int(page or 1))
    page_size = max(10, min(int(page_size or 50), 200))

    catalog = {
        str(r["local_sku"]): r
        for r in PurchaseHeadwayCost.objects.values(
            "local_sku",
            "spu",
            "spu_name",
            "project_group",
            "listed_at",
        )
    }
    snaps = list(
        StockSnapshot.objects.filter(avail__gt=0).only(
            "local_sku",
            "avail",
            "stock_age_days",
            "age_qty_0_30",
            "age_qty_31_60",
            "age_qty_61_90",
            "age_qty_90_plus",
            "age_batch_lines",
            "age_source",
        )
    )

    rows: list[dict] = []
    total_batches = 0
    filtered_batch_qty = 0

    for snap in snaps:
        sku = str(snap.local_sku or "").strip()
        if not sku:
            continue
        if needle and needle not in sku.lower():
            info = catalog.get(sku, {})
            spu = str(info.get("spu") or "").strip().lower()
            pg = str(info.get("project_group") or "").strip().lower()
            if needle not in spu and needle not in pg:
                continue

        avail = int(snap.avail or 0)
        if avail <= 0:
            continue

        age_days = snap.stock_age_days
        b0 = int(snap.age_qty_0_30 or 0)
        b1 = int(snap.age_qty_31_60 or 0)
        b2 = int(snap.age_qty_61_90 or 0)
        b3 = int(snap.age_qty_90_plus or 0)
        info = catalog.get(sku, {})
        if age_days is None or (b0 + b1 + b2 + b3) <= 0:
            approx = age_from_listed_at(info.get("listed_at"), avail)
            if approx:
                age_days = approx["stock_age_days"]
                b0 = int(approx["age_qty_0_30"])
                b1 = int(approx["age_qty_31_60"])
                b2 = int(approx["age_qty_61_90"])
                b3 = int(approx["age_qty_90_plus"])
        if age_days is None:
            continue

        batch_lines = normalize_age_batch_lines(getattr(snap, "age_batch_lines", None))
        if not batch_lines and (b0 + b1 + b2 + b3) > 0:
            batch_lines = normalize_age_batch_lines(
                coarse_bucket_lines(b0, b1, b2, b3, age_days_fallback=float(age_days))
            )
        elif not batch_lines:
            batch_lines = normalize_age_batch_lines(
                [{"days": float(age_days), "qty": avail}]
            )

        batches: list[dict] = []
        for raw in batch_lines:
            days = float(raw["days"])
            qty = int(raw["qty"])
            bkey = age_chart_bucket_key(days)
            if bucket_key and bkey != bucket_key:
                continue
            batches.append(
                {
                    "days": round(days, 1),
                    "qty": qty,
                    "bucket_key": bkey,
                    "bucket_label": age_chart_bucket_label(bkey),
                }
            )

        if not batches:
            continue

        batch_qty = sum(int(b["qty"]) for b in batches)
        filtered_batch_qty += batch_qty
        total_batches += len(batches)
        rows.append(
            {
                "local_sku": sku,
                "spu": str(info.get("spu") or "").strip() or "(未配置 SPU)",
                "spu_name": str(info.get("spu_name") or "").strip(),
                "project_group": str(info.get("project_group") or "").strip()
                or "(未配置项目组)",
                "stock_age_days": round(float(age_days), 1),
                "avail": avail,
                "batch_qty": batch_qty,
                "batches": batches,
                "age_source": str(getattr(snap, "age_source", "") or "").strip() or None,
            }
        )

    rows.sort(
        key=lambda r: (
            -float(r["stock_age_days"] or 0),
            str(r["local_sku"]),
        )
    )
    total = len(rows)
    start_i = (page - 1) * page_size
    end_i = start_i + page_size
    page_items = rows[start_i:end_i]

    return {
        "items": page_items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "bucket": bucket_key or None,
        "q": needle or None,
        "bucket_options": age_chart_bucket_options(),
        "summary": {
            "sku_count": total,
            "batch_count": total_batches,
            "batch_qty": filtered_batch_qty,
        },
    }


@require_GET
@require_login
def home_stock_age_detail(request):
    """首页库龄结构明细：SKU 各批次库龄与件数，可按图表分档筛选。"""
    try:
        page = int(request.GET.get("page") or 1)
    except ValueError:
        page = 1
    try:
        page_size = int(request.GET.get("page_size") or 50)
    except ValueError:
        page_size = 50
    bucket = (request.GET.get("bucket") or "").strip()
    q = (request.GET.get("q") or "").strip()
    payload = _build_stock_age_detail(
        bucket=bucket,
        q=q,
        page=page,
        page_size=page_size,
    )
    return ok(payload)


@require_GET
@require_login
def home_profit_detail(request):
    """首页毛利明细：订单口径与首页 KPI 一致（OrderLine 去重，排除取消）。

    销售/毛利仍取 ProfitOrder（已核算）；出库未匹配但有 tracking 的单计入展示。
    订单维度可按 profit_skip 筛选（含「出库未匹配」）。
    """
    today = _mexico_today_str()
    start = (request.GET.get("start") or request.GET.get("start_date") or "").strip()
    end = (request.GET.get("end") or request.GET.get("end_date") or "").strip()
    day = (request.GET.get("date") or "").strip()
    if day and not start and not end:
        start = end = day
    if not start:
        start = today
    if not end:
        end = today
    if start > today:
        start = today
    if end > today:
        end = today
    if start > end:
        start, end = end, start

    shop_id = (request.GET.get("shop_id") or "").strip()
    seller_sku = (request.GET.get("seller_sku") or "").strip()
    local_sku = (request.GET.get("local_sku") or "").strip()
    profit_skip = (request.GET.get("profit_skip") or "").strip()
    if profit_skip == "ready":
        profit_skip_filter = "ready"
    elif profit_skip in PROFIT_SKIP_LABELS:
        profit_skip_filter = profit_skip
    else:
        profit_skip_filter = ""
    group_by = (request.GET.get("group_by") or "order").strip().lower()
    if group_by not in {"order", "shop"}:
        group_by = "order"
    sort_raw = (request.GET.get("sort") or "").strip()
    sort_key, sort_desc = _profit_detail_sort_spec(group_by, sort_raw)

    try:
        page = max(int(request.GET.get("page") or 1), 1)
    except ValueError:
        return fail("page must be an integer", status=400)
    try:
        page_size = min(max(int(request.GET.get("page_size") or 50), 1), 200)
    except ValueError:
        return fail("page_size must be an integer", status=400)

    active_only = _profit_detail_active_only(request)
    visible = overview_visible_shop_ids(request.user)

    ol = OrderLine.objects.filter(
        create_date__gte=start, create_date__lte=end
    )
    if active_only:
        ol = ol.exclude(status__in=INACTIVE_ORDER_STATUSES)
    if visible is not None:
        ol = ol.filter(shop_id__in=visible)
    if shop_id:
        if visible is not None and shop_id not in set(visible):
            return fail("shop not visible", status=403)
        ol = ol.filter(shop_id=shop_id)
    if seller_sku:
        ol = ol.filter(seller_sku__icontains=seller_sku)
    if local_sku:
        ol = ol.filter(local_sku__icontains=local_sku)

    # 与首页 KPI 同口径的订单集合（含代表日期供排序）
    from django.db.models import Min

    order_keys = list(
        ol.values("shop_id", "order_id").annotate(create_date=Min("create_date"))
    )
    order_total = len(order_keys)

    # 已核算毛利：同一可见范围 + 日期；SKU 筛选时限制在上述订单内
    pq = ProfitOrder.objects.filter(create_date__gte=start, create_date__lte=end)
    if visible is not None:
        pq = pq.filter(shop_id__in=visible)
    if shop_id:
        pq = pq.filter(shop_id=shop_id)
    if seller_sku or local_sku:
        key_set = {(str(k["shop_id"]), str(k["order_id"])) for k in order_keys}
        # 无匹配订单则毛利为空
        if not key_set:
            pq = pq.none()
        else:
            # 按店拆分 IN，避免超长 OR
            by_shop: dict[str, list[str]] = {}
            for sid, oid in key_set:
                by_shop.setdefault(sid, []).append(oid)
            q_or = Q()
            for sid, oids in by_shop.items():
                q_or |= Q(shop_id=sid, order_id__in=oids)
            pq = pq.filter(q_or)

    money = pq.aggregate(
        sales=_sum_sales_excl_unpaid(),
        profit=_sum_profit_excl_unpaid(),
        profit_orders=Count("id"),
    )
    summary = {
        "orders": order_total,
        "profit_orders": int(money["profit_orders"] or 0),
        "sales": round(float(money["sales"] or 0), 2),
        "profit": round(float(money["profit"] or 0), 2),
    }

    if group_by == "shop":
        ol_by_shop = {
            str(r["shop_id"]): int(r["orders"] or 0)
            for r in ol.values("shop_id").annotate(
                orders=Count("order_id", distinct=True)
            )
        }
        profit_by_shop = {
            str(r["shop_id"]): r
            for r in pq.values("shop_id").annotate(
                sales=_sum_sales_excl_unpaid(),
                profit=_sum_profit_excl_unpaid(),
                profit_orders=Count("id"),
            )
        }
        shop_ids_sorted = sorted(
            set(ol_by_shop) | set(profit_by_shop),
            key=lambda sid: (
                -float((profit_by_shop.get(sid) or {}).get("sales") or 0),
                sid,
            ),
        )
        # 大小写不同的 shop_id 合并为一条（以订单侧优先，否则毛利侧）
        canon_map: dict[str, str] = {}
        for sid in shop_ids_sorted:
            k = sid.casefold()
            if k not in canon_map:
                canon_map[k] = sid
            else:
                # 已有 canonical：把订单/毛利数合并进 canonical
                keep = canon_map[k]
                if sid != keep:
                    ol_by_shop[keep] = int(ol_by_shop.get(keep) or 0) + int(
                        ol_by_shop.pop(sid, 0) or 0
                    )
                    a = profit_by_shop.get(keep) or {}
                    b = profit_by_shop.pop(sid, None) or {}
                    if b:
                        profit_by_shop[keep] = {
                            "shop_id": keep,
                            "sales": float(a.get("sales") or 0)
                            + float(b.get("sales") or 0),
                            "profit": float(a.get("profit") or 0)
                            + float(b.get("profit") or 0),
                            "profit_orders": int(a.get("profit_orders") or 0)
                            + int(b.get("profit_orders") or 0),
                        }
        def _shop_sort_tuple(sid: str) -> tuple:
            val = _shop_detail_sort_value(
                sid,
                sort_key=sort_key,
                ol_by_shop=ol_by_shop,
                profit_by_shop=profit_by_shop,
            )
            if isinstance(val, str):
                return (val,)
            num = float(val) if not isinstance(val, int) else val
            return (num, str(sid).lower())

        shop_ids_sorted = sorted(
            canon_map.values(),
            key=_shop_sort_tuple,
            reverse=sort_desc,
        )
        total = len(shop_ids_sorted)
        total_pages = max(1, (total + page_size - 1) // page_size) if total else 1
        if page > total_pages:
            page = total_pages
        offset = (page - 1) * page_size
        page_sids = shop_ids_sorted[offset : offset + page_size]
        names = {
            s.shop_id: (s.name or s.shop_id)
            for s in Shop.objects.filter(shop_id__in=page_sids)
        }
        items = []
        for sid in page_sids:
            pr = profit_by_shop.get(sid) or {}
            items.append(
                {
                    "shop_id": sid,
                    "shop_name": names.get(sid, sid),
                    "orders": int(ol_by_shop.get(sid) or 0),
                    "profit_orders": int(pr.get("profit_orders") or 0),
                    "sales": round(float(pr.get("sales") or 0), 2),
                    "gross_profit": round(float(pr.get("profit") or 0), 2),
                }
            )
    else:
        all_shop_ids = {str(k["shop_id"]) for k in order_keys}
        all_order_ids = {str(k["order_id"]) for k in order_keys}
        profit_map = {
            (str(p.shop_id), str(p.order_id)): p
            for p in ProfitOrder.objects.filter(
                shop_id__in=all_shop_ids,
                order_id__in=all_order_ids,
                create_date__gte=start,
                create_date__lte=end,
            )
        }

        if profit_skip_filter and group_by == "order":
            from oversell.sku_alias import is_valid_persisted_local_sku

            all_lines = list(
                OrderLine.objects.filter(
                    shop_id__in=all_shop_ids,
                    order_id__in=all_order_ids,
                    create_date__gte=start,
                    create_date__lte=end,
                )
                .order_by("shop_id", "order_id", "line_key")
            )
            line_by_order: dict[tuple[str, str], OrderLine] = {}
            for ln in all_lines:
                key = (str(ln.shop_id), str(ln.order_id))
                if key not in line_by_order:
                    line_by_order[key] = ln
            filtered_keys: list[dict] = []
            for k in order_keys:
                sid = str(k["shop_id"])
                oid = str(k["order_id"])
                ln = line_by_order.get((sid, oid))
                line_mapped = bool(
                    ln and is_valid_persisted_local_sku(str(ln.local_sku or ""))
                )
                po = profit_map.get((sid, oid))
                ready, reason = _profit_ready_meta(po, line_mapped=line_mapped)
                if profit_skip_filter == "ready":
                    if ready:
                        filtered_keys.append(k)
                elif reason == profit_skip_filter:
                    filtered_keys.append(k)
            order_keys = filtered_keys
            order_total = len(order_keys)

        def _order_sort_tuple(row: dict) -> tuple:
            sid = str(row.get("shop_id") or "")
            oid = str(row.get("order_id") or "")
            po = profit_map.get((sid, oid))
            cd = str(row.get("create_date") or "")
            if po is not None:
                sales_v, profit_v = _money_for_display(
                    po.status,
                    float(po.sales or 0),
                    float(po.gross_profit or 0),
                    langex_pack_state=getattr(po, "langex_pack_state", "") or "",
                    calc_version=str(getattr(po, "calc_version", "") or ""),
                    tracking_id=getattr(po, "tracking_id", "") or "",
                )
            else:
                sales_v, profit_v = 0.0, 0.0
            if sort_key == "sales":
                return (sales_v, cd, oid, sid)
            if sort_key == "gross_profit":
                return (profit_v, cd, oid, sid)
            if sort_key == "create_date":
                return (cd, oid, sid)
            if sort_key == "shop_id":
                return (sid.lower(), oid, cd)
            return (oid, sid, cd)

        order_keys.sort(key=_order_sort_tuple, reverse=sort_desc)
        total = order_total
        total_pages = max(1, (total + page_size - 1) // page_size) if total else 1
        if page > total_pages:
            page = total_pages
        offset = (page - 1) * page_size
        page_keys = order_keys[offset : offset + page_size]

        items = []
        if page_keys:
            page_shop_ids = {str(k["shop_id"]) for k in page_keys}
            page_order_ids = {str(k["order_id"]) for k in page_keys}
            # 代表行：每单取一条 OrderLine（按 line_key）
            lines = list(
                OrderLine.objects.filter(
                    shop_id__in=page_shop_ids,
                    order_id__in=page_order_ids,
                    create_date__gte=start,
                    create_date__lte=end,
                )
                .order_by("shop_id", "order_id", "line_key")
            )
            line_by_key: dict[tuple[str, str], OrderLine] = {}
            for ln in lines:
                key = (str(ln.shop_id), str(ln.order_id))
                if key not in line_by_key:
                    line_by_key[key] = ln

            profits = {
                key: profit_map[key]
                for key in profit_map
                if key[0] in page_shop_ids and key[1] in page_order_ids
            }
            from oversell.sku_alias import is_valid_persisted_local_sku

            names = {
                s.shop_id: (s.name or s.shop_id)
                for s in Shop.objects.filter(shop_id__in=page_shop_ids)
            }
            for k in page_keys:
                sid = str(k["shop_id"])
                oid = str(k["order_id"])
                ln = line_by_key.get((sid, oid))
                line_mapped = bool(
                    ln and is_valid_persisted_local_sku(str(ln.local_sku or ""))
                )
                po = profits.get((sid, oid))
                if po is not None:
                    tracking = po.tracking_id or (ln.tracking_id if ln else "")
                    sales_v, profit_v = _money_for_display(
                        po.status,
                        float(po.sales or 0),
                        float(po.gross_profit or 0),
                        langex_pack_state=getattr(po, "langex_pack_state", "") or "",
                        calc_version=getattr(po, "calc_version", "") or "",
                        order_line_mapped=line_mapped,
                        tracking_id=tracking,
                    )
                    seller = po.seller_sku or (ln.seller_sku if ln else "")
                    local = po.local_sku or (ln.local_sku if ln else "") or ""
                    status = po.status or (ln.status if ln else "")
                    create_date = po.create_date or (ln.create_date if ln else "")
                    profit_ready, profit_skip_reason = _profit_ready_meta(
                        po, line_mapped=line_mapped
                    )
                else:
                    sales_v, profit_v = 0.0, 0.0
                    seller = ln.seller_sku if ln else ""
                    local = (ln.local_sku if ln else "") or ""
                    status = ln.status if ln else ""
                    create_date = ln.create_date if ln else ""
                    tracking = ln.tracking_id if ln else ""
                    profit_ready, profit_skip_reason = _profit_ready_meta(
                        None, line_mapped=line_mapped
                    )
                items.append(
                    {
                        "shop_id": sid,
                        "shop_name": names.get(sid, sid),
                        "order_id": oid,
                        "seller_sku": seller,
                        "local_sku": local,
                        "status": status,
                        "create_date": create_date,
                        "sales": round(sales_v, 2),
                        "gross_profit": round(profit_v, 2),
                        "tracking_id": tracking or "",
                        "profit_ready": profit_ready,
                        "profit_skip_reason": profit_skip_reason,
                        "is_inactive": _is_inactive_order_status(status),
                    }
                )

    return ok(
        {
            "mexico_today": today,
            "start_date": start,
            "end_date": end,
            "date": start if start == end else f"{start}~{end}",
            "group_by": group_by,
            "sort": f"{'-' if sort_desc else ''}{sort_key}",
            "shop_id": shop_id,
            "seller_sku": seller_sku,
            "local_sku": local_sku,
            "profit_skip": profit_skip_filter,
            "include_inactive": not active_only,
            "page": page,
            "page_size": page_size,
            "total": total,
            "total_pages": total_pages,
            "summary": summary,
            "items": items,
        }
    )


def _parse_mexico_local_hour(ts: str) -> int | None:
    """从 paid_at / create_time 解析墨西哥本地小时 0–23。"""
    raw = (ts or "").strip()
    if not raw:
        return None
    if " " in raw:
        time_part = raw.split(" ", 1)[1]
    elif "T" in raw:
        time_part = raw.split("T", 1)[1].replace("Z", "")
    else:
        return None
    try:
        hour = int(time_part.split(":")[0])
        if 0 <= hour <= 23:
            return hour
    except (TypeError, ValueError, IndexError):
        pass
    return None


def _build_hourly_order_distribution(shop_ids: list[str], day: str) -> dict:
    """业务日 24 小时订单分布（墨西哥本地时区，按 order_id 去重）。"""
    cancelled = ("CANCELLED", "已取消")
    ids = [str(s) for s in shop_ids if s]
    counts = [0] * 24
    empty = {
        "timezone": "America/Mexico_City",
        "timezone_label": "墨西哥城 (MX)",
        "total_orders": 0,
        "tracked_orders": 0,
        "untracked_orders": 0,
        "hours": [
            {"hour": h, "label": f"{h:02d}:00", "orders": 0} for h in range(24)
        ],
        "peak_hour": None,
        "peak_orders": 0,
        "min_hour": None,
        "min_orders": 0,
    }
    if not ids:
        return empty

    order_ts: dict[str, str] = {}
    for row in (
        OrderLine.objects.filter(shop_id__in=ids, create_date=day)
        .exclude(status__in=cancelled)
        .values("order_id")
        .annotate(paid_at=Max("paid_at"))
    ):
        oid = str(row.get("order_id") or "")
        if oid:
            order_ts[oid] = str(row.get("paid_at") or "")

    missing = [oid for oid, ts in order_ts.items() if _parse_mexico_local_hour(ts) is None]
    if missing:
        for row in (
            ProfitOrder.objects.filter(
                shop_id__in=ids, create_date=day, order_id__in=missing
            )
            .values("order_id", "create_time")
            .iterator(chunk_size=500)
        ):
            oid = str(row.get("order_id") or "")
            if oid in order_ts and _parse_mexico_local_hour(order_ts[oid]) is None:
                order_ts[oid] = str(row.get("create_time") or "")

    tracked = 0
    untracked = 0
    for ts in order_ts.values():
        hour = _parse_mexico_local_hour(ts)
        if hour is None:
            untracked += 1
            continue
        counts[hour] += 1
        tracked += 1

    peak_hour: int | None = None
    min_hour: int | None = None
    peak_orders = 0
    min_orders = 0
    if any(counts):
        peak_hour = max(range(24), key=lambda h: counts[h])
        peak_orders = counts[peak_hour]
        min_orders = min(counts)
        min_hour = min(h for h in range(24) if counts[h] == min_orders)

    return {
        "timezone": "America/Mexico_City",
        "timezone_label": "墨西哥城 (MX)",
        "total_orders": tracked + untracked,
        "tracked_orders": tracked,
        "untracked_orders": untracked,
        "hours": [
            {"hour": h, "label": f"{h:02d}:00", "orders": counts[h]} for h in range(24)
        ],
        "peak_hour": peak_hour,
        "peak_orders": peak_orders,
        "min_hour": min_hour,
        "min_orders": min_orders,
    }


@require_GET
@require_login
def leaderboard_hourly_orders(request):
    """今日榜单：业务日 24 小时订单分布（与榜单同范围：全平台绑定店，可筛运营）。"""
    mexico_today = _mexico_today_str()
    raw_date = (request.GET.get("date") or "").strip()
    day = raw_date or mexico_today
    if day > mexico_today:
        day = mexico_today

    raw_op = (request.GET.get("operator_user_id") or request.GET.get("user_id") or "").strip()
    filter_uid: int | None = None
    if raw_op:
        try:
            filter_uid = int(raw_op)
        except ValueError:
            return fail("operator_user_id must be an integer", status=400)

    assignments = ShopAssignment.objects.all()
    if filter_uid is not None:
        assignments = assignments.filter(user_id=filter_uid)
    shop_ids = list({str(a.shop_id) for a in assignments})

    payload = _build_hourly_order_distribution(shop_ids, day)
    return ok(
        {
            "date": day,
            "mexico_today": mexico_today,
            "operator_user_id": filter_uid,
            **payload,
        }
    )


@require_GET
@require_login
def leaderboard_today(request):
    """今日榜单：店铺维度 + 运营维度汇总（业务日=墨西哥城日历日）。"""
    mexico_today = _mexico_today_str()
    raw_date = (request.GET.get("date") or "").strip()
    today = raw_date or mexico_today
    if today > mexico_today:
        today = mexico_today
    sort = (request.GET.get("sort") or "-today_sales").strip()
    allowed = {
        "today_sales",
        "-today_sales",
        "today_profit",
        "-today_profit",
        "today_orders",
        "-today_orders",
        "avg_order_sales",
        "-avg_order_sales",
        "profit_rate",
        "-profit_rate",
    }
    if sort not in allowed:
        sort = "-today_sales"

    raw_op = (request.GET.get("operator_user_id") or request.GET.get("user_id") or "").strip()
    filter_uid: int | None = None
    if raw_op:
        try:
            filter_uid = int(raw_op)
        except ValueError:
            return fail("operator_user_id must be an integer", status=400)

    # 榜单对所有登录用户开放全平台绑定店数据（运营可看其他运营表现）
    assignments = ShopAssignment.objects.select_related(
        "user", "user__operator_profile"
    )
    if filter_uid is not None:
        assignments = assignments.filter(user_id=filter_uid)

    asg_list = list(assignments)
    shop_ids = list({str(a.shop_id) for a in asg_list})

    if shop_ids:
        day_stats_map = _shop_day_stats_batch(shop_ids, today)
        shop_names = {
            s.shop_id: (s.name or s.shop_id)
            for s in Shop.objects.filter(enabled=True, shop_id__in=shop_ids).only(
                "shop_id", "name"
            )
        }
    else:
        day_stats_map = {}
        shop_names = {}

    items = []
    operators_map: dict[int, dict] = {}
    for asg in asg_list:
        sid = str(asg.shop_id)
        day_stats = day_stats_map.get(sid) or {}
        sales = float(day_stats.get("sales") or 0)
        profit = float(day_stats.get("profit") or 0)
        orders = int(day_stats.get("orders") or 0)
        refund = float(day_stats.get("refund") or 0)
        sales_value = float(day_stats.get("sales_value") or 0)
        if sales <= 0 and abs(profit) <= 1e-9:
            # 筛选用运营仍收集
            profile = getattr(asg.user, "operator_profile", None)
            display_name = (profile.display_name if profile else "") or asg.user.username
            uid = int(asg.user_id)
            if uid not in operators_map:
                operators_map[uid] = {
                    "user_id": uid,
                    "display_name": display_name,
                    "username": asg.user.username,
                }
            continue
        profile = getattr(asg.user, "operator_profile", None)
        display_name = (profile.display_name if profile else "") or asg.user.username
        op_type = profile.operator_type if profile else ""
        avg_order_sales = round(sales / orders, 2) if orders else 0.0
        items.append(
            {
                "rank": 0,
                "user_id": asg.user_id,
                "username": asg.user.username,
                "display_name": display_name,
                "operator_type": op_type,
                "operator_type_label": (
                    dict(OperatorProfile.TYPE_CHOICES).get(op_type, "") if profile else ""
                ),
                "shop_id": sid,
                "shop_name": shop_names.get(sid) or sid,
                "shop_count": 1,
                "today_sales": round(sales, 2),
                "today_profit": round(profit, 2),
                "today_orders": orders,
                "avg_order_sales": avg_order_sales,
                "profit_rate": round((profit / sales * 100) if sales else 0.0, 2),
                "refund_rate": day_stats.get("refund_rate"),
                "roi": day_stats.get("roi"),
                "refund": round(refund, 2),
                "sales_value": round(sales_value, 2),
                "profit_ready": bool(day_stats.get("profit_ready")),
            }
        )
        uid = int(asg.user_id)
        if uid not in operators_map:
            operators_map[uid] = {
                "user_id": uid,
                "display_name": display_name,
                "username": asg.user.username,
            }

    # 运营维度：同一运营下绑定店铺合计
    by_op: dict[int, dict] = {}
    for row in items:
        uid = int(row["user_id"])
        if uid not in by_op:
            by_op[uid] = {
                "rank": 0,
                "user_id": uid,
                "username": row["username"],
                "display_name": row["display_name"],
                "operator_type": row["operator_type"],
                "operator_type_label": row["operator_type_label"],
                "shop_id": "",
                "shop_name": "",
                "shop_count": 0,
                "today_sales": 0.0,
                "today_profit": 0.0,
                "today_orders": 0,
                "avg_order_sales": 0.0,
                "profit_rate": 0.0,
                "refund_rate": None,
                "roi": None,
                "refund": 0.0,
                "sales_value": 0.0,
                "profit_ready": True,
            }
        agg = by_op[uid]
        agg["shop_count"] += 1
        agg["today_sales"] = round(agg["today_sales"] + float(row["today_sales"]), 2)
        agg["today_profit"] = round(agg["today_profit"] + float(row["today_profit"]), 2)
        agg["today_orders"] += int(row["today_orders"])
        agg["refund"] = round(agg["refund"] + float(row.get("refund") or 0), 2)
        agg["sales_value"] = round(agg["sales_value"] + float(row.get("sales_value") or 0), 2)
        agg["profit_ready"] = agg["profit_ready"] and bool(row.get("profit_ready"))

    operator_items = []
    for agg in by_op.values():
        sales = float(agg["today_sales"])
        profit = float(agg["today_profit"])
        orders = int(agg["today_orders"])
        agg["avg_order_sales"] = round(sales / orders, 2) if orders else 0.0
        agg["profit_rate"] = round((profit / sales * 100) if sales else 0.0, 2)
        agg["refund_rate"] = _pct_ratio(float(agg.get("refund") or 0), sales)
        agg["roi"] = _pct_ratio(profit, float(agg.get("sales_value") or 0))
        operator_items.append(agg)

    reverse = sort.startswith("-")
    key = sort.lstrip("-")

    def _sort_rank(rows: list[dict]) -> list[dict]:
        rows.sort(key=lambda x: float(x.get(key) or 0), reverse=reverse)
        for i, row in enumerate(rows, start=1):
            row["rank"] = i
        return rows

    items = _sort_rank(items)
    operator_items = _sort_rank(operator_items)

    # 筛选下拉：全部有绑定关系的运营（不要求当日有销售）
    ops_qs = ShopAssignment.objects.select_related("user", "user__operator_profile")
    ops_for_filter: dict[int, dict] = {}
    for asg in ops_qs:
        uid = int(asg.user_id)
        if uid in ops_for_filter:
            continue
        profile = getattr(asg.user, "operator_profile", None)
        ops_for_filter[uid] = {
            "user_id": uid,
            "display_name": (profile.display_name if profile else "")
            or asg.user.username,
            "username": asg.user.username,
        }
    # 合并本页已见运营，避免漏项
    for uid, op in operators_map.items():
        ops_for_filter.setdefault(uid, op)
    operators = sorted(
        ops_for_filter.values(),
        key=lambda x: (x["display_name"] or x["username"] or "").lower(),
    )

    return ok(
        {
            "date": today,
            "mexico_today": mexico_today,
            "sort": sort,
            "operator_user_id": filter_uid,
            "items": items,
            "operator_items": operator_items,
            "operators": operators,
            "total": len(items),
            "operator_total": len(operator_items),
        }
    )
