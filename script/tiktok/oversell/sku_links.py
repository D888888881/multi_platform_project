"""SKU 链接详情：蓝舸本地 SKU → 全店关联链接 / 读库存 / 改库存 / 零库存一键调零。"""

from __future__ import annotations

import os
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable

_ORDER_DIR = Path(__file__).resolve().parent.parent
_PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(_ORDER_DIR) not in sys.path:
    sys.path.insert(0, str(_ORDER_DIR))
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "multi_platform_project.settings")

from . import config as cfg
from .inventory_zero import (
    LISTING_LOOKBACK_DAYS,
    _apply_inventory_updates,
    listing_has_api_ids,
    listing_velocity_37,
    partition_listings_by_ids,
)

# 链接发现来源（页面展示）
LINK_SOURCE_LABELS: dict[str, str] = {
    "order": "订单",
    "map": "映射",
    "catalog": "商品同步",
}


def link_source_label(source: str | None) -> str:
    s = str(source or "").strip().lower()
    return LINK_SOURCE_LABELS.get(s, LINK_SOURCE_LABELS["order"])


def _with_source_meta(item: dict[str, Any]) -> dict[str, Any]:
    src = str(item.get("link_source") or "order").strip().lower() or "order"
    item["link_source"] = src
    item["link_source_label"] = link_source_label(src)
    return item


def _setup_django() -> None:
    import django

    django.setup()


class _AliasIndex:
    """一次加载别名表，避免串链过滤时疯狂查库。"""

    def __init__(self) -> None:
        _setup_django()
        from oversell_app.models import SkuAliasMember

        self.sku_to_gid: dict[str, int] = {}
        self.gid_to_members: dict[int, list[str]] = defaultdict(list)
        self.gid_to_canon: dict[int, str] = {}
        self.all_alias: set[str] = set()
        for m in SkuAliasMember.objects.select_related("group").all().only(
            "local_sku", "role", "group_id", "group__canonical_sku"
        ):
            sku = str(m.local_sku or "").strip()
            if not sku:
                continue
            gid = int(m.group_id)
            self.sku_to_gid[sku] = gid
            self.all_alias.add(sku)
            if sku not in self.gid_to_members[gid]:
                self.gid_to_members[gid].append(sku)
            if gid not in self.gid_to_canon:
                self.gid_to_canon[gid] = str(m.group.canonical_sku or sku)

    def members(self, local_sku: str) -> list[str]:
        sku = str(local_sku or "").strip()
        if not sku:
            return []
        gid = self.sku_to_gid.get(sku)
        if gid is None:
            return [sku]
        canon = self.gid_to_canon.get(gid) or sku
        out: list[str] = []
        if canon:
            out.append(canon)
        for s in self.gid_to_members.get(gid, []):
            if s not in out:
                out.append(s)
        return out or [sku]

    def same_community(self, a: str, b: str) -> bool:
        sa, sb = str(a or "").strip(), str(b or "").strip()
        if not sa or not sb:
            return False
        if sa == sb:
            return True
        ga, gb = self.sku_to_gid.get(sa), self.sku_to_gid.get(sb)
        return bool(ga and gb and ga == gb)

    def resolve_named(self, base: str) -> str:
        b = str(base or "").strip()
        if not b:
            return ""
        return b if b in self.all_alias else b

    def community_avail(self, local_sku: str, stock_map: dict[str, int]) -> int:
        return sum(int(stock_map.get(m, 0) or 0) for m in self.members(local_sku))

    def canonical(self, local_sku: str) -> str:
        sku = str(local_sku or "").strip()
        if not sku:
            return ""
        gid = self.sku_to_gid.get(sku)
        if gid is None:
            return sku
        return str(self.gid_to_canon.get(gid) or sku)


def _combo_bundles_for_sku(
    local_sku: str, stock_map: dict[str, int]
) -> list[dict[str, Any]]:
    from .combo_bundle import ComboBundleIndex

    return ComboBundleIndex().bundles_for_display(local_sku, stock_map)


def _attach_combo_link_meta(
    row: dict[str, Any], stock_map: dict[str, int]
) -> dict[str, Any]:
    from .combo_bundle import enrich_link_with_combo_meta

    return enrich_link_with_combo_meta(row, stock_map)


def _seller_expected_local(
    seller_sku: str,
    *,
    shop_id: str,
    alias: _AliasIndex,
    seller_dict: dict[tuple[str, str], str],
) -> str | None:
    from .sku_naming import parse_seller_sku

    seller = str(seller_sku or "").strip()
    shop = str(shop_id or "").strip()
    if not seller:
        return None
    parsed = parse_seller_sku(seller)
    named: str | None = None
    if parsed.parts:
        named = alias.resolve_named(parsed.parts[0]) or parsed.parts[0]
    dict_sku = seller_dict.get((shop, seller)) if shop else None
    if named and dict_sku:
        if alias.same_community(named, dict_sku):
            return dict_sku
        return named
    return named or dict_sku


def _seller_belongs(
    seller_sku: str,
    member_set: set[str],
    *,
    shop_id: str,
    alias: _AliasIndex,
    seller_dict: dict[tuple[str, str], str],
) -> bool:
    if not member_set:
        return False
    expected = _seller_expected_local(
        seller_sku, shop_id=shop_id, alias=alias, seller_dict=seller_dict
    )
    if not expected:
        return True
    if expected in member_set:
        return True
    return bool(set(alias.members(expected)) & member_set)


def list_links_for_local_sku(
    local_sku: str,
    *,
    lookback_days: int = LISTING_LOOKBACK_DAYS,
    alias: _AliasIndex | None = None,
    include_catalog: bool = True,
) -> list[dict[str, Any]]:
    """
    本地 SKU 下全店关联链接：
    近 lookback 天订单 + 映射表兜底 + Product 拉品目录（覆盖从未出单）。
    使用内存别名索引，避免 N+1。
    """
    _setup_django()
    from django.db.models import Q
    from oversell_app.models import MapSellerSku, OrderLine, ShopListingSku

    sku = str(local_sku or "").strip()
    if not sku:
        return []

    alias = alias or _AliasIndex()
    members = alias.members(sku)

    today = date.today()
    days = max(7, int(lookback_days or LISTING_LOOKBACK_DAYS))
    start_look = (today - timedelta(days=days)).isoformat()
    start_7 = (today - timedelta(days=6)).isoformat()
    start_3 = (today - timedelta(days=2)).isoformat()

    rows = list(
        OrderLine.objects.filter(local_sku__in=members, create_date__gte=start_look)
        .exclude(status__in=("CANCELLED", "已取消"))
        .values("shop_id", "product_id", "sku_id", "seller_sku", "qty", "create_date")
    )

    maps = list(
        MapSellerSku.objects.filter(local_sku__in=members).values_list(
            "shop_id", "seller_sku", "local_sku"
        )
    )

    if not rows and maps:
        q = Q()
        for sh, seller, _loc in maps:
            q |= Q(shop_id=sh, seller_sku=seller)
        if q:
            rows = list(
                OrderLine.objects.filter(q, create_date__gte=start_look)
                .exclude(status__in=("CANCELLED", "已取消"))
                .values(
                    "shop_id", "product_id", "sku_id", "seller_sku", "qty", "create_date"
                )
            )

    agg_3: dict[tuple[str, str, str], int] = defaultdict(int)
    agg_7: dict[tuple[str, str, str], int] = defaultdict(int)
    agg_all: dict[tuple[str, str, str], int] = defaultdict(int)
    seller_by_listing: dict[tuple[str, str, str], str] = {}

    from .link_guard import (
        effective_seller_for_link,
        link_belongs_to_plan_local_sku,
        load_catalog_by_listing_keys,
    )

    listing_keys = {
        (
            str(r.get("shop_id") or "").strip(),
            str(r.get("product_id") or "").strip(),
            str(r.get("sku_id") or "").strip(),
        )
        for r in rows
        if str(r.get("shop_id") or "").strip()
        and str(r.get("product_id") or "").strip()
        and str(r.get("sku_id") or "").strip()
    }
    catalog_map = load_catalog_by_listing_keys(listing_keys)

    for r in rows:
        sh = str(r.get("shop_id") or "").strip()
        pid = str(r.get("product_id") or "").strip()
        sk = str(r.get("sku_id") or "").strip()
        seller = str(r.get("seller_sku") or "").strip()
        if not sh or not pid or not sk:
            continue
        link_row = {
            "shop_id": sh,
            "product_id": pid,
            "sku_id": sk,
            "seller_sku": seller,
        }
        if not link_belongs_to_plan_local_sku(
            sku, link_row, catalog_map=catalog_map
        ):
            continue
        eff_seller = effective_seller_for_link(link_row, catalog_map=catalog_map)
        try:
            qn = int(r.get("qty") or 1)
        except (TypeError, ValueError):
            qn = 1
        if qn <= 0:
            qn = 1
        key = (sh, pid, sk)
        seller_by_listing[key] = eff_seller or seller
        d = str(r.get("create_date") or "")[:10]
        agg_all[key] += qn
        if d >= start_7:
            agg_7[key] += qn
        if d >= start_3:
            agg_3[key] += qn

    out: list[dict[str, Any]] = []
    seen_listing: set[tuple[str, str, str]] = set()
    seen_shop_seller: set[tuple[str, str]] = set()
    for key, sold_look in agg_all.items():
        s3 = float(agg_3.get(key, 0))
        s7 = float(agg_7.get(key, 0))
        seller = seller_by_listing.get(key, "")
        out.append(
            {
                "shop_id": key[0],
                "product_id": key[1],
                "sku_id": key[2],
                "seller_sku": seller,
                "sold_3d": s3,
                "sold_7d": s7,
                "v": round(listing_velocity_37(s3, s7), 4),
                "sold_qty": int(sold_look),
                "link_source": "order",
            }
        )
        seen_listing.add(key)
        if seller:
            seen_shop_seller.add((key[0], seller))

    # 映射表兜底：批量找最近一次 product/sku，销量用已聚合结果（无则 0）
    missing_maps = [
        (str(sh), str(seller))
        for sh, seller, _loc in maps
        if str(sh) and str(seller) and (str(sh), str(seller)) not in seen_shop_seller
    ]
    if missing_maps:
        mq = Q()
        for sh, seller in missing_maps:
            mq |= Q(shop_id=sh, seller_sku=seller)
        latest_rows = (
            OrderLine.objects.filter(mq)
            .exclude(product_id="")
            .exclude(sku_id="")
            .order_by("-create_date", "-line_key")
            .values("shop_id", "seller_sku", "product_id", "sku_id", "create_date")
        )
        latest_by_pair: dict[tuple[str, str], dict[str, str]] = {}
        for lr in latest_rows:
            pk = (str(lr["shop_id"]), str(lr["seller_sku"]))
            if pk in latest_by_pair:
                continue
            latest_by_pair[pk] = {
                "product_id": str(lr["product_id"] or ""),
                "sku_id": str(lr["sku_id"] or ""),
            }
        for sh, seller in missing_maps:
            hit = latest_by_pair.get((sh, seller))
            if not hit:
                out.append(
                    {
                        "shop_id": sh,
                        "product_id": "",
                        "sku_id": "",
                        "seller_sku": seller,
                        "sold_3d": 0.0,
                        "sold_7d": 0.0,
                        "v": 0.0,
                        "sold_qty": 0,
                        "incomplete": True,
                        "link_source": "map",
                    }
                )
                continue
            pid, sid = hit["product_id"], hit["sku_id"]
            lk = (sh, pid, sid)
            if lk in seen_listing:
                continue
            link_row = {
                "shop_id": sh,
                "product_id": pid,
                "sku_id": sid,
                "seller_sku": seller,
            }
            from .link_guard import link_belongs_to_plan_local_sku

            if not link_belongs_to_plan_local_sku(sku, link_row):
                continue
            seen_listing.add(lk)
            # 同链接若已在聚合里会有销量；兜底无 0
            out.append(
                {
                    "shop_id": sh,
                    "product_id": pid,
                    "sku_id": sid,
                    "seller_sku": seller,
                    "sold_3d": 0.0,
                    "sold_7d": 0.0,
                    "v": 0.0,
                    "sold_qty": 0,
                    "incomplete": False,
                    "link_source": "map",
                }
            )

    # Product 目录：从未出单也能挂到本地 SKU
    if include_catalog:
        cat_rows = list(
            ShopListingSku.objects.filter(
                local_sku__in=members,
                is_active=True,
                product_status__iexact="ACTIVATE",
            )
            .exclude(product_id="")
            .exclude(sku_id="")
            .values(
                "shop_id",
                "product_id",
                "sku_id",
                "seller_sku",
                "product_status",
                "match_source",
            )
        )
        for cr in cat_rows:
            sh = str(cr.get("shop_id") or "").strip()
            pid = str(cr.get("product_id") or "").strip()
            sk = str(cr.get("sku_id") or "").strip()
            seller = str(cr.get("seller_sku") or "").strip()
            if not sh or not pid or not sk:
                continue
            # 目录已按 local_sku∈共同体过滤；再以 seller/目录 校验共同体，防错映射误伤
            link_row = {
                "shop_id": sh,
                "product_id": pid,
                "sku_id": sk,
                "seller_sku": seller,
            }
            from .link_guard import link_belongs_to_plan_local_sku

            if not link_belongs_to_plan_local_sku(sku, link_row):
                continue
            lk = (sh, pid, sk)
            if lk in seen_listing:
                continue
            seen_listing.add(lk)
            if seller:
                seen_shop_seller.add((sh, seller))
            out.append(
                {
                    "shop_id": sh,
                    "product_id": pid,
                    "sku_id": sk,
                    "seller_sku": seller,
                    "sold_3d": 0.0,
                    "sold_7d": 0.0,
                    "v": 0.0,
                    "sold_qty": 0,
                    "incomplete": False,
                    "link_source": "catalog",
                    "product_status": str(cr.get("product_status") or ""),
                    "match_source": str(cr.get("match_source") or ""),
                }
            )

    # 订单聚合结果补默认 source + 中文标签
    for item in out:
        item.setdefault("link_source", "order")
        _with_source_meta(item)

    out.sort(
        key=lambda x: (
            -float(x.get("v") or 0),
            -float(x.get("sold_7d") or 0),
            str(x.get("shop_id") or ""),
        )
    )
    # 展示与后续调库存：只保留在售（ACTIVATE）且店铺仍启用
    from oversell_app.models import Shop

    from .listing_status import filter_onsale_links

    enabled_ids = set(Shop.objects.filter(enabled=True).values_list("shop_id", flat=True))
    if enabled_ids:
        out = [x for x in out if str(x.get("shop_id") or "") in enabled_ids]
    return filter_onsale_links(out)


def _cache_key(shop_id: str, product_id: str, sku_id: str) -> tuple[str, str, str]:
    return (
        str(shop_id or "").strip(),
        str(product_id or "").strip(),
        str(sku_id or "").strip(),
    )


def load_inventory_cache(
    links: list[dict[str, Any]],
) -> dict[tuple[str, str, str], dict[str, Any]]:
    """批量读缓存 → {(shop, product, sku): {...}}."""
    keys: list[tuple[str, str, str]] = []
    for lk in links:
        k = _cache_key(lk.get("shop_id", ""), lk.get("product_id", ""), lk.get("sku_id", ""))
        if all(k):
            keys.append(k)
    return load_inventory_cache_for_keys(keys)


def load_inventory_cache_for_keys(
    keys: list[tuple[str, str, str]] | set[tuple[str, str, str]],
    *,
    chunk_size: int = 400,
) -> dict[tuple[str, str, str], dict[str, Any]]:
    """按链接键批量读 ListingInventoryCache（分块 OR 查询，适合万级链接）。"""
    _setup_django()
    from django.db.models import Q

    from oversell_app.models import ListingInventoryCache

    keys_list = list({k for k in keys if k and all(k)})
    if not keys_list:
        return {}

    out: dict[tuple[str, str, str], dict[str, Any]] = {}
    chunk_size = max(50, int(chunk_size or 400))
    for i in range(0, len(keys_list), chunk_size):
        chunk = keys_list[i : i + chunk_size]
        q = Q()
        for shop_id, product_id, sku_id in chunk:
            q |= Q(shop_id=shop_id, product_id=product_id, sku_id=sku_id)
        for row in ListingInventoryCache.objects.filter(q):
            key = (row.shop_id, row.product_id, row.sku_id)
            out[key] = {
                "inventory": row.inventory,
                "inventory_error": row.error or None,
                "product_status": row.product_status or None,
                "inventory_fetched_at": row.fetched_at.isoformat() if row.fetched_at else None,
            }
    return out


def save_inventory_cache(results: list[dict[str, Any]]) -> int:
    """把拉取结果 upsert 到缓存表（批量写入）。"""
    _setup_django()
    from django.db.models import Q
    from django.utils import timezone
    from oversell_app.models import ListingInventoryCache

    now = timezone.now()
    parsed: list[dict[str, Any]] = []
    for r in results:
        sh = str(r.get("shop_id") or "").strip()
        pid = str(r.get("product_id") or "").strip()
        sid = str(r.get("sku_id") or "").strip()
        if not sh or not pid or not sid:
            continue
        inv = r.get("inventory")
        try:
            inv_i = int(inv) if inv is not None else None
        except (TypeError, ValueError):
            inv_i = None
        parsed.append(
            {
                "shop_id": sh,
                "product_id": pid,
                "sku_id": sid,
                "inventory": inv_i,
                "product_status": str(r.get("product_status") or "")[:64],
                "error": str(r.get("error") or "")[:512],
            }
        )
    if not parsed:
        return 0

    q = Q()
    for row in parsed:
        q |= Q(
            shop_id=row["shop_id"],
            product_id=row["product_id"],
            sku_id=row["sku_id"],
        )
    existing = {
        (r.shop_id, r.product_id, r.sku_id): r
        for r in ListingInventoryCache.objects.filter(q)
    }

    to_create: list[ListingInventoryCache] = []
    to_update: list[ListingInventoryCache] = []
    for row in parsed:
        key = (row["shop_id"], row["product_id"], row["sku_id"])
        obj = existing.get(key)
        if obj is None:
            to_create.append(
                ListingInventoryCache(
                    shop_id=row["shop_id"],
                    product_id=row["product_id"],
                    sku_id=row["sku_id"],
                    inventory=row["inventory"],
                    product_status=row["product_status"],
                    error=row["error"],
                    fetched_at=now,
                )
            )
        else:
            obj.inventory = row["inventory"]
            obj.product_status = row["product_status"]
            obj.error = row["error"]
            obj.fetched_at = now
            to_update.append(obj)

    if to_create:
        ListingInventoryCache.objects.bulk_create(to_create, batch_size=500)
    if to_update:
        ListingInventoryCache.objects.bulk_update(
            to_update,
            ["inventory", "product_status", "error", "fetched_at"],
            batch_size=500,
        )
    return len(parsed)


def _attach_inventory_cache(links: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cache = load_inventory_cache(links)
    out = []
    for lk in links:
        row = dict(lk)
        key = _cache_key(row.get("shop_id", ""), row.get("product_id", ""), row.get("sku_id", ""))
        hit = cache.get(key)
        if hit:
            row["inventory"] = hit.get("inventory")
            row["inventory_error"] = hit.get("inventory_error")
            row["product_status"] = hit.get("product_status")
            row["inventory_fetched_at"] = hit.get("inventory_fetched_at")
        else:
            row.setdefault("inventory", None)
            row.setdefault("inventory_error", None)
            row.setdefault("product_status", None)
            row.setdefault("inventory_fetched_at", None)
        out.append(row)
    return out


def _batch_listing_counts(
    skus: list[str],
    *,
    alias: _AliasIndex,
    lookback_days: int = LISTING_LOOKBACK_DAYS,
) -> dict[str, int]:
    """页内 SKU 链接数：一次查询按共同体汇总。"""
    _setup_django()
    from oversell_app.models import OrderLine

    if not skus:
        return {}
    today = date.today()
    start = (today - timedelta(days=max(7, int(lookback_days)))).isoformat()
    sku_to_members = {s: alias.members(s) for s in skus}
    member_to_page_skus: dict[str, list[str]] = defaultdict(list)
    all_members: set[str] = set()
    for page_sku, members in sku_to_members.items():
        for m in members:
            all_members.add(m)
            member_to_page_skus[m].append(page_sku)

    counts: dict[str, int] = {s: 0 for s in skus}
    if not all_members:
        return counts

    rows = (
        OrderLine.objects.filter(local_sku__in=list(all_members), create_date__gte=start)
        .exclude(status__in=("CANCELLED", "已取消"))
        .exclude(product_id="")
        .exclude(sku_id="")
        .values("local_sku", "shop_id", "product_id", "sku_id")
        .distinct()
    )
    seen: dict[str, set[tuple[str, str, str]]] = defaultdict(set)
    order_keys: set[tuple[str, str, str]] = set()
    for r in rows:
        loc = str(r["local_sku"] or "")
        key = (
            str(r["shop_id"] or ""),
            str(r["product_id"] or ""),
            str(r["sku_id"] or ""),
        )
        if not key[0] or not key[1] or not key[2]:
            continue
        order_keys.add(key)
        for page_sku in member_to_page_skus.get(loc, []):
            seen[page_sku].add(key)

    # 目录在售链接（ACTIVATE）；同时作为订单链接的在售判定全集
    from oversell_app.models import ShopListingSku

    catalog_onsale: set[tuple[str, str, str]] = set()
    for r in (
        ShopListingSku.objects.filter(
            local_sku__in=list(all_members),
            is_active=True,
            product_status__iexact="ACTIVATE",
        )
        .exclude(product_id="")
        .exclude(sku_id="")
        .values("local_sku", "shop_id", "product_id", "sku_id")
    ):
        loc = str(r["local_sku"] or "")
        key = (
            str(r["shop_id"] or ""),
            str(r["product_id"] or ""),
            str(r["sku_id"] or ""),
        )
        catalog_onsale.add(key)
        for page_sku in member_to_page_skus.get(loc, []):
            seen[page_sku].add(key)

    leftover = {k for k in order_keys if k not in catalog_onsale}
    onsale_extra: set[tuple[str, str, str]] = set()
    if leftover:
        from .listing_status import is_onsale_product_status, load_listing_status_map

        status_map = load_listing_status_map(leftover)
        onsale_extra = {
            k for k in leftover if is_onsale_product_status(status_map.get(k))
        }
    keep = catalog_onsale | onsale_extra
    for page_sku, keys in list(seen.items()):
        seen[page_sku] = {k for k in keys if k in keep}

    for page_sku in sku_to_members:
        counts[page_sku] = len(seen.get(page_sku, set()))
    return counts


def list_sku_link_groups(
    *,
    q: str = "",
    avail_zero_only: bool = False,
    page: int = 1,
    page_size: int = 20,
    lookback_days: int = LISTING_LOOKBACK_DAYS,
    include_links: bool = False,
    sort: str = "local_sku",
) -> dict[str, Any]:
    """
    分页列出本地 SKU。
    默认 include_links=False：列表轻量（不展开算链接），进入页秒开。
    avail 按多产品共同体汇总（同组任一成员有货即显示合计数）。

    sort:
      - local_sku / -local_sku：按 SKU 名
      - listing_count / -listing_count：按关联链接数（低→高 / 高→低）
    """
    _setup_django()
    from oversell_app.models import SkuMetrics, StockSnapshot

    from profit.cost_catalog import catalog_local_sku_key, is_known_local_sku, known_local_sku_key
    from .db import stock_avail_map

    page = max(1, int(page or 1))
    page_size = min(max(1, int(page_size or 20)), 100)
    q = str(q or "").strip()
    sort_key = str(sort or "local_sku").strip().lower()
    if sort_key in {"link", "links", "listing", "listing_count_desc"}:
        sort_key = "-listing_count"
    elif sort_key in {"listing_count_asc"}:
        sort_key = "listing_count"
    if sort_key not in {
        "local_sku",
        "-local_sku",
        "listing_count",
        "-listing_count",
    }:
        sort_key = "local_sku"
    sort_by_links = sort_key in {"listing_count", "-listing_count"}

    stock_map = stock_avail_map()
    alias = _AliasIndex()

    qs = StockSnapshot.objects.all()
    if q:
        qs = qs.filter(local_sku__icontains=q)

    def _catalog_snap(snap) -> bool:
        return is_known_local_sku(str(getattr(snap, "local_sku", "") or ""))

    listing_counts: dict[str, int] = {}

    if avail_zero_only or sort_by_links:
        # 需先拿齐候选再过滤/按链接数排序，再分页
        candidates = [
            s for s in qs.only("local_sku", "avail").order_by("local_sku") if _catalog_snap(s)
        ]
        if avail_zero_only:
            snaps_all = [
                s
                for s in candidates
                if alias.community_avail(s.local_sku, stock_map) <= 0
            ]
        else:
            snaps_all = candidates

        total = len(snaps_all)
        if sort_by_links and snaps_all:
            listing_counts = _batch_listing_counts(
                [s.local_sku for s in snaps_all],
                alias=alias,
                lookback_days=lookback_days,
            )
            reverse = sort_key.startswith("-")
            snaps_all.sort(
                key=lambda s: (
                    int(listing_counts.get(s.local_sku, 0)),
                    str(s.local_sku or ""),
                ),
                reverse=reverse,
            )
        elif sort_key == "-local_sku":
            snaps_all.sort(key=lambda s: str(s.local_sku or ""), reverse=True)

        total_pages = max(1, (total + page_size - 1) // page_size) if total else 1
        if page > total_pages:
            page = total_pages
        offset = (page - 1) * page_size
        snaps = snaps_all[offset : offset + page_size]
    else:
        if sort_key == "-local_sku":
            qs = qs.order_by("-local_sku")
        else:
            qs = qs.order_by("local_sku")
        catalog_snaps = [s for s in qs.only("local_sku", "avail") if _catalog_snap(s)]
        total = len(catalog_snaps)
        total_pages = max(1, (total + page_size - 1) // page_size) if total else 1
        if page > total_pages:
            page = total_pages
        offset = (page - 1) * page_size
        snaps = catalog_snaps[offset : offset + page_size]

    skus = [s.local_sku for s in snaps]
    metrics = {
        m.local_sku: m
        for m in SkuMetrics.objects.filter(local_sku__in=skus)
    }

    if not sort_by_links:
        listing_counts = _batch_listing_counts(
            skus, alias=alias, lookback_days=lookback_days
        )

    from .combo_bundle import ComboBundleIndex

    combo_index = ComboBundleIndex()
    items: list[dict[str, Any]] = []
    for snap in snaps:
        sku = snap.local_sku
        m = metrics.get(sku)
        self_avail = int(snap.avail or 0)
        community_avail = int(alias.community_avail(sku, stock_map))
        combo_bundles = combo_index.bundles_for_display(sku, stock_map)
        members = alias.members(sku)
        links: list[dict[str, Any]] = []
        fetched_at = None
        if include_links:
            links = _attach_inventory_cache(
                [
                    _attach_combo_link_meta(lk, stock_map)
                    for lk in list_links_for_local_sku(
                        sku, lookback_days=lookback_days, alias=alias
                    )
                ]
            )
            fetched_ats = [
                str(lk.get("inventory_fetched_at") or "")
                for lk in links
                if lk.get("inventory_fetched_at")
            ]
            fetched_at = max(fetched_ats) if fetched_ats else None
        items.append(
            {
                "local_sku": sku,
                "avail": community_avail,
                "community_avail": community_avail,
                "self_avail": self_avail,
                "community_members": members,
                "combo_bundles": combo_bundles,
                "v": float(m.v) if m and m.v is not None else None,
                "days_left": float(m.days_left)
                if m and m.days_left is not None
                else None,
                "sales_tag": (m.sales_tag if m else "") or "",
                "life_tag": (m.life_tag if m else "") or "",
                "is_clearance": bool(getattr(m, "is_clearance", False)) if m else False,
                "listing_count": (
                    len(links) if include_links else int(listing_counts.get(sku, 0))
                ),
                "inventory_cached": bool(fetched_at),
                "inventory_fetched_at": fetched_at,
                "links": links,
                "links_loaded": bool(include_links),
            }
        )

    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "avail_zero_only": bool(avail_zero_only),
        "q": q,
        "sort": sort_key,
        "include_links": bool(include_links),
    }


def get_sku_link_detail(
    local_sku: str,
    *,
    lookback_days: int = LISTING_LOOKBACK_DAYS,
) -> dict[str, Any] | None:
    """展开单个本地 SKU：链接明细 + 库存缓存。"""
    _setup_django()
    from oversell_app.models import SkuMetrics, StockSnapshot

    from profit.cost_catalog import catalog_local_sku_key, is_known_local_sku, known_local_sku_key
    from .db import stock_avail_map

    sku = str(local_sku or "").strip()
    if not sku:
        return None
    if not is_known_local_sku(sku):
        return None
    sku = known_local_sku_key(sku) or catalog_local_sku_key(sku) or sku
    snap = StockSnapshot.objects.filter(local_sku=sku).first()
    if not snap:
        return None
    m = SkuMetrics.objects.filter(local_sku=sku).first()
    alias = _AliasIndex()
    stock_map = stock_avail_map()
    self_avail = int(snap.avail or 0)
    community_avail = int(alias.community_avail(sku, stock_map))
    combo_bundles = _combo_bundles_for_sku(sku, stock_map)
    members = alias.members(sku)
    links = _attach_inventory_cache(
        [
            _attach_combo_link_meta(lk, stock_map)
            for lk in list_links_for_local_sku(sku, lookback_days=lookback_days, alias=alias)
        ]
    )
    fetched_ats = [
        str(lk.get("inventory_fetched_at") or "")
        for lk in links
        if lk.get("inventory_fetched_at")
    ]
    return {
        "local_sku": sku,
        "avail": community_avail,
        "community_avail": community_avail,
        "self_avail": self_avail,
        "community_members": members,
        "combo_bundles": combo_bundles,
        "v": float(m.v) if m and m.v is not None else None,
        "days_left": float(m.days_left) if m and m.days_left is not None else None,
        "sales_tag": (m.sales_tag if m else "") or "",
        "life_tag": (m.life_tag if m else "") or "",
        "is_clearance": bool(getattr(m, "is_clearance", False)) if m else False,
        "listing_count": len(links),
        "inventory_cached": bool(fetched_ats),
        "inventory_fetched_at": max(fetched_ats) if fetched_ats else None,
        "links": links,
        "links_loaded": True,
    }


def lookup_sku_links_by_product_id(
    product_id: str,
    *,
    lookback_days: int = LISTING_LOOKBACK_DAYS,
) -> dict[str, Any]:
    """按 TikTok 商品 ID 反查落在哪些本地 SKU（含链接明细）。

    数据来源：商品目录 ShopListingSku + 历史订单 OrderLine。
    反查场景展示该 product 下全部规格行（含非 ACTIVATE），便于核对映射。
    """
    _setup_django()
    from oversell_app.models import OrderLine, ShopListingSku, SkuMetrics, StockSnapshot

    from .db import stock_avail_map

    pid = str(product_id or "").strip()
    empty: dict[str, Any] = {
        "product_id": pid,
        "items": [],
        "unmapped": [],
        "total": 0,
    }
    if not pid:
        return empty

    sku_sources: dict[str, set[str]] = defaultdict(set)
    catalog_by_sku: dict[str, list[dict[str, Any]]] = defaultdict(list)
    unmapped: list[dict[str, Any]] = []

    for r in ShopListingSku.objects.filter(product_id=pid).values(
        "shop_id",
        "product_id",
        "sku_id",
        "seller_sku",
        "local_sku",
        "product_status",
        "is_active",
    ):
        loc = str(r.get("local_sku") or "").strip()
        row = dict(r)
        if loc:
            sku_sources[loc].add("catalog")
            catalog_by_sku[loc].append(row)
        else:
            unmapped.append(
                {
                    "shop_id": str(r.get("shop_id") or ""),
                    "product_id": pid,
                    "sku_id": str(r.get("sku_id") or ""),
                    "seller_sku": str(r.get("seller_sku") or ""),
                    "product_status": str(r.get("product_status") or ""),
                    "is_active": bool(r.get("is_active")),
                }
            )

    for loc in (
        OrderLine.objects.filter(product_id=pid)
        .exclude(local_sku__isnull=True)
        .exclude(local_sku="")
        .values_list("local_sku", flat=True)
        .distinct()
    ):
        sku_sources[str(loc or "").strip()].add("order")

    if not sku_sources and not unmapped:
        return empty

    alias = _AliasIndex()
    stock_map = stock_avail_map()
    items: list[dict[str, Any]] = []

    for loc in sorted(sku_sources.keys()):
        snap = StockSnapshot.objects.filter(local_sku=loc).first()
        m = SkuMetrics.objects.filter(local_sku=loc).first()
        self_avail = int(snap.avail or 0) if snap else 0
        community_avail = (
            int(alias.community_avail(loc, stock_map)) if snap else self_avail
        )
        combo_bundles = _combo_bundles_for_sku(loc, stock_map) if snap else []
        members = alias.members(loc)

        link_map: dict[tuple[str, str, str], dict[str, Any]] = {}
        for lk in list_links_for_local_sku(
            loc, lookback_days=lookback_days, alias=alias
        ):
            if str(lk.get("product_id") or "") != pid:
                continue
            key = (
                str(lk.get("shop_id") or ""),
                str(lk.get("product_id") or ""),
                str(lk.get("sku_id") or ""),
            )
            link_map[key] = lk

        for cr in catalog_by_sku.get(loc, []):
            key = (
                str(cr.get("shop_id") or ""),
                pid,
                str(cr.get("sku_id") or ""),
            )
            if key in link_map:
                if not link_map[key].get("product_status"):
                    link_map[key]["product_status"] = str(
                        cr.get("product_status") or ""
                    )
                continue
            link_map[key] = {
                "shop_id": key[0],
                "product_id": pid,
                "sku_id": key[2],
                "seller_sku": str(cr.get("seller_sku") or ""),
                "v": 0.0,
                "sold_3d": 0.0,
                "sold_7d": 0.0,
                "sold_qty": 0,
                "link_source": "catalog",
                "link_source_label": "商品同步",
                "product_status": str(cr.get("product_status") or ""),
            }

        links = _attach_inventory_cache(
            [_attach_combo_link_meta(lk, stock_map) for lk in link_map.values()]
        )
        links.sort(
            key=lambda x: (str(x.get("shop_id") or ""), str(x.get("seller_sku") or ""))
        )
        fetched_ats = [
            str(lk.get("inventory_fetched_at") or "")
            for lk in links
            if lk.get("inventory_fetched_at")
        ]

        items.append(
            {
                "local_sku": loc,
                "avail": community_avail,
                "community_avail": community_avail,
                "self_avail": self_avail,
                "community_members": members,
                "combo_bundles": combo_bundles,
                "v": float(m.v) if m and m.v is not None else None,
                "days_left": float(m.days_left)
                if m and m.days_left is not None
                else None,
                "sales_tag": (m.sales_tag if m else "") or "",
                "life_tag": (m.life_tag if m else "") or "",
                "is_clearance": bool(getattr(m, "is_clearance", False)) if m else False,
                "listing_count": len(links),
                "inventory_cached": bool(fetched_ats),
                "inventory_fetched_at": max(fetched_ats) if fetched_ats else None,
                "links": links,
                "links_loaded": True,
                "match_sources": sorted(sku_sources[loc]),
            }
        )

    return {
        "product_id": pid,
        "items": items,
        "unmapped": unmapped,
        "total": len(items) + (1 if unmapped else 0),
    }


def _parse_sku_inventory_qty(sku_obj: dict[str, Any]) -> int | None:
    inv = sku_obj.get("inventory")
    if isinstance(inv, list):
        total = 0
        found = False
        for x in inv:
            if not isinstance(x, dict):
                continue
            if "quantity" in x:
                found = True
                try:
                    total += int(x.get("quantity") or 0)
                except (TypeError, ValueError):
                    pass
        return total if found else None
    if isinstance(inv, dict) and "quantity" in inv:
        try:
            return int(inv.get("quantity") or 0)
        except (TypeError, ValueError):
            return None
    wh = sku_obj.get("warehouse_inventory_list") or sku_obj.get("warehouse_inventory")
    if isinstance(wh, list):
        total = 0
        found = False
        for x in wh:
            if isinstance(x, dict) and "quantity" in x:
                found = True
                try:
                    total += int(x.get("quantity") or 0)
                except (TypeError, ValueError):
                    pass
        return total if found else None
    return None


def fetch_listing_inventories(
    links: list[dict[str, Any]],
    *,
    persist: bool = True,
    max_workers: int | None = None,
    product_batch_size: int | None = None,
    progress_cb: Callable[[int, int, str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> list[dict[str, Any]]:
    """批量拉取链接当前 TikTok 虚拟库存；persist 时写入缓存。

    缺 product_id/sku_id 的链接直接记为 skipped，不发 get_product 请求。
    按 (shop, product) 去重后并发 get_product；支持按商品分批与进度回调。
    """
    from concurrent.futures import ThreadPoolExecutor, as_completed

    from tiktok_open_api_client import TikTokOpenAPIClient, TikTokOpenAPIError

    complete, incomplete = partition_listings_by_ids(links)
    results: list[dict[str, Any]] = []
    for lk in incomplete:
        results.append(
            {
                "shop_id": str(lk.get("shop_id") or "").strip(),
                "product_id": str(lk.get("product_id") or "").strip(),
                "sku_id": str(lk.get("sku_id") or "").strip(),
                "seller_sku": lk.get("seller_sku"),
                "ok": False,
                "skipped": True,
                "inventory": None,
                "error": "缺 product_id/sku_id，已跳过请求",
            }
        )

    by_sp: dict[tuple[str, str], set[str]] = defaultdict(set)
    order: list[tuple[str, str, str]] = []
    for lk in complete:
        sh = str(lk.get("shop_id") or "").strip()
        pid = str(lk.get("product_id") or "").strip()
        sid = str(lk.get("sku_id") or "").strip()
        key = (sh, pid, sid)
        if key not in order:
            order.append(key)
        by_sp[(sh, pid)].add(sid)

    if not by_sp:
        return results

    cap = int(
        max_workers
        if max_workers is not None
        else getattr(cfg, "INVENTORY_FETCH_MAX_WORKERS", 16) or 16
    )
    batch_size = max(
        1,
        int(
            product_batch_size
            if product_batch_size is not None
            else getattr(cfg, "INVENTORY_FETCH_PRODUCT_BATCH", 400) or 400
        ),
    )
    product_keys = list(by_sp.keys())
    total_products = len(product_keys)
    products_done = 0
    product_cache: dict[tuple[str, str], dict[str, Any]] = {}

    def _fetch_product(sh: str, pid: str) -> tuple[tuple[str, str], dict[str, Any]]:
        try:
            client = TikTokOpenAPIClient.from_shop(sh)
        except Exception:
            client = TikTokOpenAPIClient()
        client.ensure_ready()
        resp = client.get_product(pid)
        data = resp.get("data") if isinstance(resp, dict) else None
        return (sh, pid), data if isinstance(data, dict) else {}

    for batch_start in range(0, total_products, batch_size):
        if cancel_check and cancel_check():
            raise RuntimeError("cancelled")
        batch_products = product_keys[batch_start : batch_start + batch_size]
        max_workers_batch = min(max(1, cap), max(1, len(batch_products)))
        with ThreadPoolExecutor(max_workers=max_workers_batch) as pool:
            futures = {
                pool.submit(_fetch_product, sh, pid): (sh, pid)
                for (sh, pid) in batch_products
            }
            for fut in as_completed(futures):
                sh, pid = futures[fut]
                try:
                    key, data = fut.result()
                    product_cache[key] = data
                except TikTokOpenAPIError as e:
                    product_cache[(sh, pid)] = {"__error__": str(e)}
                except Exception as e:
                    product_cache[(sh, pid)] = {"__error__": str(e)}

        products_done = min(total_products, batch_start + len(batch_products))
        if progress_cb:
            progress_cb(
                products_done,
                total_products,
                f"刷新商品库存 {products_done}/{total_products}（{len(order)} 条链接）…",
            )

    done: set[tuple[str, str, str]] = {
        (r["shop_id"], r["product_id"], r["sku_id"]) for r in results
    }
    batch_results: list[dict[str, Any]] = []
    for sh, pid, sid in order:
        if (sh, pid, sid) in done:
            continue
        data = product_cache.get((sh, pid)) or {}
        if data.get("__error__"):
            batch_results.append(
                {
                    "shop_id": sh,
                    "product_id": pid,
                    "sku_id": sid,
                    "ok": False,
                    "inventory": None,
                    "error": data["__error__"],
                }
            )
            continue
        qty = None
        status = data.get("status")
        for s in data.get("skus") or []:
            if not isinstance(s, dict):
                continue
            if str(s.get("id") or "") == sid:
                qty = _parse_sku_inventory_qty(s)
                break
        batch_results.append(
            {
                "shop_id": sh,
                "product_id": pid,
                "sku_id": sid,
                "ok": True,
                "inventory": qty,
                "product_status": status,
                "error": None if qty is not None else "未在商品中找到该 sku_id",
            }
        )

    results.extend(batch_results)
    cacheable = [r for r in batch_results if not r.get("skipped")]
    if persist and cacheable:
        save_inventory_cache(cacheable)
    return results


def update_one_listing_inventory(
    *,
    shop_id: str,
    product_id: str,
    sku_id: str,
    quantity: int,
    dry_run: bool | None = None,
    log_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if dry_run is None:
        dry_run = bool(cfg.DRY_RUN)
    row_ids = {
        "shop_id": str(shop_id or "").strip(),
        "product_id": str(product_id or "").strip(),
        "sku_id": str(sku_id or "").strip(),
    }
    if not listing_has_api_ids(row_ids):
        return {
            "ok": False,
            "skipped": True,
            "shop_id": row_ids["shop_id"],
            "product_id": row_ids["product_id"],
            "sku_id": row_ids["sku_id"],
            "quantity": int(quantity),
            "error": "缺 product_id/sku_id，已跳过请求",
            "api_result": None,
        }
    updates = [
        {
            **row_ids,
            "quantity": int(quantity),
        }
    ]
    api = _apply_inventory_updates(
        updates,
        dry_run=dry_run,
        log_meta={
            **(log_meta or {}),
            "action_code": "manual_one",
            "trigger": (log_meta or {}).get("trigger") or "manual",
        },
    )
    row = api[0] if api else {"ok": False, "error": "无结果"}
    ok = bool(row.get("ok")) or bool(row.get("skipped"))
    if ok and not dry_run:
        save_inventory_cache(
            [
                {
                    "shop_id": shop_id,
                    "product_id": product_id,
                    "sku_id": sku_id,
                    "inventory": int(quantity),
                    "product_status": "",
                    "error": "",
                }
            ]
        )
    if not dry_run:
        try:
            from .feishu_notify import notify_sku_links_inventory_action

            notify_sku_links_inventory_action(
                action_code="manual_one",
                local_sku=str((log_meta or {}).get("local_sku") or ""),
                quantity=int(quantity),
                dry_run=dry_run,
                ok=ok and not bool(row.get("skipped")),
                created_by=str((log_meta or {}).get("created_by") or ""),
                updates=[{**row_ids, "quantity": int(quantity)}],
                api_results=list(api or []),
                error=str(row.get("error") or ""),
            )
        except Exception as exc:
            print(f"[oversell] SKU链接飞书通知失败: {exc}")
    return {
        "ok": ok,
        "skipped": bool(row.get("skipped")),
        "dry_run": dry_run,
        "shop_id": shop_id,
        "product_id": product_id,
        "sku_id": sku_id,
        "quantity": int(quantity),
        "error": row.get("error"),
        "api_result": row,
    }


def bulk_set_inventory_for_local_sku(
    local_sku: str,
    quantity: int,
    *,
    dry_run: bool | None = None,
    progress_callback=None,
    log_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """单个本地 SKU：将该 SKU 下全部在售可解析链接虚拟库存设为同一数量。"""
    if dry_run is None:
        dry_run = bool(cfg.DRY_RUN)

    sku = str(local_sku or "").strip()
    if not sku:
        return {"ok": False, "error": "local_sku 必填"}
    try:
        qty = int(quantity)
    except (TypeError, ValueError):
        return {"ok": False, "error": "quantity 必须是整数", "local_sku": sku}
    if qty < 0:
        return {"ok": False, "error": "quantity 不能为负", "local_sku": sku}

    def _emit(ev: dict[str, Any]) -> None:
        if progress_callback:
            try:
                progress_callback(ev)
            except Exception:
                pass

    from .db import stock_avail_map
    from .link_guard import filter_links_for_plan
    from .link_guard_audit import log_cross_community_rejections

    _emit({"phase": "plan", "done": 0, "total": 1, "message": f"解析 {sku} 在售链接…"})
    alias = _AliasIndex()
    stock_map = stock_avail_map()
    from .combo_bundle import combo_quantity_for_link

    links = list_links_for_local_sku(sku, alias=alias)
    links, rejected = filter_links_for_plan(sku, links)
    if rejected:
        log_cross_community_rejections(
            sku,
            rejected,
            action="bulk_set",
            dry_run=bool(dry_run),
        )
    complete, incomplete = partition_listings_by_ids(links)

    updates: list[dict[str, Any]] = []
    skipped_incomplete: list[dict[str, Any]] = []
    combo_forced_zero = 0
    seen: set[tuple[str, str, str]] = set()
    for lk in incomplete:
        skipped_incomplete.append(
            {
                "local_sku": sku,
                "shop_id": lk.get("shop_id"),
                "seller_sku": lk.get("seller_sku"),
                "reason": "缺 product_id/sku_id",
            }
        )
    for lk in complete:
        sh = str(lk.get("shop_id") or "").strip()
        pid = str(lk.get("product_id") or "").strip()
        sid = str(lk.get("sku_id") or "").strip()
        key = (sh, pid, sid)
        if key in seen:
            continue
        seen.add(key)
        set_qty, _st = combo_quantity_for_link(
            str(lk.get("seller_sku") or ""), stock_map, desired_qty=qty
        )
        if _st.get("combo_blocked"):
            combo_forced_zero += 1
        updates.append(
            {
                "shop_id": sh,
                "product_id": pid,
                "sku_id": sid,
                "quantity": set_qty,
                "seller_sku": lk.get("seller_sku"),
                "local_sku": sku,
            }
        )

    if not updates:
        return {
            "ok": False,
            "error": "无可操作在售链接（缺 ID 或均被共同体校验剔除）",
            "local_sku": sku,
            "quantity": qty,
            "link_update_count": 0,
            "success_count": 0,
            "skipped_count": 0,
            "incomplete_count": len(skipped_incomplete),
            "rejected_cross_community_count": len(rejected),
            "rejected_cross_community": rejected[:50],
        }

    _emit(
        {
            "phase": "apply",
            "done": 0,
            "total": max(1, len(updates)),
            "message": f"写入库存 {qty} × {len(updates)} 条链接…",
        }
    )
    api_results = _apply_inventory_updates(
        updates,
        dry_run=dry_run,
        progress_callback=progress_callback,
        log_meta={
            **(log_meta or {}),
            "local_sku": sku,
            "action_code": "bulk_set",
            "trigger": (log_meta or {}).get("trigger") or "manual",
        },
    )
    if not dry_run:
        cache_rows = []
        for r in api_results:
            if not r.get("ok") or r.get("skipped"):
                continue
            cache_rows.append(
                {
                    "shop_id": r.get("shop_id"),
                    "product_id": r.get("product_id"),
                    "sku_id": r.get("sku_id"),
                    "inventory": qty,
                    "product_status": "",
                    "error": "",
                }
            )
        if cache_rows:
            save_inventory_cache(cache_rows)

    skipped = [r for r in api_results if r.get("skipped")]
    hard_failed = [
        r for r in api_results if r.get("ok") is False and not r.get("skipped")
    ]
    ok_n = sum(1 for r in api_results if r.get("ok") is True)
    note = (
        f"本地 SKU {sku}：{len(updates)} 条链接设为 {qty}；"
        f"成功 {ok_n}/{len(api_results)}"
    )
    if rejected:
        note += f"；跨共同体剔除 {len(rejected)} 条"
    if skipped_incomplete:
        note += f"；缺 ID 跳过 {len(skipped_incomplete)} 条"
    if skipped:
        note += f"；不可改状态跳过 {len(skipped)} 条"
    if combo_forced_zero:
        note += f"；组合链接成员缺货强制设 0：{combo_forced_zero} 条"

    if not dry_run:
        try:
            from .feishu_notify import notify_sku_links_inventory_action

            notify_sku_links_inventory_action(
                action_code="bulk_set",
                local_sku=sku,
                quantity=qty,
                dry_run=dry_run,
                ok=len(hard_failed) == 0,
                created_by=str((log_meta or {}).get("created_by") or ""),
                updates=updates,
                api_results=list(api_results or []),
                note=note,
                error=str(hard_failed[0].get("error") or "") if hard_failed else "",
                extra={
                    "rejected_cross_community_count": len(rejected),
                    "combo_forced_zero_count": combo_forced_zero,
                    "incomplete_count": len(skipped_incomplete),
                },
            )
        except Exception as exc:
            print(f"[oversell] SKU链接飞书通知失败: {exc}")

    return {
        "ok": len(hard_failed) == 0,
        "dry_run": dry_run,
        "local_sku": sku,
        "quantity": qty,
        "link_update_count": len(updates),
        "success_count": ok_n,
        "skipped_count": len(skipped),
        "incomplete_count": len(skipped_incomplete),
        "combo_forced_zero_count": combo_forced_zero,
        "rejected_cross_community_count": len(rejected),
        "rejected_cross_community": rejected[:50],
        "api_results": api_results[:100],
        "note": note,
        "error": hard_failed[0].get("error") if hard_failed else None,
    }


def _batch_collect_zero_listings(
    canons: list[str],
    *,
    alias: _AliasIndex,
    lookback_days: int = LISTING_LOOKBACK_DAYS,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, int]]:
    """
    批量收集调零所需 listing（不做日销聚合）：
    订单 distinct + 商品目录 + 映射表可解析到的 product/sku。
    返回 (updates, incomplete, sku_link_counts)。
    """
    _setup_django()
    from oversell_app.models import MapSellerSku, OrderLine, ShopListingSku

    if not canons:
        return [], [], {}

    member_to_canons: dict[str, list[str]] = defaultdict(list)
    all_members: set[str] = set()
    for canon in canons:
        for m in alias.members(canon):
            mm = str(m or "").strip()
            if not mm:
                continue
            all_members.add(mm)
            member_to_canons[mm].append(canon)

    today = date.today()
    start_look = (today - timedelta(days=max(7, int(lookback_days)))).isoformat()

    # canon -> set of (shop, product, sku)
    by_canon: dict[str, set[tuple[str, str, str]]] = {c: set() for c in canons}
    incomplete: list[dict[str, Any]] = []
    global_seen: set[tuple[str, str, str]] = set()
    updates: list[dict[str, Any]] = []

    def _add(canon: str, sh: str, pid: str, sid: str) -> None:
        nonlocal updates
        sh, pid, sid = sh.strip(), pid.strip(), sid.strip()
        if not sh or not pid or not sid:
            return
        if not listing_has_api_ids(
            {"shop_id": sh, "product_id": pid, "sku_id": sid}
        ):
            incomplete.append(
                {
                    "local_sku": canon,
                    "shop_id": sh,
                    "seller_sku": "",
                    "reason": "缺 product_id/sku_id",
                }
            )
            return
        key = (sh, pid, sid)
        by_canon[canon].add(key)
        if key in global_seen:
            return
        global_seen.add(key)
        updates.append(
            {
                "shop_id": sh,
                "product_id": pid,
                "sku_id": sid,
                "quantity": 0,
                "local_sku": canon,
            }
        )

    if all_members:
        for r in (
            OrderLine.objects.filter(
                local_sku__in=list(all_members), create_date__gte=start_look
            )
            .exclude(status__in=("CANCELLED", "已取消"))
            .exclude(product_id="")
            .exclude(sku_id="")
            .values("local_sku", "shop_id", "product_id", "sku_id")
            .distinct()
        ):
            loc = str(r.get("local_sku") or "").strip()
            for canon in member_to_canons.get(loc, []):
                _add(
                    canon,
                    str(r.get("shop_id") or ""),
                    str(r.get("product_id") or ""),
                    str(r.get("sku_id") or ""),
                )

        for r in (
            ShopListingSku.objects.filter(
                local_sku__in=list(all_members),
                is_active=True,
                product_status__iexact="ACTIVATE",
            )
            .exclude(product_id="")
            .exclude(sku_id="")
            .values("local_sku", "shop_id", "product_id", "sku_id")
        ):
            loc = str(r.get("local_sku") or "").strip()
            for canon in member_to_canons.get(loc, []):
                _add(
                    canon,
                    str(r.get("shop_id") or ""),
                    str(r.get("product_id") or ""),
                    str(r.get("sku_id") or ""),
                )

        # 映射表：补无订单/目录的 seller → 最近一次订单 product/sku
        maps = list(
            MapSellerSku.objects.filter(local_sku__in=list(all_members)).values_list(
                "shop_id", "seller_sku", "local_sku"
            )
        )
        need_pairs: list[tuple[str, str, str]] = []  # sh, seller, member
        for sh, seller, loc in maps:
            sh_s, seller_s, loc_s = str(sh), str(seller), str(loc)
            if not sh_s or not seller_s or not loc_s:
                continue
            if not member_to_canons.get(loc_s):
                continue
            need_pairs.append((sh_s, seller_s, loc_s))

        if need_pairs:
            uniq_pairs = {(a, b) for a, b, _ in need_pairs}
            shops = {a for a, _ in uniq_pairs}
            sellers = {b for _, b in uniq_pairs}
            latest_by_pair: dict[tuple[str, str], tuple[str, str]] = {}
            for lr in (
                OrderLine.objects.filter(shop_id__in=shops, seller_sku__in=sellers)
                .exclude(product_id="")
                .exclude(sku_id="")
                .order_by("-create_date", "-line_key")
                .values("shop_id", "seller_sku", "product_id", "sku_id")
                .iterator(chunk_size=2000)
            ):
                pk = (str(lr["shop_id"]), str(lr["seller_sku"]))
                if pk not in uniq_pairs or pk in latest_by_pair:
                    continue
                latest_by_pair[pk] = (
                    str(lr["product_id"] or ""),
                    str(lr["sku_id"] or ""),
                )
            for sh, seller, loc in need_pairs:
                hit = latest_by_pair.get((sh, seller))
                canons_hit = member_to_canons.get(loc) or []
                if not hit:
                    continue
                pid, sid = hit
                for canon in canons_hit:
                    _add(canon, sh, pid, sid)

        # 全部候选收集完后：仅保留目录中在售（ACTIVATE）
        from .listing_status import is_onsale_product_status, load_listing_status_map

        status_map = load_listing_status_map(global_seen) if global_seen else {}
        kept_updates: list[dict[str, Any]] = []
        kept_seen: set[tuple[str, str, str]] = set()
        for u in updates:
            key = (
                str(u.get("shop_id") or "").strip(),
                str(u.get("product_id") or "").strip(),
                str(u.get("sku_id") or "").strip(),
            )
            if not is_onsale_product_status(status_map.get(key)):
                continue
            kept_updates.append(u)
            kept_seen.add(key)
        updates = kept_updates
        global_seen = kept_seen
        for canon, keys in list(by_canon.items()):
            by_canon[canon] = {k for k in keys if k in global_seen}

    # 共同体校验：剔除跨组误伤链接
    if updates:
        from .link_guard import link_belongs_to_plan_local_sku, load_catalog_by_listing_keys

        keys = {
            (
                str(u.get("shop_id") or "").strip(),
                str(u.get("product_id") or "").strip(),
                str(u.get("sku_id") or "").strip(),
            )
            for u in updates
        }
        cmap = load_catalog_by_listing_keys(keys)
        filtered: list[dict[str, Any]] = []
        rejected_batch: list[dict[str, Any]] = []
        for u in updates:
            canon = str(u.get("local_sku") or "").strip()
            sh = str(u.get("shop_id") or "").strip()
            pid = str(u.get("product_id") or "").strip()
            sid = str(u.get("sku_id") or "").strip()
            cat = cmap.get((sh, pid, sid)) or {}
            link = {
                "shop_id": sh,
                "product_id": pid,
                "sku_id": sid,
                "seller_sku": str(cat.get("seller_sku") or ""),
            }
            if link_belongs_to_plan_local_sku(canon, link, catalog_map=cmap):
                filtered.append(u)
                continue
            from .link_guard import resolve_link_owner_local_sku

            owner = resolve_link_owner_local_sku(
                sh, pid, sid, link["seller_sku"], catalog=cat
            )
            rejected_batch.append(
                {
                    **link,
                    "local_sku": canon,
                    "reject_reason": "cross_community",
                    "link_owner_local_sku": owner or "",
                    "catalog_local_sku": cat.get("local_sku") or "",
                }
            )
        if rejected_batch:
            from .link_guard_audit import log_cross_community_rejections

            log_cross_community_rejections(
                "(batch_zero)",
                rejected_batch,
                action="zero_empty_batch",
                dry_run=True,
                extra={"canons": canons[:20]},
            )
        rej_keys = {
            (
                str(x.get("shop_id") or ""),
                str(x.get("product_id") or ""),
                str(x.get("sku_id") or ""),
            )
            for x in rejected_batch
        }
        updates = filtered
        global_seen = {
            (
                str(u.get("shop_id") or ""),
                str(u.get("product_id") or ""),
                str(u.get("sku_id") or ""),
            )
            for u in updates
        }
        for canon, keys in list(by_canon.items()):
            by_canon[canon] = {k for k in keys if k not in rej_keys and k in global_seen}

    sku_link_counts = {c: len(by_canon.get(c) or []) for c in canons}
    # incomplete 去重截断
    seen_inc: set[tuple[str, str, str]] = set()
    uniq_inc: list[dict[str, Any]] = []
    for row in incomplete:
        k = (
            str(row.get("local_sku") or ""),
            str(row.get("shop_id") or ""),
            str(row.get("seller_sku") or ""),
        )
        if k in seen_inc:
            continue
        seen_inc.add(k)
        uniq_inc.append(row)

    by_canon_links: dict[str, list[dict[str, Any]]] = {c: [] for c in canons}
    if global_seen:
        from .link_guard import load_catalog_by_listing_keys

        cmap = load_catalog_by_listing_keys(global_seen)
        for canon in canons:
            for sh, pid, sid in by_canon.get(canon) or set():
                if (sh, pid, sid) not in global_seen:
                    continue
                cat = cmap.get((sh, pid, sid)) or {}
                by_canon_links[canon].append(
                    {
                        "shop_id": sh,
                        "product_id": pid,
                        "sku_id": sid,
                        "seller_sku": str(cat.get("seller_sku") or ""),
                    }
                )

    return updates, uniq_inc, sku_link_counts, by_canon_links


def _cache_rows_from_zero_api_results(
    api_results: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """按商品级 api_results 回填库存缓存（勿与 updates 行 zip）。"""
    rows: list[dict[str, Any]] = []
    for ar in api_results:
        if not (ar.get("ok") or ar.get("skipped") or ar.get("simulated")):
            continue
        sh = str(ar.get("shop_id") or "")
        pid = str(ar.get("product_id") or "")
        skus = list(ar.get("skus") or [])
        qtys = list(ar.get("quantities") or [])
        err = str(ar.get("error") or "")
        for i, sid in enumerate(skus):
            qty = int(qtys[i]) if i < len(qtys) else 0
            rows.append(
                {
                    "shop_id": sh,
                    "product_id": pid,
                    "sku_id": str(sid),
                    "inventory": qty,
                    "error": err,
                }
            )
    return rows


def simulate_zero_inventory_for_skus(
    local_skus: list[str],
    *,
    require_empty_community: bool = True,
    skip_already_zero: bool = True,
) -> dict[str, Any]:
    """
    调零演练：与 zero_links_for_local_sku 相同选链规则，不调用 TikTok API、不写日志。
    """
    _setup_django()
    from .db import stock_avail_map
    from .inventory_zero import partition_listings_by_ids
    from .link_guard import filter_links_for_plan

    alias = _AliasIndex()
    stock_map = stock_avail_map()

    skus: list[str] = []
    seen_ci: set[str] = set()
    for raw in local_skus or []:
        sku = str(raw or "").strip()
        if not sku:
            continue
        low = sku.lower()
        if low in seen_ci:
            continue
        seen_ci.add(low)
        skus.append(sku)

    if not skus:
        return {"ok": False, "error": "请至少输入一个 local_sku"}

    items: list[dict[str, Any]] = []
    global_would_zero: set[tuple[str, str, str]] = set()

    for sku in skus:
        members = alias.members(sku)
        community_avail = int(alias.community_avail(sku, stock_map))
        blocked = bool(require_empty_community and community_avail > 0)
        block_reason = (
            (
                f"共同体库存合计 avail={community_avail}>0，真实调零会被拒绝"
                "（避免误伤同组仍有货的 SKU）"
            )
            if blocked
            else None
        )

        row: dict[str, Any] = {
            "local_sku": sku,
            "community_avail": community_avail,
            "community_members": members,
            "blocked": blocked,
            "block_reason": block_reason,
            "would_zero_count": 0,
            "skipped_already_zero_count": 0,
            "incomplete_count": 0,
            "rejected_cross_community_count": 0,
            "links": [],
            "rejected_cross_community": [],
            "incomplete": [],
        }

        if blocked:
            items.append(row)
            continue

        links = list_links_for_local_sku(sku, alias=alias)
        allowed, rejected = filter_links_for_plan(sku, links)
        complete, incomplete = partition_listings_by_ids(allowed)

        updates: list[dict[str, Any]] = []
        seen_keys: set[tuple[str, str, str]] = set()
        for lk in complete:
            sh = str(lk.get("shop_id") or "").strip()
            pid = str(lk.get("product_id") or "").strip()
            sid = str(lk.get("sku_id") or "").strip()
            key = (sh, pid, sid)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            updates.append(
                {
                    "shop_id": sh,
                    "product_id": pid,
                    "sku_id": sid,
                    "quantity": 0,
                    "seller_sku": lk.get("seller_sku"),
                    "local_sku": sku,
                }
            )

        skipped_already_zero: list[dict[str, Any]] = []
        operable = updates
        if skip_already_zero and updates:
            cache = load_inventory_cache(updates)
            kept: list[dict[str, Any]] = []
            for u in updates:
                key = (u["shop_id"], u["product_id"], u["sku_id"])
                c = cache.get(key) or {}
                inv = c.get("inventory")
                if inv is not None and int(inv) == 0 and not c.get("inventory_error"):
                    skipped_already_zero.append(
                        {
                            **u,
                            "inventory": 0,
                            "status": "skipped_already_zero",
                            "reason": "缓存已是 0",
                        }
                    )
                    continue
                kept.append(u)
            operable = kept

        link_rows: list[dict[str, Any]] = []
        if operable:
            cache = load_inventory_cache(operable)
            for u in operable:
                key = (u["shop_id"], u["product_id"], u["sku_id"])
                c = cache.get(key) or {}
                inv_raw = c.get("inventory")
                link_rows.append(
                    {
                        "local_sku": sku,
                        "shop_id": u["shop_id"],
                        "product_id": u["product_id"],
                        "sku_id": u["sku_id"],
                        "seller_sku": u.get("seller_sku"),
                        "inventory": (
                            int(inv_raw) if inv_raw is not None else None
                        ),
                        "inventory_error": c.get("inventory_error") or None,
                        "target_qty": 0,
                        "status": "would_zero",
                    }
                )
                global_would_zero.add(key)

        for s in skipped_already_zero:
            link_rows.append(s)

        for lk in incomplete:
            row["incomplete"].append(
                {
                    "local_sku": sku,
                    "shop_id": lk.get("shop_id"),
                    "seller_sku": lk.get("seller_sku"),
                    "product_id": lk.get("product_id"),
                    "sku_id": lk.get("sku_id"),
                    "status": "incomplete",
                    "reason": "缺 product_id/sku_id",
                }
            )

        rej_sample: list[dict[str, Any]] = []
        for r in rejected:
            rej_sample.append(
                {
                    "shop_id": r.get("shop_id"),
                    "product_id": r.get("product_id"),
                    "sku_id": r.get("sku_id"),
                    "seller_sku": r.get("seller_sku"),
                    "link_owner_local_sku": r.get("link_owner_local_sku"),
                    "reject_reason": r.get("reject_reason") or "cross_community",
                    "status": "rejected_cross_community",
                }
            )

        row["links"] = link_rows
        row["rejected_cross_community"] = rej_sample[:50]
        row["would_zero_count"] = len(
            [x for x in link_rows if x.get("status") == "would_zero"]
        )
        row["skipped_already_zero_count"] = len(skipped_already_zero)
        row["incomplete_count"] = len(row["incomplete"])
        row["rejected_cross_community_count"] = len(rejected)
        items.append(row)

    blocked_n = sum(1 for x in items if x.get("blocked"))
    would_zero_n = sum(int(x.get("would_zero_count") or 0) for x in items)
    skip_zero_n = sum(int(x.get("skipped_already_zero_count") or 0) for x in items)
    incomplete_n = sum(int(x.get("incomplete_count") or 0) for x in items)
    rejected_n = sum(int(x.get("rejected_cross_community_count") or 0) for x in items)

    return {
        "ok": True,
        "dry_run": True,
        "sku_count": len(items),
        "blocked_sku_count": blocked_n,
        "would_zero_link_count": would_zero_n,
        "unique_would_zero_link_count": len(global_would_zero),
        "skipped_already_zero_count": skip_zero_n,
        "incomplete_count": incomplete_n,
        "rejected_cross_community_count": rejected_n,
        "items": items,
    }


def zero_links_for_local_sku(
    local_sku: str,
    *,
    dry_run: bool | None = None,
    require_empty_community: bool = True,
    skip_already_zero: bool = True,
    progress_callback=None,
    log_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """单个本地 SKU（含共同体关联链接）一键调零。

    require_empty_community=True：共同体合计 avail>0 时拒绝，避免误伤还有货的成员。
    """
    _setup_django()
    from .db import stock_avail_map

    if dry_run is None:
        dry_run = bool(cfg.DRY_RUN)

    sku = str(local_sku or "").strip()
    if not sku:
        return {"ok": False, "error": "local_sku 必填"}

    def _emit(ev: dict[str, Any]) -> None:
        if progress_callback:
            try:
                progress_callback(ev)
            except Exception:
                pass

    alias = _AliasIndex()
    stock_map = stock_avail_map()
    community_avail = int(alias.community_avail(sku, stock_map))
    if require_empty_community and community_avail > 0:
        return {
            "ok": False,
            "error": (
                f"共同体库存合计 avail={community_avail}>0，已拒绝调零"
                "（避免误伤同组仍有货的 SKU）。可筛「仅看共同体库存≤0」后再操作"
            ),
            "local_sku": sku,
            "avail": community_avail,
            "community_avail": community_avail,
        }

    from .link_guard import filter_links_for_plan
    from .link_guard_audit import log_cross_community_rejections

    _emit({"phase": "plan", "done": 0, "total": 1, "message": f"解析 {sku} 链接…"})
    links = list_links_for_local_sku(sku, alias=alias)
    links, rejected = filter_links_for_plan(sku, links)
    if rejected:
        log_cross_community_rejections(
            sku,
            rejected,
            action="zero_one",
            dry_run=bool(dry_run),
        )
    updates: list[dict[str, Any]] = []
    skipped_incomplete: list[dict[str, Any]] = []
    skipped_already_zero: list[dict[str, Any]] = []
    complete, incomplete = partition_listings_by_ids(links)
    for lk in incomplete:
        skipped_incomplete.append(
            {
                "local_sku": sku,
                "shop_id": lk.get("shop_id"),
                "seller_sku": lk.get("seller_sku"),
                "reason": "缺 product_id/sku_id",
            }
        )

    seen: set[tuple[str, str, str]] = set()
    for lk in complete:
        sh = str(lk.get("shop_id") or "").strip()
        pid = str(lk.get("product_id") or "").strip()
        sid = str(lk.get("sku_id") or "").strip()
        key = (sh, pid, sid)
        if key in seen:
            continue
        seen.add(key)
        updates.append(
            {
                "shop_id": sh,
                "product_id": pid,
                "sku_id": sid,
                "quantity": 0,
                "seller_sku": lk.get("seller_sku"),
                "local_sku": sku,
            }
        )

    if skip_already_zero and updates:
        cache = load_inventory_cache(updates)
        kept: list[dict[str, Any]] = []
        for u in updates:
            key = (u["shop_id"], u["product_id"], u["sku_id"])
            c = cache.get(key) or {}
            inv = c.get("inventory")
            if inv is not None and int(inv) == 0 and not c.get("inventory_error"):
                skipped_already_zero.append({**u, "reason": "缓存已是 0"})
                continue
            kept.append(u)
        updates = kept

    _emit(
        {
            "phase": "apply",
            "done": 0,
            "total": max(1, len(updates)),
            "message": f"调零 {len(updates)} 条链接…",
        }
    )
    api_results = _apply_inventory_updates(
        updates,
        dry_run=dry_run,
        progress_callback=progress_callback,
        log_meta={
            **(log_meta or {}),
            "local_sku": sku,
            "action_code": "zero_one",
            "trigger": (log_meta or {}).get("trigger") or "manual",
        },
    )
    if not dry_run:
        cache_rows = _cache_rows_from_zero_api_results(api_results)
        if cache_rows:
            save_inventory_cache(cache_rows)

    skipped = [r for r in api_results if r.get("skipped")]
    hard_failed = [
        r for r in api_results if r.get("ok") is False and not r.get("skipped")
    ]
    ok_n = sum(1 for r in api_results if r.get("ok") is True)
    return {
        "ok": len(hard_failed) == 0,
        "dry_run": dry_run,
        "local_sku": sku,
        "avail": community_avail,
        "community_avail": community_avail,
        "link_update_count": len(updates),
        "success_count": ok_n,
        "skipped_count": len(skipped),
        "skipped_already_zero_count": len(skipped_already_zero),
        "incomplete_count": len(skipped_incomplete),
        "rejected_cross_community_count": len(rejected),
        "rejected_cross_community": rejected[:50],
        "error": (
            "; ".join(str(f.get("error")) for f in hard_failed) if hard_failed else None
        ),
        "warning": (
            "; ".join(
                f"{s.get('shop_id')}/{s.get('product_id')}: {s.get('error')}"
                for s in skipped[:20]
            )
            if skipped
            else None
        ),
        "api_results": api_results,
        "incomplete": skipped_incomplete[:50],
    }


def zero_links_for_empty_stock_skus(
    *,
    dry_run: bool | None = None,
    limit_skus: int = 500,
    skip_already_zero: bool = True,
    progress_callback=None,
    should_cancel=None,
    log_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    共同体合计 avail≤0 的本地 SKU：关联链接全部调零。

    - 按共同体去重（避免同组成员重复打同一链接）
    - 与列表「仅看共同体库存≤0」口径一致
    - 可跳过缓存已是 0 的链接
    """
    _setup_django()
    from oversell_app.models import StockSnapshot

    from .db import stock_avail_map

    if dry_run is None:
        dry_run = bool(cfg.DRY_RUN)

    def _emit(ev: dict[str, Any]) -> None:
        if progress_callback:
            try:
                progress_callback(ev)
            except Exception:
                pass

    def _stop() -> bool:
        try:
            return bool(should_cancel and should_cancel())
        except Exception:
            return False

    _emit({"phase": "plan", "done": 0, "total": 1, "message": "扫描零库存共同体…"})
    alias = _AliasIndex()
    stock_map = stock_avail_map()
    all_skus = list(
        StockSnapshot.objects.order_by("local_sku").values_list("local_sku", flat=True)
    )

    empty_canons: list[str] = []
    seen_canon: set[str] = set()
    truncated = False
    lim = max(1, int(limit_skus))
    for sku in all_skus:
        if _stop():
            return {
                "ok": False,
                "cancelled": True,
                "error": "已取消",
                "sku_count": 0,
                "link_update_count": 0,
                "success_count": 0,
                "skipped_count": 0,
                "incomplete_count": 0,
            }
        canon = alias.canonical(sku) or str(sku)
        key = canon.lower()
        if key in seen_canon:
            continue
        if alias.community_avail(canon, stock_map) > 0:
            continue
        seen_canon.add(key)
        if len(empty_canons) >= lim:
            truncated = True
            break
        empty_canons.append(canon)

    _emit(
        {
            "phase": "plan",
            "done": 1,
            "total": 1,
            "message": f"待调零共同体 {len(empty_canons)} 个…",
        }
    )

    updates: list[dict[str, Any]] = []
    sku_link_counts: dict[str, int] = {}
    skipped_incomplete: list[dict[str, Any]] = []
    skipped_already_zero: list[dict[str, Any]] = []

    if _stop():
        return {
            "ok": False,
            "cancelled": True,
            "error": "已取消",
            "sku_count": len(empty_canons),
            "link_update_count": 0,
            "success_count": 0,
            "skipped_count": 0,
            "incomplete_count": 0,
        }

    _emit(
        {
            "phase": "plan",
            "done": 0,
            "total": max(1, len(empty_canons)),
            "message": f"批量解析 {len(empty_canons)} 个共同体链接…",
        }
    )
    updates, skipped_incomplete, sku_link_counts, _by_canon_links = _batch_collect_zero_listings(
        empty_canons,
        alias=alias,
    )
    _emit(
        {
            "phase": "plan",
            "done": len(empty_canons),
            "total": max(1, len(empty_canons)),
            "message": f"待调零链接 {len(updates)} 条（缺 ID {len(skipped_incomplete)}）",
        }
    )

    if skip_already_zero and updates:
        cache = load_inventory_cache(updates)
        kept: list[dict[str, Any]] = []
        for u in updates:
            key = (u["shop_id"], u["product_id"], u["sku_id"])
            c = cache.get(key) or {}
            inv = c.get("inventory")
            if inv is not None and int(inv) == 0 and not c.get("inventory_error"):
                skipped_already_zero.append(
                    {
                        "shop_id": u["shop_id"],
                        "product_id": u["product_id"],
                        "sku_id": u["sku_id"],
                        "local_sku": u.get("local_sku"),
                        "reason": "缓存已是 0",
                    }
                )
                continue
            kept.append(u)
        updates = kept

    api_results = _apply_inventory_updates(
        updates,
        dry_run=dry_run,
        progress_callback=progress_callback,
        log_meta={
            **(log_meta or {}),
            "action_code": "zero_empty",
            "trigger": (log_meta or {}).get("trigger") or "manual",
        },
    )
    if not dry_run:
        cache_rows = _cache_rows_from_zero_api_results(api_results)
        if cache_rows:
            save_inventory_cache(cache_rows)

    skipped = [r for r in api_results if r.get("skipped")]
    hard_failed = [
        r for r in api_results if r.get("ok") is False and not r.get("skipped")
    ]
    ok_n = sum(1 for r in api_results if r.get("ok") is True)
    return {
        "ok": len(hard_failed) == 0,
        "dry_run": dry_run,
        "cancelled": False,
        "sku_count": len(empty_canons),
        "community_count": len(empty_canons),
        "link_update_count": len(updates),
        "success_count": ok_n,
        "skipped_count": len(skipped),
        "skipped_already_zero_count": len(skipped_already_zero),
        "incomplete_count": len(skipped_incomplete),
        "truncated": truncated,
        "limit_skus": lim,
        "sku_link_counts": sku_link_counts,
        "error": (
            "; ".join(str(f.get("error")) for f in hard_failed) if hard_failed else None
        ),
        "warning": (
            "; ".join(
                f"{s.get('shop_id')}/{s.get('product_id')}: {s.get('error')}"
                for s in skipped[:20]
            )
            if skipped
            else None
        ),
        "api_results": api_results,
        "incomplete": skipped_incomplete[:50],
    }
