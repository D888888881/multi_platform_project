"""一次性：写入 3 条测试调价待办（payload.test_simulate=True，确认执行不改线上）。"""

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
from oversell_app.models import OrderLine, PortalMessage


def main() -> None:
    seen: set[tuple[str, str]] = set()
    rows: list[dict] = []
    for r in (
        OrderLine.objects.exclude(product_id="")
        .exclude(sku_id="")
        .exclude(seller_sku="")
        .order_by("-updated_at")
        .values("shop_id", "seller_sku", "product_id", "sku_id")[:300]
    ):
        k = (r["shop_id"], r["seller_sku"])
        if k in seen:
            continue
        seen.add(k)
        rows.append(dict(r))
        if len(rows) >= 3:
            break

    if len(rows) < 3:
        raise SystemExit(f"仅找到 {len(rows)} 条带 product/sku 的链接，无法生成 3 条")

    specs = [
        {
            "level": "cut",
            "action": "CUT_PRICE",
            "scenario": "too_slow",
            "sales_tag": "滞销",
            "life_tag": "老品",
            "step_pct": -0.08,
            "avail": 120,
            "v": 1.2,
            "days_left": 100.0,
            "target_v": 2.0,
            "target_days": 60.0,
            "deviation": 0.45,
            "current": 299.0,
            "floor": 180.0,
            "delta": -0.08,
            "body": "【测试】卖速偏慢，建议降价控速（模拟消息；确认执行 dry_run，不改线上）",
        },
        {
            "level": "raise",
            "action": "RAISE_PRICE",
            "scenario": "tight_inventory",
            "sales_tag": "畅销",
            "life_tag": "中品",
            "step_pct": 0.05,
            "avail": 40,
            "v": 12.5,
            "days_left": 28.0,
            "target_v": 8.0,
            "target_days": 45.0,
            "deviation": -0.35,
            "current": 249.0,
            "floor": 160.0,
            "delta": 0.05,
            "body": "【测试】库存紧张，建议涨价控速（模拟消息；确认执行 dry_run，不改线上）",
        },
        {
            "level": "hot_gentle",
            "action": "RAISE_PRICE",
            "scenario": "hot_long_runway",
            "sales_tag": "畅销",
            "life_tag": "新品",
            "step_pct": 0.03,
            "avail": 200,
            "v": 15.0,
            "days_left": 120.0,
            "target_v": 12.0,
            "target_days": 90.0,
            "deviation": -0.1,
            "current": 189.0,
            "floor": 140.0,
            "delta": 0.03,
            "body": "【测试】畅销且可卖天数长，建议温和涨价（模拟消息；确认执行 dry_run，不改线上）",
        },
    ]

    now = timezone.now()
    created = []
    for i, (row, sp) in enumerate(zip(rows, specs), start=1):
        cur = float(sp["current"])
        new_p = round(cur * (1 + float(sp["delta"])), 2)
        local_sku = f"TEST-PRICE-{i}-{row['seller_sku']}"[:64]
        payload = {
            "avail": sp["avail"],
            "v": sp["v"],
            "days_left": sp["days_left"],
            "target_v": sp["target_v"],
            "target_days": sp["target_days"],
            "deviation": sp["deviation"],
            "current_price_mxn": cur,
            "floor_price_mxn": float(sp["floor"]),
            "new_price_mxn": new_p,
            "step_pct": sp["step_pct"],
            "sales_tag": sp["sales_tag"],
            "life_tag": sp["life_tag"],
            "product_id": row["product_id"],
            "sku_id": row["sku_id"],
            "seller_sku": row["seller_sku"],
            "scenario": sp["scenario"],
            "dry_run": True,
            "test_simulate": True,
        }
        title = (
            f"【调价·{sp['level']}】[{row['shop_id']}] {local_sku} "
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
        created.append(msg)
        print(
            f"id={msg.id} shop={msg.shop_id} sku={row['seller_sku']} "
            f"{cur}->{new_p} action={sp['action']}"
        )

    print(f"OK created {len(created)} pricing test messages")


if __name__ == "__main__":
    main()
