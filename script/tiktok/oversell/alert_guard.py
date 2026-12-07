"""防超卖告警门禁：仅真实 SKU、有可执行方案、避免重复推送。"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any

from . import config as cfg

if TYPE_CHECKING:
    from .actions import ActionPlan


def is_tracked_oversell_sku(local_sku: str) -> bool:
    """
    参与防超卖告警的本地 SKU：在产品信息/产品管理白名单内，且非 phantom。
    与指标重算 phantom 过滤一致。
    """
    sku = str(local_sku or "").strip()
    if not sku:
        return False
    try:
        from .phantom_sku import is_phantom_local_sku
        from profit.cost_catalog import is_known_local_sku

        if is_phantom_local_sku(sku):
            return False
        return bool(is_known_local_sku(sku))
    except Exception:
        return False


def drop_stale_metrics_for_unknown_sku(canon: str) -> int:
    """未知 SKU 不再保留 SkuMetrics，避免 evaluate_actions 反复扫到。"""
    sku = str(canon or "").strip()
    if not sku or is_tracked_oversell_sku(sku):
        return 0
    try:
        from oversell.sku_alias import community_members
        from oversell_app.models import SkuMetrics

        members = list(community_members(sku) or [sku])
        if not members:
            return 0
        deleted, _ = SkuMetrics.objects.filter(local_sku__in=members).delete()
        return int(deleted or 0)
    except Exception:
        return 0


def portal_repeat_blocked_by_recent_terminal(
    shop_id: str,
    plan: "ActionPlan",
) -> bool:
    """
    同店 + SKU + 级别 + 动作在抑制窗内已有「已结束」待办 → 不再新建/飞书。
    避免忽略或 noop 关闭后每隔数小时重复误推。
    """
    try:
        hours = float(getattr(cfg, "PORTAL_ALERT_REPEAT_SUPPRESS_HOURS", 24) or 24)
    except (TypeError, ValueError):
        hours = 24.0
    hours = max(1.0, hours)

    sid = str(shop_id or cfg.DEFAULT_SHOP_ID or "").strip()
    sku = str(plan.local_sku or "").strip()
    if not sid or not sku:
        return False

    _setup_django()
    from django.utils import timezone
    from oversell_app.models import PortalMessage

    since = timezone.now() - timedelta(hours=hours)
    terminal = (
        PortalMessage.ST_EXECUTED,
        PortalMessage.ST_DISMISSED,
        PortalMessage.ST_FAILED,
    )
    return PortalMessage.objects.filter(
        category="oversell",
        shop_id=sid,
        local_sku=sku,
        level=str(plan.level or ""),
        action_code=str(plan.action or ""),
        status__in=terminal,
        created_at__gte=since,
    ).exists()


def plan_passes_alert_gates(
    plan: "ActionPlan",
    *,
    shop_id: str,
    msg_type: str,
) -> tuple[bool, str]:
    """
    建门户消息 / 飞书前校验：SKU 合法且方案有实际操作意义。
    """
    if not is_tracked_oversell_sku(plan.local_sku):
        return False, "unknown_sku"

    from .messages import (
        _is_noop_zero_command,
        _needs_listing_preview,
        build_listing_preview,
        plan_to_msg_type,
    )

    mtype = msg_type or plan_to_msg_type(plan)
    sid = str(shop_id or cfg.DEFAULT_SHOP_ID or "").strip()

    payload: dict[str, Any] = {
        "avail": plan.avail,
        "v": plan.v,
        "days_left": plan.days_left,
        "keep_top_n": plan.keep_top_n,
        "auto_execute": plan.auto_execute,
        "sales_tag": plan.sales_tag,
        "life_tag": plan.life_tag,
    }
    if _needs_listing_preview(plan.action, plan.keep_top_n):
        payload.update(
            build_listing_preview(
                sid, plan.local_sku, plan.keep_top_n, avail=plan.avail
            )
        )
        listing_count = int(payload.get("listing_count") or 0)
        if listing_count <= 0:
            return False, "no_listing_links"
        if _is_noop_zero_command(
            msg_type=mtype,
            action_code=plan.action,
            payload=payload,
        ):
            return False, "noop_plan"

    return True, ""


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
