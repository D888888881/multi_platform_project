"""项目组退货率：Excel 导入、矩阵维护、毛利匹配。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .cost_catalog import FILE_DIR, _norm_sku

DEFAULT_REFUND_XLSX = FILE_DIR / "项目组退货率.xlsx"
_MONTH_HEADER_RE = re.compile(r"(\d+)\s*月")


def _parse_month_from_header(header: str) -> int | None:
    m = _MONTH_HEADER_RE.search(str(header or ""))
    if not m:
        return None
    try:
        return int(m.group(1))
    except ValueError:
        return None


def _safe_rate(value) -> float:
    try:
        if value is None or value == "":
            return 0.0
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def parse_refund_workbook(wb, *, default_year: int = 2025) -> tuple[list[dict], list[dict]]:
    """
    解析「项目组退货率.xlsx」。
    返回 (months, rows)：
    - months: [{year, month, label}, ...] 按 month 升序
    - rows: [{project_group, rates: {(year,month): rate}}, ...]
    """
    ws = wb.active
    header_row = None
    header_idx = 1
    for idx in (1, 2, 3):
        row = next(ws.iter_rows(min_row=idx, max_row=idx, values_only=True))
        cells = [str(c).strip() if c is not None else "" for c in row]
        if any("项目组" in c for c in cells) and any("退款率" in c for c in cells):
            header_row = cells
            header_idx = idx
            break
    if not header_row:
        raise ValueError("未找到表头行（需含 项目组 / N月退款率）")

    group_col = None
    month_cols: list[tuple[int, int, str]] = []
    for i, h in enumerate(header_row):
        if "项目组" in h:
            group_col = i
            continue
        m = _parse_month_from_header(h)
        if m is not None:
            month_cols.append((i, m, h))

    if group_col is None or not month_cols:
        raise ValueError("表头需包含 项目组* 与至少一列 N月退款率")

    month_cols.sort(key=lambda x: x[1])
    months = [
        {
            "year": int(default_year),
            "month": int(m),
            "label": label or f"{m}月退款率",
        }
        for _, m, label in month_cols
    ]

    rows: list[dict[str, Any]] = []
    for row in ws.iter_rows(min_row=header_idx + 1, values_only=True):
        if not row or group_col >= len(row):
            continue
        pg = str(row[group_col] or "").strip()
        if not pg or pg in {"TK结算维度", "项目组*"}:
            continue
        rates: dict[tuple[int, int], float] = {}
        for col_idx, m, _ in month_cols:
            if col_idx < len(row):
                rates[(int(default_year), int(m))] = _safe_rate(row[col_idx])
        rows.append({"project_group": pg[:64], "rates": rates})

    return months, rows


def read_refund_rows_from_excel(
    path: Path | None = None,
    *,
    default_year: int = 2025,
) -> tuple[list[dict], list[dict]]:
    from openpyxl import load_workbook

    file_path = Path(path) if path else DEFAULT_REFUND_XLSX
    if not file_path.exists():
        raise FileNotFoundError(f"未找到文件: {file_path}")
    wb = load_workbook(file_path, read_only=True, data_only=True)
    try:
        return parse_refund_workbook(wb, default_year=default_year)
    finally:
        wb.close()


def get_latest_month():
    from oversell_app.models import RefundRateMonth

    return RefundRateMonth.objects.order_by("-year", "-month").first()


def upsert_refund_matrix(
    months: list[dict],
    rows: list[dict],
    *,
    updated_by: str = "",
    replace_all: bool = False,
) -> dict[str, int]:
    from django.utils import timezone
    from oversell_app.models import ProjectGroupRefundRate, RefundRateMonth

    if replace_all:
        ProjectGroupRefundRate.objects.all().delete()
        RefundRateMonth.objects.all().delete()

    by_user = (updated_by or "")[:64]
    now = timezone.now()
    month_objs: dict[tuple[int, int], RefundRateMonth] = {}

    for m in months:
        y = int(m["year"])
        mo = int(m["month"])
        label = str(m.get("label") or f"{mo}月退款率")[:32]
        obj, _ = RefundRateMonth.objects.update_or_create(
            year=y,
            month=mo,
            defaults={"label": label, "updated_at": now},
        )
        month_objs[(y, mo)] = obj

    created = 0
    updated = 0
    for raw in rows:
        pg = str(raw.get("project_group") or "").strip()[:64]
        if not pg:
            continue
        rates = raw.get("rates") or {}
        for key, rate in rates.items():
            if isinstance(key, tuple):
                y, mo = int(key[0]), int(key[1])
            else:
                continue
            month_obj = month_objs.get((y, mo))
            if month_obj is None:
                month_obj, _ = RefundRateMonth.objects.get_or_create(
                    year=y,
                    month=mo,
                    defaults={"label": f"{mo}月退款率", "updated_at": now},
                )
                month_objs[(y, mo)] = month_obj
            obj, was_created = ProjectGroupRefundRate.objects.update_or_create(
                project_group=pg,
                month=month_obj,
                defaults={
                    "rate": _safe_rate(rate),
                    "updated_by": by_user,
                    "updated_at": now,
                },
            )
            if was_created:
                created += 1
            else:
                updated += 1

    return {
        "months": RefundRateMonth.objects.count(),
        "groups": ProjectGroupRefundRate.objects.values("project_group").distinct().count(),
        "cells_created": created,
        "cells_updated": updated,
    }


def ensure_seeded_from_excel(*, updated_by: str = "system", default_year: int = 2025):
    from oversell_app.models import RefundRateMonth

    if RefundRateMonth.objects.exists():
        return None
    if not DEFAULT_REFUND_XLSX.exists():
        return None
    months, rows = read_refund_rows_from_excel(default_year=default_year)
    stats = upsert_refund_matrix(months, rows, updated_by=updated_by, replace_all=False)
    return {"seeded": True, "source": str(DEFAULT_REFUND_XLSX), **stats}


def build_refund_rate_context() -> dict[str, Any]:
    """毛利计算用：SKU→项目组 + 最新月项目组退货率 + 默认率。"""
    from profit.formula_settings import load_rates
    from oversell_app.models import ProjectGroupRefundRate, PurchaseHeadwayCost

    default_rate = float(load_rates().get("refund_rate") or 0.02)
    latest = get_latest_month()
    group_rates: dict[str, float] = {}
    latest_label = ""
    if latest:
        latest_label = latest.label or f"{latest.month}月"
        group_rates = {
            str(r.project_group): float(r.rate or 0)
            for r in ProjectGroupRefundRate.objects.filter(month=latest)
        }
    sku_project_group: dict[str, str] = {}
    for sku, pg in PurchaseHeadwayCost.objects.exclude(project_group="").values_list(
        "local_sku", "project_group"
    ):
        sku_n = _norm_sku(sku)
        pg_s = str(pg or "").strip()
        if sku_n and pg_s:
            sku_project_group[sku_n] = pg_s

    return {
        "default_rate": default_rate,
        "latest_month": latest,
        "latest_label": latest_label,
        "group_rates": group_rates,
        "sku_project_group": sku_project_group,
    }


def resolve_refund_rate_for_local_sku(
    local_sku: str,
    ctx: dict[str, Any] | None,
    *,
    default: float | None = None,
) -> tuple[float, str]:
    """返回 (rate, project_group)；无匹配项目组时用 default。"""
    sku = _norm_sku(local_sku)
    fallback = float(default if default is not None else (ctx or {}).get("default_rate") or 0.02)
    if not ctx or not sku:
        return fallback, ""
    pg = str((ctx.get("sku_project_group") or {}).get(sku) or "").strip()
    if not pg:
        return fallback, ""
    rate = (ctx.get("group_rates") or {}).get(pg)
    if rate is None:
        return fallback, pg
    return float(rate), pg


def serialize_matrix() -> dict[str, Any]:
    from oversell_app.models import ProjectGroupRefundRate, RefundRateMonth
    from profit.formula_settings import load_rates

    ensure_seeded_from_excel()
    months_qs = RefundRateMonth.objects.order_by("year", "month")
    months = list(months_qs)
    latest = months[-1] if months else None
    month_payload = [
        {
            "id": m.id,
            "year": m.year,
            "month": m.month,
            "label": m.label or f"{m.month}月退款率",
            "is_latest": latest is not None and m.id == latest.id,
        }
        for m in months
    ]
    month_ids = [m.id for m in months]
    cells = ProjectGroupRefundRate.objects.select_related("month").filter(
        month_id__in=month_ids
    )
    by_group: dict[str, dict[int, float]] = {}
    for c in cells:
        by_group.setdefault(c.project_group, {})[c.month_id] = float(c.rate or 0)
    groups_sorted = sorted(by_group.keys())
    rows = []
    for pg in groups_sorted:
        rates = by_group.get(pg) or {}
        latest_rate = None
        if latest:
            latest_rate = rates.get(latest.id)
        rows.append(
            {
                "project_group": pg,
                "rates": {str(mid): rates.get(mid, 0.0) for mid in month_ids},
                "latest_rate": latest_rate,
            }
        )
    return {
        "months": month_payload,
        "latest_month_id": latest.id if latest else None,
        "default_rate": float(load_rates().get("refund_rate") or 0.02),
        "rows": rows,
        "source_file": str(DEFAULT_REFUND_XLSX),
        "source_file_exists": DEFAULT_REFUND_XLSX.exists(),
    }
