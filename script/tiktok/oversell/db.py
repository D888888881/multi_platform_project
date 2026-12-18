"""防超卖存储层：写入 Django MySQL（oversell app）。"""

from __future__ import annotations

import os
import sys
from datetime import date
from pathlib import Path
from typing import Any

_DJANGO_READY = False


def setup_django() -> None:
    """确保可从 script/tiktok 下直接运行时加载 Django。"""
    global _DJANGO_READY
    if _DJANGO_READY:
        return
    project_root = Path(__file__).resolve().parents[3]
    if str(project_root) not in sys.path:
        sys.path.insert(0, str(project_root))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "multi_platform_project.settings")
    import django

    django.setup()
    _DJANGO_READY = True


def init_db(*_args: Any, **_kwargs: Any) -> None:
    """兼容旧调用；实际表结构由 Django migrate 管理。"""
    setup_django()


def upsert_order_line(row: dict[str, Any]) -> None:
    bulk_upsert_order_lines([row])


def bulk_upsert_order_lines(rows: list[dict[str, Any]]) -> int:
    """批量 upsert 订单行，显著快于逐条写入。"""
    if not rows:
        return 0
    setup_django()
    from django.utils import timezone
    from oversell_app.models import OrderLine

    from . import config as cfg

    now = timezone.now()
    prepared: list[dict[str, Any]] = []
    for row in rows:
        status = str(row.get("status") or "")
        local_sku = row.get("local_sku") or None
        map_status = row.get("map_status") or "pending"
        if cfg.is_cancelled_status(status) and not local_sku:
            map_status = cfg.MAP_STATUS_CANCELLED_SKIP
        origin = row.get("origin_sale_price_mxn")
        discount = row.get("seller_discount_mxn")
        try:
            origin_f = float(origin) if origin is not None and origin != "" else None
        except (TypeError, ValueError):
            origin_f = None
        try:
            discount_f = float(discount) if discount is not None and discount != "" else None
        except (TypeError, ValueError):
            discount_f = None
        prepared.append(
            {
                "line_key": str(row["line_key"]),
                "shop_id": str(row.get("shop_id") or cfg.DEFAULT_SHOP_ID),
                "order_id": str(row.get("order_id") or ""),
                "seller_sku": str(row.get("seller_sku") or ""),
                "qty": int(row.get("qty") or 1),
                "tracking_id": str(row.get("tracking_id") or ""),
                "product_id": str(row.get("product_id") or ""),
                "sku_id": str(row.get("sku_id") or ""),
                "product_name": str(row.get("product_name") or "")[:512],
                "image_url": str(row.get("image_url") or "")[:1024],
                "status": status,
                "paid_at": str(row.get("paid_at") or ""),
                "recipient_state": str(row.get("recipient_state") or "")[:128],
                "recipient_city": str(row.get("recipient_city") or "")[:128],
                "create_date": str(row.get("create_date") or ""),
                "origin_sale_price_mxn": origin_f,
                "seller_discount_mxn": discount_f,
                "local_sku": local_sku,
                "map_status": map_status,
                "updated_at": now,
            }
        )

    keys = [p["line_key"] for p in prepared]
    existing = {
        o.line_key: o
        for o in OrderLine.objects.filter(line_key__in=keys).only(
            "line_key",
            "local_sku",
            "map_status",
            "stock_deducted",
            "image_url",
        )
    }
    to_create: list[OrderLine] = []
    to_update: list[OrderLine] = []
    has_image_url = any(f.name == "image_url" for f in OrderLine._meta.get_fields())
    update_fields = [
        "shop_id",
        "order_id",
        "seller_sku",
        "qty",
        "tracking_id",
        "product_id",
        "sku_id",
        "product_name",
        "status",
        "paid_at",
        "recipient_state",
        "recipient_city",
        "create_date",
        "origin_sale_price_mxn",
        "seller_discount_mxn",
        "local_sku",
        "map_status",
        "updated_at",
    ]
    if has_image_url:
        update_fields.insert(update_fields.index("status"), "image_url")

    for p in prepared:
        key = p["line_key"]
        if not has_image_url:
            p.pop("image_url", None)
        obj = existing.get(key)
        if obj is None:
            create_payload = {f: p[f] for f in update_fields}
            to_create.append(
                OrderLine(
                    line_key=key,
                    stock_deducted=False,
                    **create_payload,
                )
            )
            continue
        for f in (
            "shop_id",
            "order_id",
            "seller_sku",
            "qty",
            "tracking_id",
            "product_id",
            "sku_id",
            "product_name",
            "status",
            "paid_at",
            "recipient_state",
            "recipient_city",
            "create_date",
            "origin_sale_price_mxn",
            "seller_discount_mxn",
            "updated_at",
        ):
            setattr(obj, f, p[f])
        if has_image_url:
            # 有新图才覆盖，避免增量回写空串抹掉已有 URL
            if p.get("image_url"):
                obj.image_url = p["image_url"]
            elif not getattr(obj, "image_url", ""):
                obj.image_url = ""
        if p["local_sku"]:
            obj.local_sku = p["local_sku"]
            obj.map_status = p["map_status"]
        elif cfg.is_cancelled_status(p["status"]) and not obj.local_sku:
            obj.map_status = cfg.MAP_STATUS_CANCELLED_SKIP
        elif (
            not cfg.is_unpaid_status(p["status"])
            and obj.map_status == cfg.MAP_STATUS_UNPAID_PENDING
            and not obj.local_sku
        ):
            # 已付款：从 unpaid_pending 回到待映射，可走 tracking/出库
            obj.map_status = "pending"
        to_update.append(obj)

    batch = max(100, int(cfg.DB_BULK_BATCH_SIZE))
    if to_create:
        OrderLine.objects.bulk_create(to_create, batch_size=batch, ignore_conflicts=True)
        # ignore_conflicts 后补一轮 update（竞态）
        created_keys = [o.line_key for o in to_create]
        still = set(
            OrderLine.objects.filter(line_key__in=created_keys).values_list(
                "line_key", flat=True
            )
        )
        missing = [o for o in to_create if o.line_key not in still]
        if missing:
            # 极少发生：再逐条
            for o in missing:
                o.save()
    if to_update:
        OrderLine.objects.bulk_update(to_update, fields=update_fields, batch_size=batch)
    return len(prepared)


def upsert_stock(
    local_sku: str,
    avail: int,
    lock_qty: int = 0,
    broken: int = 0,
    *,
    source: str = "langex",
) -> None:
    bulk_upsert_stock(
        [
            {
                "local_sku": local_sku,
                "avail": avail,
                "lock_qty": lock_qty,
                "broken": broken,
                "source": source,
            }
        ]
    )


def _require_lingxing_avail_field() -> None:
    """领星分量字段需 migrate + 重启 Celery，否则旧 Worker 进程无该属性。"""
    from oversell_app.models import StockSnapshot

    if not hasattr(StockSnapshot, "lingxing_avail"):
        raise RuntimeError(
            "StockSnapshot 缺少 lingxing_avail 字段。"
            "请先执行 python manage.py migrate oversell_app，"
            "并重启 Celery Worker（旧进程不会加载新模型）。"
        )


def _require_xinhong_avail_field() -> None:
    from oversell_app.models import StockSnapshot

    if not hasattr(StockSnapshot, "xinhong_avail"):
        raise RuntimeError(
            "StockSnapshot 缺少 xinhong_avail 字段。"
            "请先执行 python manage.py migrate oversell_app，"
            "并重启 Celery Worker（旧进程不会加载新模型）。"
        )


def _combined_stock_avail(langex: int | None, lingxing: int | None, xinhong: int | None) -> int:
    return int(langex or 0) + int(lingxing or 0) + int(xinhong or 0)


def _stock_source_from_parts(langex: int, lingxing: int, xinhong: int, fallback: str = "langex") -> str:
    parts: list[str] = []
    if langex > 0:
        parts.append("langex")
    if lingxing > 0:
        parts.append("lingxing")
    if xinhong > 0:
        parts.append("xinhong")
    if not parts:
        return fallback
    return "+".join(parts)


def _snapshot_int(obj: Any, field: str, default: int = 0) -> int:
    return int(getattr(obj, field, None) or default)


def _stock_age_create_defaults() -> dict[str, Any]:
    """新建库存快照时库龄字段默认值（MySQL 严格模式要求显式写入或列级 DEFAULT）。"""
    return {
        "age_qty_0_30": 0,
        "age_qty_31_60": 0,
        "age_qty_61_90": 0,
        "age_qty_90_plus": 0,
        "age_source": "",
        "age_batch_lines": [],
    }


def _apply_stock_age_fields(obj: Any, row: dict[str, Any], *, now) -> bool:
    """若 row 带库龄字段则写入 StockSnapshot；返回是否写入。"""
    if "stock_age_days" not in row or row.get("stock_age_days") is None:
        return False
    try:
        obj.stock_age_days = float(row["stock_age_days"])
    except (TypeError, ValueError):
        return False
    obj.age_qty_0_30 = int(row.get("age_qty_0_30") or 0)
    obj.age_qty_31_60 = int(row.get("age_qty_31_60") or 0)
    obj.age_qty_61_90 = int(row.get("age_qty_61_90") or 0)
    obj.age_qty_90_plus = int(row.get("age_qty_90_plus") or 0)
    obj.age_source = str(row.get("age_source") or "")[:64]
    raw_lines = row.get("age_batch_lines")
    obj.age_batch_lines = raw_lines if isinstance(raw_lines, list) else []
    obj.age_synced_at = now
    return True


def bulk_upsert_stock(rows: list[dict[str, Any]]) -> int:
    if not rows:
        return 0
    setup_django()
    from django.db.models.functions import Lower
    from django.utils import timezone
    from oversell_app.models import StockSnapshot

    from . import config as cfg

    _require_lingxing_avail_field()
    _require_xinhong_avail_field()
    now = timezone.now()
    # MySQL PK 大小写不敏感：按 lower(sku) 去重，避免 1062
    dedup: dict[str, dict[str, Any]] = {}
    for r in rows:
        sku = str(r.get("local_sku") or "").strip()
        if not sku:
            continue
        dedup[sku.lower()] = {**r, "local_sku": sku}
    rows = list(dedup.values())

    lows = [str(r["local_sku"]).lower() for r in rows]
    existing_rows = list(
        StockSnapshot.objects.annotate(_sku_l=Lower("local_sku")).filter(
            _sku_l__in=lows
        )
    )
    existing_ci = {s.local_sku.lower(): s for s in existing_rows}
    to_create: list[StockSnapshot] = []
    to_update: list[StockSnapshot] = []
    creating_ci: set[str] = set()
    wm_fields_touched = False
    age_fields_touched = False
    for r in rows:
        sku = str(r["local_sku"])
        lock_qty = int(r.get("lock_qty") or r.get("lock") or 0)
        broken = int(r.get("broken") or 0)
        source = str(r.get("source") or "langex")
        has_langex = "langex_avail" in r
        langex_avail = (
            int(r["langex_avail"]) if has_langex and r["langex_avail"] is not None else None
        )
        has_lingxing = "lingxing_avail" in r
        lingxing_avail = (
            int(r["lingxing_avail"])
            if has_lingxing and r["lingxing_avail"] is not None
            else None
        )
        has_xinhong = "xinhong_avail" in r
        xinhong_avail = (
            int(r["xinhong_avail"])
            if has_xinhong and r["xinhong_avail"] is not None
            else None
        )
        wh_patch = r.get("warehouse_slots")
        has_wh_patch = wh_patch is not None
        explicit_avail = r.get("avail")
        obj = existing_ci.get(sku.lower())
        if obj is None:
            low = sku.lower()
            if low in creating_ci:
                continue
            creating_ci.add(low)
            lg = langex_avail if has_langex else 0
            lx = lingxing_avail if has_lingxing else 0
            xh = xinhong_avail if has_xinhong else 0
            if explicit_avail is not None and not has_langex and not has_lingxing and not has_xinhong:
                combined = int(explicit_avail or 0)
                lg = combined
            else:
                combined = lg + lx + xh
            wh_data = None
            if has_wh_patch or has_langex or has_lingxing or has_xinhong:
                from oversell.warehouse_slots import (
                    ALL_LINGXING_SLOT_KEYS,
                    combined_avail_from_slots,
                    lingxing_avail_from_slots,
                    merge_warehouse_avail,
                )

                patch: dict[str, int] = dict(wh_patch or {})
                if has_langex and langex_avail is not None and "langex" not in patch:
                    patch["langex"] = int(langex_avail)
                if has_xinhong and xinhong_avail is not None and "mz3" not in patch:
                    patch["mz3"] = int(xinhong_avail)
                if has_lingxing and lingxing_avail is not None and not any(
                    k in patch for k in ALL_LINGXING_SLOT_KEYS
                ):
                    patch["liulin"] = int(lingxing_avail)
                wh_data = merge_warehouse_avail(None, patch)
                lg = int(wh_data.get("langex") or 0)
                lx = lingxing_avail_from_slots(wh_data)
                xh = int(wh_data.get("mz3") or 0)
                combined = combined_avail_from_slots(wh_data)
            snap = StockSnapshot(
                local_sku=sku,
                avail=combined,
                langex_avail=lg if has_langex or has_wh_patch else None,
                lingxing_avail=lx if has_lingxing or has_wh_patch else None,
                xinhong_avail=xh if has_xinhong or has_wh_patch else None,
                warehouse_avail=wh_data or {},
                replenish_watermark=int(lg),
                replenish_watermark_at=now,
                lock_qty=lock_qty,
                broken=broken,
                source=source,
                updated_at=now,
                **_stock_age_create_defaults(),
            )
            _apply_stock_age_fields(snap, r, now=now)
            if getattr(snap, "stock_age_days", None) is not None:
                age_fields_touched = True
            to_create.append(snap)
            wm_fields_touched = True
        else:
            if has_langex:
                old_langex = obj.langex_avail
                old_wm = obj.replenish_watermark
                obj.langex_avail = langex_avail
                if old_wm is None:
                    seed = (
                        int(old_langex)
                        if old_langex is not None
                        else int(langex_avail if langex_avail is not None else 0)
                    )
                    obj.replenish_watermark = seed
                    obj.replenish_watermark_at = now
                    wm_fields_touched = True
                elif langex_avail is not None and int(langex_avail) < int(old_wm):
                    obj.replenish_watermark = int(langex_avail)
                    obj.replenish_watermark_at = now
                    wm_fields_touched = True
            if has_lingxing:
                obj.lingxing_avail = lingxing_avail
            if has_xinhong:
                obj.xinhong_avail = xinhong_avail
            if has_wh_patch or has_langex or has_lingxing or has_xinhong:
                from oversell.warehouse_slots import (
                    ALL_LINGXING_SLOT_KEYS,
                    combined_avail_from_slots,
                    lingxing_avail_from_slots,
                    merge_warehouse_avail,
                )

                patch: dict[str, int] = dict(wh_patch or {})
                if has_langex and langex_avail is not None and "langex" not in patch:
                    patch["langex"] = int(langex_avail)
                if has_xinhong and xinhong_avail is not None and "mz3" not in patch:
                    patch["mz3"] = int(xinhong_avail)
                if has_lingxing and lingxing_avail is not None and not any(
                    k in patch for k in ALL_LINGXING_SLOT_KEYS
                ):
                    patch["liulin"] = int(lingxing_avail)
                wh_data = merge_warehouse_avail(getattr(obj, "warehouse_avail", None), patch)
                obj.warehouse_avail = wh_data
                obj.langex_avail = int(wh_data.get("langex") or 0)
                obj.lingxing_avail = lingxing_avail_from_slots(wh_data)
                obj.xinhong_avail = int(wh_data.get("mz3") or 0)
                obj.avail = combined_avail_from_slots(wh_data)
                obj.source = _stock_source_from_parts(
                    obj.langex_avail, obj.lingxing_avail, obj.xinhong_avail, fallback=source
                )
            elif has_langex or has_lingxing or has_xinhong:
                lg = _snapshot_int(obj, "langex_avail")
                lx = _snapshot_int(obj, "lingxing_avail")
                xh = _snapshot_int(obj, "xinhong_avail")
                obj.avail = _combined_stock_avail(lg, lx, xh)
                obj.source = _stock_source_from_parts(lg, lx, xh, fallback=source)
            elif explicit_avail is not None:
                obj.avail = int(explicit_avail or 0)
                obj.source = source
            else:
                obj.source = source
            obj.lock_qty = lock_qty
            obj.broken = broken
            obj.updated_at = now
            if _apply_stock_age_fields(obj, r, now=now):
                age_fields_touched = True
            to_update.append(obj)
    batch = max(100, int(cfg.DB_BULK_BATCH_SIZE))
    if to_create:
        StockSnapshot.objects.bulk_create(
            to_create, batch_size=batch, ignore_conflicts=True
        )
        created_lows = [c.local_sku.lower() for c in to_create]
        refetch = {
            s.local_sku.lower(): s
            for s in StockSnapshot.objects.annotate(_sku_l=Lower("local_sku")).filter(
                _sku_l__in=created_lows
            )
        }
        updated_ids = {id(x) for x in to_update}
        for c in to_create:
            obj = refetch.get(c.local_sku.lower())
            if obj is None:
                continue
            obj.avail = c.avail
            obj.langex_avail = c.langex_avail
            obj.lingxing_avail = c.lingxing_avail
            obj.xinhong_avail = c.xinhong_avail
            obj.warehouse_avail = c.warehouse_avail
            obj.replenish_watermark = c.replenish_watermark
            obj.replenish_watermark_at = c.replenish_watermark_at
            obj.lock_qty = c.lock_qty
            obj.broken = c.broken
            obj.source = c.source
            obj.updated_at = now
            if getattr(c, "stock_age_days", None) is not None:
                obj.stock_age_days = c.stock_age_days
                obj.age_qty_0_30 = c.age_qty_0_30
                obj.age_qty_31_60 = c.age_qty_31_60
                obj.age_qty_61_90 = c.age_qty_61_90
                obj.age_qty_90_plus = c.age_qty_90_plus
                obj.age_source = c.age_source
                obj.age_batch_lines = c.age_batch_lines or []
                obj.age_synced_at = c.age_synced_at
                age_fields_touched = True
            if id(obj) not in updated_ids:
                to_update.append(obj)
                updated_ids.add(id(obj))
            wm_fields_touched = True
    if to_update:
        fields = [
            "avail",
            "lock_qty",
            "broken",
            "source",
            "updated_at",
            "langex_avail",
            "lingxing_avail",
            "xinhong_avail",
            "warehouse_avail",
        ]
        if wm_fields_touched:
            fields.extend(["replenish_watermark", "replenish_watermark_at"])
        if age_fields_touched:
            fields.extend(
                [
                    "stock_age_days",
                    "age_qty_0_30",
                    "age_qty_31_60",
                    "age_qty_61_90",
                    "age_qty_90_plus",
                    "age_batch_lines",
                    "age_source",
                    "age_synced_at",
                ]
            )
        StockSnapshot.objects.bulk_update(
            to_update,
            fields=fields,
            batch_size=batch,
        )
    return len(rows)


def upsert_tracking_map(tracking_id: str, local_sku: str, source: str = "langex") -> None:
    bulk_upsert_tracking_maps(
        [{"tracking_id": tracking_id, "local_sku": local_sku, "source": source}]
    )


_TRACKING_SOURCE_RANK = {
    "langex": 30,
    "lingxing": 20,
    "xinhong": 10,
}


def _tracking_source_rank(source: str | None) -> int:
    key = str(source or "").strip().lower()
    return _TRACKING_SOURCE_RANK.get(key, 0)


def bulk_upsert_tracking_maps(rows: list[dict[str, Any]]) -> int:
    if not rows:
        return 0
    setup_django()
    from django.utils import timezone
    from oversell_app.models import MapTracking

    from . import config as cfg
    from .sku_alias import coerce_known_local_sku

    now = timezone.now()
    # 去重保序
    merged: dict[str, dict[str, Any]] = {}
    for r in rows:
        tid = str(r.get("tracking_id") or "").strip()
        sku = coerce_known_local_sku(str(r.get("local_sku") or "").strip())
        if not tid or not sku:
            continue
        pack_state = str(r.get("pack_state") or r.get("state") or "").strip()
        raw_oq = r.get("outbound_qty")
        outbound_qty: int | None = None
        if raw_oq not in (None, ""):
            try:
                q = int(float(raw_oq))
                if q > 0:
                    outbound_qty = q
            except (TypeError, ValueError):
                outbound_qty = None
        try:
            from langex_pack_state import resolve_outbound_order_no

            outbound_order_no = resolve_outbound_order_no(r)
        except Exception:
            outbound_order_no = str(
                r.get("outbound_order_no")
                or r.get("outbound_order_code")
                or r.get("pack_code")
                or ""
            ).strip()
        prev = merged.get(tid)
        new_source = str(r.get("source") or "langex")
        from .warehouse_slots import normalize_lingxing_account_label

        new_wh = ""
        if new_source == "lingxing":
            new_wh = normalize_lingxing_account_label(r.get("warehouse"))
            if (
                not new_wh
                and prev is not None
                and prev.get("source") == "lingxing"
            ):
                new_wh = prev.get("outbound_warehouse") or ""
        if prev is not None and _tracking_source_rank(new_source) < _tracking_source_rank(
            prev.get("source")
        ):
            continue
        # 同 tracking 后写覆盖；若新行无 state 则保留已有 state
        if prev is not None and not pack_state and prev.get("pack_state"):
            pack_state = prev["pack_state"]
        if prev is not None and outbound_qty is None and prev.get("outbound_qty"):
            outbound_qty = prev.get("outbound_qty")
        if prev is not None and not outbound_order_no and prev.get("outbound_order_no"):
            outbound_order_no = prev.get("outbound_order_no") or ""
        merged[tid] = {
            "tracking_id": tid,
            "local_sku": sku,
            "source": new_source,
            "pack_state": pack_state,
            "outbound_qty": outbound_qty,
            "outbound_order_no": outbound_order_no,
            "outbound_warehouse": new_wh,
        }
    keys = list(merged.keys())
    field_names = {f.name for f in MapTracking._meta.get_fields()}
    has_outbound_qty = "outbound_qty" in field_names
    has_outbound_order_no = "outbound_order_no" in field_names
    has_outbound_wh = "outbound_warehouse" in field_names
    existing = {
        m.tracking_id: m for m in MapTracking.objects.filter(tracking_id__in=keys)
    }
    to_create: list[MapTracking] = []
    to_update: list[MapTracking] = []
    for tid, r in merged.items():
        obj = existing.get(tid)
        new_rank = _tracking_source_rank(r.get("source"))
        if obj is None:
            row = MapTracking(
                tracking_id=tid,
                local_sku=r["local_sku"],
                source=r["source"],
                pack_state=r["pack_state"],
                updated_at=now,
            )
            if has_outbound_qty:
                row.outbound_qty = r.get("outbound_qty")
            if has_outbound_order_no:
                row.outbound_order_no = r.get("outbound_order_no") or ""
            if has_outbound_wh:
                row.outbound_warehouse = r.get("outbound_warehouse") or ""
            to_create.append(row)
        else:
            old_rank = _tracking_source_rank(obj.source)
            if new_rank < old_rank:
                # 低优先级来源（如芯宏）不得覆盖蓝舸/领星已确认的 tracking
                continue
            old_source = obj.source
            obj.local_sku = r["local_sku"]
            obj.source = r["source"]
            if has_outbound_wh:
                wh_val = r.get("outbound_warehouse") or ""
                if not wh_val and r["source"] == "lingxing" and old_source == "lingxing":
                    wh_val = obj.outbound_warehouse or ""
                obj.outbound_warehouse = wh_val
            if r["pack_state"]:
                obj.pack_state = r["pack_state"]
            if has_outbound_qty:
                obj.outbound_qty = r.get("outbound_qty")
            if has_outbound_order_no and r.get("outbound_order_no"):
                obj.outbound_order_no = r.get("outbound_order_no") or ""
            obj.updated_at = now
            to_update.append(obj)
    batch = max(100, int(cfg.DB_BULK_BATCH_SIZE))
    if to_create:
        # 多店先后/并发写入时忽略冲突，避免整批失败导致覆盖区间没落库
        MapTracking.objects.bulk_create(
            to_create, batch_size=batch, ignore_conflicts=True
        )
    if to_update:
        update_fields = ["local_sku", "source", "pack_state", "updated_at"]
        if has_outbound_qty:
            update_fields.append("outbound_qty")
        if has_outbound_order_no:
            update_fields.append("outbound_order_no")
        if has_outbound_wh:
            update_fields.append("outbound_warehouse")
        MapTracking.objects.bulk_update(
            to_update,
            fields=update_fields,
            batch_size=batch,
        )
    return len(merged)


def normalize_seller_sku_key(seller_sku: str) -> str:
    """
    映射表唯一键规范化：全角括号等 → 半角（NFKC）。
    MySQL utf8mb4_0900_ai_ci 会把 （G） 与 (G) 判成同一唯一键，
    而 Python 字符串相等不会，重建时就会误 create → IntegrityError。
    """
    import unicodedata

    return unicodedata.normalize("NFKC", str(seller_sku or "")).strip()


def bump_seller_sku_map(
    seller_sku: str,
    local_sku: str,
    *,
    shop_id: str | None = None,
) -> None:
    setup_django()
    from django.db import IntegrityError
    from django.db.models import F
    from django.utils import timezone
    from oversell_app.models import MapSellerSku

    from . import config as cfg
    from .sku_alias import coerce_known_local_sku

    sid = shop_id or cfg.DEFAULT_SHOP_ID
    seller = normalize_seller_sku_key(seller_sku)
    if not seller:
        return
    local = coerce_known_local_sku(local_sku)
    if not local:
        return
    try:
        obj, created = MapSellerSku.objects.get_or_create(
            shop_id=sid,
            seller_sku=seller,
            defaults={"local_sku": local, "hits": 1, "updated_at": timezone.now()},
        )
    except IntegrityError:
        # 库内已有「校对相等」但字节不同的旧行（全角/半角）
        obj = (
            MapSellerSku.objects.filter(shop_id=sid)
            .extra(
                where=["seller_sku = %s COLLATE utf8mb4_0900_ai_ci"],
                params=[seller],
            )
            .first()
        )
        created = False
        if obj is None:
            return
    if not created:
        MapSellerSku.objects.filter(pk=obj.pk).update(
            local_sku=local,
            hits=F("hits") + 1,
            updated_at=timezone.now(),
        )


def load_seller_sku_dict(*, shop_id: str | None = None) -> dict[str, str]:
    """加载 seller_sku → local_sku；可按店过滤。"""
    setup_django()
    from oversell_app.models import MapSellerSku

    from . import config as cfg

    qs = MapSellerSku.objects.all()
    if shop_id:
        qs = qs.filter(shop_id=shop_id)
    elif cfg.DEFAULT_SHOP_ID:
        # 默认优先当前默认店；无则退回全表（兼容）
        qs = qs.filter(shop_id=cfg.DEFAULT_SHOP_ID)
    return dict(qs.values_list("seller_sku", "local_sku"))


def load_tracking_maps(tracking_ids: list[str]) -> dict[str, str]:
    """批量加载 tracking_id → local_sku（跳过已作废/未提交）。"""
    setup_django()
    from oversell_app.models import MapTracking
    from langex_pack_state import is_langex_pack_mappable

    from . import config as cfg
    from .sku_alias import coerce_known_local_sku

    ids = [t for t in tracking_ids if t]
    if not ids:
        return {}
    out: dict[str, str] = {}
    batch = max(100, int(cfg.DB_BULK_BATCH_SIZE))
    for i in range(0, len(ids), batch):
        chunk = ids[i : i + batch]
        for tid, local, pack_state in MapTracking.objects.filter(
            tracking_id__in=chunk
        ).values_list("tracking_id", "local_sku", "pack_state"):
            if not is_langex_pack_mappable(pack_state):
                continue
            known = coerce_known_local_sku(str(local))
            if not known:
                continue
            out[str(tid)] = known
    return out


def get_tracking_local_sku(tracking_id: str) -> str | None:
    setup_django()
    from oversell_app.models import MapTracking
    from langex_pack_state import is_langex_pack_mappable

    row = (
        MapTracking.objects.filter(tracking_id=tracking_id)
        .values_list("local_sku", "pack_state")
        .first()
    )
    if not row:
        return None
    local, pack_state = row
    if not is_langex_pack_mappable(pack_state):
        return None
    return local


def get_seller_local_sku(
    seller_sku: str,
    *,
    shop_id: str | None = None,
) -> str | None:
    setup_django()
    from oversell_app.models import MapSellerSku

    from . import config as cfg

    seller = normalize_seller_sku_key(seller_sku)
    if not seller:
        return None
    qs = MapSellerSku.objects.filter(seller_sku=seller)
    if shop_id:
        qs = qs.filter(shop_id=shop_id)
    else:
        qs = qs.filter(shop_id=cfg.DEFAULT_SHOP_ID)
    hit = qs.values_list("local_sku", flat=True).first()
    if hit:
        return hit
    # 兼容库内仍存全角旧值
    if seller_sku != seller:
        qs2 = MapSellerSku.objects.filter(seller_sku=str(seller_sku).strip())
        if shop_id:
            qs2 = qs2.filter(shop_id=shop_id)
        else:
            qs2 = qs2.filter(shop_id=cfg.DEFAULT_SHOP_ID)
        return qs2.values_list("local_sku", flat=True).first()
    return None


def list_pending_order_maps(
    *,
    for_outbound: bool = False,
    shop_id: str | None = None,
) -> list[dict[str, Any]]:
    """
    待映射订单。
    - for_outbound=False：所有非取消、待映射（含未支付，可用 seller_sku）
    - for_outbound=True：仅已支付且仍未映射（才值得拉出库 tracking）
    """
    setup_django()
    from django.db.models import Q
    from oversell_app.models import OrderLine

    from . import config as cfg

    qs = OrderLine.objects.filter(
        Q(local_sku__isnull=True) | Q(local_sku="") | Q(map_status="pending")
    ).exclude(map_status=cfg.MAP_STATUS_CANCELLED_SKIP)
    if shop_id:
        qs = qs.filter(shop_id=shop_id)
    if cfg.CANCELLED_STATUSES:
        qs = qs.exclude(status__in=list(cfg.CANCELLED_STATUSES))
    if for_outbound and cfg.UNPAID_STATUSES:
        # 未支付无物流，不拉蓝舸出库；付款后 upsert 会把 unpaid_pending 改回 pending
        qs = qs.exclude(status__in=list(cfg.UNPAID_STATUSES))
    return list(
        qs.values(
            "line_key",
            "shop_id",
            "seller_sku",
            "tracking_id",
            "local_sku",
            "status",
            "create_date",
            "paid_at",
        )
    )


def mark_cancelled_orders_skip_map() -> int:
    """把已取消且未映射的订单标为 cancelled_skip，清出 pending 队列。"""
    setup_django()
    from django.db.models import Q
    from django.utils import timezone
    from oversell_app.models import OrderLine

    from . import config as cfg

    return (
        OrderLine.objects.filter(status__in=list(cfg.CANCELLED_STATUSES))
        .filter(Q(local_sku__isnull=True) | Q(local_sku=""))
        .exclude(map_status=cfg.MAP_STATUS_CANCELLED_SKIP)
        .update(
            map_status=cfg.MAP_STATUS_CANCELLED_SKIP,
            updated_at=timezone.now(),
        )
    )


def rebuild_seller_sku_maps_from_orders(*, shop_id: str | None = None) -> int:
    """
    从历史已映射订单回填 seller_sku → local_sku（按店）。
    seller_sku 经 NFKC 规范化，避免全角/半角括号触发唯一键冲突。
    """
    setup_django()
    from django.db.models import Count
    from django.utils import timezone
    from oversell_app.models import MapSellerSku, OrderLine

    from . import config as cfg
    from .sku_alias import coerce_known_local_sku

    qs = (
        OrderLine.objects.exclude(seller_sku="")
        .exclude(local_sku__isnull=True)
        .exclude(local_sku="")
    )
    if shop_id:
        qs = qs.filter(shop_id=shop_id)
    rows = (
        qs.values("shop_id", "seller_sku", "local_sku")
        .annotate(hits=Count("line_key"))
        .order_by("shop_id", "seller_sku", "-hits")
    )
    # 每个 (shop_id, seller_sku) 取 hits 最高的 local_sku（键已 NFKC）
    best: dict[tuple[str, str], tuple[str, int]] = {}
    for r in rows:
        sid = str(r["shop_id"] or cfg.DEFAULT_SHOP_ID)
        sku = normalize_seller_sku_key(str(r["seller_sku"]))
        local = coerce_known_local_sku(str(r["local_sku"]))
        hits = int(r["hits"] or 1)
        if not sku or not local:
            continue
        key = (sid, sku)
        if key not in best or hits > best[key][1]:
            best[key] = (local, hits)

    now = timezone.now()
    shop_ids = {k[0] for k in best}
    # 不能只用规范化后的 seller 集合过滤：库内可能仍是全角旧值
    existing: dict[tuple[str, str], Any] = {}
    if shop_ids:
        for m in MapSellerSku.objects.filter(shop_id__in=list(shop_ids)):
            key = (str(m.shop_id), normalize_seller_sku_key(m.seller_sku))
            # 同一校对键多行时保留 id 较小者，后续可更新
            prev = existing.get(key)
            if prev is None or int(m.id) < int(prev.id):
                existing[key] = m

    to_create: list[MapSellerSku] = []
    to_update: list[MapSellerSku] = []
    for (sid, seller_sku), (local_sku, hits) in best.items():
        obj = existing.get((sid, seller_sku))
        if obj is None:
            to_create.append(
                MapSellerSku(
                    shop_id=sid,
                    seller_sku=seller_sku,
                    local_sku=local_sku,
                    hits=hits,
                    updated_at=now,
                )
            )
        else:
            # 顺带把库内全角旧值改成规范化半角，减少日后再撞
            obj.seller_sku = seller_sku
            obj.local_sku = local_sku
            obj.hits = max(int(obj.hits or 0), hits)
            obj.updated_at = now
            to_update.append(obj)
    if to_create:
        # ignore_conflicts：兜底校对相等的残留行
        MapSellerSku.objects.bulk_create(
            to_create, batch_size=500, ignore_conflicts=True
        )
    if to_update:
        MapSellerSku.objects.bulk_update(
            to_update,
            fields=["seller_sku", "local_sku", "hits", "updated_at"],
            batch_size=500,
        )
    return len(best)


def count_active_pending_maps() -> int:
    """仍需出库 tracking 的已支付待映射订单数。"""
    return len(list_pending_order_maps(for_outbound=True))


def pending_outbound_row_recent(row: dict[str, Any], *, max_days: int) -> bool:
    """待映射行是否在近期（create_date 或 paid_at）。"""
    from datetime import date, timedelta

    span = max(1, int(max_days))
    cutoff = date.today() - timedelta(days=span - 1)
    for field in ("create_date", "paid_at"):
        raw = str(row.get(field) or "").replace("/", "-").strip()
        day = raw[:10] if len(raw) >= 10 else ""
        if not day:
            continue
        try:
            if date.fromisoformat(day) >= cutoff:
                return True
        except ValueError:
            continue
    return False


def count_recent_pending_outbound(*, max_days: int | None = None) -> int:
    from . import config as cfg

    span = int(max_days if max_days is not None else cfg.PENDING_OUTBOUND_RECENT_DAYS)
    rows = list_pending_order_maps(for_outbound=True)
    return sum(1 for r in rows if pending_outbound_row_recent(r, max_days=span))


def list_platform_order_ids_between(start_time: str, end_time: str) -> list[str]:
    """日期窗口内 TikTok 平台单号（去重），供芯宏 WMS OrderSearch 出库匹配。"""
    return list_platform_order_ids_for_xinhong_outbound(start_time, end_time)


def list_platform_order_ids_for_xinhong_outbound(
    start_time: str,
    end_time: str,
) -> list[str]:
    """
    芯宏 OrderSearch 用的 TikTok 平台单号集合：
    OrderLine create_date / paid_at、ProfitOrder create_date 窗口内去重。
    """
    setup_django()
    from oversell_app.models import OrderLine, ProfitOrder

    from . import config as cfg

    start_d = str(start_time or "")[:10]
    end_d = str(end_time or "")[:10]
    if not start_d or not end_d:
        return []
    seen: set[str] = set()
    out: list[str] = []

    def _add(oid: Any) -> None:
        s = str(oid or "").strip()
        if not s or s in seen:
            return
        seen.add(s)
        out.append(s)

    qs = OrderLine.objects.filter(
        create_date__gte=start_d,
        create_date__lte=end_d,
    ).exclude(order_id="")
    if cfg.CANCELLED_STATUSES:
        qs = qs.exclude(status__in=list(cfg.CANCELLED_STATUSES))
    for oid in qs.values_list("order_id", flat=True).iterator():
        _add(oid)

    paid_qs = OrderLine.objects.exclude(order_id="").exclude(paid_at="")
    for oid, paid_at in paid_qs.values_list("order_id", "paid_at").iterator():
        pd = str(paid_at or "").replace("/", "-")[:10]
        if pd and start_d <= pd <= end_d:
            _add(oid)

    po_qs = ProfitOrder.objects.filter(
        create_date__gte=start_d,
        create_date__lte=end_d,
    ).exclude(order_id="")
    for oid in po_qs.values_list("order_id", flat=True).iterator():
        _add(oid)

    return out


def update_order_map(line_key: str, local_sku: str, map_status: str) -> None:
    setup_django()
    from django.utils import timezone
    from oversell_app.models import OrderLine

    from .sku_alias import is_valid_persisted_local_sku

    canon = str(local_sku or "").strip()
    if not is_valid_persisted_local_sku(canon):
        return

    OrderLine.objects.filter(line_key=line_key).update(
        local_sku=canon,
        map_status=map_status,
        updated_at=timezone.now(),
    )


def update_order_map_status_only(line_key: str, map_status: str) -> None:
    setup_django()
    from django.utils import timezone
    from oversell_app.models import OrderLine

    OrderLine.objects.filter(line_key=line_key).update(
        map_status=map_status,
        updated_at=timezone.now(),
    )


def list_order_dates() -> list[dict[str, Any]]:
    setup_django()
    from oversell_app.models import OrderLine

    return list(OrderLine.objects.values("line_key", "create_date", "paid_at"))


def update_order_create_date(line_key: str, create_date: str) -> None:
    setup_django()
    from oversell_app.models import OrderLine

    OrderLine.objects.filter(line_key=line_key).update(create_date=create_date)


def set_cursor(key: str, value: str) -> None:
    setup_django()
    from oversell_app.models import RunCursor

    RunCursor.objects.update_or_create(key=key, defaults={"value": value})


def get_cursor(key: str, default: str = "") -> str:
    setup_django()
    from oversell_app.models import RunCursor

    row = RunCursor.objects.filter(key=key).values_list("value", flat=True).first()
    return str(row) if row is not None else default


def sales_by_sku_date(
    start_date: str,
    exclude_statuses: frozenset[str] | set[str],
) -> list[dict[str, Any]]:
    setup_django()
    from django.db.models import Sum
    from oversell_app.models import OrderLine

    from . import config as cfg

    qs = (
        OrderLine.objects.filter(create_date__gte=start_date)
        .exclude(local_sku__isnull=True)
        .exclude(local_sku="")
    )
    excluded = set(exclude_statuses) | set(cfg.UNPAID_STATUSES)
    if excluded:
        qs = qs.exclude(status__in=list(excluded))
    rows = (
        qs.values("local_sku", "create_date")
        .annotate(qty=Sum("qty"))
        .order_by("local_sku", "create_date")
    )
    return list(rows)


def first_sale_dates() -> dict[str, str]:
    setup_django()
    from django.db.models import Min
    from oversell_app.models import OrderLine

    rows = (
        OrderLine.objects.exclude(local_sku__isnull=True)
        .exclude(local_sku="")
        .values("local_sku")
        .annotate(first_sale=Min("create_date"))
    )
    return {r["local_sku"]: r["first_sale"] for r in rows if r["first_sale"]}


def stock_avail_map() -> dict[str, int]:
    setup_django()
    from oversell_app.models import StockSnapshot

    return {r.local_sku: int(r.avail or 0) for r in StockSnapshot.objects.all()}


def langex_avail_map() -> dict[str, int]:
    setup_django()
    from oversell_app.models import StockSnapshot

    return {
        str(r.local_sku or "").strip(): int(r.langex_avail or 0)
        for r in StockSnapshot.objects.all()
        if str(r.local_sku or "").strip()
    }


def upsert_sku_metrics(m: Any) -> None:
    bulk_upsert_sku_metrics([m])


def bulk_upsert_sku_metrics(metrics_list: list[Any]) -> int:
    if not metrics_list:
        return 0
    setup_django()
    from django.db.models.functions import Lower
    from django.utils import timezone
    from oversell_app.models import SkuMetrics

    from . import config as cfg
    from .metrics import normalize_sales_tag

    now = timezone.now()
    # MySQL 主键 utf8mb4_*_ci：大小写不同视为同一主键。按 lower 去重，并用 Lower() 查已存在行。
    dedup: dict[str, Any] = {}
    for m in metrics_list:
        sku = str(getattr(m, "local_sku", "") or "").strip()
        if not sku:
            continue
        dedup[sku.lower()] = m
    metrics_list = list(dedup.values())

    lows = [str(m.local_sku).strip().lower() for m in metrics_list]
    existing_rows = list(
        SkuMetrics.objects.annotate(_sku_l=Lower("local_sku")).filter(_sku_l__in=lows)
    )
    existing_ci = {s.local_sku.lower(): s for s in existing_rows}

    to_create: list[SkuMetrics] = []
    to_update: list[SkuMetrics] = []
    creating_ci: set[str] = set()
    fields = [
        "avail",
        "sold_3d",
        "sold_7d",
        "sold_14d",
        "v",
        "days_left",
        "sales_tag",
        "life_tag",
        "v_band",
        "days_band",
        "first_sale_date",
        "updated_at",
        # 故意不含 is_clearance / clearance_set_at / is_stockout*：运营手动状态，重算不得覆盖
    ]
    payloads_by_low: dict[str, dict[str, Any]] = {}
    for m in metrics_list:
        sku = str(m.local_sku).strip()
        payload = {
            "avail": m.avail,
            "sold_3d": m.sold_3d,
            "sold_7d": m.sold_7d,
            "sold_14d": m.sold_14d,
            "v": m.v,
            "days_left": m.days_left,
            "sales_tag": normalize_sales_tag(m.sales_tag),
            "life_tag": m.life_tag,
            "v_band": m.v_band,
            "days_band": m.days_band,
            "first_sale_date": m.first_sale_date,
            "updated_at": now,
        }
        payloads_by_low[sku.lower()] = payload
        obj = existing_ci.get(sku.lower())
        if obj is None:
            low = sku.lower()
            if low in creating_ci:
                continue
            creating_ci.add(low)
            to_create.append(SkuMetrics(local_sku=sku, **payload))
        else:
            # 保留库内原有大小写主键，只更新指标字段
            for k, v in payload.items():
                setattr(obj, k, v)
            to_update.append(obj)
    batch = max(100, int(cfg.DB_BULK_BATCH_SIZE))
    if to_create:
        # ignore_conflicts：防止竞态/漏查时 1PC vs 1pc 触发 1062
        SkuMetrics.objects.bulk_create(
            to_create, batch_size=batch, ignore_conflicts=True
        )
        # 冲突被忽略的行不会带上新值，补一次按 lower 更新
        created_lows = [c.local_sku.lower() for c in to_create]
        refetch = {
            s.local_sku.lower(): s
            for s in SkuMetrics.objects.annotate(_sku_l=Lower("local_sku")).filter(
                _sku_l__in=created_lows
            )
        }
        updated_ids = {id(x) for x in to_update}
        for c in to_create:
            obj = refetch.get(c.local_sku.lower())
            if obj is None:
                continue
            payload = payloads_by_low.get(c.local_sku.lower()) or {}
            for k, v in payload.items():
                setattr(obj, k, v)
            if id(obj) not in updated_ids:
                to_update.append(obj)
                updated_ids.add(id(obj))
    if to_update:
        SkuMetrics.objects.bulk_update(to_update, fields=fields, batch_size=batch)
    return len(metrics_list)


def list_sku_metrics() -> list[dict[str, Any]]:
    setup_django()
    from oversell_app.models import SkuMetrics

    return list(SkuMetrics.objects.all().values())


def insert_action_log(
    *,
    local_sku: str,
    sales_tag: str,
    level: str,
    action: str,
    detail: str,
    dry_run: bool,
) -> None:
    setup_django()
    from oversell_app.models import ActionLog

    ActionLog.objects.create(
        local_sku=local_sku,
        sales_tag=sales_tag,
        level=level,
        action=action,
        detail=detail,
        dry_run=dry_run,
    )


def cooldown_ok(key: str, cooldown_seconds: float) -> bool:
    setup_django()
    import time

    from oversell_app.models import AlertCooldown

    now = time.time()
    row = AlertCooldown.objects.filter(cooldown_key=key).first()
    if row and now - float(row.last_sent_at) < cooldown_seconds:
        return False
    AlertCooldown.objects.update_or_create(
        cooldown_key=key,
        defaults={"last_sent_at": now},
    )
    return True


def db_backend_label() -> str:
    setup_django()
    from django.conf import settings

    db = settings.DATABASES["default"]
    return f"{db['ENGINE'].split('.')[-1]}://{db['HOST']}:{db['PORT']}/{db['NAME']}"


def mark_all_mapped_orders_stock_deducted() -> int:
    """
    基线同步后：已支付/在途等历史单视为已在蓝舸 avail 中体现，只打标不扣减。
    未支付单不在蓝舸出库里，不能打标——留给本地预扣。
    """
    setup_django()
    from oversell_app.models import OrderLine

    from . import config as cfg

    qs = (
        OrderLine.objects.exclude(local_sku__isnull=True)
        .exclude(local_sku="")
        .exclude(status__in=list(cfg.UNPAID_STATUSES | cfg.CANCELLED_STATUSES))
    )
    return qs.update(stock_deducted=True)


def list_orders_pending_stock_deduct(cancelled_statuses: frozenset[str] | set[str]) -> list[dict[str, Any]]:
    """待扣减：已映射且未扣；含未支付预占，排除取消。"""
    setup_django()
    from oversell_app.models import OrderLine

    qs = (
        OrderLine.objects.filter(stock_deducted=False)
        .exclude(local_sku__isnull=True)
        .exclude(local_sku="")
    )
    if cancelled_statuses:
        qs = qs.exclude(status__in=list(cancelled_statuses))
    return list(
        qs.values(
            "line_key",
            "order_id",
            "local_sku",
            "seller_sku",
            "qty",
            "status",
            "stock_deducted",
        )
    )


def list_orders_need_stock_restore(cancelled_statuses: frozenset[str] | set[str]) -> list[dict[str, Any]]:
    """已扣减但后来取消的订单，需要回加库存。"""
    setup_django()
    from oversell_app.models import OrderLine

    if not cancelled_statuses:
        return []
    qs = OrderLine.objects.filter(
        stock_deducted=True,
        status__in=list(cancelled_statuses),
    ).exclude(local_sku__isnull=True).exclude(local_sku="")
    return list(
        qs.values("line_key", "order_id", "local_sku", "seller_sku", "qty", "status")
    )


def apply_stock_deduct(line: dict[str, Any]) -> bool:
    """
    对单行订单扣减本地库存（支持命名多件 / ZH 组合 / 共同体择优）。
    已存在扣减日志则跳过（幂等）。返回是否实际扣减。
    """
    setup_django()
    from django.db import transaction
    from django.db.models import Q
    from django.utils import timezone
    from oversell_app.models import OrderLine, StockDeductionLog, StockSnapshot

    from .sku_alias import pick_deduct_sku
    from .sku_naming import expand_deduct_targets

    line_key = line["line_key"]
    ordered_sku = str(line.get("local_sku") or "").strip()
    seller_sku = str(line.get("seller_sku") or "").strip()
    line_qty = int(line.get("qty") or 1)
    if line_qty <= 0:
        return False

    if seller_sku:
        targets = expand_deduct_targets(seller_sku, line_qty=line_qty)
    elif ordered_sku:
        targets = [(ordered_sku, line_qty)]
    else:
        return False

    with transaction.atomic():
        existing = StockDeductionLog.objects.filter(action="deduct").filter(
            Q(pk=line_key) | Q(pk__startswith=f"{line_key}#part")
        )
        if existing.exists():
            OrderLine.objects.filter(pk=line_key).update(stock_deducted=True)
            return False

        did = False
        for i, (part_sku, need_qty) in enumerate(targets):
            log_key = line_key if len(targets) == 1 else f"{line_key}#part{i}"
            deduct_sku = pick_deduct_sku(part_sku, need_qty=need_qty)
            stock = (
                StockSnapshot.objects.select_for_update()
                .filter(pk=deduct_sku)
                .first()
            )
            if stock is None:
                stock = StockSnapshot.objects.create(
                    local_sku=deduct_sku,
                    avail=0,
                    source="local",
                    updated_at=timezone.now(),
                    **_stock_age_create_defaults(),
                )
            before = int(stock.avail or 0)
            after = before - int(need_qty)
            stock.avail = after
            stock.source = "local"
            stock.updated_at = timezone.now()
            stock.save(update_fields=["avail", "source", "updated_at"])

            StockDeductionLog.objects.create(
                line_key=log_key,
                order_id=str(line.get("order_id") or ""),
                local_sku=deduct_sku,
                ordered_local_sku=part_sku,
                qty=int(need_qty),
                avail_before=before,
                avail_after=after,
                action="deduct",
            )
            did = True

        if did:
            OrderLine.objects.filter(pk=line_key).update(
                stock_deducted=True,
                updated_at=timezone.now(),
            )
    return did


def apply_stock_restore(line: dict[str, Any]) -> bool:
    """取消单回加库存；按扣减日志（含组合多段）回加。"""
    setup_django()
    from django.db import transaction
    from django.db.models import Q
    from django.utils import timezone
    from oversell_app.models import OrderLine, StockDeductionLog, StockSnapshot

    line_key = line["line_key"]
    restore_marker = f"{line_key}#restore"

    with transaction.atomic():
        if StockDeductionLog.objects.filter(pk=restore_marker).exists():
            return False

        deduct_logs = list(
            StockDeductionLog.objects.filter(action="deduct")
            .filter(Q(pk=line_key) | Q(pk__startswith=f"{line_key}#part"))
            .order_by("line_key")
        )
        if not deduct_logs:
            OrderLine.objects.filter(pk=line_key).update(stock_deducted=False)
            return False

        # 占位，防止并发重复回加
        StockDeductionLog.objects.create(
            line_key=restore_marker,
            order_id=str(line.get("order_id") or ""),
            local_sku=str(deduct_logs[0].local_sku),
            ordered_local_sku="",
            qty=0,
            avail_before=0,
            avail_after=0,
            action="restore",
        )

        for i, dlog in enumerate(deduct_logs):
            local_sku = str(dlog.local_sku)
            qty = int(dlog.qty or 0)
            if qty <= 0:
                continue
            stock = (
                StockSnapshot.objects.select_for_update()
                .filter(pk=local_sku)
                .first()
            )
            if stock is None:
                continue
            before = int(stock.avail or 0)
            after = before + qty
            stock.avail = after
            stock.source = "local"
            stock.updated_at = timezone.now()
            stock.save(update_fields=["avail", "source", "updated_at"])
            detail_key = f"{line_key}#restore#part{i}"
            if detail_key == restore_marker:
                continue
            StockDeductionLog.objects.create(
                line_key=detail_key,
                order_id=str(line.get("order_id") or ""),
                local_sku=local_sku,
                ordered_local_sku=str(dlog.ordered_local_sku or ""),
                qty=qty,
                avail_before=before,
                avail_after=after,
                action="restore",
            )

        OrderLine.objects.filter(pk=line_key).update(
            stock_deducted=False,
            updated_at=timezone.now(),
        )
    return True
