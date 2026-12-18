"""sku_info.xlsx 产品信息：解析、图片提取、导入。"""

from __future__ import annotations

import re
import shutil
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from typing import Any
from zipfile import ZipFile

from .cost_catalog import (
    FILE_DIR,
    PRIMARY_COST_XLSX,
    _find_col,
    _norm_sku,
    _safe_float,
    invalidate_cost_cache,
)

DEFAULT_SKU_INFO_XLSX = FILE_DIR / "sku_info.xlsx"
SKU_INFO_MEDIA_SUBDIR = "sku_info_images"
_DISPIMG_RE = re.compile(r'DISPIMG\s*\(\s*"([^"]+)"', re.I)

SKU_INFO_HEADERS = {
    "sku": ("SKU", "sku"),
    "image": ("图片",),
    "product_name": ("中文名称", "品名"),
    "size_cm": ("尺寸(厘米)", "尺寸"),
    "volume_m3": ("单产品体积m³", "单产品体积m3"),
    "weight_kg": ("重量(KG)", "重量(kg)", "重量"),
    "warehouse_op_fee_mxn": ("海外仓操作费/MXN", "海外仓操作费"),
    "listed_at": ("上架时间",),
    "spu": ("SPU",),
    "spu_name": ("货号名称",),
    "project_group": ("项目组",),
    "product_status": ("产品状态",),
    "product_tag": ("产品标签",),
    "purchase_price": ("单个采购成本￥", "采购单价￥", "采购单价", "采购价"),
    "headway_price": ("单个头程成本￥", "头程单价￥", "头程单价", "头程"),
    "total_cost": ("单个成本合计￥", "成本合计"),
}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def extract_dispimg_id(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    m = _DISPIMG_RE.search(text)
    return m.group(1).strip() if m else ""


def _parse_listed_at(value: Any):
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip()
        if not text:
            return None
        dt = None
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%Y/%m/%d"):
            try:
                dt = datetime.strptime(text[:19], fmt)
                break
            except ValueError:
                continue
        if dt is None:
            return None
    try:
        from django.utils import timezone as dj_tz

        if dj_tz.is_naive(dt):
            return dj_tz.make_aware(dt, dj_tz.get_current_timezone())
    except Exception:
        pass
    return dt


def _norm_spu(value: Any) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, float) and value == int(value):
        return str(int(value))
    if isinstance(value, int):
        return str(value)
    text = str(value).strip()
    if text.endswith(".0") and text[:-2].isdigit():
        return text[:-2]
    return text


def _norm_text(value: Any, *, max_len: int = 256) -> str:
    text = str(value or "").strip()
    if text in {"#N/A", "#NA", "N/A"}:
        return ""
    return text[:max_len]


def build_dispimg_media_map(xlsx_path: Path) -> dict[str, str]:
    """解析 WPS cellimages，返回 image_id -> xl/media/... 路径（zip 内）。"""
    path = Path(xlsx_path)
    if not path.exists():
        return {}
    out: dict[str, str] = {}
    with ZipFile(path) as z:
        if "xl/cellimages.xml" not in z.namelist():
            return {}
        rels: dict[str, str] = {}
        rel_root = ET.fromstring(z.read("xl/_rels/cellimages.xml.rels"))
        for rel in rel_root:
            if _local(rel.tag) != "Relationship":
                continue
            rid = rel.get("Id") or ""
            target = (rel.get("Target") or "").lstrip("/")
            if rid and target:
                rels[rid] = target

        root = ET.fromstring(z.read("xl/cellimages.xml"))
        for cell_image in root.iter():
            if _local(cell_image.tag) != "cellImage":
                continue
            image_id = ""
            embed = ""
            for node in cell_image.iter():
                tag = _local(node.tag)
                if tag == "cNvPr" and not image_id:
                    image_id = (node.get("name") or "").strip()
                elif tag == "blip" and not embed:
                    embed = node.get(
                        "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed"
                    ) or node.get("embed") or ""
            target = rels.get(embed or "")
            if image_id and target:
                out[image_id] = target
    return out


def materialize_sku_info_images(
    xlsx_path: Path,
    *,
    media_subdir: str = SKU_INFO_MEDIA_SUBDIR,
    image_ids: set[str] | None = None,
) -> dict[str, str]:
    """将 zip 内图片复制到 MEDIA_ROOT，返回 image_id -> 相对路径。"""
    from django.conf import settings

    zip_map = build_dispimg_media_map(xlsx_path)
    if not zip_map:
        return {}

    dest_root = Path(settings.MEDIA_ROOT) / media_subdir
    dest_root.mkdir(parents=True, exist_ok=True)
    out: dict[str, str] = {}
    wanted = image_ids or set(zip_map.keys())
    with ZipFile(xlsx_path) as z:
        for image_id, target in zip_map.items():
            if image_id not in wanted:
                continue
            zip_path = f"xl/{target.lstrip('/')}"
            if zip_path not in z.namelist():
                continue
            filename = Path(target).name
            rel_path = f"{media_subdir}/{filename}"
            dest = dest_root / filename
            if not dest.exists():
                with z.open(zip_path) as src, open(dest, "wb") as dst:
                    shutil.copyfileobj(src, dst)
            out[image_id] = rel_path
    return out


def _detect_header_row(ws) -> tuple[int, list[str]]:
    for row_idx in (1, 2, 3):
        row = next(ws.iter_rows(min_row=row_idx, max_row=row_idx, values_only=True))
        headers = [str(c).strip() if c is not None else "" for c in row]
        if _find_col(headers, SKU_INFO_HEADERS["sku"]) is not None and (
            _find_col(headers, SKU_INFO_HEADERS["purchase_price"]) is not None
            or _find_col(headers, ("采购单价￥",))
        ):
            return row_idx, headers
    header_row = next(ws.iter_rows(min_row=1, max_row=1, values_only=True))
    headers = [str(c).strip() if c is not None else "" for c in header_row]
    return 1, headers


def parse_sku_info_workbook(wb, *, xlsx_path: Path | None = None) -> list[dict[str, Any]]:
    ws = wb.active
    header_row_idx, headers = _detect_header_row(ws)
    cols = {key: _find_col(headers, names) for key, names in SKU_INFO_HEADERS.items()}
    if cols["sku"] is None:
        raise ValueError("Excel 需包含 SKU 列")
    if cols["purchase_price"] is None or cols["headway_price"] is None:
        raise ValueError("Excel 需包含 单个采购成本￥ / 单个头程成本￥ 列")

    image_ids: set[str] = set()
    raw_rows: list[dict[str, Any]] = []
    for row in ws.iter_rows(min_row=header_row_idx + 1, values_only=True):
        if not row or row[cols["sku"]] is None:
            continue
        sku = _norm_sku(row[cols["sku"]])
        if not sku:
            continue

        def _cell(name: str, default: Any = "") -> Any:
            idx = cols.get(name)
            if idx is None or idx >= len(row):
                return default
            return row[idx]

        image_raw = _cell("image")
        image_key = extract_dispimg_id(image_raw)
        if image_key:
            image_ids.add(image_key)

        purchase = _safe_float(_cell("purchase_price"))
        headway = _safe_float(_cell("headway_price"))
        total = _safe_float(_cell("total_cost"))
        if total <= 0 and (purchase > 0 or headway > 0):
            total = purchase + headway

        raw_rows.append(
            {
                "local_sku": sku,
                "platform": "",
                "purchase_price": purchase,
                "headway_price": headway,
                "total_cost": total,
                "product_name": _norm_text(_cell("product_name"), max_len=256),
                "image_key": image_key,
                "image_file": "",
                "size_cm": _norm_text(_cell("size_cm"), max_len=64),
                "volume_m3": _safe_float(_cell("volume_m3")),
                "weight_kg": _safe_float(_cell("weight_kg")),
                "warehouse_op_fee_mxn": _safe_float(_cell("warehouse_op_fee_mxn")),
                "listed_at": _parse_listed_at(_cell("listed_at")),
                "spu": _norm_spu(_cell("spu"))[:64],
                "spu_name": _norm_text(_cell("spu_name"), max_len=256),
                "project_group": _norm_text(_cell("project_group"), max_len=64),
                "product_status": _norm_text(_cell("product_status"), max_len=64),
                "product_tag": _norm_text(_cell("product_tag"), max_len=64),
            }
        )

    image_map: dict[str, str] = {}
    if xlsx_path and image_ids:
        image_map = materialize_sku_info_images(
            Path(xlsx_path),
            image_ids=image_ids,
        )
    for row in raw_rows:
        key = str(row.get("image_key") or "")
        if key and key in image_map:
            row["image_file"] = image_map[key]
    return raw_rows


def read_rows_from_sku_info_excel(path: Path | None = None) -> list[dict[str, Any]]:
    from openpyxl import load_workbook

    file_path = Path(path) if path else DEFAULT_SKU_INFO_XLSX
    if not file_path.exists():
        raise FileNotFoundError(f"未找到文件: {file_path}")
    wb = load_workbook(file_path, read_only=True, data_only=True)
    try:
        return parse_sku_info_workbook(wb, xlsx_path=file_path)
    finally:
        wb.close()


def is_sku_info_workbook(wb) -> bool:
    ws = wb.active
    _, headers = _detect_header_row(ws)
    return _find_col(headers, SKU_INFO_HEADERS["project_group"]) is not None


def upsert_sku_info_rows(
    rows: list[dict[str, Any]],
    *,
    updated_by: str = "",
    mode: str = "append",
) -> dict[str, int]:
    from django.utils import timezone
    from oversell_app.models import PurchaseHeadwayCost

    if mode == "replace_all":
        PurchaseHeadwayCost.objects.all().delete()

    created = 0
    updated = 0
    skipped = 0
    now = timezone.now()
    by_user = (updated_by or "")[:64]

    skus = [_norm_sku(r.get("local_sku")) for r in rows]
    skus = [s for s in skus if s]
    existing = {
        o.local_sku: o
        for o in PurchaseHeadwayCost.objects.filter(local_sku__in=set(skus))
    }

    update_fields = [
        "platform",
        "purchase_price",
        "headway_price",
        "total_cost",
        "product_name",
        "image_key",
        "image_file",
        "size_cm",
        "volume_m3",
        "weight_kg",
        "warehouse_op_fee_mxn",
        "listed_at",
        "spu",
        "spu_name",
        "project_group",
        "product_status",
        "product_tag",
        "updated_by",
        "updated_at",
    ]

    to_create: list[PurchaseHeadwayCost] = []
    to_update: list[PurchaseHeadwayCost] = []
    seen: set[str] = set()

    for raw in rows:
        sku = _norm_sku(raw.get("local_sku"))
        if not sku or sku in seen:
            skipped += 1
            continue
        seen.add(sku)

        values = {
            "platform": str(raw.get("platform") or "").strip()[:64],
            "purchase_price": _safe_float(raw.get("purchase_price")),
            "headway_price": _safe_float(raw.get("headway_price")),
            "total_cost": _safe_float(raw.get("total_cost")),
            "product_name": str(raw.get("product_name") or "")[:256],
            "image_key": str(raw.get("image_key") or "")[:128],
            "image_file": str(raw.get("image_file") or "")[:256],
            "size_cm": str(raw.get("size_cm") or "")[:64],
            "volume_m3": _safe_float(raw.get("volume_m3")),
            "weight_kg": _safe_float(raw.get("weight_kg")),
            "warehouse_op_fee_mxn": _safe_float(raw.get("warehouse_op_fee_mxn")),
            "listed_at": raw.get("listed_at"),
            "spu": str(raw.get("spu") or "")[:64],
            "spu_name": str(raw.get("spu_name") or "")[:256],
            "project_group": str(raw.get("project_group") or "")[:64],
            "product_status": str(raw.get("product_status") or "")[:64],
            "product_tag": str(raw.get("product_tag") or "")[:64],
        }

        obj = existing.get(sku)
        if obj is None:
            to_create.append(
                PurchaseHeadwayCost(
                    local_sku=sku,
                    updated_by=by_user,
                    updated_at=now,
                    created_at=now,
                    **values,
                )
            )
            created += 1
        else:
            keep_img = (obj.image_key, obj.image_file) if obj.image_source in ("tiktok", "manual") else None
            for k, v in values.items():
                setattr(obj, k, v)
            if keep_img:
                # 商品链接图 / 手工图不被 Excel 重新导入覆盖
                obj.image_key, obj.image_file = keep_img
            if not values["image_file"] and obj.image_file:
                pass
            elif not values["image_file"]:
                obj.image_file = obj.image_file or ""
            obj.updated_by = by_user
            obj.updated_at = now
            to_update.append(obj)
            updated += 1

    if to_create:
        PurchaseHeadwayCost.objects.bulk_create(to_create, batch_size=500)
    if to_update:
        PurchaseHeadwayCost.objects.bulk_update(
            to_update,
            update_fields,
            batch_size=500,
        )

    invalidate_cost_cache()
    return {
        "created": created,
        "updated": updated,
        "skipped": skipped,
        "total": PurchaseHeadwayCost.objects.count(),
    }


def list_sku_info_filter_options() -> dict[str, list[str]]:
    from oversell_app.models import PurchaseHeadwayCost

    def _distinct(field: str) -> list[str]:
        vals = (
            PurchaseHeadwayCost.objects.exclude(**{field: ""})
            .values_list(field, flat=True)
            .distinct()
            .order_by(field)
        )
        return [str(v) for v in vals if str(v).strip() and str(v).strip() not in {"#N/A"}]

    return {
        "project_groups": _distinct("project_group"),
        "product_statuses": _distinct("product_status"),
        "product_tags": _distinct("product_tag"),
    }
