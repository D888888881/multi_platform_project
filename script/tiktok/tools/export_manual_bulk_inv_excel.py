"""导出近两天 manual_one / bulk_set 库存调整 → Excel。"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, time
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "multi_platform_project.settings")

import django

django.setup()

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from oversell_app.models import InventoryAdjustLog

tz = ZoneInfo("Asia/Shanghai")
now = datetime.now(tz)
today_start = datetime.combine(now.date(), time.min, tz)
yesterday_start = today_start - timedelta(days=1)
tomorrow_start = today_start + timedelta(days=1)

qs = (
    InventoryAdjustLog.objects.filter(
        action_code__in=["manual_one", "bulk_set"],
        dry_run=False,
        ok=True,
        skipped=False,
        computed_at__gte=yesterday_start,
        computed_at__lt=tomorrow_start,
    )
    .order_by("local_sku", "shop_id", "product_id", "sku_id", "computed_at")
)

# --- SKU 汇总 ---
sku_rows: dict[str, dict] = {}
for r in qs:
    sku = str(r.local_sku or "").strip()
    if not sku:
        continue
    row = sku_rows.setdefault(
        sku,
        {
            "local_sku": sku,
            "link_count": 0,
            "log_count": 0,
            "bulk_set_count": 0,
            "manual_one_count": 0,
            "first_at": None,
            "last_at": None,
        },
    )
    row["log_count"] += 1
    if r.action_code == "bulk_set":
        row["bulk_set_count"] += 1
    elif r.action_code == "manual_one":
        row["manual_one_count"] += 1
    ts = r.computed_at
    if ts:
        if row["first_at"] is None or ts < row["first_at"]:
            row["first_at"] = ts
        if row["last_at"] is None or ts > row["last_at"]:
            row["last_at"] = ts

# --- 链接去重 ---
links_seen: set[tuple[str, str, str]] = set()
link_items: list[InventoryAdjustLog] = []
for r in qs:
    key = (r.shop_id, r.product_id, r.sku_id)
    if key in links_seen:
        continue
    links_seen.add(key)
    link_items.append(r)
    sku = str(r.local_sku or "").strip()
    if sku in sku_rows:
        sku_rows[sku]["link_count"] += 1

out_dir = ROOT / "script" / "tiktok" / "file"
out_dir.mkdir(parents=True, exist_ok=True)
out_path = out_dir / f"manual_bulk_inv_{yesterday_start.date().strftime('%Y%m%d')}_{today_start.date().strftime('%Y%m%d')}.xlsx"

wb = Workbook()
header_font = Font(bold=True)

# Sheet 1: SKU
ws_sku = wb.active
ws_sku.title = "SKU"
sku_headers = [
    "本地SKU",
    "链接数",
    "日志条数",
    "批量设库存次数",
    "手动改库存次数",
    "首次执行时间",
    "末次执行时间",
]
ws_sku.append(sku_headers)
for cell in ws_sku[1]:
    cell.font = header_font

for sku in sorted(sku_rows.keys()):
    row = sku_rows[sku]
    ws_sku.append(
        [
            row["local_sku"],
            row["link_count"],
            row["log_count"],
            row["bulk_set_count"],
            row["manual_one_count"],
            row["first_at"].astimezone(tz).strftime("%Y-%m-%d %H:%M:%S")
            if row["first_at"]
            else "",
            row["last_at"].astimezone(tz).strftime("%Y-%m-%d %H:%M:%S")
            if row["last_at"]
            else "",
        ]
    )

# Sheet 2: 链接
ws_link = wb.create_sheet("链接")
link_headers = [
    "本地SKU",
    "卖家SKU",
    "店铺ID",
    "店铺名",
    "商品ID",
    "SKU ID",
    "操作类型",
    "改前库存",
    "改后库存",
    "执行时间",
]
ws_link.append(link_headers)
for cell in ws_link[1]:
    cell.font = header_font

for r in link_items:
    ws_link.append(
        [
            r.local_sku,
            r.seller_sku,
            r.shop_id,
            r.shop_name,
            r.product_id,
            r.sku_id,
            "批量设库存" if r.action_code == "bulk_set" else "手动改库存",
            r.qty_before,
            r.qty_after,
            r.computed_at.astimezone(tz).strftime("%Y-%m-%d %H:%M:%S")
            if r.computed_at
            else "",
        ]
    )

# 列宽
for ws in (ws_sku, ws_link):
    for col in range(1, ws.max_column + 1):
        letter = get_column_letter(col)
        max_len = len(str(ws.cell(1, col).value or ""))
        for row_idx in range(2, min(ws.max_row, 200) + 1):
            val = ws.cell(row_idx, col).value
            if val is not None:
                max_len = max(max_len, min(len(str(val)), 48))
        ws.column_dimensions[letter].width = min(max(max_len + 2, 10), 42)

wb.save(out_path)
print(str(out_path))
print(f"SKU={len(sku_rows)} LINKS={len(link_items)} LOGS={qs.count()}")
