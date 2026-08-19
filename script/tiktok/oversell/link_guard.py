"""调库存链接归属校验：执行某本地 SKU 方案时，禁止误伤其它共同体链接。"""

from __future__ import annotations

from typing import Any

ListingKey = tuple[str, str, str]


def _setup_django() -> None:
    import django

    django.setup()


def load_catalog_by_listing_keys(
    keys: set[ListingKey] | list[ListingKey],
) -> dict[ListingKey, dict[str, str]]:
    if not keys:
        return {}
    _setup_django()
    from django.db.models import Q
    from oversell_app.models import ShopListingSku

    q = Q()
    for sh, pid, sk in keys:
        if sh and pid and sk:
            q |= Q(shop_id=sh, product_id=pid, sku_id=sk)
    if not q:
        return {}

    out: dict[ListingKey, dict[str, str]] = {}
    for r in ShopListingSku.objects.filter(q).values(
        "shop_id", "product_id", "sku_id", "seller_sku", "local_sku"
    ):
        key = (
            str(r.get("shop_id") or ""),
            str(r.get("product_id") or ""),
            str(r.get("sku_id") or ""),
        )
        out[key] = {
            "seller_sku": str(r.get("seller_sku") or ""),
            "local_sku": str(r.get("local_sku") or ""),
        }
    return out


def resolve_link_owner_local_sku(
    shop_id: str,
    product_id: str,
    sku_id: str,
    seller_sku: str,
    *,
    catalog: dict[str, str] | None = None,
) -> str | None:
    """
    判定链接当前应归属的本地 SKU。
    优先 TikTok 商品目录中的 seller_sku（反映后台现状），其次订单/方案 seller。
    """
    from .sku_alias import resolve_seller_expected_local

    shop = str(shop_id or "").strip()
    cat = catalog or {}
    cat_seller = str(cat.get("seller_sku") or "").strip()
    link_seller = str(seller_sku or "").strip()
    cat_local = str(cat.get("local_sku") or "").strip()

    if cat_seller:
        owner = resolve_seller_expected_local(cat_seller, shop_id=shop)
        if owner:
            return owner
    if link_seller:
        owner = resolve_seller_expected_local(link_seller, shop_id=shop)
        if owner:
            return owner
    if cat_local:
        return cat_local
    return None


def local_sku_same_community(plan_local_sku: str, owner_local_sku: str) -> bool:
    from .sku_alias import community_id_of, community_members

    plan = str(plan_local_sku or "").strip()
    owner = str(owner_local_sku or "").strip()
    if not plan or not owner:
        return False
    if owner in set(community_members(plan)):
        return True
    pid, oid = community_id_of(plan), community_id_of(owner)
    return bool(pid and oid and pid == oid)


def effective_seller_for_link(
    link: dict[str, Any],
    *,
    catalog_map: dict[ListingKey, dict[str, str]] | None = None,
) -> str:
    shop = str(link.get("shop_id") or "").strip()
    pid = str(link.get("product_id") or "").strip()
    sk = str(link.get("sku_id") or "").strip()
    seller = str(link.get("seller_sku") or "").strip()
    if catalog_map is not None and shop and pid and sk:
        cat = catalog_map.get((shop, pid, sk)) or {}
        cat_seller = str(cat.get("seller_sku") or "").strip()
        if cat_seller:
            return cat_seller
    return seller


def link_belongs_to_plan_local_sku(
    plan_local_sku: str,
    link: dict[str, Any],
    *,
    catalog_map: dict[ListingKey, dict[str, str]] | None = None,
) -> bool:
    shop = str(link.get("shop_id") or "").strip()
    pid = str(link.get("product_id") or "").strip()
    sk = str(link.get("sku_id") or "").strip()
    if not shop or not pid or not sk:
        return False

    cat = None
    if catalog_map is not None:
        cat = catalog_map.get((shop, pid, sk))
    seller = effective_seller_for_link(link, catalog_map=catalog_map)
    owner = resolve_link_owner_local_sku(shop, pid, sk, seller, catalog=cat)
    if not owner:
        return False
    return local_sku_same_community(plan_local_sku, owner)


def filter_links_for_plan(
    plan_local_sku: str,
    links: list[dict[str, Any]],
    *,
    catalog_map: dict[ListingKey, dict[str, str]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    plan = str(plan_local_sku or "").strip()
    if not plan:
        return [], list(links)

    keys: set[ListingKey] = set()
    for row in links:
        sh = str(row.get("shop_id") or "").strip()
        pid = str(row.get("product_id") or "").strip()
        sk = str(row.get("sku_id") or "").strip()
        if sh and pid and sk:
            keys.add((sh, pid, sk))
    cmap = catalog_map if catalog_map is not None else load_catalog_by_listing_keys(keys)

    allowed: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for row in links:
        sh = str(row.get("shop_id") or "").strip()
        pid = str(row.get("product_id") or "").strip()
        sk = str(row.get("sku_id") or "").strip()
        if not sh or not pid or not sk:
            allowed.append(row)
            continue
        if link_belongs_to_plan_local_sku(plan, row, catalog_map=cmap):
            eff = effective_seller_for_link(row, catalog_map=cmap)
            if eff and eff != str(row.get("seller_sku") or ""):
                row = {**row, "seller_sku": eff}
            allowed.append(row)
            continue
        cat = cmap.get((sh, pid, sk)) or {}
        owner = resolve_link_owner_local_sku(
            sh,
            pid,
            sk,
            effective_seller_for_link(row, catalog_map=cmap),
            catalog=cat,
        )
        rejected.append(
            {
                **row,
                "reject_reason": "cross_community",
                "link_owner_local_sku": owner or "",
                "catalog_seller_sku": cat.get("seller_sku") or "",
                "catalog_local_sku": cat.get("local_sku") or "",
            }
        )
    return allowed, rejected
