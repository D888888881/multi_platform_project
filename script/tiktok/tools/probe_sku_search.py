"""Probe why a local SKU is missing from oversell / sku-links search."""
from __future__ import annotations

import os
import sys

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
_TIKTOK = os.path.join(_ROOT, "script", "tiktok")
if _TIKTOK not in sys.path:
    sys.path.insert(0, _TIKTOK)

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "multi_platform_project.settings")


def main() -> None:
    import django

    django.setup()

    sku = (sys.argv[1] if len(sys.argv) > 1 else "R065-B-4").strip()
    from oversell_app.models import (
        MapSellerSku,
        PortalMessage,
        SkuAliasMember,
        SkuMetrics,
        StockSnapshot,
    )
    from oversell.sku_alias import community_canonical, community_members
    from oversell.sku_links import expand_local_sku_search_terms, list_sku_link_groups
    from profit.cost_catalog import is_known_local_sku, known_local_sku_key

    print("sku:", sku)
    print("known:", is_known_local_sku(sku), "key:", known_local_sku_key(sku))
    print("canon:", community_canonical(sku))
    print("members:", community_members(sku))
    print("expand:", expand_local_sku_search_terms(sku))

    print("SkuMetrics icontains:", list(SkuMetrics.objects.filter(local_sku__icontains=sku).values("local_sku", "avail")[:5]))
    print(
        "SkuMetrics R065*:",
        list(SkuMetrics.objects.filter(local_sku__icontains="R065").values_list("local_sku", flat=True).distinct()[:40]),
    )
    print("StockSnapshot:", list(StockSnapshot.objects.filter(local_sku__icontains=sku).values("local_sku", "avail")[:5]))
    print(
        "MapSellerSku:",
        list(MapSellerSku.objects.filter(local_sku__icontains=sku).values_list("local_sku", flat=True).distinct()[:10]),
    )
    print(
        "Alias R065:",
        list(SkuAliasMember.objects.filter(local_sku__icontains="R065").values_list("local_sku", flat=True)[:20]),
    )
    print("Message:", PortalMessage.objects.filter(local_sku__icontains=sku).order_by("-id").values("id", "local_sku", "status").first())

    data = list_sku_link_groups(q=sku, page=1, page_size=20)
    print("list_sku_link_groups total:", data.get("total"), "items:", [x.get("local_sku") for x in data.get("items", [])])


if __name__ == "__main__":
    main()
