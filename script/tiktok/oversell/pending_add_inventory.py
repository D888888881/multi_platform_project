"""待加库存链接清单：蓝舸有库存 + TikTok 线上缓存库存为 0 的链接扫描。"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any, Callable

from django.db.models import Q
from django.utils import timezone

from . import config as cfg
from .adjust_log import _shop_name_map
from .db import stock_avail_map
from .link_guard import filter_links_for_plan
from .sku_links import (
    _AliasIndex,
    fetch_listing_inventories,
    load_inventory_cache_for_keys,
)

ProgressFn = Callable[[str, int, int, str], None]


def _setup_django() -> None:
    import django

    django.setup()


def _tiktok_product_edit_url(product_id: str) -> str:
    pid = str(product_id or "").strip()
    if not pid:
        return ""
    return f"https://seller-mx.tiktok.com/product/edit/{pid}"


def _portal_sku_links_url(product_id: str) -> str:
    pid = str(product_id or "").strip()
    if not pid:
        return ""
    return f"/app/tiktok/sku-links?product_id={pid}"


def _parse_fetched_at(raw: str | None) -> datetime | None:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        return datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None


def _pending_add_inv_langex_max() -> int:
    return int(getattr(cfg, "PENDING_ADD_INV_SKIP_REFRESH_LANGEX_MAX", 5) or 5)


def _langex_qualifies_for_pending_add_inv(avail: int) -> bool:
    """蓝舸库存须严格大于阈值才纳入待加库存清单。"""
    return int(avail or 0) > _pending_add_inv_langex_max()


def _load_stocked_canons() -> tuple[list[str], dict[str, int], _AliasIndex]:
    _setup_django()
    from oversell_app.models import StockSnapshot

    alias = _AliasIndex()
    canon_langex: dict[str, int] = {}
    stocked_canons: list[str] = []
    seen: set[str] = set()

    for row in StockSnapshot.objects.filter(langex_avail__gt=0).only(
        "local_sku", "langex_avail"
    ):
        sku = str(row.local_sku or "").strip()
        if not sku:
            continue
        members = alias.members(sku)
        canon = members[0] if members else sku
        avail = int(row.langex_avail or 0)
        if avail <= 0 or canon in seen:
            if avail > canon_langex.get(canon, 0):
                canon_langex[canon] = avail
            continue
        seen.add(canon)
        stocked_canons.append(canon)
        canon_langex[canon] = avail

    stocked_canons.sort(key=lambda s: (-canon_langex.get(s, 0), s))
    return stocked_canons, canon_langex, alias


def _listing_keys_with_zero_inventory(
    keys: set[tuple[str, str, str]],
    *,
    chunk_size: int = 400,
) -> set[tuple[str, str, str]]:
    if not keys:
        return set()
    _setup_django()
    from oversell_app.models import ListingInventoryCache

    out: set[tuple[str, str, str]] = set()
    keys_list = list(keys)
    for i in range(0, len(keys_list), chunk_size):
        chunk = keys_list[i : i + chunk_size]
        q = Q()
        for shop_id, product_id, sku_id in chunk:
            q |= Q(shop_id=shop_id, product_id=product_id, sku_id=sku_id)
        if not chunk:
            continue
        for shop_id, product_id, sku_id in ListingInventoryCache.objects.filter(
            q, inventory=0
        ).values_list("shop_id", "product_id", "sku_id"):
            out.add(
                (str(shop_id or ""), str(product_id or ""), str(sku_id or ""))
            )
    return out


def load_dismissed_skus() -> set[str]:
    _setup_django()
    from oversell_app.models import PendingAddInvDismiss

    return {
        str(x).strip()
        for x in PendingAddInvDismiss.objects.values_list("local_sku", flat=True)
        if str(x).strip()
    }


def _link_cache_fresh(
    key: tuple[str, str, str],
    cache_map: dict[tuple[str, str, str], dict[str, Any]],
    *,
    cutoff: datetime,
) -> bool:
    """单链接缓存是否在 cutoff 之后刷新过。"""
    hit = cache_map.get(key)
    fetched = _parse_fetched_at((hit or {}).get("inventory_fetched_at"))
    return fetched is not None and fetched >= cutoff


def _collect_stocked_catalog_links(
    stocked_canons: list[str],
    *,
    alias: _AliasIndex,
    progress_cb: ProgressFn | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    """一次扫商品目录收集有库存 SKU 的全部在售链接（替代分批 _batch_collect_zero_listings）。"""
    _setup_django()
    from oversell_app.models import ShopListingSku

    if not stocked_canons:
        return {}, []

    member_to_canon: dict[str, str] = {}
    stocked_set = set(stocked_canons)
    for canon in stocked_canons:
        for m in alias.members(canon):
            mm = str(m or "").strip()
            if mm:
                member_to_canon[mm] = canon

    by_canon: dict[str, list[dict[str, Any]]] = defaultdict(list)
    all_links: list[dict[str, Any]] = []
    link_index: dict[tuple[str, str, str], dict[str, Any]] = {}
    seen_keys: set[tuple[str, str, str]] = set()
    rows = 0

    for ls in (
        ShopListingSku.objects.filter(
            local_sku__in=list(member_to_canon.keys()),
            is_active=True,
            product_status__iexact="ACTIVATE",
        )
        .exclude(product_id="")
        .exclude(sku_id="")
        .only(
            "shop_id",
            "local_sku",
            "seller_sku",
            "product_id",
            "sku_id",
            "product_title",
        )
        .iterator(chunk_size=5000)
    ):
        rows += 1
        if cancel_check and cancel_check() and rows % 3000 == 0:
            raise RuntimeError("cancelled")

        local = str(ls.local_sku or "").strip()
        canon = member_to_canon.get(local) or local
        if canon not in stocked_set:
            continue

        key = (
            str(ls.shop_id or ""),
            str(ls.product_id or ""),
            str(ls.sku_id or ""),
        )
        if not all(key) or key in seen_keys:
            continue
        seen_keys.add(key)
        lk = {
            "shop_id": key[0],
            "local_sku": local,
            "seller_sku": str(ls.seller_sku or ""),
            "product_id": key[1],
            "sku_id": key[2],
            "product_title": str(ls.product_title or ""),
        }
        link_index[key] = lk
        all_links.append(lk)
        by_canon[canon].append(lk)

        if progress_cb and rows % 5000 == 0:
            progress_cb(
                "refresh",
                0,
                1,
                f"扫描商品目录 {rows} 行，已收集 {len(all_links)} 条链接…",
            )

    if progress_cb:
        progress_cb(
            "refresh",
            0,
            1,
            f"目录扫描完成：{len(stocked_canons)} SKU / {len(all_links)} 条链接",
        )
    return dict(by_canon), all_links


def _count_unique_products(links: list[dict[str, Any]]) -> int:
    return len(
        {
            (str(lk.get("shop_id") or ""), str(lk.get("product_id") or ""))
            for lk in links
            if str(lk.get("shop_id") or "").strip()
            and str(lk.get("product_id") or "").strip()
        }
    )


def refresh_stocked_sku_inventories(
    *,
    progress_cb: ProgressFn | None = None,
    cancel_check: Callable[[], bool] | None = None,
    fresh_hours: int | None = None,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """
    仅对蓝舸有库存 SKU 批量刷新 TikTok 线上库存缓存。
    按链接粒度跳过近 fresh_hours 内已刷新的条目（force_refresh 时忽略该跳过）；
    蓝舸库存 ≤ 阈值时不刷新（仅用缓存）。
    按 (shop, product) 去重后拉 get_product。
    """
    stocked_canons, canon_langex, alias = _load_stocked_canons()
    if not stocked_canons:
        return {
            "stocked_skus": 0,
            "skipped_fresh_links": 0,
            "links_to_refresh": 0,
            "links_refreshed": 0,
            "products_to_refresh": 0,
            "products_refreshed": 0,
        }

    hours = int(fresh_hours if fresh_hours is not None else cfg.PENDING_ADD_INV_CACHE_FRESH_HOURS)
    hours = max(1, hours)
    cutoff = timezone.now() - timedelta(hours=hours)

    by_canon_links, all_links = _collect_stocked_catalog_links(
        stocked_canons,
        alias=alias,
        progress_cb=progress_cb,
        cancel_check=cancel_check,
    )

    if not all_links:
        return {
            "stocked_skus": len(stocked_canons),
            "skipped_fresh_links": 0,
            "links_to_refresh": 0,
            "links_refreshed": 0,
            "products_to_refresh": 0,
            "products_refreshed": 0,
            "fresh_hours": hours,
        }

    all_keys = [
        (
            str(lk.get("shop_id") or ""),
            str(lk.get("product_id") or ""),
            str(lk.get("sku_id") or ""),
        )
        for lk in all_links
    ]
    cache_map = load_inventory_cache_for_keys(all_keys)

    skip_langex_max = _pending_add_inv_langex_max()
    member_to_canon: dict[str, str] = {}
    for canon in stocked_canons:
        for m in alias.members(canon):
            mm = str(m or "").strip()
            if mm:
                member_to_canon[mm] = canon

    refresh_links: list[dict[str, Any]] = []
    skipped_fresh = 0
    skipped_low_stock_links = 0
    skipped_low_stock_skus: set[str] = set()
    for lk in all_links:
        key = (
            str(lk.get("shop_id") or ""),
            str(lk.get("product_id") or ""),
            str(lk.get("sku_id") or ""),
        )
        local = str(lk.get("local_sku") or "").strip()
        canon = member_to_canon.get(local) or local
        langex = int(canon_langex.get(canon) or 0)
        if langex <= skip_langex_max:
            skipped_low_stock_links += 1
            if canon:
                skipped_low_stock_skus.add(canon)
            continue
        if not force_refresh and _link_cache_fresh(key, cache_map, cutoff=cutoff):
            skipped_fresh += 1
            continue
        refresh_links.append(lk)

    products_to_refresh = _count_unique_products(refresh_links)
    total_links = len(refresh_links)

    if progress_cb:
        progress_cb(
            "refresh",
            0,
            max(1, products_to_refresh or total_links or 1),
            (
                f"需刷新 {total_links} 条链接 / {products_to_refresh} 个商品"
                f"（跳过 {skipped_fresh} 条近{hours}h已刷新"
                f"，{skipped_low_stock_links} 条蓝舸≤{skip_langex_max}不刷新）…"
            ),
        )

    products_refreshed = 0
    skus_fully_fresh = 0
    for canon in stocked_canons:
        links = by_canon_links.get(canon) or []
        if not links:
            continue
        if not force_refresh and all(
            _link_cache_fresh(
                (
                    str(lk.get("shop_id") or ""),
                    str(lk.get("product_id") or ""),
                    str(lk.get("sku_id") or ""),
                ),
                cache_map,
                cutoff=cutoff,
            )
            for lk in links
        ):
            skus_fully_fresh += 1

    if refresh_links:
        max_workers = int(
            getattr(cfg, "PENDING_ADD_INV_FETCH_MAX_WORKERS", 32) or 32
        )
        product_batch = int(
            getattr(cfg, "INVENTORY_FETCH_PRODUCT_BATCH", 400) or 400
        )

        def _product_progress(done: int, total: int, msg: str) -> None:
            nonlocal products_refreshed
            products_refreshed = done
            if progress_cb:
                progress_cb("refresh", done, max(1, total), msg)

        fetch_listing_inventories(
            refresh_links,
            persist=True,
            max_workers=max_workers,
            product_batch_size=product_batch,
            progress_cb=_product_progress,
            cancel_check=cancel_check,
        )

    return {
        "stocked_skus": len(stocked_canons),
        "skipped_fresh_links": skipped_fresh,
        "skipped_fresh_skus": skus_fully_fresh,
        "skipped_low_stock_skus": len(skipped_low_stock_skus),
        "skipped_low_stock_links": skipped_low_stock_links,
        "skip_refresh_langex_max": skip_langex_max,
        "skipped_low_stock_sku_sample": sorted(skipped_low_stock_skus)[:30],
        "fresh_hours": hours,
        "catalog_links": len(all_links),
        "links_to_refresh": total_links,
        "links_refreshed": total_links,
        "products_to_refresh": products_to_refresh,
        "products_refreshed": products_refreshed or products_to_refresh,
        "force_refresh": bool(force_refresh),
    }


def scan_pending_add_inventory(
    *,
    progress_cb: ProgressFn | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """批量扫描：商品目录 + 按候选键查 ListingInventoryCache(inventory=0)。"""
    _setup_django()
    from oversell_app.models import ShopListingSku

    dismissed = load_dismissed_skus()
    stocked_canons, canon_langex, alias = _load_stocked_canons()
    skip_langex_max = _pending_add_inv_langex_max()
    stocked_canons_set = {
        c for c in stocked_canons if _langex_qualifies_for_pending_add_inv(canon_langex.get(c, 0))
    }
    excluded_low_stock_skus = len(stocked_canons) - len(stocked_canons_set)

    from .combo_bundle import combo_member_replenish_ok
    from .db import langex_avail_map

    langex_map = langex_avail_map()

    if not stocked_canons_set:
        return {
            "items": [],
            "summary": {
                "stocked_skus": len(stocked_canons),
                "zero_link_skus": 0,
                "zero_links": 0,
                "dismissed": len(dismissed),
                "excluded_low_stock_skus": excluded_low_stock_skus,
                "skip_langex_max": skip_langex_max,
                "scanned_at": timezone.now().isoformat(),
            },
        }

    member_to_canon: dict[str, str] = {}
    for canon in stocked_canons:
        for m in alias.members(canon):
            member_to_canon[m] = canon

    if progress_cb:
        progress_cb("scan", 0, 3, "扫描商品目录…")

    by_canon: dict[str, list[dict]] = defaultdict(list)
    candidate_keys: set[tuple[str, str, str]] = set()
    total_listings = 0

    for ls in (
        ShopListingSku.objects.filter(
            local_sku__in=list(member_to_canon.keys()),
            is_active=True,
            product_status__iexact="ACTIVATE",
        )
        .exclude(product_id="")
        .exclude(sku_id="")
        .only(
            "shop_id",
            "local_sku",
            "seller_sku",
            "product_id",
            "sku_id",
            "product_title",
        )
        .iterator(chunk_size=5000)
    ):
        total_listings += 1
        if cancel_check and cancel_check() and total_listings % 3000 == 0:
            raise RuntimeError("cancelled")

        local = str(ls.local_sku or "").strip()
        canon = member_to_canon.get(local) or local
        if canon not in stocked_canons_set:
            continue

        key = (
            str(ls.shop_id or ""),
            str(ls.product_id or ""),
            str(ls.sku_id or ""),
        )
        candidate_keys.add(key)
        by_canon[canon].append(
            {
                "shop_id": key[0],
                "local_sku": local,
                "seller_sku": str(ls.seller_sku or ""),
                "product_id": key[1],
                "sku_id": key[2],
                "product_title": str(ls.product_title or ""),
            }
        )

    if cancel_check and cancel_check():
        raise RuntimeError("cancelled")

    if progress_cb:
        progress_cb("scan", 1, 3, f"匹配零库存缓存（{len(candidate_keys)} 条候选）…")

    zero_keys = _listing_keys_with_zero_inventory(candidate_keys)

    if progress_cb:
        progress_cb("scan", 2, 3, "汇总 SKU…")

    items: list[dict] = []
    matched = 0
    for canon, links in by_canon.items():
        if canon in dismissed:
            continue
        langex = int(canon_langex.get(canon) or 0)
        if not _langex_qualifies_for_pending_add_inv(langex):
            continue
        zero_links = [
            lk
            for lk in links
            if (lk["shop_id"], lk["product_id"], lk["sku_id"]) in zero_keys
            and combo_member_replenish_ok(
                str(lk.get("seller_sku") or ""),
                langex_map,
                min_stock_exclusive=skip_langex_max,
            ).get("combo_replenish_ok", True)
        ]
        if not zero_links:
            continue
        matched += len(zero_links)
        langex = int(canon_langex.get(canon) or 0)
        items.append(
            {
                "local_sku": canon,
                "langex_avail": langex,
                "zero_link_count": len(zero_links),
                "suggested_qty_per_link": max(1, langex) if langex > 0 else 1,
            }
        )

    items.sort(
        key=lambda x: (-x["zero_link_count"], -x["langex_avail"], x["local_sku"])
    )

    summary = {
        "stocked_skus": len(stocked_canons_set),
        "zero_link_skus": len(items),
        "zero_links": matched,
        "catalog_rows_scanned": total_listings,
        "candidate_links": len(candidate_keys),
        "zero_cache_hits": len(zero_keys),
        "dismissed": len(dismissed),
        "excluded_low_stock_skus": excluded_low_stock_skus,
        "skip_langex_max": skip_langex_max,
        "scanned_at": timezone.now().isoformat(),
        "note": (
            f"基于刷新后的 ListingInventoryCache；inventory=0 的链接列入清单；"
            f"蓝舸库存 ≤{skip_langex_max} 的 SKU 已排除。"
        ),
    }

    if progress_cb:
        progress_cb("scan", 3, 3, "分析完成")

    return {"items": items, "summary": summary}


def run_pending_add_inv_pipeline(
    *,
    progress_cb: ProgressFn | None = None,
    cancel_check: Callable[[], bool] | None = None,
    fresh_hours: int | None = None,
    force_refresh: bool = True,
) -> dict[str, Any]:
    """先刷新有库存 SKU 的线上缓存，再扫描待加库存清单。"""
    refresh_summary = refresh_stocked_sku_inventories(
        progress_cb=progress_cb,
        cancel_check=cancel_check,
        fresh_hours=fresh_hours,
        force_refresh=force_refresh,
    )
    if cancel_check and cancel_check():
        raise RuntimeError("cancelled")

    scan_payload = scan_pending_add_inventory(
        progress_cb=progress_cb,
        cancel_check=cancel_check,
    )
    summary = dict(scan_payload.get("summary") or {})
    summary["refresh"] = refresh_summary
    return {"items": scan_payload.get("items") or [], "summary": summary}


def pending_add_inv_detail(local_sku: str) -> dict[str, Any]:
    """单个 SKU 的待加库存链接明细（含建议加库存数量）。"""
    _setup_django()
    from oversell_app.models import ShopListingSku, StockSnapshot
    from .combo_bundle import combo_member_replenish_ok
    from .db import langex_avail_map

    sku = str(local_sku or "").strip()
    if not sku:
        return {"local_sku": "", "links": [], "langex_avail": 0}

    alias = _AliasIndex()
    members = alias.members(sku)
    canon = members[0] if members else sku

    snap = (
        StockSnapshot.objects.filter(local_sku__in=members, langex_avail__gt=0)
        .order_by("-langex_avail")
        .first()
    )
    langex_avail = int(snap.langex_avail or 0) if snap else 0
    skip_langex_max = _pending_add_inv_langex_max()
    if not _langex_qualifies_for_pending_add_inv(langex_avail):
        return {
            "local_sku": canon,
            "langex_avail": langex_avail,
            "link_count": 0,
            "operable_count": 0,
            "rejected_cross_community_count": 0,
            "links": [],
            "excluded_reason": f"蓝舸库存 ≤{skip_langex_max}，不纳入待加库存清单",
        }
    langex_map = langex_avail_map()

    raw_links: list[dict] = []
    candidate_keys: set[tuple[str, str, str]] = set()

    for ls in ShopListingSku.objects.filter(
        local_sku__in=members,
        is_active=True,
        product_status__iexact="ACTIVATE",
    ).exclude(product_id="").exclude(sku_id="").only(
        "shop_id",
        "local_sku",
        "seller_sku",
        "product_id",
        "sku_id",
        "product_title",
    ):
        key = (
            str(ls.shop_id or ""),
            str(ls.product_id or ""),
            str(ls.sku_id or ""),
        )
        candidate_keys.add(key)
        raw_links.append(
            {
                "shop_id": key[0],
                "local_sku": str(ls.local_sku or ""),
                "seller_sku": str(ls.seller_sku or ""),
                "product_id": key[1],
                "sku_id": key[2],
                "product_title": str(ls.product_title or ""),
                "online_inventory": 0,
            }
        )

    cache_map = load_inventory_cache_for_keys(list(candidate_keys)) if candidate_keys else {}
    for lk in raw_links:
        key = (lk["shop_id"], lk["product_id"], lk["sku_id"])
        hit = cache_map.get(key) or {}
        if hit.get("inventory") is not None:
            lk["online_inventory"] = int(hit["inventory"])

    zero_keys = _listing_keys_with_zero_inventory(candidate_keys)
    raw_links = [
        lk
        for lk in raw_links
        if (lk["shop_id"], lk["product_id"], lk["sku_id"]) in zero_keys
    ]

    operable, rejected = filter_links_for_plan(canon, raw_links)
    operable_set = {
        (x["shop_id"], x["product_id"], x["sku_id"]) for x in operable
    }

    shop_names = _shop_name_map({lk["shop_id"] for lk in raw_links if lk.get("shop_id")})

    links_out: list[dict] = []
    for link in raw_links:
        key = (link["shop_id"], link["product_id"], link["sku_id"])
        combo_st = combo_member_replenish_ok(
            str(link.get("seller_sku") or ""),
            langex_map,
            min_stock_exclusive=skip_langex_max,
        )
        can_replenish = combo_st.get("combo_replenish_ok", True)
        suggested = (
            max(1, langex_avail) if langex_avail > 0 and can_replenish else 0
        )
        links_out.append(
            {
                **link,
                "shop_name": shop_names.get(link["shop_id"], link["shop_id"]),
                "product_url": _portal_sku_links_url(link["product_id"]),
                "tiktok_edit_url": _tiktok_product_edit_url(link["product_id"]),
                "suggested_add_qty": suggested,
                "combo_blocked": bool(combo_st.get("combo_blocked")),
                "is_combo_seller": bool(combo_st.get("is_combo_seller")),
                "combo_local_parts": combo_st.get("combo_local_parts") or [],
                "combo_member_avails": combo_st.get("combo_member_avails") or {},
                "combo_bottleneck": combo_st.get("combo_bottleneck") or "",
                "replenishable": can_replenish and key in operable_set,
                "operable": key in operable_set,
            }
        )

    links_out.sort(
        key=lambda x: (
            0 if x.get("operable") else 1,
            x.get("shop_name") or "",
            x.get("seller_sku") or "",
        )
    )

    return {
        "local_sku": canon,
        "langex_avail": langex_avail,
        "link_count": len(links_out),
        "operable_count": sum(1 for x in links_out if x.get("replenishable")),
        "rejected_cross_community_count": len(rejected),
        "links": links_out,
    }
