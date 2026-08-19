"""蓝舸 SKU 主数据：Open API 同步 + 门户产品管理。"""

from __future__ import annotations

from typing import Any

_weight_maps_cache: dict[str, float] | None = None


def invalidate_weight_cache() -> None:
    global _weight_maps_cache
    _weight_maps_cache = None
    try:
        import tk_profit_calc as calc

        calc._weight_cache = None  # noqa: SLF001
    except Exception:
        pass


def serialize_product(obj) -> dict[str, Any]:
    return {
        "id": obj.id,
        "local_sku": obj.local_sku,
        "product_name": obj.product_name or "",
        "weight_kg": float(obj.weight_kg or 0),
        "length_cm": float(obj.length_cm or 0),
        "width_cm": float(obj.width_cm or 0),
        "height_cm": float(obj.height_cm or 0),
        "langex_item_id": obj.langex_item_id or "",
        "source": obj.source or "",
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


def sync_from_langex(*, updated_by: str = "system", verbose: bool = False) -> dict[str, int]:
    """从蓝舸 Open API 全量同步 SKU 主数据到 LangexProduct。"""
    from django.utils import timezone
    from langex_open_api import fetch_langex_item_map
    from oversell_app.models import LangexProduct

    item_map = fetch_langex_item_map(verbose=verbose)
    if not item_map:
        return {"created": 0, "updated": 0, "total": LangexProduct.objects.count(), "fetched": 0}

    now = timezone.now()
    by_user = (updated_by or "")[:64]
    skus = list(item_map.keys())
    existing = {
        o.local_sku: o
        for o in LangexProduct.objects.filter(local_sku__in=skus)
    }

    to_create: list[LangexProduct] = []
    to_update: list[LangexProduct] = []
    created = updated = 0

    for sku, row in item_map.items():
        obj = existing.get(sku)
        if obj is None:
            to_create.append(
                LangexProduct(
                    local_sku=sku,
                    product_name=row.get("product_name") or "",
                    weight_kg=float(row.get("weight_kg") or 0),
                    length_cm=float(row.get("length_cm") or 0),
                    width_cm=float(row.get("width_cm") or 0),
                    height_cm=float(row.get("height_cm") or 0),
                    langex_item_id=str(row.get("langex_item_id") or "")[:64],
                    source="langex_api",
                    updated_by=by_user,
                    synced_at=now,
                    updated_at=now,
                    created_at=now,
                )
            )
            created += 1
        else:
            obj.product_name = str(row.get("product_name") or "")[:512]
            obj.weight_kg = float(row.get("weight_kg") or 0)
            obj.length_cm = float(row.get("length_cm") or 0)
            obj.width_cm = float(row.get("width_cm") or 0)
            obj.height_cm = float(row.get("height_cm") or 0)
            obj.langex_item_id = str(row.get("langex_item_id") or "")[:64]
            obj.source = "langex_api"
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
    total = LangexProduct.objects.count()
    return {
        "created": created,
        "updated": updated,
        "total": total,
        "fetched": len(item_map),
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
        existing.source = "manual"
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
        source="manual",
        updated_by=by_user,
        synced_at=None,
        updated_at=now,
        created_at=now,
    )
    invalidate_weight_cache()
    return obj, True
