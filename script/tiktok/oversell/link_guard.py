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


def _combo_parts_belong_to_plan(plan_local_sku: str, seller_sku: str) -> bool:
    """ZH-(A+B+C) / A+B：计划本地 SKU 若是任一部件（含共同体），则归属本方案。"""
    plan = str(plan_local_sku or "").strip()
    seller = str(seller_sku or "").strip()
    if not plan or not seller:
        return False
    try:
        from .combo_bundle import resolve_combo_local_parts
        from .sku_alias import community_members
    except Exception:
        return False
    parts = resolve_combo_local_parts(seller)
    if len(parts) < 2:
        # 兼容命名还原成的 A+B+C 展示串
        if "+" not in seller:
            return False
        parts = [p.strip() for p in seller.split("+") if p.strip()]
        if len(parts) < 2:
            return False
    plan_members = set(community_members(plan))
    plan_members.add(plan)
    for part in parts:
        p = str(part or "").strip()
        if not p:
            continue
        if p in plan_members or local_sku_same_community(plan, p):
            return True
    return False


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

    plan = str(plan_local_sku or "").strip()
    cat = None
    if catalog_map is not None:
        cat = catalog_map.get((shop, pid, sk))
    # 目录已挂到本共同体时直接放行（组合链接常见）
    cat_local = str((cat or {}).get("local_sku") or "").strip()
    if cat_local and local_sku_same_community(plan, cat_local):
        return True

    seller = effective_seller_for_link(link, catalog_map=catalog_map)
    owner = resolve_link_owner_local_sku(shop, pid, sk, seller, catalog=cat)
    if owner and local_sku_same_community(plan, owner):
        return True
    # 组合命名常还原成 A+B+C，不能当单一本地 SKU 比共同体；按部件判断
    if _combo_parts_belong_to_plan(plan, seller) or _combo_parts_belong_to_plan(
        plan, owner or ""
    ):
        return True
    return False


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
