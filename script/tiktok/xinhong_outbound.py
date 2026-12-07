"""芯宏出库（美妆3号仓）。

出库同步：**仅 WMS Open API** `POST /v2/scmorder/OrderSearch`（detailList 含 SKU/件数）。

配置：`script/tiktok/file/芯宏密钥.txt`（clientCode / secretId / secretKey）。

平台单号来自本地 OrderLine / ProfitOrder 日期窗 → 每批最多 20 单 OrderSearch；
未命中时轮换 platformCode，**不再请求 OMS 网页**。

下列 OMS 网页函数仍保留供商品主数据等模块使用，出库索引不再调用。
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

import requests

from fetch_config import DETAIL_WORKERS

from langex_pack_state import (
    LANGEX_PACK_STATE_OUTBOUNDED,
    LANGEX_PACK_STATE_PENDING,
    LANGEX_PACK_STATE_OUTBOUNDING,
    LANGEX_PACK_STATE_UNSUBMITTED,
    LANGEX_PACK_STATE_VOIDED,
    normalize_langex_pack_state,
)

# 芯宏 OMS outbound_order_status 数字枚举（列表/明细接口）
XINHONG_OMS_STATUS_MAP: dict[int, str] = {
    10: LANGEX_PACK_STATE_UNSUBMITTED,  # 草稿
    20: LANGEX_PACK_STATE_PENDING,  # 已下单
    30: "待出库",
    110: LANGEX_PACK_STATE_OUTBOUNDED,  # 已出库
    120: LANGEX_PACK_STATE_VOIDED,  # 作废
    130: "异常",
}

WAREHOUSE_LABEL = "美妆3号仓"

LIST_URL = "https://oms.xhsnw.com/api/omsoutbound/outbound/order/proxy/list"
DETAIL_URL = "https://oms.xhsnw.com/api/omsoutbound/outbound/query/order/product"
OMS_LOGIN_URL = "https://api.xhsnw.com/uic/wms/login/userLogin"

_DEFAULT_OMS_SECRET_FILE = Path(__file__).resolve().parent / "file" / "芯宏OMS密钥.txt"
_OMS_SECRET_CANDIDATES = (
    _DEFAULT_OMS_SECRET_FILE,
    _DEFAULT_OMS_SECRET_FILE.with_name("芯宏OMS密钥.example.txt"),
)

_oms_token_lock = threading.Lock()
_cached_oms_jwt: str | None = None

OMS_HTTP_TIMEOUT = (15, 90)
OMS_HTTP_RETRIES = 2
OMS_HTTP_RETRY_BACKOFF_SEC = 1.5

_BASE_HEADERS = {
    "accept": "application/json, text/plain, */*",
    "accept-language": "zh-CN,zh;q=0.9,en;q=0.8,en-GB;q=0.7,en-US;q=0.6",
    "content-type": "application/json",
    "origin": "https://oms.xhsnw.com",
    "referer": "https://oms.xhsnw.com/",
    "user-agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/150.0.0.0 Safari/537.36 Edg/150.0.0.0"
    ),
}


def _parse_oms_secret_file(path: Path) -> dict[str, str]:
    text = path.read_text(encoding="utf-8")
    out: dict[str, str] = {
        "token": "",
        "mobile": "",
        "password": "",
        "auth_code": "",
    }
    cookies: dict[str, str] = {}

    for key, pattern in (
        ("token", r"token\s*[：:]\s*(\S+)"),
        ("mobile", r"(?:mobile|phone|手机号)\s*[：:]\s*(\S+)"),
        ("password", r"(?:password|密码)\s*[：:]\s*(\S+)"),
        ("auth_code", r"(?:authCode|auth_code|验证码|smsCode)\s*[：:]\s*(\S+)"),
    ):
        m = re.search(pattern, text, re.I)
        if m:
            out[key] = m.group(1).strip()

    cm = re.search(r"cookies\s*[：:]\s*(\{[\s\S]*?\})", text, re.I)
    if cm:
        try:
            data = json.loads(cm.group(1))
            if isinstance(data, dict):
                cookies = {str(k): str(v) for k, v in data.items()}
        except json.JSONDecodeError:
            pass

    if not out["token"]:
        for ln in text.splitlines():
            line = ln.strip()
            if line.startswith("eyJ0eXAi") or (
                line.startswith("eyJ") and "token" not in line.lower()
            ):
                out["token"] = line
                break
    out["_cookies_json"] = json.dumps(cookies, ensure_ascii=False) if cookies else ""
    return out


def _find_oms_secret_file() -> Path | None:
    for path in _OMS_SECRET_CANDIDATES:
        if not path.exists() or path.stat().st_size <= 0:
            continue
        parsed = _parse_oms_secret_file(path)
        if parsed.get("token") or parsed.get("mobile") or parsed.get("_cookies_json"):
            return path
    return None


def _load_oms_config() -> dict[str, str]:
    token = os.environ.get("XINHONG_OMS_TOKEN", "").strip()
    mobile = os.environ.get("XINHONG_OMS_MOBILE", "").strip()
    password = os.environ.get("XINHONG_OMS_PASSWORD", "").strip()
    auth_code = os.environ.get("XINHONG_OMS_AUTH_CODE", "").strip()
    cookies: dict[str, str] = {}
    raw = os.environ.get("XINHONG_OMS_COOKIES", "").strip()
    if raw:
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                cookies = {str(k): str(v) for k, v in data.items()}
        except json.JSONDecodeError:
            pass
    if token or mobile or cookies:
        return {
            "token": token,
            "mobile": mobile,
            "password": password,
            "auth_code": auth_code,
            "_cookies_json": json.dumps(cookies, ensure_ascii=False) if cookies else "",
        }

    path = _find_oms_secret_file()
    if path is None:
        return {
            "token": "",
            "mobile": "",
            "password": "",
            "auth_code": "",
            "_cookies_json": "",
        }
    return _parse_oms_secret_file(path)


def _load_oms_secrets() -> tuple[str, dict[str, str]]:
    cfg = _load_oms_config()
    token = str(cfg.get("token") or "").strip()
    cookies: dict[str, str] = {}
    raw = str(cfg.get("_cookies_json") or "").strip()
    if raw:
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                cookies = {str(k): str(v) for k, v in data.items()}
        except json.JSONDecodeError:
            pass
    if token or cookies or (cfg.get("mobile") and cfg.get("password")):
        return token, cookies
    raise RuntimeError(
        f"未配置芯宏 OMS 凭证。请创建 {_DEFAULT_OMS_SECRET_FILE}（参考 example），"
        f"在浏览器登录 https://oms.xhsnw.com 后抓包复制 token（eyJ0eXAi 开头），"
        f"或设置 XINHONG_OMS_TOKEN。"
    )


def _extract_login_token(body: dict[str, Any]) -> str:
    data = body.get("data")
    if isinstance(data, str) and data.strip():
        return data.strip()
    if isinstance(data, dict):
        for key in ("token", "accessToken", "access_token", "jwt"):
            val = data.get(key)
            if val:
                return str(val).strip()
    for key in ("token", "accessToken"):
        val = body.get(key)
        if val:
            return str(val).strip()
    return ""


def login_oms_portal(*, force: bool = False, verbose: bool = True) -> str:
    """芯宏门户登录：mobile + password + 短信验证码 → OMS JWT。"""
    global _cached_oms_jwt
    cfg = _load_oms_config()
    mobile = str(cfg.get("mobile") or "").strip()
    password = str(cfg.get("password") or "").strip()
    auth_code = str(cfg.get("auth_code") or "").strip()
    if not (mobile and password and auth_code):
        raise RuntimeError(
            "芯宏 OMS JWT 已过期。请登录 https://oms.xhsnw.com → F12 → omsoutbound 请求 "
            "→ Request Headers 复制 token 到 芯宏OMS密钥.txt；"
            "或填写 mobile/password/authCode 尝试自动登录（短信验证码有时效）。"
        )
    resp = requests.post(
        OMS_LOGIN_URL,
        json={"mobile": mobile, "password": password, "authCode": auth_code},
        timeout=OMS_HTTP_TIMEOUT,
    )
    resp.raise_for_status()
    body = resp.json()
    if body.get("code") not in (0, 200, "0", "200", None) or body.get("isSuccess") is False:
        raise RuntimeError(f"芯宏 OMS 登录失败: {body.get('msg') or body}")
    token = _extract_login_token(body)
    if not token:
        raise RuntimeError(f"芯宏 OMS 登录成功但未返回 token: {body}")
    with _oms_token_lock:
        _cached_oms_jwt = token
    if verbose:
        print("[芯宏-3号仓] OMS 自动登录成功，已刷新 JWT")
    return token


def _resolve_oms_jwt(*, force_refresh: bool = False) -> str:
    global _cached_oms_jwt
    if not force_refresh:
        with _oms_token_lock:
            if _cached_oms_jwt:
                return _cached_oms_jwt
        file_token, _ = _load_oms_secrets()
        if file_token:
            return file_token
    return login_oms_portal(force=force_refresh)


def _is_oms_auth_error(result: dict[str, Any] | None) -> bool:
    if not result:
        return False
    code = result.get("code")
    msg = str(result.get("msg") or "")
    return code in (401, "401") or "登录已过期" in msg or "请重新登录" in msg


def _load_oms_headers(*, force_refresh: bool = False) -> dict[str, str]:
    token = _resolve_oms_jwt(force_refresh=force_refresh)
    headers = dict(_BASE_HEADERS)
    if token.startswith("eyJpdiI6") and not token.startswith("eyJ0eXAi"):
        raise RuntimeError(
            "token 行像是 laravel_session（eyJpdiI6…），不是 OMS 请求 Header 里的 JWT。"
            "请在 F12 → 网络 → omsoutbound 请求的 Request Headers 中复制 token 字段。"
        )
    headers["token"] = token
    return headers


def _load_oms_cookies() -> dict[str, str]:
    cfg = _load_oms_config()
    raw = str(cfg.get("_cookies_json") or "").strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items()}
    except json.JSONDecodeError:
        pass
    return {}


def _build_list_payload(
    current: int,
    size: int,
    start_time: str,
    end_time: str,
    *,
    code_key: str = "outbound_order_code",
    code_value: str = "",
) -> str:
    payload = {
        "date_value": [start_time, end_time],
        "date_key": "created_at",
        "code_value": code_value or "",
        "code_key": code_key or "outbound_order_code",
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


def _oms_transport_retryable(exc: BaseException) -> bool:
    if isinstance(
        exc,
        (
            requests.Timeout,
            requests.ConnectionError,
            requests.exceptions.ChunkedEncodingError,
        ),
    ):
        return True
    return False


def _oms_http_post(
    url: str,
    *,
    headers: dict[str, str],
    cookies: dict[str, str],
    data: str,
    label: str = "OMS",
) -> requests.Response:
    last: BaseException | None = None
    short = url.split("/api/", 1)[-1][:48] if "/api/" in url else url[-48:]
    for attempt in range(1, max(1, OMS_HTTP_RETRIES) + 1):
        try:
            response = requests.post(
                url,
                headers=headers,
                cookies=cookies,
                data=data,
                timeout=OMS_HTTP_TIMEOUT,
            )
            if response.status_code >= 500 and attempt < OMS_HTTP_RETRIES:
                delay = min(12.0, OMS_HTTP_RETRY_BACKOFF_SEC * attempt)
                print(
                    f"[芯宏-3号仓] {label} HTTP {response.status_code} ({short})，"
                    f"{delay:.1f}s 后重试 ({attempt}/{OMS_HTTP_RETRIES})"
                )
                time.sleep(delay)
                continue
            response.raise_for_status()
            return response
        except Exception as exc:
            if _oms_transport_retryable(exc) and attempt < OMS_HTTP_RETRIES:
                last = exc
                delay = min(12.0, OMS_HTTP_RETRY_BACKOFF_SEC * attempt)
                print(
                    f"[芯宏-3号仓] {label} 传输异常 {type(exc).__name__} ({short})，"
                    f"{delay:.1f}s 后重试 ({attempt}/{OMS_HTTP_RETRIES})"
                )
                time.sleep(delay)
                continue
            raise
    raise RuntimeError(f"芯宏 {label} 传输失败 ({short}): {last}") from last


def _oms_post_json(
    url: str,
    payload: str | dict[str, Any],
    *,
    retry_on_auth: bool = True,
) -> dict[str, Any]:
    data = payload if isinstance(payload, str) else json.dumps(payload, separators=(",", ":"))
    headers = _load_oms_headers()
    cookies = _load_oms_cookies()
    response = _oms_http_post(
        url, headers=headers, cookies=cookies, data=data, label="出库"
    )
    result = response.json()
    if _is_oms_auth_error(result) and retry_on_auth:
        headers = _load_oms_headers(force_refresh=True)
        response = _oms_http_post(
            url, headers=headers, cookies=cookies, data=data, label="出库(刷新JWT)"
        )
        result = response.json()
    if _is_oms_auth_error(result):
        raise RuntimeError(f"芯宏 OMS 出库列表失败: {result}")
    return result


def fetch_outbound_list_page(
    current: int = 1,
    size: int = 300,
    start_time: str = "2026-06-01 00:00:00",
    end_time: str = "2026-06-07 23:59:59",
) -> dict[str, Any]:
    result = _oms_post_json(
        LIST_URL,
        _build_list_payload(current, size, start_time, end_time),
    )
    if result.get("code") not in (0, 200, "0", "200", None):
        raise RuntimeError(f"芯宏 OMS 出库列表失败: {result}")
    return result


def fetch_outbound_product_detail(outbound_order_code: str) -> list[dict[str, Any]]:
    result = _oms_post_json(
        DETAIL_URL,
        {"outboundOrderCode": outbound_order_code},
    )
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
            print(f"[芯宏-3号仓] OMS 第 {current} 页: {len(items)} 条，累计 {len(all_items)}")
        if len(items) < page_size:
            break
        current += 1
        time.sleep(page_sleep)
    if verbose:
        print(f"[芯宏-3号仓] OMS 列表完成，共 {len(all_items)} 条")
    return all_items


def _coerce_xinhong_status_code(raw: Any) -> int | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw
    s = str(raw).strip()
    if s.isdigit():
        return int(s)
    return None


def _coerce_product_qty(row: dict[str, Any]) -> int:
    # 芯宏 OMS 详情：realQty = 实际出库数量（页面「实际出库数量」列）
    for key in (
        "realQty",
        "real_qty",
        "actualOutboundQty",
        "actual_outbound_qty",
        "outboundQty",
        "outbound_qty",
        "actualQty",
        "actual_qty",
        "shipQty",
        "ship_qty",
        "quantity",
        "qty",
        "expectQty",
        "expect_qty",
        "planQty",
        "plan_qty",
        "productQty",
        "product_qty",
        "outboundQuantity",
        "outbound_quantity",
    ):
        raw = row.get(key)
        if raw in (None, ""):
            continue
        try:
            q = int(float(raw))
            if q > 0:
                return q
        except (TypeError, ValueError):
            continue
    return 1


def _resolve_entry_local_sku(raw_sku: str) -> str:
    """出库索引 local_sku：customerSku 即芯宏本地 SKU（可为 6977… 数字条码）。"""
    raw = str(raw_sku or "").strip()
    if not raw:
        return ""
    try:
        from oversell.sku_alias import coerce_known_local_sku

        return coerce_known_local_sku(raw) or raw
    except ImportError:
        return raw


def _sku_from_product_line(row: dict[str, Any]) -> str:
    # customerSku = 芯宏本地 SKU（非 TikTok 卖家 SKU；可为数字条码如 6977681680057）
    for key in ("customerSku", "customer_sku"):
        raw = row.get(key)
        if raw:
            sku = str(raw).strip()
            if sku:
                return sku
    for key in ("sku", "product_sku", "local_sku", "csku"):
        raw = row.get(key)
        if raw:
            sku = str(raw).strip()
            if sku:
                return sku
    return ""


def _lines_have_real_qty(products: list[dict[str, Any]]) -> bool:
    for row in products:
        if not isinstance(row, dict):
            continue
        for key in ("realQty", "real_qty", "actualOutboundQty", "actual_outbound_qty"):
            raw = row.get(key)
            if raw not in (None, ""):
                try:
                    if int(float(raw)) > 0:
                        return True
                except (TypeError, ValueError):
                    pass
    return False


def _normalize_outbound_product_lines(
    products: list[dict[str, Any]],
) -> list[tuple[str, int]]:
    """明细行 → [(local_sku, qty), ...]，同 SKU 累加。"""
    totals: dict[str, int] = {}
    order: list[str] = []
    for row in products:
        if not isinstance(row, dict):
            continue
        sku = _sku_from_product_line(row)
        if not sku:
            continue
        qty = _coerce_product_qty(row)
        if sku not in totals:
            order.append(sku)
            totals[sku] = 0
        totals[sku] += max(1, qty)
    return [(sku, totals[sku]) for sku in order]


def _products_from_oms_list_item(item: dict[str, Any]) -> list[dict[str, Any]]:
    embedded = item.get("products") or item.get("product_list") or item.get("items")
    if isinstance(embedded, list) and embedded:
        return [p for p in embedded if isinstance(p, dict)]
    return []


def _lookup_seller_mapped_local(
    seller_sku: str,
    *,
    shop_id: str = "",
) -> str:
    """卖家 SKU 是否已有 MapSellerSku → local_sku。"""
    seller = str(seller_sku or "").strip()
    if not seller:
        return ""
    try:
        from oversell.db import get_seller_local_sku

        hit = get_seller_local_sku(seller, shop_id=str(shop_id or "").strip() or None)
        return str(hit or "").strip()
    except ImportError:
        return ""


def _ship_qty_from_seller_sku(seller_sku: str) -> int:
    """已映射卖家 SKU 的发货件数：MX-FHM03→3，或 -2PCS 等命名规则。"""
    seller = str(seller_sku or "").strip()
    if not seller:
        return 1
    try:
        from oversell.sku_naming import mx_fhm_ship_qty, parse_seller_sku

        n = mx_fhm_ship_qty(seller)
        if n:
            return n
        return max(1, int(parse_seller_sku(seller).pcs or 1))
    except ImportError:
        return 1


def _seller_sku_from_oms_item(item: dict[str, Any]) -> str:
    """列表行上的卖家 SKU（若有则可用于映射表短路，免打详情）。"""
    for key in (
        "seller_sku",
        "sellerSku",
        "shop_sku",
        "shopSku",
        "platform_sku",
        "platformSku",
        "sku_code",
        "skuCode",
        "merchant_sku",
        "merchantSku",
    ):
        raw = item.get(key)
        if raw:
            s = str(raw).strip()
            if s:
                return s
    products = item.get("products") or item.get("product_list") or item.get("items")
    if isinstance(products, list) and products:
        first = products[0]
        if isinstance(first, dict):
            for key in ("seller_sku", "sellerSku", "shop_sku", "shopSku"):
                raw = first.get(key)
                if raw:
                    s = str(raw).strip()
                    if s:
                        return s
    return ""


def _resolve_outbound_products_from_oms_item(
    item: dict[str, Any],
    *,
    seller_sku: str = "",
    shop_id: str = "",
) -> list[tuple[str, int]]:
    """
    出库单 → [(local_sku, qty), ...]。

    - 卖家 SKU **已有映射**：不打详情 API；local=映射，件数=命名规则（MX-FHM03→3）
    - 列表已带 **customerSku**：不打详情 API
    - **未映射且无列表 SKU**：打详情 API 取 customerSku + realQty
    """
    seller = str(seller_sku or "").strip()
    mapped_local = _lookup_seller_mapped_local(seller, shop_id=shop_id)
    if seller and mapped_local:
        return [(mapped_local, _ship_qty_from_seller_sku(seller))]

    list_sku = _local_sku_from_oms_list_item(item)
    if list_sku:
        embedded = _products_from_oms_list_item(item)
        if embedded and _lines_have_real_qty(embedded):
            lines = _normalize_outbound_product_lines(embedded)
            if lines:
                return lines
        return [(list_sku, max(1, _coerce_product_qty(item)))]

    embedded = _products_from_oms_list_item(item)
    if embedded and _lines_have_real_qty(embedded):
        lines = _normalize_outbound_product_lines(embedded)
        if lines:
            return lines

    outbound_code = item.get("outbound_order_code") or item.get("outboundOrderCode")
    if outbound_code:
        try:
            products = fetch_outbound_product_detail(str(outbound_code))
            lines = _normalize_outbound_product_lines(products)
            if lines:
                return lines
        except requests.RequestException:
            pass

    if outbound_code:
        return []

    if embedded:
        lines = _normalize_outbound_product_lines(embedded)
        if lines:
            return lines

    sku = _sku_from_product_line(item)
    return [(sku, 1)] if sku else []


def _summarize_outbound_products(
    lines: list[tuple[str, int]],
    preferred_sku: str = "",
) -> tuple[str, int, list[tuple[str, int]]]:
    """主 SKU = customerSku 本地码；preferred_sku 仅在同单多品时辅助选中一行。"""
    if not lines:
        return "", 0, []
    pref = str(preferred_sku or "").strip().upper()
    if pref:
        for sku, qty in lines:
            if str(sku).strip().upper() == pref:
                return sku, max(1, int(qty)), lines
    primary_sku, primary_qty = max(lines, key=lambda x: (x[1], x[0]))
    return primary_sku, max(1, int(primary_qty)), lines


def _platform_order_from_oms_item(item: dict[str, Any]) -> str:
    for key in (
        "platform_order_code",
        "platformOrderCode",
        "platform_order_no",
        "platformOrderNo",
        "sales_order_no",
        "salesOrderNo",
        "reference_no",
        "referenceNo",
        "seller_order_code",
        "sellerOrderCode",
    ):
        raw = item.get(key)
        if raw:
            return str(raw).strip()
    return ""


def _oms_entry_from_item(
    item: dict[str, Any],
    *,
    seller_sku: str = "",
    shop_id: str = "",
    preferred_local_sku: str = "",
) -> dict[str, Any] | None:
    """单条 OMS 出库列表 → tracking 索引条目（含 outbound_qty）。

    列表已有 tracking；卖家 SKU 已映射则跳过详情 API，件数走命名规则。
    preferred_local_sku 已废弃，同 seller_sku（兼容旧调用）。
    """
    tracking_id = item.get("tracking_number") or item.get("trackingNumber")
    if not tracking_id:
        return None
    seller = str(seller_sku or preferred_local_sku or "").strip()
    if not seller:
        seller = _seller_sku_from_oms_item(item)
    product_lines = _resolve_outbound_products_from_oms_item(
        item, seller_sku=seller, shop_id=shop_id
    )
    if not product_lines:
        return None
    local_sku, outbound_qty, all_lines = _summarize_outbound_products(
        product_lines, seller
    )
    local_sku = _resolve_entry_local_sku(local_sku)
    if not local_sku:
        return None
    outbound_lines = []
    for sku, qty in all_lines:
        resolved = _resolve_entry_local_sku(sku) or local_sku
        outbound_lines.append({"local_sku": resolved, "qty": max(1, int(qty))})
    pack_state = _parse_xinhong_oms_pack_state(item)
    platform_order = _platform_order_from_oms_item(item)
    entry: dict[str, Any] = {
        "tracking_id": str(tracking_id).strip(),
        "local_sku": local_sku,
        "outbound_qty": outbound_qty,
        "outbound_lines": outbound_lines,
        "warehouse": WAREHOUSE_LABEL,
        "source": "xinhong",
        "pack_state": pack_state,
        "state": pack_state,
        "outbound_order_code": item.get("outbound_order_code") or item.get("outboundOrderCode"),
    }
    if platform_order:
        entry["order_no"] = platform_order
    for alt_key in (
        "logistics_number",
        "logisticsNumber",
        "logistics_no",
        "logisticsNo",
        "waybill_no",
        "waybillNo",
        "express_no",
        "expressNo",
    ):
        alt = item.get(alt_key)
        if alt and str(alt).strip():
            entry.setdefault("waybill_no", str(alt).strip())
            break
    return entry


_PLATFORM_ORDER_CODE_KEYS = (
    "platform_order_code",
    "platformOrderCode",
    "platform_order_no",
    "platformOrderNo",
    "sales_order_no",
    "salesOrderNo",
    "reference_no",
    "order_no",
)


def fetch_outbound_items_by_platform_order(
    platform_order_id: str,
    start_time: str,
    end_time: str,
    *,
    verbose: bool = False,
) -> list[dict[str, Any]]:
    """按 TikTok 平台单号查芯宏出库（WMS OrderSearch）。"""
    _ = start_time, end_time
    code = str(platform_order_id or "").strip()
    if not code:
        return []
    from xinhong_open_api import (
        PLATFORM_CODE_FALLBACKS,
        fetch_xinhong_outbound_by_platform_orders,
    )

    for platform_code in PLATFORM_CODE_FALLBACKS:
        entries = fetch_xinhong_outbound_by_platform_orders(
            [code],
            platform_code=platform_code,
            verbose=verbose,
        )
        if entries:
            if verbose:
                print(
                    f"[芯宏-3号仓] 平台单 {code} OrderSearch 命中 "
                    f"{len(entries)} 条 ({platform_code})"
                )
            return [_api_entry_as_list_row(e) for e in entries]
    return []


def _api_entry_as_list_row(entry: dict[str, Any]) -> dict[str, Any]:
    """OrderSearch 解析条目 → 兼容旧 OMS list 字段名。"""
    state = str(entry.get("pack_state") or entry.get("state") or "").strip()
    return {
        "tracking_number": entry.get("tracking_id"),
        "trackingNumber": entry.get("tracking_id"),
        "platform_order_code": entry.get("platform_order_code") or entry.get("order_no"),
        "platformOrderCode": entry.get("platform_order_code") or entry.get("order_no"),
        "outbound_order_code": entry.get("outbound_order_code"),
        "outboundOrderCode": entry.get("outbound_order_code"),
        "outbound_order_status_name": state,
        "local_sku": entry.get("local_sku"),
        "customer_sku": entry.get("local_sku"),
    }


def enrich_index_with_platform_orders(
    index: dict[str, dict[str, Any]],
    order_hints: list[dict[str, str]],
    start_time: str,
    end_time: str,
    *,
    verbose: bool = False,
) -> list[dict[str, Any]]:
    """毛利重算：在已拉取的出库索引上按 TikTok 平台单号本地匹配（不再逐单查 OMS）。"""
    from langex_pack_state import merge_pack_entries_into_index, pack_index_row

    entries: list[dict[str, Any]] = []
    seen_orders: set[str] = set()
    for hint in order_hints:
        code = str(hint.get("order_id") or hint.get("main_order_id") or "").strip()
        if not code or code in seen_orders:
            continue
        seen_orders.add(code)
        hit = index.get(code)
        if not hit:
            from outbound_tracking import normalize_tracking_id

            code_n = normalize_tracking_id(code)
            if code_n:
                hit = index.get(code_n)
        if not hit:
            if verbose:
                print(
                    f"[芯宏-3号仓] 平台单 {code} 未在增量出库索引中命中"
                    "（请先拉取近端出库列表）"
                )
            continue
        entry = dict(hit)
        if not entry.get("order_no"):
            entry["order_no"] = code
        entries.append(entry)
    if entries:
        merge_pack_entries_into_index(index, entries, overwrite=True)
        for entry in entries:
            oid = str(entry.get("order_no") or "").strip()
            if oid:
                index[oid] = pack_index_row(entry)
        if verbose:
            print(
                f"[芯宏-3号仓] 平台单本地匹配 {len(seen_orders)} 单 → 命中 {len(entries)} 条"
            )
    return entries


def _local_sku_from_oms_list_item(item: dict[str, Any]) -> str | None:
    """列表行若已带 customerSku，可避免再打 detail 接口。"""
    for key in (
        "customer_sku",
        "customerSku",
        "sku",
        "product_sku",
        "local_sku",
    ):
        raw = item.get(key)
        if raw:
            sku = str(raw).strip()
            if sku:
                return sku
    products = item.get("products") or item.get("product_list") or item.get("items")
    if isinstance(products, list) and products:
        first = products[0]
        if isinstance(first, dict):
            for key in ("customerSku", "customer_sku", "sku"):
                raw = first.get(key)
                if raw:
                    sku = str(raw).strip()
                    if sku:
                        return sku
    return None


def _resolve_local_sku_from_oms_item(item: dict[str, Any]) -> str | None:
    lines = _resolve_outbound_products_from_oms_item(item)
    if not lines:
        return _local_sku_from_oms_list_item(item)
    primary, _, _ = _summarize_outbound_products(lines)
    return primary or None


def _parse_xinhong_oms_pack_state(item: dict[str, Any]) -> str:
    """芯宏 OMS 列表/明细 → 与蓝舸一致的出库状态文案。"""
    for key in (
        "outbound_order_status",
        "outboundOrderStatus",
        "order_status",
        "status",
    ):
        code = _coerce_xinhong_status_code(item.get(key))
        if code is not None:
            mapped = XINHONG_OMS_STATUS_MAP.get(code)
            if mapped:
                return mapped

    for key in (
        "outbound_order_status",
        "outboundOrderStatus",
        "order_status",
        "status",
        "status_name",
        "statusName",
        "outbound_order_status_name",
    ):
        raw = item.get(key)
        if _coerce_xinhong_status_code(raw) is not None:
            continue
        text = normalize_langex_pack_state(str(raw or "").strip())
        if not text:
            continue
        if text in {LANGEX_PACK_STATE_VOIDED, "已取消", "取消", "作废"}:
            return LANGEX_PACK_STATE_VOIDED
        if "草稿" in text:
            return LANGEX_PACK_STATE_UNSUBMITTED
        if text in {"待出库"}:
            return "待出库"
        if "待处理" in text or "待审核" in text or text in {"待发货", "已下单"}:
            return LANGEX_PACK_STATE_PENDING
        if "出库中" in text or "处理中" in text or "拣货" in text or "仓库处理" in text:
            return LANGEX_PACK_STATE_OUTBOUNDING
        if any(k in text for k in ("已出库", "已发货", "运输中", "在途", "签收", "完成", "已交付")):
            return LANGEX_PACK_STATE_OUTBOUNDED
        if "异常" in text:
            return "异常"
        if text.isdigit():
            mapped = XINHONG_OMS_STATUS_MAP.get(int(text))
            if mapped:
                return mapped
    return ""


def _merge_order_search_entry(
    item: dict[str, Any],
    api_entry: dict[str, Any],
) -> dict[str, Any]:
    entry = dict(api_entry)
    tid = str(
        item.get("tracking_number")
        or item.get("trackingNumber")
        or entry.get("tracking_id")
        or ""
    ).strip()
    if tid:
        entry["tracking_id"] = tid
    list_state = _parse_xinhong_oms_pack_state(item)
    if list_state:
        entry["pack_state"] = list_state
        entry["state"] = list_state
    platform_order = _platform_order_from_oms_item(item)
    if platform_order:
        entry["order_no"] = platform_order
    code = item.get("outbound_order_code") or item.get("outboundOrderCode")
    if code:
        entry["outbound_order_code"] = code
    return entry


def _order_search_index_by_platform(
    items: list[dict[str, Any]],
    *,
    verbose: bool = False,
) -> dict[str, dict[str, Any]]:
    """从 OMS 列表收集平台单号 → WMS OrderSearch（含 detailList）。"""
    codes: list[str] = []
    seen: set[str] = set()
    default_platform = "TikTok"
    for item in items:
        po = _platform_order_from_oms_item(item)
        if not po or po in seen:
            continue
        seen.add(po)
        codes.append(po)
    if not codes:
        return {}
    try:
        from xinhong_open_api import (
            DEFAULT_PLATFORM_CODE,
            fetch_xinhong_outbound_by_platform_orders,
        )
    except ImportError:
        return {}

    by_platform: dict[str, dict[str, Any]] = {}
    try:
        rows = fetch_xinhong_outbound_by_platform_orders(
            codes,
            platform_code=DEFAULT_PLATFORM_CODE,
            verbose=verbose,
        )
    except Exception as exc:
        if verbose:
            print(f"[芯宏-3号仓] OrderSearch 批量失败，回退 OMS detail: {exc}")
        return {}
    for row in rows:
        po = str(row.get("platform_order_code") or row.get("order_no") or "").strip()
        if po:
            by_platform[po] = row
    if verbose and codes:
        print(
            f"[芯宏-3号仓] OrderSearch 平台单 {len(codes)} → 命中 {len(by_platform)}"
        )
    return by_platform


def fetch_xinhong_outbound_oms_index(
    start_time: str,
    end_time: str,
    *,
    page_size: int = 300,
    detail_workers: int = DETAIL_WORKERS,
    verbose: bool = True,
) -> list[dict[str, Any]]:
    """兼容旧名；实际走 WMS OrderListPage（见 fetch_xinhong_outbound_index）。"""
    _ = page_size, detail_workers
    return fetch_xinhong_outbound_index(start_time, end_time, verbose=verbose)


def fetch_xinhong_outbound_index(
    start_time: str,
    end_time: str,
    *,
    page_size: int = 300,
    detail_workers: int = DETAIL_WORKERS,
    verbose: bool = True,
) -> list[dict[str, Any]]:
    """WMS OrderListPage + 可选 OrderSearch 补查；detailList → local_sku，不走 OMS 网页。"""
    _ = page_size, detail_workers
    from xinhong_open_api import fetch_xinhong_outbound_for_window

    entries, _missed = fetch_xinhong_outbound_for_window(
        start_time,
        end_time,
        verbose=verbose,
    )
    out: list[dict[str, Any]] = []
    for entry in entries:
        local = _resolve_entry_local_sku(str(entry.get("local_sku") or ""))
        if not local:
            continue
        row = dict(entry)
        row["local_sku"] = local
        if row.get("pack_state"):
            row["state"] = row["pack_state"]
        out.append(row)
    return out


__all__ = [
    "fetch_xinhong_outbound_index",
    "fetch_xinhong_outbound_oms_index",
    "fetch_all_outbound_list",
    "fetch_outbound_items_by_platform_order",
    "enrich_index_with_platform_orders",
    "login_oms_portal",
    "WAREHOUSE_LABEL",
]


if __name__ == "__main__":
    from datetime import date, timedelta

    end = date.today()
    start = end - timedelta(days=7)
    st = f"{start.isoformat()} 00:00:00"
    et = f"{end.isoformat()} 23:59:59"
    rows = fetch_xinhong_outbound_index(st, et)
    print(f"共 {len(rows)} 条")
    for row in rows[:10]:
        print(row["tracking_id"], row["local_sku"])
