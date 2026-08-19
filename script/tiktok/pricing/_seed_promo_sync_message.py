"""写入一条带促销同步的真实改价待办（MX-FHM02）。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

_TT = Path(__file__).resolve().parents[1]
_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(_TT))
sys.path.insert(0, str(_ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "multi_platform_project.settings")

import django

django.setup()

from django.utils import timezone
from oversell_app.models import PortalMessage
from pricing.promotions import find_promotions_for_sku, promotions_snapshot_for_message
from tiktok_open_api_client import TikTokOpenAPIClient


def main() -> None:
    shop = "TK-27UTOGRU.MX"
    pid = "1732246438831033094"
    sid = "1731173120983795462"
    seller = "MX-FHM02"
    cur = 227.03
    step = -0.02
    newp = round(cur * (1 + step), 2)
    floor = round(min(cur, newp) * 0.5, 2)

    client = TikTokOpenAPIClient.from_shop(shop)
    client.ensure_ready()
    hits = find_promotions_for_sku(client, product_id=pid, sku_id=sid)
    snap = promotions_snapshot_for_message(hits)

    PortalMessage.objects.filter(
        shop_id=shop, category="pricing", status="pending", local_sku__icontains="MX-FHM02"
    ).update(status="dismissed", updated_at=timezone.now())

    payload = {
        "avail": 50,
        "v": 5.0,
        "days_left": 40.0,
        "target_v": 5.0,
        "target_days": 60.0,
        "deviation": 0.2,
        "current_price_mxn": cur,
        "floor_price_mxn": floor,
        "new_price_mxn": newp,
        "step_pct": step,
        "sales_tag": "正常",
        "life_tag": "中品",
        "product_id": pid,
        "sku_id": sid,
        "seller_sku": seller,
        "scenario": "live_promo_sync_test",
        "dry_run": False,
        "test_simulate": False,
        "live_api": True,
        "promotions": snap,
        "promo_warning": snap.get("warning") or "",
    }
    title = (
        f"【调价·cut】[{shop}] {seller} "
        f"MX${cur:.2f}→{newp:.2f} ·含促销"
    )
    body = (
        "【真实改价+促销同步测试】零售价与秒杀活动价将一并调整（step -2%）。\n"
        + (snap.get("warning") or "")
    )
    now = timezone.now()
    msg = PortalMessage.objects.create(
        shop_id=shop,
        msg_type=PortalMessage.MSG_COMMAND,
        category="pricing",
        level="cut",
        title=title[:256],
        body=body,
        local_sku=f"LIVE-PROMO-{seller}",
        action_code="CUT_PRICE",
        payload=payload,
        status=PortalMessage.ST_PENDING,
        created_at=now,
        updated_at=now,
    )
    print(
        f"created id={msg.id} retail {cur}->{newp} "
        f"promo_eff={snap.get('effective_promo_price_mxn')} "
        f"syncable={snap.get('syncable_count')}"
    )


if __name__ == "__main__":
    main()
