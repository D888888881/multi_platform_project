"""芯宏 WMS Open API：accessToken + 库存 InventorySearch。"""

from __future__ import annotations

import os
import re
import threading
import time
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

TENANT_BASE_DEFAULT = "https://open-tenant-api.xhsnw.com"
WMS_BASE_DEFAULT = "https://open-wms-api.xhsnw.com"
DEFAULT_PAGE_SIZE = 100
HTTP_TIMEOUT = (15, 90)
HTTP_READ_RETRIES = 3
WMS_GATEWAY_RETRY_STATUSES = frozenset({502, 503, 504})
try:
    from fetch_config import XINHONG_WMS_GATEWAY_RETRIES as WMS_GATEWAY_RETRIES
except ImportError:
    WMS_GATEWAY_RETRIES = 4
AUTH_TYPE_WMS = "client_code"
TOKEN_SKEW_SECONDS = 120

_DEFAULT_SECRET_FILE = Path(__file__).resolve().parent / "file" / "芯宏密钥.txt"

_token_lock = threading.Lock()
_cached_token: str | None = None
_cached_exp_ts: float = 0.0
_cached_client_code: str | None = None
# 同一 clientCode 的 WMS 请求串行，避免并行 refresh 使其它线程持有的 token 立刻失效
_wms_client_locks: dict[str, threading.Lock] = defaultdict(threading.Lock)
WMS_AUTH_RETRY_STATUSES = frozenset({50019, "50019", 51001, "51001"})
WMS_AUTH_MAX_ATTEMPTS = 2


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
            raise XinhongOpenAPIError(
                f"获取 Token HTTP {resp.status_code}: {resp.text[:200]}"
            )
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


def _wms_response_needs_auth_retry(resp: requests.Response) -> bool:
    if resp.status_code == 401:
        return True
    try:
        body = resp.json()
    except ValueError:
        return False
    status = body.get("status")
    if status in WMS_AUTH_RETRY_STATUSES:
        return True
    msg = str(body.get("message") or body.get("msg") or "").lower()
    return "token" in msg and ("错误" in msg or "invalid" in msg or "expired" in msg)


def _wms_transport_post(
    url: str,
    *,
    path: str,
    token: str,
    cred: XinhongCredential,
    payload: dict[str, Any],
) -> requests.Response:
    transport_attempts = max(1, int(HTTP_READ_RETRIES))
    gateway_attempts = max(1, int(WMS_GATEWAY_RETRIES))
    max_attempts = max(transport_attempts, gateway_attempts)
    last_exc: Exception | None = None
    resp: requests.Response | None = None
    headers = build_wms_headers(cred.client_code, token)
    for attempt in range(max_attempts):
        try:
            resp = requests.post(
                url,
                headers=headers,
                json=payload,
                timeout=HTTP_TIMEOUT,
            )
            last_exc = None
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as exc:
            last_exc = exc
            resp = None
            if attempt + 1 >= transport_attempts:
                raise XinhongOpenAPIError(
                    f"WMS 超时/连接失败 {path}（{transport_attempts} 次）: {exc}"
                ) from exc
            time.sleep(1.2 * (attempt + 1))
            continue
        if resp.status_code in WMS_GATEWAY_RETRY_STATUSES:
            if attempt + 1 >= gateway_attempts:
                break
            time.sleep(2.0 * (attempt + 1))
            continue
        break
    if resp is None:
        raise XinhongOpenAPIError(f"WMS 无响应 {path}: {last_exc}")
    return resp


def wms_post(
    path: str,
    payload: dict[str, Any],
    cred: XinhongCredential,
    *,
    wms_base: str = WMS_BASE_DEFAULT,
    tenant_base: str = TENANT_BASE_DEFAULT,
    retry_on_auth: bool = True,
) -> dict[str, Any]:
    client_lock = _wms_client_locks[str(cred.client_code or "default")]
    with client_lock:
        url = wms_base.rstrip("/") + path
        auth_attempts = max(1, int(WMS_AUTH_MAX_ATTEMPTS)) if retry_on_auth else 1
        last_err_text = ""
        for auth_round in range(auth_attempts):
            force = auth_round > 0
            token, _ = fetch_access_token(
                cred, tenant_base=tenant_base, force_refresh=force
            )
            resp = _wms_transport_post(
                url, path=path, token=token, cred=cred, payload=payload
            )
            if retry_on_auth and _wms_response_needs_auth_retry(resp):
                last_err_text = resp.text[:240]
                if auth_round + 1 < auth_attempts:
                    fetch_access_token(cred, tenant_base=tenant_base, force_refresh=True)
                    continue
            if resp.status_code >= 400:
                raise XinhongOpenAPIError(
                    f"WMS HTTP {resp.status_code} {path}: {resp.text[:240]}"
                )
            body = resp.json()
            code = body.get("code")
            if code in (0, 200, "0", "200"):
                return body
            status = body.get("status")
            if status in WMS_AUTH_RETRY_STATUSES and retry_on_auth:
                last_err_text = str(body.get("msg") or body.get("message") or status)
                if auth_round + 1 < auth_attempts:
                    fetch_access_token(cred, tenant_base=tenant_base, force_refresh=True)
                    continue
            raise XinhongOpenAPIError(
                f"WMS 失败 {path}: code={code} status={status} "
                f"msg={body.get('msg') or body.get('message')}"
            )
        raise XinhongOpenAPIError(
            f"WMS 鉴权失败 {path}（已刷新重试 {auth_attempts} 次）: {last_err_text}"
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
PLATFORM_CODE_FALLBACKS: tuple[str, ...] = (
    "TikTok",
    "TIK TOK SHOP",
    "Tiktok",
    "TIKTOK",
)
try:
    from fetch_config import (
        XINHONG_ORDER_LIST_MAX_SPAN_DAYS as ORDER_LIST_MAX_SPAN_DAYS,
        XINHONG_ORDER_LIST_PAGE_SIZE as ORDER_LIST_PAGE_SIZE,
        XINHONG_ORDER_LIST_PAGE_SLEEP_SEC as ORDER_LIST_PAGE_SLEEP_SEC,
        XINHONG_ORDER_SEARCH_BATCH as ORDER_SEARCH_BATCH,
        XINHONG_ORDER_SEARCH_WORKERS as ORDER_SEARCH_WORKERS,
        XINHONG_OUTBOUND_SUPPLEMENT_ORDER_SEARCH as OUTBOUND_SUPPLEMENT_ORDER_SEARCH,
    )
except ImportError:
    ORDER_SEARCH_BATCH = 20
    ORDER_SEARCH_WORKERS = 12
    ORDER_LIST_PAGE_SIZE = 50
    ORDER_LIST_MAX_SPAN_DAYS = 10
    ORDER_LIST_PAGE_SLEEP_SEC = 0.4
    OUTBOUND_SUPPLEMENT_ORDER_SEARCH = False
WAREHOUSE_LABEL = "美妆3号仓"
ORDER_LIST_PAGE_PATH = "/v2/scmorder/OrderListPage"


def _coerce_detail_qty(line: dict[str, Any]) -> int:
    for key in (
        "realQty",
        "real_qty",
        "forecastQuantity",
        "forecast_quantity",
        "qty",
        "quantity",
    ):
        raw = line.get(key)
        if raw in (None, ""):
            continue
        try:
            q = int(float(raw))
            if q > 0:
                return q
        except (TypeError, ValueError):
            continue
    return 1


def _detail_lines_from_order_search_row(
    row: dict[str, Any],
) -> list[tuple[str, int]]:
    """OrderSearch 返回 detailList（文档）→ [(customerSku, qty), ...]。"""
    lines: list[tuple[str, int]] = []
    totals: dict[str, int] = {}
    order: list[str] = []
    for key in ("detailList", "skuDetailList", "orderSkuList", "skuList", "productList"):
        items = row.get(key)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            sku = str(
                item.get("customerSku")
                or item.get("customer_sku")
                or item.get("sku")
                or ""
            ).strip()
            if not sku:
                continue
            qty = _coerce_detail_qty(item)
            if sku not in totals:
                order.append(sku)
                totals[sku] = 0
            totals[sku] += max(1, qty)
        if order:
            return [(sku, totals[sku]) for sku in order]
    sku = row.get("customerSku") or row.get("customer_sku")
    if sku:
        return [(str(sku).strip(), 1)]
    return lines


def _extract_local_sku_from_order_row(row: dict[str, Any]) -> str | None:
    lines = _detail_lines_from_order_search_row(row)
    if not lines:
        return None
    primary, _ = max(lines, key=lambda x: (x[1], x[0]))
    return primary


def _pack_state_from_order_search_row(row: dict[str, Any]) -> str:
    for key in ("outboundOrderStatusName", "outbound_order_status_name", "packingStatus"):
        raw = row.get(key)
        if raw:
            return str(raw).strip()
    code = row.get("outboundOrderStatus") or row.get("outbound_order_status")
    if code is not None and str(code).strip() != "":
        return str(code).strip()
    return ""


def parse_outbound_order_row(
    row: dict[str, Any],
    *,
    warehouse: str = WAREHOUSE_LABEL,
) -> dict[str, Any] | None:
    tracking_id = str(row.get("trackingNumber") or row.get("tracking_number") or "").strip()
    if not tracking_id:
        return None
    lines = _detail_lines_from_order_search_row(row)
    if not lines:
        return None
    local_sku, outbound_qty = max(lines, key=lambda x: (x[1], x[0]))
    pack_state = _pack_state_from_order_search_row(row)
    seller_sku = ""
    detail = row.get("detailList")
    if isinstance(detail, list) and detail and isinstance(detail[0], dict):
        seller_sku = str(detail[0].get("sellerSku") or "").strip()
    entry: dict[str, Any] = {
        "tracking_id": tracking_id,
        "local_sku": local_sku,
        "outbound_qty": max(1, int(outbound_qty)),
        "warehouse": warehouse,
        "source": "xinhong",
        "outbound_order_code": row.get("outboundOrderCode") or row.get("outbound_order_code"),
        "platform_order_code": row.get("platformOrderCode") or row.get("platform_order_code"),
    }
    if pack_state:
        entry["pack_state"] = pack_state
        entry["state"] = pack_state
    if seller_sku:
        entry["seller_sku"] = seller_sku
    if len(lines) > 1:
        entry["outbound_lines"] = [
            {"local_sku": sku, "qty": max(1, int(q))} for sku, q in lines
        ]
    return entry


def _parse_window_datetime(raw: str, *, end: bool) -> "datetime":
    from datetime import datetime as dt

    text = str(raw or "").strip().replace("/", "-")
    if len(text) <= 10:
        text = f"{text[:10]} {'23:59:59' if end else '00:00:00'}"
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return dt.strptime(text[:19] if fmt.endswith("%S") else text[:16], fmt)
        except ValueError:
            continue
    return dt.strptime(text[:10], "%Y-%m-%d")


def _iter_created_at_chunks(
    start_time: str,
    end_time: str,
    *,
    max_span_days: int | None = None,
) -> list[tuple[str, str]]:
    """OrderListPage createdAt 区间（文档单次最多 10 天）。"""
    from datetime import datetime as dt
    from datetime import timedelta

    span = max(1, int(max_span_days or ORDER_LIST_MAX_SPAN_DAYS))
    start_dt = _parse_window_datetime(start_time, end=False)
    end_dt = _parse_window_datetime(end_time, end=True)
    if start_dt > end_dt:
        return []
    chunks: list[tuple[str, str]] = []
    cur = start_dt
    while cur <= end_dt:
        last_date = min(
            (cur.date() + timedelta(days=span - 1)),
            end_dt.date(),
        )
        chunk_end = dt.combine(last_date, dt.max.time().replace(microsecond=0))
        if chunk_end > end_dt:
            chunk_end = end_dt
        chunks.append(
            (
                cur.strftime("%Y-%m-%d %H:%M:%S"),
                chunk_end.strftime("%Y-%m-%d %H:%M:%S"),
            )
        )
        next_start = dt.combine(last_date + timedelta(days=1), dt.min.time())
        if next_start <= cur:
            break
        cur = next_start
    return chunks


def fetch_outbound_order_list_page(
    *,
    created_start: str,
    created_end: str,
    current: int = 1,
    size: int | None = None,
    document_type: int = 1,
    cred: XinhongCredential | None = None,
    wms_base: str = WMS_BASE_DEFAULT,
    tenant_base: str = TENANT_BASE_DEFAULT,
) -> tuple[list[dict[str, Any]], int]:
    """代发出库单分页查询 → (list, total)。"""
    page_size = max(1, min(50, int(size or ORDER_LIST_PAGE_SIZE)))
    payload: dict[str, Any] = {
        "documentType": int(document_type),
        "createdAt": [created_start, created_end],
        "current": max(1, int(current)),
        "size": page_size,
    }
    result = wms_post(
        ORDER_LIST_PAGE_PATH,
        payload,
        cred or load_xinhong_credential(),
        wms_base=wms_base,
        tenant_base=tenant_base,
    )
    data = result.get("data") or {}
    if not isinstance(data, dict):
        return [], 0
    items = [x for x in (data.get("list") or []) if isinstance(x, dict)]
    try:
        total = int(data.get("total") or 0)
    except (TypeError, ValueError):
        total = len(items)
    return items, total


def _rows_to_outbound_entries(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in rows:
        entry = parse_outbound_order_row(row)
        if not entry:
            continue
        po = str(entry.get("platform_order_code") or "").strip()
        if po:
            entry["order_no"] = po
        out.append(entry)
    return out


def fetch_xinhong_outbound_by_created_at(
    start_time: str,
    end_time: str,
    *,
    cred: XinhongCredential | None = None,
    verbose: bool = False,
    page_size: int | None = None,
) -> tuple[list[dict[str, Any]], bool]:
    """
    OrderListPage：按出库单 createdAt 分页拉取（含 detailList）。
    自动按文档限制拆成 ≤10 天区间。

    返回 (entries, list_page_complete)。分页中途失败时保留已成功页。
    """
    cred = cred or load_xinhong_credential()
    chunks = _iter_created_at_chunks(start_time, end_time)
    if not chunks:
        return [], True
    ps = max(1, min(50, int(page_size or ORDER_LIST_PAGE_SIZE)))
    page_sleep = max(0.0, float(ORDER_LIST_PAGE_SLEEP_SEC))
    all_rows: list[dict[str, Any]] = []
    list_page_complete = True
    for ci, (cst, cet) in enumerate(chunks, start=1):
        current = 1
        chunk_total = 0
        while True:
            if current > 1 and page_sleep > 0:
                time.sleep(page_sleep)
            try:
                items, total = fetch_outbound_order_list_page(
                    created_start=cst,
                    created_end=cet,
                    current=current,
                    size=ps,
                    cred=cred,
                )
            except XinhongOpenAPIError as exc:
                if all_rows:
                    list_page_complete = False
                    if verbose:
                        print(
                            f"[芯宏-OpenAPI] OrderListPage 段{ci} 第{current}页失败，"
                            f"保留已拉 {len(all_rows)} 条原始行: {exc}"
                        )
                    break
                raise
            if current == 1:
                chunk_total = total
            if verbose and current == 1:
                print(
                    f"[芯宏-OpenAPI] OrderListPage {cst[:10]}~{cet[:10]} "
                    f"total≈{chunk_total}"
                )
            if not items:
                break
            all_rows.extend(items)
            if verbose:
                print(
                    f"[芯宏-OpenAPI] OrderListPage 段{ci} 第{current}页 "
                    f"+{len(items)} 累计 {len(all_rows)}"
                )
            if chunk_total and current * ps >= chunk_total:
                break
            if len(items) < ps:
                break
            current += 1
        if not list_page_complete:
            break
    return _dedupe_outbound_entries(_rows_to_outbound_entries(all_rows)), list_page_complete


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


def _order_search_batches(codes: list[str]) -> list[list[str]]:
    size = max(1, min(50, int(ORDER_SEARCH_BATCH)))
    return [codes[i : i + size] for i in range(0, len(codes), size)]


def _parallel_order_search(
    batches: list[list[str]],
    *,
    fetch_batch: Any,
    workers: int | None = None,
    verbose: bool = False,
    label: str = "OrderSearch",
) -> list[dict[str, Any]]:
    if not batches:
        return []
    pool = max(1, int(workers if workers is not None else ORDER_SEARCH_WORKERS))
    if pool <= 1 or len(batches) <= 1:
        rows: list[dict[str, Any]] = []
        for batch in batches:
            rows.extend(fetch_batch(batch))
        return rows

    from concurrent.futures import ThreadPoolExecutor, as_completed

    merged: list[dict[str, Any]] = []
    if verbose:
        print(f"[芯宏-OpenAPI] {label} 并发 {len(batches)} 批 workers={pool}")
    with ThreadPoolExecutor(max_workers=pool) as ex:
        futures = {ex.submit(fetch_batch, batch): batch for batch in batches}
        for fut in as_completed(futures):
            try:
                merged.extend(fut.result())
            except Exception as exc:
                batch = futures[fut]
                if verbose:
                    print(f"[芯宏-OpenAPI] {label} 批次失败({len(batch)}): {exc}")
    return merged


def fetch_xinhong_outbound_by_platform_orders(
    platform_order_codes: list[str],
    *,
    platform_code: str = DEFAULT_PLATFORM_CODE,
    cred: XinhongCredential | None = None,
    verbose: bool = False,
    workers: int | None = None,
) -> list[dict[str, Any]]:
    """Open API OrderSearch：按平台单批量查，detailList 含 customerSku/realQty。"""
    codes = [str(x).strip() for x in platform_order_codes if str(x).strip()]
    if not codes:
        return []
    cred = cred or load_xinhong_credential()
    batches = _order_search_batches(codes)

    def _fetch(batch: list[str]) -> list[dict[str, Any]]:
        rows = search_outbound_orders(
            platform_order_codes=batch,
            platform_code=platform_code,
            cred=cred,
        )
        out: list[dict[str, Any]] = []
        for row in rows:
            entry = parse_outbound_order_row(row)
            if entry:
                po = str(entry.get("platform_order_code") or "").strip()
                if po:
                    entry["order_no"] = po
                out.append(entry)
        return out

    merged = _parallel_order_search(
        batches,
        fetch_batch=_fetch,
        workers=workers,
        verbose=verbose,
        label=f"OrderSearch({platform_code})",
    )
    if verbose and codes:
        print(
            f"[芯宏-OpenAPI] OrderSearch({platform_code}) "
            f"补查 {len(codes)} 个平台单（{len(batches)} 批×≤{ORDER_SEARCH_BATCH}，"
            f"接口上限非 ListPage 50）→ 命中 {len(merged)} 条"
        )
    return merged


def fetch_xinhong_outbound_by_outbound_codes(
    outbound_order_codes: list[str],
    *,
    cred: XinhongCredential | None = None,
    verbose: bool = False,
) -> list[dict[str, Any]]:
    """OrderSearch 按芯宏出库单号（WO…）查询，用于平台单未命中时的回退。"""
    codes = [str(x).strip() for x in outbound_order_codes if str(x).strip()]
    if not codes:
        return []
    cred = cred or load_xinhong_credential()
    batches = _order_search_batches(codes)

    def _fetch(batch: list[str]) -> list[dict[str, Any]]:
        rows = search_outbound_orders(outbound_order_codes=batch, cred=cred)
        if verbose:
            print(
                f"[芯宏-OpenAPI] OrderSearch(outboundCode) "
                f"{len(batch)} → {len(rows)} 条"
            )
        out: list[dict[str, Any]] = []
        for row in rows:
            entry = parse_outbound_order_row(row)
            if entry:
                po = str(entry.get("platform_order_code") or "").strip()
                if po:
                    entry["order_no"] = po
                out.append(entry)
        return out

    return _parallel_order_search(
        batches,
        fetch_batch=_fetch,
        verbose=verbose,
        label="OrderSearch(outboundCode)",
    )


def _dedupe_outbound_entries(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_tid: dict[str, dict[str, Any]] = {}
    by_po: dict[str, dict[str, Any]] = {}
    for entry in entries:
        tid = str(entry.get("tracking_id") or "").strip()
        po = str(entry.get("platform_order_code") or entry.get("order_no") or "").strip()
        if tid:
            by_tid[tid] = entry
        elif po:
            by_po[po] = entry
    out = list(by_tid.values())
    for po, entry in by_po.items():
        if not any(
            str(e.get("platform_order_code") or e.get("order_no") or "").strip() == po
            for e in out
        ):
            out.append(entry)
    return out


def fetch_xinhong_outbound_for_window(
    start_time: str,
    end_time: str,
    *,
    platform_order_codes: list[str] | None = None,
    cred: XinhongCredential | None = None,
    verbose: bool = False,
    supplement_order_search: bool | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """
    日期窗内芯宏出库：主路径 OrderListPage(createdAt)；
    可选 OrderSearch 补本地平台单未出现在分页结果中的单。

    返回 (entries, missed_platform_order_codes)。
    """
    cred = cred or load_xinhong_credential()
    if supplement_order_search is None:
        supplement_order_search = bool(OUTBOUND_SUPPLEMENT_ORDER_SEARCH)
    if verbose:
        print(
            f"[芯宏-OpenAPI] 出库窗口 {start_time[:10]}~{end_time[:10]} "
            f"（OrderListPage 每页≤{ORDER_LIST_PAGE_SIZE}）"
            + (
                "，OrderSearch 补查已开"
                if supplement_order_search
                else ""
            )
        )
    entries, list_page_complete = fetch_xinhong_outbound_by_created_at(
        start_time,
        end_time,
        cred=cred,
        verbose=verbose,
    )
    if not list_page_complete:
        if verbose:
            print(
                "[芯宏-OpenAPI] OrderListPage 未拉全，本次启用 OrderSearch 补漏（平台单）"
            )
        supplement_order_search = True
    hit_platform: set[str] = {
        str(e.get("platform_order_code") or e.get("order_no") or "").strip()
        for e in entries
        if str(e.get("platform_order_code") or e.get("order_no") or "").strip()
    }

    codes: list[str] = []
    if platform_order_codes is not None:
        codes = [str(x).strip() for x in platform_order_codes if str(x).strip()]
    elif supplement_order_search:
        try:
            from oversell.db import list_platform_order_ids_for_xinhong_outbound

            codes = list_platform_order_ids_for_xinhong_outbound(start_time, end_time)
        except ImportError:
            codes = []

    missed = sorted({c for c in codes if c and c not in hit_platform})
    if supplement_order_search and missed:
        if verbose:
            print(
                f"[芯宏-OpenAPI] OrderSearch 补查未在分页中出现的平台单 "
                f"{len(missed)} 个"
            )
        for platform_code in PLATFORM_CODE_FALLBACKS:
            extra = fetch_xinhong_outbound_by_platform_orders(
                missed,
                platform_code=platform_code,
                cred=cred,
                verbose=verbose,
            )
            for entry in extra:
                po = str(
                    entry.get("platform_order_code") or entry.get("order_no") or ""
                ).strip()
                if po:
                    hit_platform.add(po)
                entries.append(entry)
            missed = sorted({c for c in missed if c not in hit_platform})
            if not missed:
                break
        entries = _dedupe_outbound_entries(entries)

    if verbose:
        print(
            f"[芯宏-OpenAPI] 出库完成：有效运单索引 {len(entries)} 条"
            + (f"，平台单未命中 {len(missed)}" if missed else "")
        )
        if missed and len(missed) <= 8:
            print(f"[芯宏-OpenAPI] 未命中平台单: {', '.join(missed)}")

    return entries, missed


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
