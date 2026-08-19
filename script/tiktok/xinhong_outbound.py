"""芯宏 OMS 出库拉取（美妆3号仓）。"""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

import requests

from fetch_config import DETAIL_WORKERS

LIST_URL = "https://oms.xhsnw.com/api/omsoutbound/outbound/order/proxy/list"
DETAIL_URL = "https://oms.xhsnw.com/api/omsoutbound/outbound/query/order/product"

HEADERS = {
    "accept": "application/json, text/plain, */*",
    "accept-language": "zh-CN,zh;q=0.9,en;q=0.8,en-GB;q=0.7,en-US;q=0.6",
    "content-type": "application/json",
    "origin": "https://oms.xhsnw.com",
    "referer": "https://oms.xhsnw.com/",
    "user-agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/150.0.0.0 Safari/537.36 Edg/150.0.0.0"
    ),
    "token": (
        "eyJ0eXAiOiJKV1QiLCJhbGciOiJIUzI1NiJ9.eyJDT05URU5UIjp7ImF1dGhDb2RlIjoiMjA3OTAyNjU4MTY1MTkwMjQ2NCIsImlzQWRtaW4iOiIxIiwiaXNUb3VyaXN0IjowLCJtb2JpbGUiOiIxMzMxNjUwMzE5MyIsIm5hbWUiOiLmrabmsYnkupHluIYiLCJzZWxsZXJDb2RlIjoiWEgwNDI2Iiwic3lzdGVtIjoib21zIiwic3lzdGVtSWQiOjIsInRlbmFudENvZGUiOiJ4aHMiLCJ0eXBlIjowLCJ1c2VySWQiOiI3NTgzNjE1NzA0MjkzNzQ0NjQwIiwidmFudGFDb2RlIjoiIn0sImV4cCI6MTc4NDU5OTkzOH0.Jpf8xLu0sLEYg4pPYmPSzomrmi15rj50XTh9gz4-HGg"

    ),
}

COOKIES = {
    "Hm_lvt_7cc020f1a9da4a0c73162fd42ac84233": "1783567595",
    "HMACCOUNT": "949CAE7CB69976AC",
    "Hm_lpvt_7cc020f1a9da4a0c73162fd42ac84233": "1783654845",
    "laravel_session": (
        "eyJpdiI6Imk3YzRjMFNibFIyamk3VytHV2J1aUE9PSIsInZhbHVlIjoiN1lMWDVKek1QRThHYkRWeUVvT3BLR1gweU85QlRiN1NRYU1CWGprTDU4amlWbW8xTzh2ZjlTNlBTeXdqU3pxbFpyVm1tb2diZVRaVGRJZjFqbVdvVGVaYWtvY29EU0tNWFVZY29oU2V3ZWNRMEFJbTJjQkRrMHliTUQ1bmhmRXYiLCJtYWMiOiJlOTM1YzY0NjQ1NWFhZWYwZWI5MzBmZjE4ZWE4NzQwYTlhNWZhMWZiZTc2NzI3ZmFiNTM3NDRkODkyYTI2YTRlIiwidGFnIjoiIn0%3D"
    ),
}

WAREHOUSE_LABEL = "美妆3号仓"


def _build_list_payload(
    current: int,
    size: int,
    start_time: str,
    end_time: str,
) -> str:
    payload = {
        "date_value": [start_time, end_time],
        "date_key": "created_at",
        "code_value": "",
        "code_key": "outbound_order_code",
        "sku_value": "",
        "sku_key": "customer_sku",
        "manage_code": [],
        "document_source": "",
        "warehouse_code": [],
        "logistics_method": "",
        "forecast_type": "",
        "outbound_order_status": "",
        "exception_type": "",
        "orderBy": {},
        "current": current,
        "size": size,
        "platform_code": [],
        "insurance_status": [],
    }
    return json.dumps(payload, separators=(",", ":"))


def fetch_outbound_list_page(
    current: int = 1,
    size: int = 300,
    start_time: str = "2026-06-01 00:00:00",
    end_time: str = "2026-06-07 23:59:59",
) -> dict[str, Any]:
    response = requests.post(
        LIST_URL,
        headers=HEADERS,
        cookies=COOKIES,
        data=_build_list_payload(current, size, start_time, end_time),
        timeout=(10, 40),
    )
    response.raise_for_status()
    result = response.json()
    if result.get("code") not in (0, 200, "0", "200", None):
        raise RuntimeError(f"芯宏出库列表失败: {result}")
    return result


def fetch_outbound_product_detail(outbound_order_code: str) -> list[dict[str, Any]]:
    payload = json.dumps({"outboundOrderCode": outbound_order_code}, separators=(",", ":"))
    response = requests.post(
        DETAIL_URL,
        headers=HEADERS,
        cookies=COOKIES,
        data=payload,
        timeout=(10, 40),
    )
    response.raise_for_status()
    result = response.json()
    return result.get("data") or []


def fetch_all_outbound_list(
    start_time: str,
    end_time: str,
    *,
    page_size: int = 300,
    page_sleep: float = 0.2,
    verbose: bool = True,
) -> list[dict[str, Any]]:
    all_items: list[dict[str, Any]] = []
    current = 1
    while True:
        result = fetch_outbound_list_page(current, page_size, start_time, end_time)
        data = result.get("data") or {}
        items = data.get("list") or []
        if not items and current == 1:
            break
        all_items.extend(items)
        if verbose:
            print(f"[芯宏-3号仓] 第 {current} 页: {len(items)} 条，累计 {len(all_items)}")
        if len(items) < page_size:
            break
        current += 1
        time.sleep(page_sleep)
    if verbose:
        print(f"[芯宏-3号仓] 列表拉取完成，共 {len(all_items)} 条")
    return all_items


def _resolve_local_sku(item: dict[str, Any]) -> str | None:
    outbound_code = item.get("outbound_order_code")
    if not outbound_code:
        return None
    try:
        products = fetch_outbound_product_detail(outbound_code)
    except requests.RequestException:
        return None
    if not products:
        return None
    sku = products[0].get("customerSku")
    return str(sku).strip() if sku else None


def fetch_xinhong_outbound_index(
    start_time: str,
    end_time: str,
    *,
    page_size: int = 300,
    detail_workers: int = DETAIL_WORKERS,
    verbose: bool = True,
) -> list[dict[str, Any]]:
    """拉取芯宏出库并解析 tracking_id → local_sku。"""
    items = fetch_all_outbound_list(
        start_time,
        end_time,
        page_size=page_size,
        verbose=verbose,
    )
    entries: list[dict[str, Any]] = []

    def _build_entry(item: dict[str, Any]) -> dict[str, Any] | None:
        tracking_id = item.get("tracking_number")
        if not tracking_id:
            return None
        local_sku = _resolve_local_sku(item)
        if not local_sku:
            return None
        return {
            "tracking_id": str(tracking_id).strip(),
            "local_sku": local_sku,
            "warehouse": WAREHOUSE_LABEL,
            "source": "xinhong",
            "outbound_order_code": item.get("outbound_order_code"),
        }

    with ThreadPoolExecutor(max_workers=detail_workers) as executor:
        futures = [executor.submit(_build_entry, item) for item in items]
        for future in as_completed(futures):
            entry = future.result()
            if entry:
                entries.append(entry)

    if verbose:
        print(f"[芯宏-3号仓] 解析完成，有效 tracking 匹配 {len(entries)} 条")
    return entries
