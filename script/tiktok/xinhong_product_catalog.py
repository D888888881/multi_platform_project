"""芯宏商品主数据（产品管理同步）：WMS Open API，不依赖网页 JWT。"""

from __future__ import annotations

import json
from typing import Any

from xinhong_open_api import load_xinhong_credential, wms_post
from xinhong_outbound import WAREHOUSE_LABEL

PRODUCT_LIST_PATH = "/v2/scmproduct/getProductList"
DEFAULT_PAGE_SIZE = 100


def _safe_float(value: Any) -> float:
    try:
        if value is None or value == "":
            return 0.0
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _pick_dim(record: dict[str, Any], *keys: str) -> float:
    for key in keys:
        v = _safe_float(record.get(key))
        if v > 0:
            return v
    return 0.0


def parse_xinhong_product_record(record: dict[str, Any]) -> dict[str, Any] | None:
    """芯宏商品行 → 产品管理字段（local_sku 优先 customer_sku）。"""
    customer_sku = str(record.get("customer_sku") or "").strip()
    sku = customer_sku or str(record.get("sku") or "").strip()
    if not sku:
        return None
    name = str(record.get("name_cn") or record.get("name_en") or "").strip()
    return {
        "local_sku": sku,
        "product_name": name[:512],
        "weight_kg": _pick_dim(
            record, "package_weight", "received_weight", "net_weight"
        ),
        "length_cm": _pick_dim(
            record, "package_length", "received_length", "net_length"
        ),
        "width_cm": _pick_dim(record, "package_width", "received_width", "net_width"),
        "height_cm": _pick_dim(
            record, "package_height", "received_height", "net_height"
        ),
        "warehouse_label": WAREHOUSE_LABEL or "芯宏",
    }


def fetch_xinhong_product_page(
    *,
    current: int = 1,
    size: int = DEFAULT_PAGE_SIZE,
    sku_value: str = "",
) -> tuple[list[dict[str, Any]], int]:
    payload: dict[str, Any] = {"current": int(current), "size": int(size)}
    if sku_value:
        payload["customer_sku"] = sku_value
    result = wms_post(PRODUCT_LIST_PATH, payload, load_xinhong_credential())
    data = result.get("data") or {}
    rows = list(data.get("list") or data.get("records") or [])
    try:
        total = int(data.get("total") or data.get("count") or len(rows))
    except (TypeError, ValueError):
        total = len(rows)
    return rows, total


def fetch_all_xinhong_products(*, verbose: bool = True) -> dict[str, dict[str, Any]]:
    """{local_sku: product_fields}。"""
    out: dict[str, dict[str, Any]] = {}
    page = 1
    total = 0
    while True:
        rows, total = fetch_xinhong_product_page(current=page, size=DEFAULT_PAGE_SIZE)
        if not rows:
            break
        for row in rows:
            parsed = parse_xinhong_product_record(row)
            if not parsed:
                continue
            sku = parsed["local_sku"]
            if sku in out:
                existing = out[sku]
                labels = {
                    existing.get("warehouse_label") or "",
                    parsed.get("warehouse_label") or "",
                }
                existing["warehouse_label"] = ",".join(sorted(x for x in labels if x))
                if not existing.get("product_name") and parsed.get("product_name"):
                    existing["product_name"] = parsed["product_name"]
                for dim in ("weight_kg", "length_cm", "width_cm", "height_cm"):
                    if float(existing.get(dim) or 0) <= 0 and float(parsed.get(dim) or 0) > 0:
                        existing[dim] = parsed[dim]
            else:
                out[sku] = parsed
        if verbose:
            print(
                f"[芯宏] 商品第 {page} 页 +{len(rows)}，累计 SKU {len(out)} / total≈{total}"
            )
        if len(rows) < DEFAULT_PAGE_SIZE:
            break
        if total and page * DEFAULT_PAGE_SIZE >= total:
            break
        page += 1
    if verbose:
        print(f"[芯宏] 商品主数据 {len(out)} 条")
    return out
