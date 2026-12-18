"""站内消息写入（供 oversell / portal 共用）。"""

from __future__ import annotations

import os
import re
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

if TYPE_CHECKING:
    from .actions import ActionPlan

# 仅这些级别进站内消息（避免清尾/软告警刷屏成几百条待确认）
PORTAL_LEVELS = frozenset(
    {
        "emergency",
        "strong",
        "escalate",
        "exception",
        "standard",
    }
)

# 可执行 command；纯预警 notify
_COMMAND_ACTIONS = frozenset(
    {
        "KEEP_TOP_N_ZERO_OTHERS",
        "WAIT_HUMAN",
        "STRUCTURE_SUGGEST",
    }
)

# 需要展示「保留 / 调零」链接清单的动作
_LISTING_PREVIEW_ACTIONS = frozenset(
    {
        "WAIT_HUMAN",
        "KEEP_TOP_N_ZERO_OTHERS",
    }
)


def _setup_django() -> None:
    import django

    django.setup()


def should_create_portal(plan: "ActionPlan") -> bool:
    """清尾/积压/软告警/预警只写 action_log，不进消息中心。"""
    return plan.level in PORTAL_LEVELS


def plan_to_msg_type(plan: "ActionPlan") -> str:
    if plan.action == "PUSH_ONLY":
        return "notify"
    if plan.action in _COMMAND_ACTIONS:
        return "command"
    return "notify"


def _live_sku_sales_metrics(local_sku: str) -> dict[str, Any]:
    """刷新消息时用当前真库存 + 近窗销量重算 V / 可卖天数（与指标引擎同一套缓冲）。"""
    from datetime import date, timedelta

    from django.db.models import Sum
    from oversell_app.models import OrderLine

    from .metrics import compute_sku_metrics, window_sums
    from .sku_alias import community_avail_sum, community_members

    sku = str(local_sku or "").strip()
    if not sku:
        return {"v": 0.0, "days_left": None, "sold_3d": 0.0, "sold_7d": 0.0, "sold_14d": 0.0, "avail": 0}
    members = community_members(sku) or [sku]
    today = date.today()
    start = (today - timedelta(days=14)).isoformat()
    excluded = set(cfg.CANCELLED_STATUSES) | set(cfg.UNPAID_STATUSES)
    rows = (
        OrderLine.objects.filter(local_sku__in=members, create_date__gte=start)
        .exclude(status__in=list(excluded))
        .values("create_date")
        .annotate(qty=Sum("qty"))
    )
    daily: dict[str, float] = {}
    for r in rows:
        d = str(r.get("create_date") or "")[:10]
        if d:
            daily[d] = daily.get(d, 0.0) + float(r.get("qty") or 0)
    s3, s7, s14 = window_sums(daily, today)
    raw_avail = int(community_avail_sum(sku))
    m = compute_sku_metrics(
        sku,
        avail=raw_avail,
        sold_3d=s3,
        sold_7d=s7,
        sold_14d=s14,
        today=today,
        apply_safety_buffer=True,
    )
    return {
        "v": float(m.v),
        "days_left": None if m.days_left is None else round(float(m.days_left), 1),
        "sold_3d": float(m.sold_3d),
        "sold_7d": float(m.sold_7d),
        "sold_14d": float(m.sold_14d),
        "avail": int(m.avail),
        "raw_avail": raw_avail,
    }


def _rewrite_oversell_copy(
    text: str,
    *,
    avail: int,
    days_left: float | None,
) -> str:
    """把标题/正文里的可卖天数、真库存改成当前值（建消息时写死的数字会过期）。"""
    s = str(text or "")
    if not s:
        return s
    days_txt = f"{float(days_left):.1f}" if days_left is not None else "∞"
    avail_i = int(avail or 0)

    def _days_repl(m: re.Match[str]) -> str:
        tail = m.group(1) or " 天"
        return f"可卖 {days_txt}{tail}"

    s2, n = re.subn(r"可卖\s*[\d.]+(\s*天)?", _days_repl, s, count=1)
    if n == 0:
        s2, n = re.subn(
            r"可卖天数\s*[=＝]?\s*[\d.∞]+",
            f"可卖天数={days_txt}",
            s,
            count=1,
        )
        if n == 0:
            s2 = s
    s2 = re.sub(r"真库存\s*\d+", f"真库存 {avail_i}", s2)
    if avail_i <= 0 and "真库存已空" not in s2:
        s2, n = re.subn(
            r"(可卖\s*[\d.]+(?:\s*天)?|可卖天数\s*[=＝]?\s*[\d.∞]+)",
            r"\1（真库存已空）",
            s2,
            count=1,
        )
        if n == 0:
            s2 = s2.rstrip() + "（已刷新：真库存已空，可卖 0 天）"
    return s2


def _apply_refreshed_copy(msg, payload: dict[str, Any]) -> list[str]:
    """同步更新消息标题/正文中的可卖天数，返回需 save 的字段。"""
    avail = int(payload.get("avail") or 0)
    dl = payload.get("days_left")
    try:
        days = None if dl is None else float(dl)
    except (TypeError, ValueError):
        days = None
    fields: list[str] = []
    new_body = _rewrite_oversell_copy(str(msg.body or ""), avail=avail, days_left=days)
    if new_body != str(msg.body or ""):
        msg.body = new_body
        fields.append("body")
    new_title = _rewrite_oversell_copy(str(msg.title or ""), avail=avail, days_left=days)
    if new_title != str(msg.title or ""):
        msg.title = new_title[:256]
        fields.append("title")
    return fields


def build_listing_preview(
    shop_id: str,
    local_sku: str,
    keep_top_n: int | None,
    *,
    avail: int | None = None,
) -> dict[str, Any]:
    """跨全店 TopN：按 3/7 日销预览保留/调零及分配数量。"""
    keep_n = max(0, int(keep_top_n or 0))
    try:
        from .inventory_zero import plan_allocate_listings
        from oversell_app.models import StockSnapshot

        live = _live_sku_sales_metrics(local_sku)
        avail_i = avail
        if avail_i is None:
            avail_i = live.get("avail")
            if avail_i is None:
                snap = StockSnapshot.objects.filter(local_sku=local_sku).first()
                avail_i = int(snap.avail or 0) if snap else 0
        plan = plan_allocate_listings(
            local_sku,
            keep_n,
            int(avail_i or 0),
            shop_id=None,
            v=live.get("v"),
        )
        return {
            "kept": plan["kept"],
            "to_zero": plan["to_zero"],
            "listing_count": plan["listing_count"],
            "catalog_zero_count": int(plan.get("catalog_zero_count") or 0),
            "rejected_cross_community_count": int(
                plan.get("rejected_cross_community_count") or 0
            ),
            "keep_top_n": keep_n,
            "avail": plan["avail"],
            "reserve": int(plan.get("reserve") or 0),
            "allocatable": int(plan.get("allocatable") or 0),
            "all_zero": bool(plan.get("all_zero")),
            "v": plan.get("v", live.get("v")),
            "days_left": live.get("days_left"),
            "sold_3d": live.get("sold_3d"),
            "sold_7d": live.get("sold_7d"),
            "allocate_mode": plan["allocate_mode"],
            # 兼容旧字段
            "zeroed": plan["to_zero"],
        }
    except Exception as exc:
        return {
            "kept": [],
            "to_zero": [],
            "listing_count": 0,
            "keep_top_n": keep_n,
            "listing_preview_error": str(exc),
        }


def _needs_listing_preview(action_code: str | None, keep_top_n: Any) -> bool:
    if action_code not in _LISTING_PREVIEW_ACTIONS:
        return False
    try:
        return int(keep_top_n or 0) > 0
    except (TypeError, ValueError):
        return False


def _payload_has_listing(payload: dict[str, Any] | None) -> bool:
    if not payload:
        return False
    er = payload.get("exec_result")
    if isinstance(er, dict) and (er.get("kept") or er.get("zeroed") or er.get("to_zero")):
        return True
    return bool(payload.get("kept") or payload.get("to_zero") or payload.get("zeroed"))


def _listing_rows_from_payload(payload: dict[str, Any] | None) -> list:
    if not payload:
        return []
    for key in ("kept", "to_zero", "zeroed"):
        rows = payload.get(key)
        if isinstance(rows, list) and rows:
            return rows
    er = payload.get("exec_result")
    if isinstance(er, dict):
        for key in ("kept", "to_zero", "zeroed"):
            rows = er.get(key)
            if isinstance(rows, list) and rows:
                return rows
    return []


def _listing_preview_stale(payload: dict[str, Any] | None) -> bool:
    """旧清单缺 shop_id / 3/7日销 v / target_qty / 未出单目录，需重算。"""
    rows = _listing_rows_from_payload(payload)
    if not rows:
        return True
    sample = rows[0]
    if not isinstance(sample, dict):
        return True
    if "catalog_zero_count" not in (payload or {}):
        return True
    return (
        "shop_id" not in sample
        or "v" not in sample
        or "target_qty" not in sample
        or "share_pct" not in sample
    )


def _zero_target_rows(payload: dict[str, Any] | None) -> list:
    """待调零链接列表（to_zero / zeroed）。"""
    if not payload:
        return []
    er = payload.get("exec_result")
    if isinstance(er, dict):
        for key in ("to_zero", "zeroed"):
            rows = er.get(key)
            if isinstance(rows, list) and rows:
                return rows
    for key in ("to_zero", "zeroed"):
        rows = payload.get(key)
        if isinstance(rows, list) and rows:
            return rows
    return []


def _is_noop_zero_command(
    *,
    msg_type: str,
    action_code: str | None,
    payload: dict[str, Any] | None,
) -> bool:
    """
    执行类调零确认：
    - 有「将调零」链接 → 非 noop
    - 无调零但需按日销分配真库存到保留链接 → 非 noop
    - 仅当完全无可操作链接时 noop
    """
    if msg_type != "command":
        return False
    if action_code not in _LISTING_PREVIEW_ACTIONS:
        return False
    if not payload:
        return False
    if _zero_target_rows(payload):
        return False
    # 已有清单且保留链接带分配目标 → 仍需执行
    kept = payload.get("kept")
    if isinstance(kept, list) and any(
        isinstance(x, dict) and x.get("target_qty") is not None for x in kept
    ):
        return False
    if _payload_has_listing(payload):
        # 有清单、无 to_zero、无 target_qty → 旧逻辑 noop
        try:
            listing_count = int(payload.get("listing_count") or 0)
            keep_n = int(payload.get("keep_top_n") or 0)
            if listing_count > 0 and keep_n > 0 and listing_count <= keep_n:
                # 全保留但仍可能要分配；有 avail>0 则不 noop
                if float(payload.get("avail") or 0) > 0:
                    return False
                return True
        except (TypeError, ValueError):
            pass
        return len(_zero_target_rows(payload)) == 0
    try:
        keep_n = int(payload.get("keep_top_n") or 0)
        listing_count = payload.get("listing_count")
        if listing_count is not None and keep_n > 0 and int(listing_count) <= keep_n:
            if float(payload.get("avail") or 0) > 0:
                return False
            return True
    except (TypeError, ValueError):
        pass
    return False


def _dismiss_if_noop(msg) -> bool:
    """无可调零目标则自动忽略，返回是否已忽略。"""
    from django.utils import timezone

    payload = msg.payload if isinstance(msg.payload, dict) else {}
    if not _is_noop_zero_command(
        msg_type=msg.msg_type or "",
        action_code=msg.action_code,
        payload=payload,
    ):
        return False
    msg.status = msg.ST_DISMISSED
    msg.updated_at = timezone.now()
    msg.save(update_fields=["status", "updated_at"])
    return True


def create_portal_message(
    plan: "ActionPlan",
    *,
    shop_id: str | None = None,
    msg_type: str | None = None,
    status: str | None = None,
    title: str | None = None,
    body: str | None = None,
    payload_extra: dict[str, Any] | None = None,
    action_log_id: int | None = None,
    force: bool = False,
) -> Any:
    _setup_django()
    from django.utils import timezone
    from oversell_app.models import PortalMessage

    if not force and not should_create_portal(plan):
        return None

    sid = shop_id or cfg.DEFAULT_SHOP_ID
    mtype = msg_type or plan_to_msg_type(plan)

    if not force:
        from .alert_guard import (
            plan_passes_alert_gates,
            portal_repeat_blocked_by_recent_terminal,
        )

        ok, gate_reason = plan_passes_alert_gates(plan, shop_id=str(sid), msg_type=mtype)
        if not ok:
            return None
        if portal_repeat_blocked_by_recent_terminal(str(sid), plan):
            return None

    if status is None:
        if mtype == PortalMessage.MSG_COMMAND:
            status = PortalMessage.ST_PENDING
        else:
            status = PortalMessage.ST_UNREAD

    # 去重：同店同 SKU 同动作仍有 pending/unread 则不重复建；缺清单则补全后返回
    open_statuses = (
        PortalMessage.ST_PENDING,
        PortalMessage.ST_UNREAD,
    )
    exists = (
        PortalMessage.objects.filter(
            shop_id=sid,
            local_sku=plan.local_sku,
            level=str(plan.level or ""),
            action_code=plan.action,
            status__in=open_statuses,
        )
        .order_by("-id")
        .first()
    )
    if exists is not None and not force:
        payload = dict(exists.payload or {})
        # 同步最新决策数字
        payload["avail"] = plan.avail
        payload["v"] = plan.v
        payload["days_left"] = plan.days_left
        payload["keep_top_n"] = plan.keep_top_n
        payload["auto_execute"] = plan.auto_execute
        payload["sales_tag"] = plan.sales_tag
        payload["life_tag"] = plan.life_tag
        if payload_extra:
            payload.update(payload_extra)
        if _needs_listing_preview(plan.action, plan.keep_top_n):
            # 去重命中时也强制刷新清单，避免旧格式一直悬挂
            payload.update(
                build_listing_preview(
                    sid, plan.local_sku, plan.keep_top_n, avail=plan.avail
                )
            )
        exists.payload = payload
        exists.updated_at = timezone.now()
        exists.save(update_fields=["payload", "updated_at"])
        # 已有待办但实际无可调零 → 自动忽略，避免占「待执行」
        if _dismiss_if_noop(exists):
            return None
        return exists

    payload: dict[str, Any] = {
        "avail": plan.avail,
        "v": plan.v,
        "days_left": plan.days_left,
        "keep_top_n": plan.keep_top_n,
        "auto_execute": plan.auto_execute,
        "sales_tag": plan.sales_tag,
        "life_tag": plan.life_tag,
    }
    if payload_extra:
        payload.update(payload_extra)
    # 需要清单时始终用最新跨店分配预览覆盖（避免旧进程/旧字段残留）
    if _needs_listing_preview(plan.action, plan.keep_top_n):
        payload.update(
            build_listing_preview(
                sid, plan.local_sku, plan.keep_top_n, avail=plan.avail
            )
        )

    # 无可调零链接：不发执行确认（无操作意义）
    if _is_noop_zero_command(
        msg_type=mtype,
        action_code=plan.action,
        payload=payload,
    ):
        return None

    title_text = title or f"【{plan.level}】{plan.local_sku}"
    body_text = body or plan.message

    msg = PortalMessage.objects.create(
        shop_id=sid,
        msg_type=mtype,
        category="oversell",
        level=plan.level,
        title=title_text[:256],
        body=body_text,
        local_sku=plan.local_sku,
        action_code=plan.action,
        payload=payload,
        status=status,
        action_log_id=action_log_id,
        created_at=timezone.now(),
        updated_at=timezone.now(),
    )
    try:
        from .feishu_notify import notify_oversell_portal_message

        notify_oversell_portal_message(
            shop_id=sid,
            local_sku=plan.local_sku,
            title=title_text,
            body=body_text,
            msg_type=mtype,
            message_id=int(msg.id),
            level=str(plan.level or ""),
            payload=payload,
        )
    except Exception as exc:
        import traceback

        print(f"[oversell] 站内消息飞书抄送失败: {exc}")
        traceback.print_exc()
    return msg


def message_age_hours(msg) -> float:
    from django.utils import timezone

    created = getattr(msg, "created_at", None)
    if created is None:
        return 0.0
    return max(0.0, (timezone.now() - created).total_seconds() / 3600.0)


def message_is_stale_for_execute(msg) -> bool:
    try:
        stale_h = float(getattr(cfg, "MESSAGE_EXECUTE_STALE_HOURS", 24) or 24)
    except (TypeError, ValueError):
        stale_h = 24.0
    return message_age_hours(msg) > stale_h


def message_auto_adjust_blocked(msg) -> bool:
    """自动调库存失败后标记，避免每轮巡检重复入队。"""
    p = dict(getattr(msg, "payload", None) or {})
    return bool(p.get("auto_adjust_blocked"))


def set_message_auto_adjust_blocked(msg, *, reason: str = "") -> None:
    from django.utils import timezone

    p = dict(getattr(msg, "payload", None) or {})
    p["auto_adjust_blocked"] = True
    p["auto_adjust_block_reason"] = str(reason or "")[:500]
    p["auto_adjust_blocked_at"] = timezone.now().isoformat()
    msg.payload = p
    msg.updated_at = timezone.now()
    msg.save(update_fields=["payload", "updated_at"])


def message_fresh_for_auto_execute(msg) -> tuple[bool, str]:
    """
    自动调库存门禁：仅「正常」消息（创建未满 MESSAGE_EXECUTE_FRESH_HOURS）。
    即将过期 / 已过期消息不自动执行（与消息页 fresh / soon / expired 一致）。
    """
    try:
        fresh_h = float(
            getattr(cfg, "MESSAGE_EXECUTE_FRESH_HOURS", None)
            or getattr(cfg, "MESSAGE_EXECUTE_STALE_HOURS", 24)
            or 24
        )
    except (TypeError, ValueError):
        fresh_h = 24.0
    age = message_age_hours(msg)
    if age >= fresh_h:
        try:
            expire_h = float(getattr(cfg, "MESSAGE_UI_EXPIRE_HOURS", 48) or 48)
        except (TypeError, ValueError):
            expire_h = 48.0
        if age >= expire_h:
            return False, "expired_for_auto"
        return False, "soon_for_auto"
    return True, ""


def refresh_message_plan_before_execute(msg) -> dict[str, Any]:
    """
    执行前刷新方案：始终用当前真库存；过期消息强制重算链接清单。
    返回 meta（是否过期、年龄等）。
    """
    _setup_django()
    from django.utils import timezone

    if (msg.category or "oversell") != "oversell":
        return {"refreshed": False}
    if msg.action_code not in _LISTING_PREVIEW_ACTIONS:
        return {"refreshed": False}

    payload = dict(msg.payload or {})
    keep_n = payload.get("keep_top_n")
    if not _needs_listing_preview(msg.action_code, keep_n):
        return {"refreshed": False}

    age_h = round(message_age_hours(msg), 1)
    stale = message_is_stale_for_execute(msg)
    preview = build_listing_preview(
        str(msg.shop_id or cfg.DEFAULT_SHOP_ID),
        str(msg.local_sku or ""),
        keep_n,
        avail=None,
    )
    payload.update(preview)
    payload["plan_refreshed_at"] = timezone.now().isoformat()
    payload["message_age_hours"] = age_h
    payload["stale_message"] = bool(stale)
    if stale:
        payload.pop("avail_snapshot_at_create", None)
    msg.payload = payload
    msg.updated_at = timezone.now()
    extra_fields = _apply_refreshed_copy(msg, payload)
    msg.save(update_fields=["payload", "updated_at", *extra_fields])
    return {
        "refreshed": True,
        "stale_message": stale,
        "message_age_hours": age_h,
        "avail_now": preview.get("avail"),
        "rejected_cross_community_count": int(
            preview.get("rejected_cross_community_count") or 0
        ),
    }


def refresh_one_message_listing(msg) -> bool:
    """若消息清单为旧格式则就地重算，返回是否已更新。"""
    _setup_django()
    from django.utils import timezone

    if (msg.category or "oversell") != "oversell":
        return False
    if msg.action_code not in _LISTING_PREVIEW_ACTIONS:
        return False
    if msg.status not in (
        msg.ST_PENDING,
        msg.ST_UNREAD,
        msg.ST_FAILED,
    ):
        return False
    payload = dict(msg.payload or {})
    keep_n = payload.get("keep_top_n")
    if not _needs_listing_preview(msg.action_code, keep_n):
        return False
    if _payload_has_listing(payload) and not _listing_preview_stale(payload):
        if not message_is_stale_for_execute(msg):
            return False
    payload.update(
        build_listing_preview(
            str(msg.shop_id or cfg.DEFAULT_SHOP_ID),
            str(msg.local_sku or ""),
            keep_n,
            avail=None,
        )
    )
    msg.payload = payload
    msg.updated_at = timezone.now()
    extra_fields = _apply_refreshed_copy(msg, payload)
    msg.save(update_fields=["payload", "updated_at", *extra_fields])
    return True


def refresh_pending_listing_previews(*, limit: int = 500) -> int:
    """回填待执行/未读调零类消息的链接清单；无可调零目标则自动忽略。"""
    _setup_django()
    from django.utils import timezone
    from oversell_app.models import PortalMessage

    qs = PortalMessage.objects.filter(
        category="oversell",
        action_code__in=list(_LISTING_PREVIEW_ACTIONS),
        status__in=(PortalMessage.ST_PENDING, PortalMessage.ST_UNREAD),
    ).order_by("-id")[:limit]
    updated = 0
    for msg in qs:
        payload = dict(msg.payload or {})
        needs = (
            (not _payload_has_listing(payload))
            or _listing_preview_stale(payload)
            or message_is_stale_for_execute(msg)
        )
        if needs:
            keep_n = payload.get("keep_top_n")
            if not _needs_listing_preview(msg.action_code, keep_n):
                continue
            payload.update(
                build_listing_preview(
                    str(msg.shop_id or cfg.DEFAULT_SHOP_ID),
                    str(msg.local_sku or ""),
                    keep_n,
                    avail=None,
                )
            )
            msg.payload = payload
            msg.updated_at = timezone.now()
            msg.save(update_fields=["payload", "updated_at"])
            updated += 1
        if _dismiss_if_noop(msg):
            updated += 1
    return updated


def dismiss_noop_zero_pending(*, limit: int = 500) -> int:
    """清理历史上「无需调零却仍待执行」的空操作消息。"""
    _setup_django()
    from oversell_app.models import PortalMessage

    qs = PortalMessage.objects.filter(
        category="oversell",
        msg_type=PortalMessage.MSG_COMMAND,
        action_code__in=list(_LISTING_PREVIEW_ACTIONS),
        status__in=(PortalMessage.ST_PENDING, PortalMessage.ST_UNREAD),
    ).order_by("-id")[:limit]
    n = 0
    for msg in qs:
        if _dismiss_if_noop(msg):
            n += 1
    return n


def dismiss_spam_clearance_messages() -> int:
    """清理历史误推的清尾待确认消息。"""
    _setup_django()
    from django.utils import timezone
    from oversell_app.models import PortalMessage

    qs = PortalMessage.objects.filter(
        category="oversell",
        level="clearance",
        status__in=(PortalMessage.ST_PENDING, PortalMessage.ST_UNREAD),
    )
    n = qs.update(
        status=PortalMessage.ST_DISMISSED,
        updated_at=timezone.now(),
    )
    return n
