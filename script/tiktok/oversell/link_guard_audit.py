"""link_guard 审计：ActionLog 记录、方案预览、目录/映射不一致扫描与修复。"""

from __future__ import annotations

import json
from typing import Any

from . import config as cfg


def _setup_django() -> None:
    import django

    django.setup()


def log_cross_community_rejections(
    plan_local_sku: str,
    rejected: list[dict[str, Any]],
    *,
    action: str,
    dry_run: bool = True,
    extra: dict[str, Any] | None = None,
) -> int:
    """将 cross_community 剔除写入 ActionLog；返回写入条数（0 或 1）。"""
    if not rejected:
        return 0
    _setup_django()
    from oversell_app.models import ActionLog

    plan = str(plan_local_sku or "").strip()
    sample = []
    for row in rejected[:30]:
        sample.append(
            {
                "shop_id": row.get("shop_id"),
                "product_id": row.get("product_id"),
                "sku_id": row.get("sku_id"),
                "seller_sku": row.get("seller_sku"),
                "link_owner_local_sku": row.get("link_owner_local_sku"),
                "catalog_seller_sku": row.get("catalog_seller_sku"),
                "catalog_local_sku": row.get("catalog_local_sku"),
                "reject_reason": row.get("reject_reason") or "cross_community",
            }
        )
    payload: dict[str, Any] = {
        "action": action,
        "rejected_count": len(rejected),
        "sample": sample,
    }
    if extra:
        payload.update(extra)
    detail = json.dumps(payload, ensure_ascii=False)
    ActionLog.objects.create(
        local_sku=plan or "(batch)",
        action=f"link_guard:{action}",
        level="info",
        detail=detail[:8000],
        dry_run=bool(dry_run),
    )
    return 1


def preview_local_sku_inventory_plan(
    local_sku: str,
    *,
    mode: str = "zero",
    quantity: int | None = None,
    keep_top_n: int | None = None,
    team: str = "",
) -> dict[str, Any]:
    """执行前预览：可操作链接数、共同体剔除数、缺 ID 数。"""
    from .inventory_zero import partition_listings_by_ids, plan_allocate_listings
    from .link_guard import filter_links_for_plan
    from .sku_links import filter_links_by_shop_team, list_links_for_local_sku, normalize_shop_team_filter, shop_team_label

    sku = str(local_sku or "").strip()
    mode_s = str(mode or "zero").strip().lower()
    if not sku:
        return {"ok": False, "error": "local_sku 必填"}

    if mode_s == "allocate":
        keep_n = max(0, int(keep_top_n or cfg.ALLOCATE_KEEP_TOP))
        plan = plan_allocate_listings(sku, keep_n, 0, shop_id=None)
        kept = list(plan.get("kept") or [])
        to_zero = list(plan.get("to_zero") or [])
        rejected = list(plan.get("rejected_cross_community") or [])
        return {
            "ok": True,
            "mode": mode_s,
            "local_sku": sku,
            "keep_top_n": keep_n,
            "operable_keep_count": len(kept),
            "operable_zero_count": len(to_zero),
            "operable_count": len(kept) + len(to_zero),
            "rejected_cross_community_count": len(rejected),
            "rejected_cross_community": rejected[:50],
            "catalog_zero_count": int(plan.get("catalog_zero_count") or 0),
            "listing_count": int(plan.get("listing_count") or 0),
        }

    links = list_links_for_local_sku(sku)
    allowed, rejected = filter_links_for_plan(sku, links)
    team_n = normalize_shop_team_filter(team)
    team_skipped = 0
    if team_n:
        before_n = len(allowed)
        allowed = filter_links_by_shop_team(allowed, team_n)
        team_skipped = max(0, before_n - len(allowed))
    complete, incomplete = partition_listings_by_ids(allowed)
    out: dict[str, Any] = {
        "ok": True,
        "mode": mode_s,
        "local_sku": sku,
        "operable_count": len(complete),
        "rejected_cross_community_count": len(rejected),
        "rejected_cross_community": rejected[:50],
        "incomplete_count": len(incomplete),
        "total_link_count": len(links),
        "team": team_n,
        "team_label": shop_team_label(team_n),
        "team_skipped_count": team_skipped,
    }
    if mode_s == "bulk_set" and quantity is not None:
        out["quantity"] = int(quantity)
    return out


def scan_seller_catalog_mismatches(*, limit: int = 2000) -> dict[str, Any]:
    """
    扫描商品目录 local_sku 与 seller 命名解析不一致（跨共同体视为严重错标）。
    """
    _setup_django()
    from oversell_app.models import ShopListingSku

    from .link_guard import local_sku_same_community, resolve_link_owner_local_sku
    from .sku_alias import resolve_seller_expected_local

    qs = (
        ShopListingSku.objects.filter(is_active=True, seller_sku__gt="")
        .exclude(match_source=ShopListingSku.MATCH_MANUAL)
        .order_by("-last_seen_at")
    )
    if limit > 0:
        qs = qs[: int(limit)]

    mismatches: list[dict[str, Any]] = []
    for row in qs.values(
        "shop_id", "product_id", "sku_id", "seller_sku", "local_sku", "match_source"
    ):
        sh = str(row.get("shop_id") or "").strip()
        seller = str(row.get("seller_sku") or "").strip()
        stored = str(row.get("local_sku") or "").strip()
        if not sh or not seller:
            continue
        expected = resolve_seller_expected_local(seller, shop_id=sh)
        if not expected:
            owner = resolve_link_owner_local_sku(
                sh,
                str(row.get("product_id") or ""),
                str(row.get("sku_id") or ""),
                seller,
                catalog={"seller_sku": seller, "local_sku": stored},
            )
            expected = owner or ""
        if not expected or not stored:
            continue
        if expected == stored:
            continue
        if local_sku_same_community(expected, stored):
            continue
        mismatches.append(
            {
                "shop_id": sh,
                "product_id": row.get("product_id"),
                "sku_id": row.get("sku_id"),
                "seller_sku": seller,
                "stored_local_sku": stored,
                "expected_local_sku": expected,
                "match_source": row.get("match_source") or "",
            }
        )

    if mismatches:
        log_cross_community_rejections(
            "(scan)",
            mismatches[:50],
            action="catalog_mismatch_scan",
            dry_run=True,
            extra={"mismatch_count": len(mismatches)},
        )
    return {
        "ok": True,
        "scanned_limit": int(limit),
        "mismatch_count": len(mismatches),
        "mismatches": mismatches[:100],
    }


def fix_listing_local_sku_from_naming(
    *,
    dry_run: bool = True,
    limit: int = 5000,
    fix_maps: bool = True,
) -> dict[str, Any]:
    """
    将非人工目录/映射中「命名与存储跨共同体冲突」的记录修正为命名结果。
    """
    _setup_django()
    from django.utils import timezone

    from oversell_app.models import MapSellerSku, ShopListingSku

    from .link_guard import local_sku_same_community
    from .sku_alias import resolve_seller_expected_local

    now = timezone.now()
    qs = (
        ShopListingSku.objects.filter(is_active=True, seller_sku__gt="")
        .exclude(match_source=ShopListingSku.MATCH_MANUAL)
        .order_by("-last_seen_at")
    )
    if limit > 0:
        qs = qs[: int(limit)]

    listing_fixed = 0
    map_fixed = 0
    samples: list[dict[str, Any]] = []

    for obj in qs.iterator(chunk_size=500):
        seller = str(obj.seller_sku or "").strip()
        stored = str(obj.local_sku or "").strip()
        if not seller:
            continue
        expected = resolve_seller_expected_local(seller, shop_id=obj.shop_id)
        if not expected or expected == stored:
            continue
        if stored and local_sku_same_community(expected, stored):
            continue
        samples.append(
            {
                "shop_id": obj.shop_id,
                "product_id": obj.product_id,
                "sku_id": obj.sku_id,
                "seller_sku": seller,
                "from": stored,
                "to": expected,
            }
        )
        if not dry_run:
            obj.local_sku = expected
            obj.match_source = ShopListingSku.MATCH_NAMING
            obj.matched_at = now
            obj.synced_at = now
            obj.save(
                update_fields=[
                    "local_sku",
                    "match_source",
                    "matched_at",
                    "synced_at",
                ]
            )
        listing_fixed += 1

        if fix_maps and not dry_run:
            mp = MapSellerSku.objects.filter(
                shop_id=obj.shop_id, seller_sku=seller
            ).first()
            if mp and mp.local_sku != expected:
                if not local_sku_same_community(str(mp.local_sku or ""), expected):
                    mp.local_sku = expected
                    mp.updated_at = now
                    mp.save(update_fields=["local_sku", "updated_at"])
                    map_fixed += 1

    if listing_fixed:
        log_cross_community_rejections(
            "(fix)",
            samples[:30],
            action="fix_listing_local_sku",
            dry_run=bool(dry_run),
            extra={
                "listing_fixed": listing_fixed,
                "map_fixed": map_fixed,
            },
        )

    return {
        "ok": True,
        "dry_run": bool(dry_run),
        "listing_fixed": listing_fixed,
        "map_fixed": map_fixed,
        "samples": samples[:50],
    }
