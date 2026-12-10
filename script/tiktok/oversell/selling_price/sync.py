"""飞书 / 上传 → 限价表 & 物流批次同步。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from django.utils import timezone

from oversell_app.models import (
    SellingPriceSyncState,
    SkuLogisticsShipment,
    SkuSellingPriceLimit,
)

from . import config as sp_cfg
from .feishu_sheets import FeishuSheetsError, fetch_sheet_values
from .util import (
    add_months,
    cell,
    map_headers,
    normalize_sku,
    parse_date,
    parse_float,
    parse_int,
    row_hash,
)


def _touch_state(key: str, **fields: Any) -> SellingPriceSyncState:
    obj, _ = SellingPriceSyncState.objects.get_or_create(source_key=key)
    for k, v in fields.items():
        setattr(obj, k, v)
    obj.updated_at = timezone.now()
    obj.save()
    return obj


def _parse_price_rows(values: list[list[Any]]) -> list[dict[str, Any]]:
    if not values:
        return []
    header = values[0]
    col = map_headers(header, sp_cfg.PRICE_HEADER_ALIASES)
    if "selling_price_mxn" not in col and "multi_sku" not in col:
        # 尝试第二行作表头
        if len(values) > 1:
            header = values[1]
            col = map_headers(header, sp_cfg.PRICE_HEADER_ALIASES)
            data_rows = values[2:]
        else:
            data_rows = values[1:]
    else:
        data_rows = values[1:]

    rows: list[dict[str, Any]] = []
    for raw in data_rows:
        if not raw or not any(str(x or "").strip() for x in raw):
            continue
        multi = str(cell(raw, col.get("multi_sku")) or "").strip()
        tk = str(cell(raw, col.get("tk_sku")) or "").strip()
        local = normalize_sku(multi) or normalize_sku(tk)
        if not local:
            continue
        price = parse_float(cell(raw, col.get("selling_price_mxn")))
        rows.append(
            {
                "local_sku": local,
                "multi_sku": multi or local,
                "tk_sku": tk,
                "supplier_sku": str(cell(raw, col.get("supplier_sku")) or "").strip(),
                "product_name": str(cell(raw, col.get("product_name")) or "").strip()[:512],
                "project_group": str(cell(raw, col.get("project_group")) or "").strip()[:64],
                "status": str(cell(raw, col.get("status")) or "").strip()[:64],
                "in_transit_qty": parse_int(cell(raw, col.get("in_transit_qty"))),
                "selling_price_mxn": price,
                "cost_cny": parse_float(cell(raw, col.get("cost_cny"))),
            }
        )
    return rows


def _upsert_price_rows(
    rows: list[dict[str, Any]],
    *,
    source: str,
    updated_by: str = "system",
) -> dict[str, int]:
    now = timezone.now()
    upserted = 0
    skipped = 0
    for row in rows:
        local = row["local_sku"]
        h = row_hash(
            [
                row.get("multi_sku"),
                row.get("tk_sku"),
                row.get("selling_price_mxn"),
                row.get("product_name"),
                row.get("project_group"),
                row.get("status"),
                row.get("in_transit_qty"),
                row.get("cost_cny"),
            ]
        )
        obj = SkuSellingPriceLimit.objects.filter(pk=local).first()
        if obj and obj.row_hash == h and obj.source != SkuSellingPriceLimit.SOURCE_PORTAL:
            skipped += 1
            continue
        if obj is None:
            obj = SkuSellingPriceLimit(local_sku=local)
        # 门户手工价不被飞书覆盖
        if (
            obj.pk
            and obj.source == SkuSellingPriceLimit.SOURCE_PORTAL
            and source == SkuSellingPriceLimit.SOURCE_FEISHU
        ):
            skipped += 1
            continue
        old_price = obj.selling_price_mxn
        new_price = row.get("selling_price_mxn")
        price_changed = False
        if new_price is not None:
            try:
                new_f = float(new_price)
            except (TypeError, ValueError):
                new_f = None
            if new_f is not None:
                if old_price is None or abs(float(old_price) - new_f) > 1e-6:
                    price_changed = True
                obj.selling_price_mxn = new_f
        obj.multi_sku = row.get("multi_sku") or local
        obj.tk_sku = row.get("tk_sku") or ""
        obj.supplier_sku = row.get("supplier_sku") or ""
        obj.product_name = row.get("product_name") or ""
        obj.project_group = row.get("project_group") or ""
        obj.status = row.get("status") or ""
        obj.in_transit_qty = row.get("in_transit_qty")
        obj.cost_cny = row.get("cost_cny")
        obj.source = source
        obj.row_hash = h
        obj.synced_at = now
        if price_changed:
            obj.price_changed_at = now
        obj.updated_by = updated_by
        obj.updated_at = now
        obj.save()
        upserted += 1
    return {"upserted": upserted, "skipped": skipped, "parsed": len(rows)}


def sync_price_from_feishu(*, updated_by: str = "system") -> dict[str, Any]:
    key = SellingPriceSyncState.KEY_PRICE
    _touch_state(
        key,
        spreadsheet_token=sp_cfg.PRICE_SPREADSHEET_TOKEN,
        sheet_id=sp_cfg.PRICE_SHEET_ID,
        last_started_at=timezone.now(),
        last_error="",
    )
    try:
        values = fetch_sheet_values(
            sp_cfg.PRICE_SPREADSHEET_TOKEN,
            sp_cfg.PRICE_SHEET_ID,
        )
        rows = _parse_price_rows(values)
        stats = _upsert_price_rows(
            rows,
            source=SkuSellingPriceLimit.SOURCE_FEISHU,
            updated_by=updated_by,
        )
        _touch_state(
            key,
            last_ok=True,
            last_finished_at=timezone.now(),
            last_row_count=len(values),
            last_upserted=stats["upserted"],
            last_error="",
            last_stats=stats,
        )
        return {"ok": True, "source": "feishu", **stats}
    except Exception as exc:
        _touch_state(
            key,
            last_ok=False,
            last_finished_at=timezone.now(),
            last_error=str(exc)[:1000],
        )
        return {"ok": False, "source": "feishu", "error": str(exc)}


def sync_price_from_rows(
    values: list[list[Any]],
    *,
    updated_by: str = "upload",
) -> dict[str, Any]:
    key = SellingPriceSyncState.KEY_PRICE
    _touch_state(key, last_started_at=timezone.now(), last_error="")
    try:
        rows = _parse_price_rows(values)
        stats = _upsert_price_rows(
            rows,
            source=SkuSellingPriceLimit.SOURCE_UPLOAD,
            updated_by=updated_by,
        )
        _touch_state(
            key,
            last_ok=True,
            last_finished_at=timezone.now(),
            last_row_count=len(values),
            last_upserted=stats["upserted"],
            last_error="",
            last_stats={**stats, "via": "upload"},
        )
        return {"ok": True, "source": "upload", **stats}
    except Exception as exc:
        _touch_state(
            key,
            last_ok=False,
            last_finished_at=timezone.now(),
            last_error=str(exc)[:1000],
        )
        return {"ok": False, "source": "upload", "error": str(exc)}


def _parse_logistics_rows(values: list[list[Any]]) -> list[dict[str, Any]]:
    if not values:
        return []
    header = values[0]
    col = map_headers(header, sp_cfg.LOGISTICS_HEADER_ALIASES)
    data_rows = values[1:]
    if "raw_sku" not in col and "depart_at" not in col and len(values) > 1:
        header = values[1]
        col = map_headers(header, sp_cfg.LOGISTICS_HEADER_ALIASES)
        data_rows = values[2:]

    months = max(1, int(sp_cfg.ETA_MONTHS))
    rows: list[dict[str, Any]] = []
    for i, raw in enumerate(data_rows):
        if not raw or not any(str(x or "").strip() for x in raw):
            continue
        raw_sku = str(cell(raw, col.get("raw_sku")) or "").strip()
        if not raw_sku:
            continue
        local = normalize_sku(raw_sku)
        depart = parse_date(cell(raw, col.get("depart_at"))) or parse_date(
            cell(raw, col.get("batch_date"))
        )
        eta_sheet = parse_date(cell(raw, col.get("eta_from_sheet")))
        eta = eta_sheet
        eta_default = False
        if eta is None and depart is not None:
            eta = add_months(depart, months)
            eta_default = True
        elif eta is not None:
            eta_default = False
        batch = parse_date(cell(raw, col.get("batch_date")))
        key = row_hash([raw_sku, depart, batch, i, cell(raw, col.get("qty"))])
        rows.append(
            {
                "feishu_row_key": key,
                "local_sku": local,
                "raw_sku": raw_sku,
                "product_name": str(cell(raw, col.get("product_name")) or "").strip()[:512],
                "batch_date": batch,
                "depart_at": depart,
                "eta_at": eta,
                "eta_from_sheet": eta_sheet,
                "eta_is_default": eta_default,
                "qty": parse_float(cell(raw, col.get("qty"))),
                "piece_qty": parse_float(cell(raw, col.get("piece_qty"))),
                "weight_kg": parse_float(cell(raw, col.get("weight_kg"))),
                "volume_m3": parse_float(cell(raw, col.get("volume_m3"))),
                "remark": str(cell(raw, col.get("remark")) or "").strip()[:512],
            }
        )
    return rows


def _upsert_logistics_rows(rows: list[dict[str, Any]], *, source: str) -> dict[str, int]:
    now = timezone.now()
    upserted = 0
    sku_set: set[str] = set()
    for row in rows:
        key = row["feishu_row_key"]
        obj = SkuLogisticsShipment.objects.filter(feishu_row_key=key).first()
        if obj is None:
            obj = SkuLogisticsShipment(feishu_row_key=key)
        for field in (
            "local_sku",
            "raw_sku",
            "product_name",
            "batch_date",
            "depart_at",
            "eta_at",
            "eta_from_sheet",
            "eta_is_default",
            "qty",
            "piece_qty",
            "weight_kg",
            "volume_m3",
            "remark",
        ):
            setattr(obj, field, row.get(field))
        obj.source = source
        obj.synced_at = now
        obj.updated_at = now
        obj.save()
        upserted += 1
        if row.get("local_sku"):
            sku_set.add(str(row["local_sku"]))
    return {
        "upserted": upserted,
        "parsed": len(rows),
        "batch_rows": len(rows),
        "unique_skus": len(sku_set),
    }


def sync_logistics_from_feishu() -> dict[str, Any]:
    key = SellingPriceSyncState.KEY_LOGISTICS
    _touch_state(
        key,
        spreadsheet_token=sp_cfg.LOGISTICS_SPREADSHEET_TOKEN,
        sheet_id=sp_cfg.LOGISTICS_SHEET_ID,
        last_started_at=timezone.now(),
        last_error="",
    )
    try:
        values = fetch_sheet_values(
            sp_cfg.LOGISTICS_SPREADSHEET_TOKEN,
            sp_cfg.LOGISTICS_SHEET_ID,
            max_cols="BZ",
        )
        rows = _parse_logistics_rows(values)
        stats = _upsert_logistics_rows(rows, source="feishu")
        _touch_state(
            key,
            last_ok=True,
            last_finished_at=timezone.now(),
            last_row_count=len(values),
            last_upserted=stats["upserted"],
            last_error="",
            last_stats=stats,
        )
        return {"ok": True, "source": "feishu", **stats}
    except Exception as exc:
        _touch_state(
            key,
            last_ok=False,
            last_finished_at=timezone.now(),
            last_error=str(exc)[:1000],
        )
        return {"ok": False, "source": "feishu", "error": str(exc)}


def sync_logistics_from_rows(values: list[list[Any]]) -> dict[str, Any]:
    key = SellingPriceSyncState.KEY_LOGISTICS
    _touch_state(key, last_started_at=timezone.now(), last_error="")
    try:
        rows = _parse_logistics_rows(values)
        stats = _upsert_logistics_rows(rows, source="upload")
        _touch_state(
            key,
            last_ok=True,
            last_finished_at=timezone.now(),
            last_row_count=len(values),
            last_upserted=stats["upserted"],
            last_error="",
            last_stats={**stats, "via": "upload"},
        )
        return {"ok": True, "source": "upload", **stats}
    except Exception as exc:
        _touch_state(
            key,
            last_ok=False,
            last_finished_at=timezone.now(),
            last_error=str(exc)[:1000],
        )
        return {"ok": False, "source": "upload", "error": str(exc)}


def sync_all(*, updated_by: str = "system") -> dict[str, Any]:
    price = sync_price_from_feishu(updated_by=updated_by)
    logistics = sync_logistics_from_feishu()
    return {
        "ok": bool(price.get("ok")) and bool(logistics.get("ok")),
        "price": price,
        "logistics": logistics,
        "synced_at": datetime.now().isoformat(timespec="seconds"),
    }
