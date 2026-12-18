"""蓝舸补货增量 → TikTok 关联链接虚拟库存各 +Δ。

补货策略（2026-08）：
- 库存同步（自动/手动）只更新本地基线，并对「蓝舸真增量」打待补货标记
- 门户单独「执行待补货」才推 TikTok（仍受 DRY_RUN 约束）
- 执行前拉蓝舸实时 avail，delta = min(存库 delta, 实时 − pending_from)
- 增量 = 新蓝舸 − 待补基线（pending_from 或上次 langex）；禁止无到货时叠加销量
- 推送成功后清除待补标记并抬升 replenish_watermark
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from . import config as cfg


def replenish_eligible_ratio() -> float:
    """待补货可执行倍数：to >= from × ratio。"""
    try:
        r = float(getattr(cfg, "REPLENISH_ELIGIBLE_RATIO", 2.1) or 2.1)
    except (TypeError, ValueError):
        r = 2.1
    return max(1.0, r)


def is_replenish_eligible(from_langex: int | None, to_langex: int | None) -> bool:
    """
    可执行补货：标记时库存 ≥ 原蓝舸 × 倍数。
    from=0 时只要 to≥0 即通过（兼容「从空仓补货」）。
    """
    try:
        fr = int(from_langex if from_langex is not None else 0)
        to = int(to_langex if to_langex is not None else 0)
    except (TypeError, ValueError):
        return False
    return float(to) >= float(fr) * replenish_eligible_ratio()


def replenish_ineligible_note(
    from_langex: int | None = None,
    to_langex: int | None = None,
) -> str:
    ratio = replenish_eligible_ratio()
    try:
        fr = int(from_langex if from_langex is not None else 0)
        to = int(to_langex if to_langex is not None else 0)
        need = fr * ratio
        return (
            f"涨幅未达 {ratio:g} 倍（{to} < {fr}×{ratio:g}≈{need:g}），不参与补货"
        )
    except (TypeError, ValueError):
        return f"涨幅未达 {ratio:g} 倍，不参与补货"


def _pending_replenish_base_qs():
    from oversell_app.models import StockSnapshot

    return StockSnapshot.objects.filter(pending_replenish_delta__gt=0)


def _apply_pending_q(qs, q: str):
    needle = str(q or "").strip()
    if needle:
        qs = qs.filter(local_sku__icontains=needle)
    return qs


def _apply_pending_execute_filter(qs, execute_filter: str):
    """not_executed=默认清单；executed=已跑过执行仍留在清单；all=全部待补。"""
    key = str(execute_filter or "not_executed").strip().lower()
    if key in ("all", ""):
        return qs
    if key in ("executed", "attempted"):
        return qs.exclude(pending_replenish_attempt_status="")
    return qs.filter(pending_replenish_attempt_status="")


def _apply_beijing_calendar_day_filter(
    qs,
    field: str,
    *,
    day_start: str = "",
    day_end: str = "",
):
    """按北京日历日筛选 datetime 字段（含 day_end 当日全天）。"""
    from datetime import date, datetime, timedelta
    from zoneinfo import ZoneInfo

    start_s = (day_start or "").strip()
    end_s = (day_end or "").strip()
    if not start_s and not end_s:
        return qs
    if start_s and not end_s:
        end_s = start_s
    if end_s and not start_s:
        start_s = end_s

    bj = ZoneInfo("Asia/Shanghai")
    today_bj = datetime.now(bj).date().isoformat()
    if start_s > today_bj:
        start_s = today_bj
    if end_s > today_bj:
        end_s = today_bj
    if start_s > end_s:
        start_s = end_s

    def _day_start(day: str) -> datetime:
        d = date.fromisoformat(day)
        return datetime(d.year, d.month, d.day, tzinfo=bj)

    qs = qs.filter(**{f"{field}__gte": _day_start(start_s)})
    qs = qs.filter(**{f"{field}__lt": _day_start(end_s) + timedelta(days=1)})
    return qs


def _apply_pending_attempt_day_filter(
    qs,
    *,
    attempt_start: str = "",
    attempt_end: str = "",
):
    """按北京日历日筛选 pending_replenish_attempt_at（最近一次执行标记时间）。"""
    return _apply_beijing_calendar_day_filter(
        qs,
        "pending_replenish_attempt_at",
        day_start=attempt_start,
        day_end=attempt_end,
    )


def _pending_list_qs(
    *,
    q: str = "",
    execute_filter: str = "not_executed",
    attempt_start: str = "",
    attempt_end: str = "",
):
    qs = _apply_pending_execute_filter(_pending_replenish_base_qs(), execute_filter)
    qs = _apply_pending_attempt_day_filter(
        qs, attempt_start=attempt_start, attempt_end=attempt_end
    )
    return _apply_pending_q(qs, q)


def count_pending_replenish(
    *,
    q: str = "",
    execute_filter: str = "all",
    attempt_start: str = "",
    attempt_end: str = "",
) -> int:
    return _pending_list_qs(
        q=q,
        execute_filter=execute_filter,
        attempt_start=attempt_start,
        attempt_end=attempt_end,
    ).count()


def _pending_eligible_qs(
    *,
    q: str = "",
    execute_filter: str = "all",
    attempt_start: str = "",
    attempt_end: str = "",
):
    """to_langex >= from_langex × REPLENISH_ELIGIBLE_RATIO。"""
    from django.db.models import F, FloatField, Value
    from django.db.models.functions import Cast, Coalesce

    ratio = replenish_eligible_ratio()
    qs = (
        _pending_replenish_base_qs()
        .annotate(
            _elig_from=Cast(
                Coalesce(F("pending_replenish_from"), Value(0)),
                FloatField(),
            ),
            _elig_to=Cast(
                Coalesce(F("pending_replenish_to"), Value(0)),
                FloatField(),
            ),
        )
        .annotate(_elig_need=F("_elig_from") * Value(ratio))
        .filter(_elig_to__gte=F("_elig_need"))
    )
    qs = _apply_pending_execute_filter(qs, execute_filter)
    qs = _apply_pending_attempt_day_filter(
        qs, attempt_start=attempt_start, attempt_end=attempt_end
    )
    return _apply_pending_q(qs, q)


def count_pending_replenish_eligible(
    *,
    q: str = "",
    execute_filter: str = "all",
    attempt_start: str = "",
    attempt_end: str = "",
) -> int:
    """涨幅达标的待补 SKU 数量（可执行补货），可叠加 execute_filter / SKU 筛选。"""
    return _pending_eligible_qs(
        q=q,
        execute_filter=execute_filter,
        attempt_start=attempt_start,
        attempt_end=attempt_end,
    ).count()


def list_pending_replenish_executable_skus(
    *,
    q: str = "",
    execute_filter: str = "not_executed",
    attempt_start: str = "",
    attempt_end: str = "",
) -> list[str]:
    """门户「执行补货」用的 SKU 列表（与清单 Tab / 搜索范围一致）。"""
    qs = _pending_eligible_qs(
        q=q,
        execute_filter=execute_filter,
        attempt_start=attempt_start,
        attempt_end=attempt_end,
    )
    return [str(s) for s in qs.values_list("local_sku", flat=True) if str(s).strip()]


def _replenish_eligible_from_snap(snap) -> bool:
    return is_replenish_eligible(
        getattr(snap, "pending_replenish_from", None),
        getattr(snap, "pending_replenish_to", None),
    )


def list_pending_replenish_items(
    *,
    limit: int = 500,
    q: str = "",
    execute_filter: str = "not_executed",
    attempt_start: str = "",
    attempt_end: str = "",
) -> list[dict[str, Any]]:
    qs = _pending_list_qs(
        q=q,
        execute_filter=execute_filter,
        attempt_start=attempt_start,
        attempt_end=attempt_end,
    )
    qs = qs.order_by("-pending_replenish_at", "-pending_replenish_delta")
    if limit > 0:
        qs = qs[:limit]
    rows: list[dict[str, Any]] = []
    for s in qs:
        from_langex = int(s.pending_replenish_from or 0)
        eligible = _replenish_eligible_from_snap(s)
        rows.append(
            {
                "local_sku": s.local_sku,
                "delta": int(s.pending_replenish_delta or 0),
                "from_langex": from_langex,
                "to_langex": int(s.pending_replenish_to or 0),
                "current_langex": int(s.langex_avail or 0),
                "marked_at": (
                    s.pending_replenish_at.isoformat()
                    if s.pending_replenish_at
                    else None
                ),
                "replenish_eligible": eligible,
                "replenish_note": (
                    None
                    if eligible
                    else replenish_ineligible_note(from_langex, int(s.pending_replenish_to or 0))
                ),
                "attempt_status": (s.pending_replenish_attempt_status or None),
                "attempt_msg": (s.pending_replenish_attempt_msg or None),
                "attempt_at": (
                    s.pending_replenish_attempt_at.isoformat()
                    if s.pending_replenish_attempt_at
                    else None
                ),
            }
        )
    return rows


def dismiss_pending_replenish(
    local_skus: list[str] | None = None,
    *,
    all_pending: bool = False,
) -> dict[str, Any]:
    """
    人工已补货：清除待补标记，并将补货水位抬升到当前蓝舸库存（不再出现在待补清单）。
    """
    from oversell_app.models import StockSnapshot

    qs = StockSnapshot.objects.filter(pending_replenish_delta__gt=0)
    if all_pending:
        pass
    elif local_skus:
        keys = [str(s).strip() for s in local_skus if str(s).strip()]
        if not keys:
            return {"ok": False, "error": "local_skus 为空"}
        qs = qs.filter(local_sku__in=keys)
    else:
        return {"ok": False, "error": "请指定 local_skus 或 all=true"}

    snaps = list(qs)
    if not snaps:
        return {"ok": True, "cleared": 0, "watermarks_advanced": 0, "skus": []}

    to_advance: list[dict[str, Any]] = []
    cleared_skus: list[str] = []
    for snap in snaps:
        sku = str(snap.local_sku or "").strip()
        if not sku:
            continue
        if snap.langex_avail is not None:
            new_avail = int(snap.langex_avail)
        elif snap.pending_replenish_to is not None:
            new_avail = int(snap.pending_replenish_to)
        else:
            new_avail = int(snap.pending_replenish_from or 0)
        to_advance.append({"local_sku": sku, "new_avail": new_avail})
        cleared_skus.append(sku)

    _log_dismissed_pending_attempts(snaps)
    cleared = clear_pending_replenish(cleared_skus)
    advanced = advance_replenish_watermarks(to_advance)
    return {
        "ok": True,
        "cleared": cleared,
        "watermarks_advanced": advanced,
        "skus": cleared_skus,
    }


def list_pending_replenish_links(local_sku: str) -> dict[str, Any]:
    """待补 SKU 将推送的链接清单（与补货选链规则一致，只读）。"""
    from oversell_app.models import StockSnapshot

    from .inventory_zero import partition_listings_by_ids
    from .link_guard import filter_links_for_plan
    from .sku_links import list_links_for_local_sku

    sku = str(local_sku or "").strip()
    if not sku:
        return {"ok": False, "error": "local_sku 必填"}

    snap = StockSnapshot.objects.filter(
        local_sku=sku, pending_replenish_delta__gt=0
    ).first()
    if snap is None:
        return {"ok": False, "error": f"SKU {sku} 不在待补货清单中"}

    delta = int(snap.pending_replenish_delta or 0)
    links = list_links_for_local_sku(sku)
    allowed, rejected = filter_links_for_plan(sku, links)
    complete, incomplete = partition_listings_by_ids(allowed)

    seen: set[tuple[str, str, str]] = set()
    rows: list[dict[str, Any]] = []
    for lk in complete:
        sh = str(lk.get("shop_id") or "").strip()
        pid = str(lk.get("product_id") or "").strip()
        sid = str(lk.get("sku_id") or "").strip()
        key = (sh, pid, sid)
        if key in seen:
            continue
        seen.add(key)
        rows.append(
            {
                "shop_id": sh,
                "local_sku": sku,
                "seller_sku": str(lk.get("seller_sku") or ""),
                "product_id": pid,
            }
        )

    rows.sort(key=lambda x: (x["shop_id"], x["product_id"], x["seller_sku"]))
    eligible = _replenish_eligible_from_snap(snap)
    return {
        "ok": True,
        "local_sku": sku,
        "delta": delta,
        "from_langex": int(snap.pending_replenish_from or 0),
        "to_langex": int(snap.pending_replenish_to or 0),
        "current_langex": int(snap.langex_avail or 0),
        "replenish_eligible": eligible,
        "replenish_note": (
            None
            if eligible
            else replenish_ineligible_note(
                int(snap.pending_replenish_from or 0),
                int(snap.pending_replenish_to or 0),
            )
        ),
        "link_count": len(rows),
        "links": rows,
        "incomplete_count": len(incomplete),
        "rejected_cross_community_count": len(rejected),
    }


def mark_pending_replenish_from_langex_sync(
    stock: dict[str, dict[str, Any]],
    *,
    at: datetime | None = None,
) -> dict[str, int]:
    """
    蓝舸同步后、写入新基线前：对比 DB 中 langex_avail 与本次拉取值。

    - 必须有本地 langex 基线（langex_avail 非 null）才参与
    - 仅 new > base 且 new > 0 时打标；base 为 pending_from 或旧 langex
    - 库存回落至 base 及以下时清除待补标记
    """
    from django.utils import timezone
    from oversell_app.models import StockSnapshot

    if not stock:
        return {
            "marked": 0,
            "updated": 0,
            "cleared": 0,
            "new_eligible": 0,
            "new_ineligible": 0,
        }

    min_delta = max(1, int(getattr(cfg, "REPLENISH_MIN_DELTA", 1) or 1))
    now = at or timezone.now()
    keys = [str(s).strip() for s in stock.keys() if str(s).strip()]
    existing = list(StockSnapshot.objects.filter(local_sku__in=keys))
    by_exact = {s.local_sku: s for s in existing}
    by_ci = {s.local_sku.lower(): s for s in existing}

    marked = 0
    updated = 0
    cleared = 0
    new_eligible = 0
    new_ineligible = 0
    to_update: list = []

    for sku_raw, info in stock.items():
        sku = str(sku_raw or "").strip()
        if not sku:
            continue
        new_avail = int((info or {}).get("avail") or 0)
        obj = by_exact.get(sku) or by_ci.get(sku.lower())
        if obj is None:
            continue
        old_langex_raw = obj.langex_avail
        if old_langex_raw is None:
            continue

        old_langex = int(old_langex_raw)
        pending_from_raw = obj.pending_replenish_from
        base = int(pending_from_raw) if pending_from_raw is not None else old_langex

        def _clear_pending() -> None:
            nonlocal cleared
            if obj.pending_replenish_delta is not None and int(
                obj.pending_replenish_delta or 0
            ) > 0:
                obj.pending_replenish_delta = None
                obj.pending_replenish_from = None
                obj.pending_replenish_to = None
                obj.pending_replenish_at = None
                to_update.append(obj)
                cleared += 1

        if new_avail <= 0 or new_avail <= base:
            if obj.pending_replenish_delta is not None:
                _clear_pending()
            continue

        if new_avail <= old_langex:
            continue

        delta = new_avail - base
        if delta < min_delta:
            continue

        is_new = pending_from_raw is None
        if is_new:
            obj.pending_replenish_from = old_langex
            obj.pending_replenish_at = now
            marked += 1
            if is_replenish_eligible(old_langex, new_avail):
                new_eligible += 1
            else:
                new_ineligible += 1
        else:
            obj.pending_replenish_at = now
            updated += 1

        obj.pending_replenish_to = new_avail
        obj.pending_replenish_delta = delta
        if obj not in to_update:
            to_update.append(obj)

    if to_update:
        StockSnapshot.objects.bulk_update(
            to_update,
            [
                "pending_replenish_delta",
                "pending_replenish_from",
                "pending_replenish_to",
                "pending_replenish_at",
            ],
            batch_size=max(100, int(cfg.DB_BULK_BATCH_SIZE)),
        )

    return {
        "marked": marked,
        "updated": updated,
        "cleared": cleared,
        "new_eligible": new_eligible,
        "new_ineligible": new_ineligible,
    }


def clear_pending_replenish(local_skus: list[str]) -> int:
    from oversell_app.models import StockSnapshot

    if not local_skus:
        return 0
    keys = [str(s).strip() for s in local_skus if str(s).strip()]
    if not keys:
        return 0
    return StockSnapshot.objects.filter(local_sku__in=keys).update(
        pending_replenish_delta=None,
        pending_replenish_from=None,
        pending_replenish_to=None,
        pending_replenish_at=None,
        pending_replenish_attempt_status="",
        pending_replenish_attempt_msg="",
        pending_replenish_attempt_at=None,
    )


def _snap_pending_fields(snap) -> dict[str, Any]:
    return {
        "delta": int(snap.pending_replenish_delta or 0) if snap else None,
        "from_langex": int(snap.pending_replenish_from or 0) if snap else None,
        "to_langex": int(snap.pending_replenish_to or 0) if snap else None,
    }


def append_pending_replenish_attempt_logs(entries: list[dict[str, Any]]) -> int:
    from oversell_app.models import PendingReplenishAttemptLog

    rows: list[PendingReplenishAttemptLog] = []
    for e in entries:
        sku = str(e.get("local_sku") or "").strip()
        status = str(e.get("status") or "").strip()
        if not sku or not status:
            continue
        rows.append(
            PendingReplenishAttemptLog(
                local_sku=sku,
                executed_at=e.get("executed_at"),
                status=status[:16],
                message=str(e.get("message") or "")[:512],
                delta=e.get("delta"),
                from_langex=e.get("from_langex"),
                to_langex=e.get("to_langex"),
                success_link_count=e.get("success_link_count"),
                job_id=e.get("job_id"),
                dry_run=bool(e.get("dry_run")),
            )
        )
    if not rows:
        return 0
    PendingReplenishAttemptLog.objects.bulk_create(rows)
    return len(rows)


def _log_dismissed_pending_attempts(snaps: list) -> None:
    from django.utils import timezone

    now = timezone.now()
    entries: list[dict[str, Any]] = []
    for snap in snaps:
        sku = str(snap.local_sku or "").strip()
        if not sku:
            continue
        pf = _snap_pending_fields(snap)
        entries.append(
            {
                "local_sku": sku,
                "executed_at": now,
                "status": "dismissed",
                "message": "人工标记已补货：清除待补并抬升水位（未调 TikTok）",
                "delta": pf["delta"],
                "from_langex": pf["from_langex"],
                "to_langex": pf["to_langex"],
                "success_link_count": None,
                "job_id": None,
                "dry_run": False,
            }
        )
    append_pending_replenish_attempt_logs(entries)


def list_pending_replenish_attempt_history(
    *,
    q: str = "",
    limit: int = 100,
    offset: int = 0,
    executed_start: str = "",
    executed_end: str = "",
) -> dict[str, Any]:
    from oversell_app.models import PendingReplenishAttemptLog

    qs = PendingReplenishAttemptLog.objects.all()
    needle = str(q or "").strip()
    if needle:
        qs = qs.filter(local_sku__icontains=needle)
    qs = _apply_beijing_calendar_day_filter(
        qs,
        "executed_at",
        day_start=executed_start,
        day_end=executed_end,
    )
    total = qs.count()
    if offset > 0:
        qs = qs[offset:]
    if limit > 0:
        qs = qs[:limit]
    items = [
        {
            "id": row.id,
            "local_sku": row.local_sku,
            "executed_at": row.executed_at.isoformat() if row.executed_at else None,
            "status": row.status,
            "message": row.message or None,
            "delta": row.delta,
            "from_langex": row.from_langex,
            "to_langex": row.to_langex,
            "success_link_count": row.success_link_count,
            "job_id": row.job_id,
            "dry_run": bool(row.dry_run),
        }
        for row in qs
    ]
    start_s = (executed_start or "").strip()
    end_s = (executed_end or "").strip()
    return {
        "total": total,
        "items": items,
        "q": needle or None,
        "offset": offset,
        "limit": limit,
        "executed_start": start_s or None,
        "executed_end": (end_s or start_s) or None,
    }


def _replenish_item_failed_link_count(it: dict[str, Any]) -> int:
    n = 0
    for r in it.get("api_results") or []:
        if isinstance(r, dict) and r.get("ok") is False and not r.get("skipped"):
            n += 1
    return n


def _replenish_item_is_partial(it: dict[str, Any]) -> bool:
    return int(it.get("success_count") or 0) > 0 and not bool(it.get("ok"))


def _replenish_partial_attempt_message(it: dict[str, Any], *, dry_run: bool) -> str:
    success_n = int(it.get("success_count") or 0)
    fail_n = _replenish_item_failed_link_count(it)
    head = "演练部分成功" if dry_run else "部分成功"
    msg = f"{head}：成功 {success_n} 条"
    if fail_n > 0:
        msg += f"、失败 {fail_n} 条"
    msg += "；待补标记保留"
    err = str(it.get("error") or "").strip()
    if err:
        msg += f"（{err[:200]}）"
    return msg[:512]


def record_pending_replenish_attempts(
    *,
    items: list[dict[str, Any]],
    skipped_precheck: list[dict[str, Any]],
    cleared_skus: set[str] | frozenset[str],
    dry_run: bool,
    job_id: int | None = None,
    snap_by_sku: dict[str, Any] | None = None,
) -> int:
    """写入最近一次执行结果；成功实改会写入历史并从待补清单清除。"""
    from django.utils import timezone
    from oversell_app.models import StockSnapshot

    now = timezone.now()
    by_sku: dict[str, dict[str, Any]] = {}
    log_entries: list[dict[str, Any]] = []
    snap_by_sku = snap_by_sku or {}

    def _ctx(sku: str, it: dict[str, Any] | None = None) -> dict[str, Any]:
        snap = snap_by_sku.get(sku)
        if it:
            delta = it.get("delta")
            if delta is None and snap:
                delta = snap.pending_replenish_delta
            old = it.get("old_avail")
            new = it.get("new_avail")
            return {
                "delta": int(delta) if delta is not None else None,
                "from_langex": int(old) if old is not None else _snap_pending_fields(snap).get("from_langex"),
                "to_langex": int(new) if new is not None else _snap_pending_fields(snap).get("to_langex"),
            }
        return _snap_pending_fields(snap)

    def _push_log(
        sku: str,
        *,
        status: str,
        message: str,
        it: dict[str, Any] | None = None,
        success_link_count: int | None = None,
    ) -> None:
        ctx = _ctx(sku, it)
        log_entries.append(
            {
                "local_sku": sku,
                "executed_at": now,
                "status": status,
                "message": message[:512],
                "delta": ctx.get("delta"),
                "from_langex": ctx.get("from_langex"),
                "to_langex": ctx.get("to_langex"),
                "success_link_count": success_link_count,
                "job_id": job_id,
                "dry_run": bool(dry_run),
            }
        )

    for sk in skipped_precheck:
        sku = str(sk.get("local_sku") or "").strip()
        if not sku or sku in cleared_skus:
            continue
        msg = str(sk.get("reason") or "")[:512]
        by_sku[sku] = {
            "pending_replenish_attempt_status": "skipped",
            "pending_replenish_attempt_msg": msg,
            "pending_replenish_attempt_at": now,
        }
        _push_log(sku, status="skipped", message=msg or "预检跳过")

    for it in items:
        sku = str(it.get("local_sku") or "").strip()
        if not sku:
            continue
        success_n = int(it.get("success_count") or 0)
        if sku in cleared_skus:
            if dry_run:
                status = "dry_ok"
                msg = f"演练成功：{success_n} 条链接（DRY_RUN 未改线上，待补标记保留）"
                by_sku[sku] = {
                    "pending_replenish_attempt_status": status,
                    "pending_replenish_attempt_msg": msg[:512],
                    "pending_replenish_attempt_at": now,
                }
            else:
                status = "success"
                msg = f"推送成功：{success_n} 条链接，已从待补清单移除"
            _push_log(
                sku,
                status=status,
                message=msg,
                it=it,
                success_link_count=success_n,
            )
            continue
        if dry_run:
            if it.get("ok") and success_n > 0:
                status = "dry_ok"
                msg = f"演练成功：{success_n} 条链接（DRY_RUN 未改线上，待补标记保留）"
            elif _replenish_item_is_partial(it):
                status = "partial"
                msg = _replenish_partial_attempt_message(it, dry_run=True)
            else:
                status = "failed"
                msg = str(it.get("error") or "推送失败或无可用链接")[:512]
        elif it.get("ok") and success_n > 0:
            continue
        elif _replenish_item_is_partial(it):
            status = "partial"
            msg = _replenish_partial_attempt_message(it, dry_run=False)
        else:
            status = "failed"
            msg = str(it.get("error") or "推送失败或无成功链接")[:512]
        by_sku[sku] = {
            "pending_replenish_attempt_status": status,
            "pending_replenish_attempt_msg": msg,
            "pending_replenish_attempt_at": now,
        }
        _push_log(
            sku,
            status=status,
            message=msg,
            it=it,
            success_link_count=success_n if success_n else None,
        )

    append_pending_replenish_attempt_logs(log_entries)

    updated = 0
    for sku, fields in by_sku.items():
        updated += StockSnapshot.objects.filter(local_sku=sku).update(**fields)
    return updated


def detect_langex_increases(
    stock: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """
    兼容旧调用：返回本次同步相对 DB langex 的安全增量（不含销量叠加）。

    新流程请用 mark_pending_replenish_from_langex_sync + apply_pending_replenish。
    """
    from oversell_app.models import StockSnapshot

    from .sku_alias import community_canonical

    if not stock:
        return []

    min_delta = max(1, int(getattr(cfg, "REPLENISH_MIN_DELTA", 1) or 1))
    keys = [str(s).strip() for s in stock.keys() if str(s).strip()]
    existing_rows = list(StockSnapshot.objects.filter(local_sku__in=keys))
    by_exact = {s.local_sku: s for s in existing_rows}
    by_ci = {s.local_sku.lower(): s for s in existing_rows}

    raw: list[dict[str, Any]] = []
    for sku_raw, info in stock.items():
        sku = str(sku_raw or "").strip()
        if not sku:
            continue
        new_avail = int((info or {}).get("avail") or 0)
        obj = by_exact.get(sku) or by_ci.get(sku.lower())
        if obj is None:
            continue
        old_raw = obj.langex_avail
        if old_raw is None:
            continue
        old_avail = int(old_raw)
        if new_avail <= 0 or new_avail <= old_avail:
            continue
        delta = new_avail - old_avail
        if delta < min_delta:
            continue
        raw.append(
            {
                "local_sku": sku,
                "old_avail": old_avail,
                "new_avail": new_avail,
                "delta": delta,
                "net_change": delta,
                "sold_since": 0,
                "canonical": community_canonical(sku),
            }
        )

    best: dict[str, dict[str, Any]] = {}
    for row in raw:
        ckey = str(row["canonical"])
        prev = best.get(ckey)
        if prev is None or int(row["delta"]) > int(prev["delta"]):
            best[ckey] = row
    return list(best.values())


def advance_replenish_watermarks(
    rows: list[dict[str, Any]],
    *,
    at: datetime | None = None,
) -> int:
    """补货成功后抬升水位到本次蓝舸 new_avail。"""
    from django.utils import timezone
    from oversell_app.models import StockSnapshot

    if not rows:
        return 0
    now = at or timezone.now()
    by_sku = {
        str(r.get("local_sku") or "").strip(): int(r.get("new_avail") or 0)
        for r in rows
        if str(r.get("local_sku") or "").strip()
    }
    if not by_sku:
        return 0
    objs = list(StockSnapshot.objects.filter(local_sku__in=list(by_sku.keys())))
    by_ci = {o.local_sku.lower(): o for o in objs}
    to_update: list = []
    for sku, new_avail in by_sku.items():
        obj = by_ci.get(sku.lower())
        if obj is None:
            continue
        obj.replenish_watermark = int(new_avail)
        obj.replenish_watermark_at = now
        to_update.append(obj)
    if to_update:
        StockSnapshot.objects.bulk_update(
            to_update,
            ["replenish_watermark", "replenish_watermark_at"],
            batch_size=max(100, int(cfg.DB_BULK_BATCH_SIZE)),
        )
    return len(to_update)


def replenish_listings_by_delta(
    local_sku: str,
    delta: int,
    *,
    dry_run: bool | None = None,
    old_avail: int | None = None,
    new_avail: int | None = None,
) -> dict[str, Any]:
    """
    给 local_sku（含共同体）关联的每条可解析链接：当前虚拟库存 + delta。
    TikTok API 为绝对值 SET，故先 GET 再 SET。
    """
    from .inventory_zero import _apply_inventory_updates, partition_listings_by_ids
    from .sku_links import fetch_listing_inventories, list_links_for_local_sku, save_inventory_cache

    if dry_run is None:
        dry_run = bool(cfg.DRY_RUN)

    sku = str(local_sku or "").strip()
    d = int(delta or 0)
    if not sku or d <= 0:
        return {
            "ok": False,
            "local_sku": sku,
            "delta": d,
            "error": "local_sku 或 delta 无效",
            "link_update_count": 0,
        }

    links = list_links_for_local_sku(sku)
    from .db import stock_avail_map
    from .link_guard import filter_links_for_plan
    from .link_guard_audit import log_cross_community_rejections
    from .combo_bundle import combo_link_status

    stock_map = stock_avail_map()

    links, rejected = filter_links_for_plan(sku, links)
    if rejected:
        log_cross_community_rejections(
            sku,
            rejected,
            action="replenish",
            dry_run=bool(dry_run),
        )
    if not links:
        return {
            "ok": True,
            "local_sku": sku,
            "delta": d,
            "old_avail": old_avail,
            "new_avail": new_avail,
            "dry_run": dry_run,
            "link_update_count": 0,
            "success_count": 0,
            "warning": "无关联链接",
            "details": [],
            "api_results": [],
        }

    complete, incomplete = partition_listings_by_ids(links)
    skipped: list[dict[str, Any]] = []
    for lk in incomplete:
        skipped.append(
            {
                "shop_id": lk.get("shop_id"),
                "seller_sku": lk.get("seller_sku"),
                "reason": "缺 product_id/sku_id",
            }
        )

    invs = fetch_listing_inventories(complete, persist=True) if complete else []
    inv_map: dict[tuple[str, str, str], dict[str, Any]] = {}
    for r in invs:
        key = (
            str(r.get("shop_id") or ""),
            str(r.get("product_id") or ""),
            str(r.get("sku_id") or ""),
        )
        inv_map[key] = r

    updates: list[dict[str, Any]] = []
    details: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()

    for lk in complete:
        sh = str(lk.get("shop_id") or "").strip()
        pid = str(lk.get("product_id") or "").strip()
        sid = str(lk.get("sku_id") or "").strip()
        key = (sh, pid, sid)
        if key in seen:
            continue
        seen.add(key)
        cst = combo_link_status(str(lk.get("seller_sku") or ""), stock_map)
        if cst.get("combo_blocked"):
            skipped.append(
                {
                    "shop_id": sh,
                    "product_id": pid,
                    "sku_id": sid,
                    "seller_sku": lk.get("seller_sku"),
                    "reason": "组合成员缺货，跳过补货（仅约束组合链接）",
                }
            )
            continue
        inv_row = inv_map.get(key) or {}
        if inv_row.get("skipped"):
            skipped.append(
                {
                    "shop_id": sh,
                    "product_id": pid,
                    "sku_id": sid,
                    "seller_sku": lk.get("seller_sku"),
                    "reason": inv_row.get("error") or "缺 product_id/sku_id",
                }
            )
            continue
        if not inv_row.get("ok") or inv_row.get("inventory") is None:
            skipped.append(
                {
                    "shop_id": sh,
                    "product_id": pid,
                    "sku_id": sid,
                    "seller_sku": lk.get("seller_sku"),
                    "reason": inv_row.get("error") or "无法读取当前虚拟库存",
                }
            )
            continue
        cur = int(inv_row["inventory"])
        new_qty = cur + d
        updates.append(
            {
                "shop_id": sh,
                "product_id": pid,
                "sku_id": sid,
                "quantity": new_qty,
                "seller_sku": lk.get("seller_sku"),
                "local_sku": sku,
                "qty_before": cur,
            }
        )
        details.append(
            {
                "shop_id": sh,
                "product_id": pid,
                "sku_id": sid,
                "seller_sku": lk.get("seller_sku"),
                "from": cur,
                "to": new_qty,
                "delta": d,
            }
        )

    api_results = (
        _apply_inventory_updates(
            updates,
            dry_run=dry_run,
            log_meta={
                "local_sku": sku,
                "action_code": "replenish",
                "trigger": "replenish",
            },
        )
        if updates
        else []
    )

    if not dry_run and updates:
        cache_rows = []
        for ar in api_results:
            if not (ar.get("ok") or ar.get("skipped")):
                continue
            sh = str(ar.get("shop_id") or "")
            pid = str(ar.get("product_id") or "")
            for sid, qty in zip(ar.get("skus") or [], ar.get("quantities") or []):
                cache_rows.append(
                    {
                        "shop_id": sh,
                        "product_id": pid,
                        "sku_id": str(sid),
                        "inventory": int(qty),
                        "error": str(ar.get("error") or ""),
                    }
                )
        if cache_rows:
            save_inventory_cache(cache_rows)

    hard_failed = [
        r for r in api_results if r.get("ok") is False and not r.get("skipped")
    ]
    ok_n = sum(1 for r in api_results if r.get("ok") is True)
    skip_api = [r for r in api_results if r.get("skipped")]

    partial_success = ok_n > 0 and len(hard_failed) > 0
    return {
        "ok": len(hard_failed) == 0,
        "partial_success": partial_success,
        "local_sku": sku,
        "delta": d,
        "old_avail": old_avail,
        "new_avail": new_avail,
        "dry_run": dry_run,
        "link_update_count": len(updates),
        "success_count": ok_n,
        "failed_api_count": len(hard_failed),
        "rejected_cross_community_count": len(rejected),
        "skipped_fetch_count": len(skipped),
        "skipped_api_count": len(skip_api),
        "error": (
            "; ".join(str(f.get("error")) for f in hard_failed[:10])
            if hard_failed
            else None
        ),
        "details": details[:100],
        "skipped": skipped[:50],
        "api_results": api_results,
    }


def _replenish_listing_fetch_workers(profile: str) -> int:
    if str(profile or "").strip().lower() == "pending_list":
        return max(
            1,
            int(getattr(cfg, "PENDING_LIST_REPLENISH_LISTING_FETCH_WORKERS", 2) or 2),
        )
    return max(1, int(getattr(cfg, "REPLENISH_LISTING_FETCH_WORKERS", 6) or 6))


def _replenish_product_apply_workers(profile: str) -> int:
    if str(profile or "").strip().lower() == "pending_list":
        return max(
            1,
            int(getattr(cfg, "PENDING_LIST_REPLENISH_PRODUCT_APPLY_WORKERS", 3) or 3),
        )
    return max(1, int(getattr(cfg, "REPLENISH_PRODUCT_APPLY_WORKERS", 6) or 6))


def _replenish_one_shop_jobs(
    shop_id: str,
    jobs: list[dict[str, Any]],
    *,
    dry_run: bool,
    should_cancel=None,
    concurrency_profile: str = "default",
) -> dict[str, Any]:
    """
    单店高效补货：
    1) 汇总本店全部链接，一次 GET（按商品去重）
    2) 算好全部绝对值更新，一次批量 SET（按商品打包）
    全程单店串行，不并行链接，避免单店限流。
    """
    from django.db import close_old_connections

    from .inventory_zero import _apply_inventory_updates
    from .sku_links import fetch_listing_inventories, save_inventory_cache

    close_old_connections()
    sh = str(shop_id or "").strip()
    cancelled = False

    def _stop() -> bool:
        try:
            return bool(should_cancel and should_cancel())
        except Exception:
            return False

    # (product_id, sku_id) -> meta；同链接多 SKU 任务取最大 delta
    link_meta: dict[tuple[str, str], dict[str, Any]] = {}
    all_links: list[dict[str, Any]] = []

    try:
        if _stop():
            return {"shop_id": sh, "partials": [], "cancelled": True}

        for job in jobs:
            if _stop():
                cancelled = True
                break
            sku = str(job.get("local_sku") or "").strip()
            delta = int(job.get("delta") or 0)
            if not sku or delta <= 0:
                continue
            for lk in list(job.get("links") or []):
                pid = str(lk.get("product_id") or "").strip()
                sid = str(lk.get("sku_id") or "").strip()
                if not pid or not sid:
                    continue
                key = (pid, sid)
                prev = link_meta.get(key)
                if prev is None or delta > int(prev.get("delta") or 0):
                    link_meta[key] = {
                        "local_sku": sku,
                        "delta": delta,
                        "old_avail": job.get("old_avail"),
                        "new_avail": job.get("new_avail"),
                        "seller_sku": lk.get("seller_sku"),
                        "product_id": pid,
                        "sku_id": sid,
                    }
                    all_links.append(
                        {
                            "shop_id": sh,
                            "product_id": pid,
                            "sku_id": sid,
                            "seller_sku": lk.get("seller_sku"),
                        }
                    )

        if cancelled or not link_meta:
            return {"shop_id": sh, "partials": [], "cancelled": cancelled}

        if _stop():
            return {"shop_id": sh, "partials": [], "cancelled": True}

        # 一次拉本店全部涉及商品的库存（已按店并发，店内读库存串行，避免 MySQL 连接爆炸）
        fetch_batch = None
        fetch_sleep = 0.0
        if str(concurrency_profile or "").strip().lower() == "pending_list":
            fetch_batch = max(
                20,
                int(
                    getattr(cfg, "PENDING_LIST_REPLENISH_FETCH_PRODUCT_BATCH", 80)
                    or 80
                ),
            )
            fetch_sleep = max(
                0.0,
                float(
                    getattr(cfg, "PENDING_LIST_REPLENISH_GET_PRODUCT_SLEEP_SEC", 0.25)
                    or 0
                ),
            )
        tiktok_global = 0
        if str(concurrency_profile or "").strip().lower() == "pending_list":
            tiktok_global = int(
                getattr(cfg, "PENDING_LIST_REPLENISH_TIKTOK_GET_PRODUCT_GLOBAL", 2) or 2
            )
        invs = fetch_listing_inventories(
            all_links,
            persist=True,
            max_workers=_replenish_listing_fetch_workers(concurrency_profile),
            product_batch_size=fetch_batch,
            inter_request_sleep=fetch_sleep,
            tiktok_get_product_global=tiktok_global,
        )
        if _stop():
            return {"shop_id": sh, "partials": [], "cancelled": True}

        inv_map = {
            (
                str(r.get("shop_id") or ""),
                str(r.get("product_id") or ""),
                str(r.get("sku_id") or ""),
            ): r
            for r in invs
        }

        updates: list[dict[str, Any]] = []
        # local_sku -> 聚合结果
        by_sku: dict[str, dict[str, Any]] = {}

        def _acc(sku: str, delta: int, old_a: Any, new_a: Any) -> dict[str, Any]:
            if sku not in by_sku:
                by_sku[sku] = {
                    "ok": True,
                    "local_sku": sku,
                    "shop_id": sh,
                    "delta": delta,
                    "old_avail": old_a,
                    "new_avail": new_a,
                    "link_update_count": 0,
                    "success_count": 0,
                    "skipped_fetch_count": 0,
                    "skipped_api_count": 0,
                    "error": None,
                    "details": [],
                    "skipped": [],
                    "api_results": [],
                }
            return by_sku[sku]

        for (pid, sid), meta in link_meta.items():
            sku = str(meta["local_sku"])
            delta = int(meta["delta"])
            acc = _acc(sku, delta, meta.get("old_avail"), meta.get("new_avail"))
            key = (sh, pid, sid)
            inv_row = inv_map.get(key) or {}
            if (
                inv_row.get("skipped")
                or not inv_row.get("ok")
                or inv_row.get("inventory") is None
            ):
                acc["skipped_fetch_count"] += 1
                acc["skipped"].append(
                    {
                        "shop_id": sh,
                        "product_id": pid,
                        "sku_id": sid,
                        "seller_sku": meta.get("seller_sku"),
                        "reason": inv_row.get("error") or "无法读取当前虚拟库存",
                    }
                )
                continue
            cur = int(inv_row["inventory"])
            new_qty = cur + delta
            updates.append(
                {
                    "shop_id": sh,
                    "product_id": pid,
                    "sku_id": sid,
                    "quantity": new_qty,
                    "_local_sku": sku,
                }
            )
            acc["details"].append(
                {
                    "shop_id": sh,
                    "product_id": pid,
                    "sku_id": sid,
                    "seller_sku": meta.get("seller_sku"),
                    "from": cur,
                    "to": new_qty,
                    "delta": delta,
                }
            )

        if _stop():
            return {
                "shop_id": sh,
                "partials": list(by_sku.values()),
                "cancelled": True,
            }

        # 一次批量写本店全部更新（底层按 product 打包）
        api_results = (
            _apply_inventory_updates(
                updates,
                dry_run=dry_run,
                shop_workers=1,
                product_workers_per_shop=_replenish_product_apply_workers(
                    concurrency_profile
                ),
                log_meta={
                    "local_sku": sku,
                    "action_code": "replenish",
                    "trigger": "replenish",
                },
            )
            if updates
            else []
        )

        # 回填每 SKU 的成功数
        ok_keys: set[tuple[str, str, str]] = set()
        for ar in api_results:
            sh2 = str(ar.get("shop_id") or "")
            pid = str(ar.get("product_id") or "")
            if ar.get("ok"):
                for sid in ar.get("skus") or []:
                    ok_keys.add((sh2, pid, str(sid)))
            elif ar.get("skipped"):
                for u in updates:
                    if u["product_id"] == pid:
                        acc = by_sku.get(str(u.get("_local_sku") or ""))
                        if acc:
                            acc["skipped_api_count"] += 1
            else:
                err = str(ar.get("error") or "更新失败")
                for u in updates:
                    if u["product_id"] == pid:
                        acc = by_sku.get(str(u.get("_local_sku") or ""))
                        if acc:
                            acc["ok"] = False
                            prev = acc.get("error")
                            acc["error"] = f"{prev}; {err}" if prev else err

        for u in updates:
            sku = str(u.get("_local_sku") or "")
            acc = by_sku.get(sku)
            if not acc:
                continue
            acc["link_update_count"] += 1
            key = (str(u["shop_id"]), str(u["product_id"]), str(u["sku_id"]))
            if key in ok_keys or dry_run:
                acc["success_count"] += 1
            acc["api_results"] = api_results

        if not dry_run and updates:
            cache_rows = []
            for ar in api_results:
                if not (ar.get("ok") or ar.get("skipped")):
                    continue
                for sid, qty in zip(ar.get("skus") or [], ar.get("quantities") or []):
                    cache_rows.append(
                        {
                            "shop_id": sh,
                            "product_id": str(ar.get("product_id") or ""),
                            "sku_id": str(sid),
                            "inventory": int(qty),
                            "error": str(ar.get("error") or ""),
                        }
                    )
            if cache_rows:
                save_inventory_cache(cache_rows)

        return {
            "shop_id": sh,
            "partials": list(by_sku.values()),
            "cancelled": False,
        }
    finally:
        close_old_connections()


def apply_langex_replenish(
    stock: dict[str, dict[str, Any]] | None = None,
    *,
    increases: list[dict[str, Any]] | None = None,
    dry_run: bool | None = None,
    verbose: bool = True,
    progress_callback=None,
    should_cancel=None,
    force: bool = False,
    concurrency_profile: str = "default",
) -> dict[str, Any]:
    """
    将增量推送到关联 TikTok 链接。

    - increases 显式传入时直接使用（待补货执行）
    - 否则 stock + detect_langex_increases（兼容旧调用，须 force=True）
    """
    from collections import defaultdict
    from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
    import threading

    from .rule_settings import ensure_runtime_config

    ensure_runtime_config()

    if increases is None:
        increases = detect_langex_increases(stock or {})
    if dry_run is None:
        dry_run = bool(cfg.DRY_RUN)
    auto_on = False

    def _emit(event: dict[str, Any]) -> None:
        if progress_callback:
            try:
                progress_callback(event)
            except Exception:
                pass

    summary: dict[str, Any] = {
        "increases_detected": len(increases),
        "auto_on": auto_on,
        "dry_run": dry_run,
        "force": bool(force),
        "sku_count": 0,
        "link_updates": 0,
        "success_skus": 0,
        "failed_skus": 0,
        "skipped": 0,
        "cancelled": False,
        "shop_workers": 0,
        "shop_count": 0,
        "items": [],
    }

    if not increases:
        if verbose:
            print("[oversell] 蓝舸补货检测：无 avail 增加")
        _emit({"done": 1, "total": 1, "message": "无库存增量，跳过补货"})
        return summary

    if verbose:
        preview = ", ".join(
            (
                f"{r['local_sku']}:{r['old_avail']}→{r['new_avail']}"
                f"(+{r['delta']}"
                f"|净{r.get('net_change', r['delta'])}"
                f"|销{r.get('sold_since', 0)})"
            )
            for r in increases[:15]
        )
        more = f" 等{len(increases)}个" if len(increases) > 15 else ""
        print(f"[oversell] 蓝舸补货检测：{len(increases)} 个 SKU 待补（{preview}{more}）")

    if not force:
        summary["skipped"] = 1
        if verbose:
            print("[oversell] 跳过 TikTok 加库存（请使用「执行待补货」）")
        _emit(
            {
                "done": 1,
                "total": 1,
                "message": "未启用补货推送，已跳过",
            }
        )
        return summary

    from .inventory_zero import partition_listings_by_ids
    from .sku_links import list_links_for_local_sku

    shop_jobs: dict[str, list[dict[str, Any]]] = defaultdict(list)
    incomplete_global: list[dict[str, Any]] = []
    for row in increases:
        sku = str(row["local_sku"])
        delta = int(row["delta"])
        links = list_links_for_local_sku(sku)
        complete, incomplete = partition_listings_by_ids(links)
        for lk in incomplete:
            incomplete_global.append(
                {
                    "local_sku": sku,
                    "shop_id": lk.get("shop_id"),
                    "seller_sku": lk.get("seller_sku"),
                    "reason": "缺 product_id/sku_id",
                }
            )
        by_shop: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for lk in complete:
            sid = str(lk.get("shop_id") or "").strip()
            if sid:
                by_shop[sid].append(lk)
        for sid, lks in by_shop.items():
            shop_jobs[sid].append(
                {
                    "local_sku": sku,
                    "delta": delta,
                    "old_avail": int(row["old_avail"]),
                    "new_avail": int(row["new_avail"]),
                    "links": lks,
                }
            )

    shops = sorted(shop_jobs.keys())
    prof = str(concurrency_profile or "default").strip().lower()
    plan = cfg.resolve_replenish_shop_workers(len(shops), profile=prof)
    workers = int(plan["workers"])
    summary["shop_workers"] = workers
    summary["shop_count"] = len(shops)
    summary["concurrency_profile"] = prof
    fetch_w = _replenish_listing_fetch_workers(prof)
    apply_w = _replenish_product_apply_workers(prof)

    if not shops:
        if verbose:
            print("[oversell] 补货：增量 SKU 均无可解析链接，跳过推送")
        _emit({"done": 1, "total": 1, "message": "无店铺可推送（链接缺 ID）"})
        return summary

    if verbose:
        db_top = (
            getattr(cfg, "PENDING_LIST_REPLENISH_SHOP_MAX_WORKERS", 8)
            if prof == "pending_list"
            else getattr(cfg, "REPLENISH_SHOP_MAX_WORKERS", 18)
        )
        print(
            f"[oversell] 手动补货按店并发（{prof}）：涉及 {len(shops)} 店，"
            f"并发={workers}（目标={plan['desired']} CPU顶={plan['cpu_cap']} "
            f"DB顶={db_top}）；"
            f"店内读={fetch_w} 写={apply_w}"
        )

    _emit(
        {
            "done": 0,
            "total": len(shops),
            "message": f"补货按店并发启动 {workers}/{len(shops)}…",
        }
    )

    by_sku: dict[str, dict[str, Any]] = {}
    for row in increases:
        sku = str(row["local_sku"])
        by_sku[sku] = {
            "ok": True,
            "local_sku": sku,
            "delta": int(row["delta"]),
            "old_avail": int(row["old_avail"]),
            "new_avail": int(row["new_avail"]),
            "dry_run": dry_run,
            "link_update_count": 0,
            "success_count": 0,
            "skipped_fetch_count": 0,
            "skipped_api_count": 0,
            "error": None,
            "details": [],
            "skipped": [],
            "api_results": [],
            "shops_touched": 0,
        }
    for inc in incomplete_global:
        sku = str(inc.get("local_sku") or "")
        if sku in by_sku:
            by_sku[sku]["skipped"].append(inc)
            by_sku[sku]["skipped_fetch_count"] += 1

    cancelled = False
    done_shops = 0
    cancel_flag = threading.Event()

    def _local_should_cancel() -> bool:
        if cancel_flag.is_set():
            return True
        try:
            if should_cancel and should_cancel():
                cancel_flag.set()
                return True
        except Exception:
            pass
        return False

    pending = list(shops)
    in_flight: dict[Any, str] = {}
    submitted = 0

    def _merge_shop_out(sh: str, shop_out: dict[str, Any]) -> None:
        if shop_out.get("cancelled"):
            cancel_flag.set()
        for partial in shop_out.get("partials") or []:
            sku = str(partial.get("local_sku") or "")
            acc = by_sku.get(sku)
            if acc is None:
                continue
            acc["shops_touched"] += 1
            acc["link_update_count"] += int(partial.get("link_update_count") or 0)
            acc["success_count"] += int(partial.get("success_count") or 0)
            acc["skipped_fetch_count"] += int(partial.get("skipped_fetch_count") or 0)
            acc["skipped_api_count"] += int(partial.get("skipped_api_count") or 0)
            acc["details"].extend(list(partial.get("details") or []))
            acc["skipped"].extend(list(partial.get("skipped") or []))
            acc["api_results"].extend(list(partial.get("api_results") or []))
            if not partial.get("ok"):
                acc["ok"] = False
                err = str(partial.get("error") or f"{sh} 失败")
                prev = acc.get("error")
                acc["error"] = f"{prev}; {err}" if prev else err

    with ThreadPoolExecutor(max_workers=workers) as pool:

        def _submit_available() -> None:
            nonlocal submitted
            while len(in_flight) < workers and pending and not cancel_flag.is_set():
                if _local_should_cancel():
                    pending.clear()
                    break
                sh = pending.pop(0)
                fut = pool.submit(
                    _replenish_one_shop_jobs,
                    sh,
                    shop_jobs[sh],
                    dry_run=dry_run,
                    should_cancel=_local_should_cancel,
                    concurrency_profile=prof,
                )
                in_flight[fut] = sh
                submitted += 1

        _submit_available()
        while in_flight:
            done_set, _ = wait(list(in_flight.keys()), return_when=FIRST_COMPLETED)
            for fut in done_set:
                sh = in_flight.pop(fut)
                done_shops += 1
                try:
                    shop_out = fut.result()
                except Exception as exc:
                    if verbose:
                        print(f"[oversell] 补货店铺 {sh} 异常: {exc}")
                    shop_out = {
                        "shop_id": sh,
                        "partials": [],
                        "cancelled": False,
                        "error": str(exc),
                    }
                    for job in shop_jobs.get(sh, []):
                        sku = str(job.get("local_sku") or "")
                        if sku in by_sku:
                            by_sku[sku]["ok"] = False
                            err = f"{sh}: {exc}"
                            prev = by_sku[sku].get("error")
                            by_sku[sku]["error"] = f"{prev}; {err}" if prev else err
                _merge_shop_out(sh, shop_out)
                try:
                    from django.db import close_old_connections

                    close_old_connections()
                except Exception:
                    pass

                if cancel_flag.is_set() or _local_should_cancel():
                    cancelled = True
                    pending.clear()
                    _emit(
                        {
                            "done": done_shops,
                            "total": len(shops),
                            "message": (
                                f"取消中：已停投递，等待在飞店铺结束"
                                f"（完成 {done_shops}/{submitted}，剩余在飞 {len(in_flight)}）"
                            ),
                            "current_shop_id": sh,
                        }
                    )
                else:
                    _emit(
                        {
                            "done": done_shops,
                            "total": len(shops),
                            "message": f"补货店铺 {done_shops}/{len(shops)}：{sh}",
                            "current_shop_id": sh,
                        }
                    )
                    _submit_available()

            if not cancelled:
                _submit_available()

    if cancel_flag.is_set():
        cancelled = True

    items = list(by_sku.values())
    for it in items:
        it["details"] = (it.get("details") or [])[:100]
        it["skipped"] = (it.get("skipped") or [])[:50]
        sc = int(it.get("success_count") or 0)
        it["partial_success"] = sc > 0 and not bool(it.get("ok"))

    ok_n = sum(1 for it in items if it.get("ok"))
    partial_n = sum(1 for it in items if it.get("partial_success"))
    fail_n = sum(
        1 for it in items if not it.get("ok") and not it.get("partial_success")
    )
    link_updates = sum(int(it.get("link_update_count") or 0) for it in items)
    batch_partial = partial_n > 0 or (ok_n > 0 and fail_n > 0)

    # 实改且未取消：对推送成功的 SKU 抬升补货水位（演练 DRY_RUN 不抬，可重试）
    advanced = 0
    budget_bumped = 0
    if not dry_run and not cancelled:
        to_advance = [
            {
                "local_sku": it["local_sku"],
                "new_avail": it.get("new_avail"),
                "delta": it.get("delta"),
            }
            for it in items
            if it.get("ok") and int(it.get("success_count") or 0) > 0
        ]
        advanced = advance_replenish_watermarks(to_advance)
        cleared_pending = clear_pending_replenish(
            [str(it["local_sku"]) for it in to_advance]
        )
        try:
            from .budget_guard import bump_oversell_budget_for_replenish

            budget_bumped = bump_oversell_budget_for_replenish(to_advance)
        except Exception as exc:
            if verbose:
                print(f"[oversell] 补货抬预算失败: {exc}")
        stockout_cleared = 0
        try:
            from .stockout import clear_stockout_for_replenish_rows

            stockout_cleared = clear_stockout_for_replenish_rows(to_advance)
        except Exception as exc:
            if verbose:
                print(f"[oversell] 补货解除断货中失败: {exc}")
    else:
        stockout_cleared = 0
        cleared_pending = 0

    summary.update(
        {
            "sku_count": len(items),
            "link_updates": link_updates,
            "success_skus": ok_n,
            "partial_skus": partial_n,
            "failed_skus": fail_n,
            "partial_success": batch_partial,
            "cancelled": cancelled,
            "watermarks_advanced": advanced,
            "pending_cleared": cleared_pending,
            "budgets_bumped": budget_bumped,
            "stockout_cleared": stockout_cleared,
            "items": items,
        }
    )
    if verbose:
        mode = "演练" if dry_run else "实改"
        print(
            f"[oversell] 蓝舸补货完成（{mode}）："
            f"成功 {ok_n}、部分 {partial_n}、失败 {fail_n} / {len(items)} SKU，"
            f"{len(shops)} 店并发={workers}，"
            f"合计尝试更新 {link_updates} 条链接"
            + (f"；水位抬升 {advanced}" if advanced else "")
            + (f"；预算累加 {budget_bumped}" if budget_bumped else "")
            + (f"；解除断货 {stockout_cleared}" if stockout_cleared else "")
            + (f"；清除待补 {cleared_pending}" if cleared_pending else "")
            + ("；已取消" if cancelled else "")
        )
    return summary


def _effective_pending_delta(
    *,
    stored_delta: int,
    pending_from: int,
    live_avail: int,
) -> int:
    """执行时重算推送增量：min(存库 delta, 实时蓝舸 − 待补基线)。"""
    incremental = max(0, int(live_avail) - int(pending_from))
    if incremental <= 0:
        return 0
    return min(max(0, int(stored_delta)), incremental)


def fetch_live_langex_avail_for_skus(
    local_skus: list[str],
    *,
    verbose: bool = True,
    progress_callback=None,
) -> dict[str, int]:
    """
    执行待补货前拉蓝舸实时 avail。
    蓝舸 API 仅支持全量分页，故全量拉取后按待补 SKU 过滤。
    """
    keys = [str(s).strip() for s in local_skus if str(s).strip()]
    if not keys:
        return {}

    if progress_callback:
        try:
            progress_callback(
                {
                    "phase": "fetch",
                    "done": 0,
                    "total": 1,
                    "message": f"拉取蓝舸实时库存（待补 {len(keys)} SKU）…",
                }
            )
        except Exception:
            pass

    from langex_open_api import (
        fetch_langex_avail_for_local_skus,
        resolve_langex_secret_file,
    )

    if verbose:
        secret_path = resolve_langex_secret_file()
        print(
            f"[oversell] 待补货拉蓝舸实时库存（密钥={secret_path}，"
            f"按 SKU 串行 {len(keys)} 个，filter.code）"
        )

    out = fetch_langex_avail_for_local_skus(keys, verbose=verbose)

    if progress_callback:
        try:
            progress_callback(
                {
                    "phase": "fetch",
                    "done": 1,
                    "total": 1,
                    "message": f"蓝舸实时库存就绪（匹配 {len(out)}/{len(keys)} SKU）",
                }
            )
        except Exception:
            pass

    if verbose:
        print(
            f"[oversell] 待补货执行前拉蓝舸实时库存："
            f"待补 {len(keys)} SKU，API 匹配 {len(out)}"
        )
    return out


def _resolve_live_langex_avail(sku: str, live_map: dict[str, int]) -> int | None:
    """返回实时 avail；SKU 不在 API 结果中则 None（由调用方按 0 处理）。"""
    needle = str(sku or "").strip()
    if not needle:
        return None
    if needle in live_map:
        return int(live_map[needle])
    low = needle.lower()
    for k, v in live_map.items():
        if str(k).lower() == low:
            return int(v)
    return None


def apply_pending_replenish(
    *,
    local_skus: list[str] | None = None,
    dry_run: bool | None = None,
    verbose: bool = True,
    progress_callback=None,
    should_cancel=None,
    refresh_live_langex: bool = True,
    job_id: int | None = None,
) -> dict[str, Any]:
    """
    仅对 DB 中 pending_replenish_delta>0 的 SKU 推 TikTok。

    执行前校验（2026-08 加固）：
    - 风险 A：默认拉蓝舸实时 avail，不用上次同步的 DB 库存做决策
    - 风险 B：delta = min(存库 delta, 实时 avail − pending_from)，无增量则跳过
    - 推送量 = min(存库 delta, 实时 − pending_from)；标记 to 仅作参考，略回落时收窄而非整 SKU 跳过
    """
    from oversell_app.models import StockSnapshot
    from .rule_settings import ensure_runtime_config

    # 须先加载门户「运行开关」DB 配置；Worker 进程内 cfg 默认常为 config.py 的 DRY_RUN=True
    ensure_runtime_config()
    effective_dry_run = bool(cfg.DRY_RUN) if dry_run is None else bool(dry_run)

    qs = StockSnapshot.objects.filter(pending_replenish_delta__gt=0)
    if local_skus:
        keys = [str(s).strip() for s in local_skus if str(s).strip()]
        qs = qs.filter(local_sku__in=keys)

    snaps = list(qs)
    snap_by_sku = {str(s.local_sku or "").strip(): s for s in snaps if str(s.local_sku or "").strip()}
    empty_summary: dict[str, Any] = {
        "increases_detected": 0,
        "sku_count": 0,
        "link_updates": 0,
        "success_skus": 0,
        "failed_skus": 0,
        "skipped_precheck": [],
        "pending_candidates": 0,
        "live_fetch": False,
        "delta_capped": 0,
    }
    if not snaps:
        if verbose:
            print("[oversell] 待补货执行：无 pending SKU")
        return {**empty_summary, "items": []}

    live_map: dict[str, int] = {}
    live_fetch_error: str | None = None
    if refresh_live_langex:
        try:
            live_map = fetch_live_langex_avail_for_skus(
                [str(s.local_sku or "") for s in snaps],
                verbose=verbose,
                progress_callback=progress_callback,
            )
        except Exception as exc:
            live_fetch_error = str(exc)
            if verbose:
                print(f"[oversell] 待补货拉实时蓝舸失败: {exc}")
    else:
        for snap in snaps:
            sku = str(snap.local_sku or "").strip()
            if sku:
                live_map[sku] = int(snap.langex_avail or 0)

    increases: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    delta_capped = 0

    for snap in snaps:
        sku = str(snap.local_sku or "").strip()
        stored_delta = int(snap.pending_replenish_delta or 0)
        pfrom = int(snap.pending_replenish_from or 0)
        pto = int(snap.pending_replenish_to or 0)
        db_cur = int(snap.langex_avail or 0)

        if not sku or stored_delta <= 0:
            continue

        if not is_replenish_eligible(pfrom, pto):
            skipped.append(
                {
                    "local_sku": sku,
                    "reason": replenish_ineligible_note(pfrom, pto),
                    "db_langex": db_cur,
                    "from_langex": pfrom,
                    "to_langex": pto,
                }
            )
            continue

        if live_fetch_error:
            skipped.append(
                {
                    "local_sku": sku,
                    "reason": f"拉取蓝舸实时库存失败，已跳过：{live_fetch_error}",
                    "db_langex": db_cur,
                }
            )
            continue

        live_raw = _resolve_live_langex_avail(sku, live_map)
        live_cur = int(live_raw) if live_raw is not None else 0

        if live_raw is None:
            skipped.append(
                {
                    "local_sku": sku,
                    "reason": "蓝舸 API 无此 SKU（视为无货），已跳过",
                    "db_langex": db_cur,
                    "live_langex": 0,
                }
            )
            continue

        if live_cur <= 0:
            skipped.append(
                {
                    "local_sku": sku,
                    "reason": "蓝舸实时库存为 0，已跳过",
                    "db_langex": db_cur,
                    "live_langex": live_cur,
                }
            )
            continue

        effective_delta = _effective_pending_delta(
            stored_delta=stored_delta,
            pending_from=pfrom,
            live_avail=live_cur,
        )
        if effective_delta <= 0:
            skipped.append(
                {
                    "local_sku": sku,
                    "reason": (
                        f"实时库存相对待补基线无增量"
                        f"（实时 {live_cur}，基线 {pfrom}）"
                    ),
                    "db_langex": db_cur,
                    "live_langex": live_cur,
                    "stored_delta": stored_delta,
                }
            )
            continue

        if pto > 0 and live_cur < pto and effective_delta < stored_delta:
            if verbose:
                print(
                    f"[oversell] 待补 {sku}：蓝舸略低于标记 "
                    f"({live_cur} < {pto})，推送量收窄 "
                    f"{stored_delta} → {effective_delta}"
                )

        if effective_delta < stored_delta:
            delta_capped += 1
            if verbose:
                print(
                    f"[oversell] 待补 {sku}：delta 重算 "
                    f"{stored_delta} → {effective_delta} "
                    f"(live={live_cur}, from={pfrom})"
                )

        row: dict[str, Any] = {
            "local_sku": sku,
            "old_avail": pfrom,
            "new_avail": live_cur,
            "delta": effective_delta,
            "net_change": effective_delta,
            "sold_since": 0,
            "stored_delta": stored_delta,
            "db_langex": db_cur,
            "live_langex": live_cur,
        }
        if db_cur != live_cur:
            row["langex_stale"] = True
        increases.append(row)

    if live_fetch_error and not increases:
        summary = dict(empty_summary)
        summary.update(
            {
                "ok": False,
                "error": live_fetch_error,
                "skipped_precheck": skipped,
                "pending_candidates": len(snaps),
                "live_fetch": True,
                "live_fetch_error": live_fetch_error,
                "dry_run": effective_dry_run,
            }
        )
        summary["attempts_recorded"] = record_pending_replenish_attempts(
            items=[],
            skipped_precheck=skipped,
            cleared_skus=set(),
            dry_run=effective_dry_run,
            job_id=job_id,
            snap_by_sku=snap_by_sku,
        )
        return summary

    if verbose:
        mode = "演练 DRY_RUN" if effective_dry_run else "实改 LIVE"
        print(f"[oversell] 待补货推送模式：{mode}（portal DRY_RUN={effective_dry_run}）")

    summary = apply_langex_replenish(
        increases=increases,
        dry_run=effective_dry_run,
        verbose=verbose,
        progress_callback=progress_callback,
        should_cancel=should_cancel,
        force=True,
        concurrency_profile="pending_list",
    )
    summary["skipped_precheck"] = skipped
    summary["pending_candidates"] = len(increases) + len(skipped)
    summary["live_fetch"] = bool(refresh_live_langex)
    summary["live_fetch_error"] = live_fetch_error
    summary["delta_capped"] = delta_capped

    resolved_dry = bool(summary.get("dry_run"))
    cleared_skus: set[str] = set()
    if not resolved_dry and not summary.get("cancelled"):
        for it in summary.get("items") or []:
            if it.get("ok") and int(it.get("success_count") or 0) > 0:
                cleared_skus.add(str(it["local_sku"]))
    summary["attempts_recorded"] = record_pending_replenish_attempts(
        items=list(summary.get("items") or []),
        skipped_precheck=skipped,
        cleared_skus=cleared_skus,
        dry_run=resolved_dry,
        job_id=job_id,
        snap_by_sku=snap_by_sku,
    )
    return summary
