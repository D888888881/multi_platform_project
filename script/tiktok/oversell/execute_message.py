"""站内消息：确认执行 / 自动执行超卖调库存。"""

from __future__ import annotations

from typing import Any


def execute_oversell_message(
    msg: Any,
    *,
    dry_run: bool | None = None,
    auto: bool = False,
    progress_callback=None,
    log_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    执行超卖 command 消息（跨店 TopN 分配 + 调零）。
    更新消息状态与 payload；可选飞书通知。
    返回 exec_result（含 ok）。
    """
    from django.utils import timezone

    from . import config as cfg
    from .feishu_notify import notify_inventory_result
    from .inventory_zero import execute_allocate_and_zero, inventory_adjust_terminal_ok
    from .messages import refresh_message_plan_before_execute
    from .rule_settings import ensure_runtime_config

    ensure_runtime_config()
    if dry_run is None:
        dry_run = bool(cfg.DRY_RUN)

    if msg is None:
        return {"ok": False, "error": "message not found"}
    if getattr(msg, "msg_type", "") != "command":
        return {"ok": False, "error": "only command messages can be executed"}
    if getattr(msg, "category", "oversell") == "pricing":
        return {"ok": False, "error": "pricing message not supported here"}
    status = str(getattr(msg, "status", "") or "")
    if status in {"executed", "dismissed"}:
        return {"ok": False, "error": f"message already {status}"}

    if auto:
        from .messages import message_fresh_for_auto_execute

        fresh_ok, fresh_reason = message_fresh_for_auto_execute(msg)
        if not fresh_ok:
            return {
                "ok": False,
                "error": f"auto_execute_blocked:{fresh_reason}",
                "skipped_auto": True,
            }

    def _emit(ev: dict) -> None:
        if progress_callback:
            try:
                progress_callback(ev)
            except Exception:
                pass

    plan_meta: dict[str, Any] = {}
    try:
        _emit({"phase": "plan", "done": 0, "total": 1, "message": "刷新链接清单…"})
        plan_meta = refresh_message_plan_before_execute(msg)
        msg.refresh_from_db()
    except Exception:
        pass

    payload = dict(msg.payload or {})
    keep_top_n = 1
    if payload.get("keep_top_n") is not None:
        try:
            keep_top_n = max(0, int(payload["keep_top_n"]))
        except (TypeError, ValueError):
            keep_top_n = 1

    # 执行时始终按当前真库存重算，不用消息创建时的 avail 快照
    adj_meta = dict(log_meta or {})
    adj_meta.setdefault("message_id", int(getattr(msg, "id", 0) or 0) or None)
    adj_meta.setdefault("trigger", "oversell_loop" if auto else "portal")
    adj_meta.setdefault(
        "action_code",
        str(getattr(msg, "action_code", "") or "allocate")[:32],
    )
    try:
        result = execute_allocate_and_zero(
            msg.local_sku,
            keep_top_n,
            avail=None,
            dry_run=bool(dry_run),
            shop_id=None,
            progress_callback=progress_callback,
            log_meta=adj_meta,
        )
    except Exception as e:
        result = {"ok": False, "error": str(e), "dry_run": bool(dry_run)}

    result = dict(result or {})
    result["action_code"] = str(getattr(msg, "action_code", "") or "")
    result["auto_executed"] = bool(auto)
    result["dry_run"] = bool(dry_run)
    if plan_meta.get("refreshed"):
        result["plan_refreshed_at_execute"] = True
        result["message_age_hours"] = plan_meta.get("message_age_hours")
        result["stale_message"] = bool(plan_meta.get("stale_message"))
        if plan_meta.get("stale_message"):
            result["stale_warning"] = (
                f"消息已悬挂 {plan_meta.get('message_age_hours')} 小时，"
                f"已按当前真库存 avail={plan_meta.get('avail_now')} 重算方案"
            )

    payload = {
        **payload,
        "exec_result": result,
        "auto_executed": bool(auto),
    }
    msg.payload = payload
    msg.updated_at = timezone.now()
    terminal_ok = inventory_adjust_terminal_ok(result)
    if terminal_ok:
        payload.pop("auto_adjust_blocked", None)
        payload.pop("auto_adjust_block_reason", None)
        payload.pop("auto_adjust_blocked_at", None)
        msg.status = msg.ST_EXECUTED
        msg.executed_at = timezone.now()
        msg.payload = payload
        msg.save(update_fields=["status", "payload", "updated_at", "executed_at"])
    else:
        msg.status = msg.ST_FAILED
        msg.save(update_fields=["status", "payload", "updated_at"])
        if auto:
            from .messages import set_message_auto_adjust_blocked

            set_message_auto_adjust_blocked(
                msg,
                reason=str(result.get("error") or "auto_execute_failed"),
            )

    # 飞书：自动执行时推送；人工确认也可推（有配置就发）
    kept_n = len(result.get("kept") or [])
    zero_n = len(result.get("zeroed") or result.get("to_zero") or [])
    if result.get("ok"):
        detail = f"汇总: 保留链接 {kept_n} · 调零 {zero_n}"
    elif result.get("partial_success"):
        detail = (
            f"部分成功: API 成功 {int(result.get('success_api_count') or 0)} 条 · "
            f"失败 {int(result.get('failed_api_count') or 0)} 条 · "
            f"保留 {kept_n} · 调零 {zero_n} · "
            f"{result.get('error') or '见失败原因'}"
        )
    else:
        detail = f"错误: {result.get('error') or '未知'}"
    try:
        feishu = notify_inventory_result(
            local_sku=str(msg.local_sku or ""),
            title=str(msg.title or ""),
            body=str(msg.body or "")[:500],
            dry_run=bool(dry_run),
            ok=bool(result.get("ok")),
            detail=detail,
            payload=payload,
            result=result,
            message_id=int(getattr(msg, "id", 0) or 0) or None,
            auto=bool(auto),
        )
        payload["feishu_notify"] = feishu
        msg.payload = payload
        msg.save(update_fields=["payload"])
    except Exception:
        pass

    return result
