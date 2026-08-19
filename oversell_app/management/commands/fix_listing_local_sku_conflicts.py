"""修正商品目录/映射表中跨共同体错标 local_sku（以 seller 命名为准）。"""

from __future__ import annotations

import sys
from pathlib import Path

from django.core.management.base import BaseCommand

_TIKTOK_DIR = Path(__file__).resolve().parents[3] / "script" / "tiktok"
if str(_TIKTOK_DIR) not in sys.path:
    sys.path.insert(0, str(_TIKTOK_DIR))


class Command(BaseCommand):
    help = "扫描并修正 ShopListingSku / MapSellerSku 跨共同体错标（默认 dry-run）。"

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="写入数据库（默认仅预览）",
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=5000,
            help="最多扫描目录行数",
        )
        parser.add_argument(
            "--no-fix-maps",
            action="store_true",
            help="不修正 MapSellerSku",
        )
        parser.add_argument(
            "--scan-only",
            action="store_true",
            help="仅扫描不一致，不修正",
        )

    def handle(self, *args, **options):
        from oversell.link_guard_audit import (
            fix_listing_local_sku_from_naming,
            scan_seller_catalog_mismatches,
        )

        if options["scan_only"]:
            result = scan_seller_catalog_mismatches(limit=int(options["limit"]))
            self.stdout.write(self.style.SUCCESS(str(result)))
            return

        dry_run = not bool(options["apply"])
        result = fix_listing_local_sku_from_naming(
            dry_run=dry_run,
            limit=int(options["limit"]),
            fix_maps=not bool(options["no_fix_maps"]),
        )
        if dry_run:
            self.stdout.write(
                self.style.WARNING(
                    f"dry-run：将修正目录 {result.get('listing_fixed')} 条，"
                    f"映射 {result.get('map_fixed')} 条；加 --apply 写入"
                )
            )
        else:
            self.stdout.write(
                self.style.SUCCESS(
                    f"已修正目录 {result.get('listing_fixed')} 条，"
                    f"映射 {result.get('map_fixed')} 条"
                )
            )
        samples = result.get("samples") or []
        for row in samples[:10]:
            self.stdout.write(f"  {row}")
