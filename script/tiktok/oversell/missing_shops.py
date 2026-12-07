"""SKU 未上架店铺检查：绑定店差集 + 原因判定（周转 / 刚到货 / 运营遗漏）。"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

_ORDER_DIR = Path(__file__).resolve().parent.parent
_PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(_ORDER_DIR) not in sys.path:
    sys.path.insert(0, str(_ORDER_DIR))
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "multi_platform_project.settings")

from .sku_links import (
    _AliasIndex,
    _setup_django,
    normalize_shop_team_filter,
    resolve_listing_shop_scope,
    shop_team_label,
)

REASON_TURNOVER = "该SKU库存周转小于5天"
REASON_ARRIVAL = "该SKU到货小于5天"
REASON_OPS_MISS = "运营遗漏未上架"

_TURNOVER_DAYS_THRESHOLD = 5.0
_ARRIVAL_DAYS_THRESHOLD = 5


def _missing_reason(
    *,
    days_left: float | None,
    pending_from: int | None,
    pending_at,
    now,
) -> dict[str, Any]:
    """按优先级给出未上架原因（整 SKU 共用一条）。"""
    if days_left is not None and float(days_left) < _TURNOVER_DAYS_THRESHOLD:
        return {
            "reason_code": "turnover_lt_5",
            "reason": REASON_TURNOVER,
            "days_left": float(days_left),
            "is_new_arrival": pending_from == 0,
            "arrival_age_days": None,
        }

    is_new_arrival = pending_from == 0
    arrival_age_days: float | None = None
    if is_new_arrival and pending_at is not None:
        try:
            delta = now - pending_at
            arrival_age_days = max(0.0, float(delta.total_seconds()) / 86400.0)
        except Exception:
            arrival_age_days = None
        if arrival_age_days is not None and arrival_age_days < _ARRIVAL_DAYS_THRESHOLD:
            return {
                "reason_code": "arrival_lt_5",
                "reason": REASON_ARRIVAL,
                "days_left": float(days_left) if days_left is not None else None,
                "is_new_arrival": True,
                "arrival_age_days": round(arrival_age_days, 2),
            }

    return {
        "reason_code": "ops_miss",
        "reason": REASON_OPS_MISS,
        "days_left": float(days_left) if days_left is not None else None,
        "is_new_arrival": is_new_arrival,
        "arrival_age_days": (
            round(arrival_age_days, 2) if arrival_age_days is not None else None
        ),
    }


def get_sku_missing_shops(
    local_sku: str,
    *,
    team: str = "",
    allowed_shop_ids: set[str] | list[str] | None = None,
) -> dict[str, Any]:
    """单 SKU：系统绑定店 − 商品目录已上架店 = 未上架店列表。"""
    _setup_django()
    from django.utils import timezone
    from oversell_app.models import Shop, ShopListingSku, SkuMetrics, StockSnapshot

    from .db import stock_avail_map

    sku = str(local_sku or "").strip()
    if not sku:
        return {"ok": False, "error": "local_sku 必填"}

    team_n = normalize_shop_team_filter(team)
    scope = resolve_listing_shop_scope(
        team=team_n,
        allowed_shop_ids=allowed_shop_ids,
    )

    qs = Shop.objects.filter(enabled=True, platform="tiktok").order_by("shop_id")
    if scope is not None:
        qs = qs.filter(shop_id__in=list(scope))
    bound_rows = list(qs.values("shop_id", "name", "team"))
    bound_ids = {str(r["shop_id"]).strip() for r in bound_rows if r.get("shop_id")}

    alias = _AliasIndex()
    members = list(alias.members(sku))
    canon = alias.canonical(sku) or sku
    stock_map = stock_avail_map()
    community_avail = int(alias.community_avail(sku, stock_map))
    actionable = community_avail > 0

    listed_ids: set[str] = set()
    if members and bound_ids:
        listed_qs = (
            ShopListingSku.objects.filter(
                local_sku__in=members,
                is_active=True,
                product_status__iexact="ACTIVATE",
                shop_id__in=list(bound_ids),
            )
            .exclude(product_id="")
            .exclude(sku_id="")
            .values_list("shop_id", flat=True)
            .distinct()
        )
        listed_ids = {str(x).strip() for x in listed_qs if str(x or "").strip()}

    missing_ids = sorted(bound_ids - listed_ids)

    metrics = None
    for cand in (sku, canon, *members):
        m = SkuMetrics.objects.filter(local_sku=cand).first()
        if m is not None:
            metrics = m
            break

    snap = StockSnapshot.objects.filter(local_sku=sku).first()
    if snap is None and canon != sku:
        snap = StockSnapshot.objects.filter(local_sku=canon).first()

    days_left = None
    if metrics is not None and metrics.days_left is not None:
        try:
            days_left = float(metrics.days_left)
        except (TypeError, ValueError):
            days_left = None

    pending_from = None
    pending_at = None
    if snap is not None:
        if snap.pending_replenish_from is not None:
            try:
                pending_from = int(snap.pending_replenish_from)
            except (TypeError, ValueError):
                pending_from = None
        pending_at = snap.pending_replenish_at

    now = timezone.now()
    reason_info = _missing_reason(
        days_left=days_left,
        pending_from=pending_from,
        pending_at=pending_at,
        now=now,
    )

    shop_by_id = {str(r["shop_id"]).strip(): r for r in bound_rows}
    missing_items: list[dict[str, Any]] = []
    for sid in missing_ids:
        row = shop_by_id.get(sid) or {}
        team_code = str(row.get("team") or "").strip()
        missing_items.append(
            {
                "shop_id": sid,
                "shop_name": str(row.get("name") or "").strip(),
                "team": team_code,
                "team_label": dict(Shop.TEAM_CHOICES).get(team_code, "") or "—",
                "reason_code": reason_info["reason_code"],
                "reason": reason_info["reason"],
            }
        )

    return {
        "ok": True,
        "local_sku": sku,
        "canonical_sku": canon,
        "community_members": members,
        "community_avail": community_avail,
        "actionable": actionable,
        "team": team_n,
        "team_label": shop_team_label(team_n),
        "bound_shop_count": len(bound_ids),
        "listed_shop_count": len(listed_ids & bound_ids),
        "missing_shop_count": len(missing_items),
        "days_left": reason_info.get("days_left"),
        "is_new_arrival": bool(reason_info.get("is_new_arrival")),
        "arrival_age_days": reason_info.get("arrival_age_days"),
        "pending_replenish_from": pending_from,
        "pending_replenish_at": (
            pending_at.isoformat() if pending_at is not None else None
        ),
        "reason_code": reason_info["reason_code"],
        "reason": reason_info["reason"],
        "missing_shops": missing_items,
    }
