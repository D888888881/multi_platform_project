"""写入 3 条真实改价待办：确认执行会调用 TikTok API 改商店后台价格。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

_ORDER_DIR = Path(__file__).resolve().parent.parent
_PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(_ORDER_DIR) not in sys.path:
    sys.path.insert(0, str(_ORDER_DIR))
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "multi_platform_project.settings")

import django

django.setup()

from django.utils import timezone
from oversell_app.models import OrderLine, PortalMessage, Shop


def main() -> None:
    # 清理此前模拟测试消息
    PortalMessage.objects.filter(local_sku__startswith="TEST-PRICE-").exclude(
        status=PortalMessage.ST_DISMISSED
    ).update(status=PortalMessage.ST_DISMISSED, updated_at=timezone.now())

    token_shops = set(
        Shop.objects.filter(enabled=True)
        .exclude(access_token="")
        .values_list("shop_id", flat=True)
    )

    seen: set[tuple] = set()
    rows: list[dict] = []
    for r in (
        OrderLine.objects.filter(shop_id__in=token_shops)
        .exclude(product_id="")
        .exclude(sku_id="")
        .exclude(seller_sku="")
        .order_by("-updated_at")
        .values(
            "shop_id",
            "seller_sku",
            "product_id",
            "sku_id",
            "origin_sale_price_mxn",
        )[:500]
    ):
        price = float(r.get("origin_sale_price_mxn") or 0)
        if price <= 0:
            continue
        k = (r["shop_id"], r["product_id"], r["sku_id"])
        if k in seen:
            continue
        seen.add(k)
        rows.append(dict(r))
        if len(rows) >= 3:
            break

    if len(rows) < 3:
        raise SystemExit(f"仅找到 {len(rows)} 条可用链接（需有 token + 现价）")

    # 小幅改价，便于测通真实 API（降 / 升 / 再降）
    specs = [
        {
            "level": "cut",
            "action": "CUT_PRICE",
            "scenario": "live_test_cut",
            "sales_tag": "正常",
            "life_tag": "中品",
            "step_pct": -0.01,
            "delta": -0.01,
            "body": "【真实改价测试】降价约 1%，确认后将调用 TikTok API 修改商店后台价格",
        },
        {
            "level": "raise",
            "action": "RAISE_PRICE",
            "scenario": "live_test_raise",
            "sales_tag": "畅销",
            "life_tag": "中品",
            "step_pct": 0.01,
            "delta": 0.01,
            "body": "【真实改价测试】涨价约 1%，确认后将调用 TikTok API 修改商店后台价格",
        },
        {
            "level": "cut",
            "action": "CUT_PRICE",
            "scenario": "live_test_cut2",
            "sales_tag": "滞销",
            "life_tag": "老品",
            "step_pct": -0.02,
            "delta": -0.02,
            "body": "【真实改价测试】降价约 2%，确认后将调用 TikTok API 修改商店后台价格",
        },
    ]

    now = timezone.now()
    for i, (row, sp) in enumerate(zip(rows, specs), start=1):
        cur = round(float(row["origin_sale_price_mxn"]), 2)
        new_p = round(cur * (1 + float(sp["delta"])), 2)
        if new_p == cur:
            new_p = round(cur + (1 if sp["delta"] > 0 else -1), 2)
        # 保本压低，避免执行时被 floor 拦截
        floor = round(min(cur, new_p) * 0.5, 2)
        local_sku = f"LIVE-PRICE-{i}-{row['seller_sku']}"[:64]
        payload = {
            "avail": 50,
            "v": 5.0,
            "days_left": 40.0,
            "target_v": 5.0,
            "target_days": 60.0,
            "deviation": 0.2,
            "current_price_mxn": cur,
            "floor_price_mxn": floor,
            "new_price_mxn": new_p,
            "step_pct": sp["step_pct"],
            "sales_tag": sp["sales_tag"],
            "life_tag": sp["life_tag"],
            "product_id": row["product_id"],
            "sku_id": row["sku_id"],
            "seller_sku": row["seller_sku"],
            "scenario": sp["scenario"],
            "dry_run": False,
            "test_simulate": False,
            "live_api": True,
        }
        title = (
            f"【调价·{sp['level']}】[{row['shop_id']}] {row['seller_sku']} "
            f"MX${cur:.2f}→{new_p:.2f}"
        )
        msg = PortalMessage.objects.create(
            shop_id=row["shop_id"],
            msg_type=PortalMessage.MSG_COMMAND,
            category="pricing",
            level=sp["level"],
            title=title[:256],
            body=sp["body"],
            local_sku=local_sku,
            action_code=sp["action"],
            payload=payload,
            status=PortalMessage.ST_PENDING,
            created_at=now,
            updated_at=now,
        )
        print(
            f"id={msg.id} shop={msg.shop_id} seller={row['seller_sku']} "
            f"pid={row['product_id']} sid={row['sku_id']} "
            f"{cur}->{new_p} LIVE"
        )

    print("OK: 3 live pricing messages created (confirm will call TikTok API)")


if __name__ == "__main__":
    main()
