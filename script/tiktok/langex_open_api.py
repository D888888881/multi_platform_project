"""蓝舸开放平台 API（open.langex.ltd）：登录、库存、一件代发出库。"""

from __future__ import annotations

import math
import os
import re
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import requests

from fetch_config import DEFAULT_PAGE_WORKERS

BASE_URL = "https://open.langex.ltd"
CUSTOMER_BASE_URL = "https://customer.langex.ltd"
WAREHOUSE_LABEL = "蓝舸仓"
PORTAL_AGE_PAGE_SIZE = 100
DEFAULT_PAGE_SIZE = 100
# shipDates 查询 end 向后扩几天：TK 订单日与蓝舸发货日常差 1～2 天
SHIP_DATE_OVERLAP_DAYS = 2
COMMIT_DATE_OVERLAP_DAYS = SHIP_DATE_OVERLAP_DAYS  # 兼容旧参数名
# (connect, read) 秒；出库并发页多时读超时易触发，读侧放宽并带重试
HTTP_TIMEOUT = (15, 90)
HTTP_RETRIES = 3

# 默认读取 script/tiktok/file/密钥.txt（可用环境变量 LANGEX_SECRET_FILE 覆盖）
_DEFAULT_SECRET_FILE = Path(__file__).resolve().parent / "file" / "密钥.txt"

_token_lock = threading.Lock()
_auth_refresh_lock = threading.Lock()
_cached_token: str | None = None
_cached_key: str | None = None
_cached_secret: str | None = None
_cached_portal_token: str | None = None
_cached_entity_id: str | None = None
_warned_missing_entity_id = False

# /api/pack/query/sku 的 filter.sendDates|commitDates 不缩 total；日期增量用文档体 /api/pack/query + args.shipDates|commitDates
# 无文档筛选时的兜底：pack.code 形如 C260907411665 → 2026-09-07，客户端倒序翻页早停
_PACK_CODE_DATE_RE = re.compile(r"^C(\d{2})(\d{2})(\d{2})")
DOC_PACK_QUERY_PATH = "/api/pack/query"
DOC_PACK_TYPE = "代发"
PACK_SKU_ENRICH_WORKERS = 12
_cached_pack_house_id: str | None = None


class LangexOpenAPIError(RuntimeError):
    pass


def resolve_langex_secret_file(secret_file: str | Path | None = None) -> Path:
    if secret_file:
        return Path(secret_file)
    env = os.environ.get("LANGEX_SECRET_FILE", "").strip()
    if env:
        return Path(env)
    return _DEFAULT_SECRET_FILE


def _read_secret_file_text(secret_file: str | Path | None = None) -> str:
    path = resolve_langex_secret_file(secret_file)
    if not path.exists():
        raise LangexOpenAPIError(f"找不到蓝舸密钥文件: {path}")
    return path.read_text(encoding="utf-8")


def load_langex_credentials(secret_file: str | Path | None = None) -> tuple[str, str]:
    """从密钥文件读取 OpenKey / OpenSecret。"""
    text = _read_secret_file_text(secret_file)
    key_match = re.search(r"OpenKey\s*[：:]\s*(\S+)", text, re.IGNORECASE)
    secret_match = re.search(r"OpenSecret\s*[：:]\s*(\S+)", text, re.IGNORECASE)
    if not key_match or not secret_match:
        raise LangexOpenAPIError(
            f"密钥文件格式错误，需包含 OpenKey / OpenSecret: {_DEFAULT_SECRET_FILE}"
        )
    return key_match.group(1).strip(), secret_match.group(1).strip()


def load_langex_portal_token(secret_file: str | Path | None = None) -> str | None:
    """
    蓝舸客户门户 X-Token（与 Open API 不同，从浏览器 customer.langex.ltd 登录后抓包）。
    密钥文件增加一行 PortalToken：xxx，或环境变量 LANGEX_PORTAL_TOKEN。
    """
    env = os.environ.get("LANGEX_PORTAL_TOKEN", "").strip()
    if env:
        return env
    try:
        text = _read_secret_file_text(secret_file)
    except LangexOpenAPIError:
        return None
    for pattern in (
        r"PortalToken\s*[：:]\s*(\S+)",
        r"门户X-?Token\s*[：:]\s*(\S+)",
        r"CustomerX-?Token\s*[：:]\s*(\S+)",
    ):
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            return match.group(1).strip()
    return None


def get_portal_token(*, force_refresh: bool = False) -> str:
    global _cached_portal_token
    with _token_lock:
        if _cached_portal_token and not force_refresh:
            return _cached_portal_token
    token = load_langex_portal_token()
    if not token:
        raise LangexOpenAPIError(
            "未配置蓝舸门户 Token：在 密钥.txt 增加 PortalToken（从 customer.langex.ltd 抓包），"
            "或设置环境变量 LANGEX_PORTAL_TOKEN"
        )
    with _token_lock:
        _cached_portal_token = token
    return token


def resolve_langex_entity_id(*, secret_file: str | Path | None = None, verbose: bool = False) -> str:
    """门户库龄 filter.entityId；优先配置文件 / 环境变量，否则从 Open API 库存样例推断。"""
    global _cached_entity_id
    if _cached_entity_id:
        return _cached_entity_id

    env = os.environ.get("LANGEX_ENTITY_ID", "").strip()
    if env:
        _cached_entity_id = env
        return env

    try:
        text = _read_secret_file_text(secret_file)
        match = re.search(r"EntityId\s*[：:]\s*(\S+)", text, re.IGNORECASE)
        if match:
            entity_id = match.group(1).strip()
            _cached_entity_id = entity_id
            return entity_id
    except LangexOpenAPIError:
        pass

    get_token()
    _page, items, _total = fetch_stock_page(1, page_size=1, remain_only=False)
    for record in items:
        entity_id = str(record.get("entityId") or "").strip()
        if entity_id:
            _cached_entity_id = entity_id
            if verbose:
                print(f"[蓝舸仓] 推断 entityId={entity_id}")
            return entity_id
    raise LangexOpenAPIError("无法解析蓝舸 entityId，请在 密钥.txt 增加 EntityId")


def clear_langex_open_token_cache() -> None:
    """清除 Open API 进程内 token（Worker 更新密钥后或 401 排查用）。"""
    global _cached_token, _cached_key, _cached_secret
    with _token_lock:
        _cached_token = None
        _cached_key = None
        _cached_secret = None


def login(open_key: str | None = None, open_secret: str | None = None) -> str:
    """登录获取 X-Token，并缓存到进程内。"""
    global _cached_token, _cached_key, _cached_secret
    if not open_key or not open_secret:
        open_key, open_secret = load_langex_credentials()

    resp = requests.post(
        f"{BASE_URL}/api/login",
        data={"openKey": open_key, "openSecret": open_secret},
        timeout=(10, 30),
    )
    token = resp.headers.get("X-Token")
    if not token:
        token = resp.cookies.get("X-Token")
    if resp.status_code >= 400 or not token:
        detail = ""
        try:
            detail = (resp.json() or {}).get("detail") or resp.text[:120]
        except Exception:
            detail = resp.text[:120]
        raise LangexOpenAPIError(f"蓝舸登录失败 HTTP {resp.status_code}: {detail}")

    with _token_lock:
        _cached_token = token
        _cached_key = open_key
        _cached_secret = open_secret
    return token


def get_token(*, force_refresh: bool = False) -> str:
    global _cached_token
    with _token_lock:
        if _cached_token and not force_refresh:
            return _cached_token
    # 强制刷新时从磁盘重读 OpenKey/OpenSecret，避免 Worker 长期驻留旧密钥
    if force_refresh:
        clear_langex_open_token_cache()
    return login(None, None)


def _request_json(
    method: str,
    path: str,
    *,
    payload: dict[str, Any] | None = None,
    retry_on_401: bool = True,
    retries: int = HTTP_RETRIES,
) -> dict[str, Any]:
    import time

    token = get_token()
    headers = {
        "X-Token": token,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    url = f"{BASE_URL}{path}"
    last_err: Exception | None = None
    auth_retried = False

    for attempt in range(1, max(1, retries) + 1):
        try:
            if method.upper() == "GET":
                resp = requests.get(
                    url, headers=headers, params=payload or {}, timeout=HTTP_TIMEOUT
                )
            else:
                resp = requests.post(
                    url, headers=headers, json=payload or {}, timeout=HTTP_TIMEOUT
                )
        except (requests.Timeout, requests.ConnectionError) as exc:
            last_err = exc
            if attempt < retries:
                time.sleep(min(8.0, 1.5 * attempt))
                continue
            raise LangexOpenAPIError(
                f"蓝舸 API 超时/断连 {method} {path}: {exc}"
            ) from exc

        if resp.status_code == 401 and retry_on_401 and not auth_retried:
            with _auth_refresh_lock:
                token = get_token(force_refresh=True)
            headers["X-Token"] = token
            auth_retried = True
            continue

        if resp.status_code >= 400:
            secret_path = resolve_langex_secret_file()
            hint = ""
            if resp.status_code == 401:
                hint = (
                    "；若 /api/login 仍成功而库存/出库 401，多为 OpenKey 无权限或已失效，"
                    "请在 open.langex.ltd 核对应用并更新密钥文件后重启 Celery Worker"
                )
            raise LangexOpenAPIError(
                f"蓝舸 API 失败 {method} {path} HTTP {resp.status_code}: {resp.text[:200]}"
                f"（密钥文件={secret_path}，exists={secret_path.exists()}）{hint}"
            )
        if not resp.text:
            return {}
        data = resp.json()
        if not isinstance(data, dict):
            raise LangexOpenAPIError(f"蓝舸 API 返回非对象: {path}")
        return data

    raise LangexOpenAPIError(f"蓝舸 API 失败 {method} {path}: {last_err}")


def fetch_houses() -> list[dict[str, Any]]:
    data = _request_json("POST", "/api/house/avail", payload={"page": "1", "size": "100", "filter": {}})
    return data.get("values") or []


def _enrich_pack_filter(filt: dict[str, Any]) -> dict[str, Any]:
    """
    补全 Open API 出库 filter（仍传给服务端；实测可能不生效，翻页靠 code 日期客户端筛选）。

    门户旧接口（customer.langex.ltd/api/pack/query）必填 entityId + type。
    """
    global _warned_missing_entity_id
    out = dict(filt)
    has_date = bool(out.get("sendDates") or out.get("commitDates"))
    if not has_date:
        return out
    if not out.get("type"):
        out["type"] = "一件代发"
    if out.get("entityId"):
        return out
    try:
        out["entityId"] = resolve_langex_entity_id(verbose=False)
    except Exception as exc:
        if not _warned_missing_entity_id:
            _warned_missing_entity_id = True
            print(
                f"[蓝舸仓] 未配置 EntityId（{exc}）；"
                f"Open API 出库改按 pack.code 日期客户端筛选，门户库龄仍需 EntityId"
            )
    return out


def _parse_iso_date(value: str) -> date:
    raw = (value or "").strip()[:10]
    return date.fromisoformat(raw)


def parse_pack_code_date(record: dict[str, Any]) -> date | None:
    """从出库单 code（C260907411665）解析日期；Open API 响应无 sendDate 字段时用此代替。"""
    code = str(record.get("code") or "").strip()
    match = _PACK_CODE_DATE_RE.match(code)
    if not match:
        return None
    try:
        return date(
            2000 + int(match.group(1)),
            int(match.group(2)),
            int(match.group(3)),
        )
    except ValueError:
        return None


def _pack_record_in_date_range(
    record: dict[str, Any],
    start_d: date,
    end_d: date,
) -> bool:
    pack_d = parse_pack_code_date(record)
    if pack_d is None:
        return False
    return start_d <= pack_d <= end_d


def fetch_pack_page(
    page: int,
    *,
    page_size: int = DEFAULT_PAGE_SIZE,
    send_dates: list[str] | None = None,
    state: str | None = None,
    track_no: str | None = None,
    order_no: str | None = None,
    house_id: str | None = None,
    extra_filter: dict[str, Any] | None = None,
) -> tuple[int, list[dict[str, Any]], int | None]:
    """一件代发出库单分页查询。"""
    filt: dict[str, Any] = {}
    if send_dates:
        filt["sendDates"] = send_dates
    if state:
        filt["state"] = state
    if track_no:
        filt["trackNo"] = track_no
    if order_no:
        filt["orderNo"] = order_no
    if house_id:
        filt["houseId"] = house_id
    if extra_filter:
        filt.update(extra_filter)
    filt = _enrich_pack_filter(filt)

    data = _request_json(
        "POST",
        "/api/pack/query/sku",
        payload={"page": str(page), "size": str(page_size), "filter": filt},
    )
    items = data.get("values") or []
    total = data.get("total")
    try:
        total_int = int(total) if total is not None else None
    except (TypeError, ValueError):
        total_int = None
    return page, items, total_int


def fetch_stock_page(
    page: int,
    *,
    page_size: int = DEFAULT_PAGE_SIZE,
    house_id: str | None = None,
    code: str | None = None,
    name: str | None = None,
    remain_only: bool = False,
) -> tuple[int, list[dict[str, Any]], int | None]:
    """一件代发库存分页查询。"""
    filt: dict[str, Any] = {}
    if house_id:
        filt["houseId"] = house_id
    if code:
        filt["code"] = code
    if name:
        filt["name"] = name
    if remain_only:
        filt["remain"] = True

    data = _request_json(
        "POST",
        "/api/stock/sku/avail",
        payload={"page": str(page), "size": str(page_size), "filter": filt},
    )
    items = data.get("values") or []
    total = data.get("total")
    try:
        total_int = int(total) if total is not None else None
    except (TypeError, ValueError):
        total_int = None
    return page, items, total_int


def fetch_item_page(
    page: int,
    *,
    page_size: int = DEFAULT_PAGE_SIZE,
    code: str | None = None,
) -> tuple[int, list[dict[str, Any]], int | None]:
    """SKU 主数据分页（基础数据 /api/item/avail）。"""
    filt: dict[str, Any] = {}
    if code:
        filt["code"] = code

    data = _request_json(
        "POST",
        "/api/item/avail",
        payload={"page": str(page), "size": str(page_size), "filter": filt},
    )
    items = data.get("values") or []
    total = data.get("total")
    try:
        total_int = int(total) if total is not None else None
    except (TypeError, ValueError):
        total_int = None
    return page, items, total_int


def _safe_dim(value: Any) -> float:
    try:
        if value is None or value == "":
            return 0.0
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def parse_item_record(record: dict[str, Any]) -> dict[str, Any] | None:
    """蓝舸 SKU 主数据 → 本地产品字段。"""
    code = str(record.get("code") or "").strip()
    if not code:
        return None
    return {
        "local_sku": code,
        "product_name": str(record.get("name") or "")[:512],
        "weight_kg": _safe_dim(record.get("weight")),
        "length_cm": _safe_dim(record.get("length")),
        "width_cm": _safe_dim(record.get("width")),
        "height_cm": _safe_dim(record.get("height")),
        "langex_item_id": str(record.get("id") or "")[:64],
        "source": "langex_api",
    }


def fetch_all_items(
    *,
    page_size: int = DEFAULT_PAGE_SIZE,
    page_workers: int = DEFAULT_PAGE_WORKERS,
    verbose: bool = True,
) -> list[dict[str, Any]]:
    """并发拉取全部 SKU 主数据。"""

    def _page(page: int) -> tuple[int, list[dict[str, Any]], int | None]:
        return fetch_item_page(page, page_size=page_size)

    return _fetch_all_pages(
        _page,
        page_size=page_size,
        page_workers=page_workers,
        label="蓝舸仓-SKU主数据",
        verbose=verbose,
    )


def fetch_langex_item_map(
    *,
    page_workers: int = DEFAULT_PAGE_WORKERS,
    verbose: bool = True,
) -> dict[str, dict[str, Any]]:
    """{local_sku: parse_item_record(...)}。"""
    records = fetch_all_items(page_workers=page_workers, verbose=verbose)
    out: dict[str, dict[str, Any]] = {}
    for record in records:
        parsed = parse_item_record(record)
        if parsed:
            out[parsed["local_sku"]] = parsed
    if verbose:
        print(f"[蓝舸仓] SKU 主数据 {len(out)} 条")
    return out


def _pack_date_range(start_date: str, end_date: str) -> list[str]:
    """蓝舸 pack 日期筛选：起止 datetime；兼容只传 YYYY-MM-DD。"""
    start_raw = (start_date or "").strip()
    end_raw = (end_date or "").strip()
    if not start_raw or not end_raw:
        return [start_date, end_date]
    if " " in start_raw or "T" in start_raw:
        return [start_raw, end_raw]
    s = start_raw[:10]
    e = end_raw[:10]
    return [f"{s} 00:00:00", f"{e} 23:59:59"]


def _item_key(item: dict[str, Any]) -> str:
    return str(item.get("id") or item.get("trackNo") or item.get("code") or "")


def _merge_unique(
    all_items: list[dict[str, Any]],
    seen_ids: set[str],
    items: list[dict[str, Any]],
) -> int:
    added = 0
    for item in items:
        key = _item_key(item)
        if key and key in seen_ids:
            continue
        if key:
            seen_ids.add(key)
        all_items.append(item)
        added += 1
    return added


def _fetch_all_pages(
    fetch_page_fn,
    *,
    page_size: int,
    page_workers: int,
    label: str,
    verbose: bool,
    progress_callback=None,
    ignore_api_total: bool = False,
) -> list[dict[str, Any]]:
    all_items: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    def _emit(done: int, total_pages: int, message: str) -> None:
        if not progress_callback:
            return
        try:
            progress_callback(
                {
                    "phase": "fetch",
                    "done": int(done),
                    "total": int(max(1, total_pages)),
                    "message": message,
                }
            )
        except Exception:
            pass

    first_page, first_items, total = fetch_page_fn(1)
    if verbose:
        print(
            f"[{label}] 第 1 页: {len(first_items)} 条"
            + (f"，后台 total={total}" if total is not None else "")
        )
    _merge_unique(all_items, seen_ids, first_items)

    if not first_items:
        if verbose:
            print(f"[{label}] 全量拉取完成，共 0 条")
        _emit(1, 1, f"{label}：无数据")
        return all_items

    if ignore_api_total and total is not None:
        if verbose:
            print(
                f"[{label}] 已带日期筛选，忽略 API total={total}（全库计数），"
                f"顺序翻页至数据结束"
            )
        total = None

    if total is None or total <= 0:
        if verbose:
            print(f"[{label}] 顺序翻页（非并发）…")
        _emit(1, 1, f"{label}：顺序翻页中…")
        page = 2
        while True:
            _, items, _ = fetch_page_fn(page)
            if not items:
                break
            added = _merge_unique(all_items, seen_ids, items)
            if verbose:
                print(f"[{label}] 第 {page} 页: {len(items)} 条，累计 {len(all_items)}")
            _emit(page, page, f"{label}：第 {page} 页，累计 {len(all_items)}")
            if added == 0 or len(items) < page_size:
                break
            page += 1
        if verbose:
            print(f"[{label}] 全量拉取完成，共 {len(all_items)} 条")
        return all_items

    total_pages = max(1, math.ceil(total / page_size))
    remaining = list(range(2, total_pages + 1))
    _emit(1, total_pages, f"{label}：第 1/{total_pages} 页")
    if not remaining:
        if verbose:
            print(f"[{label}] 全量拉取完成，共 {len(all_items)} 条（1 页）")
        return all_items

    workers = max(1, min(page_workers, len(remaining)))
    if verbose:
        print(f"[{label}] 共 {total_pages} 页，并发拉取剩余 {len(remaining)} 页（workers={workers}）...")

    page_results: dict[int, list[dict[str, Any]]] = {}
    errors: list[tuple[int, Exception]] = []
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {executor.submit(fetch_page_fn, page): page for page in remaining}
        done = 0
        for future in as_completed(futures):
            page_no = futures[future]
            done += 1
            try:
                page, items, _ = future.result()
                page_results[page] = items
                if verbose and (done % 5 == 0 or done == len(remaining)):
                    print(f"[{label}] 并发进度 {done}/{len(remaining)}")
                if done % 3 == 0 or done == len(remaining):
                    _emit(
                        1 + done,
                        total_pages,
                        f"{label}：并发 {done}/{len(remaining)} 页",
                    )
            except Exception as exc:
                errors.append((page_no, exc))

    # 失败页串行补拉（降低并发抖动导致的超时）
    if errors:
        retry_pages = [p for p, _ in errors]
        if verbose:
            print(f"[{label}] {len(retry_pages)} 页失败，串行重试: {retry_pages[:10]}...")
        still: list[tuple[int, Exception]] = []
        for page_no in retry_pages:
            try:
                page, items, _ = fetch_page_fn(page_no)
                page_results[page] = items
            except Exception as exc:
                still.append((page_no, exc))
        errors = still

    if errors:
        failed = ", ".join(f"p{p}:{type(e).__name__}" for p, e in errors[:5])
        raise LangexOpenAPIError(
            f"[{label}] {len(errors)} 页拉取失败: {failed}"
        ) from errors[0][1]

    for page in sorted(page_results):
        items = page_results[page]
        _merge_unique(all_items, seen_ids, items)

    if verbose:
        print(
            f"[{label}] 并发拉取完成，已合并 {len(page_results)} 页，"
            f"累计 {len(all_items)} 条"
        )
        print(
            f"[{label}] 全量拉取完成，共 {len(all_items)} 条"
            f"（预期 total={total}，{total_pages} 页，并发 workers={workers}）"
        )
    return all_items


def _fetch_pack_pages_by_code_date(
    start_date: str,
    end_date: str,
    fetch_page_fn,
    *,
    page_size: int,
    label: str,
    verbose: bool,
    progress_callback=None,
) -> list[dict[str, Any]]:
    """
    Open API 出库 filter 不生效时，按 pack.code 内嵌日期倒序翻页并早停。

    列表按日期从新到旧；当页内最早 code 日期早于 start_date 时停止（约 35 页/天）。
    """
    start_d = _parse_iso_date(start_date)
    end_d = _parse_iso_date(end_date)
    all_items: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    page = 1
    scanned = 0

    def _emit(done: int, message: str) -> None:
        if not progress_callback:
            return
        try:
            progress_callback(
                {
                    "phase": "fetch",
                    "done": int(done),
                    "total": int(max(1, done)),
                    "message": message,
                }
            )
        except Exception:
            pass

    if verbose:
        print(
            f"[{label}] 按 code 日期 {start_d}~{end_d} 翻页"
            f"（Open API filter 无效，忽略 total）"
        )

    while True:
        _, items, api_total = fetch_page_fn(page)
        scanned += len(items)
        in_range = [r for r in items if _pack_record_in_date_range(r, start_d, end_d)]
        added = _merge_unique(all_items, seen_ids, in_range)

        page_dates = [parse_pack_code_date(r) for r in items]
        parsed_dates = [d for d in page_dates if d is not None]
        page_min = min(parsed_dates) if parsed_dates else None
        page_max = max(parsed_dates) if parsed_dates else None

        if verbose:
            extra = ""
            if page_min and page_max:
                extra = f"，code 日期 {page_min}~{page_max}"
            if api_total is not None and page == 1:
                extra += f"，API total={api_total}（全库，已忽略）"
            print(
                f"[{label}] 第 {page} 页: {len(items)} 条，"
                f"命中 {len(in_range)}，累计 {len(all_items)}{extra}"
            )
        _emit(page, f"{label}：第 {page} 页，累计 {len(all_items)}")

        if not items:
            break
        if page_min is not None and page_min < start_d:
            if verbose:
                print(
                    f"[{label}] 第 {page} 页最早 {page_min} < {start_d}，停止翻页"
                    f"（共扫 {scanned} 条 API 行）"
                )
            break
        if len(items) < page_size:
            break
        page += 1

    if verbose:
        print(f"[{label}] 完成，区间内 {len(all_items)} 条（翻页 {page} 页）")
    return all_items


def _use_doc_pack_date_query() -> bool:
    """默认 POST /api/pack/query + shipDates；设 LANGEX_PACK_DOC_DATE_QUERY=0 回退 sku 翻页 + code 早停。"""
    v = os.environ.get("LANGEX_PACK_DOC_DATE_QUERY", "1").strip().lower()
    return v not in ("0", "false", "no")


def _pack_dates_doc(start_date: str, end_date: str) -> list[str]:
    """文档出库日期：双闭区间 YYYY-MM-DD（结束日含当天）。"""
    s = (start_date or "").strip()[:10]
    e = (end_date or "").strip()[:10]
    return [s, e]


def _default_pack_house_id() -> str:
    global _cached_pack_house_id
    if _cached_pack_house_id is not None:
        return _cached_pack_house_id
    try:
        houses = fetch_houses()
        _cached_pack_house_id = str(houses[0].get("id") or "") if houses else ""
    except LangexOpenAPIError:
        _cached_pack_house_id = ""
    return _cached_pack_house_id


def _build_doc_pack_args(date_key: str, start_date: str, end_date: str) -> dict[str, Any]:
    args: dict[str, Any] = {"type": DOC_PACK_TYPE}
    house_id = _default_pack_house_id()
    if house_id:
        args["houseId"] = house_id
    args[date_key] = _pack_dates_doc(start_date, end_date)
    return args


def fetch_pack_query_doc_page(
    page: int,
    *,
    page_size: int = DEFAULT_PAGE_SIZE,
    args: dict[str, Any],
) -> tuple[int, list[dict[str, Any]], int | None]:
    """文档出库单分页：POST /api/pack/query，body { current, size, args }。"""
    data = _request_json(
        "POST",
        DOC_PACK_QUERY_PATH,
        payload={"current": page, "size": page_size, "args": args},
    )
    items = data.get("records") or data.get("values") or []
    total = data.get("total")
    try:
        total_int = int(total) if total is not None else None
    except (TypeError, ValueError):
        total_int = None
    return page, items, total_int


def fetch_all_pack_query_doc(
    start_date: str,
    end_date: str,
    *,
    date_key: str,
    page_size: int = DEFAULT_PAGE_SIZE,
    page_workers: int = DEFAULT_PAGE_WORKERS,
    verbose: bool = True,
    progress_callback=None,
) -> list[dict[str, Any]]:
    """按文档 args 日期字段服务端筛选后翻页（shipDates / commitDates）。"""
    args = _build_doc_pack_args(date_key, start_date, end_date)

    def _page(page: int) -> tuple[int, list[dict[str, Any]], int | None]:
        return fetch_pack_query_doc_page(page, page_size=page_size, args=args)

    return _fetch_all_pages(
        _page,
        page_size=page_size,
        page_workers=page_workers,
        label=f"蓝舸仓-出库(OpenAPI-doc-{date_key})",
        verbose=verbose,
        progress_callback=progress_callback,
        ignore_api_total=False,
    )


def _pack_record_has_line_skus(record: dict[str, Any]) -> bool:
    for ln in record.get("lines") or []:
        if isinstance(ln, dict) and str(ln.get("code") or "").strip():
            return True
    return False


def _enrich_pack_records_with_sku_entries(
    summary_records: list[dict[str, Any]],
    *,
    workers: int = PACK_SKU_ENRICH_WORKERS,
    verbose: bool = True,
) -> list[dict[str, Any]]:
    """文档列表无 entries 且无 lines 时，按 code 调 /api/pack/query/sku 补明细。"""
    by_code: dict[str, dict[str, Any]] = {}
    need: list[str] = []
    seen_code: set[str] = set()

    for record in summary_records:
        code = str(record.get("code") or "").strip()
        if not code or code in seen_code:
            continue
        seen_code.add(code)
        if record.get("entries") or _pack_record_has_line_skus(record):
            by_code[code] = record
        else:
            need.append(code)

    failed = 0

    def _fetch_one(pack_code: str) -> tuple[str, dict[str, Any] | None]:
        _, items, _ = fetch_pack_page(
            1, page_size=20, extra_filter={"code": pack_code}
        )
        return pack_code, (items[0] if items else None)

    if need:
        pool_workers = max(1, min(workers, len(need)))
        if verbose:
            print(f"[蓝舸仓] SKU 明细补拉 {len(need)} 单（workers={pool_workers}）…")
        with ThreadPoolExecutor(max_workers=pool_workers) as executor:
            futures = {executor.submit(_fetch_one, c): c for c in need}
            for future in as_completed(futures):
                try:
                    code, row = future.result()
                    if row:
                        by_code[code] = row
                    else:
                        failed += 1
                except Exception:
                    failed += 1

    out: list[dict[str, Any]] = []
    seen_id: set[str] = set()
    for record in summary_records:
        code = str(record.get("code") or "").strip()
        row = by_code.get(code) if code else None
        if not row:
            continue
        rid = str(row.get("id") or "").strip() or code
        if rid in seen_id:
            continue
        seen_id.add(rid)
        out.append(row)

    if verbose:
        msg = (
            f"[蓝舸仓] SKU 明细完成：列表 {len(summary_records)} → 可解析 {len(out)}"
        )
        if failed:
            msg += f"，缺失 {failed}"
        print(msg)
    return out


def _fetch_all_pack_pages_doc_or_fallback(
    start_date: str,
    end_date: str,
    *,
    date_key: str,
    page_size: int,
    page_workers: int,
    state: str | None,
    verbose: bool,
    progress_callback,
    fallback_label: str,
    enrich_sku: bool = True,
) -> list[dict[str, Any]]:
    if _use_doc_pack_date_query():
        try:
            summaries = fetch_all_pack_query_doc(
                start_date,
                end_date,
                date_key=date_key,
                page_size=page_size,
                page_workers=page_workers,
                verbose=verbose,
                progress_callback=progress_callback,
            )
            if enrich_sku:
                return _enrich_pack_records_with_sku_entries(summaries, verbose=verbose)
            return summaries
        except LangexOpenAPIError as exc:
            if verbose:
                print(
                    f"[蓝舸仓] 文档 {date_key} 拉取失败，回退 code 日期翻页: {exc}"
                )

    def _page(page: int) -> tuple[int, list[dict[str, Any]], int | None]:
        return fetch_pack_page(page, page_size=page_size, state=state)

    return _fetch_pack_pages_by_code_date(
        start_date,
        end_date,
        _page,
        page_size=page_size,
        label=fallback_label,
        verbose=verbose,
        progress_callback=progress_callback,
    )


def fetch_all_pack_pages(
    start_date: str,
    end_date: str,
    *,
    page_size: int = DEFAULT_PAGE_SIZE,
    page_workers: int = DEFAULT_PAGE_WORKERS,
    state: str | None = None,
    verbose: bool = True,
    progress_callback=None,
    enrich_sku: bool = True,
) -> list[dict[str, Any]]:
    """按发货日期区间拉取出库单（默认 /api/pack/query shipDates；失败回退 sku 翻页 + code 早停）。"""

    _ = enrich_sku  # sku 翻页路径已是明细结构，无需二次 enrich
    if _use_doc_pack_date_query():
        return _fetch_all_pack_pages_doc_or_fallback(
            start_date,
            end_date,
            date_key="shipDates",
            page_size=page_size,
            page_workers=page_workers,
            state=state,
            verbose=verbose,
            progress_callback=progress_callback,
            fallback_label="蓝舸仓-出库(OpenAPI-sendDates-fallback)",
            enrich_sku=False,
        )

    def _page(page: int) -> tuple[int, list[dict[str, Any]], int | None]:
        return fetch_pack_page(page, page_size=page_size, state=state)

    _ = page_workers
    return _fetch_pack_pages_by_code_date(
        start_date,
        end_date,
        _page,
        page_size=page_size,
        label="蓝舸仓-出库(OpenAPI-shipDates-fallback)",
        verbose=verbose,
        progress_callback=progress_callback,
    )


def fetch_all_pack_pages_by_commit(
    start_date: str,
    end_date: str,
    *,
    page_size: int = DEFAULT_PAGE_SIZE,
    page_workers: int = DEFAULT_PAGE_WORKERS,
    state: str | None = None,
    verbose: bool = True,
    progress_callback=None,
    enrich_sku: bool = True,
) -> list[dict[str, Any]]:
    """
    按提交日期区间拉取出库单。

    Open API 无 commitTime 字段；code 前缀日与 commit 日一致，仍用 code 日期筛选。
    """

    _ = enrich_sku
    if _use_doc_pack_date_query():
        return _fetch_all_pack_pages_doc_or_fallback(
            start_date,
            end_date,
            date_key="commitDates",
            page_size=page_size,
            page_workers=page_workers,
            state=state,
            verbose=verbose,
            progress_callback=progress_callback,
            fallback_label="蓝舸仓-出库(OpenAPI-commitDates-fallback)",
            enrich_sku=True,
        )

    def _page(page: int) -> tuple[int, list[dict[str, Any]], int | None]:
        return fetch_pack_page(page, page_size=page_size, state=state)

    _ = page_workers
    return _fetch_pack_pages_by_code_date(
        start_date,
        end_date,
        _page,
        page_size=page_size,
        label="蓝舸仓-出库(OpenAPI-commitDates)",
        verbose=verbose,
        progress_callback=progress_callback,
    )


def _merge_pack_records_by_id(*groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    for records in groups:
        for record in records:
            rid = str(record.get("id") or "").strip()
            if not rid:
                continue
            merged[rid] = record
    return list(merged.values())


def fetch_all_stock_sku(
    *,
    house_id: str | None = None,
    remain_only: bool = True,
    page_size: int = DEFAULT_PAGE_SIZE,
    page_workers: int = DEFAULT_PAGE_WORKERS,
    verbose: bool = True,
    progress_callback=None,
) -> list[dict[str, Any]]:
    """并发拉取一件代发库存列表。"""

    def _page(page: int) -> tuple[int, list[dict[str, Any]], int | None]:
        return fetch_stock_page(
            page,
            page_size=page_size,
            house_id=house_id,
            remain_only=remain_only,
        )

    return _fetch_all_pages(
        _page,
        page_size=page_size,
        page_workers=page_workers,
        label="蓝舸仓-库存(OpenAPI)",
        verbose=verbose,
        progress_callback=progress_callback,
    )


def _pack_detail_rows(record: dict[str, Any]) -> list[dict[str, Any]]:
    """entries（sku 接口）或 lines（文档列表）→ 统一的 code/qty 行。"""
    raw_entries = record.get("entries") or []
    rows: list[dict[str, Any]] = []
    for entry in raw_entries:
        if not isinstance(entry, dict):
            continue
        code = entry.get("code") or (entry.get("item") or {}).get("code")
        code_s = str(code or "").strip()
        if not code_s:
            continue
        qty = entry.get("amount")
        rows.append({"code": code_s, "amount": qty})
    if rows:
        return rows
    for ln in record.get("lines") or []:
        if not isinstance(ln, dict):
            continue
        code_s = str(ln.get("code") or "").strip()
        if not code_s:
            continue
        qty = ln.get("amount")
        if qty is None:
            qty = ln.get("expectN")
        rows.append({"code": code_s, "amount": qty})
    return rows


def parse_pack_record(record: dict[str, Any]) -> dict[str, Any] | None:
    """出库单 → tracking / 平台单号 索引条目（支持 entries 或 lines）。"""
    detail_rows = _pack_detail_rows(record)
    if not detail_rows:
        return None
    entry = detail_rows[0]
    local_sku = entry["code"]
    track_no = str(record.get("trackNo") or "").strip()
    waybill_no = str(record.get("waybillNo") or "").strip()
    order_no = str(
        record.get("orderNo") or record.get("mirrorNo") or ""
    ).strip()
    if not track_no and not waybill_no and not order_no:
        return None
    # 毛利/防超卖 tracking 匹配优先运单号（TK 常见 JMX），否则物流单号
    primary_tracking = waybill_no or track_no
    pack_state = str(record.get("state") or record.get("status") or "").strip()
    try:
        qty = int(float(entry.get("amount") or 1))
    except (TypeError, ValueError):
        qty = 1
    pack_code = str(record.get("code") or "").strip()
    out: dict[str, Any] = {
        "tracking_id": primary_tracking,
        "track_no": track_no,
        "waybill_no": waybill_no,
        "order_no": order_no,
        "local_sku": local_sku,
        "warehouse": WAREHOUSE_LABEL,
        "source": "langex",
        "pack_id": record.get("id"),
        "pack_code": pack_code,
        # 出库单号（蓝舸 pack.code，如 C260907411665）
        "outbound_order_no": pack_code,
        "state": pack_state,
        "pack_state": pack_state,
        "qty": qty,
        "outbound_qty": qty,
    }
    if len(detail_rows) > 1:
        multi: list[dict[str, Any]] = []
        for row in detail_rows:
            try:
                q = int(float(row.get("amount") or 1))
            except (TypeError, ValueError):
                q = 1
            multi.append({"local_sku": row["code"], "qty": max(1, q)})
        out["outbound_lines"] = multi
    return out


def parse_stock_record(record: dict[str, Any]) -> dict[str, Any] | None:
    """库存行 → sku 可用量。"""
    item = record.get("item") or {}
    code = item.get("code") or record.get("code")
    if not code:
        return None
    try:
        avail = int(float(record.get("avail") or 0))
    except (TypeError, ValueError):
        avail = 0
    try:
        lock = int(float(record.get("lock") or 0))
    except (TypeError, ValueError):
        lock = 0
    try:
        broken = int(float(record.get("broken") or 0))
    except (TypeError, ValueError):
        broken = 0
    out = {
        "local_sku": str(code).strip(),
        "avail": avail,
        "lock": lock,
        "broken": broken,
        "warehouse": WAREHOUSE_LABEL,
        "item_name": item.get("name") or "",
        "stock_id": record.get("id"),
        "source": "langex_open",
    }
    try:
        from oversell.stock_age import extract_stock_age

        age = extract_stock_age(record, avail=avail, detail=item if isinstance(item, dict) else None)
        if age:
            out.update(age)
    except Exception:
        pass
    return out


def _extend_end_date(end_date: str, extra_days: int) -> str:
    raw = (end_date or "").strip()[:10]
    if not raw or extra_days <= 0:
        return end_date
    try:
        return (date.fromisoformat(raw) + timedelta(days=int(extra_days))).isoformat()
    except ValueError:
        return end_date


def fetch_langex_outbound_entries_by_waybills(
    waybill_nos: list[str],
    *,
    verbose: bool = False,
) -> list[dict[str, Any]]:
    """
    按运单号精确查蓝舸出库（文档 /api/pack/query args.waybillNo）。

    sku 列表翻页的 waybill filter 不生效时，用此补全 MapTracking。
    """
    get_token()
    house_id = _default_pack_house_id()
    args_base: dict[str, Any] = {"type": DOC_PACK_TYPE}
    if house_id:
        args_base["houseId"] = house_id

    seen: set[str] = set()
    doc_rows: list[dict[str, Any]] = []
    for raw in waybill_nos:
        wb = str(raw or "").strip()
        if not wb or wb in seen:
            continue
        seen.add(wb)
        args = {**args_base, "waybillNo": wb}
        try:
            _, records, total = fetch_pack_query_doc_page(1, page_size=5, args=args)
        except LangexOpenAPIError:
            continue
        if not records:
            continue
        if total is not None and int(total) != 1:
            continue
        doc_rows.append(records[0])

    if verbose and doc_rows:
        print(f"[蓝舸仓] waybillNo 补查命中 {len(doc_rows)}/{len(seen)} 单")

    entries: list[dict[str, Any]] = []
    for record in doc_rows:
        parsed = parse_pack_record(record)
        if parsed:
            entries.append(parsed)
            continue
        code = str(record.get("code") or "").strip()
        if not code:
            continue
        try:
            _, items, _ = fetch_pack_page(1, page_size=5, extra_filter={"code": code})
        except LangexOpenAPIError:
            continue
        if items:
            parsed = parse_pack_record(items[0])
            if parsed:
                entries.append(parsed)
    return entries


def fetch_langex_outbound_index(
    start_date: str,
    end_date: str,
    *,
    page_workers: int = DEFAULT_PAGE_WORKERS,
    commit_overlap_days: int = COMMIT_DATE_OVERLAP_DAYS,
    ship_overlap_days: int | None = None,
    verbose: bool = True,
) -> list[dict[str, Any]]:
    """
    蓝舸出库索引：单趟文档 shipDates（/api/pack/query，列表 lines 即明细）；
    end 向后扩 ship_overlap_days。失败时回退 sku 翻页 + code 日期。
    """
    get_token()
    overlap = (
        int(ship_overlap_days)
        if ship_overlap_days is not None
        else int(commit_overlap_days)
    )
    ship_end = _extend_end_date(end_date, overlap)
    end_short = str(end_date or "").strip()[:10]
    ship_end_short = str(ship_end or "").strip()[:10]
    if verbose and ship_end_short != end_short:
        print(
            f"[蓝舸仓] shipDates {start_date}~{ship_end} "
            f"(订单止日 {end_short} +{overlap} 天)"
        )
    records = fetch_all_pack_pages(
        start_date,
        ship_end,
        page_workers=page_workers,
        verbose=verbose,
    )
    entries: list[dict[str, Any]] = []
    for record in records:
        parsed = parse_pack_record(record)
        if parsed:
            entries.append(parsed)
    if verbose:
        print(
            f"[蓝舸仓] 解析完成 出库单 {len(records)} → 有效条目 {len(entries)}"
        )
    return entries


def fetch_langex_avail_for_local_skus(
    local_skus: list[str],
    *,
    verbose: bool = True,
    inter_request_sleep: float = 0.12,
) -> dict[str, int]:
    """
    按 SKU 串行查 avail（filter.code），供待补货执行前拉实时库存。
    避免全量分页 + 多线程导致 token 争用/401；待补 SKU 数量通常较少。
    """
    codes = [str(s).strip() for s in local_skus if str(s).strip()]
    if not codes:
        return {}
    get_token(force_refresh=True)
    out: dict[str, int] = {}
    for i, code in enumerate(codes, start=1):
        _, items, _ = fetch_stock_page(
            1, page_size=20, code=code, remain_only=False
        )
        total_avail = 0
        for rec in items or []:
            parsed = parse_stock_record(rec)
            if not parsed:
                continue
            if str(parsed["local_sku"]).strip().lower() == code.lower():
                total_avail += int(parsed.get("avail") or 0)
        out[code] = total_avail
        if verbose and (i % 10 == 0 or i == len(codes)):
            print(f"[蓝舸仓] 待补 SKU 实时库存 {i}/{len(codes)}")
        if inter_request_sleep > 0 and i < len(codes):
            time.sleep(inter_request_sleep)
    return out


def fetch_langex_stock_map(
    *,
    remain_only: bool = True,
    page_workers: int = DEFAULT_PAGE_WORKERS,
    verbose: bool = True,
    progress_callback=None,
) -> dict[str, dict[str, Any]]:
    """
    拉取库存并按 local_sku 建表。
    返回 {sku: {avail, lock, broken, ...}}
    """
    get_token()
    records = fetch_all_stock_sku(
        remain_only=remain_only,
        page_workers=page_workers,
        verbose=verbose,
        progress_callback=progress_callback,
    )
    stock_map: dict[str, dict[str, Any]] = {}
    for record in records:
        parsed = parse_stock_record(record)
        if not parsed:
            continue
        sku = parsed["local_sku"]
        # 同 SKU 多仓/多行时累加 avail
        if sku in stock_map:
            stock_map[sku]["avail"] += parsed["avail"]
            stock_map[sku]["lock"] += parsed["lock"]
            stock_map[sku]["broken"] += parsed["broken"]
        else:
            stock_map[sku] = parsed
    if verbose:
        print(f"[蓝舸仓] 库存 SKU 数: {len(stock_map)}")
    return stock_map


def _portal_headers(token: str) -> dict[str, str]:
    return {
        "Accept": "application/json, text/plain, */*",
        "Content-Type": "application/json",
        "Origin": CUSTOMER_BASE_URL,
        "Referer": f"{CUSTOMER_BASE_URL}/house/age",
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/151.0.0.0 Safari/537.36"
        ),
        "X-Token": token,
    }


def _portal_post(
    path: str,
    payload: dict[str, Any],
    *,
    retry_on_401: bool = True,
) -> dict[str, Any]:
    token = get_portal_token()
    url = f"{CUSTOMER_BASE_URL}{path}"
    resp = requests.post(
        url,
        headers=_portal_headers(token),
        cookies={"X-Token": token},
        json=payload,
        timeout=HTTP_TIMEOUT,
    )
    if resp.status_code == 401 and retry_on_401:
        get_portal_token(force_refresh=True)
        return _portal_post(path, payload, retry_on_401=False)
    if resp.status_code >= 400:
        raise LangexOpenAPIError(
            f"蓝舸门户 API 失败 POST {path} HTTP {resp.status_code}: {resp.text[:200]}"
        )
    data = resp.json()
    if not isinstance(data, dict):
        raise LangexOpenAPIError(f"蓝舸门户 API 返回非对象: {path}")
    return data


def fetch_portal_age_page(
    page: int,
    *,
    entity_id: str,
    page_size: int = PORTAL_AGE_PAGE_SIZE,
    code: str | None = None,
) -> tuple[int, list[dict[str, Any]], int | None]:
    """客户门户库龄分页（与网页 /house/age 相同接口）。"""
    filt: dict[str, Any] = {"entityId": entity_id}
    if code:
        filt["code"] = code
    data = _portal_post(
        "/api/age/query",
        {
            "page": str(page),
            "size": str(page_size),
            "filter": filt,
            "sorter": {},
        },
    )
    items = list(data.get("values") or [])
    try:
        total = int(data.get("total") or 0)
    except (TypeError, ValueError):
        total = None
    return page, items, total


def fetch_all_portal_age_records(
    *,
    entity_id: str | None = None,
    code: str | None = None,
    page_size: int = PORTAL_AGE_PAGE_SIZE,
    page_workers: int = DEFAULT_PAGE_WORKERS,
    verbose: bool = True,
    progress_callback=None,
) -> list[dict[str, Any]]:
    """拉取门户全部库龄批次（约 5k+ 行，按库位批次）。"""
    entity_id = entity_id or resolve_langex_entity_id(verbose=verbose)
    get_portal_token()

    def _page(page: int) -> tuple[int, list[dict[str, Any]], int | None]:
        return fetch_portal_age_page(
            page,
            entity_id=entity_id,
            page_size=page_size,
            code=code,
        )

    return _fetch_all_pages(
        _page,
        page_size=page_size,
        page_workers=page_workers,
        label="蓝舸仓-门户库龄",
        verbose=verbose,
        progress_callback=progress_callback,
    )


def fetch_langex_portal_age_by_sku(
    *,
    entity_id: str | None = None,
    page_workers: int = DEFAULT_PAGE_WORKERS,
    verbose: bool = True,
    progress_callback=None,
) -> dict[str, dict[str, Any]]:
    """
    从 customer.langex.ltd 拉库龄批次，按 SKU 合并为 age_fields（含 age_batch_lines）。
    未配置 PortalToken 时返回空 dict，不阻断库存同步。
    """
    if not load_langex_portal_token():
        if verbose:
            print(
                "[蓝舸仓] 未配置 PortalToken，跳过门户库龄；"
                "请在 密钥.txt 增加 PortalToken（customer.langex.ltd 抓包 X-Token）"
            )
        return {}

    try:
        from oversell.stock_age import age_fields_from_batch_lines, parse_langex_portal_age_batch

        records = fetch_all_portal_age_records(
            entity_id=entity_id,
            page_workers=page_workers,
            verbose=verbose,
            progress_callback=progress_callback,
        )
        batches: dict[str, list[dict[str, float | int]]] = defaultdict(list)
        for record in records:
            parsed = parse_langex_portal_age_batch(record)
            if not parsed:
                continue
            sku, days, qty = parsed
            batches[sku].append({"days": round(float(days), 2), "qty": qty})

        out: dict[str, dict[str, Any]] = {}
        for sku, lines in batches.items():
            merged = age_fields_from_batch_lines(lines, source="langex_portal")
            if merged:
                out[sku] = merged
        if verbose:
            batch_rows = sum(len(v) for v in batches.values())
            print(
                f"[蓝舸仓] 门户库龄 {batch_rows} 批次 → {len(out)} 个 SKU"
            )
        return out
    except LangexOpenAPIError as exc:
        if verbose:
            print(f"[蓝舸仓] 门户库龄拉取失败: {exc}")
        return {}
    except Exception as exc:
        if verbose:
            print(f"[蓝舸仓] 门户库龄拉取异常: {exc}")
        return {}


if __name__ == "__main__":
    login()
    houses = fetch_houses()
    print("仓库:", houses)
    stock = fetch_langex_stock_map(verbose=True)
    print("库存总数:", len(stock))
    sample = list(stock.items())[:3]
    print("库存样例:", sample)
    packs = fetch_langex_outbound_index("2026-06-01", "2026-06-07", verbose=True)
    print("出库样例:", packs[:2])
