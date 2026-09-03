"""多仓 SKU 主数据：蓝舸 / 芯宏 / 领星 Open API 同步 + 门户产品管理。"""

from __future__ import annotations

from typing import Any

_weight_maps_cache: dict[str, float] | None = None

SOURCE_LABEL_LANGEX = "蓝舸"
SOURCE_LABEL_MANUAL = "手工"
SOURCE_LEGACY_LANGEX = "langex_api"


def invalidate_weight_cache() -> None:
    global _weight_maps_cache
    _weight_maps_cache = None
    try:
        from profit.cost_catalog import invalidate_product_manage_cache

        invalidate_product_manage_cache()
    except Exception:
        pass
    try:
        import tk_profit_calc as calc

        calc._weight_cache = None  # noqa: SLF001
    except Exception:
        pass


def _norm_source_token(raw: str) -> str:
    t = str(raw or "").strip()
    if not t:
        return ""
    if t in (SOURCE_LEGACY_LANGEX, "langex"):
        return SOURCE_LABEL_LANGEX
    if t in ("xinhong", "xinhong_api"):
        return "芯宏"
    if t == "manual":
        return SOURCE_LABEL_MANUAL
    return t


def merge_warehouse_sources(existing: str | None, *labels: str) -> str:
    """合并来源仓库名（逗号分隔、去重）。"""
    parts: list[str] = []
    seen: set[str] = set()
    for raw in str(existing or "").split(","):
        t = _norm_source_token(raw)
        if t and t not in seen:
            seen.add(t)
            parts.append(t)
    for label in labels:
        t = _norm_source_token(label)
        if t and t not in seen:
            seen.add(t)
            parts.append(t)
    return ",".join(parts)


def source_display(source: str | None) -> str:
    return merge_warehouse_sources(source or "", "")


def product_source_options() -> list[str]:
    """产品管理页「来源」筛选项。"""
    seen: set[str] = set()
    out: list[str] = []
    preferred = [SOURCE_LABEL_LANGEX, "芯宏", SOURCE_LABEL_MANUAL]
    try:
        from django.apps import apps

        if apps.ready:
            from oversell_app.models import LangexProduct

            for raw in LangexProduct.objects.values_list("source", flat=True):
                merged = merge_warehouse_sources(str(raw or ""), "")
                for part in merged.split(","):
                    t = part.strip()
                    if t and t not in seen:
                        seen.add(t)
                        out.append(t)
    except Exception:
        pass
    ordered = [t for t in preferred if t in seen]
    for t in sorted(seen):
        if t not in ordered:
            ordered.append(t)
    return ordered


def serialize_product(obj) -> dict[str, Any]:
    src = merge_warehouse_sources(getattr(obj, "source", "") or "", "")
    return {
        "id": obj.id,
        "local_sku": obj.local_sku,
        "product_name": obj.product_name or "",
        "weight_kg": float(obj.weight_kg or 0),
        "length_cm": float(obj.length_cm or 0),
        "width_cm": float(obj.width_cm or 0),
        "height_cm": float(obj.height_cm or 0),
        "langex_item_id": obj.langex_item_id or "",
        "source": src,
        "updated_by": obj.updated_by or "",
        "synced_at": obj.synced_at.isoformat() if obj.synced_at else None,
        "updated_at": obj.updated_at.isoformat() if obj.updated_at else None,
        "created_at": obj.created_at.isoformat() if obj.created_at else None,
    }


def load_weight_map(*, use_cache: bool = True) -> dict[str, float]:
    """供毛利计算：local_sku → weight_kg（>0）。"""
    global _weight_maps_cache
    if use_cache and _weight_maps_cache is not None:
        return dict(_weight_maps_cache)

    weights: dict[str, float] = {}
    try:
        from django.apps import apps

        if apps.ready:
            from oversell_app.models import LangexProduct

            for sku, w in LangexProduct.objects.values_list("local_sku", "weight_kg"):
                sku_n = str(sku or "").strip()
                if not sku_n:
                    continue
                try:
                    wf = float(w or 0)
                except (TypeError, ValueError):
                    wf = 0.0
                if wf > 0:
                    weights[sku_n] = wf
    except Exception:
        pass

    if use_cache:
        _weight_maps_cache = dict(weights)
    return dict(weights)


def _upsert_product_map(
    item_map: dict[str, dict[str, Any]],
    *,
    updated_by: str = "system",
    warehouse_label: str,
) -> dict[str, int]:
    from django.utils import timezone
    from oversell_app.models import LangexProduct

    if not item_map:
        return {"created": 0, "updated": 0, "fetched": 0}

    now = timezone.now()
    by_user = (updated_by or "")[:64]
    label = _norm_source_token(warehouse_label) or warehouse_label
    skus = list(item_map.keys())
    existing = {o.local_sku: o for o in LangexProduct.objects.filter(local_sku__in=skus)}

    to_create: list[LangexProduct] = []
    to_update: list[LangexProduct] = []
    created = updated = 0

    for sku, row in item_map.items():
        row_label = _norm_source_token(row.get("warehouse_label") or label) or label
        obj = existing.get(sku)
        if obj is None:
            to_create.append(
                LangexProduct(
                    local_sku=sku,
                    product_name=str(row.get("product_name") or "")[:512],
                    weight_kg=float(row.get("weight_kg") or 0),
                    length_cm=float(row.get("length_cm") or 0),
                    width_cm=float(row.get("width_cm") or 0),
                    height_cm=float(row.get("height_cm") or 0),
                    langex_item_id=str(row.get("langex_item_id") or "")[:64],
                    source=row_label,
                    updated_by=by_user,
                    synced_at=now,
                    updated_at=now,
                    created_at=now,
                )
            )
            created += 1
        else:
            if row.get("product_name"):
                obj.product_name = str(row.get("product_name") or "")[:512]
            for dim in ("weight_kg", "length_cm", "width_cm", "height_cm"):
                try:
                    nv = float(row.get(dim) or 0)
                except (TypeError, ValueError):
                    nv = 0.0
                if nv > 0:
                    setattr(obj, dim, nv)
            if row.get("langex_item_id"):
                obj.langex_item_id = str(row.get("langex_item_id") or "")[:64]
            obj.source = merge_warehouse_sources(obj.source, row_label)
            obj.updated_by = by_user
            obj.synced_at = now
            obj.updated_at = now
            to_update.append(obj)
            updated += 1

    if to_create:
        LangexProduct.objects.bulk_create(to_create, batch_size=500)
    if to_update:
        LangexProduct.objects.bulk_update(
            to_update,
            [
                "product_name",
                "weight_kg",
                "length_cm",
                "width_cm",
                "height_cm",
                "langex_item_id",
                "source",
                "updated_by",
                "synced_at",
                "updated_at",
            ],
            batch_size=500,
        )

    invalidate_weight_cache()
    return {"created": created, "updated": updated, "fetched": len(item_map)}


def sync_from_langex(*, updated_by: str = "system", verbose: bool = False) -> dict[str, int]:
    """从蓝舸 Open API 全量同步 SKU 主数据。"""
    from langex_open_api import fetch_langex_item_map

    item_map = fetch_langex_item_map(verbose=verbose)
    for row in item_map.values():
        row["warehouse_label"] = SOURCE_LABEL_LANGEX
    stats = _upsert_product_map(
        item_map, updated_by=updated_by, warehouse_label=SOURCE_LABEL_LANGEX
    )
    from oversell_app.models import LangexProduct

    stats["total"] = LangexProduct.objects.count()
    stats["warehouse"] = SOURCE_LABEL_LANGEX
    return stats


def sync_from_xinhong(*, updated_by: str = "system", verbose: bool = False) -> dict[str, int]:
    """从芯宏 OMS 商品列表同步 SKU 主数据。"""
    from xinhong_product_catalog import fetch_all_xinhong_products

    item_map = fetch_all_xinhong_products(verbose=verbose)
    stats = _upsert_product_map(item_map, updated_by=updated_by, warehouse_label="芯宏")
    from oversell_app.models import LangexProduct

    stats["total"] = LangexProduct.objects.count()
    stats["warehouse"] = "芯宏"
    return stats


def sync_from_lingxing(*, updated_by: str = "system", verbose: bool = False) -> dict[str, int]:
    """从领星各账号库存 SKU 同步主数据（品名来自库存接口）。"""
    from lingxing_open_api import load_lingxing_accounts, parse_stock_record, fetch_all_stock_records

    merged: dict[str, dict[str, Any]] = {}
    accounts = load_lingxing_accounts()
    for account in accounts:
        label = account.label or "领星"
        records = fetch_all_stock_records(account, verbose=verbose)
        for record in records:
            parsed = parse_stock_record(record, warehouse=label)
            if not parsed:
                continue
            sku = parsed["local_sku"]
            row = {
                "local_sku": sku,
                "product_name": str(parsed.get("item_name") or "")[:512],
                "weight_kg": 0.0,
                "length_cm": 0.0,
                "width_cm": 0.0,
                "height_cm": 0.0,
                "warehouse_label": label,
            }
            if sku in merged:
                existing = merged[sku]
                existing["warehouse_label"] = merge_warehouse_sources(
                    existing.get("warehouse_label"), label
                )
                if not existing.get("product_name") and row.get("product_name"):
                    existing["product_name"] = row["product_name"]
            else:
                merged[sku] = row
    stats = _upsert_product_map(merged, updated_by=updated_by, warehouse_label="领星")
    from oversell_app.models import LangexProduct

    stats["total"] = LangexProduct.objects.count()
    stats["warehouse"] = "领星"
    stats["accounts"] = len(accounts)
    return stats


def sync_all_warehouses(*, updated_by: str = "system", verbose: bool = False) -> dict[str, Any]:
    """蓝舸 + 芯宏 + 领星 全量同步产品管理。"""
    parts: dict[str, dict[str, int]] = {}
    errors: dict[str, str] = {}
    for name, fn in (
        ("langex", sync_from_langex),
        ("xinhong", sync_from_xinhong),
        ("lingxing", sync_from_lingxing),
    ):
        try:
            parts[name] = fn(updated_by=updated_by, verbose=verbose)
        except Exception as e:
            errors[name] = str(e)
            parts[name] = {"created": 0, "updated": 0, "fetched": 0, "error": str(e)}
    from oversell_app.models import LangexProduct

    return {
        "warehouses": parts,
        "errors": errors,
        "total": LangexProduct.objects.count(),
        "created": sum(int(p.get("created") or 0) for p in parts.values()),
        "updated": sum(int(p.get("updated") or 0) for p in parts.values()),
        "fetched": sum(int(p.get("fetched") or 0) for p in parts.values()),
    }


def create_or_update_one(
    *,
    local_sku: str,
    product_name: str = "",
    weight_kg: float = 0,
    length_cm: float = 0,
    width_cm: float = 0,
    height_cm: float = 0,
    updated_by: str = "",
    create_only: bool = False,
) -> tuple[Any, bool]:
    from django.utils import timezone
    from oversell_app.models import LangexProduct

    sku = str(local_sku or "").strip()
    if not sku:
        raise ValueError("SKU 不能为空")

    now = timezone.now()
    by_user = (updated_by or "")[:64]
    existing = LangexProduct.objects.filter(local_sku=sku).first()
    if existing:
        if create_only:
            raise ValueError(f"SKU 已存在: {sku}")
        existing.product_name = str(product_name or existing.product_name or "")[:512]
        existing.weight_kg = float(weight_kg)
        existing.length_cm = float(length_cm)
        existing.width_cm = float(width_cm)
        existing.height_cm = float(height_cm)
        existing.source = merge_warehouse_sources(existing.source, SOURCE_LABEL_MANUAL)
        existing.updated_by = by_user
        existing.updated_at = now
        existing.save(
            update_fields=[
                "product_name",
                "weight_kg",
                "length_cm",
                "width_cm",
                "height_cm",
                "source",
                "updated_by",
                "updated_at",
            ]
        )
        invalidate_weight_cache()
        return existing, False

    obj = LangexProduct.objects.create(
        local_sku=sku,
        product_name=str(product_name or "")[:512],
        weight_kg=float(weight_kg),
        length_cm=float(length_cm),
        width_cm=float(width_cm),
        height_cm=float(height_cm),
        source=SOURCE_LABEL_MANUAL,
        updated_by=by_user,
        synced_at=None,
        updated_at=now,
        created_at=now,
    )
    invalidate_weight_cache()
    return obj, True
