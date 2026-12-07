"""将重复 shop_id（同一 TikTok cipher）合并到 canonical 店铺并删除重复行。"""

from __future__ import annotations

from django.core.management.base import BaseCommand
from django.db import transaction
from accounts.models import ShopAssignment, ShopBindRequest
from oversell_app.models import (
    InventoryAdjustLog,
    ListingInventoryCache,
    MapSellerSku,
    OrderLine,
    PortalMessage,
    ProfitComputeRun,
    ProfitOrder,
    Shop,
    ShopListingSku,
)


class Command(BaseCommand):
    help = "Merge duplicate Shop rows (same Open API identity) into one shop_id."

    def add_arguments(self, parser):
        parser.add_argument("--keep", required=True, help="保留的 shop_id")
        parser.add_argument("--drop", required=True, help="删除的 shop_id")
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="只校验与统计，不写库",
        )
        parser.add_argument(
            "--force",
            action="store_true",
            help="cipher/app_key 不一致时仍合并（慎用）",
        )

    def handle(self, *args, **options):
        keep_id = str(options["keep"]).strip()
        drop_id = str(options["drop"]).strip()
        dry = bool(options["dry_run"])
        force = bool(options["force"])

        if not keep_id or not drop_id or keep_id == drop_id:
            self.stderr.write("keep/drop 无效")
            return

        keep = Shop.objects.filter(pk=keep_id).first()
        drop = Shop.objects.filter(pk=drop_id).first()
        if not keep or not drop:
            self.stderr.write(f"Shop 不存在: keep={bool(keep)} drop={bool(drop)}")
            return

        cred_fields = ("app_key", "app_secret", "tiktok_shop_cipher")
        cred_ok = all(getattr(keep, f) == getattr(drop, f) for f in cred_fields)
        if not cred_ok and not force:
            self.stderr.write("app_key/app_secret/cipher 不一致，拒绝合并（加 --force 可强制）")
            return

        if not keep.tiktok_shop_cipher:
            self.stderr.write("keep 店无 tiktok_shop_cipher，请先授权")
            return

        stats: dict[str, int] = {}

        def bump(key: str, n: int) -> None:
            stats[key] = stats.get(key, 0) + n

        with transaction.atomic():
            bump("order_line_update", OrderLine.objects.filter(shop_id=drop_id).update(shop_id=keep_id))

            keep_orders = set(
                ProfitOrder.objects.filter(shop_id=keep_id).values_list("order_id", flat=True)
            )
            dup_po = ProfitOrder.objects.filter(shop_id=drop_id, order_id__in=keep_orders)
            bump("profit_order_delete_dup", dup_po.count())
            if not dry:
                dup_po.delete()
            bump(
                "profit_order_update",
                ProfitOrder.objects.filter(shop_id=drop_id).update(shop_id=keep_id),
            )

            for row in MapSellerSku.objects.filter(shop_id=drop_id).iterator():
                exists = MapSellerSku.objects.filter(
                    shop_id=keep_id, seller_sku=row.seller_sku
                ).exists()
                if exists:
                    bump("map_seller_sku_delete_dup", 1)
                    if not dry:
                        row.delete()
                else:
                    bump("map_seller_sku_update", 1)
                    if not dry:
                        row.shop_id = keep_id
                        row.save(update_fields=["shop_id"])

            bump(
                "shop_listing_sku_delete",
                ShopListingSku.objects.filter(shop_id=drop_id).count(),
            )
            if not dry:
                ShopListingSku.objects.filter(shop_id=drop_id).delete()

            for row in ListingInventoryCache.objects.filter(shop_id=drop_id).iterator():
                exists = ListingInventoryCache.objects.filter(
                    shop_id=keep_id,
                    product_id=row.product_id,
                    sku_id=row.sku_id,
                ).exists()
                if exists:
                    bump("listing_inv_cache_delete_dup", 1)
                    if not dry:
                        row.delete()
                else:
                    bump("listing_inv_cache_update", 1)
                    if not dry:
                        row.shop_id = keep_id
                        row.save(update_fields=["shop_id"])

            bump(
                "inventory_adjust_log_update",
                InventoryAdjustLog.objects.filter(shop_id=drop_id).update(shop_id=keep_id),
            )
            keep_run_keys = set(
                ProfitComputeRun.objects.filter(shop_id=keep_id).values_list(
                    "start_date", "end_date", "trigger"
                )
            )
            dup_runs = [
                r
                for r in ProfitComputeRun.objects.filter(shop_id=drop_id).only(
                    "id", "start_date", "end_date", "trigger"
                )
                if (r.start_date, r.end_date, r.trigger) in keep_run_keys
            ]
            bump("profit_compute_run_delete_dup", len(dup_runs))
            if not dry and dup_runs:
                ProfitComputeRun.objects.filter(
                    id__in=[r.id for r in dup_runs]
                ).delete()
            bump(
                "profit_compute_run_update",
                ProfitComputeRun.objects.filter(shop_id=drop_id).update(shop_id=keep_id),
            )
            bump(
                "portal_message_update",
                PortalMessage.objects.filter(shop_id=drop_id).update(shop_id=keep_id),
            )

            keep_asg = ShopAssignment.objects.filter(shop_id=keep_id).first()
            for asg in ShopAssignment.objects.filter(shop_id=drop_id):
                if keep_asg:
                    bump("shop_assignment_delete_drop", 1)
                    if not dry:
                        asg.delete()
                else:
                    bump("shop_assignment_update", 1)
                    if not dry:
                        asg.shop_id = keep_id
                        asg.save(update_fields=["shop_id"])
                    keep_asg = asg

            bump(
                "shop_bind_request_update",
                ShopBindRequest.objects.filter(shop_id=drop_id).update(shop_id=keep_id),
            )

            # 较新的 token 写入 keep
            if drop.updated_at and (not keep.updated_at or drop.updated_at > keep.updated_at):
                bump("shop_tokens_copied_from_drop", 1)
                if not dry:
                    keep.access_token = drop.access_token
                    keep.refresh_token = drop.refresh_token
                    keep.updated_at = drop.updated_at

            shop_dirty = False
            if not keep.team and drop.team:
                bump("shop_team_merged", 1)
                if not dry:
                    keep.team = drop.team
                    shop_dirty = True
            if shop_dirty and not dry:
                keep.save(
                    update_fields=[
                        "team",
                        "access_token",
                        "refresh_token",
                        "updated_at",
                    ]
                    if keep.updated_at
                    else ["team"]
                )
            elif not dry and drop.updated_at and (
                not keep.updated_at or drop.updated_at > keep.updated_at
            ):
                keep.save(update_fields=["access_token", "refresh_token", "updated_at"])

            if not dry:
                drop.delete()
            bump("shop_drop_deleted", 1)

            if dry:
                transaction.set_rollback(True)

        self.stdout.write(f"keep={keep_id} drop={drop_id} dry_run={dry} cred_match={cred_ok}")
        for k in sorted(stats):
            self.stdout.write(f"  {k}: {stats[k]}")
