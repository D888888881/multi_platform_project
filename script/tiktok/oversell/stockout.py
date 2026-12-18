"""断货中：人工标记 → 最多自动调库存一次 → 静默；补货到货或人工取消后恢复。

并写 StockoutEpisode 开闭记录（运营看自己开启的，含被系统取消的）。
"""

from __future__ import annotations

from typing import Any

SYSTEM_CANCEL_NOTE = "系统因SKU补货取消断货状态"


def _setup_django() -> None:
    import django

    django.setup()


def _member_qs(local_sku: str):
    from django.db.models.functions import Lower
    from oversell_app.models import SkuMetrics

    from .sku_alias import community_canonical, community_members

    sku = str(local_sku or "").strip()
    members = [m for m in community_members(sku) if m] or ([sku] if sku else [])
    canon = community_canonical(sku) if sku else ""
    if not members:
        return SkuMetrics.objects.none(), [], canon
    qs = SkuMetrics.objects.filter(local_sku__in=members)
    if not qs.exists():
        lows = [m.lower() for m in members]
        qs = SkuMetrics.objects.annotate(_l=Lower("local_sku")).filter(_l__in=lows)
    return qs, members, canon


def _user_label(user: Any | None) -> tuple[str, str]:
    if user is None or not getattr(user, "is_authenticated", True):
        return "", ""
    username = str(getattr(user, "username", "") or "")
    display = ""
    try:
        from accounts.models import OperatorProfile

        prof = (
            OperatorProfile.objects.filter(user_id=getattr(user, "id", None))
            .only("display_name")
            .first()
        )
        display = str(getattr(prof, "display_name", "") or "").strip()
    except Exception:
        display = ""
    if not display:
        display = username
    return username, display


def get_stockout_state(local_sku: str) -> dict[str, Any]:
    """共同体任一成员为断货中 / 已调整，则整组视为该状态。"""
    _setup_django()
    qs, members, _canon = _member_qs(local_sku)
    rows = list(
        qs.values(
            "local_sku",
            "is_stockout",
            "stockout_adjusted",
            "stockout_set_at",
            "stockout_adjusted_at",
        )
    )
    is_stockout = any(bool(r.get("is_stockout")) for r in rows)
    adjusted = any(
        bool(r.get("is_stockout")) and bool(r.get("stockout_adjusted")) for r in rows
    )
    set_at = None
    adj_at = None
    for r in rows:
        if r.get("stockout_set_at") and (set_at is None or r["stockout_set_at"] > set_at):
            set_at = r["stockout_set_at"]
        if r.get("stockout_adjusted_at") and (
            adj_at is None or r["stockout_adjusted_at"] > adj_at
        ):
            adj_at = r["stockout_adjusted_at"]
    return {
        "local_sku": str(local_sku or "").strip(),
        "community_members": members,
        "is_stockout": is_stockout,
        "stockout_adjusted": adjusted,
        "stockout_set_at": set_at.isoformat() if set_at else None,
        "stockout_adjusted_at": adj_at.isoformat() if adj_at else None,
        "skip_oversell": bool(is_stockout and adjusted),
    }


def should_skip_oversell(local_sku: str) -> bool:
    """断货中且已完成一次库存调整 → 跳过防超卖动作与预算击穿。"""
    return bool(get_stockout_state(local_sku).get("skip_oversell"))


def _open_episodes_qs(canon: str, members: list[str]):
    from django.db.models import Q
    from oversell_app.models import StockoutEpisode

    keys = {str(canon or "").strip()} | {str(m).strip() for m in members if m}
    keys = {k for k in keys if k}
    if not keys:
        return StockoutEpisode.objects.none()
    q = Q(is_open=True)
    sku_q = Q()
    for k in keys:
        sku_q |= Q(canonical_sku__iexact=k) | Q(local_sku__iexact=k)
    return StockoutEpisode.objects.filter(q & sku_q)


def _create_open_episode(
    *,
    local_sku: str,
    canon: str,
    members: list[str],
    user: Any | None,
    at,
) -> Any:
    from oversell_app.models import StockoutEpisode

    username, display = _user_label(user)
    return StockoutEpisode.objects.create(
        local_sku=str(local_sku or "").strip() or canon,
        canonical_sku=canon or str(local_sku or "").strip(),
        community_members=list(members or []),
        opened_at=at,
        opened_by=user if getattr(user, "id", None) else None,
        opened_by_username=username,
        opened_by_display_name=display,
        is_open=True,
    )


def _close_open_episodes(
    *,
    canon: str,
    members: list[str],
    cancel_source: str,
    note: str,
    user: Any | None,
    at,
) -> int:
    from oversell_app.models import StockoutEpisode

    qs = _open_episodes_qs(canon, members)
    username, display = _user_label(user)
    n = 0
    for ep in qs.order_by("id"):
        ep.is_open = False
        ep.canceled_at = at
        ep.cancel_source = cancel_source
        ep.cancel_note = note
        if cancel_source == StockoutEpisode.CANCEL_USER:
            ep.canceled_by = user if getattr(user, "id", None) else None
            ep.canceled_by_username = username
            ep.canceled_by_display_name = display
        else:
            ep.canceled_by = None
            ep.canceled_by_username = "system"
            ep.canceled_by_display_name = "系统"
        ep.save(
            update_fields=[
                "is_open",
                "canceled_at",
                "cancel_source",
                "cancel_note",
                "canceled_by",
                "canceled_by_username",
                "canceled_by_display_name",
            ]
        )
        n += 1
    return n


def parse_stockout_sku_text(raw: str | list[str] | None) -> list[str]:
    """多行 / 逗号 / 空白分隔的 SKU 文本 → 去重保序列表。"""
    if isinstance(raw, list):
        parts = [str(x or "") for x in raw]
        text = "\n".join(parts)
    else:
        text = str(raw or "")
    for sep in (",", ";", "\t", "，", "；"):
        text = text.replace(sep, "\n")
    seen: set[str] = set()
    out: list[str] = []
    for line in text.splitlines():
        sku = line.strip()
        if not sku:
            continue
        # 同一行多个空格分隔
        for token in sku.split():
            key = token.strip()
            if not key or key in seen:
                continue
            seen.add(key)
            out.append(key)
    return out


def bulk_set_stockout(
    local_skus: list[str] | str,
    enabled: bool = True,
    *,
    user: Any | None = None,
) -> dict[str, Any]:
    """
    批量设置/取消断货中：逐个复用 set_stockout（共同体 + Episode 一致）。
    已是目标状态 → skipped；无 metrics → failed。
    """
    skus = parse_stockout_sku_text(local_skus)
    items: list[dict[str, Any]] = []
    ok_n = skip_n = fail_n = 0
    for sku in skus:
        state = get_stockout_state(sku)
        cur = bool(state.get("is_stockout"))
        if enabled and cur:
            skip_n += 1
            items.append(
                {
                    "local_sku": sku,
                    "ok": True,
                    "skipped": "already_stockout",
                    "is_stockout": True,
                    "community_members": state.get("community_members") or [],
                }
            )
            continue
        if (not enabled) and (not cur):
            skip_n += 1
            items.append(
                {
                    "local_sku": sku,
                    "ok": True,
                    "skipped": "not_stockout",
                    "is_stockout": False,
                    "community_members": state.get("community_members") or [],
                }
            )
            continue
        out = set_stockout(sku, enabled, user=user)
        if not out.get("ok"):
            fail_n += 1
            items.append(
                {
                    "local_sku": sku,
                    "ok": False,
                    "error": out.get("error") or "update failed",
                    "community_members": out.get("community_members") or [],
                }
            )
            continue
        ok_n += 1
        items.append({**out, "skipped": ""})
    return {
        "ok": fail_n == 0,
        "is_stockout": bool(enabled),
        "total": len(skus),
        "success_count": ok_n,
        "skipped_count": skip_n,
        "failed_count": fail_n,
        "items": items,
    }


def set_stockout(
    local_sku: str,
    enabled: bool,
    *,
    user: Any | None = None,
) -> dict[str, Any]:
    """人工标记 / 取消断货中（同步整共同体）。取消时同时清「已调整」。"""
    _setup_django()
    from django.utils import timezone
    from oversell_app.models import StockoutEpisode

    qs, members, canon = _member_qs(local_sku)
    if not qs.exists():
        return {"ok": False, "error": "sku metrics not found", "community_members": members}

    now = timezone.now()
    sku = str(local_sku or "").strip()
    already = any(bool(x) for x in qs.values_list("is_stockout", flat=True))

    if enabled:
        updated = qs.update(
            is_stockout=True,
            stockout_set_at=now,
            stockout_adjusted=False,
            stockout_adjusted_at=None,
            updated_at=now,
        )
        episode_id = None
        if not already:
            # 已有未关记录则不重复建
            if not _open_episodes_qs(canon, members).exists():
                ep = _create_open_episode(
                    local_sku=sku,
                    canon=canon or sku,
                    members=members,
                    user=user,
                    at=now,
                )
                episode_id = ep.id
        m = qs.filter(local_sku=sku).first() or qs.first()
        return {
            "ok": True,
            "local_sku": m.local_sku if m else sku,
            "community_members": members,
            "updated_count": int(updated),
            "is_stockout": True,
            "stockout_adjusted": False,
            "stockout_set_at": now.isoformat(),
            "stockout_adjusted_at": None,
            "episode_id": episode_id,
        }

    updated = qs.update(
        is_stockout=False,
        stockout_set_at=None,
        stockout_adjusted=False,
        stockout_adjusted_at=None,
        updated_at=now,
    )
    closed = _close_open_episodes(
        canon=canon or sku,
        members=members,
        cancel_source=StockoutEpisode.CANCEL_USER,
        note="用户手动取消断货状态",
        user=user,
        at=now,
    )
    m = qs.filter(local_sku=sku).first() or qs.first()
    return {
        "ok": True,
        "local_sku": m.local_sku if m else sku,
        "community_members": members,
        "updated_count": int(updated),
        "is_stockout": False,
        "stockout_adjusted": False,
        "stockout_set_at": None,
        "stockout_adjusted_at": None,
        "episodes_closed": closed,
    }


def mark_stockout_adjusted_if_needed(
    local_sku: str,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """LIVE 调库存成功后：若处于断货中且尚未调整，标记已调整。"""
    _setup_django()
    from django.utils import timezone

    if dry_run:
        return {"ok": False, "skipped": "dry_run"}
    state = get_stockout_state(local_sku)
    if not state.get("is_stockout"):
        return {"ok": False, "skipped": "not_stockout"}
    if state.get("stockout_adjusted"):
        return {"ok": True, "skipped": "already_adjusted", **state}

    qs, members, _canon = _member_qs(local_sku)
    now = timezone.now()
    updated = qs.filter(is_stockout=True).update(
        stockout_adjusted=True,
        stockout_adjusted_at=now,
        updated_at=now,
    )
    return {
        "ok": True,
        "local_sku": str(local_sku or "").strip(),
        "community_members": members,
        "updated_count": int(updated),
        "is_stockout": True,
        "stockout_adjusted": True,
        "stockout_adjusted_at": now.isoformat(),
    }


def clear_stockout_on_replenish(local_sku: str) -> dict[str, Any]:
    """补货成功（Δ>0）后解除断货中，并记系统取消流水。"""
    _setup_django()
    from django.utils import timezone
    from oversell_app.models import StockoutEpisode

    qs, members, canon = _member_qs(local_sku)
    sku = str(local_sku or "").strip()
    if not qs.exists():
        return {"ok": False, "skipped": "no_metrics", "community_members": members}

    now = timezone.now()
    updated = qs.filter(is_stockout=True).update(
        is_stockout=False,
        stockout_set_at=None,
        stockout_adjusted=False,
        stockout_adjusted_at=None,
        updated_at=now,
    )
    closed = 0
    if updated:
        closed = _close_open_episodes(
            canon=canon or sku,
            members=members,
            cancel_source=StockoutEpisode.CANCEL_SYSTEM,
            note=SYSTEM_CANCEL_NOTE,
            user=None,
            at=now,
        )
    return {
        "ok": True,
        "local_sku": sku,
        "community_members": members,
        "cleared": int(updated),
        "episodes_closed": closed,
    }


def clear_stockout_for_replenish_rows(rows: list[dict[str, Any]]) -> int:
    """补货成功列表批量解除断货中。"""
    n = 0
    for r in rows or []:
        sku = str(r.get("local_sku") or "").strip()
        try:
            delta = int(r.get("delta") or 0)
        except (TypeError, ValueError):
            delta = 0
        if not sku or delta <= 0:
            continue
        out = clear_stockout_on_replenish(sku)
        if int(out.get("cleared") or 0) > 0:
            n += 1
    return n


def serialize_episode(ep: Any) -> dict[str, Any]:
    from oversell_app.models import StockoutEpisode

    src = str(getattr(ep, "cancel_source", "") or "")
    if getattr(ep, "is_open", False):
        status = "open"
        status_label = "断货中"
    elif src == StockoutEpisode.CANCEL_SYSTEM:
        status = "canceled_system"
        status_label = "系统取消"
    elif src == StockoutEpisode.CANCEL_USER:
        status = "canceled_user"
        status_label = "用户取消"
    else:
        status = "closed"
        status_label = "已取消"

    return {
        "id": int(ep.id),
        "local_sku": ep.local_sku,
        "canonical_sku": ep.canonical_sku or ep.local_sku,
        "community_members": list(ep.community_members or []),
        "opened_at": ep.opened_at.isoformat() if ep.opened_at else None,
        "opened_by_user_id": getattr(ep, "opened_by_id", None),
        "opened_by_username": ep.opened_by_username or "",
        "opened_by_display_name": ep.opened_by_display_name
        or ep.opened_by_username
        or "",
        "canceled_at": ep.canceled_at.isoformat() if ep.canceled_at else None,
        "cancel_source": src,
        "cancel_source_label": status_label if not ep.is_open else "",
        "canceled_by_user_id": getattr(ep, "canceled_by_id", None),
        "canceled_by_username": ep.canceled_by_username or "",
        "canceled_by_display_name": ep.canceled_by_display_name
        or ep.canceled_by_username
        or "",
        "cancel_note": ep.cancel_note or "",
        "is_open": bool(ep.is_open),
        "status": status,
        "status_label": status_label,
    }


def list_stockout_episodes(
    *,
    viewer: Any,
    is_admin: bool,
    opened_by_user_id: int | None = None,
    local_sku: str = "",
    status: str = "",
    episode_id: int | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    """运营仅看自己开启的记录；超管看全部并可按开启人筛选。

    status: '' | open | canceled_user | canceled_system | canceled
    """
    _setup_django()
    from oversell_app.models import StockoutEpisode

    qs = StockoutEpisode.objects.all().order_by("-opened_at", "-id")
    if not is_admin:
        uid = getattr(viewer, "id", None)
        if not uid:
            qs = qs.none()
        else:
            qs = qs.filter(opened_by_id=uid)
    elif opened_by_user_id:
        qs = qs.filter(opened_by_id=int(opened_by_user_id))

    if episode_id:
        qs = qs.filter(pk=int(episode_id))

    sku = str(local_sku or "").strip()
    if sku:
        from django.db.models import Q

        qs = qs.filter(
            Q(local_sku__icontains=sku) | Q(canonical_sku__icontains=sku)
        )

    st = str(status or "").strip().lower()
    if st in {"open", "断货中"}:
        qs = qs.filter(is_open=True)
    elif st in {"canceled_user", "user", "用户取消"}:
        qs = qs.filter(is_open=False, cancel_source=StockoutEpisode.CANCEL_USER)
    elif st in {"canceled_system", "system", "系统取消"}:
        qs = qs.filter(is_open=False, cancel_source=StockoutEpisode.CANCEL_SYSTEM)
    elif st in {"canceled", "closed", "已取消"}:
        qs = qs.filter(is_open=False)

    total = qs.count()
    page = max(1, int(page or 1))
    page_size = min(max(int(page_size or 20), 1), 100)
    total_pages = max(1, (total + page_size - 1) // page_size) if total else 1
    if page > total_pages:
        page = total_pages
    offset = (page - 1) * page_size
    rows = list(qs[offset : offset + page_size])
    return {
        "items": [serialize_episode(ep) for ep in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "is_admin": bool(is_admin),
        "status": st,
    }
