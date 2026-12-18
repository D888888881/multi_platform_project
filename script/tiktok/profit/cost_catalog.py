"""采购价 / 头程配置：DB 为主，Excel 可灌入与批量追加导入。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

# 与 tk_profit_calc 一致的文件定位
_ORDER_DIR = Path(__file__).resolve().parent.parent
_PROJECT_ROOT = Path(__file__).resolve().parents[3]
_FILE_CANDIDATES = (
    _ORDER_DIR.parent / "file",
    _PROJECT_ROOT / "script" / "file",
    _PROJECT_ROOT / "file",
)
FILE_DIR = next((p for p in _FILE_CANDIDATES if p.is_dir()), _FILE_CANDIDATES[0])
DEFAULT_PURCHASE_XLSX = FILE_DIR / "Inventory_SalesConsumption_Statistics_Table.xlsx"
DEFAULT_SKU_INFO_XLSX = FILE_DIR / "sku_info.xlsx"
PRIMARY_COST_XLSX = (
    DEFAULT_SKU_INFO_XLSX if DEFAULT_SKU_INFO_XLSX.exists() else DEFAULT_PURCHASE_XLSX
)

SKU_HEADERS = ("SKU", "sku", "Local SKU", "local_sku")
PURCHASE_HEADERS = ("采购单价￥", "采购单价", "采购价", "purchase_price", "purchase")
HEADWAY_HEADERS = ("头程单价￥", "头程单价", "头程", "headway_price", "headway")
PLATFORM_HEADERS = ("平台", "platform")

_maps_cache: tuple[dict[str, float], dict[str, float]] | None = None
_catalog_sku_set: set[str] | None = None
_catalog_sku_ci: dict[str, str] | None = None
_catalog_tag_map: dict[str, str] | None = None
_product_manage_sku_set: set[str] | None = None
_product_manage_sku_ci: dict[str, str] | None = None

# 多进程（web / celery / 脚本）各持一份内存缓存，别处改了产品信息后本进程需自行过期
_WHITELIST_CACHE_TTL_SEC = 60.0
_cache_loaded_at: dict[str, float] = {}


def _cache_fresh(name: str) -> bool:
    import time

    at = _cache_loaded_at.get(name)
    return at is not None and (time.monotonic() - at) < _WHITELIST_CACHE_TTL_SEC


def _cache_mark(name: str) -> None:
    import time

    _cache_loaded_at[name] = time.monotonic()


def invalidate_cost_cache() -> None:
    global _maps_cache, _catalog_sku_set, _catalog_sku_ci, _catalog_tag_map
    global _product_manage_sku_set, _product_manage_sku_ci
    _cache_loaded_at.clear()
    _maps_cache = None
    _catalog_sku_set = None
    _catalog_sku_ci = None
    _catalog_tag_map = None
    _product_manage_sku_set = None
    _product_manage_sku_ci = None
    try:
        import tk_profit_calc as calc

        calc._purchase_cache = None  # noqa: SLF001
    except Exception:
        pass


def _norm_sku(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value).strip()
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value == int(value):
            return str(int(value))
        return str(value).strip()
    text = str(value).strip()
    if text.endswith(".0") and text[:-2].isdigit():
        return text[:-2]
    return text


def _safe_float(value) -> float:
    try:
        if value is None or value == "":
            return 0.0
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _find_col(headers: list[str], candidates: tuple[str, ...]) -> int | None:
    stripped = [h.strip() for h in headers]
    for name in candidates:
        if name in stripped:
            return stripped.index(name)
    lower = [h.lower() for h in stripped]
    for name in candidates:
        key = name.strip().lower()
        if key in lower:
            return lower.index(key)
    return None


def parse_cost_rows_from_workbook(wb) -> list[dict[str, Any]]:
    ws = wb.active
    header_row = next(ws.iter_rows(min_row=1, max_row=1, values_only=True))
    headers = [str(c).strip() if c is not None else "" for c in header_row]
    sku_col = _find_col(headers, SKU_HEADERS)
    purchase_col = _find_col(headers, PURCHASE_HEADERS)
    headway_col = _find_col(headers, HEADWAY_HEADERS)
    platform_col = _find_col(headers, PLATFORM_HEADERS)
    if sku_col is None or purchase_col is None or headway_col is None:
        raise ValueError(
            "Excel 需包含列：SKU、采购单价￥、头程单价￥（表头名称需匹配）"
        )

    rows: list[dict[str, Any]] = []
    for row in ws.iter_rows(min_row=2, values_only=True):
        if not row or row[sku_col] is None:
            continue
        sku = _norm_sku(row[sku_col])
        if not sku:
            continue
        platform = ""
        if platform_col is not None and platform_col < len(row):
            platform = str(row[platform_col] or "").strip()
        rows.append(
            {
                "local_sku": sku,
                "platform": platform[:64],
                "purchase_price": _safe_float(row[purchase_col]),
                "headway_price": _safe_float(row[headway_col]),
            }
        )
    return rows


def read_rows_from_excel(path: Path | None = None) -> list[dict[str, Any]]:
    from openpyxl import load_workbook

    file_path = Path(path) if path else PRIMARY_COST_XLSX
    if not file_path.exists():
        raise FileNotFoundError(f"未找到文件: {file_path}")
    wb = load_workbook(file_path, read_only=True, data_only=True)
    try:
        try:
            from .sku_info_catalog import is_sku_info_workbook, parse_sku_info_workbook

            if is_sku_info_workbook(wb):
                return parse_sku_info_workbook(wb, xlsx_path=file_path)
        except ImportError:
            pass
        return parse_cost_rows_from_workbook(wb)
    finally:
        wb.close()


def upsert_rows(
    rows: list[dict[str, Any]],
    *,
    updated_by: str = "",
    mode: str = "append",
) -> dict[str, int]:
    if rows and any(
        k in (rows[0] or {})
        for k in ("project_group", "product_status", "spu", "product_name")
    ):
        try:
            from .sku_info_catalog import upsert_sku_info_rows

            return upsert_sku_info_rows(rows, updated_by=updated_by, mode=mode)
        except ImportError:
            pass
    """
    mode=append：已存在 SKU 更新价格，新 SKU 插入（不整表清空）。
    mode=replace_all：先清空再写入（仅内部/特殊用途）。
    """
    from django.utils import timezone
    from oversell_app.models import PurchaseHeadwayCost

    if mode == "replace_all":
        PurchaseHeadwayCost.objects.all().delete()

    created = 0
    updated = 0
    skipped = 0
    now = timezone.now()
    by_user = (updated_by or "")[:64]

    # 批量预取已有 SKU
    skus = [_norm_sku(r.get("local_sku")) for r in rows]
    skus = [s for s in skus if s]
    existing = {
        o.local_sku: o
        for o in PurchaseHeadwayCost.objects.filter(local_sku__in=set(skus))
    }

    to_create: list[PurchaseHeadwayCost] = []
    to_update: list[PurchaseHeadwayCost] = []

    seen: set[str] = set()
    for raw in rows:
        sku = _norm_sku(raw.get("local_sku"))
        if not sku or sku in seen:
            skipped += 1
            continue
        seen.add(sku)
        purchase = _safe_float(raw.get("purchase_price"))
        headway = _safe_float(raw.get("headway_price"))
        platform = str(raw.get("platform") or "").strip()[:64]

        obj = existing.get(sku)
        if obj is None:
            to_create.append(
                PurchaseHeadwayCost(
                    local_sku=sku,
                    platform=platform,
                    purchase_price=purchase,
                    headway_price=headway,
                    updated_by=by_user,
                    updated_at=now,
                    created_at=now,
                )
            )
            created += 1
        else:
            obj.platform = platform or obj.platform
            obj.purchase_price = purchase
            obj.headway_price = headway
            obj.updated_by = by_user
            obj.updated_at = now
            to_update.append(obj)
            updated += 1

    if to_create:
        PurchaseHeadwayCost.objects.bulk_create(to_create, batch_size=500)
    if to_update:
        PurchaseHeadwayCost.objects.bulk_update(
            to_update,
            ["platform", "purchase_price", "headway_price", "updated_by", "updated_at"],
            batch_size=500,
        )

    invalidate_cost_cache()
    return {
        "created": created,
        "updated": updated,
        "skipped": skipped,
        "total": PurchaseHeadwayCost.objects.count(),
    }


def ensure_seeded_from_excel(*, updated_by: str = "system") -> dict[str, Any] | None:
    """库为空且默认 Excel 存在时，自动灌入一次。"""
    from oversell_app.models import PurchaseHeadwayCost

    if PurchaseHeadwayCost.objects.exists():
        return None
    if not PRIMARY_COST_XLSX.exists():
        return None
    rows = read_rows_from_excel(PRIMARY_COST_XLSX)
    stats = upsert_rows(rows, updated_by=updated_by, mode="append")
    return {"seeded": True, "source": str(PRIMARY_COST_XLSX), **stats}


def load_price_maps(*, use_cache: bool = True) -> tuple[dict[str, float], dict[str, float]]:
    """供毛利计算：返回 (purchase_map, headway_map)。优先 DB。"""
    global _maps_cache
    if use_cache and _maps_cache is not None:
        return dict(_maps_cache[0]), dict(_maps_cache[1])

    purchase: dict[str, float] = {}
    headway: dict[str, float] = {}
    try:
        from django.apps import apps

        if apps.ready:
            from oversell_app.models import PurchaseHeadwayCost

            ensure_seeded_from_excel()
            for sku, p, h in PurchaseHeadwayCost.objects.values_list(
                "local_sku", "purchase_price", "headway_price"
            ):
                sku_n = _norm_sku(sku)
                if not sku_n:
                    continue
                purchase[sku_n] = float(p or 0)
                headway[sku_n] = float(h or 0)
    except Exception:
        pass

    if not purchase and not headway:
        # 回落读 Excel（Django 未就绪或库空且未能灌入）
        try:
            for row in read_rows_from_excel():
                sku = row["local_sku"]
                purchase[sku] = float(row["purchase_price"])
                headway[sku] = float(row["headway_price"])
        except Exception:
            pass

    if use_cache:
        _maps_cache = (dict(purchase), dict(headway))
    return dict(purchase), dict(headway)


def load_catalog_local_sku_set(*, use_cache: bool = True) -> set[str]:
    """毛利配置「产品信息」Tab 全部 local_sku（货盘白名单）。"""
    global _catalog_sku_set, _catalog_sku_ci
    if use_cache and _catalog_sku_set is not None and _cache_fresh("catalog_sku"):
        return set(_catalog_sku_set)

    skus: set[str] = set()
    ci: dict[str, str] = {}
    try:
        from django.apps import apps

        if apps.ready:
            from oversell_app.models import PurchaseHeadwayCost

            ensure_seeded_from_excel()
            for raw in PurchaseHeadwayCost.objects.values_list("local_sku", flat=True):
                sku = _norm_sku(raw)
                if not sku:
                    continue
                skus.add(sku)
                low = sku.lower()
                if low not in ci:
                    ci[low] = sku
    except Exception:
        pass

    if not skus:
        try:
            for row in read_rows_from_excel():
                sku = _norm_sku(row.get("local_sku"))
                if sku:
                    skus.add(sku)
                    ci.setdefault(sku.lower(), sku)
        except Exception:
            pass

    if use_cache:
        _catalog_sku_set = set(skus)
        _catalog_sku_ci = dict(ci)
        _cache_mark("catalog_sku")
    return set(skus)


def catalog_local_sku_key(local_sku: str) -> str | None:
    """若在产品信息白名单内，返回库内规范写法。"""
    s = _norm_sku(local_sku)
    if not s:
        return None
    skus = load_catalog_local_sku_set()
    if s in skus:
        return s
    ci = _catalog_sku_ci or {}
    return ci.get(s.lower())


def is_catalog_local_sku(local_sku: str) -> bool:
    """
    是否为毛利配置「产品信息」中的本地 SKU。
    多产品映射表成员：其 canonical 在白名单内也算。
    """
    key = catalog_local_sku_key(local_sku)
    if key:
        return True
    s = _norm_sku(local_sku)
    if not s:
        return False
    try:
        from oversell.sku_alias import community_canonical

        canon = _norm_sku(community_canonical(s))
        if canon and catalog_local_sku_key(canon):
            return True
    except Exception:
        pass
    return False


def invalidate_product_manage_cache() -> None:
    global _product_manage_sku_set, _product_manage_sku_ci
    _product_manage_sku_set = None
    _product_manage_sku_ci = None


def load_product_manage_sku_set(*, use_cache: bool = True) -> set[str]:
    """毛利配置「产品管理」Tab 全部 local_sku（多仓主数据）。"""
    global _product_manage_sku_set, _product_manage_sku_ci
    if use_cache and _product_manage_sku_set is not None and _cache_fresh("pm_sku"):
        return set(_product_manage_sku_set)

    skus: set[str] = set()
    ci: dict[str, str] = {}
    try:
        from django.apps import apps

        if apps.ready:
            from oversell_app.models import LangexProduct

            for raw in LangexProduct.objects.values_list("local_sku", flat=True):
                sku = _norm_sku(raw)
                if not sku:
                    continue
                skus.add(sku)
                low = sku.lower()
                if low not in ci:
                    ci[low] = sku
    except Exception:
        pass

    if use_cache:
        _product_manage_sku_set = set(skus)
        _product_manage_sku_ci = dict(ci)
        _cache_mark("pm_sku")
    return set(skus)


def product_manage_local_sku_key(local_sku: str) -> str | None:
    """若在产品管理白名单内，返回库内规范写法。"""
    s = _norm_sku(local_sku)
    if not s:
        return None
    skus = load_product_manage_sku_set()
    if s in skus:
        return s
    ci = _product_manage_sku_ci or {}
    return ci.get(s.lower())


def is_product_manage_local_sku(local_sku: str) -> bool:
    """是否为毛利配置「产品管理」中的本地 SKU。"""
    if product_manage_local_sku_key(local_sku):
        return True
    s = _norm_sku(local_sku)
    if not s:
        return False
    try:
        from oversell.sku_alias import community_canonical

        canon = _norm_sku(community_canonical(s))
        if canon and product_manage_local_sku_key(canon):
            return True
    except Exception:
        pass
    return False


def known_local_sku_key(local_sku: str) -> str | None:
    """产品信息或产品管理任一侧白名单内的规范 SKU。"""
    return catalog_local_sku_key(local_sku) or product_manage_local_sku_key(local_sku)


def is_known_local_sku(local_sku: str) -> bool:
    """
    是否为有效本地 SKU：产品信息或产品管理任一有即认可。
    多产品共同体成员：canonical 在任一侧白名单内亦认可。
    """
    if is_catalog_local_sku(local_sku):
        return True
    if is_product_manage_local_sku(local_sku):
        return True
    s = _norm_sku(local_sku)
    if not s:
        return False
    try:
        from oversell.sku_alias import community_canonical

        canon = _norm_sku(community_canonical(s))
        if canon and known_local_sku_key(canon):
            return True
    except Exception:
        pass
    return False


def _norm_product_tag(raw: str | None) -> str:
    t = str(raw or "").strip()
    return t if t else "未匹配"


def load_catalog_product_tag_map(*, use_cache: bool = True) -> dict[str, str]:
    """local_sku → 产品标签（毛利配置 / 产品信息）。"""
    global _catalog_tag_map
    if use_cache and _catalog_tag_map is not None and _cache_fresh("catalog_tag"):
        return dict(_catalog_tag_map)

    tags: dict[str, str] = {}
    try:
        from django.apps import apps

        if apps.ready:
            from oversell_app.models import PurchaseHeadwayCost

            ensure_seeded_from_excel()
            for raw_sku, raw_tag in PurchaseHeadwayCost.objects.values_list(
                "local_sku", "product_tag"
            ):
                sku = _norm_sku(raw_sku)
                if not sku:
                    continue
                tags[sku] = _norm_product_tag(raw_tag)
    except Exception:
        pass

    if use_cache:
        _catalog_tag_map = dict(tags)
        _cache_mark("catalog_tag")
    return dict(tags)


def catalog_product_tag_options() -> list[str]:
    """产品信息中出现过的不重复产品标签（含「未匹配」）。"""
    seen: set[str] = set()
    out: list[str] = []
    for tag in load_catalog_product_tag_map().values():
        if tag in seen:
            continue
        seen.add(tag)
        out.append(tag)
    preferred = ["主推", "新品", "清货", "未匹配"]
    ordered = [t for t in preferred if t in seen]
    for t in sorted(seen):
        if t not in ordered:
            ordered.append(t)
    return ordered


def product_tag_for_local_sku(
    local_sku: str,
    *,
    members: list[str] | None = None,
    tag_map: dict[str, str] | None = None,
) -> str:
    """按产品信息表解析 SKU 产品标签。"""
    tags = tag_map if tag_map is not None else load_catalog_product_tag_map()
    candidates: list[str] = []
    for raw in [local_sku, *(members or [])]:
        s = _norm_sku(raw)
        if not s:
            continue
        if s not in candidates:
            candidates.append(s)
        key = catalog_local_sku_key(s)
        if key and key not in candidates:
            candidates.append(key)
    try:
        from oversell.sku_alias import community_canonical

        canon = _norm_sku(community_canonical(local_sku))
        if canon and canon not in candidates:
            candidates.append(canon)
            ck = catalog_local_sku_key(canon)
            if ck and ck not in candidates:
                candidates.append(ck)
    except Exception:
        pass
    for cand in candidates:
        hit = tags.get(cand)
        if hit and hit != "未匹配":
            return hit
    key = catalog_local_sku_key(local_sku) or _norm_sku(local_sku)
    return tags.get(key, "未匹配")


def catalog_product_info(local_sku: str) -> dict[str, str]:
    """产品信息摘要（名称、标签等；产品管理侧补品名/来源）。"""
    key = known_local_sku_key(local_sku) or _norm_sku(local_sku)
    if not key:
        return {}
    out: dict[str, str] = {
        "local_sku": key,
        "product_tag": product_tag_for_local_sku(key),
    }
    try:
        from oversell_app.models import LangexProduct, PurchaseHeadwayCost

        row = (
            PurchaseHeadwayCost.objects.filter(local_sku=key)
            .values("local_sku", "product_name", "product_tag", "spu", "project_group")
            .first()
        )
        if row:
            out.update(
                {
                    "local_sku": str(row.get("local_sku") or key),
                    "product_name": str(row.get("product_name") or ""),
                    "product_tag": _norm_product_tag(row.get("product_tag")),
                    "spu": str(row.get("spu") or ""),
                    "project_group": str(row.get("project_group") or ""),
                }
            )
        prod = (
            LangexProduct.objects.filter(local_sku=key)
            .values("product_name", "source")
            .first()
        )
        if prod:
            if not out.get("product_name") and prod.get("product_name"):
                out["product_name"] = str(prod.get("product_name") or "")
            src = str(prod.get("source") or "").strip()
            if src:
                out["warehouse_source"] = src
        return out
    except Exception:
        return out


def serialize_item(obj, *, request=None) -> dict[str, Any]:
    image_url = ""
    if getattr(obj, "image_file", "") or getattr(obj, "image_key", ""):
        image_url = f"/api/tiktok/profit/sku-info/image/{obj.id}/"
    return {
        "id": obj.id,
        "local_sku": obj.local_sku,
        "platform": obj.platform or "",
        "purchase_price": float(obj.purchase_price or 0),
        "headway_price": float(obj.headway_price or 0),
        "total_cost": float(getattr(obj, "total_cost", 0) or 0),
        "product_name": getattr(obj, "product_name", "") or "",
        "image_key": getattr(obj, "image_key", "") or "",
        "image_url": image_url,
        "size_cm": getattr(obj, "size_cm", "") or "",
        "volume_m3": float(getattr(obj, "volume_m3", 0) or 0),
        "weight_kg": float(getattr(obj, "weight_kg", 0) or 0),
        "warehouse_op_fee_mxn": float(getattr(obj, "warehouse_op_fee_mxn", 0) or 0),
        "listed_at": obj.listed_at.isoformat() if getattr(obj, "listed_at", None) else None,
        "spu": getattr(obj, "spu", "") or "",
        "spu_name": getattr(obj, "spu_name", "") or "",
        "project_group": getattr(obj, "project_group", "") or "",
        "product_status": getattr(obj, "product_status", "") or "",
        "product_tag": getattr(obj, "product_tag", "") or "",
        "updated_by": obj.updated_by or "",
        "updated_at": obj.updated_at.isoformat() if obj.updated_at else None,
        "created_at": obj.created_at.isoformat() if obj.created_at else None,
    }


def create_or_update_one(
    *,
    local_sku: str,
    purchase_price: float,
    headway_price: float,
    platform: str = "",
    updated_by: str = "",
    create_only: bool = False,
    extra: dict[str, Any] | None = None,
) -> tuple[Any, bool]:
    """返回 (obj, created)。create_only=True 时已存在则报错。"""
    from django.utils import timezone
    from oversell_app.models import PurchaseHeadwayCost

    sku = _norm_sku(local_sku)
    if not sku:
        raise ValueError("SKU 不能为空")
    now = timezone.now()
    by_user = (updated_by or "")[:64]
    extra = dict(extra or {})
    existing = PurchaseHeadwayCost.objects.filter(local_sku=sku).first()

    def _apply_extra(obj) -> None:
        for key in (
            "product_name",
            "size_cm",
            "spu",
            "spu_name",
            "project_group",
            "product_status",
            "product_tag",
            "total_cost",
            "weight_kg",
            "volume_m3",
            "warehouse_op_fee_mxn",
        ):
            if key in extra:
                setattr(obj, key, extra[key])
        if "listed_at" in extra:
            obj.listed_at = extra["listed_at"]

    if existing:
        if create_only:
            raise ValueError(f"SKU 已存在: {sku}")
        existing.platform = (platform or existing.platform or "")[:64]
        existing.purchase_price = float(purchase_price)
        existing.headway_price = float(headway_price)
        if not extra.get("total_cost"):
            existing.total_cost = float(purchase_price) + float(headway_price)
        _apply_extra(existing)
        existing.updated_by = by_user
        existing.updated_at = now
        existing.save()
        invalidate_cost_cache()
        return existing, False

    total = float(extra.get("total_cost") or (purchase_price + headway_price))
    obj = PurchaseHeadwayCost(
        local_sku=sku,
        platform=(platform or "")[:64],
        purchase_price=float(purchase_price),
        headway_price=float(headway_price),
        total_cost=total,
        updated_by=by_user,
        updated_at=now,
        created_at=now,
    )
    _apply_extra(obj)
    obj.save()
    invalidate_cost_cache()
    return obj, True
