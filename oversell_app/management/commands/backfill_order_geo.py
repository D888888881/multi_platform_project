"""回填 OrderLine.recipient_state / recipient_city（从 TikTok 订单详情）。"""

from __future__ import annotations

import sys
import time
from pathlib import Path

from django.core.management.base import BaseCommand
from django.db.models import Q

_TIKTOK_DIR = Path(__file__).resolve().parents[3] / "script" / "tiktok"
if str(_TIKTOK_DIR) not in sys.path:
    sys.path.insert(0, str(_TIKTOK_DIR))

from oversell.mx_state import parse_recipient_geo  # noqa: E402


class Command(BaseCommand):
    help = "从 TikTok Open API 订单详情回填收货州/城市（供首页订单分布图）。"

    def add_arguments(self, parser):
        parser.add_argument("--shop-id", default="", help="仅处理指定店铺")
        parser.add_argument("--days", type=int, default=30, help="最近 N 天 create_date")
        parser.add_argument("--limit", type=int, default=200, help="最多处理订单数")
        parser.add_argument("--sleep", type=float, default=0.25, help="详情 API 间隔秒")

    def handle(self, *args, **options):
        from datetime import date, timedelta

        from oversell_app.models import OrderLine, Shop
        from tiktok_open_api_client import TikTokOpenAPIClient, TikTokOpenAPIError

        shop_id = str(options.get("shop_id") or "").strip()
        days = max(1, int(options.get("days") or 30))
        limit = max(1, int(options.get("limit") or 200))
        sleep_s = max(0.0, float(options.get("sleep") or 0.25))
        start = (date.today() - timedelta(days=days - 1)).isoformat()

        shops = Shop.objects.filter(enabled=True, platform="tiktok")
        if shop_id:
            shops = shops.filter(shop_id=shop_id)
        if not shops.exists():
            self.stdout.write(self.style.WARNING("无可用 TikTok 店铺"))
            return

        updated_orders = 0
        skipped = 0
        errors = 0

        for shop in shops:
            missing_ids: list[str] = []
            seen: set[str] = set()
            qs = (
                OrderLine.objects.filter(
                    shop_id=shop.shop_id,
                    create_date__gte=start,
                )
                .filter(Q(recipient_state="") | Q(recipient_state__isnull=True))
                .values_list("order_id", flat=True)
                .order_by("-create_date")
            )
            for oid in qs.iterator(chunk_size=500):
                if oid in seen:
                    continue
                seen.add(str(oid))
                missing_ids.append(str(oid))
                if len(missing_ids) >= limit:
                    break
            if not missing_ids:
                continue

            self.stdout.write(f"[{shop.shop_id}] 待回填 {len(missing_ids)} 单")
            try:
                client = TikTokOpenAPIClient.from_shop(shop.shop_id)
                client.ensure_ready()
            except TikTokOpenAPIError as exc:
                self.stdout.write(self.style.ERROR(f"  初始化失败: {exc}"))
                errors += len(missing_ids)
                continue

            batch_size = 20
            for i in range(0, len(missing_ids), batch_size):
                chunk = missing_ids[i : i + batch_size]
                try:
                    resp = client.get_order_detail(chunk)
                except TikTokOpenAPIError as exc:
                    self.stdout.write(self.style.ERROR(f"  详情失败: {exc}"))
                    errors += len(chunk)
                    time.sleep(sleep_s)
                    continue

                orders = (resp.get("data") or {}).get("orders") or []
                if not orders and resp.get("data"):
                    # 兼容单条结构
                    one = resp.get("data")
                    if isinstance(one, dict) and one.get("id"):
                        orders = [one]

                by_id = {str(o.get("id") or ""): o for o in orders if o.get("id")}
                for oid in chunk:
                    order = by_id.get(oid)
                    if not order:
                        skipped += 1
                        continue
                    state, city = parse_recipient_geo(order)
                    if not state and not city:
                        skipped += 1
                        continue
                    cnt = OrderLine.objects.filter(
                        shop_id=shop.shop_id, order_id=oid
                    ).update(recipient_state=state[:128], recipient_city=city[:128])
                    if cnt:
                        updated_orders += 1
                time.sleep(sleep_s)

        self.stdout.write(
            self.style.SUCCESS(
                f"完成：更新 {updated_orders} 单，跳过 {skipped}，错误 {errors}"
            )
        )
