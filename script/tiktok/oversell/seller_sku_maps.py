"""卖家 SKU → 本地 SKU 字典：查询、冲突分析、门户维护。"""

from __future__ import annotations

import time
from collections import Counter, defaultdict
from typing import Any

from django.db.models import Count, Q
from django.utils import timezone

from .db import init_db, normalize_seller_sku_key
from .sku_alias import resolve_naming_to_local_sku

_CROSS_SELLERS_TTL_SEC = 120.0
_SUSPICIOUS_IDS_TTL_SEC = 180.0
_cross_sellers_cache: set[str] | None = None
_cross_sellers_cached_at: float = 0.0
_cross_locals_cache: dict[str, set[str]] | None = None
_suspicious_ids_cache: dict[str, tuple[float, list[int]]] = {}


def _invalidate_cross_shop_cache() -> None:
    global _cross_sellers_cache, _cross_sellers_cached_at, _cross_locals_cache, _suspicious_ids_cache
    _cross_sellers_cache = None
    _cross_sellers_cached_at = 0.0
    _cross_locals_cache = None
    _suspicious_ids_cache = {}


def _cross_shop_conflict_sellers(*, refresh: bool = False) -> set[str]:
    global _cross_sellers_cache, _cross_sellers_cached_at
    now = time.monotonic()
    if (
        not refresh
        and _cross_sellers_cache is not None
        and now - _cross_sellers_cached_at < _CROSS_SELLERS_TTL_SEC
    ):
        return _cross_sellers_cache

    init_db()
    from oversell_app.models import MapSellerSku

    sellers = set(
        MapSellerSku.objects.values("seller_sku")
        .annotate(n_locals=Count("local_sku", distinct=True))
        .filter(n_locals__gt=1)
        .values_list("seller_sku", flat=True)
    )
    _cross_sellers_cache = sellers
    _cross_sellers_cached_at = now
    return sellers


def _cross_shop_locals_for_sellers(sellers: list[str]) -> dict[str, set[str]]:
    if not sellers:
        return {}
    init_db()
    from oversell_app.models import MapSellerSku

    out: dict[str, set[str]] = defaultdict(set)
    for seller, local in MapSellerSku.objects.filter(seller_sku__in=sellers).values_list(
        "seller_sku", "local_sku"
    ):
        out[str(seller)].add(str(local))
    return dict(out)


def _tracking_hints_batch(
    pairs: list[tuple[str, str]],
    *,
    limit_per_pair: int = 80,
) -> dict[tuple[str, str], dict[str, Any]]:
    """批量推断 (shop_id, seller_sku) → tracking 多数 local_sku。"""
    if not pairs:
        return {}

    init_db()
    from oversell_app.models import MapTracking, OrderLine

    from outbound_tracking import normalize_tracking_id

    from . import config as cfg

    pair_set = set(pairs)
    shops = {p[0] for p in pairs}
    sellers = {p[1] for p in pairs}

    buckets: dict[tuple[str, str], list[str]] = defaultdict(list)
    qs = (
        OrderLine.objects.filter(shop_id__in=shops, seller_sku__in=sellers)
        .exclude(tracking_id="")
        .exclude(map_status=cfg.MAP_STATUS_CANCELLED_SKIP)
        .order_by("-updated_at")
        .values_list("shop_id", "seller_sku", "tracking_id")
    )
    for shop_id, seller_sku, tracking_id in qs.iterator(chunk_size=4000):
        key = (str(shop_id), str(seller_sku))
        if key not in pair_set or len(buckets[key]) >= limit_per_pair:
            continue
        tid = normalize_tracking_id(tracking_id)
        if tid:
            buckets[key].append(tid)

    all_tids = {tid for tids in buckets.values() for tid in tids}
    tracking_map: dict[str, str] = {}
    if all_tids:
        for tid, local in MapTracking.objects.filter(tracking_id__in=all_tids).values_list(
            "tracking_id", "local_sku"
        ):
            loc = str(local or "").strip()
            if loc:
                tracking_map[str(tid)] = loc

    out: dict[tuple[str, str], dict[str, Any]] = {}
    for key, tids in buckets.items():
        counts: Counter[str] = Counter()
        samples = 0
        for tid in tids:
            loc = tracking_map.get(tid)
            if not loc:
                continue
            counts[loc] += 1
            samples += 1
        if not counts:
            out[key] = {"local_sku": "", "samples": 0, "confidence": 0.0}
            continue
        best, n = counts.most_common(1)[0]
        out[key] = {
            "local_sku": best,
            "samples": samples,
            "confidence": round(n / max(samples, 1), 3),
            "alternatives": dict(counts.most_common(3)),
        }
    for key in pair_set:
        out.setdefault(key, {"local_sku": "", "samples": 0, "confidence": 0.0})
    return out


def _tracking_hints_for_sellers(
    sellers: set[str],
    *,
    shop_ids: set[str] | None = None,
    limit_per_pair: int = 80,
) -> dict[tuple[str, str], dict[str, Any]]:
    """对一批 seller_sku 一次性批量推断 tracking（避免分块重复扫订单表）。"""
    if not sellers:
        return {}

    init_db()
    from oversell_app.models import MapTracking, OrderLine

    from outbound_tracking import normalize_tracking_id

    from . import config as cfg

    buckets: dict[tuple[str, str], list[str]] = defaultdict(list)
    filled: set[tuple[str, str]] = set()
    max_pairs = len(sellers) * len(shop_ids) if shop_ids else None

    ol = OrderLine.objects.filter(seller_sku__in=sellers).exclude(tracking_id="").exclude(
        map_status=cfg.MAP_STATUS_CANCELLED_SKIP
    )
    if shop_ids:
        ol = ol.filter(shop_id__in=shop_ids)
    ol = ol.order_by("-updated_at").values_list("shop_id", "seller_sku", "tracking_id")

    for shop_id, seller_sku, tracking_id in ol.iterator(chunk_size=8000):
        key = (str(shop_id), str(seller_sku))
        if key in filled:
            continue
        tid = normalize_tracking_id(tracking_id)
        if not tid:
            continue
        buckets[key].append(tid)
        if len(buckets[key]) >= limit_per_pair:
            filled.add(key)
            if max_pairs is not None and len(filled) >= max_pairs:
                break

    all_tids = {tid for tids in buckets.values() for tid in tids}
    tracking_map: dict[str, str] = {}
    if all_tids:
        for tid, local in MapTracking.objects.filter(tracking_id__in=all_tids).values_list(
            "tracking_id", "local_sku"
        ):
            loc = str(local or "").strip()
            if loc:
                tracking_map[str(tid)] = loc

    out: dict[tuple[str, str], dict[str, Any]] = {}
    for key, tids in buckets.items():
        counts: Counter[str] = Counter()
        samples = 0
        for tid in tids:
            loc = tracking_map.get(tid)
            if not loc:
                continue
            counts[loc] += 1
            samples += 1
        if not counts:
            out[key] = {"local_sku": "", "samples": 0, "confidence": 0.0}
            continue
        best, n = counts.most_common(1)[0]
        out[key] = {
            "local_sku": best,
            "samples": samples,
            "confidence": round(n / max(samples, 1), 3),
        }
    return out


def _naming_cache_for_sellers(sellers: list[str]) -> dict[str, tuple[str | None, str]]:
    cache: dict[str, tuple[str | None, str]] = {}
    for seller in sellers:
        if seller not in cache:
            cache[seller] = resolve_naming_to_local_sku(seller)
    return cache


def _suspicious_cache_key(shop_id: str, q: str) -> str:
    return f"{shop_id.strip()}|{q.strip()}"


def _get_cached_suspicious_ids(key: str) -> list[int] | None:
    hit = _suspicious_ids_cache.get(key)
    if not hit:
        return None
    cached_at, ids = hit
    if time.monotonic() - cached_at >= _SUSPICIOUS_IDS_TTL_SEC:
        _suspicious_ids_cache.pop(key, None)
        return None
    return ids


def _set_cached_suspicious_ids(key: str, ids: list[int]) -> None:
    _suspicious_ids_cache[key] = (time.monotonic(), ids)


def _is_suspicious(
    *,
    local_sku: str,
    naming_local: str | None,
    naming_status: str,
    track: dict[str, Any],
) -> bool:
    if track.get("local_sku") and int(track.get("samples") or 0) >= 2:
        if str(local_sku) != str(track["local_sku"]) and float(track.get("confidence") or 0) >= 0.6:
            return True
    if naming_local and naming_local != local_sku and naming_status.startswith("naming"):
        if not track.get("local_sku"):
            return True
    return False


def _row_to_item(
    m: Any,
    *,
    cross_locals: dict[str, set[str]],
    track: dict[str, Any],
    naming: tuple[str | None, str] | None = None,
) -> dict[str, Any]:
    if naming is None:
        naming_local, naming_status = resolve_naming_to_local_sku(m.seller_sku)
    else:
        naming_local, naming_status = naming
    locals_all = cross_locals.get(m.seller_sku) or {m.local_sku}
    cross = len(locals_all) > 1
    suspicious = _is_suspicious(
        local_sku=str(m.local_sku),
        naming_local=naming_local,
        naming_status=naming_status,
        track=track,
    )
    return {
        "id": m.id,
        "shop_id": m.shop_id,
        "seller_sku": m.seller_sku,
        "local_sku": m.local_sku,
        "hits": int(m.hits or 0),
        "updated_at": m.updated_at.isoformat() if m.updated_at else None,
        "naming_local_sku": naming_local or "",
        "naming_status": naming_status,
        "tracking_local_sku": track.get("local_sku") or "",
        "tracking_samples": int(track.get("samples") or 0),
        "tracking_confidence": float(track.get("confidence") or 0),
        "cross_shop_conflict": cross,
        "cross_shop_locals": sorted(locals_all),
        "suspicious": suspicious,
    }


def list_seller_sku_maps(
    *,
    q: str = "",
    shop_id: str = "",
    conflict_only: bool = False,
    suspicious_only: bool = False,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    init_db()
    from oversell_app.models import MapSellerSku

    page = max(1, page)
    page_size = max(1, min(200, page_size))

    qs = MapSellerSku.objects.all()
    if shop_id:
        qs = qs.filter(shop_id=shop_id.strip())
    if q:
        qs = qs.filter(Q(seller_sku__icontains=q) | Q(local_sku__icontains=q))

    conflict_sellers = _cross_shop_conflict_sellers()
    if conflict_only:
        qs = qs.filter(seller_sku__in=conflict_sellers)

    qs = qs.order_by("-updated_at", "-hits", "-id")

    if suspicious_only:
        return _list_seller_sku_maps_suspicious(
            qs=qs,
            page=page,
            page_size=page_size,
            conflict_sellers=conflict_sellers,
            shop_id=shop_id.strip(),
            q=q.strip(),
        )

    total = qs.count()
    total_pages = max(1, (total + page_size - 1) // page_size) if total else 1
    if page > total_pages:
        page = total_pages
    offset = (page - 1) * page_size
    page_rows = list(qs[offset : offset + page_size])

    sellers_on_page = list({str(m.seller_sku) for m in page_rows})
    cross_locals = _cross_shop_locals_for_sellers(sellers_on_page)
    track_map = _tracking_hints_batch([(m.shop_id, m.seller_sku) for m in page_rows])
    page_items = [
        _row_to_item(
            m,
            cross_locals=cross_locals,
            track=track_map.get((m.shop_id, m.seller_sku), {}),
        )
        for m in page_rows
    ]

    return {
        "items": page_items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "summary": analyze_seller_sku_summary(conflict_sellers=conflict_sellers),
    }


def _list_seller_sku_maps_suspicious(
    *,
    qs,
    page: int,
    page_size: int,
    conflict_sellers: set[str],
    shop_id: str = "",
    q: str = "",
) -> dict[str, Any]:
    """可疑筛选：一次 bulk tracking + 命名缓存，结果短期缓存。"""
    from oversell_app.models import MapSellerSku

    cache_key = _suspicious_cache_key(shop_id, q)
    suspicious_ids = _get_cached_suspicious_ids(cache_key)
    cross_locals = _cross_shop_locals_for_sellers(list(conflict_sellers))

    if suspicious_ids is None:
        seller_rows = list(qs.values_list("id", "shop_id", "seller_sku", "local_sku"))
        if not seller_rows:
            suspicious_ids = []
        else:
            sellers = {str(r[2]) for r in seller_rows}
            shop_ids = {str(r[1]) for r in seller_rows}
            naming_cache = _naming_cache_for_sellers(list(sellers))
            track_map = _tracking_hints_for_sellers(sellers, shop_ids=shop_ids)
            suspicious_ids = []
            for row_id, shop, seller_sku, local_sku in seller_rows:
                shop_key = str(shop)
                seller_key = str(seller_sku)
                naming_local, naming_status = naming_cache.get(seller_key, (None, ""))
                track = track_map.get((shop_key, seller_key), {})
                if _is_suspicious(
                    local_sku=str(local_sku),
                    naming_local=naming_local,
                    naming_status=naming_status,
                    track=track,
                ):
                    suspicious_ids.append(int(row_id))
        _set_cached_suspicious_ids(cache_key, suspicious_ids)

    total = len(suspicious_ids)
    total_pages = max(1, (total + page_size - 1) // page_size) if total else 1
    if page > total_pages:
        page = total_pages
    offset = (page - 1) * page_size
    id_slice = suspicious_ids[offset : offset + page_size]
    if not id_slice:
        return {
            "items": [],
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
            "summary": analyze_seller_sku_summary(conflict_sellers=conflict_sellers),
        }

    page_rows = list(
        MapSellerSku.objects.filter(id__in=id_slice).only(
            "id", "shop_id", "seller_sku", "local_sku", "hits", "updated_at"
        )
    )
    rows_by_id = {m.id: m for m in page_rows}
    page_rows = [rows_by_id[i] for i in id_slice if i in rows_by_id]

    sellers_on_page = list({str(m.seller_sku) for m in page_rows})
    page_cross = {s: cross_locals.get(s, set()) for s in sellers_on_page}
    naming_cache = _naming_cache_for_sellers(sellers_on_page)
    track_map = _tracking_hints_batch([(m.shop_id, m.seller_sku) for m in page_rows])
    page_items = [
        _row_to_item(
            m,
            cross_locals=page_cross,
            track=track_map.get((m.shop_id, m.seller_sku), {}),
            naming=naming_cache.get(str(m.seller_sku)),
        )
        for m in page_rows
    ]
    return {
        "items": page_items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "summary": analyze_seller_sku_summary(conflict_sellers=conflict_sellers),
    }


def analyze_seller_sku_summary(*, conflict_sellers: set[str] | None = None) -> dict[str, int]:
    init_db()
    from oversell_app.models import MapSellerSku

    total_rows = MapSellerSku.objects.count()
    distinct_seller_sku = MapSellerSku.objects.values("seller_sku").distinct().count()
    if conflict_sellers is None:
        conflict_sellers = _cross_shop_conflict_sellers()
    return {
        "total_rows": total_rows,
        "distinct_seller_sku": distinct_seller_sku,
        "cross_shop_conflict_sku": len(conflict_sellers),
    }


def upsert_seller_sku_map(
    *,
    shop_id: str,
    seller_sku: str,
    local_sku: str,
    reapply_orders: bool = True,
) -> dict[str, Any]:
    """更新/创建映射，可选回填已错映射的订单行。"""
    init_db()
    from oversell_app.models import MapSellerSku, OrderLine

    from .db import bump_seller_sku_map

    sid = str(shop_id or "").strip()
    seller = normalize_seller_sku_key(seller_sku)
    local = str(local_sku or "").strip()
    if not sid or not seller or not local:
        raise ValueError("shop_id、seller_sku、local_sku 均不能为空")

    bump_seller_sku_map(seller, local, shop_id=sid)
    obj = MapSellerSku.objects.get(shop_id=sid, seller_sku=seller)
    _invalidate_cross_shop_cache()

    orders_updated = 0
    if reapply_orders:
        orders_updated = OrderLine.objects.filter(
            shop_id=sid,
            seller_sku=seller,
        ).exclude(local_sku=local).update(
            local_sku=local,
            map_status="manual_map",
            updated_at=timezone.now(),
        )

    from oversell_app.models import ShopListingSku

    listings_updated = (
        ShopListingSku.objects.filter(shop_id=sid, seller_sku=seller)
        .exclude(local_sku=local)
        .update(
            local_sku=local,
            match_source=ShopListingSku.MATCH_MANUAL,
            matched_at=timezone.now(),
        )
    )

    return {
        "id": obj.id,
        "shop_id": sid,
        "seller_sku": seller,
        "local_sku": local,
        "hits": obj.hits,
        "orders_updated": orders_updated,
        "listings_updated": listings_updated,
    }


def fix_seller_sku_all_shops(seller_sku: str, local_sku: str) -> dict[str, int]:
    """同一 seller_sku 在所有店铺统一 local_sku（人工纠偏）。"""
    init_db()
    from oversell_app.models import MapSellerSku, OrderLine, ShopListingSku

    seller = normalize_seller_sku_key(seller_sku)
    local = str(local_sku or "").strip()
    if not seller or not local:
        raise ValueError("seller_sku、local_sku 不能为空")

    now = timezone.now()
    maps_updated = MapSellerSku.objects.filter(seller_sku=seller).update(
        local_sku=local,
        updated_at=now,
    )
    orders_updated = OrderLine.objects.filter(seller_sku=seller).exclude(
        local_sku=local
    ).update(local_sku=local, map_status="manual_map", updated_at=now)
    listings_updated = (
        ShopListingSku.objects.filter(seller_sku=seller)
        .exclude(local_sku=local)
        .update(
            local_sku=local,
            match_source=ShopListingSku.MATCH_MANUAL,
            matched_at=now,
        )
    )
    _invalidate_cross_shop_cache()
    return {
        "maps_updated": maps_updated,
        "orders_updated": orders_updated,
        "listings_updated": listings_updated,
    }


def fix_seller_sku_prefix_all_shops(prefix: str, local_sku: str) -> dict[str, int]:
    """同一前缀（如 MX-FHM）下所有卖家 SKU 全店统一 local_sku。"""
    init_db()
    from oversell_app.models import MapSellerSku, OrderLine, ShopListingSku, SkuMetrics, StockSnapshot

    pre = str(prefix or "").strip()
    local = str(local_sku or "").strip()
    if not pre or not local:
        raise ValueError("prefix、local_sku 不能为空")

    now = timezone.now()
    map_qs = MapSellerSku.objects.filter(seller_sku__startswith=pre)
    order_qs = OrderLine.objects.filter(seller_sku__startswith=pre)
    listing_qs = ShopListingSku.objects.filter(seller_sku__startswith=pre)

    maps_updated = map_qs.exclude(local_sku=local).update(local_sku=local, updated_at=now)
    orders_updated = order_qs.exclude(local_sku=local).update(
        local_sku=local, map_status="manual_map", updated_at=now
    )
    listings_updated = listing_qs.exclude(local_sku=local).update(
        local_sku=local,
        match_source=ShopListingSku.MATCH_MANUAL,
        matched_at=now,
    )

    phantom_qs = StockSnapshot.objects.filter(
        local_sku__startswith=pre,
        langex_avail__isnull=True,
        lingxing_avail__isnull=True,
        xinhong_avail__isnull=True,
    )
    phantom_skus = list(phantom_qs.values_list("local_sku", flat=True))
    metrics_deleted, _ = SkuMetrics.objects.filter(local_sku__in=phantom_skus).delete()
    stock_deleted, _ = phantom_qs.delete()
    _invalidate_cross_shop_cache()

    return {
        "maps_updated": maps_updated,
        "orders_updated": orders_updated,
        "listings_updated": listings_updated,
        "phantom_stock_deleted": stock_deleted,
        "phantom_metrics_deleted": metrics_deleted,
    }
