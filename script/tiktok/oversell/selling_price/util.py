"""限价管理工具函数。"""

from __future__ import annotations

import hashlib
import re
from calendar import monthrange
from datetime import date, datetime
from typing import Any


def normalize_sku(raw: Any) -> str:
    s = str(raw or "").strip()
    if not s or s.lower() in {"none", "null", "-", "—"}:
        return ""
    s = re.sub(r"\s+", "", s)
    upper = s.upper()
    if upper.startswith("TK-"):
        return s[3:].strip()
    return s


def norm_header(value: Any) -> str:
    s = str(value or "").strip().lower()
    s = s.replace("（", "(").replace("）", ")")
    s = re.sub(r"\s+", "", s)
    return s


def parse_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "").replace("￥", "").replace("$", "")
    text = text.replace("MXN", "").replace("mxn", "").strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        m = re.search(r"-?\d+(?:\.\d+)?", text)
        if not m:
            return None
        try:
            return float(m.group(0))
        except ValueError:
            return None


def parse_int(value: Any) -> int | None:
    f = parse_float(value)
    if f is None:
        return None
    try:
        return int(round(f))
    except (TypeError, ValueError):
        return None


def parse_date(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        return None
    # Excel serial
    try:
        serial = float(text)
        if 20000 < serial < 80000:
            from datetime import timedelta

            return date(1899, 12, 30) + timedelta(days=int(serial))
    except ValueError:
        pass
    text = text.replace("/", "-").replace(".", "-")
    for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(text[:19], fmt).date()
        except ValueError:
            continue
    if re.match(r"^\d{4}-\d{1,2}-\d{1,2}", text):
        parts = text[:10].split("-")
        try:
            return date(int(parts[0]), int(parts[1]), int(parts[2]))
        except ValueError:
            return None
    return None


def add_months(d: date, months: int) -> date:
    """自然月加法（日溢出则落到当月最后一天）。"""
    y = d.year + (d.month - 1 + months) // 12
    m = (d.month - 1 + months) % 12 + 1
    last = monthrange(y, m)[1]
    return date(y, m, min(d.day, last))


def row_hash(parts: list[Any]) -> str:
    raw = "|".join("" if p is None else str(p) for p in parts)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def map_headers(
    header_row: list[Any],
    aliases: dict[str, tuple[str, ...]],
) -> dict[str, int]:
    """表头行 → {field: col_index}。"""
    out: dict[str, int] = {}
    normalized = [norm_header(h) for h in header_row]
    for field, names in aliases.items():
        for i, h in enumerate(normalized):
            if not h:
                continue
            for name in names:
                key = norm_header(name)
                if h == key or key in h or h in key:
                    out[field] = i
                    break
            if field in out:
                break
    return out


def cell(row: list[Any], idx: int | None) -> Any:
    if idx is None or idx < 0 or idx >= len(row):
        return None
    return row[idx]


def _cell_to_plain(value: Any) -> Any:
    """openpyxl 单元格 → 可序列化纯值（日期保持 date/datetime）。"""
    if value is None:
        return None
    if isinstance(value, (date, datetime, int, float, bool)):
        return value
    text = str(value).strip()
    return text if text else None


def workbook_to_rows(file_bytes: bytes, *, filename: str = "") -> list[list[Any]]:
    """
    解析上传文件为二维表（含表头）。
    支持 .xlsx / .xlsm；.csv / .txt 仍可用。
    """
    name = (filename or "").lower()
    if name.endswith((".xlsx", ".xlsm", ".xltx", ".xltm")) or (
        file_bytes[:2] == b"PK"
    ):
        from io import BytesIO

        from openpyxl import load_workbook

        wb = load_workbook(BytesIO(file_bytes), read_only=True, data_only=True)
        try:
            ws = wb.active
            rows: list[list[Any]] = []
            for row in ws.iter_rows(values_only=True):
                cells = [_cell_to_plain(c) for c in row]
                if any(c is not None and str(c).strip() != "" for c in cells):
                    rows.append(cells)
            return rows
        finally:
            wb.close()

    # CSV / TSV 回退
    import csv
    from io import StringIO

    try:
        text = file_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = file_bytes.decode("gbk", errors="ignore")
    dialect = csv.excel
    if "\t" in text.splitlines()[0] if text.splitlines() else "":
        dialect = csv.excel_tab
    return [list(r) for r in csv.reader(StringIO(text), dialect=dialect)]
