"""防超卖动作引擎（AUTO_ADJUST + DRY_RUN 双开关；默认不自动、不实改）。

自动调库存：投递独立 Celery InventoryAdjustJob，不阻塞 run_once 轮询。
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from typing import Any

from . import config as cfg
from .db import cooldown_ok, init_db, insert_action_log, list_sku_metrics
from .messages import plan_to_msg_type
from .notify import send_alert


@dataclass
class ActionPlan:
    local_sku: str
    sales_tag: str
    life_tag: str
    avail: int
    v: float
    days_left: float | None
    level: str
    action: str
    keep_top_n: int | None
    auto_execute: bool
    message: str


def _cooldown_ok(key: str) -> bool:
    return cooldown_ok(key, cfg.ALERT_COOLDOWN_SECONDS)


def plan_for_row(row: dict[str, Any]) -> ActionPlan | None:
    tag = row["sales_tag"]
    life = row.get("life_tag") or ""
    avail = int(row.get("avail") or 0)
    v = float(row.get("v") or 0)
    d = row.get("days_left")
    d_f = float(d) if d is not None else None
    sku = row["local_sku"]
    is_clearance = bool(row.get("is_clearance"))

    # 真库存（决策 avail）已空：无可卖天数意义上的超卖风险，不再生成动作/消息
    # days_left=0 通常就是 avail=0（含安全缓冲扣完）；负库存同视作已空
    if avail <= 0:
        return None

    def _clearance_tip(*, days: float | None) -> ActionPlan:
        days_txt = f"{days:.1f}" if days is not None else "∞"
        return ActionPlan(
            local_sku=sku,
            sales_tag=tag,
            life_tag=life,
            avail=avail,
            v=v,
            days_left=days,
            level="clearance",
            action="CLEARANCE_PROMOTE",
            keep_top_n=None,
            auto_execute=False,
            message=(
                f"清尾状态：可卖天数={days_txt}，库存 {avail} 件；"
                "提示运营即将清尾，建议降价促销、增加曝光或考虑退仓，不建议关链接"
            ),
        )

    # V=0：无超卖风险；若已手动标清尾则仅软提示
    if v <= 1e-9:
        if is_clearance:
            return _clearance_tip(days=d_f)
        return None

    assert d_f is not None

    if tag == "畅销":
        if d_f <= cfg.HOT_EMERGENCY_DAYS:
            return ActionPlan(
                local_sku=sku,
                sales_tag=tag,
                life_tag=life,
                avail=avail,
                v=v,
                days_left=d_f,
                level="emergency",
                action="KEEP_TOP_N_ZERO_OTHERS",
                keep_top_n=cfg.HOT_KEEP_TOP_EMERGENCY,
                auto_execute=bool(getattr(cfg, "AUTO_ADJUST_INVENTORY", False)),
                message=(
                    f"畅销紧急：可卖 {d_f:.1f} 天≤{cfg.HOT_EMERGENCY_DAYS}，"
                    f"跨店保留 Top{cfg.HOT_KEEP_TOP_EMERGENCY}，"
                    f"按 3/7 日销比例分配真库存（先预留 "
                    f"max({int(getattr(cfg, 'ALLOCATE_RESERVE_UNITS', 3))}, "
                    f"ceil(V×{float(getattr(cfg, 'ALLOCATE_RESERVE_DAYS', 0.3))})))，"
                    f"决策库存 {avail}；预留耗尽则全调零"
                ),
            )
        if d_f <= cfg.HOT_STRONG_DAYS:
            return ActionPlan(
                local_sku=sku,
                sales_tag=tag,
                life_tag=life,
                avail=avail,
                v=v,
                days_left=d_f,
                level="strong",
                action="KEEP_TOP_N_ZERO_OTHERS",
                keep_top_n=cfg.HOT_KEEP_TOP_STRONG,
                auto_execute=bool(getattr(cfg, "AUTO_ADJUST_INVENTORY", False)),
                message=(
                    f"畅销强告警：可卖 {d_f:.1f} 天≤{cfg.HOT_STRONG_DAYS}，"
                    f"跨店保留 Top{cfg.HOT_KEEP_TOP_STRONG}，"
                    f"按 3/7 日销比例分配真库存（先预留 "
                    f"max({int(getattr(cfg, 'ALLOCATE_RESERVE_UNITS', 3))}, "
                    f"ceil(V×{float(getattr(cfg, 'ALLOCATE_RESERVE_DAYS', 0.3))})))，"
                    f"决策库存 {avail}；预留耗尽则全调零"
                ),
            )
        if d_f <= cfg.HOT_WARN_DAYS:
            return ActionPlan(
                local_sku=sku,
                sales_tag=tag,
                life_tag=life,
                avail=avail,
                v=v,
                days_left=d_f,
                level="warn",
                action="PUSH_ONLY",
                keep_top_n=None,
                auto_execute=False,
                message=f"畅销预警：可卖 {d_f:.1f} 天≤{cfg.HOT_WARN_DAYS}，暂不改库存",
            )
        if is_clearance:
            return _clearance_tip(days=d_f)
        return None

    if tag == "正常":
        if d_f <= cfg.NORMAL_ESCALATE_DAYS:
            top = cfg.NORMAL_SUGGEST_TOP_ESCALATE
            return ActionPlan(
                local_sku=sku,
                sales_tag=tag,
                life_tag=life,
                avail=avail,
                v=v,
                days_left=d_f,
                level="escalate",
                action="WAIT_HUMAN",
                keep_top_n=top,
                auto_execute=bool(getattr(cfg, "AUTO_ADJUST_INVENTORY", False)),
                message=f"正常升级：可卖 {d_f:.1f} 天，建议保留 Top{top}，待人工确认",
            )
        if d_f <= cfg.NORMAL_STANDARD_DAYS:
            top = cfg.NORMAL_SUGGEST_TOP_STANDARD
            return ActionPlan(
                local_sku=sku,
                sales_tag=tag,
                life_tag=life,
                avail=avail,
                v=v,
                days_left=d_f,
                level="standard",
                action="WAIT_HUMAN",
                keep_top_n=top,
                auto_execute=bool(getattr(cfg, "AUTO_ADJUST_INVENTORY", False)),
                message=f"正常告警：可卖 {d_f:.1f} 天，建议保留 Top{top}，待人工确认",
            )
        if d_f <= cfg.NORMAL_SOFT_DAYS:
            top = cfg.NORMAL_SUGGEST_TOP_SOFT
            return ActionPlan(
                local_sku=sku,
                sales_tag=tag,
                life_tag=life,
                avail=avail,
                v=v,
                days_left=d_f,
                level="soft",
                action="WAIT_HUMAN",
                keep_top_n=top,
                auto_execute=False,
                message=f"正常软告警：可卖 {d_f:.1f} 天，建议保留 Top{top}，待人工确认",
            )
        if is_clearance:
            return _clearance_tip(days=d_f)
        return None

    if tag == "滞销":
        if d_f < cfg.NORMAL_STANDARD_DAYS:
            # 滞销但可卖天数短（罕见：低速消化到快断货）→ 按正常流程人工确认
            return ActionPlan(
                local_sku=sku,
                sales_tag=tag,
                life_tag=life,
                avail=avail,
                v=v,
                days_left=d_f,
                level="exception",
                action="WAIT_HUMAN",
                keep_top_n=2,
                auto_execute=bool(getattr(cfg, "AUTO_ADJUST_INVENTORY", False)),
                message=f"滞销例外加速：可卖 {d_f:.1f} 天，按正常流程人工确认收口",
            )
        if d_f > cfg.DAYS_LONG:
            # 滞销积压：库存消化极慢，应多渠道清货 / 降价，不是关链接
            return ActionPlan(
                local_sku=sku,
                sales_tag=tag,
                life_tag=life,
                avail=avail,
                v=v,
                days_left=d_f,
                level="stockpile",
                action="CLEARANCE_PROMOTE",
                keep_top_n=None,
                auto_execute=False,
                message=(
                    f"滞销积压：可卖 {d_f:.1f} 天，"
                    "建议降价促销、增加曝光或考虑退仓，不建议关链接（待确认）"
                ),
            )
        if is_clearance:
            return _clearance_tip(days=d_f)
        return None

    # 未知标签：仅清尾状态软提示
    if is_clearance:
        return _clearance_tip(days=d_f)
    return None


def _try_auto_execute_command(plan: ActionPlan, *, verbose: bool = True) -> dict[str, Any] | None:
    """AUTO_ADJUST 开启时：投递独立 Celery 调库存任务（不阻塞防超卖轮询）。"""
    from .rule_settings import ensure_runtime_config

    ensure_runtime_config()
    if not bool(getattr(cfg, "AUTO_ADJUST_INVENTORY", False)):
        return None
    # soft 等档位 plan.auto_execute=False，即使总开关开也不自动执行
    if not bool(plan.auto_execute):
        return None
    if plan_to_msg_type(plan) != "command":
        return None
    if plan.action not in {"KEEP_TOP_N_ZERO_OTHERS", "WAIT_HUMAN"}:
        return None

    from oversell_app.models import PortalMessage
    from oversell_app.tasks import enqueue_inventory_adjust_job

    msg = (
        PortalMessage.objects.filter(
            category="oversell",
            local_sku=plan.local_sku,
            level=str(plan.level or ""),
            action_code=plan.action,
            msg_type=PortalMessage.MSG_COMMAND,
            status=PortalMessage.ST_PENDING,
        )
        .order_by("-id")
        .first()
    )
    if msg is None:
        return None

    from .messages import message_auto_adjust_blocked, message_fresh_for_auto_execute

    if message_auto_adjust_blocked(msg):
        if verbose:
            print(
                f"[oversell] 自动调库存跳过 {plan.local_sku} msg=#{msg.id} "
                f"（此前自动执行已失败并锁定，请门户手动处理或忽略）"
            )
        return None

    fresh_ok, fresh_reason = message_fresh_for_auto_execute(msg)
    if not fresh_ok:
        if verbose:
            print(
                f"[oversell] 自动调库存跳过 {plan.local_sku} msg=#{msg.id} "
                f"（{fresh_reason}，仅执行 24h 内新建的正常待办）"
            )
        return None

    info = enqueue_inventory_adjust_job(
        message_id=int(msg.id),
        dry_run=bool(cfg.DRY_RUN),
        auto=True,
        trigger="oversell_loop",
        created_by="system",
    )
    job = info.get("job")
    jid = getattr(job, "id", None) if job is not None else None
    if verbose:
        print(
            f"[oversell] 自动调库存已投递异步任务 {plan.local_sku} "
            f"enqueued={info.get('enqueued')} reason={info.get('reason') or '-'} "
            f"job=#{jid} dry_run={cfg.DRY_RUN}"
        )
    return {
        "ok": bool(info.get("ok")),
        "enqueued": bool(info.get("enqueued")),
        "reason": info.get("reason") or "",
        "job_id": jid,
        "async": True,
        "dry_run": bool(cfg.DRY_RUN),
        "auto_executed": True,
    }


def evaluate_actions(
    *,
    shop_id: str | None = None,
    verbose: bool = True,
) -> list[ActionPlan]:
    from .rule_settings import ensure_runtime_config
    from .sku_alias import community_canonical
    from .stockout import should_skip_oversell

    ensure_runtime_config()
    init_db()
    plans: list[ActionPlan] = []
    from .alert_guard import drop_stale_metrics_for_unknown_sku, is_tracked_oversell_sku

    rows = list_sku_metrics()
    skipped_empty = 0
    skipped_stockout = 0
    skipped_unknown = 0
    seen_canon: set[str] = set()
    auto_on = bool(getattr(cfg, "AUTO_ADJUST_INVENTORY", False))
    for row in rows:
        raw = dict(row)
        sku = str(raw.get("local_sku") or "")
        canon = community_canonical(sku)
        if canon in seen_canon:
            continue
        seen_canon.add(canon)
        # 动作用 canonical 作为代表 SKU
        raw["local_sku"] = canon
        if not is_tracked_oversell_sku(canon):
            skipped_unknown += 1
            drop_stale_metrics_for_unknown_sku(canon)
            continue
        if should_skip_oversell(canon):
            skipped_stockout += 1
            continue
        if int(raw.get("avail") or 0) <= 0:
            skipped_empty += 1
            continue
        plan = plan_for_row(raw)
        if not plan:
            continue
        from .alert_guard import plan_passes_alert_gates

        alert_ok, _ = plan_passes_alert_gates(
            plan,
            shop_id=str(cfg.DEFAULT_SHOP_ID or ""),
            msg_type=plan_to_msg_type(plan),
        )
        if not alert_ok:
            continue
        plans.append(plan)
        detail = json.dumps(asdict(plan), ensure_ascii=False)
        insert_action_log(
            local_sku=plan.local_sku,
            sales_tag=plan.sales_tag,
            level=plan.level,
            action=plan.action,
            detail=detail,
            dry_run=bool(cfg.DRY_RUN),
        )
        cool_key = f"{plan.local_sku}:{plan.level}:{plan.action}"
        # 冷却只抑制重复建消息/推送，不抑制自动执行（否则开关后旧待办永远不跑）
        if _cooldown_ok(cool_key):
            send_alert(plan, shop_id=cfg.DEFAULT_SHOP_ID)
        _try_auto_execute_command(plan, verbose=verbose)

    # 回填/纠正待办里旧格式链接清单（缺 shop_id / v / 分配件数）
    try:
        from .messages import refresh_pending_listing_previews

        n = refresh_pending_listing_previews(limit=500)
        if verbose and n:
            print(f"[oversell] 已刷新 {n} 条消息链接清单")
    except Exception as exc:
        if verbose:
            print(f"[oversell] 刷新消息清单失败: {exc}")

    if verbose:
        by_level: dict[str, int] = {}
        for p in plans:
            by_level[p.level] = by_level.get(p.level, 0) + 1
        print(
            f"[oversell] 动作计划 {len(plans)} 条"
            f"（AUTO_ADJUST={auto_on} DRY_RUN={cfg.DRY_RUN}）"
            f"分布={by_level}；跳过 avail≤0：{skipped_empty}；"
            f"断货中已调：{skipped_stockout}；非白名单 SKU：{skipped_unknown}"
        )
        important = [p for p in plans if p.level not in {"clearance", "stockpile", "soft", "warn"}]
        for p in important[:30]:
            print(
                f"  - {p.local_sku} [{p.sales_tag}/{p.life_tag}] "
                f"avail={p.avail} V={p.v} days_left={p.days_left} → {p.action} | {p.message}"
            )
        if len(important) > 30:
            print(f"  ... 其余重要动作 {len(important) - 30} 条")
        elif not important:
            print("  （本轮无超卖类重要动作；清尾/软告警仅记 action_log）")
    return plans
