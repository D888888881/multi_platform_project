"""芯宏 WMS Open API：accessToken + 库存 InventorySearch。"""

from __future__ import annotations

import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

TENANT_BASE_DEFAULT = "https://open-tenant-api.xhsnw.com"
WMS_BASE_DEFAULT = "https://open-wms-api.xhsnw.com"
DEFAULT_PAGE_SIZE = 100
HTTP_TIMEOUT = (15, 60)
AUTH_TYPE_WMS = "client_code"
TOKEN_SKEW_SECONDS = 120

_DEFAULT_SECRET_FILE = Path(__file__).resolve().parent / "file" / "芯宏密钥.txt"

_token_lock = threading.Lock()
_cached_token: str | None = None
_cached_exp_ts: float = 0.0
_cached_client_code: str | None = None


class XinhongOpenAPIError(RuntimeError):
    pass


@dataclass(frozen=True)
class XinhongCredential:
    label: str
    client_code: str
    secret_id: str
    secret_key: str


def load_xinhong_credential(
    secret_file: str | Path | None = None,
) -> XinhongCredential:
    """读取芯宏应用密钥（环境变量单账号 或 芯宏密钥.txt）。"""
    env_code = os.environ.get("XINHONG_CLIENT_CODE", "").strip()
    env_id = os.environ.get("XINHONG_SECRET_ID", "").strip()
    env_key = os.environ.get("XINHONG_SECRET_KEY", "").strip()
    env_label = os.environ.get("XINHONG_ACCOUNT_LABEL", "芯宏").strip() or "芯宏"
    if env_code and env_id and env_key:
        return XinhongCredential(env_label, env_code, env_id, env_key)

    path = Path(secret_file) if secret_file else _DEFAULT_SECRET_FILE
    if not path.exists():
        raise XinhongOpenAPIError(
            f"找不到芯宏密钥文件: {path}（或设置 XINHONG_CLIENT_CODE / SECRET_ID / SECRET_KEY）"
        )

    text = path.read_text(encoding="utf-8").strip()
    blocks = [b.strip() for b in re.split(r"\n\s*\n", text) if b.strip()]
    block = blocks[0]
    lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
    label = "芯宏"
    client_code = secret_id = secret_key = ""
    for ln in lines:
        if m := re.match(r"clientCode\s*[：:]\s*(\S+)", ln, re.I):
            client_code = m.group(1).strip()
        elif m := re.match(r"secretId\s*[：:]\s*(\S+)", ln, re.I):
            secret_id = m.group(1).strip()
        elif m := re.match(r"secretKey\s*[：:]\s*(\S+)", ln, re.I):
            secret_key = m.group(1).strip()
        elif not re.match(r"(clientCode|secretId|secretKey)\s*[：:]", ln, re.I):
            label = ln
    if not (client_code and secret_id and secret_key):
        raise XinhongOpenAPIError(f"密钥文件格式错误: {path}")
    return XinhongCredential(label, client_code, secret_id, secret_key)


def _parse_expiration(exp_str: str | None) -> float:
    if not exp_str:
        return 0.0
    from datetime import datetime

    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            dt = datetime.strptime(str(exp_str).strip(), fmt)
            return dt.timestamp()
        except ValueError:
            continue
    return 0.0


def fetch_access_token(
    cred: XinhongCredential,
    *,
    tenant_base: str = TENANT_BASE_DEFAULT,
    force_refresh: bool = False,
) -> tuple[str, float]:
    """返回 (accessToken, expire_timestamp)。"""
    global _cached_token, _cached_exp_ts, _cached_client_code
    now = time.time()
    with _token_lock:
        if (
            not force_refresh
            and _cached_token
            and _cached_client_code == cred.client_code
            and _cached_exp_ts > now + TOKEN_SKEW_SECONDS
        ):
            return _cached_token, _cached_exp_ts

    url = tenant_base.rstrip("/") + "/action/tenant/token/credential"
    resp = requests.post(
        url,
        json={
            "authType": "1",
            "clientCode": cred.client_code,
            "secretId": cred.secret_id,
            "secretKey": cred.secret_key,
        },
        timeout=HTTP_TIMEOUT,
    )
    if resp.status_code >= 400:
        raise XinhongOpenAPIError(f"获取 Token HTTP {resp.status_code}: {resp.text[:200]}")
    body = resp.json()
    if body.get("code") != 200:
        raise XinhongOpenAPIError(
            f"获取 Token 失败: code={body.get('code')} msg={body.get('message')}"
        )
    data = body.get("data") or {}
    token = str(data.get("accessToken") or "").strip()
    if not token:
        raise XinhongOpenAPIError("获取 Token 失败: accessToken 为空")
    exp_ts = _parse_expiration(data.get("accessTokenExpiration"))
    if exp_ts <= 0:
        exp_ts = now + 6 * 3600

    with _token_lock:
        _cached_token = token
        _cached_exp_ts = exp_ts
        _cached_client_code = cred.client_code
    return token, exp_ts


def build_wms_headers(client_code: str, access_token: str) -> dict[str, str]:
    return {
        "Content-Type": "application/json",
        "AUTH-TOKEN": access_token,
        "CLIENT-CODE": client_code,
        "AUTH-TYPE": AUTH_TYPE_WMS,
    }


def wms_post(
    path: str,
    payload: dict[str, Any],
    cred: XinhongCredential,
    *,
    wms_base: str = WMS_BASE_DEFAULT,
    tenant_base: str = TENANT_BASE_DEFAULT,
    retry_on_auth: bool = True,
) -> dict[str, Any]:
    token, _ = fetch_access_token(cred, tenant_base=tenant_base)
    url = wms_base.rstrip("/") + path
    resp = requests.post(
        url,
        headers=build_wms_headers(cred.client_code, token),
        json=payload,
        timeout=HTTP_TIMEOUT,
    )
    if resp.status_code >= 400:
        raise XinhongOpenAPIError(f"WMS HTTP {resp.status_code} {path}: {resp.text[:240]}")
    body = resp.json()
    code = body.get("code")
    if code in (0, 200, "0", "200"):
        return body
    status = body.get("status")
    if status in (51001, "51001") and retry_on_auth:
        fetch_access_token(cred, tenant_base=tenant_base, force_refresh=True)
        return wms_post(
            path,
            payload,
            cred,
            wms_base=wms_base,
            tenant_base=tenant_base,
            retry_on_auth=False,
        )
    raise XinhongOpenAPIError(
        f"WMS 失败 {path}: code={code} status={status} msg={body.get('msg') or body.get('message')}"
    )


def fetch_inventory_page(
    page: int,
    *,
    page_size: int = DEFAULT_PAGE_SIZE,
    warehouse_code: str = "",
    sku: str = "",
    customer_sku: str = "",
    cred: XinhongCredential,
    wms_base: str = WMS_BASE_DEFAULT,
    tenant_base: str = TENANT_BASE_DEFAULT,
) -> tuple[list[dict[str, Any]], int]:
    size = max(1, min(100, int(page_size)))
    result = wms_post(
        "/v2/scminventory/InventorySearch",
        {
            "warehouse_code": warehouse_code or "",
            "sku": sku or "",
            "customer_sku": customer_sku or "",
            "current": max(1, int(page)),
            "size": size,
        },
        cred,
        wms_base=wms_base,
        tenant_base=tenant_base,
    )
    data = result.get("data") or {}
    records = list(data.get("list") or [])
    total = int(data.get("total") or 0)
    return records, total


def fetch_inventory_age_page(
    page: int,
    *,
    page_size: int = DEFAULT_PAGE_SIZE,
    warehouse_code: str = "",
    sku: str = "",
    customer_sku: str = "",
    cred: XinhongCredential,
    wms_base: str = WMS_BASE_DEFAULT,
    tenant_base: str = TENANT_BASE_DEFAULT,
) -> tuple[list[dict[str, Any]], int]:
    size = max(1, min(100, int(page_size)))
    result = wms_post(
        "/v2/scminventory/InventoryAge",
        {
            "warehouse_code": warehouse_code or "",
            "sku": sku or "",
            "customer_sku": customer_sku or "",
            "current": max(1, int(page)),
            "size": size,
        },
        cred,
        wms_base=wms_base,
        tenant_base=tenant_base,
    )
    data = result.get("data") or {}
    records = list(data.get("list") or [])
    total = int(data.get("total") or 0)
    return records, total


def fetch_xinhong_age_by_sku(
    cred: XinhongCredential | None = None,
    *,
    page_size: int = DEFAULT_PAGE_SIZE,
    verbose: bool = True,
    wms_base: str = WMS_BASE_DEFAULT,
    tenant_base: str = TENANT_BASE_DEFAULT,
) -> dict[str, dict[str, Any]]:
    """
    芯宏 WMS 库龄批次 → {customer_sku: age_fields（含 age_batch_lines）}。
    """
    from collections import defaultdict

    from oversell.stock_age import age_fields_from_batch_lines, parse_xinhong_inventory_age_batch

    cred = cred or load_xinhong_credential()
    batches: dict[str, list[dict[str, float | int]]] = defaultdict(list)
    page = 1
    total = 0
    fetched = 0
    while True:
        records, total = fetch_inventory_age_page(
            page,
            page_size=page_size,
            cred=cred,
            wms_base=wms_base,
            tenant_base=tenant_base,
        )
        if verbose and page == 1:
            print(f"[芯宏-{cred.label}] 库龄共 {total} 批次")
        for record in records:
            parsed = parse_xinhong_inventory_age_batch(record)
            if not parsed:
                continue
            sku, days, qty = parsed
            batches[sku].append({"days": round(float(days), 2), "qty": qty})
        if not records:
            break
        fetched += len(records)
        if total and fetched >= total:
            break
        if not total and len(records) < page_size:
            break
        page += 1

    out: dict[str, dict[str, Any]] = {}
    for sku, lines in batches.items():
        merged = age_fields_from_batch_lines(lines, source="xinhong")
        if merged:
            out[sku] = merged
    if verbose:
        batch_rows = sum(len(v) for v in batches.values())
        print(f"[芯宏] 库龄 {batch_rows} 批次 → {len(out)} 个 SKU")
    return out


def parse_inventory_record(record: dict[str, Any]) -> dict[str, Any] | None:
    customer_sku = str(record.get("customer_sku") or "").strip()
    if not customer_sku:
        return None
    try:
        avail = int(float(record.get("csg_available_qty") or 0))
    except (TypeError, ValueError):
        avail = 0
    try:
        to_ship = int(float(record.get("csg_to_be_shipped_qty") or 0))
    except (TypeError, ValueError):
        to_ship = 0
    wh = str(record.get("warehouse_code") or "").strip()
    return {
        "local_sku": customer_sku,
        "avail": avail,
        "lock": to_ship,
        "broken": 0,
        "warehouse": wh,
        "source": "xinhong",
        "warehouse_sku": str(record.get("sku") or "").strip(),
    }


def _merge_stock_entries(existing: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    whs = list(existing.get("warehouses") or [])
    wh = str(incoming.get("warehouse") or "").strip()
    if wh and wh not in whs:
        whs.append(wh)
    return {
        **existing,
        "avail": int(existing.get("avail") or 0) + int(incoming.get("avail") or 0),
        "lock": int(existing.get("lock") or 0) + int(incoming.get("lock") or 0),
        "broken": int(existing.get("broken") or 0) + int(incoming.get("broken") or 0),
        "warehouse": "+".join(whs) if whs else incoming.get("warehouse"),
        "warehouses": whs,
        "source": "xinhong",
    }


def fetch_xinhong_stock_map(
    cred: XinhongCredential | None = None,
    *,
    page_size: int = DEFAULT_PAGE_SIZE,
    verbose: bool = True,
    wms_base: str = WMS_BASE_DEFAULT,
    tenant_base: str = TENANT_BASE_DEFAULT,
) -> dict[str, dict[str, Any]]:
    """
    全量分页拉取芯宏 WMS 库存。

    同一 customer_sku 多仓/多行：csg_available_qty 累加。
    """
    cred = cred or load_xinhong_credential()
    stock_map: dict[str, dict[str, Any]] = {}
    merged = 0
    page = 1
    total = 0
    fetched = 0
    while True:
        records, total = fetch_inventory_page(
            page,
            page_size=page_size,
            cred=cred,
            wms_base=wms_base,
            tenant_base=tenant_base,
        )
        if verbose:
            print(
                f"[芯宏-{cred.label}] 库存第 {page} 页 {len(records)} 条"
                f"{f' / 共 {total}' if total else ''}"
            )
        for record in records:
            parsed = parse_inventory_record(record)
            if not parsed:
                continue
            sku = parsed["local_sku"]
            if sku in stock_map:
                stock_map[sku] = _merge_stock_entries(stock_map[sku], parsed)
                merged += 1
            else:
                wh = str(parsed.get("warehouse") or "").strip()
                parsed["warehouses"] = [wh] if wh else []
                stock_map[sku] = parsed
        if not records:
            break
        fetched += len(records)
        if total and fetched >= total:
            break
        if not total and len(records) < page_size:
            break
        page += 1

    if verbose:
        print(
            f"[芯宏] 库存 SKU 数: {len(stock_map)}"
            f"{f'（合并 {merged} 次' if merged else ''}"
            f"{')' if merged else ''}"
        )
    return stock_map


DEFAULT_PLATFORM_CODE = "TikTok"
ORDER_SEARCH_BATCH = 20
WAREHOUSE_LABEL = "美妆3号仓"


def _extract_local_sku_from_order_row(row: dict[str, Any]) -> str | None:
    """OrderSearch 文档未列 SKU，兼容未文档化字段。"""
    for key in ("skuDetailList", "orderSkuList", "skuList", "productList"):
        items = row.get(key)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            sku = item.get("customerSku") or item.get("customer_sku") or item.get("sku")
            if sku:
                return str(sku).strip()
    sku = row.get("customerSku") or row.get("customer_sku")
    return str(sku).strip() if sku else None


def parse_outbound_order_row(
    row: dict[str, Any],
    *,
    warehouse: str = WAREHOUSE_LABEL,
) -> dict[str, Any] | None:
    tracking_id = str(row.get("trackingNumber") or row.get("tracking_number") or "").strip()
    if not tracking_id:
        return None
    local_sku = _extract_local_sku_from_order_row(row)
    if not local_sku:
        return None
    return {
        "tracking_id": tracking_id,
        "local_sku": local_sku,
        "warehouse": warehouse,
        "source": "xinhong",
        "outbound_order_code": row.get("outboundOrderCode") or row.get("outbound_order_code"),
        "platform_order_code": row.get("platformOrderCode") or row.get("platform_order_code"),
    }


def search_outbound_orders(
    *,
    outbound_order_codes: list[str] | None = None,
    platform_order_codes: list[str] | None = None,
    platform_code: str = DEFAULT_PLATFORM_CODE,
    seller_order_codes: list[str] | None = None,
    cred: XinhongCredential | None = None,
    wms_base: str = WMS_BASE_DEFAULT,
    tenant_base: str = TENANT_BASE_DEFAULT,
) -> list[dict[str, Any]]:
    payload: dict[str, Any] = {}
    if outbound_order_codes:
        payload["outboundOrderCodeList"] = [str(x).strip() for x in outbound_order_codes if str(x).strip()]
    if platform_order_codes:
        payload["platformOrderCodeList"] = [str(x).strip() for x in platform_order_codes if str(x).strip()]
        payload["platformCode"] = platform_code
    if seller_order_codes:
        payload["sellerOrderCodeList"] = [str(x).strip() for x in seller_order_codes if str(x).strip()]
    if not payload.get("outboundOrderCodeList") and not payload.get("platformOrderCodeList"):
        if not payload.get("sellerOrderCodeList"):
            return []
    result = wms_post(
        "/v2/scmorder/OrderSearch",
        payload,
        cred or load_xinhong_credential(),
        wms_base=wms_base,
        tenant_base=tenant_base,
    )
    data = result.get("data")
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    if isinstance(data, dict):
        items = data.get("list") or data.get("records") or []
        return [x for x in items if isinstance(x, dict)]
    return []


def fetch_xinhong_outbound_by_platform_orders(
    platform_order_codes: list[str],
    *,
    platform_code: str = DEFAULT_PLATFORM_CODE,
    cred: XinhongCredential | None = None,
    verbose: bool = False,
) -> list[dict[str, Any]]:
    """Open API OrderSearch（实验性；出库同步未使用，无法稳定匹配 tracking→SKU）。"""
    codes = [str(x).strip() for x in platform_order_codes if str(x).strip()]
    entries: list[dict[str, Any]] = []
    cred = cred or load_xinhong_credential()
    for i in range(0, len(codes), ORDER_SEARCH_BATCH):
        batch = codes[i : i + ORDER_SEARCH_BATCH]
        rows = search_outbound_orders(
            platform_order_codes=batch,
            platform_code=platform_code,
            cred=cred,
        )
        if verbose:
            print(f"[芯宏-OpenAPI] OrderSearch 平台单 {len(batch)} → {len(rows)} 条")
        for row in rows:
            entry = parse_outbound_order_row(row)
            if entry:
                entries.append(entry)
    return entries


if __name__ == "__main__":
    import sys

    cmd = (sys.argv[1] if len(sys.argv) > 1 else "stock").strip().lower()
    if cmd == "stock":
        mp = fetch_xinhong_stock_map(verbose=True)
        print("库存 SKU 数:", len(mp))
        for sku, info in list(mp.items())[:5]:
            print(sku, info.get("avail"), info.get("warehouse"))
    else:
        print("用法: python xinhong_open_api.py stock")
