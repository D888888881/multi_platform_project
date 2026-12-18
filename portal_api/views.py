"""TikTok 防超卖 / 毛利 API。"""

from __future__ import annotations

import json

from django.db.models import Avg, Count, Q, Sum
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods

from accounts.authz import (
    can_edit_inventory,
    can_view_all_shops,
    effective_team_filter,
    is_finance,
    is_super_admin,
    is_team_admin,
    require_inventory_admin,
    require_login,
    require_super_admin,
    require_profit_config_admin,
    require_super_or_finance,
    shop_allowed,
    team_label,
    visible_shop_ids,
)


def _sku_links_team(request, requested: str = "") -> str:
    raw = str(requested or "").strip()
    if not raw and hasattr(request, "GET"):
        raw = str(request.GET.get("team") or "").strip()
    return effective_team_filter(request.user, raw)


def _sku_links_allowed_shop_ids(request):
    """运营绑定店 / 团队管理员本团队；超管与财务不限。"""
    ids = visible_shop_ids(request.user)
    if ids is None:
        return None
    return [str(x).strip() for x in ids if str(x or "").strip()]


def _attach_sku_links_auth(data: dict, request, *, team: str = "") -> dict:
    team_n = _sku_links_team(request, team)
    data["can_edit"] = can_edit_inventory(request.user)
    data["team_filter_locked"] = is_team_admin(request.user)
    if team_n:
        data["team"] = team_n
        data["team_label"] = team_label(team_n)
    return data
from oversell_app.models import (
    ActionLog,
    OrderLine,
    PortalMessage,
    ProfitComputeRun,
    ProfitOrder,
    RunCursor,
    Shop,
    SkuMetrics,
    StockSnapshot,
)

from .responses import fail, ok

UNPAID_STATUSES = ("UNPAID", "ON_HOLD", "待付款", "挂起")
LOW_STOCK_THRESHOLD = 5
CANCELLED_STATUSES = ("CANCELLED", "已取消")
INACTIVE_PROFIT_STATUSES = CANCELLED_STATUSES + UNPAID_STATUSES
_PROFIT_CALC_VERSIONS_EXCLUDED = frozenset({"v1-unmapped", "v1-no-outbound"})

_PROFIT_DISPLAY_ZERO_FIELDS = (
    "net_sales_mxn",
    "sales",
    "refund",
    "platform_commission",
    "influencer_commission",
    "influencer_ad_commission",
    "last_mile_fee",
    "last_mile_extra_fee",
    "iva_tax",
    "isr_tax",
    "platform_net_receipt",
    "ad_fee",
    "warehouse_op_fee",
    "warehouse_storage_fee",
    "purchase_cost_total",
    "headway_cost_total",
    "gross_profit",
)


def _profit_active_only(request) -> bool:
    """默认仅有效单；include_inactive=1 时含取消/未付。"""
    raw = (request.GET.get("include_inactive") or "").strip().lower()
    return raw not in ("1", "true", "yes")


def _apply_profit_active_filter(qs, *, active_only: bool):
    if active_only:
        qs = qs.exclude(status__in=INACTIVE_PROFIT_STATUSES)
    return qs


def _profit_status_filter_q(status: str) -> Q:
    """中英文 TK 状态均可筛：待揽收 ↔ AWAITING_COLLECTION。"""
    s = (status or "").strip()
    if not s:
        return Q()
    from . import tiktok_bridge  # noqa: F401
    from tk_open_api_orders import OPEN_API_STATUS_MAP, map_open_api_status

    variants: set[str] = {s, map_open_api_status(s)}
    cn = map_open_api_status(s)
    upper = s.upper()
    for code, label in OPEN_API_STATUS_MAP.items():
        if code == upper or label == s or label == cn:
            variants.add(code)
            variants.add(label)
    return Q(status__in=list(variants))


def _langex_ordered_q():
    from . import tiktok_bridge  # noqa: F401
    from langex_pack_state import LANGEX_PACK_STATES_EXCLUDED

    return ~Q(langex_pack_state__in=LANGEX_PACK_STATES_EXCLUDED)


def _sum_profit_field_counted(field: str):
    """指定金额字段合计：排除出库「已作废/未提交/未匹配」及未映射/出库未匹配订单。"""
    from django.db.models import Case, FloatField, Value, When

    return Sum(
        Case(
            When(calc_version__in=_PROFIT_CALC_VERSIONS_EXCLUDED, then=Value(0.0)),
            When(_langex_ordered_q(), then=field),
            default=Value(0.0),
            output_field=FloatField(),
        )
    )


def _sum_profit_counted():
    """毛利合计：排除出库「已作废/未提交/未匹配」及未映射/出库未匹配订单。"""
    return _sum_profit_field_counted("gross_profit")


_PROFIT_CNY_COLUMN_SUM_FIELDS = (
    "refund",
    "platform_commission",
    "influencer_commission",
    "influencer_ad_commission",
    "last_mile_fee",
    "last_mile_extra_fee",
    "iva_tax",
    "isr_tax",
    "platform_net_receipt",
    "ad_fee",
    "warehouse_op_fee",
    "warehouse_storage_fee",
    "purchase_cost_total",
    "headway_cost_total",
    "gross_profit",
)


def _profit_column_totals_from_agg(agg: dict) -> dict:
    out: dict[str, float] = {}
    for field in _PROFIT_CNY_COLUMN_SUM_FIELDS:
        out[field] = round(float(agg.get(field) or 0), 4)
    return out


def _sum_sales_counted():
    """净销售合计：排除出库「已作废/未提交/未匹配」及未映射/出库未匹配订单。"""
    from django.db.models import Case, FloatField, Value, When

    return Sum(
        Case(
            When(calc_version__in=_PROFIT_CALC_VERSIONS_EXCLUDED, then=Value(0.0)),
            When(_langex_ordered_q(), then="net_sales_mxn"),
            default=Value(0.0),
            output_field=FloatField(),
        )
    )


def _profit_order_counts_toward_totals(r: ProfitOrder) -> bool:
    from . import tiktok_bridge  # noqa: F401
    from langex_pack_state import is_langex_pack_counted

    if str(r.calc_version or "") in _PROFIT_CALC_VERSIONS_EXCLUDED:
        return False
    if r.status in INACTIVE_PROFIT_STATUSES:
        return False
    return is_langex_pack_counted(getattr(r, "langex_pack_state", ""))


def _apply_profit_display_amounts(data: dict, *, counted: bool) -> dict:
    if counted:
        return data
    for key in _PROFIT_DISPLAY_ZERO_FIELDS:
        if key in data:
            data[key] = 0
    return data


def _mexico_today_str() -> str:
    """墨西哥本地日历日 YYYY-MM-DD（与店铺 timezone_offset_hours=-6 一致）。"""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    return datetime.now(ZoneInfo("America/Mexico_City")).date().isoformat()


def _beijing_today_str() -> str:
    """北京日历日 YYYY-MM-DD（计算时间展示用 formatBeijingTime）。"""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    return datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()


def _apply_computed_at_day_filter(
    qs,
    *,
    computed_start: str = "",
    computed_end: str = "",
    at_field: str = "computed_at",
):
    """
    按北京日历日筛选 datetime 字段（默认 computed_at）。

    不用 __date：MySQL 缺时区表时 CONVERT_TZ 失败，会导致永远匹配不到。
    """
    from datetime import date, datetime, timedelta
    from zoneinfo import ZoneInfo

    bj = ZoneInfo("Asia/Shanghai")
    today_bj = _beijing_today_str()
    start_s = (computed_start or "").strip()
    end_s = (computed_end or "").strip()
    if start_s and start_s > today_bj:
        start_s = today_bj
    if end_s and end_s > today_bj:
        end_s = today_bj
    if start_s and end_s and start_s > end_s:
        start_s = end_s

    def _day_start(day: str) -> datetime:
        d = date.fromisoformat(day)
        return datetime(d.year, d.month, d.day, tzinfo=bj)

    field = str(at_field or "computed_at").strip() or "computed_at"
    if start_s:
        qs = qs.filter(**{f"{field}__gte": _day_start(start_s)})
    if end_s:
        qs = qs.filter(**{f"{field}__lt": _day_start(end_s) + timedelta(days=1)})
    return qs


def _validate_mexico_date_range(start_date: str, end_date: str) -> str | None:
    """校验毛利区间；返回错误文案，通过则返回 None。"""
    if not start_date or not end_date:
        return "start_date and end_date required"
    today = _mexico_today_str()
    if end_date > today:
        return f"结束日期不能超过墨西哥今日（{today}）"
    if start_date > end_date:
        return "开始日期不能晚于结束日期"
    return None


@require_GET
def health(_request):
    return ok({"service": "portal_api", "status": "up"})


_OVERSELL_SUMMARY_CACHE: dict | None = None
_OVERSELL_SUMMARY_CACHE_AT = 0.0
_OVERSELL_SUMMARY_TTL_SEC = 90.0


def invalidate_oversell_summary_cache() -> None:
    global _OVERSELL_SUMMARY_CACHE, _OVERSELL_SUMMARY_CACHE_AT
    _OVERSELL_SUMMARY_CACHE = None
    _OVERSELL_SUMMARY_CACHE_AT = 0.0


@require_GET
def oversell_summary(_request):
    """看板摘要：销量标签/SKU 数按多产品共同体去重，与指标列表一致。"""
    import time

    from oversell.sku_alias import CommunityIndex

    global _OVERSELL_SUMMARY_CACHE, _OVERSELL_SUMMARY_CACHE_AT
    now = time.monotonic()
    if (
        _OVERSELL_SUMMARY_CACHE is not None
        and now - _OVERSELL_SUMMARY_CACHE_AT < _OVERSELL_SUMMARY_TTL_SEC
    ):
        return ok(_OVERSELL_SUMMARY_CACHE)

    idx = CommunityIndex()
    rows = list(
        SkuMetrics.objects.values(
            "local_sku", "sales_tag", "is_clearance", "is_stockout", "avail"
        )
    )
    by_canon: dict[str, dict] = {}
    for r in rows:
        sku = str(r.get("local_sku") or "").strip()
        if not sku:
            continue
        key = idx.canonical(sku).lower()
        tag = r.get("sales_tag") or ""
        if tag == "清尾":
            tag = "滞销"  # 历史残留并入滞销
        if key not in by_canon:
            by_canon[key] = {
                "sales_tag": tag,
                "is_clearance": bool(r.get("is_clearance")),
                "is_stockout": bool(r.get("is_stockout")),
                "avail": r.get("avail"),
            }
        else:
            g = by_canon[key]
            if r.get("is_clearance"):
                g["is_clearance"] = True
            if r.get("is_stockout"):
                g["is_stockout"] = True
            if not g.get("sales_tag") and tag:
                g["sales_tag"] = tag

    by_tag: dict[str, int] = {}
    clearance_count = 0
    stockout_count = 0
    low_stock = 0
    for g in by_canon.values():
        tag = str(g.get("sales_tag") or "")
        if tag:
            by_tag[tag] = by_tag.get(tag, 0) + 1
        if g.get("is_clearance"):
            clearance_count += 1
        if g.get("is_stockout"):
            stockout_count += 1
        avail = g.get("avail")
        if avail is not None and int(avail) <= LOW_STOCK_THRESHOLD:
            low_stock += 1

    sku_total = len(by_canon)
    stock_sku_total = StockSnapshot.objects.count()
    stock_langex_total = StockSnapshot.objects.filter(source="langex").count()

    stock_synced_at = None
    try:
        from oversell import config as oversell_cfg
        from oversell.db import get_cursor

        raw = get_cursor(oversell_cfg.STOCK_BASELINE_CURSOR, "") or ""
        stock_synced_at = raw or None
    except Exception:
        stock_synced_at = None

    # 订单表约数十万行：用索引友好写法，避免 OR + exclude(local_sku) 全表扫
    pending_map = (
        OrderLine.objects.filter(Q(local_sku__isnull=True) | Q(local_sku=""))
        .exclude(map_status="cancelled_skip")
        .exclude(status__in=("CANCELLED", "已取消"))
        .count()
    )
    unpaid_pending = OrderLine.objects.filter(map_status="unpaid_pending").count()
    # 按 status 等值分别 count，强制走 (status, stock_deducted) 复合索引。
    # status__in + stock_deducted 会被 MySQL 错选 stock_deducted 单列索引，冷启动可卡 50s+。
    unpaid_reserved = 0
    for st in UNPAID_STATUSES:
        unpaid_reserved += OrderLine.objects.filter(
            status=st, stock_deducted=True
        ).count()

    pending_replenish_count = 0
    try:
        from oversell.replenish import count_pending_replenish

        pending_replenish_count = count_pending_replenish()
    except Exception:
        pending_replenish_count = 0

    payload = {
        "sku_total": sku_total,
        "stock_sku_total": stock_sku_total,
        "stock_langex_total": stock_langex_total,
        "stock_synced_at": stock_synced_at,
        "low_stock_count": low_stock,
        "low_stock_threshold": LOW_STOCK_THRESHOLD,
        "by_sales_tag": by_tag,
        "clearance_count": clearance_count,
        "stockout_count": stockout_count,
        "pending_map_count": pending_map,
        "unpaid_pending_count": unpaid_pending,
        "unpaid_reserved_count": unpaid_reserved,
        "pending_replenish_count": pending_replenish_count,
    }
    _OVERSELL_SUMMARY_CACHE = payload
    _OVERSELL_SUMMARY_CACHE_AT = time.monotonic()
    return ok(payload)


@require_GET
def oversell_metrics(request):
    """SKU 指标列表：同一多产品共同体折叠为一行（指标本就按共同体汇总）。"""
    from oversell.sku_alias import CommunityIndex
    from oversell_app.models import SkuMetrics

    sales_tag = (request.GET.get("sales_tag") or "").strip()
    product_tag = (request.GET.get("product_tag") or "").strip()
    q = (request.GET.get("q") or "").strip()
    clearance_raw = (request.GET.get("is_clearance") or "").strip().lower()
    stockout_raw = (request.GET.get("is_stockout") or "").strip().lower()
    try:
        page = max(int(request.GET.get("page") or 1), 1)
    except ValueError:
        return fail("page must be an integer", status=400)
    try:
        # 兼容旧 limit；优先 page_size
        if request.GET.get("page_size") is not None:
            page_size = min(max(int(request.GET.get("page_size") or 20), 1), 200)
        else:
            page_size = min(max(int(request.GET.get("limit") or 20), 1), 200)
    except ValueError:
        return fail("page_size must be an integer", status=400)

    qs = SkuMetrics.objects.all()
    if sales_tag:
        qs = qs.filter(sales_tag=sales_tag)
    if clearance_raw in ("1", "true", "yes"):
        qs = qs.filter(is_clearance=True)
    elif clearance_raw in ("0", "false", "no"):
        qs = qs.filter(is_clearance=False)
    if stockout_raw in ("1", "true", "yes"):
        qs = qs.filter(is_stockout=True)
    elif stockout_raw in ("0", "false", "no"):
        qs = qs.filter(is_stockout=False)
    explicit_q = bool(q)
    if q:
        from oversell.sku_links import filter_queryset_by_local_sku_search

        qs = filter_queryset_by_local_sku_search(qs, q)

    # 取出筛选后的行，按共同体折叠（成员指标相同，只保留代表行）
    idx = CommunityIndex()
    from . import tiktok_bridge  # noqa: F401
    from oversell.sku_links import local_sku_visible_in_portal_list

    # 用户主动搜索：绝不合并/展示共同体其它成员（与映射组无关）
    search_isolated = explicit_q
    from profit.cost_catalog import (
        catalog_product_tag_options,
        load_catalog_product_tag_map,
        product_tag_for_local_sku,
    )

    tag_map = load_catalog_product_tag_map()

    raw_rows = list(
        qs.values(
            "local_sku",
            "avail",
            "sold_3d",
            "sold_7d",
            "sold_14d",
            "v",
            "days_left",
            "sales_tag",
            "life_tag",
            "v_band",
            "days_band",
            "first_sale_date",
            "is_clearance",
            "clearance_set_at",
            "is_stockout",
            "stockout_set_at",
            "stockout_adjusted",
            "stockout_adjusted_at",
            "updated_at",
        )
    )
    groups: dict[str, dict] = {}
    for row in raw_rows:
        sku = str(row.get("local_sku") or "").strip()
        if not sku or not local_sku_visible_in_portal_list(
            sku, explicit_lookup=explicit_q
        ):
            continue
        if search_isolated:
            canon = sku
            key = sku.lower()
            members = [sku]
            hit = {sku}
        else:
            canon = idx.canonical(sku)
            key = canon.lower()
            members = [m for m in idx.members(canon) if m] or [sku]
            hit = set()
            if key in groups:
                hit.update(groups[key].get("community_members") or [])
            hit.add(sku)
            hit.update(members)
        if key not in groups:
            rep = sku
            if not search_isolated:
                for m in sorted(hit, key=lambda s: (s.lower(), s)):
                    if m.lower() == canon.lower():
                        rep = m
                        break
            groups[key] = {
                **row,
                "local_sku": rep,
                "canonical_sku": canon,
                "community_members": sorted(hit, key=lambda s: (s.lower(), s)),
            }
        else:
            g = groups[key]
            if not search_isolated:
                g["community_members"] = sorted(hit, key=lambda s: (s.lower(), s))
            if row.get("is_clearance"):
                g["is_clearance"] = True
                if row.get("clearance_set_at") and (
                    not g.get("clearance_set_at")
                    or row["clearance_set_at"] > g["clearance_set_at"]
                ):
                    g["clearance_set_at"] = row["clearance_set_at"]
            if row.get("is_stockout"):
                g["is_stockout"] = True
                if row.get("stockout_set_at") and (
                    not g.get("stockout_set_at")
                    or row["stockout_set_at"] > g["stockout_set_at"]
                ):
                    g["stockout_set_at"] = row["stockout_set_at"]
                if row.get("stockout_adjusted"):
                    g["stockout_adjusted"] = True
                    if row.get("stockout_adjusted_at") and (
                        not g.get("stockout_adjusted_at")
                        or row["stockout_adjusted_at"] > g["stockout_adjusted_at"]
                    ):
                        g["stockout_adjusted_at"] = row["stockout_adjusted_at"]
            if not search_isolated:
                for m in g["community_members"]:
                    if m.lower() == canon.lower():
                        g["local_sku"] = m
                        break

    # 补全同组成员展示名（搜索时不合并）
    if not search_isolated:
        for g in groups.values():
            canon = str(g.get("canonical_sku") or g["local_sku"])
            full = [m for m in idx.members(canon) if m]
            if full:
                merged = sorted(
                    set(g["community_members"]) | set(full),
                    key=lambda s: (s.lower(), s),
                )
                g["community_members"] = merged

    for g in groups.values():
        members = list(g.get("community_members") or [g["local_sku"]])
        g["product_tag"] = product_tag_for_local_sku(
            str(g.get("local_sku") or ""),
            members=members,
            tag_map=tag_map,
        )

    sort_raw = (request.GET.get("sort") or "-avail").strip()

    def _sort_key(g: dict):
        avail = g.get("avail")
        days = g.get("days_left")
        v = g.get("v")
        sku = str(g.get("local_sku") or "")
        # None 排后
        avail_k = float("-inf") if avail is None else float(avail)
        days_k = float("-inf") if days is None else float(days)
        v_k = float("-inf") if v is None else float(v)
        if sort_raw == "avail":
            return (avail_k, days_k, v_k, sku.lower())
        if sort_raw == "-avail":
            return (-avail_k, days_k, -v_k, sku.lower())
        if sort_raw == "days_left":
            return (days_k, -v_k, sku.lower())
        if sort_raw == "-days_left":
            return (-days_k, -v_k, sku.lower())
        if sort_raw == "v":
            return (v_k, avail_k, sku.lower())
        if sort_raw == "-v":
            return (-v_k, avail_k, sku.lower())
        if sort_raw == "local_sku":
            return (sku.lower(),)
        return (-avail_k, days_k, -v_k, sku.lower())

    grouped = list(groups.values())
    if product_tag:
        grouped = [g for g in grouped if str(g.get("product_tag") or "") == product_tag]

    # 库存 / 组合索引仅在搜索补全或缺指标行时需要；默认列表延后到分页后再算
    stock_map = None
    combo_idx = None

    if explicit_q:
        from oversell.combo_bundle import ComboBundleIndex
        from oversell.db import stock_avail_map
        from oversell.sku_alias import community_avail_sum

        stock_map = stock_avail_map()
        combo_idx = ComboBundleIndex()
        from oversell.sku_links import expand_local_sku_search_terms

        for sku in expand_local_sku_search_terms(q):
            if not local_sku_visible_in_portal_list(sku, explicit_lookup=True):
                continue
            if search_isolated:
                canon = sku
                key = sku.lower()
                members = [sku]
            else:
                canon = idx.canonical(sku)
                key = canon.lower()
                members = [m for m in idx.members(canon) if m] or [sku]
            if key in groups:
                continue

            m = (
                SkuMetrics.objects.filter(local_sku__in=members)
                .order_by("-updated_at")
                .first()
            )
            if m:
                rep = str(m.local_sku or sku)
                row = {
                    "local_sku": rep,
                    "avail": m.avail,
                    "sold_3d": m.sold_3d,
                    "sold_7d": m.sold_7d,
                    "sold_14d": m.sold_14d,
                    "v": m.v,
                    "days_left": m.days_left,
                    "sales_tag": m.sales_tag,
                    "life_tag": m.life_tag,
                    "v_band": m.v_band,
                    "days_band": m.days_band,
                    "first_sale_date": m.first_sale_date,
                    "is_clearance": m.is_clearance,
                    "clearance_set_at": m.clearance_set_at,
                    "is_stockout": m.is_stockout,
                    "stockout_set_at": m.stockout_set_at,
                    "stockout_adjusted": m.stockout_adjusted,
                    "stockout_adjusted_at": m.stockout_adjusted_at,
                    "updated_at": m.updated_at,
                }
            else:
                rep = sku
                for mname in sorted(members, key=lambda s: (s.lower(), s)):
                    if mname.lower() == canon.lower():
                        rep = mname
                        break
                avail = community_avail_sum(canon or sku, stock_map or {})
                row = {
                    "local_sku": rep,
                    "avail": avail,
                    "sold_3d": 0,
                    "sold_7d": 0,
                    "sold_14d": 0,
                    "v": None,
                    "days_left": None,
                    "sales_tag": "",
                    "life_tag": "",
                    "v_band": "",
                    "days_band": "",
                    "first_sale_date": None,
                    "is_clearance": False,
                    "clearance_set_at": None,
                    "is_stockout": False,
                    "stockout_set_at": None,
                    "stockout_adjusted": False,
                    "stockout_adjusted_at": None,
                    "updated_at": None,
                }
            if search_isolated:
                comm = [rep]
            else:
                comm = sorted(
                    set(members) | set(idx.members(canon)),
                    key=lambda s: (s.lower(), s),
                )
            groups[key] = {
                **row,
                "local_sku": rep,
                "canonical_sku": canon,
                "community_members": comm,
            }
        for g in groups.values():
            if g.get("product_tag"):
                continue
            members = list(g.get("community_members") or [g["local_sku"]])
            g["product_tag"] = product_tag_for_local_sku(
                str(g.get("local_sku") or ""),
                members=members,
                tag_map=tag_map,
            )
        grouped = list(groups.values())
        if product_tag:
            grouped = [g for g in grouped if str(g.get("product_tag") or "") == product_tag]

    if sort_raw == "-local_sku":
        grouped.sort(key=lambda g: str(g.get("local_sku") or "").lower(), reverse=True)
    elif sort_raw == "local_sku":
        grouped.sort(key=lambda g: str(g.get("local_sku") or "").lower())
    else:
        grouped.sort(key=_sort_key)

    total = len(grouped)
    total_pages = max(1, (total + page_size - 1) // page_size) if total else 1
    if page > total_pages:
        page = total_pages
    offset = (page - 1) * page_size
    page_rows = grouped[offset : offset + page_size]

    if stock_map is None or combo_idx is None:
        from oversell.combo_bundle import ComboBundleIndex
        from oversell.db import stock_avail_map
        from oversell.sku_alias import community_avail_sum

        stock_map = stock_avail_map()
        combo_idx = ComboBundleIndex()

    items = []
    for m in page_rows:
        members = list(m.get("community_members") or [m["local_sku"]])
        rep = str(m["local_sku"] or "")
        combo_bundles = combo_idx.bundles_for_display(rep, stock_map)
        community_avail = int(community_avail_sum(rep, stock_map))
        items.append(
            {
                "local_sku": m["local_sku"],
                "canonical_sku": m.get("canonical_sku") or m["local_sku"],
                "community_members": members,
                "avail": m["avail"],
                "community_avail": community_avail,
                "combo_bundles": combo_bundles,
                "sold_3d": m["sold_3d"],
                "sold_7d": m["sold_7d"],
                "sold_14d": m["sold_14d"],
                "v": m["v"],
                "days_left": m["days_left"],
                "sales_tag": "滞销" if m["sales_tag"] == "清尾" else m["sales_tag"],
                "product_tag": str(m.get("product_tag") or "未匹配"),
                "life_tag": m["life_tag"],
                "v_band": m["v_band"],
                "days_band": m["days_band"],
                "first_sale_date": m["first_sale_date"],
                "is_clearance": bool(m["is_clearance"]),
                "clearance_set_at": (
                    m["clearance_set_at"].isoformat()
                    if m.get("clearance_set_at")
                    else None
                ),
                "is_stockout": bool(m.get("is_stockout")),
                "stockout_set_at": (
                    m["stockout_set_at"].isoformat()
                    if m.get("stockout_set_at")
                    else None
                ),
                "stockout_adjusted": bool(m.get("stockout_adjusted")),
                "stockout_adjusted_at": (
                    m["stockout_adjusted_at"].isoformat()
                    if m.get("stockout_adjusted_at")
                    else None
                ),
                "updated_at": (
                    m["updated_at"].isoformat() if m.get("updated_at") else None
                ),
            }
        )
    return ok(
        {
            "items": items,
            "count": len(items),
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
            "limit": page_size,
            "grouped_by_community": True,
            "product_tag_options": catalog_product_tag_options(),
        }
    )


@csrf_exempt
@require_http_methods(["POST"])
def oversell_metrics_clearance(request):
    """手动设置/取消 local_sku 的清尾状态（与销量标签正交；同步整共同体）。"""
    from django.utils import timezone
    from oversell.sku_alias import community_members

    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        return fail("invalid json", status=400)

    local_sku = str(body.get("local_sku") or "").strip()
    if not local_sku:
        return fail("local_sku required", status=400)
    if "is_clearance" not in body:
        return fail("is_clearance required", status=400)
    is_clearance = bool(body.get("is_clearance"))

    members = [m for m in community_members(local_sku) if m] or [local_sku]
    qs = SkuMetrics.objects.filter(local_sku__in=members)
    if not qs.exists():
        # 大小写兜底
        from django.db.models.functions import Lower

        lows = [m.lower() for m in members]
        qs = SkuMetrics.objects.annotate(_l=Lower("local_sku")).filter(_l__in=lows)
    if not qs.exists():
        return fail("sku metrics not found", status=404)

    now = timezone.now()
    updated = qs.update(
        is_clearance=is_clearance,
        clearance_set_at=now if is_clearance else None,
        updated_at=now,
    )
    m = qs.filter(local_sku=local_sku).first() or qs.first()
    return ok(
        {
            "local_sku": m.local_sku if m else local_sku,
            "community_members": members,
            "updated_count": int(updated),
            "sales_tag": m.sales_tag if m else "",
            "is_clearance": bool(is_clearance),
            "clearance_set_at": (
                now.isoformat() if is_clearance else None
            ),
        }
    )


@csrf_exempt
@require_http_methods(["POST"])
@require_login
def oversell_metrics_stockout(request):
    """手动设置/取消 local_sku 的断货中状态（同步整共同体；写开闭记录）。"""
    from oversell.stockout import set_stockout

    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        return fail("invalid json", status=400)

    local_sku = str(body.get("local_sku") or "").strip()
    if not local_sku:
        return fail("local_sku required", status=400)
    if "is_stockout" not in body:
        return fail("is_stockout required", status=400)
    is_stockout = bool(body.get("is_stockout"))

    out = set_stockout(local_sku, is_stockout, user=request.user)
    if not out.get("ok"):
        return fail(out.get("error") or "update failed", status=404)
    return ok(out)


@csrf_exempt
@require_http_methods(["POST"])
@require_login
def oversell_metrics_stockout_bulk(request):
    """批量设置/取消断货中（复用单条 set_stockout，防超卖字段同步更新）。"""
    from oversell.stockout import bulk_set_stockout, parse_stockout_sku_text

    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        return fail("invalid json", status=400)

    raw = body.get("local_skus")
    if raw is None:
        raw = body.get("skus")
    if raw is None:
        raw = body.get("text") or body.get("sku_text") or ""
    skus = parse_stockout_sku_text(raw)
    if not skus:
        return fail("local_skus required", status=400)
    if len(skus) > 500:
        return fail("一次最多 500 个 SKU", status=400)

    if "is_stockout" in body:
        is_stockout = bool(body.get("is_stockout"))
    else:
        is_stockout = True

    out = bulk_set_stockout(skus, is_stockout, user=request.user)
    return ok(out)


@require_GET
@require_login
def oversell_stockout_logs(request):
    """断货中开闭记录：运营仅自己开启的；超管全部 + 可按开启人筛选。"""
    from oversell.stockout import list_stockout_episodes
    from oversell_app.models import StockoutEpisode

    admin = is_super_admin(request.user)
    opened_by = None
    if admin:
        raw = (request.GET.get("opened_by") or request.GET.get("user_id") or "").strip()
        if raw:
            try:
                opened_by = int(raw)
            except ValueError:
                return fail("opened_by must be an integer", status=400)
    try:
        page = max(int(request.GET.get("page") or 1), 1)
    except ValueError:
        return fail("page must be an integer", status=400)
    try:
        page_size = min(max(int(request.GET.get("page_size") or 20), 1), 100)
    except ValueError:
        return fail("page_size must be an integer", status=400)
    sku_q = (request.GET.get("q") or request.GET.get("local_sku") or "").strip()
    status_q = (request.GET.get("status") or "").strip()
    raw_ep_id = (request.GET.get("id") or request.GET.get("episode_id") or "").strip()

    data = list_stockout_episodes(
        viewer=request.user,
        is_admin=admin,
        opened_by_user_id=opened_by,
        local_sku=sku_q,
        status=status_q,
        episode_id=int(raw_ep_id) if raw_ep_id.isdigit() else None,
        page=page,
        page_size=page_size,
    )

    operators: list[dict] = []
    if admin:
        # 出现过开启记录的用户，供筛选
        seen: dict[int, dict] = {}
        for row in (
            StockoutEpisode.objects.exclude(opened_by_id__isnull=True)
            .values(
                "opened_by_id",
                "opened_by_username",
                "opened_by_display_name",
            )
            .distinct()
        ):
            uid = int(row["opened_by_id"])
            if uid in seen:
                continue
            seen[uid] = {
                "user_id": uid,
                "username": row.get("opened_by_username") or "",
                "display_name": row.get("opened_by_display_name")
                or row.get("opened_by_username")
                or str(uid),
            }
        operators = sorted(
            seen.values(),
            key=lambda x: (x["display_name"] or x["username"] or "").lower(),
        )

    data["operators"] = operators
    return ok(data)


@require_GET
@require_login
def oversell_stock_zero_list(request):
    """断货清单：共同体库存从 >0 变为 ≤0 的记录。"""
    try:
        page = max(int(request.GET.get("page") or 1), 1)
    except ValueError:
        return fail("page must be an integer", status=400)
    try:
        page_size = min(max(int(request.GET.get("page_size") or 20), 1), 100)
    except ValueError:
        return fail("page_size must be an integer", status=400)
    try:
        from . import tiktok_bridge  # noqa: F401
        from oversell.stock_zero_list import list_stock_zero_events

        data = list_stock_zero_events(
            q=(request.GET.get("q") or request.GET.get("local_sku") or "").strip(),
            date_from=(request.GET.get("date_from") or "").strip(),
            date_to=(request.GET.get("date_to") or "").strip(),
            status=(request.GET.get("status") or "").strip(),
            page=page,
            page_size=page_size,
        )
        return ok(data)
    except Exception as e:
        err = str(e)
        if "oversell_stock_zero_event" in err or "doesn't exist" in err.lower():
            return fail(
                "断货清单尚未初始化，请执行：python manage.py migrate oversell_app",
                status=503,
            )
        return fail(f"加载断货清单失败: {err}", status=500)


@require_GET
@require_login
def oversell_stock_zero_detail(request):
    local_sku = str(request.GET.get("local_sku") or "").strip()
    raw_id = str(request.GET.get("id") or request.GET.get("event_id") or "").strip()
    event_id = int(raw_id) if raw_id.isdigit() else None
    if not local_sku and not event_id:
        return fail("local_sku 或 id 必填", status=400)
    try:
        from . import tiktok_bridge  # noqa: F401
        from oversell.stock_zero_list import stock_zero_event_detail

        data = stock_zero_event_detail(local_sku=local_sku, event_id=event_id)
        if data is None:
            return fail("记录不存在", status=404)
        return ok(data)
    except Exception as e:
        return fail(f"加载详情失败: {e}", status=500)


@csrf_exempt
@require_http_methods(["POST"])
@require_login
def oversell_stock_zero_mark_seen(request):
    """进入断货清单页后标记待办已读。"""
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        body = {}
    ids = body.get("event_ids")
    event_ids = None
    if isinstance(ids, list):
        event_ids = [int(x) for x in ids if str(x).isdigit()]
    try:
        from oversell.stock_zero_list import mark_stock_zero_events_seen

        n = mark_stock_zero_events_seen(event_ids=event_ids)
        return ok({"marked": n})
    except Exception as e:
        return fail(f"标记失败: {e}", status=500)


@csrf_exempt
@require_http_methods(["POST"])
@require_login
def oversell_stock_zero_detect(request):
    """手动触发断货清单检测（对比库存快照）。"""
    try:
        from oversell.stock_zero_list import detect_stock_zero_events

        info = detect_stock_zero_events(verbose=False)
        return ok(info)
    except Exception as e:
        return fail(f"检测失败: {e}", status=500)


@csrf_exempt
@require_http_methods(["POST"])
@require_login
@require_inventory_admin
def oversell_stock_zero_zero_one(request):
    """断货清单：单 SKU 关联链接调零。"""
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        return fail("invalid JSON body", status=400)
    local_sku = str(body.get("local_sku") or "").strip()
    if not local_sku:
        return fail("local_sku 必填", status=400)
    selected_links = None
    raw_links = body.get("links")
    if raw_links is not None:
        if not isinstance(raw_links, list):
            return fail("links 须为数组", status=400)
        selected_links = []
        for row in raw_links:
            if not isinstance(row, dict):
                continue
            sh = str(row.get("shop_id") or "").strip()
            pid = str(row.get("product_id") or "").strip()
            sid = str(row.get("sku_id") or "").strip()
            if sh and pid and sid:
                selected_links.append(
                    {"shop_id": sh, "product_id": pid, "sku_id": sid}
                )
    try:
        from oversell_app.tasks import (
            enqueue_bulk_zero_links_job,
            mark_stale_bulk_zero_jobs,
        )
        from oversell.stock_zero_list import mark_stock_zero_adjusted

        mark_stale_bulk_zero_jobs()
        display = (
            getattr(request.user, "username", "")
            or str(getattr(request.user, "id", "") or "")
        )
        info = enqueue_bulk_zero_links_job(
            mode="one",
            local_sku=local_sku,
            dry_run=False,
            trigger="stock_zero_list",
            created_by=str(display)[:64],
            created_by_user_id=int(getattr(request.user, "id", 0) or 0) or None,
            selected_links=selected_links,
        )
        job = info.get("job")
        if not info.get("ok"):
            return fail(info.get("reason") or "enqueue failed", status=400)
        if job is None:
            return fail(
                "enqueue failed: no job",
                status=409 if info.get("reason") == "lock_busy" else 500,
            )
        mark_stock_zero_adjusted(local_sku)
        return ok(
            {
                "async": True,
                "job_id": job.id,
                "job": _serialize_bulk_zero_job(job),
                "enqueued": bool(info.get("enqueued")),
                "reason": info.get("reason") or "",
            }
        )
    except Exception as e:
        return fail(f"调零失败: {e}", status=500)


@require_GET
@require_login
def oversell_adjustment_logs(request):
    """库存调整逐链接流水：可按店铺 / 本地 SKU / 卖家 SKU / 商品 ID 筛选。"""
    try:
        page = max(int(request.GET.get("page") or 1), 1)
    except ValueError:
        return fail("page must be an integer", status=400)
    try:
        page_size = min(max(int(request.GET.get("page_size") or 20), 1), 100)
    except ValueError:
        return fail("page_size must be an integer", status=400)

    shop_id = (request.GET.get("shop_id") or "").strip()
    local_sku = (
        request.GET.get("local_sku") or request.GET.get("q") or ""
    ).strip()
    seller_sku = (request.GET.get("seller_sku") or "").strip()
    product_id = (request.GET.get("product_id") or "").strip()
    action_kind = (request.GET.get("action_kind") or "").strip()
    action_code = (request.GET.get("action_code") or "").strip()

    try:
        from . import tiktok_bridge  # noqa: F401
        from oversell.adjust_log import list_inventory_adjust_logs
        from oversell_app.models import Shop

        data = list_inventory_adjust_logs(
            shop_id=shop_id,
            local_sku=local_sku,
            seller_sku=seller_sku,
            product_id=product_id,
            action_kind=action_kind,
            action_code=action_code,
            page=page,
            page_size=page_size,
        )
        shops = [
            {"shop_id": s.shop_id, "shop_name": s.name or s.shop_id}
            for s in Shop.objects.filter(enabled=True).order_by("shop_id")
        ]
        data["shops"] = shops
        return ok(data)
    except Exception as e:
        return fail(f"读取库存调整日志失败: {e}", status=500)


@require_GET
@require_login
def oversell_actions(request):
    try:
        limit = min(max(int(request.GET.get("limit") or 20), 1), 100)
    except ValueError:
        return fail("limit must be an integer", status=400)

    rows = ActionLog.objects.all().order_by("-id")[:limit]
    items = [
        {
            "id": a.id,
            "local_sku": a.local_sku,
            "sales_tag": a.sales_tag,
            "level": a.level,
            "action": a.action,
            "detail": a.detail,
            "dry_run": a.dry_run,
            "created_at": a.created_at.isoformat() if a.created_at else None,
        }
        for a in rows
    ]
    return ok({"items": items, "count": len(items)})


@require_GET
def oversell_status(_request):
    from datetime import datetime, timezone

    dry_run = True
    poll_minutes = 8.0
    controller: dict = {"controller_running": False}
    try:
        from .tiktok_bridge import oversell_config as oversell_cfg
        from .tiktok_bridge import oversell_job_manager as oversell_job
        from oversell.rule_settings import ensure_runtime_config

        ensure_runtime_config()
        dry_run = bool(oversell_cfg.DRY_RUN)
        poll_minutes = float(oversell_cfg.POLL_INTERVAL_MINUTES)
        controller = oversell_job.status_snapshot()
    except Exception:
        dry_run = True
        controller = {"controller_running": False}

    cursors = {c.key: c.value for c in RunCursor.objects.all()}
    last_start = cursors.get("oversell_job_last_start") or ""
    last_end = cursors.get("oversell_job_last_end") or ""
    last_status = cursors.get("oversell_job_last_status") or ""
    last_error = cursors.get("oversell_job_last_error") or ""
    last_duration = cursors.get("oversell_job_last_duration_sec") or ""
    loop_mode = cursors.get("oversell_job_loop_mode") or ""
    try:
        configured_interval = float(
            cursors.get("oversell_job_loop_interval_min") or poll_minutes
        )
    except ValueError:
        configured_interval = poll_minutes

    controller_running = bool(controller.get("controller_running"))
    scheduler = controller.get("scheduler") or "celery_beat"
    loop_alive = False
    stale_seconds = None
    if last_end:
        try:
            end_dt = datetime.fromisoformat(last_end.replace("Z", "+00:00"))
            if end_dt.tzinfo is None:
                end_dt = end_dt.replace(tzinfo=timezone.utc)
            stale_seconds = (datetime.now(timezone.utc) - end_dt).total_seconds()
            if loop_mode == "loop" and stale_seconds <= configured_interval * 60 * 2.5:
                loop_alive = True
        except Exception:
            pass
    if controller_running:
        loop_alive = True
    elif last_status == "running" and loop_mode != "loop":
        last_status = "stopped"

    if controller_running and last_status == "running":
        job_label = "执行中"
        job_hint = "Celery Beat 已启用，本轮流水线正在 worker 中执行"
    elif controller_running:
        job_label = "轮询中"
        job_hint = (
            f"Celery Beat 已启用，约每 {configured_interval:g} 分钟触发一轮；"
            "需保持 worker + beat 进程在线"
        )
    elif not last_end and not last_start:
        job_label = "从未执行"
        job_hint = (
            "点击「开始轮询」启用 Beat 任务；并启动 "
            "celery worker / beat"
        )
    elif last_status == "error":
        job_label = "上次失败"
        job_hint = last_error or "详见错误信息"
    elif loop_mode == "loop" and loop_alive and not controller_running:
        job_label = "调度已关/游标残留"
        job_hint = (
            f"检测到近期结束心跳（约 {int(stale_seconds / 60) if stale_seconds else '?'} 分钟前）；"
            "可重新点「开始轮询」"
        )
    elif loop_mode == "loop":
        job_label = "轮询已停止或超时"
        job_hint = (
            f"上次结束距今约 {int(stale_seconds / 60) if stale_seconds else '?'} 分钟"
        )
    elif last_status in {"ok", "stopped"}:
        job_label = "空闲"
        job_hint = "当前未启用 Beat 轮询，可点「开始轮询」"
    else:
        job_label = "空闲"
        job_hint = "当前未启用轮询"

    note = (
        "当前为建议模式（DRY_RUN）：巡检只生成建议/模拟；"
        "超级管理员在消息里点「确认执行」会真实调零 TikTok 虚拟库存。"
        if dry_run
        else "LIVE：畅销紧急/强告警可自动调零；消息「确认执行」亦为真实调零。"
    )
    return ok(
        {
            "dry_run": dry_run,
            "dry_run_note": note,
            "cursors": cursors,
            "job": {
                "label": job_label,
                "hint": job_hint,
                "loop_alive": loop_alive,
                "controller_running": controller_running,
                "scheduler": scheduler,
                "loop_mode": loop_mode or None,
                "poll_interval_minutes": configured_interval,
                "last_start": last_start or None,
                "last_end": last_end or None,
                "last_status": last_status or None,
                "last_error": last_error or None,
                "last_duration_sec": last_duration or None,
                "stale_seconds": int(stale_seconds) if stale_seconds is not None else None,
                "celery_hint": controller.get("hint")
                or (
                    "celery -A multi_platform_project worker -l info --pool=solo ; "
                    "celery -A multi_platform_project beat -l info"
                ),
            },
        }
    )


@csrf_exempt
@require_http_methods(["POST"])
@require_login
@require_super_admin
def oversell_job_start(request):
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        body = {}
    minutes = body.get("minutes")
    try:
        from .tiktok_bridge import oversell_start_loop

        result = oversell_start_loop(float(minutes) if minutes is not None else None)
    except Exception as e:
        return fail(f"start failed: {e}", status=500)
    return ok(result)


@csrf_exempt
@require_http_methods(["POST"])
@require_login
@require_super_admin
def oversell_job_stop(_request):
    try:
        from .tiktok_bridge import oversell_stop_loop

        result = oversell_stop_loop()
    except Exception as e:
        return fail(f"stop failed: {e}", status=500)
    return ok(result)


def _serialize_stock_sync_job(job) -> dict:
    from oversell_app.models import StockSyncJob

    return {
        "id": job.id,
        "status": job.status,
        "phase": job.phase or "",
        "progress_pct": float(job.progress_pct or 0),
        "total_units": int(job.total_units or 0),
        "done_units": int(job.done_units or 0),
        "force": bool(job.force),
        "skip_replenish": bool(job.skip_replenish),
        "recompute": bool(job.recompute),
        "stock_source": getattr(job, "stock_source", None) or "langex",
        "trigger": job.trigger or "",
        "message": job.message or "",
        "error": job.error or "",
        "result": dict(job.result or {}),
        "cancel_requested": bool(job.cancel_requested),
        "created_by": job.created_by or "",
        "created_by_user_id": job.created_by_user_id,
        "celery_task_id": job.celery_task_id or "",
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "updated_at": job.updated_at.isoformat() if job.updated_at else None,
        "is_active": job.status in StockSyncJob.ACTIVE_STATUSES,
    }


@csrf_exempt
@require_http_methods(["POST"])
@require_login
@require_super_admin
def oversell_stock_sync(request):
    """
    手动强制拉取蓝舸全量库存（异步 Celery + 进度条）。

    仅同步本地基线并对「蓝舸真增量」打待补货标记；推 TikTok 请调用 pending_replenish/execute/。
    """
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        body = {}
    recompute = bool(body.get("recompute", True))

    try:
        from oversell_app.tasks import (
            STOCK_SYNC_LOCK_KEY,
            enqueue_stock_sync_job,
            mark_stale_stock_sync_jobs,
        )

        mark_stale_stock_sync_jobs()
        display = (
            getattr(request.user, "username", "")
            or str(getattr(request.user, "id", "") or "")
        )
        info = enqueue_stock_sync_job(
            force=True,
            skip_replenish=True,
            recompute=recompute,
            stock_source="langex",
            trigger="portal",
            created_by=str(display)[:64],
            created_by_user_id=int(getattr(request.user, "id", 0) or 0) or None,
            only_if_needed=False,
        )
        job = info.get("job")
        if info.get("enqueued") and job is not None:
            return ok(
                {
                    "async": True,
                    "job_id": job.id,
                    "job": _serialize_stock_sync_job(job),
                },
                status=202,
            )
        reason = str(info.get("reason") or "")
        if reason == "already_running" and job is not None:
            return fail(
                "已有蓝舸库存同步任务进行中，请勿重复提交",
                status=409,
                data={"job": _serialize_stock_sync_job(job)},
            )
        if reason == "lock_busy":
            from django.core.cache import cache

            return fail(
                f"后台库存同步占用中（lock={cache.get(STOCK_SYNC_LOCK_KEY)}），请稍后再试",
                status=409,
                data={"job": None, "reason": "stock_lock_busy"},
            )
        return fail(f"未能创建同步任务（{reason or 'unknown'}）", status=500)
    except Exception as e:
        return fail(f"蓝舸库存同步失败: {e}", status=500)


@csrf_exempt
@require_http_methods(["POST"])
@require_login
@require_super_admin
def oversell_stock_sync_lingxing(request):
    """手动拉取领星 OMS 三账号库存（异步 Celery + 进度条）。"""
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        body = {}
    recompute = bool(body.get("recompute", True))

    try:
        from oversell_app.tasks import (
            STOCK_SYNC_LOCK_KEY,
            enqueue_stock_sync_job,
            mark_stale_stock_sync_jobs,
        )

        mark_stale_stock_sync_jobs()
        display = (
            getattr(request.user, "username", "")
            or str(getattr(request.user, "id", "") or "")
        )
        info = enqueue_stock_sync_job(
            force=True,
            skip_replenish=True,
            recompute=recompute,
            stock_source="lingxing",
            trigger="portal_lingxing",
            created_by=str(display)[:64],
            created_by_user_id=int(getattr(request.user, "id", 0) or 0) or None,
            only_if_needed=False,
        )
        job = info.get("job")
        if info.get("enqueued") and job is not None:
            return ok(
                {
                    "async": True,
                    "job_id": job.id,
                    "job": _serialize_stock_sync_job(job),
                },
                status=202,
            )
        reason = str(info.get("reason") or "")
        if reason == "already_running" and job is not None:
            return fail(
                "已有库存同步任务进行中，请勿重复提交",
                status=409,
                data={"job": _serialize_stock_sync_job(job)},
            )
        if reason == "lock_busy":
            from django.core.cache import cache

            return fail(
                f"后台库存同步占用中（lock={cache.get(STOCK_SYNC_LOCK_KEY)}），请稍后再试",
                status=409,
                data={"job": None, "reason": "stock_lock_busy"},
            )
        return fail(f"未能创建同步任务（{reason or 'unknown'}）", status=500)
    except Exception as e:
        return fail(f"领星库存同步失败: {e}", status=500)


@csrf_exempt
@require_http_methods(["POST"])
@require_login
@require_super_admin
def oversell_stock_sync_xinhong(request):
    """手动拉取芯宏 WMS 库存（异步 Celery + 进度条）。"""
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        body = {}
    recompute = bool(body.get("recompute", True))

    try:
        from oversell_app.tasks import (
            STOCK_SYNC_LOCK_KEY,
            enqueue_stock_sync_job,
            mark_stale_stock_sync_jobs,
        )

        mark_stale_stock_sync_jobs()
        display = (
            getattr(request.user, "username", "")
            or str(getattr(request.user, "id", "") or "")
        )
        info = enqueue_stock_sync_job(
            force=True,
            skip_replenish=True,
            recompute=recompute,
            stock_source="xinhong",
            trigger="portal_xinhong",
            created_by=str(display)[:64],
            created_by_user_id=int(getattr(request.user, "id", 0) or 0) or None,
            only_if_needed=False,
        )
        job = info.get("job")
        if info.get("enqueued") and job is not None:
            return ok(
                {
                    "async": True,
                    "job_id": job.id,
                    "job": _serialize_stock_sync_job(job),
                },
                status=202,
            )
        reason = str(info.get("reason") or "")
        if reason == "already_running" and job is not None:
            return fail(
                "已有库存同步任务进行中，请勿重复提交",
                status=409,
                data={"job": _serialize_stock_sync_job(job)},
            )
        if reason == "lock_busy":
            from django.core.cache import cache

            return fail(
                f"后台库存同步占用中（lock={cache.get(STOCK_SYNC_LOCK_KEY)}），请稍后再试",
                status=409,
                data={"job": None, "reason": "stock_lock_busy"},
            )
        return fail(f"未能创建同步任务（{reason or 'unknown'}）", status=500)
    except Exception as e:
        return fail(f"芯宏库存同步失败: {e}", status=500)


@require_GET
@require_login
def oversell_stock_job_active(request):
    """当前进行中的蓝舸库存同步任务（无则 job=null）。"""
    from oversell_app.models import StockSyncJob
    from oversell_app.tasks import mark_stale_stock_sync_jobs

    mark_stale_stock_sync_jobs()
    job = (
        StockSyncJob.objects.filter(status__in=StockSyncJob.ACTIVE_STATUSES)
        .order_by("-id")
        .first()
    )
    return ok({"job": _serialize_stock_sync_job(job) if job else None})


@require_GET
@require_login
def oversell_stock_job_detail(request, job_id: int):
    from oversell_app.models import StockSyncJob

    job = StockSyncJob.objects.filter(pk=job_id).first()
    if job is None:
        return fail("job not found", status=404)
    return ok({"job": _serialize_stock_sync_job(job)})


@csrf_exempt
@require_http_methods(["POST"])
@require_login
@require_super_admin
def oversell_stock_job_cancel(request, job_id: int):
    """
    请求取消。若已在取消中，再次点击则强制标记结束并清锁（解救卡住的 UI）。
    """
    from django.core.cache import cache
    from django.utils import timezone
    from oversell_app.models import StockSyncJob
    from oversell_app.tasks import STOCK_SYNC_LOCK_KEY

    job = StockSyncJob.objects.filter(pk=job_id).first()
    if job is None:
        return fail("job not found", status=404)
    if job.status not in StockSyncJob.ACTIVE_STATUSES:
        return fail(f"任务已结束（{job.status}）", status=400)

    now = timezone.now()
    # 第二次取消 / 已请求取消：强制结束，避免一直停在「取消中」
    if job.cancel_requested:
        job.status = StockSyncJob.ST_CANCELLED
        job.phase = StockSyncJob.PHASE_DONE
        job.message = "已强制结束（二次取消）"
        job.finished_at = now
        job.updated_at = now
        job.save(
            update_fields=[
                "status",
                "phase",
                "message",
                "finished_at",
                "updated_at",
            ]
        )
        # 尽力清锁（若仍被本任务占用）
        holder = cache.get(STOCK_SYNC_LOCK_KEY)
        if holder and str(holder).startswith(f"stock:{job.id}:"):
            cache.delete(STOCK_SYNC_LOCK_KEY)
        return ok({"job": _serialize_stock_sync_job(job), "forced": True})

    job.cancel_requested = True
    job.message = "取消请求已提交，等待在飞步骤结束；若长时间不动可再点一次强制结束"
    job.updated_at = now
    job.save(update_fields=["cancel_requested", "message", "updated_at"])
    return ok({"job": _serialize_stock_sync_job(job), "forced": False})


@require_GET
@require_login
@require_super_admin
def oversell_pending_replenish_list(request):
    """待补货 SKU 清单（蓝舸真增量打标，未推 TikTok）。"""
    try:
        from oversell.replenish import count_pending_replenish, count_pending_replenish_eligible, list_pending_replenish_items

        try:
            limit = min(max(int(request.GET.get("limit") or 500), 1), 2000)
        except (TypeError, ValueError):
            limit = 500
        q = (request.GET.get("q") or "").strip()
        execute_filter = (request.GET.get("execute_filter") or "not_executed").strip().lower()
        if execute_filter not in ("not_executed", "executed", "all"):
            execute_filter = "not_executed"
        attempt_start = (
            request.GET.get("attempt_start") or request.GET.get("attempt_date") or ""
        ).strip()
        attempt_end = (request.GET.get("attempt_end") or attempt_start or "").strip()
        if execute_filter != "executed":
            attempt_start = ""
            attempt_end = ""
        items = list_pending_replenish_items(
            limit=limit,
            q=q,
            execute_filter=execute_filter,
            attempt_start=attempt_start,
            attempt_end=attempt_end,
        )
        total_all = count_pending_replenish(execute_filter="all")
        not_executed_all = count_pending_replenish(execute_filter="not_executed")
        executed_all = count_pending_replenish(execute_filter="executed")
        eligible_all = count_pending_replenish_eligible(execute_filter="all")
        eligible_not_executed_all = count_pending_replenish_eligible(
            execute_filter="not_executed"
        )
        eligible_executed_all = count_pending_replenish_eligible(execute_filter="executed")
        total = count_pending_replenish(
            q=q,
            execute_filter=execute_filter,
            attempt_start=attempt_start,
            attempt_end=attempt_end,
        )
        eligible_total = count_pending_replenish_eligible(
            q=q,
            execute_filter=execute_filter,
            attempt_start=attempt_start,
            attempt_end=attempt_end,
        )
        return ok({
            "total": total,
            "total_all": total_all,
            "not_executed_all": not_executed_all,
            "executed_all": executed_all,
            "eligible_total": eligible_total,
            "eligible_all": eligible_all,
            "eligible_not_executed_all": eligible_not_executed_all,
            "eligible_executed_all": eligible_executed_all,
            "items": items,
            "q": q or None,
            "execute_filter": execute_filter,
            "attempt_start": attempt_start or None,
            "attempt_end": attempt_end or None,
        })
    except Exception as e:
        return fail(f"读取待补货清单失败: {e}", status=500)


@require_GET
@require_login
@require_super_admin
def oversell_pending_replenish_history(request):
    """待补货执行历史（含已成功移除、人工清除；按 executed_at 倒序）。"""
    try:
        from oversell.replenish import list_pending_replenish_attempt_history

        q = (request.GET.get("q") or "").strip()
        try:
            limit = min(max(int(request.GET.get("limit") or 100), 1), 500)
        except (TypeError, ValueError):
            limit = 100
        try:
            offset = max(int(request.GET.get("offset") or 0), 0)
        except (TypeError, ValueError):
            offset = 0
        executed_start = (
            request.GET.get("executed_start")
            or request.GET.get("attempt_start")
            or request.GET.get("executed_date")
            or ""
        ).strip()
        executed_end = (
            request.GET.get("executed_end") or request.GET.get("attempt_end") or executed_start or ""
        ).strip()
        data = list_pending_replenish_attempt_history(
            q=q,
            limit=limit,
            offset=offset,
            executed_start=executed_start,
            executed_end=executed_end,
        )
        return ok(data)
    except Exception as e:
        return fail(f"读取待补货执行历史失败: {e}", status=500)


@require_GET
@require_login
@require_super_admin
def oversell_pending_replenish_detail(request):
    """待补 SKU 将推送的链接明细。"""
    local_sku = (request.GET.get("local_sku") or "").strip()
    if not local_sku:
        return fail("local_sku required", status=400)
    try:
        from oversell.replenish import list_pending_replenish_links

        data = list_pending_replenish_links(local_sku)
        if not data.get("ok"):
            return fail(str(data.get("error") or "not found"), status=404)
        return ok(data)
    except Exception as e:
        return fail(f"读取待补链接失败: {e}", status=500)


@csrf_exempt
@require_http_methods(["POST"])
@require_login
@require_super_admin
def oversell_pending_replenish_dismiss(request):
    """标记人工已补货：清除待补标记并抬升水位（不调 TikTok）。"""
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        body = {}
    all_pending = bool(body.get("all"))
    local_skus = body.get("local_skus")
    if local_skus is not None and not isinstance(local_skus, list):
        return fail("local_skus 须为数组", status=400)
    try:
        from oversell.replenish import dismiss_pending_replenish

        data = dismiss_pending_replenish(
            local_skus if isinstance(local_skus, list) else None,
            all_pending=all_pending,
        )
        if not data.get("ok"):
            return fail(str(data.get("error") or "dismiss failed"), status=400)
        return ok(data)
    except Exception as e:
        return fail(f"标记已补货失败: {e}", status=500)


@csrf_exempt
@require_http_methods(["POST"])
@require_login
@require_super_admin
def oversell_pending_replenish_execute(request):
    """异步执行待补货推送（仅 pending 标记且当前蓝舸仍达标的 SKU）。"""
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        body = {}
    local_skus = body.get("local_skus")
    if local_skus is not None and not isinstance(local_skus, list):
        return fail("local_skus 须为数组", status=400)
    execute_filter = (body.get("execute_filter") or "").strip().lower()
    if execute_filter and execute_filter not in ("not_executed", "executed", "all"):
        return fail("execute_filter 无效", status=400)
    scope_q = (body.get("q") or "").strip()
    attempt_start = (body.get("attempt_start") or body.get("attempt_date") or "").strip()
    attempt_end = (body.get("attempt_end") or attempt_start or "").strip()
    ef_for_attempt = (execute_filter or "not_executed").strip().lower()
    if ef_for_attempt != "executed":
        attempt_start = ""
        attempt_end = ""

    try:
        from oversell.replenish import list_pending_replenish_executable_skus
        from oversell_app.tasks import (
            STOCK_SYNC_LOCK_KEY,
            enqueue_pending_replenish_job,
            mark_stale_stock_sync_jobs,
        )

        mark_stale_stock_sync_jobs()
        resolved_skus: list[str] | None
        if isinstance(local_skus, list):
            resolved_skus = [str(s).strip() for s in local_skus if str(s).strip()]
        else:
            ef = execute_filter or "not_executed"
            resolved_skus = list_pending_replenish_executable_skus(
                q=scope_q,
                execute_filter=ef,
                attempt_start=attempt_start,
                attempt_end=attempt_end,
            )
        if not resolved_skus:
            return fail("当前筛选下没有可执行补货的 SKU", status=400)

        display = (
            getattr(request.user, "username", "")
            or str(getattr(request.user, "id", "") or "")
        )
        info = enqueue_pending_replenish_job(
            trigger="portal",
            created_by=str(display)[:64],
            created_by_user_id=int(getattr(request.user, "id", 0) or 0) or None,
            local_skus=resolved_skus,
            execute_filter=execute_filter or "not_executed",
            scope_q=scope_q or None,
        )
        job = info.get("job")
        reason = str(info.get("reason") or "")
        if info.get("enqueued") and job is not None:
            return ok(
                {
                    "async": True,
                    "job_id": job.id,
                    "job": _serialize_stock_sync_job(job),
                },
                status=202,
            )
        if reason == "no_pending":
            return fail("当前没有待补货 SKU", status=400)
        if reason == "already_running" and job is not None:
            return fail(
                "已有库存/补货任务进行中，请勿重复提交",
                status=409,
                data={"job": _serialize_stock_sync_job(job)},
            )
        if reason == "lock_busy":
            from django.core.cache import cache

            return fail(
                f"后台任务占用中（lock={cache.get(STOCK_SYNC_LOCK_KEY)}），请稍后再试",
                status=409,
            )
        return fail(f"未能创建补货任务（{reason or 'unknown'}）", status=500)
    except Exception as e:
        return fail(f"待补货推送失败: {e}", status=500)


@require_GET
@require_login
@require_super_admin
def oversell_rules(_request):
    """读取防超卖 / 销量标签可调配置（仅超管）。"""
    try:
        from . import tiktok_bridge  # noqa: F401
        from oversell.rule_settings import public_payload

        return ok(public_payload())
    except Exception as e:
        return fail(f"读取防超卖配置失败: {e}", status=500)


@csrf_exempt
@require_http_methods(["PUT", "POST"])
@require_login
@require_super_admin
def oversell_rules_update(request):
    """更新防超卖配置（仅超管）。保存后立即生效，下一轮巡检按新规则。"""
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        return fail("invalid JSON body", status=400)

    values = body.get("values") if isinstance(body.get("values"), dict) else body
    if not isinstance(values, dict):
        return fail("values 必须是对象", status=400)

    note = str(body.get("note") or "")
    profile = getattr(request.user, "operator_profile", None)
    updated_by = (
        (profile.display_name if profile and profile.display_name else "")
        or request.user.username
    )

    try:
        from . import tiktok_bridge  # noqa: F401
        from oversell.rule_settings import public_payload, save_values

        save_values(values, updated_by=updated_by, note=note)
        return ok(public_payload())
    except ValueError as e:
        return fail(str(e), status=400)
    except Exception as e:
        return fail(f"保存防超卖配置失败: {e}", status=500)


@require_GET
@require_login
@require_super_admin
def oversell_feishu_directory(_request):
    """飞书通讯录缓存状态（仅超管）。"""
    try:
        from . import tiktok_bridge  # noqa: F401
        from oversell.feishu_notify import is_directory_fresh
        from oversell.rule_settings import ensure_runtime_config
        from oversell_app.models import FeishuDirectoryCache

        ensure_runtime_config()
        cache = FeishuDirectoryCache.get_solo()
        return ok(
            {
                "user_count": int(cache.user_count or 0),
                "synced_at": cache.synced_at.isoformat() if cache.synced_at else None,
                "fresh": is_directory_fresh(),
                "last_error": cache.last_error or "",
                "scope_dept_count": int(cache.scope_dept_count or 0),
            }
        )
    except Exception as e:
        return fail(f"读取飞书通讯录缓存失败: {e}", status=500)


@csrf_exempt
@require_http_methods(["POST"])
@require_login
@require_super_admin
def oversell_feishu_directory_refresh(_request):
    """手动全量刷新飞书通讯录缓存（仅超管）。"""
    try:
        from . import tiktok_bridge  # noqa: F401
        from oversell.feishu_notify import ensure_feishu_directory_fresh
        from oversell.rule_settings import ensure_runtime_config, public_payload

        ensure_runtime_config()
        info = ensure_feishu_directory_fresh(force=True, verbose=True)
        payload = public_payload()
        return ok({"refresh": info, "feishu_directory": payload.get("feishu_directory")})
    except Exception as e:
        return fail(f"刷新飞书通讯录失败: {e}", status=500)


@require_GET
@require_login
@require_inventory_admin
def oversell_manual_zero_whitelist(_request):
    """库存调零白名单（超管/团队管理员）。"""
    try:
        from . import tiktok_bridge  # noqa: F401
        from oversell.manual_zero_whitelist import public_payload

        return ok(public_payload())
    except Exception as e:
        return fail(f"读取调零白名单失败: {e}", status=500)


@csrf_exempt
@require_http_methods(["POST"])
@require_login
@require_inventory_admin
def oversell_manual_zero_whitelist_update(request):
    """保存库存调零白名单（超管/团队管理员）。"""
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        return fail("invalid JSON body", status=400)

    raw_skus = body.get("skus")
    text = body.get("text")
    if raw_skus is None and text is None:
        return fail("请提供 skus 或 text", status=400)

    note = str(body.get("note") or "")
    profile = getattr(request.user, "operator_profile", None)
    updated_by = (
        (profile.display_name if profile and profile.display_name else "")
        or request.user.username
    )

    try:
        from . import tiktok_bridge  # noqa: F401
        from oversell.manual_zero_whitelist import parse_whitelist_input, save_whitelist_skus

        skus = (
            parse_whitelist_input(raw_skus)
            if raw_skus is not None
            else parse_whitelist_input(text)
        )
        return ok(save_whitelist_skus(skus, updated_by=updated_by, note=note))
    except ValueError as e:
        return fail(str(e), status=400)
    except Exception as e:
        return fail(f"保存调零白名单失败: {e}", status=500)


@require_GET
@require_login
def oversell_sku_links(request):
    """蓝舸本地 SKU 分页列表（默认不含链接明细，展开时再拉）。"""
    q = (request.GET.get("q") or "").strip()
    avail_zero = (request.GET.get("avail_zero") or "").strip() in {
        "1",
        "true",
        "yes",
    }
    include_links = (request.GET.get("include_links") or "").strip() in {
        "1",
        "true",
        "yes",
    }
    sort = (request.GET.get("sort") or "local_sku").strip()
    team = _sku_links_team(request, request.GET.get("team") or "")
    inv_cache = (request.GET.get("inv_cache") or "").strip().lower()
    inv_fetched_start = (request.GET.get("inv_fetched_start") or "").strip()
    inv_fetched_end = (request.GET.get("inv_fetched_end") or "").strip()
    inv_stale_hours = None
    if (request.GET.get("inv_stale_hours") or "").strip():
        try:
            inv_stale_hours = max(1, int(request.GET.get("inv_stale_hours") or 0))
        except ValueError:
            return fail("inv_stale_hours must be an integer", status=400)
    try:
        page = max(int(request.GET.get("page") or 1), 1)
    except ValueError:
        return fail("page must be an integer", status=400)
    try:
        page_size = min(max(int(request.GET.get("page_size") or 20), 1), 50)
    except ValueError:
        return fail("page_size must be an integer", status=400)
    try:
        from . import tiktok_bridge  # noqa: F401
        from oversell.sku_links import list_sku_link_groups, parse_sku_batch_param

        sku_batch = parse_sku_batch_param(request.GET.get("skus") or "")
        if not sku_batch:
            sku_batch = [
                s.strip()
                for s in request.GET.getlist("sku")
                if str(s or "").strip()
            ][:200]

        data = list_sku_link_groups(
            q=q,
            skus=sku_batch or None,
            avail_zero_only=avail_zero,
            page=page,
            page_size=page_size,
            include_links=include_links,
            sort=sort,
            team=team,
            allowed_shop_ids=_sku_links_allowed_shop_ids(request),
            inv_cache=inv_cache,
            inv_stale_hours=inv_stale_hours,
            inv_fetched_start=inv_fetched_start,
            inv_fetched_end=inv_fetched_end,
        )
        return ok(_attach_sku_links_auth(data, request, team=team))
    except Exception as e:
        return fail(f"读取 SKU 链接失败: {e}", status=500)


@require_GET
@require_login
def oversell_sku_links_by_product(request):
    """按 TikTok 商品 ID 反查关联的本地 SKU 及链接明细。"""
    product_id = (request.GET.get("product_id") or "").strip()
    team = _sku_links_team(request, request.GET.get("team") or "")
    if not product_id:
        return fail("product_id required", status=400)
    try:
        from . import tiktok_bridge  # noqa: F401
        from oversell.sku_links import lookup_sku_links_by_product_id

        data = lookup_sku_links_by_product_id(
            product_id,
            team=team,
            allowed_shop_ids=_sku_links_allowed_shop_ids(request),
        )
        return ok(_attach_sku_links_auth(data, request, team=team))
    except Exception as e:
        return fail(f"商品 ID 反查失败: {e}", status=500)


@require_GET
@require_login
def oversell_sku_links_plan_preview(request):
    """调库存前预览：可操作链接数 / 共同体剔除数。"""
    local_sku = (request.GET.get("local_sku") or "").strip()
    mode = (request.GET.get("mode") or "zero").strip().lower()
    if not local_sku:
        return fail("local_sku required", status=400)
    quantity = None
    raw_qty = (request.GET.get("quantity") or "").strip()
    if raw_qty:
        try:
            quantity = int(raw_qty)
        except ValueError:
            return fail("quantity must be an integer", status=400)
    keep_top_n = None
    raw_keep = (request.GET.get("keep_top_n") or "").strip()
    team = _sku_links_team(request, request.GET.get("team") or "")
    if raw_keep:
        try:
            keep_top_n = int(raw_keep)
        except ValueError:
            return fail("keep_top_n must be an integer", status=400)
    try:
        from . import tiktok_bridge  # noqa: F401
        from oversell.link_guard_audit import preview_local_sku_inventory_plan

        data = preview_local_sku_inventory_plan(
            local_sku,
            mode=mode,
            quantity=quantity,
            keep_top_n=keep_top_n,
            team=team,
        )
        if not data.get("ok"):
            return fail(str(data.get("error") or "preview failed"), status=400)
        return ok(_attach_sku_links_auth(data, request, team=team))
    except Exception as e:
        return fail(f"方案预览失败: {e}", status=500)


@csrf_exempt
@require_http_methods(["POST"])
@require_login
@require_inventory_admin
def oversell_sku_links_zero_simulate(request):
    """调零演练：展示将调整的链接清单，不修改线上库存。"""
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        return fail("invalid JSON body", status=400)

    local_skus: list[str] = []
    raw_list = body.get("local_skus")
    if isinstance(raw_list, list):
        local_skus.extend(str(x).strip() for x in raw_list if str(x).strip())
    raw_text = str(body.get("text") or "").strip()
    if raw_text:
        for line in raw_text.replace(",", "\n").splitlines():
            sku = line.strip()
            if sku:
                local_skus.append(sku)

    if not local_skus:
        return fail("请提供 local_skus 数组或 text 文本（每行一个 SKU）", status=400)
    if len(local_skus) > 500:
        return fail("单次最多演练 500 个 SKU", status=400)

    try:
        from . import tiktok_bridge  # noqa: F401
        from oversell.sku_links import simulate_zero_inventory_for_skus

        data = simulate_zero_inventory_for_skus(
            local_skus,
            require_empty_community=True,
            skip_already_zero=True,
        )
        if not data.get("ok"):
            return fail(str(data.get("error") or "simulate failed"), status=400)
        data["can_edit"] = True
        return ok(data)
    except Exception as e:
        return fail(f"调零演练失败: {e}", status=500)


@require_GET
@require_login
def oversell_sku_links_missing_shops(request):
    """单 SKU：系统绑定店相对商品目录的未上架店铺列表。"""
    local_sku = (request.GET.get("local_sku") or "").strip()
    team = _sku_links_team(request, request.GET.get("team") or "")
    if not local_sku:
        return fail("local_sku required", status=400)
    try:
        from . import tiktok_bridge  # noqa: F401
        from oversell.missing_shops import get_sku_missing_shops

        data = get_sku_missing_shops(
            local_sku,
            team=team,
            allowed_shop_ids=_sku_links_allowed_shop_ids(request),
        )
        if not data.get("ok"):
            return fail(str(data.get("error") or "查询未上架店铺失败"), status=400)
        return ok(_attach_sku_links_auth(data, request, team=team))
    except Exception as e:
        return fail(f"查询未上架店铺失败: {e}", status=500)


@require_GET
@require_login
def oversell_sku_links_detail(request):
    """展开单个本地 SKU：返回链接明细 + 库存缓存。"""
    local_sku = (request.GET.get("local_sku") or "").strip()
    team = _sku_links_team(request, request.GET.get("team") or "")
    if not local_sku:
        return fail("local_sku required", status=400)
    try:
        from . import tiktok_bridge  # noqa: F401
        from oversell.sku_links import get_sku_link_detail

        data = get_sku_link_detail(
            local_sku,
            team=team,
            allowed_shop_ids=_sku_links_allowed_shop_ids(request),
        )
        if not data:
            from oversell.sku_links import local_sku_visible_in_portal_list

            if not local_sku_visible_in_portal_list(local_sku, explicit_lookup=True):
                return fail(
                    "该 SKU 不在毛利配置的产品信息或产品管理中（可能是历史脏数据）",
                    status=404,
                )
            return fail("SKU 不存在或无库存快照", status=404)
        return ok(_attach_sku_links_auth(data, request, team=team))
    except Exception as e:
        return fail(f"读取 SKU 详情失败: {e}", status=500)


@csrf_exempt
@require_http_methods(["POST"])
@require_login
def oversell_sku_links_fetch_inventory(request):
    """展开 SKU 时拉取线上虚拟库存。"""
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        return fail("invalid JSON body", status=400)
    links = body.get("links")
    if not isinstance(links, list) or not links:
        return fail("links 必须是非空数组", status=400)
    try:
        from . import tiktok_bridge  # noqa: F401
        from oversell.sku_links import fetch_listing_inventories

        from oversell import config as oversell_cfg

        max_links = int(getattr(oversell_cfg, "INVENTORY_FETCH_MAX_LINKS", 10000) or 10000)
        max_links = max(1, min(max_links, 50000))
        raw_all = [x for x in links if isinstance(x, dict)]
        for row in raw_all:
            sid = str(row.get("shop_id") or "").strip()
            if sid and not shop_allowed(request.user, sid):
                return fail(f"无权操作店铺 {sid}", status=403)
        truncated = len(raw_all) > max_links
        raw = raw_all[:max_links]
        results = fetch_listing_inventories(raw)
        skipped_n = sum(1 for r in results if r.get("skipped"))
        return ok(
            {
                "items": results,
                "count": len(results),
                "requested": len(raw),
                "total_sent": len(raw_all),
                "truncated": truncated,
                "incomplete_skipped": skipped_n,
            }
        )
    except Exception as e:
        return fail(f"拉取库存失败: {e}", status=500)


@csrf_exempt
@require_http_methods(["POST"])
@require_login
@require_inventory_admin
def oversell_sku_links_update_inventory(request):
    """手动修改单条链接虚拟库存（超管/团队管理员；强制实改）。"""
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        return fail("invalid JSON body", status=400)
    shop_id = str(body.get("shop_id") or "").strip()
    product_id = str(body.get("product_id") or "").strip()
    sku_id = str(body.get("sku_id") or "").strip()
    try:
        quantity = int(body.get("quantity"))
    except (TypeError, ValueError):
        return fail("quantity 必须是整数", status=400)
    if quantity < 0:
        return fail("quantity 不能为负", status=400)
    if not shop_id or not product_id or not sku_id:
        return fail("shop_id / product_id / sku_id 必填", status=400)
    if not shop_allowed(request.user, shop_id):
        return fail("无权操作该店铺", status=403)
    try:
        from . import tiktok_bridge  # noqa: F401
        from oversell.sku_links import update_one_listing_inventory

        profile = getattr(request.user, "operator_profile", None)
        display = (
            (profile.display_name if profile and profile.display_name else "")
            or request.user.username
            or str(getattr(request.user, "id", "") or "")
        )
        result = update_one_listing_inventory(
            shop_id=shop_id,
            product_id=product_id,
            sku_id=sku_id,
            quantity=quantity,
            dry_run=False,
            log_meta={
                "trigger": "manual",
                "created_by": str(display)[:64],
                "created_by_user_id": int(getattr(request.user, "id", 0) or 0) or None,
            },
        )
        if not result.get("ok"):
            return fail(result.get("error") or "改库存失败", status=400)
        return ok(result)
    except Exception as e:
        return fail(f"改库存失败: {e}", status=500)


@csrf_exempt
@require_http_methods(["POST"])
@require_login
@require_inventory_admin
def oversell_sku_links_bulk_set_inventory(request):
    """单个本地 SKU：批量将该 SKU 下在售链接虚拟库存设为同一数量（超管/团队管理员；强制实改）。"""
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        return fail("invalid JSON body", status=400)
    local_sku = str(body.get("local_sku") or "").strip()
    source = str(body.get("source") or "").strip()
    team = _sku_links_team(request, str(body.get("team") or ""))
    try:
        quantity = int(body.get("quantity"))
    except (TypeError, ValueError):
        return fail("quantity 必须是整数", status=400)
    if quantity < 0:
        return fail("quantity 不能为负", status=400)
    if not local_sku:
        return fail("local_sku required", status=400)
    try:
        from . import tiktok_bridge  # noqa: F401
        from oversell.sku_links import bulk_set_inventory_for_local_sku

        profile = getattr(request.user, "operator_profile", None)
        display = (
            (profile.display_name if profile and profile.display_name else "")
            or request.user.username
            or str(getattr(request.user, "id", "") or "")
        )
        from oversell import config as oversell_cfg

        log_trigger = "pending_add_inv" if source == "pending_add_inv" else "manual"
        log_meta: dict = {
            "trigger": log_trigger,
            "created_by": str(display)[:64],
            "created_by_user_id": int(getattr(request.user, "id", 0) or 0) or None,
        }
        if log_trigger == "pending_add_inv":
            if not is_super_admin(request.user):
                return fail("待加库存清单仅超级管理员可执行", status=403)
            log_meta["combo_min_member_stock"] = int(
                getattr(oversell_cfg, "PENDING_ADD_INV_SKIP_REFRESH_LANGEX_MAX", 5) or 5
            )
        if team:
            log_meta["team"] = team
        result = bulk_set_inventory_for_local_sku(
            local_sku,
            quantity,
            dry_run=False,
            log_meta=log_meta,
        )
        from oversell.inventory_zero import inventory_adjust_terminal_ok

        if not inventory_adjust_terminal_ok(result):
            return fail(result.get("error") or result.get("note") or "加库存失败", status=400)
        return ok(result)
    except Exception as e:
        return fail(f"加库存失败: {e}", status=500)


@csrf_exempt
@require_http_methods(["POST"])
@require_login
@require_super_admin
def oversell_sku_links_zero_empty(request):
    """蓝舸共同体 avail≤0：关联链接一键调零（超管；异步 Celery）。"""
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        body = {}
    try:
        limit_skus = min(max(int(body.get("limit_skus") or 500), 1), 2000)
    except (TypeError, ValueError):
        limit_skus = 500
    try:
        from oversell_app.tasks import (
            enqueue_bulk_zero_links_job,
            mark_stale_bulk_zero_jobs,
        )

        mark_stale_bulk_zero_jobs()
        display = (
            getattr(request.user, "username", "")
            or str(getattr(request.user, "id", "") or "")
        )
        info = enqueue_bulk_zero_links_job(
            mode="empty",
            limit_skus=limit_skus,
            dry_run=False,
            trigger="portal",
            created_by=str(display)[:64],
            created_by_user_id=int(getattr(request.user, "id", 0) or 0) or None,
        )
        job = info.get("job")
        if not info.get("ok"):
            return fail(info.get("reason") or "enqueue failed", status=400)
        if job is None:
            return fail("enqueue failed: no job", status=409 if info.get("reason") == "lock_busy" else 500)
        return ok(
            {
                "async": True,
                "job_id": job.id,
                "job": _serialize_bulk_zero_job(job),
                "enqueued": bool(info.get("enqueued")),
                "reason": info.get("reason") or "",
            }
        )
    except Exception as e:
        return fail(f"一键调零失败: {e}", status=500)


@csrf_exempt
@require_http_methods(["POST"])
@require_login
@require_inventory_admin
def oversell_sku_links_zero_one(request):
    """单个本地 SKU 关联链接一键调零（超管/团队管理员；异步；要求共同体 avail≤10）。"""
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        return fail("invalid JSON body", status=400)
    local_sku = str(body.get("local_sku") or "").strip()
    if not local_sku:
        return fail("local_sku 必填", status=400)
    selected_links = None
    raw_links = body.get("links")
    if raw_links is not None:
        if not isinstance(raw_links, list):
            return fail("links 须为数组", status=400)
        selected_links = []
        for row in raw_links:
            if not isinstance(row, dict):
                continue
            sh = str(row.get("shop_id") or "").strip()
            pid = str(row.get("product_id") or "").strip()
            sid = str(row.get("sku_id") or "").strip()
            if sh and pid and sid:
                selected_links.append(
                    {"shop_id": sh, "product_id": pid, "sku_id": sid}
                )
        if not selected_links:
            return fail("请至少选择一条含完整 ID 的链接", status=400)
        for row in selected_links:
            if not shop_allowed(request.user, row["shop_id"]):
                return fail(f"无权操作店铺 {row['shop_id']}", status=403)
    try:
        from oversell_app.tasks import (
            enqueue_bulk_zero_links_job,
            mark_stale_bulk_zero_jobs,
        )

        mark_stale_bulk_zero_jobs()
        display = (
            getattr(request.user, "username", "")
            or str(getattr(request.user, "id", "") or "")
        )
        info = enqueue_bulk_zero_links_job(
            mode="one",
            local_sku=local_sku,
            dry_run=False,
            trigger="portal",
            created_by=str(display)[:64],
            created_by_user_id=int(getattr(request.user, "id", 0) or 0) or None,
            selected_links=selected_links,
        )
        job = info.get("job")
        if not info.get("ok"):
            return fail(info.get("reason") or "enqueue failed", status=400)
        if job is None:
            return fail(
                "enqueue failed: no job",
                status=409 if info.get("reason") == "lock_busy" else 500,
            )
        return ok(
            {
                "async": True,
                "job_id": job.id,
                "job": _serialize_bulk_zero_job(job),
                "enqueued": bool(info.get("enqueued")),
                "reason": info.get("reason") or "",
            }
        )
    except Exception as e:
        return fail(f"调零失败: {e}", status=500)


def _serialize_bulk_zero_job(job) -> dict:
    return {
        "id": job.id,
        "status": job.status,
        "phase": job.phase,
        "progress_pct": float(job.progress_pct or 0),
        "total_units": int(job.total_units or 0),
        "done_units": int(job.done_units or 0),
        "mode": job.mode or "",
        "local_sku": job.local_sku or "",
        "limit_skus": int(job.limit_skus or 0),
        "dry_run": bool(job.dry_run),
        "trigger": job.trigger or "",
        "message": job.message or "",
        "error": job.error or "",
        "result": job.result or {},
        "cancel_requested": bool(job.cancel_requested),
        "celery_task_id": job.celery_task_id or "",
        "created_by": job.created_by or "",
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "updated_at": job.updated_at.isoformat() if job.updated_at else None,
    }


@require_GET
@require_login
def oversell_bulk_zero_job_detail(request, job_id: int):
    from oversell_app.models import BulkZeroLinksJob
    from oversell_app.tasks import mark_stale_bulk_zero_jobs

    mark_stale_bulk_zero_jobs()
    job = BulkZeroLinksJob.objects.filter(pk=job_id).first()
    if job is None:
        return fail("job not found", status=404)
    return ok({"job": _serialize_bulk_zero_job(job)})


@require_GET
@require_login
def oversell_bulk_zero_job_active(_request):
    """当前进行中的零库存调零任务（用于页面续跑进度）。"""
    from oversell_app.models import BulkZeroLinksJob
    from oversell_app.tasks import mark_stale_bulk_zero_jobs

    mark_stale_bulk_zero_jobs()
    job = (
        BulkZeroLinksJob.objects.filter(status__in=BulkZeroLinksJob.ACTIVE_STATUSES)
        .order_by("-id")
        .first()
    )
    return ok({"job": _serialize_bulk_zero_job(job) if job else None})


def _serialize_pending_add_inv_job(job) -> dict:
    from oversell_app.tasks import _serialize_pending_add_inv_job as _ser

    return _ser(job)


def _latest_pending_add_inv_list() -> dict:
    from oversell_app.models import PendingAddInvDismiss, PendingAddInvScanJob

    dismissed = {
        str(x).strip()
        for x in PendingAddInvDismiss.objects.values_list("local_sku", flat=True)
        if str(x).strip()
    }
    job = (
        PendingAddInvScanJob.objects.filter(status=PendingAddInvScanJob.ST_SUCCEEDED)
        .order_by("-id")
        .first()
    )
    if job is None or not isinstance(job.result, dict):
        return {
            "items": [],
            "summary": None,
            "last_job": None,
            "dismissed_skus": sorted(dismissed),
        }
    raw_items = list(job.result.get("items") or [])
    items = [x for x in raw_items if str(x.get("local_sku") or "") not in dismissed]
    summary = dict(job.result.get("summary") or {})
    summary["visible_zero_link_skus"] = len(items)
    summary["visible_zero_links"] = sum(int(x.get("zero_link_count") or 0) for x in items)
    return {
        "items": items,
        "summary": summary,
        "last_job": _serialize_pending_add_inv_job(job),
        "dismissed_skus": sorted(dismissed),
    }


@require_GET
@require_login
@require_super_admin
def oversell_pending_add_inv_list(_request):
    """最近一次成功的待加库存扫描结果（剔除已忽略 SKU）。"""
    try:
        from oversell_app.tasks import mark_stale_pending_add_inv_jobs

        mark_stale_pending_add_inv_jobs()
        return ok(_latest_pending_add_inv_list())
    except Exception as e:
        err = str(e)
        if "oversell_pending_add_inv" in err or "doesn't exist" in err.lower():
            return fail(
                "待加库存功能尚未初始化，请在后端执行：python manage.py migrate oversell_app",
                status=503,
            )
        return fail(f"加载清单失败: {err}", status=500)


@require_GET
@require_login
@require_super_admin
def oversell_pending_add_inv_detail(request):
    local_sku = str(request.GET.get("local_sku") or "").strip()
    if not local_sku:
        return fail("local_sku required", status=400)
    try:
        from . import tiktok_bridge  # noqa: F401
        from oversell.pending_add_inventory import pending_add_inv_detail

        return ok(pending_add_inv_detail(local_sku))
    except Exception as e:
        return fail(f"加载详情失败: {e}", status=500)


@csrf_exempt
@require_http_methods(["POST"])
@require_login
@require_super_admin
def oversell_pending_add_inv_scan(request):
    """触发异步扫描：蓝舸有库存 + 线上缓存为 0 的链接。"""
    try:
        from oversell_app.tasks import enqueue_pending_add_inv_scan_job

        profile = getattr(request.user, "operator_profile", None)
        display = (
            (profile.display_name if profile and profile.display_name else "")
            or request.user.username
            or str(getattr(request.user, "id", "") or "")
        )
        info = enqueue_pending_add_inv_scan_job(
            trigger="portal",
            created_by=str(display)[:64],
            created_by_user_id=int(getattr(request.user, "id", 0) or 0) or None,
        )
        return ok(info)
    except Exception as e:
        return fail(f"提交扫描失败: {e}", status=500)


@require_GET
@require_login
@require_super_admin
def oversell_pending_add_inv_job_active(_request):
    from oversell_app.models import PendingAddInvScanJob
    from oversell_app.tasks import mark_stale_pending_add_inv_jobs

    mark_stale_pending_add_inv_jobs()
    job = (
        PendingAddInvScanJob.objects.filter(
            status__in=PendingAddInvScanJob.ACTIVE_STATUSES
        )
        .order_by("-id")
        .first()
    )
    return ok({"job": _serialize_pending_add_inv_job(job) if job else None})


@require_GET
@require_login
@require_super_admin
def oversell_pending_add_inv_job_detail(_request, job_id: int):
    from oversell_app.models import PendingAddInvScanJob
    from oversell_app.tasks import mark_stale_pending_add_inv_jobs

    mark_stale_pending_add_inv_jobs()
    job = PendingAddInvScanJob.objects.filter(pk=job_id).first()
    if job is None:
        return fail("job not found", status=404)
    return ok({"job": _serialize_pending_add_inv_job(job)})


@csrf_exempt
@require_http_methods(["POST"])
@require_login
@require_super_admin
def oversell_pending_add_inv_job_cancel(request, job_id: int):
    """请求取消待加库存任务（刷新库存 / 分析阶段均可；再次点击可强制结束）。"""
    from django.core.cache import cache
    from django.utils import timezone
    from oversell_app.models import PendingAddInvScanJob
    from oversell_app.tasks import PENDING_ADD_INV_LOCK_KEY

    job = PendingAddInvScanJob.objects.filter(pk=job_id).first()
    if job is None:
        return fail("job not found", status=404)
    if job.status not in PendingAddInvScanJob.ACTIVE_STATUSES:
        return fail(f"任务已结束（{job.status}）", status=400)

    now = timezone.now()
    if job.cancel_requested:
        job.status = PendingAddInvScanJob.ST_CANCELLED
        job.phase = PendingAddInvScanJob.PHASE_DONE
        job.message = "已强制结束（二次取消）"
        job.finished_at = now
        job.updated_at = now
        job.save(
            update_fields=[
                "status",
                "phase",
                "message",
                "finished_at",
                "updated_at",
            ]
        )
        cache.delete(PENDING_ADD_INV_LOCK_KEY)
        return ok({"job": _serialize_pending_add_inv_job(job), "forced": True})

    phase_hint = (
        "等待当前批次刷新完成…"
        if job.phase == PendingAddInvScanJob.PHASE_REFRESH
        else "等待当前步骤结束…"
    )
    job.cancel_requested = True
    job.message = f"取消请求已提交，{phase_hint}"
    job.updated_at = now
    job.save(update_fields=["cancel_requested", "message", "updated_at"])
    return ok({"job": _serialize_pending_add_inv_job(job), "forced": False})


@csrf_exempt
@require_http_methods(["POST"])
@require_login
@require_super_admin
def oversell_pending_add_inv_dismiss(request):
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        return fail("invalid JSON body", status=400)
    local_sku = str(body.get("local_sku") or "").strip()
    if not local_sku:
        return fail("local_sku required", status=400)
    from oversell_app.models import PendingAddInvDismiss

    profile = getattr(request.user, "operator_profile", None)
    display = (
        (profile.display_name if profile and profile.display_name else "")
        or request.user.username
        or ""
    )
    PendingAddInvDismiss.objects.update_or_create(
        local_sku=local_sku,
        defaults={
            "note": str(body.get("note") or "")[:256],
            "created_by": str(display)[:64],
            "created_by_user_id": int(getattr(request.user, "id", 0) or 0) or None,
        },
    )
    return ok({"local_sku": local_sku, "dismissed": True})


@csrf_exempt
@require_http_methods(["POST"])
@require_login
@require_super_admin
def oversell_pending_add_inv_restore(request):
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        return fail("invalid JSON body", status=400)
    local_sku = str(body.get("local_sku") or "").strip()
    if not local_sku:
        return fail("local_sku required", status=400)
    from oversell_app.models import PendingAddInvDismiss

    PendingAddInvDismiss.objects.filter(local_sku=local_sku).delete()
    return ok({"local_sku": local_sku, "dismissed": False})


@require_GET
@require_login
def shops_list(request):
    platform = (request.GET.get("platform") or "tiktok").strip()
    qs = Shop.objects.filter(enabled=True)
    if platform:
        qs = qs.filter(platform=platform)
    # 运营仅绑定店；超管/财务全部
    ids = visible_shop_ids(request.user)
    if ids is not None:
        qs = qs.filter(shop_id__in=ids)
    qs = qs.order_by("shop_id")
    items = [
        {
            "shop_id": s.shop_id,
            "platform": s.platform,
            "name": s.name or s.shop_id,
            "team": s.team or "",
            "team_label": s.team_label(),
            "timezone_offset_hours": s.timezone_offset_hours,
        }
        for s in qs
    ]
    return ok(
        {
            "items": items,
            "count": len(items),
            "can_view_all_shops": can_view_all_shops(request.user),
        }
    )


def _apply_profit_team_filter(qs, team: str):
    """按店铺团队（hongge / liping）收窄毛利计算记录。"""
    team = (team or "").strip()
    if team not in {Shop.TEAM_HONGGE, Shop.TEAM_LIPING}:
        return qs
    shop_ids = list(
        Shop.objects.filter(enabled=True, team=team).values_list("shop_id", flat=True)
    )
    if not shop_ids:
        return qs.none()
    return qs.filter(shop_id__in=shop_ids)


def _profit_date_filters(qs, start: str, end: str):
    if start:
        qs = qs.filter(create_date__gte=start)
    if end:
        qs = qs.filter(create_date__lte=end)
    return qs


def _serialize_profit_run(r: ProfitComputeRun, shop_name: str | None = None) -> dict:
    return {
        "kind": "single",
        "id": r.id,
        "portal_job_id": r.portal_job_id,
        "shop_id": r.shop_id,
        "shop_name": shop_name or r.shop_id,
        "start_date": r.start_date,
        "end_date": r.end_date,
        "order_count": r.order_count,
        "active_order_count": r.active_order_count,
        "cancelled_count": r.cancelled_count,
        "profit_sum": r.profit_sum,
        "sales_sum": r.sales_sum,
        "avg_profit": (
            round(r.profit_sum / r.active_order_count, 4)
            if r.active_order_count
            else 0.0
        ),
        "source": r.source,
        "trigger": getattr(r, "trigger", "") or "",
        "calc_version": r.calc_version,
        "computed_at": r.computed_at.isoformat() if r.computed_at else None,
        "updated_at": r.updated_at.isoformat() if r.updated_at else None,
    }


def _serialize_profit_order_full(r: ProfitOrder) -> dict:
    from . import tiktok_bridge  # noqa: F401 — script/tiktok on path
    from tk_open_api_orders import map_open_api_status

    data = {
        "order_id": r.order_id,
        "shop_id": r.shop_id,
        "seller_sku": r.seller_sku,
        "local_sku": r.local_sku,
        "cost_parts": getattr(r, "cost_parts", "") or "",
        "qty": r.qty,
        "status": map_open_api_status(r.status),
        "langex_pack_state": getattr(r, "langex_pack_state", "") or "",
        "create_time": r.create_time,
        "create_date": r.create_date,
        "tracking_id": r.tracking_id,
        "product_name": r.product_name,
        "warehouse": r.warehouse,
        "origin_sale_price_mxn": r.origin_sale_price_mxn,
        "seller_discount_mxn": r.seller_discount_mxn,
        "net_sales_mxn": r.net_sales_mxn,
        "sales": r.sales,
        "refund": r.refund,
        "platform_commission": r.platform_commission,
        "influencer_commission": r.influencer_commission,
        "influencer_ad_commission": r.influencer_ad_commission,
        "last_mile_fee": r.last_mile_fee,
        "last_mile_extra_fee": r.last_mile_extra_fee,
        "iva_tax": r.iva_tax,
        "isr_tax": r.isr_tax,
        "platform_net_receipt": r.platform_net_receipt,
        "ad_fee": r.ad_fee,
        "warehouse_op_fee": r.warehouse_op_fee,
        "warehouse_storage_fee": r.warehouse_storage_fee,
        "purchase_cost_total": r.purchase_cost_total,
        "headway_cost_total": r.headway_cost_total,
        "gross_profit": r.gross_profit,
        "calc_version": r.calc_version,
        "computed_at": r.computed_at.isoformat() if r.computed_at else None,
    }
    return _apply_profit_display_amounts(
        data, counted=_profit_order_counts_toward_totals(r)
    )


def _expand_profit_items_for_display(items: list[dict]) -> list[dict]:
    try:
        from profit.order_display import expand_profit_order_rows_batch

        return expand_profit_order_rows_batch(items)
    except Exception:
        return items


PROFIT_EXPORT_COLUMNS = [
    ("create_date", "日期"),
    ("order_id", "订单号"),
    ("seller_sku", "Seller SKU"),
    ("local_sku", "Local SKU"),
    ("qty", "数量"),
    ("status", "TK状态"),
    ("langex_pack_state", "出库状态"),
    ("tracking_id", "Tracking"),
    ("product_name", "商品名"),
    ("warehouse", "仓库"),
    ("origin_sale_price_mxn", "原价MXN"),
    ("seller_discount_mxn", "卖家折扣MXN"),
    ("net_sales_mxn", "净销售MXN"),
    ("sales", "销售额"),
    ("refund", "退款"),
    ("platform_commission", "平台佣金"),
    ("influencer_commission", "达人佣金"),
    ("influencer_ad_commission", "达人广告佣金"),
    ("last_mile_fee", "尾程"),
    ("last_mile_extra_fee", "尾程额外"),
    ("iva_tax", "IVA"),
    ("isr_tax", "ISR"),
    ("platform_net_receipt", "平台净入账"),
    ("ad_fee", "广告费"),
    ("warehouse_op_fee", "仓操作费"),
    ("warehouse_storage_fee", "仓储能费"),
    ("purchase_unit_cny", "单个采购"),
    ("headway_unit_cny", "单头程"),
    ("purchase_cost_total", "采购成本"),
    ("headway_cost_total", "头程成本"),
    ("gross_profit", "毛利"),
]


def _profit_run_workbook(run: ProfitComputeRun):
    from openpyxl import Workbook

    qs = ProfitOrder.objects.filter(shop_id=run.shop_id).order_by(
        "-create_date", "-order_id"
    )
    qs = _profit_date_filters(qs, run.start_date, run.end_date)

    wb = Workbook()
    ws = wb.active
    ws.title = "毛利明细"
    ws.append([label for _, label in PROFIT_EXPORT_COLUMNS])
    for r in qs.iterator(chunk_size=500):
        row = _serialize_profit_order_full(r)
        for expanded in _expand_profit_items_for_display([row]):
            ws.append([expanded.get(key) for key, _ in PROFIT_EXPORT_COLUMNS])

    ws2 = wb.create_sheet("汇总")
    stats = qs.aggregate(
        order_count=Count("id"),
        profit_sum=_sum_profit_counted(),
        sales_sum=_sum_sales_counted(),
        cancelled_count=Count("id", filter=Q(status__in=CANCELLED_STATUSES)),
        counted_order_count=Count("id", filter=_langex_ordered_q()),
    )
    ws2.append(["店铺", run.shop_id])
    ws2.append(["开始日期", run.start_date])
    ws2.append(["结束日期", run.end_date])
    ws2.append(["订单数", int(stats["order_count"] or 0)])
    ws2.append(["取消单", int(stats["cancelled_count"] or 0)])
    ws2.append(["净销售合计", float(stats["sales_sum"] or 0)])
    ws2.append(["毛利合计", float(stats["profit_sum"] or 0)])
    ws2.append(["计算时间", run.computed_at.isoformat() if run.computed_at else ""])
    return wb


def _profit_run_export_filename(run: ProfitComputeRun) -> str:
    return f"profit_{run.shop_id}_{run.start_date}_{run.end_date}.xlsx"


def _profit_runs_merged_workbook(runs: list[ProfitComputeRun]):
    """
    多店/多次计算合并为一张 Excel：
    - 毛利明细：各 run 按各自区间拼在一起，首列加店铺
    - 店铺汇总：每店一行 + 合计
    """
    from openpyxl import Workbook

    names = {
        s.shop_id: (s.name or s.shop_id)
        for s in Shop.objects.filter(shop_id__in={r.shop_id for r in runs})
    }
    merge_cols = [
        ("shop_id", "店铺ID"),
        ("shop_name", "店铺名"),
        ("run_start", "计算起"),
        ("run_end", "计算止"),
        *PROFIT_EXPORT_COLUMNS,
    ]

    wb = Workbook()
    ws = wb.active
    ws.title = "毛利明细"
    ws.append([label for _, label in merge_cols])

    shop_stats: list[dict] = []
    for run in runs:
        qs = ProfitOrder.objects.filter(shop_id=run.shop_id).order_by(
            "-create_date", "-order_id"
        )
        qs = _profit_date_filters(qs, run.start_date, run.end_date)
        shop_name = names.get(run.shop_id, run.shop_id)
        stats = qs.aggregate(
            order_count=Count("id"),
            profit_sum=_sum_profit_counted(),
            sales_sum=_sum_sales_counted(),
            cancelled_count=Count("id", filter=Q(status__in=CANCELLED_STATUSES)),
            counted_order_count=Count("id", filter=_langex_ordered_q()),
        )
        shop_stats.append(
            {
                "shop_id": run.shop_id,
                "shop_name": shop_name,
                "start_date": run.start_date,
                "end_date": run.end_date,
                "order_count": int(stats["order_count"] or 0),
                "cancelled_count": int(stats["cancelled_count"] or 0),
                "sales_sum": float(stats["sales_sum"] or 0),
                "profit_sum": float(stats["profit_sum"] or 0),
            }
        )
        for r in qs.iterator(chunk_size=500):
            row = _serialize_profit_order_full(r)
            row["shop_name"] = shop_name
            row["run_start"] = run.start_date
            row["run_end"] = run.end_date
            for expanded in _expand_profit_items_for_display([row]):
                ws.append([expanded.get(key) for key, _ in merge_cols])

    ws2 = wb.create_sheet("店铺汇总")
    ws2.append(
        [
            "店铺ID",
            "店铺名",
            "计算起",
            "计算止",
            "订单数",
            "取消单",
            "净销售合计",
            "毛利合计",
        ]
    )
    total_orders = 0
    total_cancelled = 0
    total_sales = 0.0
    total_profit = 0.0
    for s in shop_stats:
        ws2.append(
            [
                s["shop_id"],
                s["shop_name"],
                s["start_date"],
                s["end_date"],
                s["order_count"],
                s["cancelled_count"],
                s["sales_sum"],
                s["profit_sum"],
            ]
        )
        total_orders += s["order_count"]
        total_cancelled += s["cancelled_count"]
        total_sales += s["sales_sum"]
        total_profit += s["profit_sum"]
    ws2.append([])
    ws2.append(
        [
            "合计",
            f"{len(shop_stats)} 店",
            "",
            "",
            total_orders,
            total_cancelled,
            round(total_sales, 4),
            round(total_profit, 4),
        ]
    )
    return wb


def _resolve_export_runs(
    request,
    body: dict,
    *,
    min_count: int = 1,
    max_count: int | None = None,
):
    """从 body.run_ids 或筛选条件解析可导出的计算记录。max_count 为 None 时不限制条数。"""
    raw_ids = body.get("run_ids") or []
    run_ids: list[int] = []
    for x in raw_ids:
        try:
            run_ids.append(int(x))
        except (TypeError, ValueError):
            continue

    allowed = visible_shop_ids(request.user)
    if run_ids:
        qs = ProfitComputeRun.objects.filter(pk__in=run_ids)
        if allowed is not None:
            qs = qs.filter(shop_id__in=allowed) if allowed else qs.none()
        # 保持勾选顺序（按传入 id 顺序）
        by_id = {r.id: r for r in qs}
        runs = [by_id[i] for i in run_ids if i in by_id]
    else:
        shop_id = str(body.get("shop_id") or "").strip()
        range_start = str(body.get("start") or "").strip()
        range_end = str(body.get("end") or "").strip()
        qs = ProfitComputeRun.objects.all()
        if allowed is not None:
            qs = qs.filter(shop_id__in=allowed) if allowed else qs.none()
        trigger = str(body.get("trigger") or "portal").strip().lower()
        if trigger and trigger != "all":
            qs = qs.filter(trigger=trigger)
        if shop_id:
            if not shop_allowed(request.user, shop_id):
                return None, "无权导出该店铺"
            qs = qs.filter(shop_id=shop_id)
        team = str(body.get("team") or "").strip()
        qs = _apply_profit_team_filter(qs, team)
        if range_start:
            qs = qs.filter(start_date__gte=range_start)
        if range_end:
            qs = qs.filter(start_date__lte=range_end)
        computed_start = str(
            body.get("computed_start") or body.get("computed_from") or ""
        ).strip()
        computed_end = str(
            body.get("computed_end") or body.get("computed_to") or ""
        ).strip()
        qs = _apply_computed_at_day_filter(
            qs, computed_start=computed_start, computed_end=computed_end
        )
        qs = qs.order_by("-computed_at", "-id")
        runs = list(qs[:max_count] if max_count is not None else qs)

    if len(runs) < min_count:
        return None, f"请至少选择 {min_count} 条计算记录"
    if max_count is not None and len(runs) > max_count:
        return None, f"最多合并 {max_count} 条"
    return runs, None


def _profit_multi_portal_job_ids():
    from oversell_app.models import ProfitJob

    return list(
        ProfitJob.objects.filter(total_shops__gt=1).values_list("id", flat=True)
    )


def _profit_job_shop_ids(job) -> list[str]:
    shop_ids: list[str] = []
    for row in list(job.shop_results or []):
        if isinstance(row, dict) and row.get("ok") is not False:
            sid = str(row.get("shop_id") or "").strip()
            if sid:
                shop_ids.append(sid)
    if not shop_ids:
        shop_ids = [str(s).strip() for s in (job.shop_ids or []) if str(s).strip()]
    return shop_ids


def _apply_exclude_multi_job_member_runs(qs):
    """单店列表中隐藏属于「全店并发」任务的 per-shop run（含无 portal_job_id 的旧数据）。"""
    from django.db.models import Q

    from oversell_app.models import ProfitJob

    multi_ids = _profit_multi_portal_job_ids()
    if multi_ids:
        qs = qs.exclude(portal_job_id__in=multi_ids)
    clauses: list[Q] = []
    jobs = (
        ProfitJob.objects.filter(total_shops__gt=1)
        .exclude(status__in=ProfitJob.ACTIVE_STATUSES)
        .only("start_date", "end_date", "shop_ids", "shop_results")
    )
    for job in jobs:
        sids = _profit_job_shop_ids(job)
        if not sids:
            continue
        clauses.append(
            Q(
                start_date=job.start_date,
                end_date=job.end_date,
                shop_id__in=sids,
            )
        )
    if clauses:
        combined = clauses[0]
        for c in clauses[1:]:
            combined |= c
        qs = qs.exclude(combined)
    return qs


def _profit_batch_runs_for_job(job) -> tuple[list[ProfitComputeRun], list[int]]:
    runs = list(
        ProfitComputeRun.objects.filter(portal_job_id=int(job.id)).order_by("shop_id")
    )
    if runs:
        return runs, [r.id for r in runs]
    shop_ids = _profit_job_shop_ids(job)
    runs = _latest_portal_runs_for_shops(shop_ids, job.start_date, job.end_date)
    return runs, [r.id for r in runs]


def _serialize_profit_batch_job(job) -> dict:
    from oversell_app.models import ProfitJob

    runs, run_ids = _profit_batch_runs_for_job(job)
    order_count = sum(int(r.order_count or 0) for r in runs)
    active_order_count = sum(int(r.active_order_count or 0) for r in runs)
    cancelled_count = sum(int(r.cancelled_count or 0) for r in runs)
    profit_sum = round(sum(float(r.profit_sum or 0) for r in runs), 4)
    sales_sum = round(sum(float(r.sales_sum or 0) for r in runs), 4)
    computed_at = job.finished_at or job.updated_at or job.created_at
    shop_n = int(job.done_shops or 0) or int(job.total_shops or 0) or len(runs)
    return {
        "kind": "batch",
        "id": -int(job.id),
        "portal_job_id": int(job.id),
        "shop_id": "__batch__",
        "shop_name": f"全店并发 · {shop_n} 店",
        "start_date": job.start_date,
        "end_date": job.end_date,
        "order_count": order_count,
        "active_order_count": active_order_count,
        "cancelled_count": cancelled_count,
        "profit_sum": profit_sum,
        "sales_sum": sales_sum,
        "avg_profit": (
            round(profit_sum / active_order_count, 4) if active_order_count else 0.0
        ),
        "source": "portal",
        "trigger": ProfitComputeRun.TRIGGER_PORTAL,
        "calc_version": "",
        "computed_at": computed_at.isoformat() if computed_at else None,
        "updated_at": job.updated_at.isoformat() if job.updated_at else None,
        "run_ids": run_ids,
        "shop_count": shop_n,
        "job_status": job.status,
    }


def _profit_batch_jobs_queryset(request):
    from oversell_app.models import ProfitJob

    qs = ProfitJob.objects.filter(total_shops__gt=1).exclude(
        status__in=ProfitJob.ACTIVE_STATUSES
    )
    if not can_view_all_shops(request.user):
        qs = qs.filter(created_by_user_id=getattr(request.user, "id", None))
    return qs


def _profit_runs_merged_list(
    request,
    *,
    single_qs,
    page: int,
    page_size: int,
    batch_extra_filter=None,
) -> dict:
    """单店 run + 全店 batch 任务合并排序分页。"""
    single_qs = _apply_exclude_multi_job_member_runs(single_qs)
    single_rows = list(single_qs[:5000])
    names = {
        s.shop_id: (s.name or s.shop_id)
        for s in Shop.objects.filter(shop_id__in={r.shop_id for r in single_rows})
    }
    single_items = [
        _serialize_profit_run(r, names.get(r.shop_id)) for r in single_rows
    ]

    jq = _profit_batch_jobs_queryset(request)
    if batch_extra_filter:
        jq = batch_extra_filter(jq)
    batch_items = [_serialize_profit_batch_job(j) for j in jq[:500]]
    combined = single_items + batch_items
    combined.sort(
        key=lambda x: str(x.get("computed_at") or ""),
        reverse=True,
    )
    total = len(combined)
    total_pages = max(1, (total + page_size - 1) // page_size) if total else 1
    if page > total_pages:
        page = total_pages
    offset = (page - 1) * page_size
    page_items = combined[offset : offset + page_size]
    return {
        "items": page_items,
        "count": len(page_items),
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
    }


@require_GET
@require_login
def profit_runs(request):
    """毛利计算区间列表（运营仅自己店；超管/财务全店）。"""
    shop_id = (request.GET.get("shop_id") or "").strip()
    compute_scope = (request.GET.get("compute_scope") or "all").strip().lower()
    if compute_scope not in ("all", "single", "multi"):
        compute_scope = "all"
    team = (request.GET.get("team") or "").strip()
    range_start = (request.GET.get("start") or request.GET.get("range_start") or "").strip()
    range_end = (request.GET.get("end") or request.GET.get("range_end") or "").strip()
    try:
        page = max(int(request.GET.get("page") or 1), 1)
    except ValueError:
        return fail("page must be an integer", status=400)
    try:
        page_size = min(max(int(request.GET.get("page_size") or 20), 1), 100)
    except ValueError:
        return fail("page_size must be an integer", status=400)

    qs = ProfitComputeRun.objects.all()
    allowed = visible_shop_ids(request.user)
    if allowed is not None:
        if not allowed:
            qs = qs.none()
        else:
            qs = qs.filter(shop_id__in=allowed)
    # 默认只展示门户「计算毛利」记录；?trigger=all|realtime|portal 可覆盖
    trigger = (request.GET.get("trigger") or "portal").strip().lower()
    if trigger and trigger != "all":
        qs = qs.filter(trigger=trigger)
    if shop_id:
        if not shop_allowed(request.user, shop_id):
            return fail("无权查看该店铺", status=403)
        qs = qs.filter(shop_id=shop_id)
    qs = _apply_profit_team_filter(qs, team)
    # 筛选日期按墨西哥今日钳制（不可选未来日）
    today_mx = _mexico_today_str()
    if range_start and range_start > today_mx:
        range_start = today_mx
    if range_end and range_end > today_mx:
        range_end = today_mx
    if range_start and range_end and range_start > range_end:
        range_start = range_end
    # 计算区间与筛选日期有交集：run.end >= filter_start AND run.start <= filter_end
    # 核算区间：按「起始日」落在筛选范围内（避免区间相交误匹配）
    if range_start:
        qs = qs.filter(start_date__gte=range_start)
    if range_end:
        qs = qs.filter(start_date__lte=range_end)
    # 计算时间：按北京日历日（与列表「计算时间」展示一致）
    computed_start = (
        request.GET.get("computed_start")
        or request.GET.get("computed_from")
        or ""
    ).strip()
    computed_end = (
        request.GET.get("computed_end") or request.GET.get("computed_to") or ""
    ).strip()
    qs = _apply_computed_at_day_filter(
        qs, computed_start=computed_start, computed_end=computed_end
    )

    def _batch_date_filter(jq):
        if range_start:
            jq = jq.filter(start_date__gte=range_start)
        if range_end:
            jq = jq.filter(start_date__lte=range_end)
        if computed_start or computed_end:
            jq = _apply_computed_at_day_filter(
                jq,
                computed_start=computed_start,
                computed_end=computed_end,
                field="finished_at",
            )
        return jq.order_by("-finished_at", "-id")

    if compute_scope == "multi":
        jq = _batch_date_filter(_profit_batch_jobs_queryset(request))
        total = jq.count()
        total_pages = max(1, (total + page_size - 1) // page_size) if total else 1
        if page > total_pages:
            page = total_pages
        offset = (page - 1) * page_size
        jobs = list(jq[offset : offset + page_size])
        return ok(
            {
                "items": [_serialize_profit_batch_job(j) for j in jobs],
                "count": len(jobs),
                "total": total,
                "page": page,
                "page_size": page_size,
                "total_pages": total_pages,
                "compute_scope": compute_scope,
                "can_view_all_shops": can_view_all_shops(request.user),
            }
        )

    if compute_scope == "all":
        payload = _profit_runs_merged_list(
            request,
            single_qs=qs.order_by("-computed_at", "-id"),
            page=page,
            page_size=page_size,
            batch_extra_filter=_batch_date_filter,
        )
        return ok(
            {
                **payload,
                "compute_scope": compute_scope,
                "can_view_all_shops": can_view_all_shops(request.user),
            }
        )

    qs = _apply_exclude_multi_job_member_runs(qs).order_by("-computed_at", "-id")
    total = qs.count()
    total_pages = max(1, (total + page_size - 1) // page_size) if total else 1
    if page > total_pages:
        page = total_pages
    offset = (page - 1) * page_size
    rows = list(qs[offset : offset + page_size])
    names = {
        s.shop_id: (s.name or s.shop_id)
        for s in Shop.objects.filter(shop_id__in={r.shop_id for r in rows})
    }
    return ok(
        {
            "items": [
                _serialize_profit_run(r, names.get(r.shop_id)) for r in rows
            ],
            "count": len(rows),
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
            "compute_scope": compute_scope,
            "can_view_all_shops": can_view_all_shops(request.user),
        }
    )


def _latest_portal_runs_for_shops(
    shop_ids: list[str], start_date: str, end_date: str
) -> list[ProfitComputeRun]:
    runs: list[ProfitComputeRun] = []
    for sid in shop_ids:
        sid = str(sid or "").strip()
        if not sid:
            continue
        run = (
            ProfitComputeRun.objects.filter(
                shop_id=sid,
                start_date=start_date,
                end_date=end_date,
                trigger=ProfitComputeRun.TRIGGER_PORTAL,
            )
            .order_by("-computed_at", "-id")
            .first()
        )
        if run is not None:
            runs.append(run)
    runs.sort(key=lambda r: str(r.shop_id))
    return runs


def _resolve_profit_merged_runs(
    request, *, job_id: int | None, run_ids: list[int] | None
):
    """解析合并明细用的 ProfitComputeRun 列表（权限校验）。"""
    from oversell_app.models import ProfitJob

    if job_id:
        job = ProfitJob.objects.filter(pk=int(job_id)).first()
        if job is None:
            return None, "job not found"
        if not can_view_all_shops(request.user):
            if job.created_by_user_id != getattr(request.user, "id", None):
                return None, "无权查看该任务"
        shop_ids: list[str] = []
        for row in list(job.shop_results or []):
            if not isinstance(row, dict):
                continue
            if row.get("ok") is False:
                continue
            sid = str(row.get("shop_id") or "").strip()
            if sid:
                shop_ids.append(sid)
        if not shop_ids:
            shop_ids = [
                str(s).strip()
                for s in (job.shop_ids or [])
                if str(s).strip()
            ]
        allowed = [s for s in shop_ids if shop_allowed(request.user, s)]
        if not allowed:
            return None, "无权查看该任务下的店铺"
        runs = list(
            ProfitComputeRun.objects.filter(portal_job_id=int(job.id))
            .filter(shop_id__in=allowed)
            .order_by("shop_id")
        )
        if not runs:
            runs = _latest_portal_runs_for_shops(
                allowed, job.start_date, job.end_date
            )
        if not runs:
            return None, "未找到对应计算记录，请稍后在列表中查看"
        return runs, None

    if run_ids is not None and run_ids:
        runs = list(
            ProfitComputeRun.objects.filter(pk__in=run_ids).order_by("shop_id", "-id")
        )
        if not runs:
            return None, "run not found"
        seen: set[str] = set()
        deduped: list[ProfitComputeRun] = []
        for r in runs:
            if r.shop_id in seen:
                continue
            if not shop_allowed(request.user, r.shop_id):
                return None, "无权查看部分店铺毛利"
            seen.add(r.shop_id)
            deduped.append(r)
        return deduped, None

    return None, "job_id 或 run_ids 必填"


def _profit_orders_qs_for_runs(runs: list[ProfitComputeRun]):
    if not runs:
        return ProfitOrder.objects.none()
    if len({(r.start_date, r.end_date) for r in runs}) == 1:
        shop_ids = [r.shop_id for r in runs]
        qs = ProfitOrder.objects.filter(shop_id__in=shop_ids)
        return _profit_date_filters(qs, runs[0].start_date, runs[0].end_date)
    q = Q()
    for run in runs:
        q |= Q(
            shop_id=run.shop_id,
            create_date__gte=run.start_date,
            create_date__lte=run.end_date,
        )
    return ProfitOrder.objects.filter(q)


def _profit_merged_shop_breakdown_from_runs(
    runs: list[ProfitComputeRun], names: dict[str, str]
) -> list[dict]:
    """用计算 run 归档字段拼店铺汇总（无筛选时首屏快）。"""
    rows: list[dict] = []
    for run in runs:
        order_count = int(run.order_count or 0)
        cancelled_count = int(run.cancelled_count or 0)
        active_order_count = int(run.active_order_count or 0)
        if active_order_count <= 0 and order_count > 0:
            active_order_count = max(0, order_count - cancelled_count)
        profit_sum = float(run.profit_sum or 0)
        rows.append(
            {
                "run_id": run.id,
                "shop_id": run.shop_id,
                "shop_name": names.get(run.shop_id, run.shop_id),
                "start_date": run.start_date,
                "end_date": run.end_date,
                "order_count": order_count,
                "active_order_count": active_order_count,
                "cancelled_count": cancelled_count,
                "counted_order_count": active_order_count,
                "profit_sum": round(profit_sum, 4),
                "sales_sum": round(float(run.sales_sum or 0), 4),
                "avg_profit": (
                    round(profit_sum / active_order_count, 4)
                    if active_order_count
                    else 0.0
                ),
            }
        )
    return rows


def _profit_merged_shop_breakdown(
    runs: list[ProfitComputeRun], names: dict[str, str], *, active_only: bool
) -> list[dict]:
    rows: list[dict] = []
    for run in runs:
        qs = ProfitOrder.objects.filter(shop_id=run.shop_id)
        qs = _profit_date_filters(qs, run.start_date, run.end_date)
        qs = _apply_profit_active_filter(qs, active_only=active_only)
        agg = qs.aggregate(
            order_count=Count("id"),
            profit_sum=_sum_profit_counted(),
            sales_sum=_sum_sales_counted(),
            cancelled_count=Count("id", filter=Q(status__in=CANCELLED_STATUSES)),
            counted_order_count=Count("id", filter=_langex_ordered_q()),
        )
        order_count = int(agg["order_count"] or 0)
        cancelled_count = int(agg["cancelled_count"] or 0)
        profit_sum = float(agg["profit_sum"] or 0)
        rows.append(
            {
                "run_id": run.id,
                "shop_id": run.shop_id,
                "shop_name": names.get(run.shop_id, run.shop_id),
                "start_date": run.start_date,
                "end_date": run.end_date,
                "order_count": order_count,
                "active_order_count": max(0, order_count - cancelled_count),
                "cancelled_count": cancelled_count,
                "counted_order_count": int(agg["counted_order_count"] or 0),
                "profit_sum": round(profit_sum, 4),
                "sales_sum": round(float(agg["sales_sum"] or 0), 4),
                "avg_profit": (
                    round(profit_sum / int(agg["counted_order_count"] or 0), 4)
                    if int(agg["counted_order_count"] or 0)
                    else 0.0
                ),
            }
        )
    return rows


@require_GET
@require_login
def profit_run_merged_detail(request):
    """多店合并明细（门户全店并发计算完成后直接查看，等同 export_merge 明细页）。"""
    job_id_raw = (request.GET.get("job_id") or "").strip()
    run_ids_raw = (request.GET.get("run_ids") or "").strip()
    job_id: int | None = None
    run_ids: list[int] = []
    if job_id_raw:
        try:
            job_id = int(job_id_raw)
        except ValueError:
            return fail("job_id 无效", status=400)
    if run_ids_raw:
        for part in run_ids_raw.split(","):
            part = part.strip()
            if not part:
                continue
            try:
                run_ids.append(int(part))
            except ValueError:
                return fail("run_ids 无效", status=400)

    if not job_id and not run_ids:
        return fail("job_id 或 run_ids 必填", status=400)
    runs, err = _resolve_profit_merged_runs(
        request, job_id=job_id, run_ids=run_ids if run_ids else None
    )
    if err:
        status = 404 if "not found" in err else 400
        return fail(err, status=status)

    phase = (request.GET.get("phase") or "full").strip().lower()
    if phase not in ("full", "header"):
        phase = "full"

    q = (request.GET.get("q") or "").strip()
    status_f = (request.GET.get("status") or "").strip()
    langex_pack_state = (request.GET.get("langex_pack_state") or "").strip()
    active_only = _profit_active_only(request)

    names = {
        s.shop_id: (s.name or s.shop_id)
        for s in Shop.objects.filter(shop_id__in={r.shop_id for r in runs})
    }

    try:
        page = max(int(request.GET.get("page") or 1), 1)
    except ValueError:
        return fail("page must be an integer", status=400)
    try:
        page_size = min(max(int(request.GET.get("page_size") or 20), 1), 200)
    except ValueError:
        return fail("page_size must be an integer", status=400)

    start_date = runs[0].start_date
    end_date = runs[0].end_date
    use_run_breakdown = phase == "header" and not q and not status_f and not langex_pack_state

    if use_run_breakdown:
        shop_breakdown = _profit_merged_shop_breakdown_from_runs(runs, names)
        order_count = sum(int(r.order_count or 0) for r in runs)
        cancelled_count = sum(int(r.cancelled_count or 0) for r in runs)
        active_order_count = sum(
            max(
                int(r.active_order_count or 0),
                max(0, int(r.order_count or 0) - int(r.cancelled_count or 0)),
            )
            for r in runs
        )
        profit_sum = round(sum(float(r.profit_sum or 0) for r in runs), 4)
        sales_sum = round(sum(float(r.sales_sum or 0) for r in runs), 4)
        total = order_count
        total_pages = max(1, (total + page_size - 1) // page_size) if total else 1
        return ok(
            {
                "merged": True,
                "job_id": job_id,
                "run_ids": [r.id for r in runs],
                "shop_count": len(runs),
                "start_date": start_date,
                "end_date": end_date,
                "shop_breakdown": shop_breakdown,
                "summary": {
                    "order_count": order_count,
                    "active_order_count": active_order_count,
                    "cancelled_count": cancelled_count,
                    "counted_order_count": active_order_count,
                    "profit_sum": profit_sum,
                    "sales_sum": sales_sum,
                    "avg_profit": (
                        round(profit_sum / active_order_count, 4)
                        if active_order_count
                        else 0.0
                    ),
                },
                "items": [],
                "count": 0,
                "total": total,
                "page": page,
                "page_size": page_size,
                "total_pages": total_pages,
            }
        )

    qs = _profit_orders_qs_for_runs(runs)
    qs = _apply_profit_active_filter(qs, active_only=active_only)
    if status_f:
        qs = qs.filter(_profit_status_filter_q(status_f))
    if langex_pack_state:
        qs = qs.filter(langex_pack_state=langex_pack_state)
    if q:
        qs = qs.filter(
            Q(order_id__icontains=q)
            | Q(seller_sku__icontains=q)
            | Q(local_sku__icontains=q)
            | Q(tracking_id__icontains=q)
            | Q(shop_id__icontains=q)
        )

    agg = qs.aggregate(
        order_count=Count("id"),
        profit_sum=_sum_profit_counted(),
        sales_sum=_sum_sales_counted(),
        cancelled_count=Count("id", filter=Q(status__in=CANCELLED_STATUSES)),
        counted_order_count=Count("id", filter=_langex_ordered_q()),
        **{
            field: _sum_profit_field_counted(field)
            for field in _PROFIT_CNY_COLUMN_SUM_FIELDS
        },
    )
    column_totals = _profit_column_totals_from_agg(agg)
    order_count = int(agg["order_count"] or 0)
    cancelled_count = int(agg["cancelled_count"] or 0)
    counted_order_count = int(agg["counted_order_count"] or 0)
    profit_sum = float(agg["profit_sum"] or 0)
    sales_sum = float(agg["sales_sum"] or 0)

    qs = qs.order_by("-create_date", "-order_id", "shop_id")
    total = order_count
    total_pages = max(1, (total + page_size - 1) // page_size) if total else 1
    if page > total_pages:
        page = total_pages
    offset = (page - 1) * page_size
    page_rows = qs[offset : offset + page_size]

    start_date = runs[0].start_date
    end_date = runs[0].end_date
    if not q and not status_f and not langex_pack_state and active_only:
        shop_breakdown = _profit_merged_shop_breakdown_from_runs(runs, names)
    else:
        shop_breakdown = _profit_merged_shop_breakdown(
            runs, names, active_only=active_only
        )

    items = []
    for r in page_rows:
        row = _serialize_profit_order_full(r)
        row["shop_name"] = names.get(r.shop_id, r.shop_id)
        items.append(row)
    items = _expand_profit_items_for_display(items)

    return ok(
        {
            "merged": True,
            "job_id": job_id,
            "run_ids": [r.id for r in runs],
            "shop_count": len(runs),
            "start_date": start_date,
            "end_date": end_date,
            "shop_breakdown": shop_breakdown,
            "summary": {
                "shop_id": "__merged__",
                "start": start_date,
                "end": end_date,
                "order_count": order_count,
                "active_order_count": max(0, order_count - cancelled_count),
                "cancelled_count": cancelled_count,
                "counted_order_count": counted_order_count,
                "profit_sum": round(profit_sum, 4),
                "avg_profit": (
                    round(profit_sum / counted_order_count, 4)
                    if counted_order_count
                    else 0.0
                ),
                "sales_sum": round(sales_sum, 4),
                "column_totals": column_totals,
            },
            "items": items,
            "count": len(items),
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
            "active_only": active_only,
        }
    )


@require_GET
@require_login
def profit_run_detail(request, run_id: int):
    """某次计算区间的汇总 + 明细（全字段）。"""
    run = ProfitComputeRun.objects.filter(pk=run_id).first()
    if run is None:
        return fail("run not found", status=404)
    if not shop_allowed(request.user, run.shop_id):
        return fail("无权查看该店铺毛利", status=403)

    q = (request.GET.get("q") or "").strip()
    status = (request.GET.get("status") or "").strip()
    langex_pack_state = (request.GET.get("langex_pack_state") or "").strip()
    active_only = _profit_active_only(request)
    try:
        page = max(int(request.GET.get("page") or 1), 1)
    except ValueError:
        return fail("page must be an integer", status=400)
    try:
        page_size = min(max(int(request.GET.get("page_size") or 20), 1), 200)
    except ValueError:
        return fail("page_size must be an integer", status=400)

    qs = ProfitOrder.objects.filter(shop_id=run.shop_id)
    qs = _profit_date_filters(qs, run.start_date, run.end_date)
    qs = _apply_profit_active_filter(qs, active_only=active_only)
    if status:
        qs = qs.filter(_profit_status_filter_q(status))
    if langex_pack_state:
        qs = qs.filter(langex_pack_state=langex_pack_state)
    if q:
        qs = qs.filter(
            Q(order_id__icontains=q)
            | Q(seller_sku__icontains=q)
            | Q(local_sku__icontains=q)
            | Q(tracking_id__icontains=q)
        )

    # 列表可含全部出库状态；销售额/毛利排除「已作废/未提交/未匹配」
    agg = qs.aggregate(
        order_count=Count("id"),
        profit_sum=_sum_profit_counted(),
        sales_sum=_sum_sales_counted(),
        cancelled_count=Count("id", filter=Q(status__in=CANCELLED_STATUSES)),
        counted_order_count=Count("id", filter=_langex_ordered_q()),
        **{
            field: _sum_profit_field_counted(field)
            for field in _PROFIT_CNY_COLUMN_SUM_FIELDS
        },
    )
    column_totals = _profit_column_totals_from_agg(agg)
    order_count = int(agg["order_count"] or 0)
    cancelled_count = int(agg["cancelled_count"] or 0)
    active_count = max(0, order_count - cancelled_count)
    counted_order_count = int(agg["counted_order_count"] or 0)
    profit_sum = float(agg["profit_sum"] or 0)
    sales_sum = float(agg["sales_sum"] or 0)

    qs = qs.order_by("-create_date", "-order_id")
    total = order_count
    total_pages = max(1, (total + page_size - 1) // page_size) if total else 1
    if page > total_pages:
        page = total_pages
    offset = (page - 1) * page_size
    rows = qs[offset : offset + page_size]

    shop = Shop.objects.filter(pk=run.shop_id).first()
    return ok(
        {
            "run": _serialize_profit_run(run, shop.name if shop else None),
            "summary": {
                "shop_id": run.shop_id,
                "start": run.start_date,
                "end": run.end_date,
                "order_count": order_count,
                "active_order_count": active_count,
                "cancelled_count": cancelled_count,
                "counted_order_count": counted_order_count,
                "profit_sum": round(profit_sum, 4),
                "avg_profit": (
                    round(profit_sum / counted_order_count, 4)
                    if counted_order_count
                    else 0.0
                ),
                "sales_sum": round(sales_sum, 4),
                "column_totals": column_totals,
            },
            "items": _expand_profit_items_for_display(
                [_serialize_profit_order_full(r) for r in rows]
            ),
            "count": len(rows),
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
            "active_only": active_only,
        }
    )


@require_GET
@require_login
def profit_run_export(request, run_id: int):
    """导出某次计算区间全部订单为 Excel。"""
    from io import BytesIO

    from django.http import HttpResponse

    run = ProfitComputeRun.objects.filter(pk=run_id).first()
    if run is None:
        return fail("run not found", status=404)
    if not shop_allowed(request.user, run.shop_id):
        return fail("无权导出该店铺毛利", status=403)

    wb = _profit_run_workbook(run)
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    filename = _profit_run_export_filename(run)
    resp = HttpResponse(
        buf.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    resp["Content-Disposition"] = f'attachment; filename="{filename}"'
    return resp


@csrf_exempt
@require_http_methods(["POST"])
@require_login
def profit_runs_export_batch(request):
    """
    批量导出计算记录为 zip（内含多个 xlsx）。
    body: { "run_ids": [1,2,3] }
    若未传 run_ids，可用 shop_id / start / end 按筛选导出当前筛选下全部记录。
    """
    import zipfile
    from io import BytesIO

    from django.http import HttpResponse

    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        body = {}

    runs, err = _resolve_export_runs(request, body, min_count=1, max_count=None)
    if err:
        return fail(err, status=400)

    zip_buf = BytesIO()
    used_names: set[str] = set()
    with zipfile.ZipFile(zip_buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for run in runs:
            wb = _profit_run_workbook(run)
            xbuf = BytesIO()
            wb.save(xbuf)
            name = _profit_run_export_filename(run)
            if name in used_names:
                stem = name.rsplit(".", 1)[0]
                name = f"{stem}_{run.id}.xlsx"
            used_names.add(name)
            zf.writestr(name, xbuf.getvalue())

    zip_buf.seek(0)
    resp = HttpResponse(zip_buf.getvalue(), content_type="application/zip")
    resp["Content-Disposition"] = 'attachment; filename="profit_runs_batch.zip"'
    return resp


@csrf_exempt
@require_http_methods(["POST"])
@require_login
def profit_runs_export_merge(request):
    """
    勾选多条计算记录，合并为一张 Excel（明细 + 店铺汇总）。
    body: { "run_ids": [1, 2, ...] } 至少 2 条。
    """
    from io import BytesIO

    from django.http import HttpResponse

    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        body = {}

    runs, err = _resolve_export_runs(request, body, min_count=2, max_count=None)
    if err:
        return fail(err, status=400)

    wb = _profit_runs_merged_workbook(runs)
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)

    shops = sorted({r.shop_id for r in runs})
    starts = [r.start_date for r in runs if r.start_date]
    ends = [r.end_date for r in runs if r.end_date]
    range_tag = ""
    if starts and ends:
        range_tag = f"_{min(starts)}_{max(ends)}"
    shop_tag = f"{len(shops)}shops" if len(shops) > 2 else "_".join(shops)
    filename = f"profit_merged_{shop_tag}{range_tag}.xlsx"

    resp = HttpResponse(
        buf.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    resp["Content-Disposition"] = f'attachment; filename="{filename}"'
    return resp


def _finance_open_api_client(shop_id: str):
    from tiktok_open_api_client import TikTokOpenAPIClient, TikTokOpenAPIError

    try:
        client = TikTokOpenAPIClient.from_shop(shop_id)
        if not client.shop_cipher:
            client.ensure_ready()
        return client
    except TikTokOpenAPIError:
        raise
    except Exception as exc:
        raise TikTokOpenAPIError(str(exc)) from exc


def _finance_api_error_message(exc: Exception) -> str:
    from tiktok_open_api_client import TikTokOpenAPIError

    msg = str(exc or "")
    low = msg.lower()
    if isinstance(exc, TikTokOpenAPIError) and (
        "access scope" in low or "not authorized to access the endpoint" in low
    ):
        return (
            "应用缺少 Finance information 权限，或店铺未重新授权。"
            "请到 TikTok Partner Center 为应用开通财务接口，并让店铺重新授权后再试。"
            f" 原始信息: {msg}"
        )
    if "sortfield" in low.replace("_", "") or "sort field" in low:
        return (
            "TikTok Finance 接口缺少必填参数 sort_field。"
            "若你已更新后端仍报此错，请重启 Django 服务后再试。"
            f" 原始信息: {msg}"
        )
    if "invalid path" in low or "does not match any available endpoint" in low:
        return (
            "TikTok 返回接口路径无效（HTTP 404）。常见原因："
            "1) Partner Center → 应用 → Manage API 未勾选 Finance 相关接口；"
            "2) 应用类目不支持 Finance API；"
            "3) 代码使用了错误的 API 路径（若刚升级过请刷新页面重试）。"
            f" 原始信息: {msg}"
        )
    return msg or "TikTok 财务接口调用失败"


@require_GET
@require_login
@require_super_or_finance
def tiktok_finance_overview(request):
    """TikTok 财务概览（净收益 / 已回款 / 正在处理 / 未结算）。"""
    shop_id = (request.GET.get("shop_id") or "").strip()
    if not shop_id:
        return fail("shop_id required", status=400)
    if not shop_allowed(request.user, shop_id):
        return fail("无权查看该店铺", status=403)
    start = (request.GET.get("start") or "").strip()
    end = (request.GET.get("end") or "").strip()
    if not start or not end:
        return fail("start 与 end 必填（墨西哥日历日）", status=400)
    range_err = _validate_mexico_date_range(start, end)
    if range_err:
        return fail(range_err, status=400)
    mode = (request.GET.get("mode") or "full").strip().lower()
    if mode not in ("quick", "full"):
        return fail("mode 须为 quick 或 full", status=400)
    try:
        from . import tiktok_bridge  # noqa: F401
        from finance.settlement_api import fetch_finance_overview
        from tiktok_open_api_client import TikTokOpenAPIError

        client = _finance_open_api_client(shop_id)
        data = fetch_finance_overview(client, start=start, end=end, mode=mode)
        data["shop_id"] = shop_id
        return ok(data)
    except TikTokOpenAPIError as exc:
        return fail(_finance_api_error_message(exc), status=400)
    except Exception as exc:
        return fail(_finance_api_error_message(exc), status=500)


def _finance_visible_tiktok_shops(user) -> list[tuple[str, str]]:
    qs = Shop.objects.filter(enabled=True, platform="tiktok")
    visible = visible_shop_ids(user)
    if visible is not None:
        qs = qs.filter(shop_id__in=visible)
    return [(s.shop_id, s.name or s.shop_id) for s in qs.order_by("shop_id")]


@require_GET
@require_login
@require_super_or_finance
def tiktok_finance_unsettled_summary(request):
    """全店未结算汇总（店铺 + 笔数 + 金额）。"""
    try:
        from . import tiktok_bridge  # noqa: F401
        from finance.settlement_api import fetch_unsettled_summary_all_shops
        from tiktok_open_api_client import TikTokOpenAPIError

        shops = _finance_visible_tiktok_shops(request.user)
        if not shops:
            return ok({"items": [], "workers": 0})
        items, workers = fetch_unsettled_summary_all_shops(
            shops,
            open_client=_finance_open_api_client,
        )
        return ok({"items": items, "workers": workers, "shop_count": len(shops)})
    except TikTokOpenAPIError as exc:
        return fail(_finance_api_error_message(exc), status=400)
    except Exception as exc:
        return fail(_finance_api_error_message(exc), status=500)


@require_GET
@require_login
@require_super_or_finance
def tiktok_finance_unsettled_detail(request):
    """单店未结算明细（分页 + 日期 / 原因 / 订单号筛选）。"""
    shop_id = (request.GET.get("shop_id") or "").strip()
    if not shop_id:
        return fail("shop_id required", status=400)
    if not shop_allowed(request.user, shop_id):
        return fail("无权查看该店铺", status=403)
    start = (request.GET.get("start") or "").strip()
    end = (request.GET.get("end") or "").strip()
    if (start and not end) or (end and not start):
        return fail("start 与 end 须同时填写或同时留空", status=400)
    if start and end:
        range_err = _validate_mexico_date_range(start, end)
        if range_err:
            return fail(range_err, status=400)
    reason = (request.GET.get("reason") or "").strip()
    order_id = (request.GET.get("order_id") or "").strip()
    try:
        page = max(int(request.GET.get("page") or 1), 1)
    except ValueError:
        return fail("page must be an integer", status=400)
    try:
        page_size = min(max(int(request.GET.get("page_size") or 20), 1), 100)
    except ValueError:
        return fail("page_size must be an integer", status=400)
    try:
        from . import tiktok_bridge  # noqa: F401
        from finance.settlement_api import (
            UNSETTLED_REASON_OPTIONS,
            fetch_unsettled_detail_page,
        )
        from tiktok_open_api_client import TikTokOpenAPIError

        shop = Shop.objects.filter(pk=shop_id).first()
        client = _finance_open_api_client(shop_id)
        data = fetch_unsettled_detail_page(
            client,
            start=start,
            end=end,
            reason=reason,
            order_id=order_id,
            page=page,
            page_size=page_size,
        )
        data["shop_id"] = shop_id
        data["shop_name"] = (shop.name if shop else None) or shop_id
        data["start"] = start or None
        data["end"] = end or None
        data["reason"] = reason or None
        data["reason_options"] = [
            {"value": code, "label": label} for code, label in UNSETTLED_REASON_OPTIONS
        ]
        return ok(data)
    except TikTokOpenAPIError as exc:
        return fail(_finance_api_error_message(exc), status=400)
    except Exception as exc:
        return fail(_finance_api_error_message(exc), status=500)


FINANCE_EXPORT_HISTORY_DAYS = 30


def _finance_export_history_cutoff():
    from datetime import timedelta

    from django.utils import timezone

    return timezone.now() - timedelta(days=FINANCE_EXPORT_HISTORY_DAYS)


def _purge_expired_finance_overview_exports() -> int:
    """删除超过保留期的汇总/未结算导出文件与记录。"""
    from pathlib import Path

    from django.conf import settings
    from oversell_app.models import FinanceOverviewExportRecord

    cutoff = _finance_export_history_cutoff()
    qs = FinanceOverviewExportRecord.objects.filter(created_at__lt=cutoff)
    removed = 0
    media = Path(settings.MEDIA_ROOT)
    for row in qs.iterator():
        rel = str(row.file_path or "").strip().replace("\\", "/")
        if rel:
            path = media / rel
            try:
                if path.is_file():
                    path.unlink()
            except OSError:
                pass
        removed += 1
    if removed:
        qs.delete()
    return removed


def _save_finance_overview_export_file(
    *,
    request,
    kind: str,
    content: bytes,
    filename: str,
    start: str = "",
    end: str = "",
    shop_id: str = "",
    shop_count: int = 0,
    warnings: list | None = None,
):
    """落盘并写入导出历史；返回记录（失败时返回 None，不影响本次下载）。"""
    import uuid
    from pathlib import Path

    from django.conf import settings
    from django.utils import timezone
    from oversell_app.models import FinanceOverviewExportRecord

    try:
        _purge_expired_finance_overview_exports()
        safe_name = (
            str(filename or "export.xlsx")
            .replace("/", "_")
            .replace("\\", "_")
            .replace("..", ".")
        )
        day = timezone.now().strftime("%Y%m%d")
        rel_dir = Path("finance_exports") / kind / day
        abs_dir = Path(settings.MEDIA_ROOT) / rel_dir
        abs_dir.mkdir(parents=True, exist_ok=True)
        rel_path = rel_dir / f"{uuid.uuid4().hex[:12]}_{safe_name}"
        abs_path = Path(settings.MEDIA_ROOT) / rel_path
        abs_path.write_bytes(content)
        display = (
            getattr(request.user, "username", "")
            or str(getattr(request.user, "id", "") or "")
        )
        return FinanceOverviewExportRecord.objects.create(
            kind=kind,
            start=str(start or "")[:16],
            end=str(end or "")[:16],
            shop_id=str(shop_id or "").strip()[:64],
            shop_count=max(0, int(shop_count or 0)),
            filename=safe_name[:255],
            file_path=str(rel_path).replace("\\", "/"),
            file_size=len(content),
            warnings=list(warnings or [])[:50],
            created_by=str(display)[:64],
            created_by_user_id=int(getattr(request.user, "id", 0) or 0) or None,
        )
    except Exception:
        return None


def _serialize_finance_overview_export(row) -> dict:
    return {
        "id": row.id,
        "kind": row.kind,
        "kind_label": (
            "全店汇总"
            if row.kind == "overview"
            else "未结算明细"
            if row.kind == "unsettled"
            else row.kind
        ),
        "start": row.start or "",
        "end": row.end or "",
        "shop_id": row.shop_id or "",
        "shop_count": int(row.shop_count or 0),
        "filename": row.filename or "",
        "file_size": int(row.file_size or 0),
        "warnings": list(row.warnings or [])[:20],
        "created_by": row.created_by or "",
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def _finance_overview_export_queryset(request):
    from oversell_app.models import FinanceOverviewExportRecord

    qs = FinanceOverviewExportRecord.objects.filter(
        created_at__gte=_finance_export_history_cutoff()
    )
    if not can_view_all_shops(request.user):
        uid = getattr(request.user, "id", None)
        visible = visible_shop_ids(request.user)
        q = Q(created_by_user_id=uid)
        if visible:
            q |= Q(kind="unsettled", shop_id__in=list(visible))
        qs = qs.filter(q)
    return qs


@require_GET
@require_login
@require_super_or_finance
def tiktok_finance_export_history(request):
    """近 30 天财务 Excel 导出历史（汇总 / 未结算）。"""
    try:
        _purge_expired_finance_overview_exports()
        page = max(int(request.GET.get("page") or 1), 1)
    except ValueError:
        return fail("page must be an integer", status=400)
    try:
        page_size = min(max(int(request.GET.get("page_size") or 20), 1), 50)
    except ValueError:
        return fail("page_size must be an integer", status=400)
    kind = (request.GET.get("kind") or "").strip().lower()
    qs = _finance_overview_export_queryset(request)
    if kind in ("overview", "unsettled"):
        qs = qs.filter(kind=kind)
    total = qs.count()
    offset = (page - 1) * page_size
    items = [
        _serialize_finance_overview_export(r)
        for r in qs.order_by("-id")[offset : offset + page_size]
    ]
    return ok(
        {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "retain_days": FINANCE_EXPORT_HISTORY_DAYS,
        }
    )


@require_GET
@require_login
@require_super_or_finance
def tiktok_finance_export_history_download(request, record_id: int):
    """二次下载财务 Excel 导出存档。"""
    from pathlib import Path

    from django.conf import settings
    from django.http import FileResponse, Http404
    from oversell_app.models import FinanceOverviewExportRecord

    _purge_expired_finance_overview_exports()
    row = (
        _finance_overview_export_queryset(request)
        .filter(pk=record_id)
        .first()
    )
    if not row:
        return fail("导出记录不存在或已过期", status=404)
    rel = str(row.file_path or "").strip().replace("\\", "/")
    if not rel:
        return fail("文件不存在", status=404)
    path = Path(settings.MEDIA_ROOT) / rel
    if not path.is_file():
        return fail("文件已丢失，请重新导出", status=404)
    try:
        fh = path.open("rb")
    except OSError as exc:
        raise Http404(str(exc)) from exc
    resp = FileResponse(
        fh,
        as_attachment=True,
        filename=row.filename or path.name,
        content_type=(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        ),
    )
    return resp


@require_GET
@require_login
@require_super_or_finance
def tiktok_finance_unsettled_export(request):
    """单店未结算明细 Excel（支持日期 / 原因 / 订单号筛选）。"""
    from io import BytesIO

    from django.http import HttpResponse

    shop_id = (request.GET.get("shop_id") or "").strip()
    if not shop_id:
        return fail("shop_id required", status=400)
    if not shop_allowed(request.user, shop_id):
        return fail("无权导出该店铺", status=403)
    start = (request.GET.get("start") or "").strip()
    end = (request.GET.get("end") or "").strip()
    if (start and not end) or (end and not start):
        return fail("start 与 end 须同时填写或同时留空", status=400)
    if start and end:
        range_err = _validate_mexico_date_range(start, end)
        if range_err:
            return fail(range_err, status=400)
    reason = (request.GET.get("reason") or "").strip()
    order_id = (request.GET.get("order_id") or "").strip()
    try:
        from . import tiktok_bridge  # noqa: F401
        from finance.settlement_api import (
            _shop_display_label,
            build_unsettled_detail_workbook,
            fetch_unsettled_filtered,
        )
        from oversell_app.models import FinanceOverviewExportRecord
        from tiktok_open_api_client import TikTokOpenAPIError

        shop = Shop.objects.filter(pk=shop_id).first()
        shop_name = (shop.name if shop else None) or shop_id
        shop_label = _shop_display_label(shop_id, shop_name)
        client = _finance_open_api_client(shop_id)
        rows, warnings = fetch_unsettled_filtered(
            client,
            start=start,
            end=end,
            reason=reason,
            order_id=order_id,
        )
        from datetime import datetime
        from zoneinfo import ZoneInfo

        exported_at = datetime.now(ZoneInfo("America/Mexico_City")).strftime(
            "%Y-%m-%d %H:%M:%S"
        )
        wb = build_unsettled_detail_workbook(
            shop_label=shop_label,
            rows=rows,
            start=start,
            end=end,
            reason=reason,
            exported_at=exported_at,
        )
        buf = BytesIO()
        wb.save(buf)
        buf.seek(0)
        content = buf.getvalue()
        safe_shop = shop_id.replace("/", "_").replace("\\", "_")
        filename = f"unsettled_{safe_shop}.xlsx"
        record = _save_finance_overview_export_file(
            request=request,
            kind=FinanceOverviewExportRecord.KIND_UNSETTLED,
            content=content,
            filename=filename,
            start=start,
            end=end,
            shop_id=shop_id,
            shop_count=1,
            warnings=warnings,
        )
        resp = HttpResponse(
            content,
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        resp["Content-Disposition"] = f'attachment; filename="{filename}"'
        if record is not None:
            resp["X-Finance-Export-Id"] = str(record.id)
        if warnings:
            resp["X-Finance-Export-Warnings"] = "; ".join(warnings)[:2000]
        return resp
    except TikTokOpenAPIError as exc:
        return fail(_finance_api_error_message(exc), status=400)
    except Exception as exc:
        return fail(_finance_api_error_message(exc), status=500)


@require_GET
@require_login
@require_super_or_finance
def tiktok_finance_export(request):
    """全店导出：未结算金额汇总 + 周期内付款历史（双 Sheet Excel）。"""
    from io import BytesIO

    from django.http import HttpResponse

    start = (request.GET.get("start") or "").strip()
    end = (request.GET.get("end") or "").strip()
    if not start or not end:
        return fail("start 与 end 必填（墨西哥日历日）", status=400)
    range_err = _validate_mexico_date_range(start, end)
    if range_err:
        return fail(range_err, status=400)
    try:
        from . import tiktok_bridge  # noqa: F401
        from finance.settlement_api import export_finance_excel_all_shops
        from oversell_app.models import FinanceOverviewExportRecord
        from tiktok_open_api_client import TikTokOpenAPIError

        shops = _finance_visible_tiktok_shops(request.user)
        if not shops:
            return fail("没有可导出的 TikTok 店铺", status=400)

        wb, warnings, export_workers = export_finance_excel_all_shops(
            shops,
            start=start,
            end=end,
            open_client=_finance_open_api_client,
        )
        buf = BytesIO()
        wb.save(buf)
        buf.seek(0)
        content = buf.getvalue()
        filename = f"finance_all_shops_{start}_{end}.xlsx"
        record = _save_finance_overview_export_file(
            request=request,
            kind=FinanceOverviewExportRecord.KIND_OVERVIEW,
            content=content,
            filename=filename,
            start=start,
            end=end,
            shop_count=len(shops),
            warnings=warnings,
        )
        resp = HttpResponse(
            content,
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        resp["Content-Disposition"] = f'attachment; filename="{filename}"'
        resp["X-Finance-Export-Workers"] = str(export_workers)
        resp["X-Finance-Export-Shop-Count"] = str(len(shops))
        if record is not None:
            resp["X-Finance-Export-Id"] = str(record.id)
        if warnings:
            resp["X-Finance-Export-Warnings"] = "; ".join(warnings)[:2000]
        return resp
    except TikTokOpenAPIError as exc:
        return fail(_finance_api_error_message(exc), status=400)
    except Exception as exc:
        return fail(_finance_api_error_message(exc), status=500)


@require_GET
@require_login
@require_super_or_finance
def tiktok_finance_payments(request):
    """TikTok 付款历史（Open API payments）。"""
    shop_id = (request.GET.get("shop_id") or "").strip()
    if not shop_id:
        return fail("shop_id required", status=400)
    if not shop_allowed(request.user, shop_id):
        return fail("无权查看该店铺", status=403)
    start = (request.GET.get("start") or "").strip()
    end = (request.GET.get("end") or "").strip()
    payment_status = (request.GET.get("payment_status") or "").strip().upper()
    if start and end:
        range_err = _validate_mexico_date_range(start, end)
        if range_err:
            return fail(range_err, status=400)
    try:
        page = max(int(request.GET.get("page") or 1), 1)
    except ValueError:
        return fail("page must be an integer", status=400)
    try:
        page_size = min(max(int(request.GET.get("page_size") or 20), 1), 50)
    except ValueError:
        return fail("page_size must be an integer", status=400)
    try:
        from . import tiktok_bridge  # noqa: F401
        from finance.settlement_api import fetch_payments_page
        from tiktok_open_api_client import TikTokOpenAPIError

        client = _finance_open_api_client(shop_id)
        data = fetch_payments_page(
            client,
            page=page,
            page_size=page_size,
            payment_status=payment_status,
            start=start,
            end=end,
        )
        data["shop_id"] = shop_id
        data["start"] = start or None
        data["end"] = end or None
        data["payment_status"] = payment_status or None
        return ok(data)
    except TikTokOpenAPIError as exc:
        return fail(_finance_api_error_message(exc), status=400)
    except Exception as exc:
        return fail(_finance_api_error_message(exc), status=500)


def _serialize_finance_settlement_job(job, *, reused: bool = False) -> dict:
    total_shops = int(job.total_shops or 0)
    done_shops = int(job.done_shops or 0)
    pct = float(getattr(job, "progress_pct", 0) or 0)
    if pct <= 0 and total_shops > 0:
        pct = round(100.0 * done_shops / total_shops, 1)
    return {
        "id": job.id,
        "status": job.status,
        "is_all_shops": bool(job.is_all_shops),
        "shop_id": job.shop_id or "",
        "settle_start": job.settle_start,
        "settle_end": job.settle_end,
        "shop_ids": list(job.shop_ids or []),
        "total_shops": total_shops,
        "done_shops": done_shops,
        "failed_shops": int(job.failed_shops or 0),
        "total_statements": int(job.total_statements or 0),
        "done_statements": int(job.done_statements or 0),
        "progress_pct": pct,
        "current_shop_id": job.current_shop_id or "",
        "row_count": int(job.row_count or 0),
        "total_amount": float(job.total_amount or 0),
        "currency": job.currency or "MXN",
        "file_path": job.file_path or "",
        "warnings": list(job.warnings or [])[:50],
        "message": job.message or "",
        "error": job.error or "",
        "reused_from_job_id": job.reused_from_job_id,
        "reused": bool(reused or job.reused_from_job_id),
        "force_refresh": bool(job.force_refresh),
        "cancel_requested": bool(job.cancel_requested),
        "created_by": job.created_by or "",
        "created_by_user_id": job.created_by_user_id,
        "celery_task_id": job.celery_task_id or "",
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "updated_at": job.updated_at.isoformat() if job.updated_at else None,
        "is_active": job.status
        in getattr(job, "ACTIVE_STATUSES", ("queued", "running")),
    }


def _finance_settlement_job_file_exists(job) -> bool:
    from pathlib import Path

    from django.conf import settings

    rel = str(getattr(job, "file_path", "") or "").strip()
    if not rel:
        return False
    return (Path(settings.MEDIA_ROOT) / rel.replace("\\", "/")).is_file()


def _find_reusable_finance_settlement_job(
    *,
    settle_start: str,
    settle_end: str,
    is_all_shops: bool,
    shop_id: str = "",
):
    from oversell_app.models import FinanceSettlementExportJob

    qs = FinanceSettlementExportJob.objects.filter(
        status=FinanceSettlementExportJob.ST_SUCCEEDED,
        settle_start=settle_start,
        settle_end=settle_end,
        is_all_shops=is_all_shops,
        reused_from_job_id__isnull=True,
    )
    if is_all_shops:
        qs = qs.filter(is_all_shops=True)
    else:
        qs = qs.filter(is_all_shops=False, shop_id=str(shop_id or "").strip())
    for job in qs.order_by("-id"):
        if _finance_settlement_job_file_exists(job):
            return job
    return None


def _finance_settlement_job_queryset(request):
    from django.db.models import Q
    from oversell_app.models import FinanceSettlementExportJob

    qs = FinanceSettlementExportJob.objects.all()
    if not can_view_all_shops(request.user):
        uid = getattr(request.user, "id", None)
        visible = visible_shop_ids(request.user)
        q = Q(created_by_user_id=uid)
        if visible:
            q |= Q(is_all_shops=False, shop_id__in=list(visible))
        qs = qs.filter(q)
    return qs


def _create_reused_finance_settlement_job(source, *, request, force_refresh: bool):
    from django.utils import timezone
    from oversell_app.models import FinanceSettlementExportJob

    display = (
        getattr(request.user, "username", "")
        or str(getattr(request.user, "id", "") or "")
    )
    now = timezone.now()
    job = FinanceSettlementExportJob.objects.create(
        status=FinanceSettlementExportJob.ST_SUCCEEDED,
        is_all_shops=source.is_all_shops,
        shop_id=source.shop_id or "",
        settle_start=source.settle_start,
        settle_end=source.settle_end,
        shop_ids=list(source.shop_ids or []),
        total_shops=int(source.total_shops or 0),
        done_shops=int(source.total_shops or 0),
        row_count=int(source.row_count or 0),
        total_amount=float(source.total_amount or 0),
        currency=source.currency or "MXN",
        total_statements=int(source.total_statements or 0),
        done_statements=int(source.total_statements or 0),
        file_path=source.file_path,
        warnings=list(source.warnings or [])[:100],
        message="复用已有导出",
        reused_from_job_id=source.id,
        force_refresh=bool(force_refresh),
        finished_at=now,
        created_by=str(display)[:64],
        created_by_user_id=int(getattr(request.user, "id", 0) or 0) or None,
        updated_at=now,
    )
    return job


@require_GET
@require_login
@require_super_or_finance
def tiktok_finance_settlement_jobs(request):
    """结算单导出任务列表。"""
    from oversell_app.tasks import mark_stale_finance_settlement_jobs

    mark_stale_finance_settlement_jobs()
    shop_id = (request.GET.get("shop_id") or "").strip()
    try:
        page = max(int(request.GET.get("page") or 1), 1)
    except ValueError:
        return fail("page must be an integer", status=400)
    try:
        page_size = min(max(int(request.GET.get("page_size") or 20), 1), 50)
    except ValueError:
        return fail("page_size must be an integer", status=400)

    qs = _finance_settlement_job_queryset(request).filter(
        created_at__gte=_finance_export_history_cutoff()
    )
    if shop_id:
        if not shop_allowed(request.user, shop_id):
            return fail("无权查看该店铺", status=403)
        qs = qs.filter(Q(is_all_shops=True) | Q(shop_id=shop_id))
    total = qs.count()
    offset = (page - 1) * page_size
    items = [
        _serialize_finance_settlement_job(j)
        for j in qs.order_by("-id")[offset : offset + page_size]
    ]
    return ok(
        {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "has_more": offset + len(items) < total,
        }
    )


@require_GET
@require_login
@require_super_or_finance
def tiktok_finance_settlement_job_active(request):
    from oversell_app.models import FinanceSettlementExportJob
    from oversell_app.tasks import mark_stale_finance_settlement_jobs

    mark_stale_finance_settlement_jobs()
    qs = _finance_settlement_job_queryset(request).filter(
        status__in=FinanceSettlementExportJob.ACTIVE_STATUSES
    )
    job = qs.order_by("-id").first()
    return ok({"job": _serialize_finance_settlement_job(job) if job else None})


@require_GET
@require_login
@require_super_or_finance
def tiktok_finance_settlement_job_detail(request, job_id: int):
    job = _finance_settlement_job_queryset(request).filter(pk=job_id).first()
    if job is None:
        return fail("job not found", status=404)
    return ok({"job": _serialize_finance_settlement_job(job)})


@require_GET
@require_login
@require_super_or_finance
def tiktok_finance_settlement_job_preview(request, job_id: int):
    from pathlib import Path

    from django.conf import settings
    from finance.settlement_api import read_settlement_orders_workbook_preview

    job = _finance_settlement_job_queryset(request).filter(pk=job_id).first()
    if job is None:
        return fail("job not found", status=404)
    if job.status != job.ST_SUCCEEDED or not job.file_path:
        return fail("任务尚未完成或文件不可用", status=400)
    path = Path(settings.MEDIA_ROOT) / str(job.file_path).replace("\\", "/")
    if not path.is_file():
        return fail("导出文件不存在，请重新导出", status=404)
    try:
        page = max(int(request.GET.get("page") or 1), 1)
    except ValueError:
        return fail("page must be an integer", status=400)
    try:
        page_size = min(max(int(request.GET.get("page_size") or 20), 1), 100)
    except ValueError:
        return fail("page_size must be an integer", status=400)
    data = read_settlement_orders_workbook_preview(
        path, page=page, page_size=page_size
    )
    data["job"] = _serialize_finance_settlement_job(job)
    return ok(data)


@require_GET
@require_login
@require_super_or_finance
def tiktok_finance_settlement_job_download(request, job_id: int):
    from pathlib import Path

    from django.conf import settings
    from django.http import FileResponse

    job = _finance_settlement_job_queryset(request).filter(pk=job_id).first()
    if job is None:
        return fail("job not found", status=404)
    if job.status != job.ST_SUCCEEDED or not job.file_path:
        return fail("任务尚未完成或文件不可用", status=400)
    path = Path(settings.MEDIA_ROOT) / str(job.file_path).replace("\\", "/")
    if not path.is_file():
        return fail("导出文件不存在，请重新导出", status=404)
    filename = path.name
    return FileResponse(
        path.open("rb"),
        as_attachment=True,
        filename=filename,
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@csrf_exempt
@require_http_methods(["POST"])
@require_login
@require_super_or_finance
def tiktok_finance_settlement_job_cancel(request, job_id: int):
    from django.utils import timezone
    from oversell_app.models import FinanceSettlementExportJob

    job = _finance_settlement_job_queryset(request).filter(pk=job_id).first()
    if job is None:
        return fail("job not found", status=404)
    if job.status not in FinanceSettlementExportJob.ACTIVE_STATUSES:
        return ok({"job": _serialize_finance_settlement_job(job)})
    now = timezone.now()
    job.cancel_requested = True
    if job.status == FinanceSettlementExportJob.ST_QUEUED:
        job.status = FinanceSettlementExportJob.ST_CANCELLED
        job.message = "已取消"
        job.finished_at = now
    else:
        job.message = "取消请求已提交，等待当前步骤结束…"
    job.updated_at = now
    job.save(
        update_fields=[
            "cancel_requested",
            "status",
            "message",
            "finished_at",
            "updated_at",
        ]
    )
    return ok({"job": _serialize_finance_settlement_job(job)})


@csrf_exempt
@require_http_methods(["POST"])
@require_login
@require_super_or_finance
def tiktok_finance_settlement_jobs_create(request):
    """创建结算单异步导出；全店同区间已成功则自动复用。"""
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        return fail("invalid JSON body", status=400)

    settle_start = str(body.get("settle_start") or "").strip()
    settle_end = str(body.get("settle_end") or "").strip()
    shop_id = str(body.get("shop_id") or "").strip()
    force_refresh = bool(body.get("force_refresh"))
    all_shops_flag = bool(body.get("all_shops")) or shop_id in ("", "__all__")

    from finance.settlement_api import validate_settlement_export_range
    from oversell_app.models import FinanceSettlementExportJob, Shop
    from oversell_app.tasks import (
        finance_run_settlement_export_job,
        mark_stale_finance_settlement_jobs,
    )

    range_err = validate_settlement_export_range(settle_start, settle_end)
    if range_err:
        return fail(range_err, status=400)

    mark_stale_finance_settlement_jobs()

    if all_shops_flag:
        if not can_view_all_shops(request.user):
            return fail("无权发起全店导出", status=403)
        shops = _finance_visible_tiktok_shops(request.user)
        if not shops:
            return fail("没有可导出的 TikTok 店铺", status=400)
        shop_ids = [s[0] for s in shops]
        is_all_shops = True
        scope_shop_id = ""
    else:
        if not shop_id:
            return fail("shop_id required", status=400)
        if not shop_allowed(request.user, shop_id):
            return fail("无权导出该店铺", status=403)
        shop = Shop.objects.filter(pk=shop_id).first()
        if shop is None or not shop.enabled:
            return fail("shop not found or disabled", status=404)
        shop_ids = [shop_id]
        is_all_shops = False
        scope_shop_id = shop_id

    active = (
        _finance_settlement_job_queryset(request)
        .filter(status__in=FinanceSettlementExportJob.ACTIVE_STATUSES)
        .order_by("-id")
        .first()
    )
    if active is not None:
        return fail(
            "已有结算单导出任务进行中，请稍后再试",
            status=409,
            data={"job": _serialize_finance_settlement_job(active)},
        )

    if not force_refresh:
        source = _find_reusable_finance_settlement_job(
            settle_start=settle_start,
            settle_end=settle_end,
            is_all_shops=is_all_shops,
            shop_id=scope_shop_id,
        )
        if source is not None:
            job = _create_reused_finance_settlement_job(
                source, request=request, force_refresh=False
            )
            return ok(
                {
                    "async": False,
                    "reused": True,
                    "job_id": job.id,
                    "job": _serialize_finance_settlement_job(job, reused=True),
                },
                status=200,
            )

    from django.utils import timezone

    display = (
        getattr(request.user, "username", "")
        or str(getattr(request.user, "id", "") or "")
    )
    job = FinanceSettlementExportJob.objects.create(
        status=FinanceSettlementExportJob.ST_QUEUED,
        is_all_shops=is_all_shops,
        shop_id=scope_shop_id,
        settle_start=settle_start,
        settle_end=settle_end,
        shop_ids=shop_ids,
        total_shops=len(shop_ids),
        message=f"已排队，共 {len(shop_ids)} 店",
        force_refresh=force_refresh,
        created_by=str(display)[:64],
        created_by_user_id=int(getattr(request.user, "id", 0) or 0) or None,
        updated_at=timezone.now(),
    )
    async_result = finance_run_settlement_export_job.delay(job.id)
    job.celery_task_id = str(async_result.id or "")
    job.updated_at = timezone.now()
    job.save(update_fields=["celery_task_id", "updated_at"])

    return ok(
        {
            "async": True,
            "reused": False,
            "job_id": job.id,
            "job": _serialize_finance_settlement_job(job),
        },
        status=202,
    )


@require_GET
@require_login
def profit_summary(request):
    shop_id = (request.GET.get("shop_id") or "default").strip()
    if not shop_allowed(request.user, shop_id):
        return fail("无权查看该店铺", status=403)
    start = (request.GET.get("start") or "").strip()
    end = (request.GET.get("end") or "").strip()

    qs = ProfitOrder.objects.filter(shop_id=shop_id)
    qs = _profit_date_filters(qs, start, end)

    order_count = qs.count()
    active_qs = qs.exclude(status__in=CANCELLED_STATUSES)
    active_count = active_qs.count()
    agg = active_qs.aggregate(
        profit_sum=_sum_profit_counted(),
        sales_sum=_sum_sales_counted(),
        counted_order_count=Count("id", filter=_langex_ordered_q()),
    )
    profit_sum = float(agg["profit_sum"] or 0)
    counted_order_count = int(agg["counted_order_count"] or 0)
    avg_profit = (
        float(profit_sum / counted_order_count) if counted_order_count else 0.0
    )
    sales_sum = float(agg["sales_sum"] or 0)

    return ok(
        {
            "shop_id": shop_id,
            "start": start or None,
            "end": end or None,
            "order_count": order_count,
            "active_order_count": active_count,
            "cancelled_count": order_count - active_count,
            "counted_order_count": counted_order_count,
            "profit_sum": round(profit_sum, 4),
            "avg_profit": round(avg_profit, 4),
            "sales_sum": round(sales_sum, 4),
        }
    )


@require_GET
@require_login
def profit_orders(request):
    shop_id = (request.GET.get("shop_id") or "default").strip()
    if not shop_allowed(request.user, shop_id):
        return fail("无权查看该店铺", status=403)
    start = (request.GET.get("start") or "").strip()
    end = (request.GET.get("end") or "").strip()
    q = (request.GET.get("q") or "").strip()
    status = (request.GET.get("status") or "").strip()
    langex_pack_state = (request.GET.get("langex_pack_state") or "").strip()

    try:
        page = max(int(request.GET.get("page") or 1), 1)
    except ValueError:
        return fail("page must be an integer", status=400)
    try:
        page_size = min(max(int(request.GET.get("page_size") or 20), 1), 200)
    except ValueError:
        return fail("page_size must be an integer", status=400)

    qs = ProfitOrder.objects.filter(shop_id=shop_id)
    qs = _profit_date_filters(qs, start, end)
    if status:
        qs = qs.filter(_profit_status_filter_q(status))
    if langex_pack_state:
        qs = qs.filter(langex_pack_state=langex_pack_state)
    if q:
        qs = qs.filter(
            Q(order_id__icontains=q)
            | Q(seller_sku__icontains=q)
            | Q(local_sku__icontains=q)
            | Q(tracking_id__icontains=q)
        )

    qs = qs.order_by("-create_date", "-order_id")
    total = qs.count()
    total_pages = max(1, (total + page_size - 1) // page_size) if total else 1
    if page > total_pages:
        page = total_pages
    offset = (page - 1) * page_size
    rows = qs[offset : offset + page_size]
    items = [
        _apply_profit_display_amounts(
            {
                "order_id": r.order_id,
                "seller_sku": r.seller_sku,
                "local_sku": r.local_sku,
                "qty": r.qty,
                "status": r.status,
                "langex_pack_state": getattr(r, "langex_pack_state", "") or "",
                "create_time": r.create_time,
                "create_date": r.create_date,
                "tracking_id": r.tracking_id,
                "net_sales_mxn": r.net_sales_mxn,
                "sales": r.sales,
                "platform_commission": r.platform_commission,
                "influencer_commission": r.influencer_commission,
                "warehouse_op_fee": r.warehouse_op_fee,
                "purchase_cost_total": r.purchase_cost_total,
                "headway_cost_total": r.headway_cost_total,
                "gross_profit": r.gross_profit,
                "computed_at": r.computed_at.isoformat() if r.computed_at else None,
                "calc_version": r.calc_version,
            },
            counted=_profit_order_counts_toward_totals(r),
        )
        for r in rows
    ]
    return ok(
        {
            "items": items,
            "count": len(items),
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
            "shop_id": shop_id,
        }
    )


@csrf_exempt
@require_http_methods(["POST"])
@require_login
def profit_recompute(request):
    """异步触发毛利重算：入队 Celery，立即返回 job（HTTP 202）。"""
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        return fail("invalid JSON body", status=400)

    start_date = str(body.get("start_date") or body.get("start") or "").strip()
    end_date = str(body.get("end_date") or body.get("end") or "").strip()
    fetch_alliance = bool(body.get("fetch_alliance", True))
    all_shops = bool(body.get("all_shops"))
    force_full_outbound = bool(body.get("force_full_outbound", False))
    raw_ids = body.get("shop_ids")
    shop_id = str(body.get("shop_id") or "").strip()

    enabled = list(
        Shop.objects.filter(platform="tiktok", enabled=True).values_list(
            "shop_id", flat=True
        )
    )
    allowed = visible_shop_ids(request.user)
    if allowed is not None:
        enabled = [s for s in enabled if s in set(allowed)]

    if all_shops:
        if not can_view_all_shops(request.user):
            return fail("运营不可计算全部店铺，请选择自己的店铺", status=403)
        shop_ids = list(enabled)
    elif isinstance(raw_ids, list) and raw_ids:
        shop_ids = [str(x).strip() for x in raw_ids if str(x).strip()]
    elif shop_id:
        shop_ids = [shop_id]
    else:
        return fail("shop_id / shop_ids / all_shops required", status=400)

    for sid in shop_ids:
        if not shop_allowed(request.user, sid):
            return fail(f"无权计算店铺: {sid}", status=403)

    unknown = [s for s in shop_ids if s not in set(enabled)]
    if unknown:
        return fail(f"shop not found or disabled: {', '.join(unknown)}", status=404)
    if not shop_ids:
        return fail("没有可计算的店铺", status=400)
    if not start_date or not end_date:
        return fail("start_date and end_date required", status=400)
    range_err = _validate_mexico_date_range(start_date, end_date)
    if range_err:
        return fail(range_err, status=400)

    from django.core.cache import cache
    from django.utils import timezone
    from oversell_app.models import ProfitJob
    from oversell_app.tasks import (
        PROFIT_LOCK_KEY,
        mark_stale_profit_jobs,
        profit_run_portal_job,
    )

    mark_stale_profit_jobs()

    active = (
        ProfitJob.objects.filter(status__in=ProfitJob.ACTIVE_STATUSES)
        .order_by("-id")
        .first()
    )
    if active is not None:
        return fail(
            "已有毛利计算任务进行中，请勿重复提交",
            status=409,
            data={"job": _serialize_profit_job(active)},
        )

    if cache.get(PROFIT_LOCK_KEY):
        return fail(
            "后台毛利任务进行中（定时/防超卖后置），请稍后再试",
            status=409,
            data={"job": None, "reason": "profit_lock_busy"},
        )

    display = (
        getattr(request.user, "username", "")
        or str(getattr(request.user, "id", "") or "")
    )
    job = ProfitJob.objects.create(
        status=ProfitJob.ST_QUEUED,
        start_date=start_date,
        end_date=end_date,
        shop_ids=shop_ids,
        total_shops=len(shop_ids),
        done_shops=0,
        failed_shops=0,
        message=f"已排队，共 {len(shop_ids)} 店",
        fetch_alliance=fetch_alliance,
        force_full_outbound=force_full_outbound,
        created_by=str(display)[:64],
        created_by_user_id=int(getattr(request.user, "id", 0) or 0) or None,
        updated_at=timezone.now(),
    )

    async_result = profit_run_portal_job.delay(job.id)
    job.celery_task_id = str(async_result.id or "")
    job.updated_at = timezone.now()
    job.save(update_fields=["celery_task_id", "updated_at"])

    return ok(
        {
            "async": True,
            "job_id": job.id,
            "job": _serialize_profit_job(job),
        },
        status=202,
    )


def _serialize_profit_job(job) -> dict:
    total = int(job.total_shops or 0)
    done = int(job.done_shops or 0)
    pct = round(100.0 * done / total, 1) if total > 0 else 0.0
    return {
        "id": job.id,
        "status": job.status,
        "start_date": job.start_date,
        "end_date": job.end_date,
        "shop_ids": list(job.shop_ids or []),
        "total_shops": total,
        "done_shops": done,
        "failed_shops": int(job.failed_shops or 0),
        "progress_pct": pct,
        "current_shop_id": job.current_shop_id or "",
        "message": job.message or "",
        "error": job.error or "",
        "shop_results": list(job.shop_results or [])[-50:],
        "cancel_requested": bool(job.cancel_requested),
        "created_by": job.created_by or "",
        "created_by_user_id": job.created_by_user_id,
        "celery_task_id": job.celery_task_id or "",
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "updated_at": job.updated_at.isoformat() if job.updated_at else None,
        "is_active": job.status in getattr(job, "ACTIVE_STATUSES", ("queued", "running")),
    }


@require_GET
@require_login
def profit_job_active(request):
    """当前进行中的门户毛利任务（无则 job=null）。"""
    from oversell_app.models import ProfitJob
    from oversell_app.tasks import mark_stale_profit_jobs

    mark_stale_profit_jobs()
    qs = ProfitJob.objects.filter(status__in=ProfitJob.ACTIVE_STATUSES).order_by("-id")
    if not can_view_all_shops(request.user):
        qs = qs.filter(created_by_user_id=getattr(request.user, "id", None))
    job = qs.first()
    return ok({"job": _serialize_profit_job(job) if job else None})


@require_GET
@require_login
def profit_job_detail(request, job_id: int):
    from oversell_app.models import ProfitJob

    job = ProfitJob.objects.filter(pk=job_id).first()
    if job is None:
        return fail("job not found", status=404)
    if not can_view_all_shops(request.user):
        if job.created_by_user_id != getattr(request.user, "id", None):
            return fail("无权查看该任务", status=403)
    return ok({"job": _serialize_profit_job(job)})


@require_GET
@require_login
def profit_job_export_merged(request, job_id: int):
    """全店并发任务：合并导出一张 Excel（明细 + 店铺汇总）。"""
    from io import BytesIO

    from django.http import HttpResponse
    from oversell_app.models import ProfitJob

    job = ProfitJob.objects.filter(pk=int(job_id)).first()
    if job is None:
        return fail("job not found", status=404)
    if int(job.total_shops or 0) <= 1:
        return fail("该任务不是全店并发计算", status=400)
    if not can_view_all_shops(request.user):
        if job.created_by_user_id != getattr(request.user, "id", None):
            return fail("无权导出该任务", status=403)
    runs, _run_ids = _profit_batch_runs_for_job(job)
    if not runs:
        return fail("未找到该任务的计算记录，请稍后重试", status=404)
    for run in runs:
        if not shop_allowed(request.user, run.shop_id):
            return fail("无权导出部分店铺毛利", status=403)

    wb = _profit_runs_merged_workbook(runs)
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    filename = f"profit_merged_job{job.id}_{job.start_date}_{job.end_date}.xlsx"
    resp = HttpResponse(
        buf.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    resp["Content-Disposition"] = f'attachment; filename="{filename}"'
    return resp


@csrf_exempt
@require_http_methods(["POST"])
@require_login
def profit_job_cancel(request, job_id: int):
    """请求取消；已在取消中再次点击则强制结束并释放毛利锁。"""
    from django.core.cache import cache
    from django.utils import timezone
    from oversell_app.models import ProfitJob
    from oversell_app.tasks import PROFIT_LOCK_KEY

    job = ProfitJob.objects.filter(pk=job_id).first()
    if job is None:
        return fail("job not found", status=404)
    if not can_view_all_shops(request.user):
        if job.created_by_user_id != getattr(request.user, "id", None):
            return fail("无权取消该任务", status=403)
    if job.status not in ProfitJob.ACTIVE_STATUSES:
        return fail(f"任务已结束（{job.status}）", status=400)

    now = timezone.now()
    if job.cancel_requested:
        job.status = ProfitJob.ST_CANCELLED
        job.message = "已强制结束（二次取消）"
        job.finished_at = now
        job.updated_at = now
        job.save(
            update_fields=["status", "message", "finished_at", "updated_at"]
        )
        holder = cache.get(PROFIT_LOCK_KEY)
        if holder and str(holder).startswith(f"portal:{job.id}:"):
            cache.delete(PROFIT_LOCK_KEY)
        return ok({"job": _serialize_profit_job(job), "forced": True})

    job.cancel_requested = True
    job.message = (
        "取消请求已提交；若仍在准备出库索引或当前店铺，完成后即停。"
        "长时间 0% 可再点一次强制结束"
    )
    job.updated_at = now
    job.save(update_fields=["cancel_requested", "message", "updated_at"])
    return ok({"job": _serialize_profit_job(job), "forced": False})


@require_GET
@require_login
def profit_formula(request):
    """读取当前毛利公式系数（登录用户可读，便于页面展示）。"""
    try:
        from . import tiktok_bridge  # noqa: F401 — 注入 script/tiktok path
        from profit.formula_settings import formula_public_payload

        return ok(formula_public_payload())
    except Exception as e:
        return fail(f"读取公式失败: {e}", status=500)


@csrf_exempt
@require_http_methods(["PUT", "POST"])
@require_profit_config_admin
def profit_formula_update(request):
    """更新毛利公式系数（超管 / 财务）。保存后下次计算立即生效。"""
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        return fail("invalid JSON body", status=400)

    rates = body.get("rates") if isinstance(body.get("rates"), dict) else body
    if not isinstance(rates, dict):
        return fail("rates 必须是对象", status=400)

    note = str(body.get("note") or "")
    version_label = body.get("version_label")
    profile = getattr(request.user, "operator_profile", None)
    updated_by = (
        (profile.display_name if profile and profile.display_name else "")
        or request.user.username
    )

    try:
        from . import tiktok_bridge  # noqa: F401 — 注入 script/tiktok path
        from profit.formula_settings import formula_public_payload, save_rates

        save_rates(
            rates,
            updated_by=updated_by,
            note=note,
            version_label=str(version_label) if version_label is not None else None,
        )
        return ok(formula_public_payload())
    except ValueError as e:
        return fail(str(e), status=400)
    except Exception as e:
        return fail(f"保存公式失败: {e}", status=500)


@csrf_exempt
@require_http_methods(["POST"])
@require_profit_config_admin
def profit_formula_refresh_exchange_rate(request):
    """手动拉取并更新 MXN→CNY 汇率（超管/财务）。"""
    profile = getattr(request.user, "operator_profile", None)
    updated_by = (
        (profile.display_name if profile and profile.display_name else "")
        or request.user.username
    )
    try:
        from . import tiktok_bridge  # noqa: F401
        from profit.exchange_rate import ExchangeRateError, refresh_exchange_rate
        from profit.formula_settings import formula_public_payload

        result = refresh_exchange_rate(updated_by=updated_by or "manual")
        payload = formula_public_payload()
        payload["refresh"] = result
        return ok(payload)
    except ExchangeRateError as e:
        return fail(str(e), status=502)
    except Exception as e:
        return fail(f"更新汇率失败: {e}", status=500)


def _actor_name(request) -> str:
    profile = getattr(request.user, "operator_profile", None)
    return (
        (profile.display_name if profile and profile.display_name else "")
        or request.user.username
    )


def _enrich_profit_cost_stock(items: list[dict]) -> None:
    """为产品信息列表附加库存快照、可卖天数；重量空时回填蓝舸主数据。"""
    if not items:
        return
    from oversell_app.models import LangexProduct, SkuMetrics, StockSnapshot
    from portal_api.tianyan_views import (
        LOW_STOCK_DAYS,
        URGENT_STOCK_DAYS,
        _product_tag_by_sku,
        is_inventory_managed_product_tag,
    )

    skus = [str(it.get("local_sku") or "") for it in items if it.get("local_sku")]
    if not skus:
        return
    tag_map = _product_tag_by_sku()
    snaps = {
        str(s.local_sku): s
        for s in StockSnapshot.objects.filter(local_sku__in=skus).only(
            "local_sku",
            "avail",
        )
    }
    metrics = {
        str(m.local_sku): m
        for m in SkuMetrics.objects.filter(local_sku__in=skus).only(
            "local_sku", "days_left"
        )
    }
    need_weight = [sku for sku, it in ((str(i.get("local_sku") or ""), i) for i in items) if sku and not float(it.get("weight_kg") or 0)]
    weight_map = {}
    if need_weight:
        weight_map = {
            str(p.local_sku): float(p.weight_kg or 0)
            for p in LangexProduct.objects.filter(local_sku__in=need_weight).only(
                "local_sku", "weight_kg"
            )
            if float(p.weight_kg or 0) > 0
        }
    for it in items:
        sku = str(it.get("local_sku") or "")
        snap = snaps.get(sku)
        metric = metrics.get(sku)
        avail = int(snap.avail) if snap and snap.avail is not None else None
        days_left = float(metric.days_left) if metric and metric.days_left is not None else None
        attention = ""
        managed = is_inventory_managed_product_tag(tag_map.get(sku))
        if managed and days_left is not None:
            if days_left <= URGENT_STOCK_DAYS:
                attention = "urgent"
            elif days_left <= LOW_STOCK_DAYS:
                attention = "low"
        it["stock_avail"] = avail
        it["days_left"] = days_left
        it["stock_attention"] = attention
        if not float(it.get("weight_kg") or 0) and sku in weight_map:
            it["weight_kg"] = weight_map[sku]


@require_GET
@require_profit_config_admin
def profit_cost_list(request):
    """产品信息 / 采购价头程列表（超管/财务）。"""
    try:
        from . import tiktok_bridge  # noqa: F401
        from profit.cost_catalog import (
            PRIMARY_COST_XLSX,
            ensure_seeded_from_excel,
            serialize_item,
        )
        from profit.sku_info_catalog import (
            DEFAULT_SKU_INFO_XLSX,
            list_sku_info_filter_options,
        )
        from oversell_app.models import PurchaseHeadwayCost

        seed = ensure_seeded_from_excel(updated_by="system")
        q = (request.GET.get("q") or request.GET.get("local_sku") or "").strip()
        spu = (request.GET.get("spu") or "").strip()
        project_group = (request.GET.get("project_group") or "").strip()
        product_status = (request.GET.get("product_status") or "").strip()
        product_tag = (request.GET.get("product_tag") or "").strip()
        stock_attention = (request.GET.get("stock_attention") or "").strip().lower()
        try:
            page = max(1, int(request.GET.get("page") or 1))
        except (TypeError, ValueError):
            page = 1
        try:
            page_size = min(100, max(1, int(request.GET.get("page_size") or 20)))
        except (TypeError, ValueError):
            page_size = 20

        qs = PurchaseHeadwayCost.objects.all()
        if stock_attention:
            from oversell_app.models import SkuMetrics
            from portal_api.tianyan_views import (
                LOW_STOCK_DAYS,
                URGENT_STOCK_DAYS,
                _managed_local_skus,
            )

            managed = _managed_local_skus()
            metrics_qs = SkuMetrics.objects.filter(local_sku__in=managed)
            if stock_attention in ("attention", "need", "focus"):
                metrics_qs = metrics_qs.filter(days_left__lte=LOW_STOCK_DAYS)
            elif stock_attention == "urgent":
                metrics_qs = metrics_qs.filter(days_left__lte=URGENT_STOCK_DAYS)
            elif stock_attention == "low":
                metrics_qs = metrics_qs.filter(
                    days_left__gt=URGENT_STOCK_DAYS,
                    days_left__lte=LOW_STOCK_DAYS,
                )
            else:
                metrics_qs = metrics_qs.none()
            qs = qs.filter(local_sku__in=metrics_qs.values_list("local_sku", flat=True))
        if q:
            qs = qs.filter(
                Q(local_sku__icontains=q)
                | Q(product_name__icontains=q)
                | Q(spu_name__icontains=q)
                | Q(platform__icontains=q)
            )
        if spu:
            qs = qs.filter(spu__icontains=spu)
        if project_group:
            qs = qs.filter(project_group=project_group)
        if product_status:
            qs = qs.filter(product_status=product_status)
        if product_tag:
            qs = qs.filter(product_tag=product_tag)
        total = qs.count()
        start = (page - 1) * page_size
        rows = list(qs.order_by("local_sku")[start : start + page_size])
        items = [serialize_item(r, request=request) for r in rows]
        _enrich_profit_cost_stock(items)
        return ok(
            {
                "items": items,
                "total": total,
                "page": page,
                "page_size": page_size,
                "total_pages": (total + page_size - 1) // page_size if page_size else 1,
                "source_file": str(PRIMARY_COST_XLSX),
                "source_file_exists": PRIMARY_COST_XLSX.exists(),
                "sku_info_file": str(DEFAULT_SKU_INFO_XLSX),
                "sku_info_file_exists": DEFAULT_SKU_INFO_XLSX.exists(),
                "filter_options": list_sku_info_filter_options(),
                "seed": seed,
            }
        )
    except Exception as e:
        return fail(f"读取产品信息失败: {e}", status=500)


@csrf_exempt
@require_http_methods(["POST"])
@require_profit_config_admin
def profit_cost_upsert(request):
    """新增或修改单条采购/头程。body.create_only=true 时仅新增。"""
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        return fail("invalid JSON body", status=400)

    local_sku = str(body.get("local_sku") or body.get("sku") or "").strip()
    platform = str(body.get("platform") or "").strip()
    create_only = bool(body.get("create_only"))
    try:
        purchase_price = float(body.get("purchase_price"))
        headway_price = float(body.get("headway_price"))
    except (TypeError, ValueError):
        return fail("purchase_price / headway_price 必须是数字", status=400)

    try:
        from . import tiktok_bridge  # noqa: F401
        from profit.cost_catalog import create_or_update_one, serialize_item

        obj, created = create_or_update_one(
            local_sku=local_sku,
            purchase_price=purchase_price,
            headway_price=headway_price,
            platform=platform,
            updated_by=_actor_name(request),
            create_only=create_only,
            extra={
                k: body.get(k)
                for k in (
                    "product_name",
                    "spu",
                    "spu_name",
                    "project_group",
                    "product_status",
                    "product_tag",
                    "size_cm",
                    "weight_kg",
                    "volume_m3",
                    "warehouse_op_fee_mxn",
                    "total_cost",
                )
                if body.get(k) is not None
            },
        )
        return ok({"item": serialize_item(obj), "created": created})
    except ValueError as e:
        return fail(str(e), status=400)
    except Exception as e:
        return fail(f"保存失败: {e}", status=500)


@csrf_exempt
@require_http_methods(["POST"])
@require_profit_config_admin
def profit_cost_import(request):
    """
    批量追加导入产品信息 / 采购头程。
    - multipart file=xxx.xlsx：解析上传文件追加
    - JSON {from_default: true}：从默认 sku_info.xlsx 追加
    已存在 SKU 更新；新 SKU 插入；不清空现有数据。
    """
    try:
        from . import tiktok_bridge  # noqa: F401
        from profit.cost_catalog import (
            PRIMARY_COST_XLSX,
            read_rows_from_excel,
            upsert_rows,
        )
        import tempfile
        from pathlib import Path

        actor = _actor_name(request)
        rows: list[dict] = []
        source = ""

        if request.FILES.get("file"):
            f = request.FILES["file"]
            source = f.name or "upload.xlsx"
            raw = f.read()
            suffix = Path(source).suffix or ".xlsx"
            with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
                tmp.write(raw)
                tmp_path = Path(tmp.name)
            try:
                rows = read_rows_from_excel(tmp_path)
            finally:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
        else:
            try:
                body = json.loads(request.body.decode("utf-8") or "{}")
            except json.JSONDecodeError:
                body = {}
            if body.get("from_default"):
                source = str(PRIMARY_COST_XLSX)
                rows = read_rows_from_excel(PRIMARY_COST_XLSX)
            else:
                return fail("请上传 Excel 文件，或传 from_default=true", status=400)

        if not rows:
            return fail("未解析到有效数据行", status=400)

        stats = upsert_rows(rows, updated_by=actor, mode="append")
        return ok({"source": source, "parsed": len(rows), **stats})
    except FileNotFoundError as e:
        return fail(str(e), status=404)
    except ValueError as e:
        return fail(str(e), status=400)
    except Exception as e:
        return fail(f"导入失败: {e}", status=500)


@require_GET
@require_profit_config_admin
def profit_sku_info_image(request, item_id: int):
    """产品信息 SKU 图片（走 API，避免 /media 在 Vite 代理下不可达）。"""
    import mimetypes
    from pathlib import Path

    from django.conf import settings
    from django.http import FileResponse, Http404

    from oversell_app.models import PurchaseHeadwayCost

    obj = PurchaseHeadwayCost.objects.filter(pk=int(item_id)).first()
    if obj is None:
        raise Http404("not found")
    rel = str(getattr(obj, "image_file", "") or "").strip()
    if not rel:
        raise Http404("no image")
    path = Path(settings.MEDIA_ROOT) / rel.replace("\\", "/")
    if not path.is_file():
        raise Http404("file missing")
    content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return FileResponse(path.open("rb"), content_type=content_type)


@require_GET
@require_profit_config_admin
def profit_refund_rates(request):
    """项目组退货率矩阵（按月份列）。"""
    try:
        from . import tiktok_bridge  # noqa: F401
        from profit.refund_rate_catalog import serialize_matrix

        return ok(serialize_matrix())
    except Exception as e:
        return fail(f"读取退货率失败: {e}", status=500)


@csrf_exempt
@require_http_methods(["POST"])
@require_profit_config_admin
def profit_refund_rates_mutate(request):
    """
    维护退货率矩阵：
    - update_cell: {project_group, month_id, rate}
    - add_group: {project_group, rates?: {month_id: rate}}
    - delete_group: {project_group}
    - add_month: {year, month, label?}
    - delete_month: {month_id}
    """
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        return fail("invalid JSON body", status=400)

    action = str(body.get("action") or "update_cell").strip()
    actor = _actor_name(request)

    try:
        from . import tiktok_bridge  # noqa: F401
        from django.utils import timezone
        from oversell_app.models import ProjectGroupRefundRate, RefundRateMonth
        from profit.refund_rate_catalog import serialize_matrix

        now = timezone.now()

        if action == "update_cell":
            pg = str(body.get("project_group") or "").strip()[:64]
            try:
                month_id = int(body.get("month_id"))
                rate = float(body.get("rate"))
            except (TypeError, ValueError):
                return fail("project_group / month_id / rate 无效", status=400)
            if not pg:
                return fail("project_group 必填", status=400)
            month = RefundRateMonth.objects.filter(pk=month_id).first()
            if month is None:
                return fail("月份不存在", status=404)
            ProjectGroupRefundRate.objects.update_or_create(
                project_group=pg,
                month=month,
                defaults={"rate": rate, "updated_by": actor[:64], "updated_at": now},
            )
        elif action == "add_group":
            pg = str(body.get("project_group") or "").strip()[:64]
            if not pg:
                return fail("project_group 必填", status=400)
            rates = body.get("rates") if isinstance(body.get("rates"), dict) else {}
            for mid_raw, val in rates.items():
                try:
                    mid = int(mid_raw)
                    rate = float(val)
                except (TypeError, ValueError):
                    continue
                month = RefundRateMonth.objects.filter(pk=mid).first()
                if month is None:
                    continue
                ProjectGroupRefundRate.objects.update_or_create(
                    project_group=pg,
                    month=month,
                    defaults={"rate": rate, "updated_by": actor[:64], "updated_at": now},
                )
            if not rates:
                months = RefundRateMonth.objects.all()
                for month in months:
                    ProjectGroupRefundRate.objects.get_or_create(
                        project_group=pg,
                        month=month,
                        defaults={"rate": 0.0, "updated_by": actor[:64], "updated_at": now},
                    )
        elif action == "delete_group":
            pg = str(body.get("project_group") or "").strip()[:64]
            if not pg:
                return fail("project_group 必填", status=400)
            ProjectGroupRefundRate.objects.filter(project_group=pg).delete()
        elif action == "add_month":
            try:
                year = int(body.get("year"))
                month = int(body.get("month"))
            except (TypeError, ValueError):
                return fail("year / month 必须是整数", status=400)
            if not (1 <= month <= 12):
                return fail("month 需在 1~12", status=400)
            label = str(body.get("label") or f"{month}月退款率")[:32]
            RefundRateMonth.objects.get_or_create(
                year=year,
                month=month,
                defaults={"label": label, "updated_at": now},
            )
        elif action == "delete_month":
            try:
                month_id = int(body.get("month_id"))
            except (TypeError, ValueError):
                return fail("month_id 无效", status=400)
            RefundRateMonth.objects.filter(pk=month_id).delete()
        else:
            return fail(f"未知 action: {action}", status=400)

        return ok(serialize_matrix())
    except Exception as e:
        return fail(f"保存退货率失败: {e}", status=500)


@csrf_exempt
@require_http_methods(["POST"])
@require_profit_config_admin
def profit_refund_rates_import(request):
    """从默认 Excel 或上传文件导入项目组退货率。"""
    try:
        from . import tiktok_bridge  # noqa: F401
        from profit.refund_rate_catalog import (
            DEFAULT_REFUND_XLSX,
            read_refund_rows_from_excel,
            serialize_matrix,
            upsert_refund_matrix,
        )
        import tempfile
        from pathlib import Path

        actor = _actor_name(request)
        default_year = 2025
        try:
            default_year = int(request.GET.get("year") or default_year)
        except (TypeError, ValueError):
            default_year = 2025
        if request.body and not request.FILES.get("file"):
            try:
                body = json.loads(request.body.decode("utf-8") or "{}")
                default_year = int(body.get("year") or default_year)
            except (json.JSONDecodeError, TypeError, ValueError):
                pass

        if request.FILES.get("file"):
            f = request.FILES["file"]
            raw = f.read()
            suffix = Path(f.name or "refund.xlsx").suffix or ".xlsx"
            with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
                tmp.write(raw)
                tmp_path = Path(tmp.name)
            try:
                months, rows = read_refund_rows_from_excel(
                    tmp_path, default_year=default_year
                )
            finally:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
            source = f.name or "upload.xlsx"
        else:
            if not DEFAULT_REFUND_XLSX.exists():
                return fail(f"未找到默认文件: {DEFAULT_REFUND_XLSX}", status=404)
            months, rows = read_refund_rows_from_excel(default_year=default_year)
            source = str(DEFAULT_REFUND_XLSX)

        stats = upsert_refund_matrix(months, rows, updated_by=actor)
        data = serialize_matrix()
        data["import"] = {"source": source, **stats}
        return ok(data)
    except FileNotFoundError as e:
        return fail(str(e), status=404)
    except ValueError as e:
        return fail(str(e), status=400)
    except Exception as e:
        return fail(f"导入退货率失败: {e}", status=500)


@require_GET
@require_profit_config_admin
def profit_product_list(request):
    """多仓 SKU 产品列表（重量/尺寸 + 来源仓库）。"""
    try:
        from . import tiktok_bridge  # noqa: F401
        from profit.product_catalog import product_source_options, serialize_product
        from oversell_app.models import LangexProduct

        q = (request.GET.get("q") or "").strip()
        source = (request.GET.get("source") or "").strip()
        try:
            page = max(1, int(request.GET.get("page") or 1))
        except (TypeError, ValueError):
            page = 1
        try:
            page_size = min(100, max(1, int(request.GET.get("page_size") or 20)))
        except (TypeError, ValueError):
            page_size = 20

        qs = LangexProduct.objects.all()
        if q:
            qs = qs.filter(
                Q(local_sku__icontains=q) | Q(product_name__icontains=q)
            )
        if source:
            qs = qs.filter(source__icontains=source)
        total = qs.count()
        start = (page - 1) * page_size
        rows = list(qs.order_by("local_sku")[start : start + page_size])
        last_sync = (
            LangexProduct.objects.filter(synced_at__isnull=False)
            .order_by("-synced_at")
            .values_list("synced_at", flat=True)
            .first()
        )
        return ok(
            {
                "items": [serialize_product(r) for r in rows],
                "total": total,
                "page": page,
                "page_size": page_size,
                "total_pages": (total + page_size - 1) // page_size if page_size else 1,
                "last_synced_at": last_sync.isoformat() if last_sync else None,
                "source_options": product_source_options(),
            }
        )
    except Exception as e:
        return fail(f"读取产品列表失败: {e}", status=500)


@csrf_exempt
@require_http_methods(["POST"])
@require_profit_config_admin
def profit_product_upsert(request):
    """手动新增/修改产品（重量等）。"""
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        return fail("invalid JSON body", status=400)

    local_sku = str(body.get("local_sku") or body.get("sku") or "").strip()
    create_only = bool(body.get("create_only"))
    try:
        weight_kg = float(body.get("weight_kg") if body.get("weight_kg") is not None else 0)
        length_cm = float(body.get("length_cm") if body.get("length_cm") is not None else 0)
        width_cm = float(body.get("width_cm") if body.get("width_cm") is not None else 0)
        height_cm = float(body.get("height_cm") if body.get("height_cm") is not None else 0)
    except (TypeError, ValueError):
        return fail("weight_kg / length_cm / width_cm / height_cm 必须是数字", status=400)

    product_name = str(body.get("product_name") or body.get("name") or "").strip()

    try:
        from . import tiktok_bridge  # noqa: F401
        from profit.product_catalog import create_or_update_one, serialize_product

        obj, created = create_or_update_one(
            local_sku=local_sku,
            product_name=product_name,
            weight_kg=weight_kg,
            length_cm=length_cm,
            width_cm=width_cm,
            height_cm=height_cm,
            updated_by=_actor_name(request),
            create_only=create_only,
        )
        return ok({"item": serialize_product(obj), "created": created})
    except ValueError as e:
        return fail(str(e), status=400)
    except Exception as e:
        return fail(f"保存失败: {e}", status=500)


@csrf_exempt
@require_http_methods(["POST"])
@require_profit_config_admin
def profit_product_sync(request):
    """从蓝舸 / 芯宏 / 领星 全量同步 SKU 主数据到产品管理。"""
    try:
        from . import tiktok_bridge  # noqa: F401
        from profit.product_catalog import sync_all_warehouses

        stats = sync_all_warehouses(updated_by=_actor_name(request), verbose=False)
        return ok(stats)
    except Exception as e:
        return fail(f"蓝舸同步失败: {e}", status=500)


def _serialize_message(m: PortalMessage) -> dict:
    exec_partial = False
    payload = m.payload or {}
    er = payload.get("exec_result") if isinstance(payload, dict) else None
    if isinstance(er, dict) and er.get("partial_success"):
        exec_partial = True
        if (
            m.msg_type == PortalMessage.MSG_COMMAND
            and m.status == PortalMessage.ST_FAILED
        ):
            from django.utils import timezone as tz

            m.status = PortalMessage.ST_EXECUTED
            if not m.executed_at:
                m.executed_at = m.updated_at or tz.now()
            m.save(update_fields=["status", "executed_at"])

    return {
        "id": m.id,
        "shop_id": m.shop_id,
        "msg_type": m.msg_type,
        "category": m.category,
        "level": m.level,
        "title": m.title,
        "body": m.body,
        "local_sku": m.local_sku,
        "action_code": m.action_code,
        "payload": payload,
        "status": m.status,
        "exec_partial_success": exec_partial,
        "action_log_id": m.action_log_id,
        "created_at": m.created_at.isoformat() if m.created_at else None,
        "updated_at": m.updated_at.isoformat() if m.updated_at else None,
        "executed_at": m.executed_at.isoformat() if m.executed_at else None,
    }


def _messages_qs_for_user(user):
    """运营仅见绑定店铺消息；超管/财务见全部。"""
    qs = PortalMessage.objects.all()
    ids = visible_shop_ids(user)
    if ids is not None:
        if not ids:
            return qs.none()
        qs = qs.filter(shop_id__in=ids)
    return qs


def _message_accessible(user, msg: PortalMessage) -> bool:
    if can_view_all_shops(user):
        return True
    ids = visible_shop_ids(user)
    if ids is None:
        return True
    return bool(msg.shop_id) and str(msg.shop_id) in {str(x) for x in ids}


@require_GET
@require_login
def messages_list(request):
    shop_id = (request.GET.get("shop_id") or "").strip()
    status = (request.GET.get("status") or "").strip()
    msg_type = (request.GET.get("msg_type") or "").strip()
    category = (request.GET.get("category") or "").strip()
    local_sku = (request.GET.get("local_sku") or request.GET.get("q") or "").strip()
    start = (request.GET.get("start") or "").strip()
    end = (request.GET.get("end") or "").strip()
    try:
        page = max(int(request.GET.get("page") or 1), 1)
    except ValueError:
        return fail("page must be an integer", status=400)
    try:
        page_size = min(max(int(request.GET.get("page_size") or 20), 1), 100)
    except ValueError:
        return fail("page_size must be an integer", status=400)

    qs = _messages_qs_for_user(request.user)
    raw_id = (request.GET.get("id") or request.GET.get("message_id") or "").strip()
    if raw_id:
        try:
            qs = qs.filter(pk=int(raw_id))
        except ValueError:
            return fail("id must be an integer", status=400)
    if shop_id:
        if not is_super_admin(request.user):
            allowed = set(visible_shop_ids(request.user) or [])
            if shop_id not in allowed:
                return fail("无权查看该店铺消息", status=403)
        qs = qs.filter(shop_id=shop_id)
    if msg_type in (PortalMessage.MSG_NOTIFY, PortalMessage.MSG_COMMAND):
        qs = qs.filter(msg_type=msg_type)
    if category in ("pricing", "oversell"):
        qs = qs.filter(category=category)
    if local_sku:
        qs = qs.filter(local_sku__icontains=local_sku)

    # 状态：待执行 = pending，或「执行类」failed（可重试）；
    # 提醒类失败通知不进待执行
    if status == "pending":
        qs = qs.filter(
            Q(status=PortalMessage.ST_PENDING)
            | Q(
                status=PortalMessage.ST_FAILED,
                msg_type=PortalMessage.MSG_COMMAND,
            )
        )
    elif status in {"expired", "soon", "fresh"}:
        from datetime import timedelta

        from django.utils import timezone

        qs = qs.filter(
            msg_type=PortalMessage.MSG_COMMAND,
        ).filter(
            Q(status=PortalMessage.ST_PENDING)
            | Q(status=PortalMessage.ST_FAILED)
        )
        now = timezone.now()
        expire_h = 48
        warn_h = 24
        if status == "expired":
            qs = qs.filter(created_at__lte=now - timedelta(hours=expire_h))
        elif status == "soon":
            qs = qs.filter(
                created_at__gt=now - timedelta(hours=expire_h),
                created_at__lte=now - timedelta(hours=warn_h),
            )
        else:
            qs = qs.filter(created_at__gt=now - timedelta(hours=warn_h))
    elif status in {
        PortalMessage.ST_UNREAD,
        PortalMessage.ST_READ,
        PortalMessage.ST_EXECUTED,
        PortalMessage.ST_DISMISSED,
        PortalMessage.ST_FAILED,
    }:
        qs = qs.filter(status=status)

    # 按创建日筛选（北京日历日）
    if start or end:
        from datetime import datetime, timedelta
        from zoneinfo import ZoneInfo

        bj = ZoneInfo("Asia/Shanghai")
        try:
            if start:
                dt0 = datetime.strptime(start, "%Y-%m-%d").replace(tzinfo=bj)
                qs = qs.filter(created_at__gte=dt0)
            if end:
                dt1 = datetime.strptime(end, "%Y-%m-%d").replace(tzinfo=bj) + timedelta(
                    days=1
                )
                qs = qs.filter(created_at__lt=dt1)
        except ValueError:
            return fail("start/end 须为 YYYY-MM-DD", status=400)

    from django.db.models import Case, Count, IntegerField, When

    # 待执行 / 未读优先，方便一眼看到要处理的
    qs = qs.annotate(
        _prio=Case(
            When(status=PortalMessage.ST_PENDING, then=0),
            When(
                status=PortalMessage.ST_FAILED,
                msg_type=PortalMessage.MSG_COMMAND,
                then=0,
            ),
            When(status=PortalMessage.ST_UNREAD, then=1),
            default=2,
            output_field=IntegerField(),
        )
    ).order_by("_prio", "-id")

    base_for_counts = _messages_qs_for_user(request.user)
    if shop_id:
        base_for_counts = base_for_counts.filter(shop_id=shop_id)
    counts_agg = base_for_counts.aggregate(
        pending=Count(
            "id",
            filter=Q(status=PortalMessage.ST_PENDING)
            | Q(
                status=PortalMessage.ST_FAILED,
                msg_type=PortalMessage.MSG_COMMAND,
            ),
        ),
        unread=Count("id", filter=Q(status=PortalMessage.ST_UNREAD)),
        executed=Count("id", filter=Q(status=PortalMessage.ST_EXECUTED)),
        dismissed=Count("id", filter=Q(status=PortalMessage.ST_DISMISSED)),
        total=Count("id"),
    )

    total = qs.count()
    total_pages = max(1, (total + page_size - 1) // page_size) if total else 1
    if page > total_pages:
        page = total_pages
    offset = (page - 1) * page_size
    rows = list(qs[offset : offset + page_size])
    return ok(
        {
            "items": [_serialize_message(m) for m in rows],
            "count": len(rows),
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
            "can_execute": is_super_admin(request.user),
            "counts": {
                "pending": int(counts_agg["pending"] or 0),
                "unread": int(counts_agg["unread"] or 0),
                "executed": int(counts_agg["executed"] or 0),
                "dismissed": int(counts_agg["dismissed"] or 0),
                "total": int(counts_agg["total"] or 0),
            },
        }
    )


@require_GET
@require_login
def messages_unread_count(request):
    shop_id = (request.GET.get("shop_id") or "").strip()
    qs = _messages_qs_for_user(request.user).filter(
        status__in=(PortalMessage.ST_UNREAD, PortalMessage.ST_PENDING)
    )
    if shop_id:
        if not is_super_admin(request.user):
            allowed = set(visible_shop_ids(request.user) or [])
            if shop_id not in allowed:
                return ok({"unread_count": 0})
        qs = qs.filter(shop_id=shop_id)
    return ok({"unread_count": qs.count()})


@csrf_exempt
@require_http_methods(["POST"])
@require_login
def messages_mark_read(request, message_id: int):
    from django.utils import timezone

    msg = PortalMessage.objects.filter(pk=message_id).first()
    if msg is None:
        return fail("message not found", status=404)
    if not _message_accessible(request.user, msg):
        return fail("无权操作该消息", status=403)
    if msg.status == PortalMessage.ST_UNREAD:
        msg.status = PortalMessage.ST_READ
        msg.updated_at = timezone.now()
        msg.save(update_fields=["status", "updated_at"])
    elif msg.status == PortalMessage.ST_PENDING:
        msg.updated_at = timezone.now()
        msg.save(update_fields=["updated_at"])
    return ok(_serialize_message(msg))


@csrf_exempt
@require_http_methods(["POST"])
@require_login
def messages_dismiss(request, message_id: int):
    from django.utils import timezone

    msg = PortalMessage.objects.filter(pk=message_id).first()
    if msg is None:
        return fail("message not found", status=404)
    if not _message_accessible(request.user, msg):
        return fail("无权操作该消息", status=403)
    if msg.status == PortalMessage.ST_EXECUTED:
        return fail("already executed", status=400)
    # 提醒 / 执行均可忽略；已忽略幂等返回
    if msg.status == PortalMessage.ST_DISMISSED:
        return ok(_serialize_message(msg))
    msg.status = PortalMessage.ST_DISMISSED
    msg.updated_at = timezone.now()
    msg.save(update_fields=["status", "updated_at"])
    return ok(_serialize_message(msg))


@csrf_exempt
@require_http_methods(["POST"])
@require_login
def messages_clear_all(request):
    """将当前用户可见范围内所有待处理消息批量忽略（待执行 / 未读 / 失败可重试）。"""
    from django.utils import timezone

    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        body = {}

    scope = str(body.get("scope") or "actionable").strip().lower()
    qs = _messages_qs_for_user(request.user)
    if scope in ("all", "everything"):
        if not is_super_admin(request.user):
            return fail("仅超级管理员可清空全部历史消息", status=403)
        n = qs.exclude(status=PortalMessage.ST_DISMISSED).update(
            status=PortalMessage.ST_DISMISSED,
            updated_at=timezone.now(),
        )
    else:
        n = qs.filter(
            status__in=(
                PortalMessage.ST_PENDING,
                PortalMessage.ST_UNREAD,
                PortalMessage.ST_FAILED,
            )
        ).update(status=PortalMessage.ST_DISMISSED, updated_at=timezone.now())

    return ok({"dismissed": int(n or 0), "scope": scope})


@csrf_exempt
@require_http_methods(["POST"])
@require_login
def messages_refresh(request, message_id: int):
    """手动按当前真库存重算链接清单，不执行调零。"""
    msg = PortalMessage.objects.filter(pk=message_id).first()
    if msg is None:
        return fail("message not found", status=404)
    if not _message_accessible(request.user, msg):
        return fail("无权操作该消息", status=403)
    if msg.msg_type != PortalMessage.MSG_COMMAND:
        return fail("仅执行类消息可更新方案", status=400)
    if msg.status in (PortalMessage.ST_EXECUTED, PortalMessage.ST_DISMISSED):
        return fail(f"消息已{msg.status}，无需更新", status=400)
    if (msg.category or "oversell") == "pricing":
        return fail("改价消息无需更新链接清单", status=400)

    try:
        from . import tiktok_bridge  # noqa: F401 — 注入 script/tiktok path
        from oversell.messages import refresh_message_plan_before_execute

        meta = refresh_message_plan_before_execute(msg)
        msg.refresh_from_db()
        payload = dict(msg.payload or {})
        keep_n = len(payload.get("kept") or [])
        zero_n = len(payload.get("to_zero") or payload.get("zeroed") or [])
        return ok(
            {
                "message": _serialize_message(msg),
                "refreshed": bool(meta.get("refreshed")),
                "avail": payload.get("avail"),
                "keep_count": keep_n,
                "zero_count": zero_n,
                "listing_count": int(payload.get("listing_count") or (keep_n + zero_n)),
                "stale_message": bool(payload.get("stale_message")),
                "message_age_hours": payload.get("message_age_hours"),
                "days_left": payload.get("days_left"),
                "v": payload.get("v"),
            }
        )
    except Exception as e:
        return fail(f"更新方案失败: {e}", status=500)


@csrf_exempt
@require_http_methods(["POST"])
@require_login
@require_super_admin
def messages_execute(request, message_id: int):
    """超级管理员确认执行 command（调零 / 改价）。

    - 防超卖调库存：异步 Celery Job（不堵请求、不堵轮询）
    - 改价：仍同步执行
    """
    from django.utils import timezone

    msg = PortalMessage.objects.filter(pk=message_id).first()
    if msg is None:
        return fail("message not found", status=404)
    if msg.msg_type != PortalMessage.MSG_COMMAND:
        return fail("only command messages can be executed", status=400)
    if msg.status in (PortalMessage.ST_EXECUTED, PortalMessage.ST_DISMISSED):
        return fail(f"message already {msg.status}", status=400)

    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        return fail("invalid JSON body", status=400)

    try:
        if (msg.category or "oversell") == "pricing":
            from .tiktok_bridge import execute_from_portal_message

            result = execute_from_portal_message(msg)
            payload = dict(msg.payload or {})
            msg.payload = {**payload, "exec_result": result}
            msg.updated_at = timezone.now()
            if result.get("ok"):
                msg.status = PortalMessage.ST_EXECUTED
                msg.executed_at = timezone.now()
                msg.save(
                    update_fields=["status", "payload", "updated_at", "executed_at"]
                )
            else:
                msg.status = PortalMessage.ST_FAILED
                msg.save(update_fields=["status", "payload", "updated_at"])
                return fail(result.get("error") or "execute failed", status=400)
            return ok(_serialize_message(msg))

        from oversell.messages import (
            message_age_hours,
            message_is_stale_for_execute,
            refresh_message_plan_before_execute,
        )

        if message_is_stale_for_execute(msg):
            refresh_message_plan_before_execute(msg)
            msg.refresh_from_db()
            if not body.get("acknowledge_stale"):
                payload = dict(msg.payload or {})
                age_h = payload.get("message_age_hours") or round(
                    message_age_hours(msg), 1
                )
                return fail(
                    f"消息已悬挂 {age_h} 小时，已按当前真库存重算方案；"
                    "请二次确认后再执行",
                    status=409,
                    data={
                        "stale_message": True,
                        "message_age_hours": age_h,
                        "avail": payload.get("avail"),
                        "rejected_cross_community_count": int(
                            payload.get("rejected_cross_community_count") or 0
                        ),
                        "operable_keep_count": len(payload.get("kept") or []),
                        "operable_zero_count": len(
                            payload.get("to_zero") or payload.get("zeroed") or []
                        ),
                    },
                )

        # oversell：异步调库存
        from oversell_app.tasks import (
            enqueue_inventory_adjust_job,
            mark_stale_inventory_adjust_jobs,
        )

        mark_stale_inventory_adjust_jobs()
        display = (
            getattr(request.user, "username", "")
            or str(getattr(request.user, "id", "") or "")
        )
        info = enqueue_inventory_adjust_job(
            message_id=int(msg.id),
            dry_run=False,  # 人工确认：强制实改
            auto=False,
            trigger="portal",
            created_by=str(display)[:64],
            created_by_user_id=int(getattr(request.user, "id", 0) or 0) or None,
        )
        job = info.get("job")
        msg.refresh_from_db()
        if not info.get("ok"):
            return fail(info.get("reason") or "enqueue failed", status=400)
        if job is None:
            return fail("enqueue failed: no job", status=500)
        return ok(
            {
                "async": True,
                "job_id": job.id,
                "job": _serialize_inventory_adjust_job(job),
                "message": _serialize_message(msg),
                "enqueued": bool(info.get("enqueued")),
                "reason": info.get("reason") or "",
            }
        )
    except Exception as e:
        payload = dict(msg.payload or {})
        msg.status = PortalMessage.ST_FAILED
        msg.payload = {**payload, "exec_result": {"ok": False, "error": str(e)}}
        msg.updated_at = timezone.now()
        msg.save(update_fields=["status", "payload", "updated_at"])
        return fail(f"execute failed: {e}", status=500)


def _serialize_inventory_adjust_job(job) -> dict:
    return {
        "id": job.id,
        "status": job.status,
        "phase": job.phase,
        "progress_pct": float(job.progress_pct or 0),
        "total_units": int(job.total_units or 0),
        "done_units": int(job.done_units or 0),
        "message_id": int(job.message_id),
        "local_sku": job.local_sku or "",
        "keep_top_n": job.keep_top_n,
        "avail": job.avail,
        "dry_run": bool(job.dry_run),
        "auto": bool(job.auto),
        "trigger": job.trigger or "",
        "message": job.message or "",
        "error": job.error or "",
        "result": job.result or {},
        "cancel_requested": bool(job.cancel_requested),
        "celery_task_id": job.celery_task_id or "",
        "created_by": job.created_by or "",
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "updated_at": job.updated_at.isoformat() if job.updated_at else None,
    }


@require_GET
@require_login
def inventory_adjust_job_detail(request, job_id: int):
    from oversell_app.models import InventoryAdjustJob
    from oversell_app.tasks import mark_stale_inventory_adjust_jobs

    mark_stale_inventory_adjust_jobs()
    job = InventoryAdjustJob.objects.filter(pk=job_id).first()
    if job is None:
        return fail("job not found", status=404)
    msg = PortalMessage.objects.filter(pk=job.message_id).first()
    return ok(
        {
            "job": _serialize_inventory_adjust_job(job),
            "message": _serialize_message(msg) if msg else None,
        }
    )

def _alias_member_pairs_from_body(body: dict) -> list[tuple[str, str]]:
    """解析共同体成员：优先 members 数组，兼容 legacy 三列字段。"""
    from oversell_app.models import SkuAliasMember

    valid_roles = {
        SkuAliasMember.ROLE_MULTI,
        SkuAliasMember.ROLE_TK,
        SkuAliasMember.ROLE_SUPPLIER,
        SkuAliasMember.ROLE_EXTRA,
    }
    raw = body.get("members")
    if isinstance(raw, list) and raw:
        pairs: list[tuple[str, str]] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            sku = str(item.get("local_sku") or item.get("sku") or "").strip()
            role = str(item.get("role") or SkuAliasMember.ROLE_MULTI).strip().lower()
            if role not in valid_roles:
                role = SkuAliasMember.ROLE_EXTRA
            if sku:
                pairs.append((sku, role))
        if pairs:
            return pairs

    pairs = []
    multi = str(body.get("multi_sku") or "").strip()
    tk = str(body.get("tk_sku") or "").strip()
    supplier = str(body.get("supplier_sku") or "").strip()
    if multi:
        pairs.append((multi, SkuAliasMember.ROLE_MULTI))
    if tk:
        pairs.append((tk, SkuAliasMember.ROLE_TK))
    if supplier:
        pairs.append((supplier, SkuAliasMember.ROLE_SUPPLIER))
    return pairs


def _alias_canonical_from_pairs(pairs: list[tuple[str, str]]) -> str:
    from oversell_app.models import SkuAliasMember

    for sku, role in pairs:
        if role == SkuAliasMember.ROLE_MULTI:
            return sku
    return pairs[0][0] if pairs else ""


@require_GET
@require_login
def sku_alias_groups(request):
    """多产品映射共同体列表。"""
    from oversell_app.models import SkuAliasGroup, SkuAliasMember
    from oversell.sku_alias import ensure_alias_seeded

    seed = ensure_alias_seeded(updated_by=getattr(request.user, "username", "") or "system")
    q = (request.GET.get("q") or "").strip()
    try:
        page = max(int(request.GET.get("page") or 1), 1)
    except ValueError:
        return fail("page must be an integer", status=400)
    try:
        page_size = min(max(int(request.GET.get("page_size") or 20), 1), 200)
    except ValueError:
        return fail("page_size must be an integer", status=400)

    qs = SkuAliasGroup.objects.all().prefetch_related("members")
    if q:
        member_gids = SkuAliasMember.objects.filter(local_sku__icontains=q).values_list(
            "group_id", flat=True
        )
        qs = qs.filter(Q(canonical_sku__icontains=q) | Q(id__in=member_gids))
    total = qs.count()
    total_pages = max(1, (total + page_size - 1) // page_size) if total else 1
    if page > total_pages:
        page = total_pages
    offset = (page - 1) * page_size
    items = []
    for g in qs.order_by("canonical_sku")[offset : offset + page_size]:
        multi_skus: list[str] = []
        tk_skus: list[str] = []
        supplier_skus: list[str] = []
        extra_skus: list[str] = []
        members = []
        for m in g.members.all():
            members.append({"local_sku": m.local_sku, "role": m.role})
            if m.role == SkuAliasMember.ROLE_MULTI:
                multi_skus.append(m.local_sku)
            elif m.role == SkuAliasMember.ROLE_TK:
                tk_skus.append(m.local_sku)
            elif m.role == SkuAliasMember.ROLE_SUPPLIER:
                supplier_skus.append(m.local_sku)
            else:
                extra_skus.append(m.local_sku)
        items.append(
            {
                "id": g.id,
                "canonical_sku": g.canonical_sku,
                "multi_sku": multi_skus[0] if multi_skus else "",
                "tk_sku": tk_skus[0] if tk_skus else "",
                "supplier_sku": supplier_skus[0] if supplier_skus else "",
                "multi_skus": multi_skus,
                "tk_skus": tk_skus,
                "supplier_skus": supplier_skus,
                "extra_skus": extra_skus,
                "member_count": len(members),
                "members": members,
                "note": g.note,
                "updated_by": g.updated_by,
                "updated_at": g.updated_at.isoformat() if g.updated_at else "",
            }
        )
    return ok(
        {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
            "seed": seed,
            "can_edit": is_super_admin(request.user) or is_finance(request.user),
        }
    )


@csrf_exempt
@require_http_methods(["POST"])
@require_login
@require_super_or_finance
def sku_alias_group_upsert(request):
    import json as _json
    from django.utils import timezone
    from oversell.sku_alias import CommunityIndex
    from oversell_app.models import SkuAliasGroup, SkuAliasMember

    try:
        body = _json.loads(request.body.decode("utf-8") or "{}")
    except _json.JSONDecodeError:
        return fail("invalid json", status=400)

    gid = body.get("id")
    note = str(body.get("note") or "").strip()
    pairs = _alias_member_pairs_from_body(body)
    if not pairs:
        return fail("至少添加一个 SKU 成员", status=400)
    if len(pairs) > 20:
        return fail("单个共同体最多 20 个 SKU", status=400)

    skus = [p[0] for p in pairs]
    if len(set(skus)) != len(skus):
        return fail("同一共同体中 SKU 不能重复", status=400)

    conflict = (
        SkuAliasMember.objects.filter(local_sku__in=skus)
        .exclude(group_id=gid or 0)
        .values_list("local_sku", flat=True)
    )
    conflict = list(conflict)
    if conflict:
        return fail(f"SKU 已在其他共同体中: {', '.join(conflict)}", status=400)

    canon = _alias_canonical_from_pairs(pairs)
    now = timezone.now()
    username = getattr(request.user, "username", "") or ""
    if gid:
        g = SkuAliasGroup.objects.filter(pk=gid).first()
        if not g:
            return fail("group not found", status=404)
        g.canonical_sku = canon
        g.note = note
        g.updated_by = username
        g.updated_at = now
        g.save()
        g.members.all().delete()
        created = False
    else:
        g = SkuAliasGroup.objects.create(
            canonical_sku=canon,
            note=note,
            updated_by=username,
            updated_at=now,
            created_at=now,
        )
        created = True
    for sku, role in pairs:
        SkuAliasMember.objects.create(group=g, local_sku=sku, role=role)
    CommunityIndex.clear_cache()
    return ok({"id": g.id, "created": created, "member_count": len(pairs)})


@csrf_exempt
@require_http_methods(["POST", "DELETE"])
@require_login
@require_super_or_finance
def sku_alias_group_delete(request):
    import json as _json
    from oversell.sku_alias import CommunityIndex
    from oversell_app.models import SkuAliasGroup

    try:
        body = _json.loads(request.body.decode("utf-8") or "{}")
    except _json.JSONDecodeError:
        body = {}
    gid = body.get("id") or request.GET.get("id")
    try:
        gid = int(gid)
    except (TypeError, ValueError):
        return fail("id required", status=400)
    n, _ = SkuAliasGroup.objects.filter(pk=gid).delete()
    CommunityIndex.clear_cache()
    return ok({"deleted": n > 0})


@csrf_exempt
@require_http_methods(["POST"])
@require_login
@require_super_or_finance
def sku_alias_import(request):
    from oversell.sku_alias import import_alias_excel, import_naming_rule_docs

    username = getattr(request.user, "username", "") or ""
    replace = True
    if request.content_type and "multipart" in request.content_type:
        f = request.FILES.get("file")
        if not f:
            return fail("file required", status=400)
        import tempfile
        from pathlib import Path

        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tmp:
            for chunk in f.chunks():
                tmp.write(chunk)
            path = Path(tmp.name)
        try:
            a = import_alias_excel(path, updated_by=username, replace=replace)
            n = import_naming_rule_docs(path, updated_by=username, replace=replace)
        finally:
            path.unlink(missing_ok=True)
        return ok({"alias": a, "naming": n})
    a = import_alias_excel(updated_by=username, replace=replace)
    n = import_naming_rule_docs(updated_by=username, replace=replace)
    return ok({"alias": a, "naming": n})


@require_GET
@require_login
def sku_alias_changes(request):
    """多产品映射更新记录（近 30 天）+ 全局未读数。"""
    from datetime import timedelta

    from django.utils import timezone
    from oversell.sku_alias_sync import CHANGE_LOG_KEEP_DAYS
    from oversell_app.models import SkuAliasChangeLog, SkuAliasSyncState

    state = SkuAliasSyncState.get_solo()
    since = timezone.now() - timedelta(days=CHANGE_LOG_KEEP_DAYS)
    qs = SkuAliasChangeLog.objects.filter(created_at__gte=since)
    try:
        page = max(int(request.GET.get("page") or 1), 1)
        page_size = min(max(int(request.GET.get("page_size") or 30), 1), 200)
    except ValueError:
        return fail("page/page_size must be integers", status=400)
    q = (request.GET.get("q") or "").strip()
    if q:
        qs = qs.filter(
            Q(canonical_sku__icontains=q)
            | Q(before__icontains=q)
            | Q(after__icontains=q)
            | Q(summary__icontains=q)
        )
    total = qs.count()
    total_pages = max(1, (total + page_size - 1) // page_size) if total else 1
    page = min(page, total_pages)
    offset = (page - 1) * page_size
    labels = {"add": "新增", "modify": "修改", "remove": "删除", "baseline": "首次覆盖"}
    items = [
        {
            "id": r.id,
            "change_type": r.change_type,
            "change_label": labels.get(r.change_type, r.change_type),
            "canonical_sku": r.canonical_sku,
            "before": r.before or [],
            "after": r.after or [],
            "summary": r.summary,
            "created_at": r.created_at.isoformat() if r.created_at else "",
            "unread": r.id > state.last_seen_log_id,
        }
        for r in qs.order_by("-id")[offset : offset + page_size]
    ]
    unread = SkuAliasChangeLog.objects.filter(
        created_at__gte=since, id__gt=state.last_seen_log_id
    ).count()
    return ok(
        {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
            "unread_count": unread,
            "keep_days": CHANGE_LOG_KEEP_DAYS,
            "sync": {
                "last_ok": state.last_ok,
                "last_finished_at": state.last_finished_at.isoformat() if state.last_finished_at else "",
                "last_error": state.last_error,
                "last_stats": state.last_stats or {},
                "schedule": "每天 00:00（北京时间）",
            },
        }
    )


@require_GET
@require_login
def sku_alias_changes_unread(request):
    from oversell.sku_alias_sync import unread_count

    return ok({"unread_count": unread_count()})


@csrf_exempt
@require_http_methods(["POST"])
@require_login
def sku_alias_changes_seen(request):
    """打开更新记录后全局标记已读。"""
    from django.db.models import Max
    from django.utils import timezone
    from oversell_app.models import SkuAliasChangeLog, SkuAliasSyncState

    state = SkuAliasSyncState.get_solo()
    mx = SkuAliasChangeLog.objects.aggregate(m=Max("id"))["m"] or 0
    if mx > state.last_seen_log_id:
        state.last_seen_log_id = mx
        state.updated_at = timezone.now()
        state.save(update_fields=["last_seen_log_id", "updated_at"])
    return ok({"unread_count": 0})


@csrf_exempt
@require_http_methods(["POST"])
@require_login
@require_super_or_finance
def sku_alias_sync_now(request):
    """手动立即从飞书同步一次（与每日定时同逻辑）。"""
    from oversell.sku_alias_sync import sync_alias_from_feishu

    res = sync_alias_from_feishu(updated_by=getattr(request.user, "username", "") or "manual")
    if not res.get("ok"):
        return fail(res.get("error") or "同步失败", status=500)
    return ok(res)


@require_GET
@require_login
def sku_naming_rules(request):
    from oversell_app.models import SkuNamingRuleDoc
    from oversell.sku_alias import ensure_alias_seeded

    ensure_alias_seeded(updated_by=getattr(request.user, "username", "") or "system")
    items = [
        {
            "id": r.id,
            "sort_order": r.sort_order,
            "category": r.category,
            "title": r.title,
            "rule_text": r.rule_text,
            "example_text": r.example_text,
            "note": r.note,
            "updated_by": r.updated_by,
            "updated_at": r.updated_at.isoformat() if r.updated_at else "",
        }
        for r in SkuNamingRuleDoc.objects.all()
    ]
    return ok({"items": items, "can_edit": True})


@csrf_exempt
@require_http_methods(["POST"])
@require_login
@require_super_or_finance
def sku_naming_rule_upsert(request):
    import json as _json
    from django.utils import timezone
    from oversell_app.models import SkuNamingRuleDoc

    try:
        body = _json.loads(request.body.decode("utf-8") or "{}")
    except _json.JSONDecodeError:
        return fail("invalid json", status=400)
    rid = body.get("id")
    now = timezone.now()
    username = getattr(request.user, "username", "") or ""
    fields = {
        "sort_order": int(body.get("sort_order") or 0),
        "category": str(body.get("category") or "").strip(),
        "title": str(body.get("title") or "").strip(),
        "rule_text": str(body.get("rule_text") or "").strip(),
        "example_text": str(body.get("example_text") or "").strip(),
        "note": str(body.get("note") or "").strip(),
        "updated_by": username,
        "updated_at": now,
    }
    if rid:
        obj = SkuNamingRuleDoc.objects.filter(pk=rid).first()
        if not obj:
            return fail("not found", status=404)
        for k, v in fields.items():
            setattr(obj, k, v)
        obj.save()
        created = False
    else:
        obj = SkuNamingRuleDoc.objects.create(**fields)
        created = True
    return ok({"id": obj.id, "created": created})


@require_GET
@require_login
def sku_naming_parse(request):
    """调试：解析卖家 SKU 命名。"""
    from oversell.sku_naming import expand_deduct_targets, parse_seller_sku

    raw = (request.GET.get("seller_sku") or "").strip()
    if not raw:
        return fail("seller_sku required", status=400)
    p = parse_seller_sku(raw)
    return ok(
        {
            "raw": p.raw,
            "body": p.body,
            "is_combo": p.is_combo,
            "parts": p.parts,
            "pcs": p.pcs,
            "deduct_targets": [
                {"local_sku": s, "qty": q} for s, q in expand_deduct_targets(raw, line_qty=1)
            ],
        }
    )


@require_GET
@require_login
def seller_sku_maps_list(request):
    """卖家 SKU → 本地 SKU 字典（含跨店冲突 / tracking 提示）。"""
    q = (request.GET.get("q") or "").strip()
    shop_id = (request.GET.get("shop_id") or "").strip()
    conflict_only = (request.GET.get("conflict_only") or "").strip().lower() in (
        "1",
        "true",
        "yes",
    )
    suspicious_only = (request.GET.get("suspicious_only") or "").strip().lower() in (
        "1",
        "true",
        "yes",
    )
    try:
        page = max(int(request.GET.get("page") or 1), 1)
    except ValueError:
        return fail("page must be an integer", status=400)
    try:
        page_size = min(max(int(request.GET.get("page_size") or 20), 1), 200)
    except ValueError:
        return fail("page_size must be an integer", status=400)

    from oversell.seller_sku_maps import list_seller_sku_maps

    data = list_seller_sku_maps(
        q=q,
        shop_id=shop_id,
        conflict_only=conflict_only,
        suspicious_only=suspicious_only,
        page=page,
        page_size=page_size,
    )
    can_edit = is_super_admin(request.user) or is_finance(request.user)
    return ok({**data, "can_edit": can_edit})


@csrf_exempt
@require_http_methods(["POST"])
@require_login
@require_super_or_finance
def seller_sku_maps_upsert(request):
    """更新单店 seller_sku → local_sku，并回填订单行。"""
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        body = {}
    shop_id = str(body.get("shop_id") or "").strip()
    seller_sku = str(body.get("seller_sku") or "").strip()
    local_sku = str(body.get("local_sku") or "").strip()
    reapply = body.get("reapply_orders", True)
    if not shop_id or not seller_sku or not local_sku:
        return fail("shop_id、seller_sku、local_sku 必填", status=400)
    try:
        from oversell.seller_sku_maps import upsert_seller_sku_map

        info = upsert_seller_sku_map(
            shop_id=shop_id,
            seller_sku=seller_sku,
            local_sku=local_sku,
            reapply_orders=bool(reapply),
        )
        return ok(info)
    except ValueError as e:
        return fail(str(e), status=400)
    except Exception as e:
        return fail(f"更新失败: {e}", status=500)


@csrf_exempt
@require_http_methods(["POST"])
@require_login
@require_super_or_finance
def seller_sku_maps_fix_all_shops(request):
    """同一 seller_sku 全店统一 local_sku（如 MX-FHM01 纠偏）。"""
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        body = {}
    seller_sku = str(body.get("seller_sku") or "").strip()
    local_sku = str(body.get("local_sku") or "").strip()
    if not seller_sku or not local_sku:
        return fail("seller_sku、local_sku 必填", status=400)
    try:
        from oversell.seller_sku_maps import fix_seller_sku_all_shops

        info = fix_seller_sku_all_shops(seller_sku, local_sku)
        return ok(info)
    except ValueError as e:
        return fail(str(e), status=400)
    except Exception as e:
        return fail(f"更新失败: {e}", status=500)
