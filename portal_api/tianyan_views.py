"""天眼：首页风险、供应链仪表盘、SKU 360、出库概览。"""

from __future__ import annotations

import sys
from datetime import timedelta
from pathlib import Path
from typing import Any

from django.db.models import Count, Q, Sum
from django.views.decorators.http import require_GET

from accounts.authz import (
    is_finance,
    is_super_admin,
    is_team_admin,
    overview_visible_shop_ids,
    require_login,
)
from oversell_app.models import (
    MapSellerSku,
    MapTracking,
    OrderLine,
    PortalMessage,
    ProfitOrder,
    PurchaseHeadwayCost,
    ShopListingSku,
    SkuMetrics,
    StockSnapshot,
    StockSyncJob,
    StockoutEpisode,
)

from .account_views import (
    _mexico_today_date,
    _mexico_today_str,
    _shop_day_stats_batch,
    _sum_profit_excl_unpaid,
    _sum_sales_excl_unpaid,
)
from .responses import fail, ok

_ORDER_DIR = Path(__file__).resolve().parents[1] / "script" / "tiktok"
if str(_ORDER_DIR) not in sys.path:
    sys.path.insert(0, str(_ORDER_DIR))

LOW_STOCK_DAYS = 7.0
URGENT_STOCK_DAYS = 3.0

CUSTOM_PRODUCT_TAGS = ("清货", "新品", "停售", "主推")
INVENTORY_MANAGED_TAGS = frozenset({"主推", "新品", "清货", "未匹配"})


def _norm_product_tag(raw: str | None) -> str:
    t = (raw or "").strip()
    return t if t else "未匹配"


def is_inventory_managed_product_tag(raw: str | None) -> bool:
    return _norm_product_tag(raw) in INVENTORY_MANAGED_TAGS


def _product_tag_by_sku() -> dict[str, str]:
    return {
        str(row.local_sku): _norm_product_tag(row.product_tag)
        for row in PurchaseHeadwayCost.objects.all().only("local_sku", "product_tag")
    }


def _managed_local_skus(tag_map: dict[str, str] | None = None) -> set[str]:
    tags = tag_map if tag_map is not None else _product_tag_by_sku()
    managed: set[str] = set()
    for sku in SkuMetrics.objects.values_list("local_sku", flat=True):
        key = str(sku)
        if is_inventory_managed_product_tag(tags.get(key)):
            managed.add(key)
    return managed


def _managed_metrics_qs(tag_map: dict[str, str] | None = None):
    return SkuMetrics.objects.filter(local_sku__in=_managed_local_skus(tag_map))


def _empty_tag_bucket() -> dict[str, Any]:
    return {
        "sku_count": 0,
        "units": 0,
        "value": 0.0,
        "sold_7d": 0.0,
        "v_sum": 0.0,
    }


def _accum_tag_bucket(
    bucket: dict[str, dict[str, Any]],
    key: str,
    *,
    units: int,
    value: float,
    sold_7d: float,
    v: float,
) -> None:
    row = bucket.setdefault(key, _empty_tag_bucket())
    row["sku_count"] += 1
    row["units"] += int(units)
    row["value"] = round(float(row["value"]) + float(value), 2)
    row["sold_7d"] = round(float(row["sold_7d"]) + float(sold_7d), 2)
    row["v_sum"] = round(float(row["v_sum"]) + float(v), 2)


def _normalize_sales_tag(raw: str | None) -> str:
    tag = str(raw or "").strip()
    if tag == "清尾":
        return "滞销"
    return tag or "未分类"


def _sales_tag_distribution(
    cost_map: dict[str, dict[str, Any]],
) -> tuple[dict[str, int], dict[str, dict[str, Any]]]:
    """
    系统销量标签：与防超卖 oversell_summary 同口径（SkuMetrics + 共同体去重，不按产品标签过滤）。
    """
    from oversell.sku_alias import CommunityIndex

    idx = CommunityIndex()
    rows = list(
        SkuMetrics.objects.values(
            "local_sku", "sales_tag", "avail", "sold_7d", "v"
        )
    )
    by_canon: dict[str, dict[str, Any]] = {}
    for row in rows:
        sku = str(row.get("local_sku") or "").strip()
        if not sku:
            continue
        key = idx.canonical(sku).lower()
        tag = _normalize_sales_tag(row.get("sales_tag"))
        if key not in by_canon:
            by_canon[key] = {
                "sales_tag": tag,
                "local_sku": sku,
                "avail": int(row.get("avail") or 0),
                "sold_7d": float(row.get("sold_7d") or 0),
                "v": float(row.get("v") or 0),
            }
        else:
            g = by_canon[key]
            if not g.get("sales_tag") or g.get("sales_tag") == "未分类":
                if tag:
                    g["sales_tag"] = tag

    by_tag: dict[str, int] = {}
    by_detail: dict[str, dict[str, Any]] = {}
    for g in by_canon.values():
        tag = _normalize_sales_tag(g.get("sales_tag"))
        by_tag[tag] = by_tag.get(tag, 0) + 1
        sku = str(g.get("local_sku") or "")
        avail = int(g.get("avail") or 0)
        price = _unit_landed_cost(cost_map.get(sku))
        _accum_tag_bucket(
            by_detail,
            tag,
            units=avail,
            value=avail * price,
            sold_7d=float(g.get("sold_7d") or 0),
            v=float(g.get("v") or 0),
        )
    return by_tag, by_detail


def _unit_landed_cost(cost_row: dict[str, Any] | None) -> float:
    """单件到岸成本：优先 total_cost，否则采购价 + 头程。"""
    if not cost_row:
        return 0.0
    total = float(cost_row.get("total_cost") or 0)
    if total > 0:
        return total
    purchase = float(cost_row.get("purchase_price") or 0)
    headway = float(cost_row.get("headway_price") or 0)
    return purchase + headway


def _visible_shop_list(user) -> list[str]:
    ids = overview_visible_shop_ids(user)
    from oversell_app.models import Shop

    qs = Shop.objects.filter(enabled=True)
    if ids is not None:
        qs = qs.filter(shop_id__in=ids)
    return list(qs.values_list("shop_id", flat=True))


def _primary_warehouse_key(slot_map: dict[str, int]) -> str | None:
    from oversell.warehouse_slots import WAREHOUSE_SLOTS

    best_key: str | None = None
    best_qty = 0
    for slot in WAREHOUSE_SLOTS:
        qty = int(slot_map.get(slot.key) or 0)
        if qty > best_qty:
            best_qty = qty
            best_key = slot.key
    return best_key


def _warehouse_slot_map_with_fallback(
    *,
    langex_avail: int,
    lingxing_avail: int,
    xinhong_avail: int,
    warehouse_avail: dict[str, Any] | None,
    total_avail: int,
) -> dict[str, int]:
    from oversell.warehouse_slots import (
        WAREHOUSE_SLOTS,
        resolve_warehouse_slots_for_snapshot,
        slots_from_legacy_columns,
    )

    slot_map = resolve_warehouse_slots_for_snapshot(
        langex_avail=langex_avail,
        lingxing_avail=lingxing_avail,
        xinhong_avail=xinhong_avail,
        warehouse_avail=warehouse_avail,
    )
    if total_avail > 0 and sum(int(slot_map.get(s.key) or 0) for s in WAREHOUSE_SLOTS) <= 0:
        slot_map = slots_from_legacy_columns(
            langex_avail, lingxing_avail, xinhong_avail
        )
        if sum(int(slot_map.get(s.key) or 0) for s in WAREHOUSE_SLOTS) <= 0:
            slot_map = {s.key: 0 for s in WAREHOUSE_SLOTS}
            slot_map["langex"] = int(total_avail)
    return slot_map


INVENTORY_KPIS_CACHE_KEY = "home:inventory_kpis:v6"


def invalidate_inventory_kpis_cache() -> None:
    from django.core.cache import cache

    cache.delete(INVENTORY_KPIS_CACHE_KEY)


def _inventory_kpis(*, force: bool = False) -> dict[str, Any]:
    from django.core.cache import cache

    if not force:
        cached = cache.get(INVENTORY_KPIS_CACHE_KEY)
        if cached:
            return cached

    from oversell.warehouse_slots import (
        WAREHOUSE_SLOTS,
        resolve_warehouse_slots_for_snapshot,
        warehouse_breakdown_ready,
    )

    tag_map = _product_tag_by_sku()
    managed_qs = _managed_metrics_qs(tag_map)
    total_avail = (
        StockSnapshot.objects.aggregate(s=Sum("avail"))["s"] or 0
    )
    low_stock = managed_qs.filter(days_left__lte=LOW_STOCK_DAYS).count()
    urgent_stock = managed_qs.filter(days_left__lte=URGENT_STOCK_DAYS).count()
    stockout_open = StockoutEpisode.objects.filter(is_open=True).count()
    clearance = managed_qs.filter(is_clearance=True).count()
    backlog = managed_qs.filter(sales_tag__in=("滞销", "清尾", "积压")).count()

    from django.db.models import Q

    bucket_agg = managed_qs.aggregate(
        le3=Count("local_sku", filter=Q(days_left__lte=3)),
        d4_7=Count("local_sku", filter=Q(days_left__gt=3, days_left__lte=7)),
        d8_30=Count("local_sku", filter=Q(days_left__gt=7, days_left__lte=30)),
        gt30=Count("local_sku", filter=Q(days_left__gt=30)),
    )
    days_buckets = {
        "le3": int(bucket_agg.get("le3") or 0),
        "4_7": int(bucket_agg.get("d4_7") or 0),
        "8_30": int(bucket_agg.get("d8_30") or 0),
        "gt30": int(bucket_agg.get("gt30") or 0),
    }

    wh_avail_totals = {s.key: 0 for s in WAREHOUSE_SLOTS}
    wh_value_totals = {s.key: 0.0 for s in WAREHOUSE_SLOTS}
    wh_sku_sets: dict[str, set[str]] = {s.key: set() for s in WAREHOUSE_SLOTS}
    wh_sku_unassigned: set[str] = set()
    in_stock_sku_ids: set[str] = set()
    breakdown_ready = False

    cost_map: dict[str, dict[str, Any]] = {}
    for row in PurchaseHeadwayCost.objects.all().only(
        "local_sku", "purchase_price", "headway_price", "total_cost", "product_tag"
    ):
        purchase = float(row.purchase_price or 0)
        headway = float(row.headway_price or 0)
        total_cost = float(row.total_cost or 0) or (purchase + headway)
        cost_map[str(row.local_sku)] = {
            "purchase_price": purchase,
            "headway_price": headway,
            "total_cost": total_cost,
            "product_tag": _norm_product_tag(row.product_tag),
        }

    metrics_map = {
        str(m.local_sku): m
        for m in SkuMetrics.objects.all().only(
            "local_sku", "sales_tag", "sold_7d", "v", "avail"
        )
    }

    inventory_value = 0.0
    by_product_tag_detail: dict[str, dict[str, Any]] = {}
    seen_skus: set[str] = set()

    last_sync = (
        StockSyncJob.objects.filter(status=StockSyncJob.ST_SUCCEEDED)
        .order_by("-finished_at")
        .values_list("stock_source", "finished_at")
        .first()
    )

    for snap in StockSnapshot.objects.all().only(
        "local_sku",
        "avail",
        "langex_avail",
        "lingxing_avail",
        "xinhong_avail",
        "warehouse_avail",
    ):
        sku = str(snap.local_sku)
        seen_skus.add(sku)
        avail = int(snap.avail or 0)
        price = _unit_landed_cost(cost_map.get(sku))
        value = avail * price
        inventory_value += value

        la = int(snap.langex_avail or 0)
        li = int(snap.lingxing_avail or 0)
        xh = int(snap.xinhong_avail or 0)
        wh_raw = getattr(snap, "warehouse_avail", None) or {}
        if warehouse_breakdown_ready(wh_raw):
            breakdown_ready = True
        slot_map = _warehouse_slot_map_with_fallback(
            langex_avail=la,
            lingxing_avail=li,
            xinhong_avail=xh,
            warehouse_avail=wh_raw,
            total_avail=avail,
        )
        for slot in WAREHOUSE_SLOTS:
            qty = int(slot_map.get(slot.key) or 0)
            wh_avail_totals[slot.key] += qty
            wh_value_totals[slot.key] += qty * price
        if avail > 0:
            in_stock_sku_ids.add(sku)
            primary_key = _primary_warehouse_key(slot_map)
            if primary_key:
                wh_sku_sets[primary_key].add(sku)
            else:
                wh_sku_unassigned.add(sku)

        m = metrics_map.get(sku)
        sold_7d = float(m.sold_7d or 0) if m else 0.0
        v = float(m.v or 0) if m else 0.0
        product_tag = (cost_map.get(sku) or {}).get("product_tag") or "未匹配"

        _accum_tag_bucket(
            by_product_tag_detail,
            product_tag,
            units=avail,
            value=value,
            sold_7d=sold_7d,
            v=v,
        )

    for sku, m in metrics_map.items():
        if sku in seen_skus:
            continue
        avail = int(m.avail or 0)
        price = _unit_landed_cost(cost_map.get(sku))
        value = avail * price
        inventory_value += value
        if avail > 0:
            in_stock_sku_ids.add(sku)
            wh_sku_unassigned.add(sku)
        product_tag = (cost_map.get(sku) or {}).get("product_tag") or "未匹配"
        sold_7d = float(m.sold_7d or 0)
        v = float(m.v or 0)
        _accum_tag_bucket(
            by_product_tag_detail,
            product_tag,
            units=avail,
            value=value,
            sold_7d=sold_7d,
            v=v,
        )

    by_tag, by_sales_tag_detail = _sales_tag_distribution(cost_map)

    wh_sku_totals = {k: len(v) for k, v in wh_sku_sets.items()}
    in_stock_sku_count = len(in_stock_sku_ids)
    warehouse_unassigned_sku = len(wh_sku_unassigned)

    sku_with_price = sum(
        1 for c in cost_map.values() if _unit_landed_cost(c) > 0
    )

    payload = {
        "total_avail": int(total_avail or 0),
        "in_stock_sku_count": in_stock_sku_count,
        "warehouse_unassigned_sku": warehouse_unassigned_sku,
        "inventory_value": round(inventory_value, 2),
        "sku_with_price": sku_with_price,
        "low_stock_sku": low_stock,
        "urgent_stock_sku": urgent_stock,
        "stockout_open": stockout_open,
        "clearance_sku": clearance,
        "backlog_sku": backlog,
        "by_sales_tag": by_tag,
        "by_sales_tag_detail": by_sales_tag_detail,
        "by_product_tag": by_product_tag_detail,
        "custom_product_tags": list(CUSTOM_PRODUCT_TAGS) + ["未匹配"],
        "days_left_buckets": days_buckets,
        "warehouse_slots": [
            {
                "key": s.key,
                "label": s.label,
                "avail": int(wh_avail_totals[s.key]),
                "value": round(wh_value_totals[s.key], 2),
                "sku_count": int(wh_sku_totals[s.key]),
            }
            for s in WAREHOUSE_SLOTS
        ],
        "warehouse_avail": {s.key: int(wh_avail_totals[s.key]) for s in WAREHOUSE_SLOTS},
        "warehouse_sku": {s.key: int(wh_sku_totals[s.key]) for s in WAREHOUSE_SLOTS},
        "warehouse_value": {
            s.key: round(wh_value_totals[s.key], 2) for s in WAREHOUSE_SLOTS
        },
        "warehouse_breakdown_ready": breakdown_ready,
        "last_stock_sync": (
            {"source": last_sync[0], "finished_at": last_sync[1].isoformat()}
            if last_sync and last_sync[1]
            else None
        ),
    }
    cache.set(INVENTORY_KPIS_CACHE_KEY, payload, 300)
    return payload


@require_GET
@require_login
def home_inventory_kpis(request):
    """首页库存概览 KPI（独立接口，5 分钟缓存，供总览首屏并行加载）。"""
    return ok(_inventory_kpis())


def _link_health_kpis(shop_ids: list[str] | None) -> dict[str, int]:
    from datetime import date, timedelta

    from oversell.seller_sku_maps import _cross_shop_conflict_sellers

    conflict_sellers = _cross_shop_conflict_sellers()
    map_qs = MapSellerSku.objects.all()
    if shop_ids is not None:
        map_qs = map_qs.filter(shop_id__in=shop_ids)
    conflict_rows = map_qs.filter(seller_sku__in=conflict_sellers).count()

    # 全表扫未映射行极慢；首页待办只看近 90 天
    lookback_start = (date.today() - timedelta(days=90)).isoformat()
    cancelled = ("CANCELLED", "已取消")
    pending_map = (
        OrderLine.objects.filter(create_date__gte=lookback_start)
        .filter(Q(local_sku__isnull=True) | Q(local_sku=""))
        .exclude(map_status="cancelled_skip")
        .exclude(status__in=cancelled)
    )
    if shop_ids is not None:
        pending_map = pending_map.filter(shop_id__in=shop_ids)

    tracking_pending = (
        OrderLine.objects.filter(create_date__gte=lookback_start)
        .exclude(tracking_id="")
        .filter(Q(local_sku__isnull=True) | Q(local_sku=""))
    )
    if shop_ids is not None:
        tracking_pending = tracking_pending.filter(shop_id__in=shop_ids)

    return {
        "cross_shop_conflict_rows": conflict_rows,
        "cross_shop_conflict_sku": len(conflict_sellers),
        "pending_map_lines": pending_map.count(),
        "tracking_unmapped_lines": tracking_pending.count(),
    }


def _stock_source_label(raw: str | None) -> str:
    key = str(raw or "").strip().lower()
    return {"langex": "蓝舸", "lingxing": "领星", "xinhong": "芯宏", "replenish": "待补货"}.get(key, key or "未知")


def _unresolved_stock_sync_failures() -> list[Any]:
    """仍待处理的同步失败：同渠道在失败后尚未出现更新的成功任务。"""
    unresolved: list[Any] = []
    seen_sources: set[str] = set()
    failed_qs = StockSyncJob.objects.filter(status=StockSyncJob.ST_FAILED).order_by(
        "-finished_at", "-id"
    )
    for job in failed_qs:
        src = str(job.stock_source or "langex").strip().lower() or "langex"
        if src in seen_sources:
            continue
        seen_sources.add(src)
        if not job.finished_at:
            unresolved.append(job)
            continue
        recovered = StockSyncJob.objects.filter(
            status=StockSyncJob.ST_SUCCEEDED,
            stock_source=job.stock_source,
            finished_at__gt=job.finished_at,
        ).exists()
        if not recovered:
            unresolved.append(job)
    return unresolved


def _action_todos(user, shop_ids: list[str] | None) -> list[dict[str, Any]]:
    todos: list[dict[str, Any]] = []
    msg_qs = PortalMessage.objects.filter(status=PortalMessage.ST_UNREAD).order_by("-created_at")[:8]
    for m in msg_qs:
        todos.append(
            {
                "kind": "message",
                "id": m.id,
                "title": m.title or m.category or "消息",
                "summary": (m.body or "")[:120],
                "level": m.level or "info",
                "href": f"/app/tiktok/messages?id={m.id}",
            }
        )

    try:
        from oversell.stock_zero_list import count_unseen_stock_zero_events

        unseen_zero = count_unseen_stock_zero_events()
    except Exception:
        unseen_zero = 0
    if unseen_zero:
        todos.append(
            {
                "kind": "stock_zero",
                "title": f"断货清单新增 {unseen_zero} 个 SKU",
                "summary": "共同体库存已归零，请安排虚拟库存调零",
                "level": "warn",
                "href": "/app/tiktok/stock-zero?status=unseen",
            }
        )

    open_stockout = StockoutEpisode.objects.filter(is_open=True).count()
    if open_stockout:
        latest = (
            StockoutEpisode.objects.filter(is_open=True)
            .order_by("-opened_at")
            .values_list("id", flat=True)
            .first()
        )
        href = (
            f"/app/tiktok/stockout-logs?status=open&id={latest}"
            if latest
            else "/app/tiktok/stockout-logs?status=open"
        )
        todos.append(
            {
                "kind": "stockout",
                "id": latest,
                "title": f"断货中 SKU {open_stockout} 个",
                "summary": "查看断货记录并安排补货",
                "level": "warn",
                "href": href,
            }
        )

    try:
        from oversell.sku_alias_sync import unread_count as _alias_unread

        alias_unread = _alias_unread()
    except Exception:
        alias_unread = 0
    if alias_unread:
        todos.append(
            {
                "kind": "sku_alias",
                "title": f"多产品映射有 {alias_unread} 条更新",
                "summary": "飞书表同步产生变更，请在映射和规则页查看更新记录",
                "level": "warn",
                "href": "/app/tiktok/config/mapping",
            }
        )

    try:
        from oversell.replenish import count_pending_replenish

        pending_replenish = count_pending_replenish()
    except Exception:
        pending_replenish = 0
    if pending_replenish:
        todos.append(
            {
                "kind": "replenish",
                "title": f"待补货 SKU {pending_replenish} 个",
                "summary": "蓝舸库存已上涨，请确认后手动推 TikTok",
                "level": "warn",
                "href": "/app/tiktok/oversell?pending_replenish=1",
            }
        )

    try:
        from django.core.cache import cache as _dj_cache

        # 全表可疑映射扫描可达数十秒；总览待办只读缓存，未命中则跳过
        suspicious_total = _dj_cache.get("home:todos:suspicious_maps:v1")
        if suspicious_total is not None and int(suspicious_total or 0) > 0:
            todos.append(
                {
                    "kind": "mapping",
                    "title": f"可疑映射 {int(suspicious_total)} 条",
                    "summary": "命名/出库推断与当前映射不一致，请核对",
                    "level": "warn",
                    "href": "/app/tiktok/config/seller-sku-maps?suspicious=1",
                }
            )
    except Exception:
        pass

    for failed_job in _unresolved_stock_sync_failures()[:3]:
        src = _stock_source_label(failed_job.stock_source)
        todos.append(
            {
                "kind": "sync",
                "id": failed_job.id,
                "title": f"{src}库存同步失败",
                "summary": (failed_job.error or failed_job.message or "")[:100],
                "level": "error",
                "href": (
                    f"/app/tiktok/oversell?sync_failed=1&job_id={failed_job.id}"
                    f"&source={failed_job.stock_source or ''}"
                ),
            }
        )
    return todos[:12]


@require_GET
@require_login
def home_risk_stats(request):
    """首页：供应链 + 链路风险 + 今日待办。"""
    from django.core.cache import cache

    shop_ids = _visible_shop_list(request.user)
    visible = (
        None
        if is_super_admin(request.user)
        or is_finance(request.user)
        or is_team_admin(request.user)
        else shop_ids
    )
    if visible is None:
        scope_tag = "all"
    else:
        import hashlib

        raw = ",".join(sorted(str(s) for s in visible))
        scope_tag = hashlib.md5(raw.encode("utf-8")).hexdigest()[:16]
    cache_key = f"home:risk_stats:v2:{scope_tag}"
    cached = cache.get(cache_key)
    if cached is not None:
        return ok(cached)

    inv = _inventory_kpis()
    link = _link_health_kpis(visible)
    todos = _action_todos(request.user, visible)
    payload = {
        "inventory": inv,
        "link_health": link,
        "todos": todos,
    }
    cache.set(cache_key, payload, 60)
    return ok(payload)


def _shop_health_batch(shop_ids: list[str]) -> dict[str, dict[str, int]]:
    if not shop_ids:
        return {}
    low_skus = set(
        _managed_metrics_qs().filter(days_left__lte=LOW_STOCK_DAYS).values_list(
            "local_sku", flat=True
        )
    )
    stockout_skus = set(
        SkuMetrics.objects.filter(is_stockout=True).values_list("local_sku", flat=True)
    )
    from oversell.seller_sku_maps import _cross_shop_conflict_sellers

    conflict_sellers = _cross_shop_conflict_sellers()

    out: dict[str, dict[str, int]] = {
        sid: {
            "low_stock_listings": 0,
            "stockout_skus": 0,
            "map_conflict_rows": 0,
        }
        for sid in shop_ids
    }
    if low_skus:
        for row in (
            ShopListingSku.objects.filter(
                shop_id__in=shop_ids, is_active=True, local_sku__in=low_skus
            )
            .values("shop_id")
            .annotate(n=Count("id"))
        ):
            out[str(row["shop_id"])]["low_stock_listings"] = int(row["n"])
    if stockout_skus:
        for row in (
            ShopListingSku.objects.filter(
                shop_id__in=shop_ids, is_active=True, local_sku__in=stockout_skus
            )
            .values("shop_id")
            .annotate(n=Count("local_sku", distinct=True))
        ):
            out[str(row["shop_id"])]["stockout_skus"] = int(row["n"])
    for row in (
        MapSellerSku.objects.filter(shop_id__in=shop_ids, seller_sku__in=conflict_sellers)
        .values("shop_id")
        .annotate(n=Count("id"))
    ):
        out[str(row["shop_id"])]["map_conflict_rows"] = int(row["n"])
    return out


def _warn_short_days_left(limit: int = 15) -> list[dict[str, Any]]:
    """可卖天数最短 SKU（默认 Top15）。"""
    out: list[dict[str, Any]] = []
    qs = (
        _managed_metrics_qs()
        .filter(days_left__isnull=False)
        .order_by("days_left", "-v")[: max(1, min(int(limit or 15), 30))]
    )
    for m in qs:
        out.append(
            {
                "local_sku": m.local_sku,
                "days_left": float(m.days_left) if m.days_left is not None else None,
                "avail": m.avail,
                "sales_tag": m.sales_tag,
                "v": m.v,
            }
        )
    return out


def _warn_sales_surge(limit: int = 10) -> list[dict[str, Any]]:
    """近 3 日动销明显高于 7 日均值的 SKU。"""
    out: list[dict[str, Any]] = []
    cap = max(1, min(int(limit or 10), 30))
    qs = _managed_metrics_qs().filter(
        v__gte=5, sold_3d__isnull=False, sold_7d__isnull=False
    ).order_by("-v")[:120]
    for m in qs:
        v3 = float(m.sold_3d or 0) / 3.0
        v7 = float(m.sold_7d or 0) / 7.0
        if v7 <= 0 or v3 <= v7 * 1.3:
            continue
        surge_pct = round((v3 / v7 - 1) * 100, 1)
        out.append(
            {
                "local_sku": m.local_sku,
                "v": m.v,
                "sold_3d": m.sold_3d,
                "days_left": m.days_left,
                "surge_pct": surge_pct,
            }
        )
        if len(out) >= cap:
            break
    return out


def _warn_profit_alert_shops(
    shop_ids: list[str],
    day_stats: dict[str, dict],
    *,
    limit: int = 10,
    min_sales: float = 50.0,
) -> list[dict[str, Any]]:
    """今日有销售且毛利率偏低的店铺。"""
    rows: list[dict[str, Any]] = []
    for sid in shop_ids:
        t = day_stats.get(sid) or {}
        sales = float(t.get("sales") or 0)
        if sales < min_sales:
            continue
        profit = float(t.get("profit") or 0)
        rows.append(
            {
                "shop_id": sid,
                "today_profit": profit,
                "today_sales": sales,
                "profit_rate": round(profit / sales * 100, 2),
            }
        )
    rows.sort(key=lambda x: x["profit_rate"])
    cap = max(1, min(int(limit or 10), 30))
    return rows[:cap]


def _sales_surge_top3() -> list[dict[str, Any]]:
    return _warn_sales_surge(limit=3)


@require_GET
@require_login
def leaderboard_insights(request):
    """榜单增强：预警 Top3、店铺健康、增长指标。"""
    today_d = _mexico_today_date()
    today = today_d.isoformat()
    yesterday = (today_d - timedelta(days=1)).isoformat()
    raw_date = (request.GET.get("date") or "").strip()
    warn_limit = max(1, min(int(request.GET.get("warn_limit") or 3), 30))
    if raw_date and raw_date <= today:
        today = raw_date
        yesterday = (
            __import__("datetime").datetime.strptime(today, "%Y-%m-%d").date()
            - timedelta(days=1)
        ).isoformat()

    from accounts.models import ShopAssignment

    shop_ids = list(
        ShopAssignment.objects.values_list("shop_id", flat=True).distinct()
    )
    day_stats = _shop_day_stats_batch(shop_ids, today)
    y_stats = _shop_day_stats_batch(shop_ids, yesterday)
    health = _shop_health_batch(shop_ids)

    shop_rows = []
    for sid in shop_ids:
        t = day_stats.get(sid) or {}
        y = y_stats.get(sid) or {}
        sales = float(t.get("sales") or 0)
        y_sales = float(y.get("sales") or 0)
        orders = int(t.get("orders") or 0)
        profit_orders = int(
            ProfitOrder.objects.filter(shop_id=sid, create_date=today).count()
        )
        coverage = round(profit_orders / orders * 100, 1) if orders else 0.0
        growth = round((sales - y_sales) / y_sales * 100, 1) if y_sales > 0 else None
        h = health.get(sid) or {}
        shop_rows.append(
            {
                "shop_id": sid,
                "sales_growth_pct": growth,
                "profit_coverage_pct": coverage,
                "low_stock_listings": h.get("low_stock_listings", 0),
                "stockout_skus": h.get("stockout_skus", 0),
                "map_conflict_rows": h.get("map_conflict_rows", 0),
                "health_score": max(
                    0,
                    100
                    - h.get("low_stock_listings", 0) * 2
                    - h.get("stockout_skus", 0) * 5
                    - h.get("map_conflict_rows", 0),
                ),
            }
        )

    warnings = {
        "short_days_left": _warn_short_days_left(warn_limit),
        "sales_surge": _warn_sales_surge(warn_limit),
        "profit_alert_shops": _warn_profit_alert_shops(
            shop_ids, day_stats, limit=warn_limit
        ),
    }

    return ok(
        {
            "date": today,
            "shop_health": shop_rows,
            "warnings": warnings,
        }
    )


@require_GET
@require_login
def supply_dashboard(request):
    """供应链仪表盘。"""
    inv = _inventory_kpis()
    link = _link_health_kpis(None)

    top_low = list(
        SkuMetrics.objects.filter(days_left__isnull=False)
        .order_by("days_left")[:20]
        .values("local_sku", "days_left", "avail", "v", "sales_tag", "life_tag")
    )
    top_v = list(
        SkuMetrics.objects.filter(v__isnull=False)
        .order_by("-v")[:20]
        .values("local_sku", "v", "days_left", "avail", "sales_tag")
    )

    product_tags = {
        str(r.local_sku): _norm_product_tag(r.product_tag)
        for r in PurchaseHeadwayCost.objects.all().only("local_sku", "product_tag")
    }
    for row in top_low:
        row["product_tag"] = product_tags.get(str(row["local_sku"]), "未匹配")
    for row in top_v:
        row["product_tag"] = product_tags.get(str(row["local_sku"]), "未匹配")

    return ok(
        {
            "inventory": inv,
            "link_health": link,
            "top_low_days": top_low,
            "top_daily_sales": top_v,
            "tag_dimensions": {
                "by_sales_tag": inv.get("by_sales_tag_detail") or {},
                "by_product_tag": inv.get("by_product_tag") or {},
                "custom_product_tags": inv.get("custom_product_tags") or [],
            },
        }
    )


@require_GET
@require_login
def outbound_summary(request):
    """出库匹配概览。"""
    from datetime import date, timedelta

    from django.core.cache import cache

    cache_key = "home:outbound_summary:v2"
    cached = cache.get(cache_key)
    if cached is not None:
        return ok(cached)

    cancelled = ("CANCELLED", "已取消")
    # 全历史 OrderLine 计数极慢；概览只统计近 90 天有物流单
    lookback_start = (date.today() - timedelta(days=90)).isoformat()
    total_tracking = MapTracking.objects.count()
    recent_lines = (
        OrderLine.objects.filter(create_date__gte=lookback_start)
        .exclude(tracking_id="")
        .exclude(status__in=cancelled)
    )
    agg = recent_lines.aggregate(
        lines_with_tracking=Count("line_key"),
        mapped_lines=Count(
            "line_key",
            filter=~Q(local_sku__isnull=True) & ~Q(local_sku=""),
        ),
        pending_lines=Count(
            "line_key",
            filter=Q(local_sku__isnull=True) | Q(local_sku=""),
        ),
    )
    pack_pending = MapTracking.objects.filter(
        Q(pack_state__isnull=True) | Q(pack_state="")
    ).count()

    sample_pending = list(
        OrderLine.objects.filter(create_date__gte=lookback_start)
        .filter(Q(local_sku__isnull=True) | Q(local_sku=""))
        .exclude(tracking_id="")
        .exclude(status__in=cancelled)
        .order_by("-updated_at")[:30]
        .values("shop_id", "order_id", "seller_sku", "tracking_id", "map_status", "updated_at")
    )

    payload = {
        "tracking_maps": total_tracking,
        "lines_with_tracking": int(agg.get("lines_with_tracking") or 0),
        "mapped_lines": int(agg.get("mapped_lines") or 0),
        "pending_lines": int(agg.get("pending_lines") or 0),
        "pack_state_pending": pack_pending,
        "sample_pending": sample_pending,
        "lookback_days": 90,
    }
    cache.set(cache_key, payload, 90)
    return ok(payload)


@require_GET
@require_login
def sku_360(request):
    """单 SKU 全景：销量、库存、映射、链接、毛利。"""
    raw_sku = (request.GET.get("local_sku") or "").strip()
    if not raw_sku:
        return fail("local_sku required", status=400)

    from . import tiktok_bridge  # noqa: F401
    from profit.cost_catalog import (
        catalog_local_sku_key,
        catalog_product_info,
        is_known_local_sku,
        known_local_sku_key,
    )

    if not is_known_local_sku(raw_sku):
        return fail(
            "该 SKU 不在毛利配置的产品信息或产品管理中，无法查看详情（可能是历史脏数据）",
            status=404,
        )
    local_sku = known_local_sku_key(raw_sku) or catalog_local_sku_key(raw_sku) or raw_sku
    product_info = catalog_product_info(local_sku)

    metrics = SkuMetrics.objects.filter(local_sku=local_sku).first()
    if not metrics:
        for alt in (raw_sku,):
            if alt != local_sku:
                metrics = SkuMetrics.objects.filter(local_sku=alt).first()
                if metrics:
                    break
    stock = StockSnapshot.objects.filter(local_sku=local_sku).first()
    if not stock and local_sku != raw_sku:
        stock = StockSnapshot.objects.filter(local_sku=raw_sku).first()

    maps = list(
        MapSellerSku.objects.filter(local_sku=local_sku)
        .order_by("-hits")[:50]
        .values("shop_id", "seller_sku", "hits", "updated_at")
    )
    seller_maps = [
        row
        for row in MapSellerSku.objects.filter(seller_sku=local_sku)
        .order_by("-hits")[:20]
        .values("shop_id", "local_sku", "hits")
        if is_known_local_sku(str(row.get("local_sku") or ""))
    ]
    listings = list(
        ShopListingSku.objects.filter(local_sku=local_sku, is_active=True)
        .order_by("-last_seen_at")[:30]
        .values("shop_id", "seller_sku", "product_title", "match_source")
    )

    today = _mexico_today_str()
    start_7 = (_mexico_today_date() - timedelta(days=6)).isoformat()
    profit_7 = ProfitOrder.objects.filter(
        local_sku=local_sku, create_date__gte=start_7
    ).aggregate(
        sales=_sum_sales_excl_unpaid(),
        profit=_sum_profit_excl_unpaid(),
        orders=Count("id"),
    )
    orders_today = (
        OrderLine.objects.filter(local_sku=local_sku, create_date=today)
        .exclude(status__in=("CANCELLED", "已取消"))
        .aggregate(qty=Sum("qty"), lines=Count("line_key"))
    )

    stockout = StockoutEpisode.objects.filter(local_sku=local_sku, is_open=True).first()

    return ok(
        {
            "local_sku": local_sku,
            "product_info": product_info or None,
            "metrics": (
                {
                    "avail": metrics.avail,
                    "v": metrics.v,
                    "days_left": metrics.days_left,
                    "sales_tag": metrics.sales_tag,
                    "life_tag": metrics.life_tag,
                    "sold_3d": metrics.sold_3d,
                    "sold_7d": metrics.sold_7d,
                    "is_stockout": metrics.is_stockout,
                    "is_clearance": metrics.is_clearance,
                }
                if metrics
                else None
            ),
            "stock": (
                {
                    "avail": stock.avail,
                    "langex_avail": stock.langex_avail,
                    "lingxing_avail": stock.lingxing_avail,
                    "xinhong_avail": stock.xinhong_avail,
                    "source": stock.source,
                    "updated_at": stock.updated_at.isoformat() if stock.updated_at else None,
                }
                if stock
                else None
            ),
            "seller_maps": maps,
            "as_seller_sku": seller_maps,
            "listings": listings,
            "profit_7d": {
                "sales": float(profit_7["sales"] or 0),
                "profit": float(profit_7["profit"] or 0),
                "orders": int(profit_7["orders"] or 0),
            },
            "orders_today": {
                "qty": int(orders_today["qty"] or 0),
                "lines": int(orders_today["lines"] or 0),
            },
            "stockout_open": bool(stockout),
        }
    )
