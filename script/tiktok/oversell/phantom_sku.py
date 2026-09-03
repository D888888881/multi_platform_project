"""识别并清理不在「产品信息」白名单内的假 local_sku。"""

from __future__ import annotations

from typing import Any


def _setup_django() -> None:
    import os
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    order_dir = Path(__file__).resolve().parents[1]
    for p in (str(root), str(order_dir)):
        if p not in sys.path:
            sys.path.insert(0, p)
    import django

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "multi_platform_project.settings")
    django.setup()


def is_phantom_local_sku(local_sku: str) -> bool:
    """
    脏 SKU：不在毛利配置「产品信息」且不在「产品管理」白名单内。
    """
    from .sku_naming import has_seller_mark_prefix, is_combo_wrapper_sku

    s = str(local_sku or "").strip()
    if not s:
        return False
    if has_seller_mark_prefix(s) or is_combo_wrapper_sku(s):
        return True
    try:
        from profit.cost_catalog import is_known_local_sku

        return not is_known_local_sku(s)
    except Exception:
        return False


def purge_phantom_local_skus(*, dry_run: bool = True, verbose: bool = True) -> dict[str, Any]:
    """清理 SkuMetrics / 映射表中不在产品信息且不在产品管理的 local_sku。"""
    _setup_django()
    from django.utils import timezone
    from oversell_app.models import (
        MapSellerSku,
        MapTracking,
        OrderLine,
        ShopListingSku,
        SkuMetrics,
        StockSnapshot,
    )

    from .db import normalize_seller_sku_key

    now = timezone.now()
    phantom: set[str] = set()

    for sku in SkuMetrics.objects.values_list("local_sku", flat=True).distinct():
        if is_phantom_local_sku(str(sku)):
            phantom.add(str(sku))

    for sku in MapSellerSku.objects.values_list("local_sku", flat=True).distinct():
        s = str(sku)
        if is_phantom_local_sku(s):
            phantom.add(s)

    for sku in StockSnapshot.objects.values_list("local_sku", flat=True).distinct():
        s = str(sku)
        if is_phantom_local_sku(s):
            phantom.add(s)

    if verbose:
        samples = sorted(phantom)[:40]
        print(
            f"[phantom] 非白名单 SKU {len(phantom)} 个"
            + (" (dry-run)" if dry_run else "")
        )
        for s in samples:
            print(f"    - {s}")
        if len(phantom) > len(samples):
            print(f"    … 另有 {len(phantom) - len(samples)} 个")

    stats: dict[str, Any] = {
        "phantom_count": len(phantom),
        "dry_run": dry_run,
        "metrics_deleted": 0,
        "stock_deleted": 0,
        "tracking_deleted": 0,
        "seller_maps_deleted": 0,
        "orders_reset": 0,
        "listings_reset": 0,
    }
    if dry_run or not phantom:
        return stats

    skus = list(phantom)
    stats["metrics_deleted"] = SkuMetrics.objects.filter(local_sku__in=skus).delete()[0]
    stats["stock_deleted"] = StockSnapshot.objects.filter(local_sku__in=skus).delete()[0]
    stats["tracking_deleted"] = MapTracking.objects.filter(local_sku__in=skus).delete()[0]
    stats["seller_maps_deleted"] = MapSellerSku.objects.filter(local_sku__in=skus).delete()[0]

    stats["orders_reset"] = (
        OrderLine.objects.filter(local_sku__in=skus)
        .exclude(local_sku="")
        .update(local_sku="", map_status="pending", updated_at=now)
    )
    stats["listings_reset"] = (
        ShopListingSku.objects.filter(local_sku__in=skus)
        .exclude(local_sku="")
        .update(
            local_sku="",
            match_source="",
            matched_at=None,
        )
    )

    for seller in skus:
        key = normalize_seller_sku_key(seller)
        if not key:
            continue
        stats["orders_reset"] += OrderLine.objects.filter(
            seller_sku=key, local_sku=key
        ).update(local_sku="", map_status="pending", updated_at=now)
        stats["seller_maps_deleted"] += MapSellerSku.objects.filter(
            seller_sku=key, local_sku=key
        ).delete()[0]

    if verbose:
        print(f"[phantom] 清理完成: {stats}")
    return stats
