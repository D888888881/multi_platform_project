"""调价消息写入 PortalMessage（待确认执行）。"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, TYPE_CHECKING

_ORDER_DIR = Path(__file__).resolve().parent.parent
_PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(_ORDER_DIR) not in sys.path:
    sys.path.insert(0, str(_ORDER_DIR))
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "multi_platform_project.settings")

from . import config as cfg
from .promotions import find_promotions_for_sku, promotions_snapshot_for_message

if TYPE_CHECKING:
    from .planner import PricePlan


def _setup_django() -> None:
    import django

    django.setup()


def _attach_promotions(payload: dict[str, Any], plan: "PricePlan") -> None:
    """尽力附加进行中促销信息；失败不阻断发消息。"""
    try:
        from tiktok_open_api_client import TikTokOpenAPIClient

        client = TikTokOpenAPIClient.from_shop(plan.shop_id)
        client.ensure_ready()
        hits = find_promotions_for_sku(
            client,
            product_id=plan.product_id,
            sku_id=plan.sku_id,
        )
        snap = promotions_snapshot_for_message(hits)
        payload["promotions"] = snap
        if snap.get("warning"):
            payload["promo_warning"] = snap["warning"]
    except Exception as exc:
        payload["promotions"] = {
            "has_promotion": False,
            "error": str(exc),
            "items": [],
        }


def create_pricing_message(plan: "PricePlan") -> Any:
    """写入 command 消息，status=pending，等待用户确认改价。"""
    _setup_django()
    from django.utils import timezone
    from oversell_app.models import PortalMessage

    open_statuses = (
        PortalMessage.ST_PENDING,
        PortalMessage.ST_UNREAD,
    )
    exists = (
        PortalMessage.objects.filter(
            shop_id=plan.shop_id,
            local_sku=plan.local_sku,
            category="pricing",
            action_code=plan.action,
            status__in=open_statuses,
        )
        .order_by("-id")
        .first()
    )
    if exists is not None:
        return exists

    payload: dict[str, Any] = {
        "avail": plan.avail,
        "v": plan.v,
        "days_left": plan.days_left,
        "target_v": plan.target_v,
        "target_days": plan.target_days,
        "deviation": plan.deviation,
        "current_price_mxn": plan.current_price_mxn,
        "floor_price_mxn": plan.floor_price_mxn,
        "new_price_mxn": plan.new_price_mxn,
        "step_pct": plan.step_pct,
        "sales_tag": plan.sales_tag,
        "life_tag": plan.life_tag,
        "product_id": plan.product_id,
        "sku_id": plan.sku_id,
        "seller_sku": plan.seller_sku,
        "scenario": plan.scenario,
        "dry_run": bool(cfg.DRY_RUN),
    }
    _attach_promotions(payload, plan)

    promo = payload.get("promotions") or {}
    eff = promo.get("effective_promo_price_mxn")
    title = (
        f"【调价·{plan.level}】[{plan.shop_id}] {plan.local_sku} "
        f"MX${plan.current_price_mxn:.2f}→{plan.new_price_mxn:.2f}"
    )
    body = plan.message
    if eff is not None:
        body = (
            f"{plan.message}\n"
            f"⚠ 进行中促销有效价约 MX${float(eff):.2f}；"
            f"确认执行将同步调整活动价（策略 {cfg.PROMO_SYNC_MODE}）。"
        )
        title = (title + " ·含促销")[:256]

    msg = PortalMessage.objects.create(
        shop_id=plan.shop_id,
        msg_type=PortalMessage.MSG_COMMAND,
        category="pricing",
        level=plan.level,
        title=title[:256],
        body=body,
        local_sku=plan.local_sku,
        action_code=plan.action,
        payload=payload,
        status=PortalMessage.ST_PENDING,
        created_at=timezone.now(),
        updated_at=timezone.now(),
    )
    return msg
