"""库存调整逐链接日志：写入与查询。"""

from __future__ import annotations

import math
import uuid
from typing import Any


def _listing_key(shop_id: str, product_id: str, sku_id: str) -> tuple[str, str, str]:
    return (
        str(shop_id or "").strip(),
        str(product_id or "").strip(),
        str(sku_id or "").strip(),
    )


def _expand_api_result_rows(api_results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for ar in api_results:
        if not isinstance(ar, dict):
            continue
        sh = str(ar.get("shop_id") or "")
        pid = str(ar.get("product_id") or "")
        skus = [str(x) for x in (ar.get("skus") or []) if str(x or "").strip()]
        qtys = list(ar.get("quantities") or [])
        if not skus:
            sid = str(ar.get("sku_id") or "").strip()
            if sid:
                skus = [sid]
                qtys = qtys or [int(ar.get("quantity") or 0)]
        for i, sid in enumerate(skus):
            qty = int(qtys[i]) if i < len(qtys) else 0
            rows.append(
                {
                    "shop_id": sh,
                    "product_id": pid,
                    "sku_id": sid,
                    "qty_after": qty,
                    "ok": ar.get("ok"),
                    "skipped": ar.get("skipped"),
                    "error": str(ar.get("error") or ""),
                    "simulated": ar.get("simulated"),
                }
            )
    return rows


def _lookup_listing_meta(
    keys: set[tuple[str, str, str]],
) -> dict[tuple[str, str, str], dict[str, str]]:
    if not keys:
        return {}
    from oversell_app.models import ShopListingSku

    shop_ids = {k[0] for k in keys if k[0]}
    product_ids = {k[1] for k in keys if k[1]}
    sku_ids = {k[2] for k in keys if k[2]}
    if not shop_ids or not product_ids or not sku_ids:
        return {}

    out: dict[tuple[str, str, str], dict[str, str]] = {}
    qs = ShopListingSku.objects.filter(
        shop_id__in=list(shop_ids),
        product_id__in=list(product_ids),
        sku_id__in=list(sku_ids),
    ).values("shop_id", "product_id", "sku_id", "seller_sku", "local_sku")
    for row in qs:
        key = _listing_key(row["shop_id"], row["product_id"], row["sku_id"])
        if key in keys and key not in out:
            out[key] = {
                "seller_sku": str(row.get("seller_sku") or ""),
                "local_sku": str(row.get("local_sku") or ""),
            }
    return out


def _shop_name_map(shop_ids: set[str]) -> dict[str, str]:
    if not shop_ids:
        return {}
    from oversell_app.models import Shop

    return {
        str(s.shop_id): str(s.name or s.shop_id)
        for s in Shop.objects.filter(shop_id__in=list(shop_ids)).only("shop_id", "name")
    }


def persist_inventory_adjust_logs(
    updates: list[dict[str, Any]],
    api_results: list[dict[str, Any]],
    *,
    dry_run: bool,
    log_meta: dict[str, Any] | None = None,
) -> int:
    """将一次库存写入的逐链接结果落库。返回写入条数。"""
    meta = dict(log_meta or {})
    batch_id = str(meta.get("batch_id") or uuid.uuid4())
    default_local_sku = str(meta.get("local_sku") or "")

    update_index: dict[tuple[str, str, str], dict[str, Any]] = {}
    for u in updates or []:
        if not isinstance(u, dict):
            continue
        key = _listing_key(u.get("shop_id"), u.get("product_id"), u.get("sku_id"))
        if not key[0]:
            continue
        update_index[key] = u

    result_rows = _expand_api_result_rows(list(api_results or []))
    if not result_rows:
        return 0

    keys = {
        _listing_key(r["shop_id"], r["product_id"], r["sku_id"]) for r in result_rows
    }
    listing_meta = _lookup_listing_meta(keys)
    shop_names = _shop_name_map({k[0] for k in keys if k[0]})

    from oversell_app.models import InventoryAdjustLog

    rows: list[InventoryAdjustLog] = []
    for r in result_rows:
        key = _listing_key(r["shop_id"], r["product_id"], r["sku_id"])
        src = update_index.get(key) or {}
        meta_row = listing_meta.get(key) or {}
        local_sku = str(src.get("local_sku") or meta_row.get("local_sku") or default_local_sku)
        seller_sku = str(src.get("seller_sku") or meta_row.get("seller_sku") or "")
        qty_before = src.get("qty_before")
        if qty_before is None and src.get("from") is not None:
            try:
                qty_before = int(src["from"])
            except (TypeError, ValueError):
                qty_before = None
        ok_val = r.get("ok")
        skipped = bool(r.get("skipped"))
        ok = bool(ok_val) if ok_val is not None else (not skipped and not r.get("error"))
        rows.append(
            InventoryAdjustLog(
                batch_id=batch_id[:36],
                shop_id=key[0],
                shop_name=shop_names.get(key[0], key[0]),
                local_sku=local_sku[:128],
                seller_sku=seller_sku[:256],
                product_id=key[1][:64],
                sku_id=key[2][:64],
                qty_before=qty_before,
                qty_after=int(r.get("qty_after") or 0),
                dry_run=bool(dry_run or meta.get("dry_run")),
                ok=ok,
                skipped=skipped,
                error=str(r.get("error") or "")[:512],
                trigger=str(meta.get("trigger") or "")[:32],
                action_code=str(meta.get("action_code") or "")[:32],
                message_id=int(meta["message_id"]) if meta.get("message_id") else None,
                inventory_adjust_job_id=(
                    int(meta["inventory_adjust_job_id"])
                    if meta.get("inventory_adjust_job_id")
                    else None
                ),
                bulk_zero_job_id=(
                    int(meta["bulk_zero_job_id"]) if meta.get("bulk_zero_job_id") else None
                ),
                created_by=str(meta.get("created_by") or "")[:64],
                created_by_user_id=(
                    int(meta["created_by_user_id"])
                    if meta.get("created_by_user_id")
                    else None
                ),
            )
        )

    if not rows:
        return 0
    InventoryAdjustLog.objects.bulk_create(rows, batch_size=500)
    return len(rows)


INVENTORY_ADJUST_ACTION_CODES: dict[str, str] = {
    "replenish": "补货",
    "zero_one": "单SKU调零",
    "zero_empty": "批量调零",
    "allocate": "TopN分配+调零",
    "manual_one": "手动改库存",
    "bulk_set": "批量设库存",
}


def list_inventory_adjust_logs(
    *,
    shop_id: str = "",
    local_sku: str = "",
    seller_sku: str = "",
    product_id: str = "",
    action_kind: str = "",
    action_code: str = "",
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    from oversell_app.models import InventoryAdjustLog

    qs = InventoryAdjustLog.objects.all()
    shop_q = str(shop_id or "").strip()
    local_q = str(local_sku or "").strip()
    seller_q = str(seller_sku or "").strip()
    product_q = str(product_id or "").strip()
    kind = str(action_kind or "").strip().lower()
    code = str(action_code or "").strip()

    if shop_q:
        qs = qs.filter(shop_id=shop_q)
    if local_q:
        qs = qs.filter(local_sku__icontains=local_q)
    if seller_q:
        qs = qs.filter(seller_sku__icontains=seller_q)
    if product_q:
        qs = qs.filter(product_id__icontains=product_q)
    if code:
        qs = qs.filter(action_code=code)
    elif kind == "replenish":
        qs = qs.filter(action_code="replenish")
    elif kind == "zero":
        qs = qs.filter(action_code__in=["zero_one", "zero_empty", "allocate"])

    total = qs.count()
    page = max(1, int(page or 1))
    page_size = min(max(int(page_size or 20), 1), 100)
    total_pages = max(1, math.ceil(total / page_size)) if total else 1
    offset = (page - 1) * page_size
    rows = qs[offset : offset + page_size]

    items = [
        {
            "id": r.id,
            "shop_id": r.shop_id,
            "shop_name": r.shop_name or r.shop_id,
            "local_sku": r.local_sku,
            "seller_sku": r.seller_sku,
            "product_id": r.product_id,
            "sku_id": r.sku_id,
            "qty_before": r.qty_before,
            "qty_after": r.qty_after,
            "dry_run": r.dry_run,
            "ok": r.ok,
            "skipped": r.skipped,
            "error": r.error,
            "trigger": r.trigger,
            "action_code": r.action_code,
            "computed_at": r.computed_at.isoformat() if r.computed_at else None,
        }
        for r in rows
    ]
    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "action_codes": [
            {"code": k, "label": v} for k, v in INVENTORY_ADJUST_ACTION_CODES.items()
        ],
    }
