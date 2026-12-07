"""断货清单：检测共同体库存从 >0 变为 ≤0，并提供列表/详情/待办计数。"""
from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from django.utils import timezone

from .db import get_cursor, set_cursor, stock_avail_map
from .sku_alias import CommunityIndex, community_avail_sum, community_members
from .sku_links import _AliasIndex, list_links_for_local_sku

CURSOR_KEY = "stock_zero_community_avail_snapshot"
MX_TZ = ZoneInfo("America/Mexico_City")


def _setup_django() -> None:
    import django

    django.setup()


def _mexico_today() -> date:
    return datetime.now(MX_TZ).date()


def _community_avail_map() -> dict[str, int]:
    idx = CommunityIndex()
    stock = stock_avail_map()
    seen: set[str] = set()
    out: dict[str, int] = {}
    for sku in stock:
        canon = idx.canonical(str(sku or "").strip())
        if not canon or canon in seen:
            continue
        seen.add(canon)
        out[canon] = int(community_avail_sum(canon, stock))
    return out


def _load_prior_map() -> dict[str, int]:
    raw = get_cursor(CURSOR_KEY, "") or ""
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            return {str(k): int(v or 0) for k, v in data.items()}
    except (TypeError, ValueError, json.JSONDecodeError):
        pass
    return {}


def _save_prior_map(data: dict[str, int]) -> None:
    set_cursor(CURSOR_KEY, json.dumps(data, ensure_ascii=False, sort_keys=True))


def detect_stock_zero_events(*, verbose: bool = False) -> dict[str, Any]:
    """
    对比上次快照与当前共同体 avail，写入 StockZeroEvent。
    首次运行仅建立基线，不产生事件。
    """
    _setup_django()
    from oversell_app.models import StockZeroEvent

    prior = _load_prior_map()
    current = _community_avail_map()
    now = timezone.now()
    today = _mexico_today()
    alias = _AliasIndex()

    created = 0
    closed = 0
    if prior:
        all_canons = set(prior) | set(current)
        for canon in all_canons:
            prev = int(prior.get(canon, current.get(canon, 0)))
            cur = int(current.get(canon, 0))
            if prev > 0 and cur <= 0:
                members = alias.members(canon)
                rep = members[0] if members else canon
                open_exists = StockZeroEvent.objects.filter(
                    canonical_sku=canon, is_open=True
                ).exists()
                if not open_exists:
                    StockZeroEvent.objects.create(
                        local_sku=rep,
                        canonical_sku=canon,
                        community_members=members,
                        prev_avail=prev,
                        current_avail=cur,
                        zeroed_at=now,
                        event_date=today,
                        is_open=True,
                        todo_seen=False,
                    )
                    created += 1
                    if verbose:
                        print(f"[stock_zero] NEW {canon} {prev}->{cur}")
            elif prev <= 0 and cur > 0:
                n = StockZeroEvent.objects.filter(
                    canonical_sku=canon, is_open=True
                ).update(is_open=False, restocked_at=now)
                closed += int(n or 0)
                if verbose and n:
                    print(f"[stock_zero] RESTOCK {canon} -> {cur}")

    _save_prior_map(current)
    return {
        "ok": True,
        "baseline_only": not bool(prior),
        "created": created,
        "closed": closed,
        "tracked_canons": len(current),
    }


def count_unseen_stock_zero_events() -> int:
    _setup_django()
    from oversell_app.models import StockZeroEvent

    return int(
        StockZeroEvent.objects.filter(is_open=True, todo_seen=False).count()
    )


def mark_stock_zero_events_seen(*, event_ids: list[int] | None = None) -> int:
    _setup_django()
    from oversell_app.models import StockZeroEvent

    qs = StockZeroEvent.objects.filter(is_open=True, todo_seen=False)
    if event_ids:
        qs = qs.filter(id__in=[int(x) for x in event_ids if int(x) > 0])
    return int(qs.update(todo_seen=True))


def mark_stock_zero_adjusted(local_sku: str) -> None:
    _setup_django()
    from oversell_app.models import StockZeroEvent

    idx = CommunityIndex()
    canon = idx.canonical(str(local_sku or "").strip())
    if not canon:
        return
    now = timezone.now()
    StockZeroEvent.objects.filter(
        canonical_sku=canon, is_open=True, adjusted_at__isnull=True
    ).update(adjusted_at=now)


def list_stock_zero_events(
    *,
    q: str = "",
    date_from: str = "",
    date_to: str = "",
    status: str = "",
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    _setup_django()
    from oversell_app.models import SkuMetrics, StockZeroEvent

    page = max(1, int(page or 1))
    page_size = min(max(1, int(page_size or 20)), 100)
    qs = StockZeroEvent.objects.all()
    q = str(q or "").strip()
    if q:
        qs = qs.filter(local_sku__icontains=q)
    df = str(date_from or "").strip()
    dt = str(date_to or "").strip()
    if df:
        qs = qs.filter(event_date__gte=df)
    if dt:
        qs = qs.filter(event_date__lte=dt)
    st = str(status or "").strip().lower()
    if st == "open":
        qs = qs.filter(is_open=True)
    elif st == "closed":
        qs = qs.filter(is_open=False)
    elif st == "unseen":
        qs = qs.filter(is_open=True, todo_seen=False)

    total = qs.count()
    rows = list(qs.order_by("-zeroed_at", "-id")[(page - 1) * page_size : page * page_size])
    skus = [r.local_sku for r in rows]
    metrics = {
        m.local_sku: m
        for m in SkuMetrics.objects.filter(local_sku__in=skus).only(
            "local_sku", "v", "days_left", "sales_tag"
        )
    }
    alias = _AliasIndex()
    stock_map = stock_avail_map()

    items: list[dict[str, Any]] = []
    for r in rows:
        m = metrics.get(r.local_sku)
        canon = str(r.canonical_sku or r.local_sku)
        items.append(
            {
                "id": r.id,
                "local_sku": r.local_sku,
                "canonical_sku": canon,
                "community_members": r.community_members or community_members(canon),
                "prev_avail": int(r.prev_avail or 0),
                "current_avail": int(
                    alias.community_avail(canon, stock_map)
                ),
                "zeroed_at": r.zeroed_at.isoformat() if r.zeroed_at else None,
                "event_date": r.event_date.isoformat() if r.event_date else None,
                "is_open": bool(r.is_open),
                "restocked_at": r.restocked_at.isoformat() if r.restocked_at else None,
                "adjusted_at": r.adjusted_at.isoformat() if r.adjusted_at else None,
                "todo_seen": bool(r.todo_seen),
                "v": float(m.v) if m and m.v is not None else None,
                "days_left": float(m.days_left)
                if m and m.days_left is not None
                else None,
                "sales_tag": (m.sales_tag if m else "") or "",
            }
        )

    total_pages = max(1, (total + page_size - 1) // page_size)
    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "unseen_open": count_unseen_stock_zero_events(),
    }


def stock_zero_event_detail(
    *,
    local_sku: str = "",
    event_id: int | None = None,
) -> dict[str, Any] | None:
    _setup_django()
    from oversell_app.models import StockZeroEvent

    row = None
    if event_id:
        row = StockZeroEvent.objects.filter(pk=int(event_id)).first()
    sku = str(local_sku or "").strip()
    if row is None and sku:
        row = (
            StockZeroEvent.objects.filter(local_sku__iexact=sku)
            .order_by("-zeroed_at")
            .first()
        )
    if row is None:
        return None

    sku = row.local_sku
    alias = _AliasIndex()
    stock_map = stock_avail_map()
    links = list_links_for_local_sku(sku, alias=alias)
    canon = str(row.canonical_sku or sku)
    return {
        "event": {
            "id": row.id,
            "local_sku": sku,
            "canonical_sku": canon,
            "community_members": row.community_members or community_members(canon),
            "prev_avail": int(row.prev_avail or 0),
            "current_avail": int(alias.community_avail(canon, stock_map)),
            "zeroed_at": row.zeroed_at.isoformat() if row.zeroed_at else None,
            "event_date": row.event_date.isoformat() if row.event_date else None,
            "is_open": bool(row.is_open),
            "adjusted_at": row.adjusted_at.isoformat() if row.adjusted_at else None,
        },
        "links": links,
        "listing_count": len(links),
    }
