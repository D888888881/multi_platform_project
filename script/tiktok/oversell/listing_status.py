"""商品链接在售状态：调库存 / SKU 链接页只处理 ACTIVATE（在售）。"""

from __future__ import annotations

from typing import Any, Iterable

# TikTok 商品在售状态（Open API product.status）
ON_SALE_PRODUCT_STATUS = "ACTIVATE"
ON_SALE_PRODUCT_STATUSES = frozenset({ON_SALE_PRODUCT_STATUS})


def normalize_product_status(status: Any) -> str:
    return str(status or "").strip().upper()


def is_onsale_product_status(status: Any) -> bool:
    """是否在售（可调库存、可在链接页展示）。"""
    return normalize_product_status(status) in ON_SALE_PRODUCT_STATUSES


def listing_status_key(
    shop_id: Any, product_id: Any, sku_id: Any
) -> tuple[str, str, str]:
    return (
        str(shop_id or "").strip(),
        str(product_id or "").strip(),
        str(sku_id or "").strip(),
    )


def load_listing_status_map(
    keys: Iterable[tuple[str, str, str]],
) -> dict[tuple[str, str, str], str]:
    """批量查 ShopListingSku.product_status。"""
    key_list = [listing_status_key(*k) for k in keys if k]
    key_list = [k for k in key_list if k[0] and k[1] and k[2]]
    if not key_list:
        return {}
    from oversell_app.models import ShopListingSku

    shops = {k[0] for k in key_list}
    products = {k[1] for k in key_list}
    skus = {k[2] for k in key_list}
    wanted = set(key_list)
    out: dict[tuple[str, str, str], str] = {}
    for r in (
        ShopListingSku.objects.filter(
            shop_id__in=shops, product_id__in=products, sku_id__in=skus
        ).values("shop_id", "product_id", "sku_id", "product_status")
    ):
        key = listing_status_key(r["shop_id"], r["product_id"], r["sku_id"])
        if key not in wanted:
            continue
        out[key] = normalize_product_status(r.get("product_status"))
    return out


def enrich_links_product_status(links: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """为缺少 product_status 的链接补目录状态。"""
    need: list[tuple[str, str, str]] = []
    for lk in links:
        if str(lk.get("product_status") or "").strip():
            continue
        key = listing_status_key(lk.get("shop_id"), lk.get("product_id"), lk.get("sku_id"))
        if key[0] and key[1] and key[2]:
            need.append(key)
    if not need:
        return links
    status_map = load_listing_status_map(need)
    for lk in links:
        if str(lk.get("product_status") or "").strip():
            continue
        key = listing_status_key(lk.get("shop_id"), lk.get("product_id"), lk.get("sku_id"))
        st = status_map.get(key)
        if st:
            lk["product_status"] = st
    return links


def filter_onsale_links(
    links: list[dict[str, Any]],
    *,
    enrich: bool = True,
) -> list[dict[str, Any]]:
    """
    只保留在售链接。
    enrich=True 时先从商品目录补状态；仍无状态或非 ACTIVATE 的丢弃。
    """
    rows = enrich_links_product_status(list(links)) if enrich else list(links)
    out: list[dict[str, Any]] = []
    for lk in rows:
        if is_onsale_product_status(lk.get("product_status")):
            out.append(lk)
    return out


def load_onsale_catalog_for_local_skus(
    local_skus: Iterable[str],
) -> list[dict[str, str]]:
    """共同体当前在售目录行（ACTIVATE + is_active）。"""
    members = [str(s or "").strip() for s in local_skus if str(s or "").strip()]
    if not members:
        return []
    from oversell_app.models import ShopListingSku

    rows = (
        ShopListingSku.objects.filter(
            local_sku__in=members,
            is_active=True,
            product_status__iexact=ON_SALE_PRODUCT_STATUS,
        )
        .exclude(product_id="")
        .exclude(sku_id="")
        .values("shop_id", "product_id", "sku_id", "seller_sku", "product_status")
    )
    out: list[dict[str, str]] = []
    for r in rows:
        out.append(
            {
                "shop_id": str(r.get("shop_id") or "").strip(),
                "product_id": str(r.get("product_id") or "").strip(),
                "sku_id": str(r.get("sku_id") or "").strip(),
                "seller_sku": str(r.get("seller_sku") or "").strip(),
                "product_status": normalize_product_status(r.get("product_status"))
                or ON_SALE_PRODUCT_STATUS,
            }
        )
    return [x for x in out if x["shop_id"] and x["product_id"] and x["sku_id"]]


def remap_links_to_onsale_catalog(
    links: list[dict[str, Any]],
    *,
    local_sku: str,
) -> list[dict[str, Any]]:
    """
    把历史订单里的商品 ID / 卖家 SKU 对齐到当前在售目录。
    下架、冻结、非 ACTIVATE 一律丢弃；同一当前链接合并销量后重算链接日销。
    """
    sku = str(local_sku or "").strip()
    if not sku or not links:
        return []
    from . import config as cfg
    from .metrics import daily_avg
    from .sku_alias import community_members

    members = community_members(sku) or [sku]
    catalog = load_onsale_catalog_for_local_skus(members)

    def _listing_v(sold_3d: float, sold_7d: float) -> float:
        w3 = float(cfg.LISTING_V_WEIGHT_3D)
        w7 = float(cfg.LISTING_V_WEIGHT_7D)
        s = w3 + w7
        if s <= 1e-12:
            w3, w7, s = 0.7, 0.3, 1.0
        return (w3 / s) * daily_avg(sold_3d, 3) + (w7 / s) * daily_avg(sold_7d, 7)
    by_shop_skuid: dict[tuple[str, str], dict[str, str]] = {}
    by_shop_seller: dict[tuple[str, str], dict[str, str]] = {}
    for c in catalog:
        by_shop_skuid[(c["shop_id"], c["sku_id"])] = c
        if c["seller_sku"]:
            by_shop_seller[(c["shop_id"], c["seller_sku"])] = c

    merged: dict[tuple[str, str, str], dict[str, Any]] = {}
    for lk in links:
        shop = str(lk.get("shop_id") or "").strip()
        pid = str(lk.get("sku_id") or "").strip()
        seller = str(lk.get("seller_sku") or "").strip()
        hit = by_shop_skuid.get((shop, pid)) or by_shop_seller.get((shop, seller))
        if not hit:
            continue
        key = (hit["shop_id"], hit["product_id"], hit["sku_id"])
        s3 = float(lk.get("sold_3d") or 0)
        s7 = float(lk.get("sold_7d") or 0)
        sold = int(lk.get("sold_qty") or 0)
        if key not in merged:
            row = dict(lk)
            row["shop_id"] = hit["shop_id"]
            row["product_id"] = hit["product_id"]
            row["sku_id"] = hit["sku_id"]
            row["seller_sku"] = hit["seller_sku"] or seller
            row["product_status"] = hit["product_status"]
            row["sold_3d"] = s3
            row["sold_7d"] = s7
            row["sold_qty"] = sold
            row["v"] = round(_listing_v(s3, s7), 4)
            merged[key] = row
        else:
            dest = merged[key]
            dest["sold_3d"] = float(dest.get("sold_3d") or 0) + s3
            dest["sold_7d"] = float(dest.get("sold_7d") or 0) + s7
            dest["sold_qty"] = int(dest.get("sold_qty") or 0) + sold
            dest["v"] = round(
                _listing_v(float(dest["sold_3d"]), float(dest["sold_7d"])),
                4,
            )
    return list(merged.values())
