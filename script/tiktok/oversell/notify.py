"""告警推送：站内消息 + 打印；配置 WEBHOOK_URL 则 POST。"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import requests

from . import config as cfg
from .messages import create_portal_message, plan_to_msg_type, should_create_portal

if TYPE_CHECKING:
    from .actions import ActionPlan


def format_alert(plan: "ActionPlan") -> str:
    days = "∞" if plan.days_left is None else f"{plan.days_left:.1f}"
    mode = "DRY_RUN" if cfg.DRY_RUN else "LIVE"
    return (
        f"【防超卖-{plan.level}/{plan.sales_tag}】[{mode}]\n"
        f"本地SKU: {plan.local_sku}\n"
        f"生命周期: {plan.life_tag}\n"
        f"avail: {plan.avail}  V: {plan.v}  可卖天数: {days}\n"
        f"动作: {plan.action}  keep_top={plan.keep_top_n}  auto={plan.auto_execute}\n"
        f"{plan.message}"
    )


def send_alert(
    plan: "ActionPlan",
    *,
    shop_id: str | None = None,
    skip_portal: bool = False,
    msg_type: str | None = None,
    status: str | None = None,
    title: str | None = None,
    body: str | None = None,
    payload_extra: dict[str, Any] | None = None,
) -> None:
    text = format_alert(plan)
    # 清尾积压默认只写库，避免刷屏；超卖相关级别打印
    if plan.level not in {"clearance", "stockpile", "soft", "warn"}:
        print(text)

    # 清尾/软告警等不进消息中心
    if not skip_portal and should_create_portal(plan):
        try:
            create_portal_message(
                plan,
                shop_id=shop_id or cfg.DEFAULT_SHOP_ID,
                msg_type=msg_type or plan_to_msg_type(plan),
                status=status,
                title=title,
                body=body,
                payload_extra=payload_extra,
            )
        except Exception as exc:
            print(f"[oversell] 站内消息写入失败: {exc}")

    if not cfg.WEBHOOK_URL:
        return
    if plan.level in {"clearance", "stockpile", "soft", "warn"}:
        return
    try:
        payload: dict[str, Any] = {
            "msgtype": "text",
            "text": {"content": text},
        }
        requests.post(cfg.WEBHOOK_URL, json=payload, timeout=10)
    except Exception as exc:
        print(f"[oversell] webhook 推送失败: {exc}")
