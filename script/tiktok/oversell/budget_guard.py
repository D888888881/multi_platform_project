"""防超卖可卖预算：击穿 / 空仓仍出单 → 紧急全链接调零。

预算账（挂在共同体 canonical 的 StockSnapshot）：
- TopN 按真库存写入成功后：budget = 写入总量，budget_at = now
- 蓝舸补货成功推送后：budget += Δ
- 出单消耗用扣减日志净额（deduct − restore），取消回加自然减少消耗，无需再改 budget

触发：
1) 自 budget_at 起净扣减 > budget
2) 近窗内出现 avail_before≤0 的扣减（空仓仍出单）
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from . import config as cfg


def _setup_django() -> None:
    import django

    django.setup()


def _canon(local_sku: str) -> str:
    from .sku_alias import community_canonical

    return community_canonical(str(local_sku or "").strip())


def _members(local_sku: str) -> list[str]:
    from .sku_alias import community_members

    return community_members(str(local_sku or "").strip())


def _get_canon_snap(local_sku: str):
    from oversell_app.models import StockSnapshot

    canon = _canon(local_sku)
    if not canon:
        return None, ""
    snap = StockSnapshot.objects.filter(local_sku=canon).first()
    if snap is None:
        snap = (
            StockSnapshot.objects.filter(local_sku__iexact=canon).order_by("local_sku").first()
        )
    return snap, canon


def set_oversell_budget(
    local_sku: str,
    budget: int,
    *,
    at=None,
) -> dict[str, Any]:
    """LIVE 分配成功后写入/重置可卖预算（按 canonical）。"""
    _setup_django()
    from django.utils import timezone
    from oversell_app.models import StockSnapshot

    from .db import _stock_age_create_defaults

    sku = str(local_sku or "").strip()
    if not sku:
        return {"ok": False, "error": "empty sku"}
    snap, canon = _get_canon_snap(sku)
    now = at or timezone.now()
    budget_i = max(0, int(budget))
    if snap is None:
        snap = StockSnapshot.objects.create(
            local_sku=canon,
            avail=0,
            source="budget",
            oversell_budget=budget_i,
            oversell_budget_at=now,
            updated_at=now,
            **_stock_age_create_defaults(),
        )
    else:
        snap.oversell_budget = budget_i
        snap.oversell_budget_at = now
        snap.updated_at = now
        snap.save(
            update_fields=["oversell_budget", "oversell_budget_at", "updated_at"]
        )
    return {
        "ok": True,
        "canonical_sku": canon,
        "budget": budget_i,
        "budget_at": now.isoformat(),
    }


def clear_oversell_budget(local_sku: str) -> bool:
    """紧急全关成功后清预算，避免每轮重复触发。"""
    _setup_django()
    from django.utils import timezone

    snap, _canon_sku = _get_canon_snap(local_sku)
    if snap is None:
        return False
    if snap.oversell_budget is None and snap.oversell_budget_at is None:
        return False
    snap.oversell_budget = None
    snap.oversell_budget_at = None
    snap.updated_at = timezone.now()
    snap.save(update_fields=["oversell_budget", "oversell_budget_at", "updated_at"])
    return True


def bump_oversell_budget(local_sku: str, delta: int) -> dict[str, Any]:
    """补货成功后累加预算；无活跃预算则跳过。"""
    _setup_django()
    from django.utils import timezone

    d = int(delta or 0)
    if d <= 0:
        return {"ok": False, "skipped": "delta<=0"}
    snap, canon = _get_canon_snap(local_sku)
    if snap is None or snap.oversell_budget is None or snap.oversell_budget_at is None:
        return {"ok": False, "skipped": "no_active_budget", "canonical_sku": canon}
    snap.oversell_budget = int(snap.oversell_budget) + d
    snap.updated_at = timezone.now()
    snap.save(update_fields=["oversell_budget", "updated_at"])
    return {
        "ok": True,
        "canonical_sku": canon,
        "budget": int(snap.oversell_budget),
        "delta": d,
    }


def bump_oversell_budget_for_replenish(rows: list[dict[str, Any]]) -> int:
    """补货成功列表：每行用 delta 抬预算。"""
    n = 0
    for r in rows or []:
        sku = str(r.get("local_sku") or "").strip()
        try:
            delta = int(r.get("delta") or 0)
        except (TypeError, ValueError):
            delta = 0
        if not sku or delta <= 0:
            continue
        out = bump_oversell_budget(sku, delta)
        if out.get("ok"):
            n += 1
    return n


def community_net_sold_since(local_sku: str, since) -> int:
    """自 since 起共同体净扣减件数（deduct − restore，qty>0）。"""
    _setup_django()
    from django.db.models import Sum
    from django.db.models.functions import Lower
    from oversell_app.models import StockDeductionLog

    members = _members(local_sku)
    if not members or since is None:
        return 0
    lowers = sorted({str(m).lower() for m in members if m})
    if not lowers:
        return 0
    qs = StockDeductionLog.objects.annotate(sku_l=Lower("local_sku")).filter(
        sku_l__in=lowers,
        created_at__gte=since,
        qty__gt=0,
    )
    deduct = int(
        qs.filter(action="deduct").aggregate(s=Sum("qty")).get("s") or 0
    )
    restore = int(
        qs.filter(action="restore").aggregate(s=Sum("qty")).get("s") or 0
    )
    return max(0, deduct - restore)


def community_avail_total(local_sku: str) -> int:
    from .sku_alias import community_avail_sum

    return int(community_avail_sum(local_sku))


def _empty_stock_selling_canons(*, lookback_minutes: int) -> dict[str, dict[str, Any]]:
    """近窗内 avail_before≤0 的扣减 → 空仓仍出单。"""
    _setup_django()
    from django.utils import timezone
    from oversell_app.models import StockDeductionLog

    from .sku_alias import community_canonical

    minutes = max(10, int(lookback_minutes or 30))
    since = timezone.now() - timedelta(minutes=minutes)
    rows = (
        StockDeductionLog.objects.filter(
            action="deduct",
            qty__gt=0,
            created_at__gte=since,
            avail_before__lte=0,
        )
        .values("local_sku", "qty", "order_id", "created_at")
        .order_by("-created_at")[:2000]
    )
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        sku = str(r.get("local_sku") or "").strip()
        if not sku:
            continue
        canon = community_canonical(sku)
        bucket = out.setdefault(
            canon,
            {
                "reason": "empty_stock_selling",
                "sold_qty": 0,
                "sample_orders": [],
            },
        )
        bucket["sold_qty"] += int(r.get("qty") or 0)
        oid = str(r.get("order_id") or "")
        if oid and oid not in bucket["sample_orders"] and len(bucket["sample_orders"]) < 5:
            bucket["sample_orders"].append(oid)
    return out


def _active_budget_rows() -> list[Any]:
    _setup_django()
    from oversell_app.models import StockSnapshot

    return list(
        StockSnapshot.objects.filter(
            oversell_budget__isnull=False,
            oversell_budget_at__isnull=False,
        ).only(
            "local_sku",
            "avail",
            "oversell_budget",
            "oversell_budget_at",
        )
    )


def _detect_breaches() -> list[dict[str, Any]]:
    """汇总待紧急全关的 canonical 列表。"""
    found: dict[str, dict[str, Any]] = {}

    # 1) 预算击穿
    for snap in _active_budget_rows():
        canon = _canon(snap.local_sku)
        budget = int(snap.oversell_budget or 0)
        since = snap.oversell_budget_at
        sold = community_net_sold_since(canon, since)
        if sold > budget:
            found[canon] = {
                "canonical_sku": canon,
                "reason": "budget_breach",
                "budget": budget,
                "sold_qty": sold,
                "over_qty": sold - budget,
                "budget_at": since.isoformat() if since else None,
                "community_avail": community_avail_total(canon),
            }

    # 2) 空仓仍出单（有无预算都查）
    lookback = int(getattr(cfg, "POLL_INTERVAL_MINUTES", 8) or 8) * 3
    for canon, meta in _empty_stock_selling_canons(lookback_minutes=lookback).items():
        # 若共同体本地仍有货，更可能是扣减落到 0 库存成员；以合计为准
        avail = community_avail_total(canon)
        if avail > 0:
            continue
        prev = found.get(canon)
        if prev and prev.get("reason") == "budget_breach":
            prev["also_empty_selling"] = True
            prev["empty_selling_qty"] = meta.get("sold_qty")
            continue
        found[canon] = {
            "canonical_sku": canon,
            "reason": "empty_stock_selling",
            "budget": None,
            "sold_qty": int(meta.get("sold_qty") or 0),
            "over_qty": int(meta.get("sold_qty") or 0),
            "budget_at": None,
            "community_avail": avail,
            "sample_orders": meta.get("sample_orders") or [],
        }
    return list(found.values())


def _send_breach_alert(
    *,
    canon: str,
    reason: str,
    detail: dict[str, Any],
    zero_result: dict[str, Any] | None,
    dry_run: bool,
) -> None:
    from .actions import ActionPlan
    from .db import insert_action_log
    from .feishu_notify import notify_inventory_result
    from .notify import send_alert

    budget = detail.get("budget")
    sold = detail.get("sold_qty")
    over = detail.get("over_qty")
    if reason == "budget_breach":
        msg = (
            f"可卖预算击穿：预算 {budget}，自写入后净出单 {sold}，超出 {over}；"
            "疑似私自抬高虚拟库存，已紧急将共同体全部链接调零"
        )
    else:
        msg = (
            f"蓝舸/本地共同体库存已空仍继续出单（近窗净相关扣减 {sold}）；"
            "疑似链接仍有虚库存，已紧急全关"
        )
    if dry_run:
        msg += "（DRY_RUN 未实改）"

    plan = ActionPlan(
        local_sku=canon,
        sales_tag="",
        life_tag="",
        avail=int(detail.get("community_avail") or 0),
        v=0.0,
        days_left=None,
        level="emergency",
        action="BUDGET_BREACH_ZERO_ALL",
        keep_top_n=None,
        auto_execute=True,
        message=msg,
    )
    try:
        insert_action_log(
            local_sku=canon,
            sales_tag="",
            level="emergency",
            action="BUDGET_BREACH_ZERO_ALL",
            detail=msg,
            dry_run=dry_run,
        )
    except Exception:
        pass
    try:
        send_alert(
            plan,
            shop_id=cfg.DEFAULT_SHOP_ID,
            msg_type="notify",
            title=f"【紧急全关】{canon}",
            body=msg,
            payload_extra={
                "reason": reason,
                "budget": budget,
                "sold_qty": sold,
                "over_qty": over,
                "budget_at": detail.get("budget_at"),
                "zero_result": {
                    "ok": bool((zero_result or {}).get("ok")),
                    "dry_run": dry_run,
                    "updated": (zero_result or {}).get("updated_count")
                    or (zero_result or {}).get("success_count"),
                    "success_count": (zero_result or {}).get("success_count"),
                    "link_update_count": (zero_result or {}).get("link_update_count"),
                    "error": (zero_result or {}).get("error"),
                    "affected_shop_ids": collect_shop_ids_safe(zero_result),
                },
            },
        )
    except Exception as exc:
        print(f"[oversell] 预算击穿站内告警失败: {exc}")

    try:
        zr = dict(zero_result or {})
        # 飞书文案依赖 api_results / success_count；补上 community avail 便于对照
        if "community_avail" not in zr and "avail" in detail:
            zr["community_avail"] = detail.get("avail")
        if "avail" not in zr:
            zr["avail"] = detail.get("avail", zr.get("community_avail"))
        notify_inventory_result(
            local_sku=canon,
            title=f"【紧急全关】{canon}",
            body=msg[:500],
            dry_run=dry_run,
            ok=bool(zr.get("ok", True)),
            detail=msg,
            auto=True,
            result=zr,
            payload={
                "reason": reason,
                "affected_shop_ids": collect_shop_ids_safe(zr),
                **detail,
            },
        )
    except Exception as exc:
        print(f"[oversell] 预算击穿飞书通知失败: {exc}")


def collect_shop_ids_safe(zero_result: dict[str, Any] | None) -> list[str]:
    from .feishu_notify import collect_shop_ids_from_payload

    return collect_shop_ids_from_payload({}, zero_result or {})


def check_and_enforce_budget_breach(*, verbose: bool = True) -> dict[str, Any]:
    """每轮扣减后调用：检测并（可选）紧急全关。"""
    from .db import cooldown_ok
    from .rule_settings import ensure_runtime_config
    from .sku_links import zero_links_for_local_sku
    from .stockout import mark_stockout_adjusted_if_needed, should_skip_oversell

    ensure_runtime_config()
    detect_on = bool(getattr(cfg, "BUDGET_BREACH_DETECT", True))
    auto_zero = bool(getattr(cfg, "BUDGET_BREACH_AUTO_ZERO", True))
    dry_run = bool(cfg.DRY_RUN)
    cooldown_sec = float(
        getattr(cfg, "BUDGET_BREACH_COOLDOWN_SECONDS", 1800) or 1800
    )

    summary: dict[str, Any] = {
        "detect_on": detect_on,
        "auto_zero": auto_zero,
        "dry_run": dry_run,
        "checked": 0,
        "breaches": 0,
        "zeroed": 0,
        "alerted": 0,
        "skipped_cooldown": 0,
        "skipped_stockout": 0,
        "items": [],
    }
    if not detect_on:
        if verbose:
            print("[oversell] 预算击穿检测已关闭")
        return summary

    all_breaches = _detect_breaches()
    breaches = []
    skipped_so = 0
    for b in all_breaches:
        if should_skip_oversell(str(b.get("canonical_sku") or "")):
            skipped_so += 1
            continue
        breaches.append(b)
    summary["skipped_stockout"] = skipped_so
    summary["checked"] = len(_active_budget_rows())
    summary["breaches"] = len(breaches)
    if not breaches:
        if verbose:
            extra = f"；断货中已调跳过 {skipped_so}" if skipped_so else ""
            print(f"[oversell] 预算击穿/空仓动销：无异常{extra}")
        return summary

    for item in breaches:
        canon = str(item["canonical_sku"])
        reason = str(item.get("reason") or "budget_breach")
        cd_key = f"budget_breach:{canon}:{reason}"
        if not cooldown_ok(cd_key, cooldown_sec):
            summary["skipped_cooldown"] += 1
            continue

        zero_result: dict[str, Any] | None = None
        if auto_zero:
            try:
                zero_result = zero_links_for_local_sku(
                    canon,
                    dry_run=dry_run,
                    require_empty_community=False,
                    skip_already_zero=True,
                )
            except Exception as exc:
                zero_result = {"ok": False, "error": str(exc), "dry_run": dry_run}
            if zero_result.get("ok"):
                summary["zeroed"] += 1
                # LIVE 成功后清预算；DRY_RUN 保留以便复现
                if not dry_run:
                    clear_oversell_budget(canon)
                    try:
                        mark_stockout_adjusted_if_needed(canon, dry_run=False)
                    except Exception:
                        pass

        _send_breach_alert(
            canon=canon,
            reason=reason,
            detail=item,
            zero_result=zero_result,
            dry_run=dry_run,
        )
        summary["alerted"] += 1
        summary["items"].append(
            {
                **item,
                "zero_ok": bool((zero_result or {}).get("ok")) if zero_result else None,
                "dry_run": dry_run,
            }
        )
        if verbose:
            print(
                f"[oversell] 紧急全关 {canon} reason={reason} "
                f"budget={item.get('budget')} sold={item.get('sold_qty')} "
                f"over={item.get('over_qty')} dry_run={dry_run} "
                f"zero_ok={(zero_result or {}).get('ok')}"
            )

    return summary
