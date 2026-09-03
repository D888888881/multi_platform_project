"""库龄解析与合并：加权平均在库天数 + 分档件数。"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any


AGE_DAY_KEYS = (
    "stockAge",
    "stock_age",
    "stockAgeDays",
    "stock_age_days",
    "inventoryAge",
    "inventory_age",
    "inventoryAgeDays",
    "avgAge",
    "avg_age",
    "ageDays",
    "age_days",
    "age",
    "库龄",
    "平均库龄",
)

BUCKET_SPECS = (
    ("age_qty_0_30", ("age0To30", "age_0_30", "qty0To30", "qty_0_30", "ageQty030", "库存0_30", "0-30", "0_30")),
    ("age_qty_31_60", ("age31To60", "age_31_60", "qty31To60", "qty_31_60", "ageQty3160", "库存31_60", "31-60", "31_60")),
    ("age_qty_61_90", ("age61To90", "age_61_90", "qty61To90", "qty_61_90", "ageQty6190", "库存61_90", "61-90", "61_90")),
    (
        "age_qty_90_plus",
        ("age90Plus", "age_90_plus", "qty90Plus", "qty_90_plus", "ageQty90Plus", "库存90以上", "90+", "gt90", "over90"),
    ),
)

BATCH_LIST_KEYS = (
    "batchList",
    "batches",
    "inventoryAgeList",
    "inventoryAgeDetail",
    "ageList",
    "stockAgeList",
    "productStockAgeList",
)


def _as_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _as_int(value: Any) -> int:
    n = _as_float(value)
    if n is None:
        return 0
    return max(0, int(round(n)))


def _pick_number(data: dict[str, Any], keys: tuple[str, ...]) -> float | None:
    for key in keys:
        if key in data and data[key] not in (None, ""):
            num = _as_float(data[key])
            if num is not None:
                return num
    return None


def _days_from_date(value: Any, *, today: date | None = None) -> float | None:
    if value is None or value == "":
        return None
    today = today or date.today()
    if isinstance(value, datetime):
        return float(max(0, (today - value.date()).days))
    if isinstance(value, date):
        return float(max(0, (today - value).days))
    text = str(value).strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S"):
        try:
            dt = datetime.strptime(text[:19], fmt)
            return float(max(0, (today - dt.date()).days))
        except ValueError:
            continue
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return float(max(0, (today - dt.date()).days))
    except ValueError:
        return None


# 首页「库龄结构」图分档（按批次真实库龄天数统计件数/货值）
AGE_CHART_BUCKETS: tuple[tuple[str, float, float], ...] = (
    ("0-45", 0, 45),
    ("46-60", 46, 60),
    ("61-75", 61, 75),
    ("76-90", 76, 90),
    ("91-120", 91, 120),
    ("121-180", 121, 180),
    ("181-210", 181, 210),
    ("211-360", 211, 360),
    ("361+", 361, float("inf")),
)


def age_chart_bucket_key(age_days: float) -> str:
    age = max(0.0, float(age_days))
    for key, lo, hi in AGE_CHART_BUCKETS:
        if age >= lo and age <= hi:
            return key
    return "361+"


def normalize_age_batch_lines(raw: Any) -> list[dict[str, float | int]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, float | int]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        days = _as_float(item.get("days") if "days" in item else item.get("age_days"))
        qty = _as_int(item.get("qty"))
        if days is None or qty <= 0:
            continue
        out.append({"days": round(float(days), 2), "qty": qty})
    return out


def age_fields_from_batch_lines(
    lines: list[dict[str, Any]],
    *,
    source: str,
) -> dict[str, Any] | None:
    clean = normalize_age_batch_lines(lines)
    if not clean:
        return None
    total_qty = sum(int(x["qty"]) for x in clean)
    weighted = sum(float(x["days"]) * int(x["qty"]) for x in clean)
    buckets = {
        "age_qty_0_30": 0,
        "age_qty_31_60": 0,
        "age_qty_61_90": 0,
        "age_qty_90_plus": 0,
    }
    for row in clean:
        part = buckets_from_age_days(float(row["days"]), int(row["qty"]))
        for key, val in part.items():
            buckets[key] += int(val)
    return {
        "stock_age_days": round(weighted / total_qty, 2),
        **buckets,
        "age_batch_lines": clean,
        "age_source": source,
    }


def coarse_bucket_lines(
    b0: int,
    b1: int,
    b2: int,
    b3: int,
    *,
    age_days_fallback: float | None = None,
) -> list[dict[str, float | int]]:
    """四档仓龄字段 → 伪批次（无明细时的兜底）。"""
    lines: list[dict[str, float | int]] = []
    if b0 > 0:
        lines.append({"days": 15.0, "qty": b0})
    if b1 > 0:
        lines.append({"days": 45.0, "qty": b1})
    if b2 > 0:
        lines.append({"days": 75.0, "qty": b2})
    if b3 > 0:
        lines.append({"days": float(age_days_fallback or 120.0), "qty": b3})
    return lines


def accumulate_age_chart_buckets(
    bucket_qty: dict[str, int],
    bucket_value: dict[str, float],
    batch_lines: list[dict[str, Any]],
    unit_cost: float,
) -> tuple[float, int, float, int]:
    """按批次库龄写入图表分档；返回 (age_weight_sum, age_qty_sum, aged_90_value, aged_90_qty)。"""
    age_weight_sum = 0.0
    age_qty_sum = 0
    aged_90_value = 0.0
    aged_90_qty = 0
    for raw in normalize_age_batch_lines(batch_lines):
        days = float(raw["days"])
        qty = int(raw["qty"])
        key = age_chart_bucket_key(days)
        bucket_qty[key] = int(bucket_qty.get(key, 0)) + qty
        bucket_value[key] = float(bucket_value.get(key, 0.0)) + qty * unit_cost
        age_weight_sum += days * qty
        age_qty_sum += qty
        if days > 90:
            aged_90_qty += qty
            aged_90_value += qty * unit_cost
    return age_weight_sum, age_qty_sum, aged_90_value, aged_90_qty


def age_value_at_most_days(
    bucket_value: dict[str, float],
    *,
    max_days: float = 60,
) -> float:
    """库龄结构分档货值：统计库龄 ≤ max_days 的货值合计。"""
    total = 0.0
    for key, lo, hi in AGE_CHART_BUCKETS:
        if lo > max_days:
            break
        cap_hi = min(hi, max_days)
        if cap_hi < lo:
            continue
        total += float(bucket_value.get(key) or 0.0)
    return total


def parse_xinhong_inventory_age_batch(record: dict[str, Any]) -> tuple[str, float, int] | None:
    """芯宏 WMS InventoryAge 单行 = 一个批次（customer_sku + age_day + available_qty）。"""
    sku = str(record.get("customer_sku") or "").strip()
    qty = _as_int(record.get("available_qty"))
    if not sku or qty <= 0:
        return None
    days = _pick_number(record, ("age_day", "ageDay", "age_days", "stockAge"))
    if days is None:
        days = _days_from_date(record.get("putaway_at") or record.get("putawayAt"))
    if days is None:
        return None
    return sku, max(0.0, float(days)), qty


def parse_langex_portal_age_batch(record: dict[str, Any]) -> tuple[str, float, int] | None:
    """蓝舸门户 /api/age/query 单行 = 一个批次（sku + day + avail）。"""
    sku = str(record.get("code") or (record.get("item") or {}).get("code") or "").strip()
    qty = _as_int(record.get("avail"))
    if not sku or qty <= 0:
        return None
    days = _pick_number(record, ("day", "days", "ageDays", "age_days", "stockAge"))
    if days is None:
        days = _as_float(record.get("day"))
    if days is None:
        return None
    return sku, max(0.0, float(days)), qty


def parse_lingxing_stock_age_batch(record: dict[str, Any]) -> tuple[str, float, int] | None:
    """领星 pageStockAge 单行 = 一个批次（sku + 库龄天数 + 件数）。"""
    sku = str(record.get("sku") or "").strip()
    qty = _as_int(record.get("totalAmount"))
    if not sku or qty <= 0:
        return None
    age = _pick_number(record, AGE_DAY_KEYS)
    if age is None:
        age = _days_from_date(
            record.get("inboundDate")
            or record.get("inbound_date")
            or record.get("receiveDate")
            or record.get("firstInDate")
        )
    if age is None:
        return None
    return sku, max(0.0, float(age)), qty


def age_chart_bucket_label(key: str) -> str:
    if key.endswith("+"):
        return f"{key[:-1]}天+"
    return f"{key}天"


def age_chart_bucket_options() -> list[dict[str, float | int | str | None]]:
    """首页库龄结构图分档选项（供明细弹窗筛选）。"""
    out: list[dict[str, float | int | str | None]] = []
    for key, lo, hi in AGE_CHART_BUCKETS:
        out.append(
            {
                "key": key,
                "label": age_chart_bucket_label(key),
                "min_days": int(lo),
                "max_days": None if hi == float("inf") else int(hi),
            }
        )
    return out


def valid_age_chart_bucket_key(key: str) -> bool:
    needle = str(key or "").strip()
    if not needle:
        return False
    return any(needle == bkey for bkey, _, _ in AGE_CHART_BUCKETS)


def empty_age_chart_buckets() -> dict[str, int]:
    return {key: 0 for key, _, _ in AGE_CHART_BUCKETS}


def empty_age_chart_bucket_values() -> dict[str, float]:
    return {key: 0.0 for key, _, _ in AGE_CHART_BUCKETS}


def buckets_from_age_days(age_days: float, qty: int) -> dict[str, int]:
    qty = max(0, int(qty))
    out = {
        "age_qty_0_30": 0,
        "age_qty_31_60": 0,
        "age_qty_61_90": 0,
        "age_qty_90_plus": 0,
    }
    if qty <= 0:
        return out
    if age_days <= 30:
        out["age_qty_0_30"] = qty
    elif age_days <= 60:
        out["age_qty_31_60"] = qty
    elif age_days <= 90:
        out["age_qty_61_90"] = qty
    else:
        out["age_qty_90_plus"] = qty
    return out


def weighted_age_from_buckets(buckets: dict[str, int]) -> float | None:
    pairs = (
        (buckets.get("age_qty_0_30", 0), 15.0),
        (buckets.get("age_qty_31_60", 0), 45.0),
        (buckets.get("age_qty_61_90", 0), 75.0),
        (buckets.get("age_qty_90_plus", 0), 120.0),
    )
    total_qty = sum(q for q, _ in pairs)
    if total_qty <= 0:
        return None
    return sum(q * mid for q, mid in pairs) / total_qty


def extract_stock_age(
    record: dict[str, Any],
    *,
    avail: int = 0,
    detail: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """
    从蓝舸/领星库存原始行尽量提取库龄。
    返回: stock_age_days + 四个分档件数；解析不到则 None。
    """
    blobs: list[dict[str, Any]] = [record]
    if isinstance(detail, dict):
        blobs.append(detail)
    for nested_key in ("item", "productStockDtl", "stockAge", "inventoryAge"):
        nested = record.get(nested_key)
        if isinstance(nested, dict):
            blobs.append(nested)

    # 1) 批次列表：按数量加权
    for blob in blobs:
        for list_key in BATCH_LIST_KEYS:
            batches = blob.get(list_key)
            if not isinstance(batches, list) or not batches:
                continue
            weighted = 0.0
            total_qty = 0
            bucket_acc = {
                "age_qty_0_30": 0,
                "age_qty_31_60": 0,
                "age_qty_61_90": 0,
                "age_qty_90_plus": 0,
            }
            batch_lines: list[dict[str, float | int]] = []
            for batch in batches:
                if not isinstance(batch, dict):
                    continue
                qty = _as_int(
                    batch.get("qty")
                    or batch.get("quantity")
                    or batch.get("amount")
                    or batch.get("availableAmount")
                    or batch.get("stock")
                )
                age = _pick_number(
                    batch,
                    ("ageDays", "age_days", "stockAge", "inventoryAge", "days", "库龄"),
                )
                if age is None:
                    age = _days_from_date(
                        batch.get("inboundDate")
                        or batch.get("inbound_date")
                        or batch.get("receiveDate")
                        or batch.get("receiveTime")
                        or batch.get("produceDate")
                        or batch.get("firstInDate")
                    )
                if qty <= 0 or age is None:
                    continue
                total_qty += qty
                weighted += qty * float(age)
                batch_lines.append({"days": round(float(age), 2), "qty": qty})
                part = buckets_from_age_days(float(age), qty)
                for k, v in part.items():
                    bucket_acc[k] += v
            if total_qty > 0:
                return {
                    "stock_age_days": round(weighted / total_qty, 2),
                    **bucket_acc,
                    "age_batch_lines": batch_lines,
                    "age_source": "batch",
                }

    # 2) 分档件数
    for blob in blobs:
        buckets = {
            "age_qty_0_30": 0,
            "age_qty_31_60": 0,
            "age_qty_61_90": 0,
            "age_qty_90_plus": 0,
        }
        hit = False
        for field, keys in BUCKET_SPECS:
            val = _pick_number(blob, keys)
            if val is None:
                continue
            buckets[field] = _as_int(val)
            hit = True
        if hit and sum(buckets.values()) > 0:
            age = weighted_age_from_buckets(buckets)
            lines = coarse_bucket_lines(
                buckets["age_qty_0_30"],
                buckets["age_qty_31_60"],
                buckets["age_qty_61_90"],
                buckets["age_qty_90_plus"],
                age_days_fallback=age,
            )
            return {
                "stock_age_days": round(age, 2) if age is not None else None,
                **buckets,
                "age_batch_lines": lines,
                "age_source": "bucket",
            }

    # 3) 单一库龄天数
    for blob in blobs:
        age = _pick_number(blob, AGE_DAY_KEYS)
        if age is None:
            continue
        age_f = max(0.0, float(age))
        qty = max(0, int(avail))
        return {
            "stock_age_days": round(age_f, 2),
            **buckets_from_age_days(age_f, qty),
            "age_batch_lines": [{"days": round(age_f, 2), "qty": qty}],
            "age_source": "single",
        }

    return None


def merge_age_parts(
    parts: list[tuple[int, dict[str, Any] | None]],
) -> dict[str, Any] | None:
    """
    多仓合并：parts = [(qty, age_dict_or_none), ...]
    优先合并批次明细；无批次时按仓分量回退。
    """
    merged_lines: list[dict[str, Any]] = []
    sources: list[str] = []
    for qty, age in parts:
        q = max(0, int(qty or 0))
        if not age or q <= 0:
            continue
        lines = age.get("age_batch_lines")
        if isinstance(lines, list) and lines:
            merged_lines.extend(lines)
        else:
            days = _as_float(age.get("stock_age_days"))
            if days is not None:
                merged_lines.append({"days": float(days), "qty": q})
        src = str(age.get("age_source") or "").strip()
        if src:
            sources.append(src)
    if merged_lines:
        out = age_fields_from_batch_lines(
            merged_lines,
            source="+".join(dict.fromkeys(sources)) or "merged",
        )
        return out

    total_qty = 0
    weighted = 0.0
    buckets = {
        "age_qty_0_30": 0,
        "age_qty_31_60": 0,
        "age_qty_61_90": 0,
        "age_qty_90_plus": 0,
    }
    for qty, age in parts:
        q = max(0, int(qty or 0))
        if not age or q <= 0:
            continue
        days = _as_float(age.get("stock_age_days"))
        if days is None:
            continue
        total_qty += q
        weighted += q * float(days)
        for key in buckets:
            buckets[key] += _as_int(age.get(key))
    if total_qty <= 0:
        return None
    if sum(buckets.values()) <= 0:
        buckets = buckets_from_age_days(weighted / total_qty, total_qty)
    return {
        "stock_age_days": round(weighted / total_qty, 2),
        **buckets,
        "age_batch_lines": coarse_bucket_lines(
            buckets["age_qty_0_30"],
            buckets["age_qty_31_60"],
            buckets["age_qty_61_90"],
            buckets["age_qty_90_plus"],
            age_days_fallback=weighted / total_qty,
        ),
        "age_source": "+".join(dict.fromkeys(sources)) or "merged",
    }


def age_from_listed_at(listed_at: Any, avail: int) -> dict[str, Any] | None:
    """无仓龄字段时的兜底：用上架天数近似（仅作展示，source=listed_at）。"""
    days = _days_from_date(listed_at)
    qty = max(0, int(avail or 0))
    if days is None or qty <= 0:
        return None
    return {
        "stock_age_days": round(float(days), 2),
        **buckets_from_age_days(float(days), qty),
        "age_batch_lines": [{"days": round(float(days), 2), "qty": qty}],
        "age_source": "listed_at",
    }
