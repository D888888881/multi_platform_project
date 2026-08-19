"""评估全店 SKU 调价计划并推送消息。"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

_ORDER_DIR = Path(__file__).resolve().parent.parent
_PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(_ORDER_DIR) not in sys.path:
    sys.path.insert(0, str(_ORDER_DIR))
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "multi_platform_project.settings")

from oversell.db import cooldown_ok, init_db, insert_action_log, list_sku_metrics

from . import config as cfg
from .floor_price import calc_floor_price_mxn, load_cost_tables
from .listing_price import get_anchor_listing
from .messages import create_pricing_message
from .planner import PricePlan, plan_for_sku


def _setup_django() -> None:
    import django

    django.setup()


def _list_enabled_shop_ids() -> list[str]:
    _setup_django()
    from oversell_app.models import Shop

    ids = list(
        Shop.objects.filter(platform="tiktok", enabled=True)
        .order_by("shop_id")
        .values_list("shop_id", flat=True)
    )
    if ids:
        return [str(x) for x in ids]
    from oversell import config as oversell_cfg

    return [oversell_cfg.DEFAULT_SHOP_ID]


def _shops_for_sku(local_sku: str, enabled: list[str]) -> list[str]:
    _setup_django()
    from oversell_app.models import OrderLine

    touched = list(
        OrderLine.objects.filter(local_sku=local_sku, shop_id__in=enabled)
        .values_list("shop_id", flat=True)
        .distinct()
    )
    return [str(x) for x in touched] if touched else list(enabled)


def evaluate_pricing(*, verbose: bool = True) -> list[PricePlan]:
    """
    读取 SkuMetrics → 按店生成调价建议 → 写 action_log + Portal 待确认消息。
    不自动改价；用户消息中心确认后由 executor 执行。
    """
    init_db()
    metrics = list_sku_metrics()
    if not metrics:
        if verbose:
            print("[pricing] 无 SkuMetrics，请先跑 oversell metrics")
        return []

    purchase, headway, weights, storage = load_cost_tables()
    enabled_shops = _list_enabled_shop_ids()
    plans: list[PricePlan] = []
    skipped_no_listing = 0
    skipped_no_floor = 0
    skipped_cooldown = 0

    floor_cache: dict[str, float | None] = {}

    for row in metrics:
        sku = str(row.get("local_sku") or "").strip()
        if not sku or int(row.get("avail") or 0) <= 0:
            continue

        if sku not in floor_cache:
            floor_cache[sku] = calc_floor_price_mxn(
                sku,
                purchase_price=purchase,
                headway_price=headway,
                sku_weight_map=weights,
                storage_coeff=storage,
            )
        floor = floor_cache[sku]
        if floor is None:
            skipped_no_floor += 1
            continue

        target_shops = _shops_for_sku(sku, enabled_shops)
        for shop_id in target_shops:
            listing = get_anchor_listing(shop_id, sku)
            if not listing:
                skipped_no_listing += 1
                continue

            plan = plan_for_sku(
                shop_id,
                row,
                listing,
                floor_price_mxn=floor,
                purchase_price=purchase,
                headway_price=headway,
                sku_weight_map=weights,
                storage_coeff=storage,
            )
            if not plan:
                continue

            cool_key = f"pricing:{shop_id}:{sku}:{plan.action}"
            if not cooldown_ok(cool_key, cfg.PRICING_COOLDOWN_SECONDS):
                skipped_cooldown += 1
                continue

            plans.append(plan)
            insert_action_log(
                local_sku=plan.local_sku,
                sales_tag=plan.sales_tag,
                level=plan.level,
                action=plan.action,
                detail=json.dumps(
                    {
                        "shop_id": plan.shop_id,
                        "current_price_mxn": plan.current_price_mxn,
                        "new_price_mxn": plan.new_price_mxn,
                        "floor_price_mxn": plan.floor_price_mxn,
                        "deviation": plan.deviation,
                        "scenario": plan.scenario,
                        "message": plan.message,
                    },
                    ensure_ascii=False,
                ),
                dry_run=True,
            )
            create_pricing_message(plan)

    if verbose:
        by_action: dict[str, int] = {}
        for p in plans:
            by_action[p.action] = by_action.get(p.action, 0) + 1
        print(
            f"[pricing] 调价建议 {len(plans)} 条（待确认，不自动改价）"
            f" 分布={by_action}"
        )
        print(
            f"[pricing] 跳过：无链接价={skipped_no_listing} "
            f"无保本价={skipped_no_floor} 冷却={skipped_cooldown}"
        )
        for p in plans[:20]:
            print(
                f"  - [{p.shop_id}] {p.local_sku} {p.action} "
                f"MX${p.current_price_mxn:.2f}→{p.new_price_mxn:.2f} | {p.message}"
            )
        if len(plans) > 20:
            print(f"  ... 其余 {len(plans) - 20} 条已写入消息中心")

    return plans
