"""蓝舸开放平台 API（open.langex.ltd）：登录、库存、一件代发出库。"""

from __future__ import annotations

import math
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import requests

from fetch_config import DEFAULT_PAGE_WORKERS

BASE_URL = "https://open.langex.ltd"
WAREHOUSE_LABEL = "蓝舸仓"
DEFAULT_PAGE_SIZE = 100
# commitDates 向后扩几天：TK 订单日(MX) 与蓝舸提交日(北京) 常差 1～2 天
COMMIT_DATE_OVERLAP_DAYS = 2
# (connect, read) 秒；出库并发页多时读超时易触发，读侧放宽并带重试
HTTP_TIMEOUT = (15, 90)
HTTP_RETRIES = 3

# 默认读取 tiktok/order/file/密钥.txt
_DEFAULT_SECRET_FILE = Path(__file__).resolve().parent / "file" / "密钥.txt"

_token_lock = threading.Lock()
_cached_token: str | None = None
_cached_key: str | None = None
_cached_secret: str | None = None


class LangexOpenAPIError(RuntimeError):
    pass


def load_langex_credentials(secret_file: str | Path | None = None) -> tuple[str, str]:
    """从密钥文件读取 OpenKey / OpenSecret。"""
    path = Path(secret_file) if secret_file else _DEFAULT_SECRET_FILE
    if not path.exists():
        raise LangexOpenAPIError(f"找不到蓝舸密钥文件: {path}")

    text = path.read_text(encoding="utf-8")
    key_match = re.search(r"OpenKey\s*[：:]\s*(\S+)", text, re.IGNORECASE)
    secret_match = re.search(r"OpenSecret\s*[：:]\s*(\S+)", text, re.IGNORECASE)
    if not key_match or not secret_match:
        raise LangexOpenAPIError(
            f"密钥文件格式错误，需包含 OpenKey / OpenSecret: {path}"
        )
    return key_match.group(1).strip(), secret_match.group(1).strip()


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
    return login(_cached_key, _cached_secret)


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

        if resp.status_code == 401 and retry_on_401:
            get_token(force_refresh=True)
            return _request_json(
                method, path, payload=payload, retry_on_401=False, retries=retries
            )

        if resp.status_code >= 400:
            raise LangexOpenAPIError(
                f"蓝舸 API 失败 {method} {path} HTTP {resp.status_code}: {resp.text[:200]}"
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

    if total is None or total <= 0:
        if verbose:
            print(f"[{label}] 接口未返回 total，退化为顺序翻页（非并发）...")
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


def fetch_all_pack_pages(
    start_date: str,
    end_date: str,
    *,
    page_size: int = DEFAULT_PAGE_SIZE,
    page_workers: int = DEFAULT_PAGE_WORKERS,
    state: str | None = None,
    verbose: bool = True,
) -> list[dict[str, Any]]:
    """按发货日期区间并发拉取一件代发出库单。"""

    def _page(page: int) -> tuple[int, list[dict[str, Any]], int | None]:
        return fetch_pack_page(
            page,
            page_size=page_size,
            send_dates=[start_date, end_date],
            state=state,
        )

    return _fetch_all_pages(
        _page,
        page_size=page_size,
        page_workers=page_workers,
        label="蓝舸仓-出库(OpenAPI-sendDates)",
        verbose=verbose,
    )


def fetch_all_pack_pages_by_commit(
    start_date: str,
    end_date: str,
    *,
    page_size: int = DEFAULT_PAGE_SIZE,
    page_workers: int = DEFAULT_PAGE_WORKERS,
    state: str | None = None,
    verbose: bool = True,
) -> list[dict[str, Any]]:
    """按提交日期区间拉取出库单（待处理/出库中在发货日前只有 commitDates 能查到）。"""

    def _page(page: int) -> tuple[int, list[dict[str, Any]], int | None]:
        return fetch_pack_page(
            page,
            page_size=page_size,
            extra_filter={"commitDates": [start_date, end_date]},
            state=state,
        )

    return _fetch_all_pages(
        _page,
        page_size=page_size,
        page_workers=page_workers,
        label="蓝舸仓-出库(OpenAPI-commitDates)",
        verbose=verbose,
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


def parse_pack_record(record: dict[str, Any]) -> dict[str, Any] | None:
    """出库单 → tracking / 平台单号 索引条目。"""
    entries = record.get("entries") or []
    if not entries:
        return None
    entry = entries[0]
    local_sku = entry.get("code") or (entry.get("item") or {}).get("code")
    if not local_sku:
        return None
    track_no = str(record.get("trackNo") or "").strip()
    waybill_no = str(record.get("waybillNo") or "").strip()
    order_no = str(record.get("orderNo") or "").strip()
    if not track_no and not waybill_no and not order_no:
        return None
    # 毛利/防超卖 tracking 匹配优先运单号（TK 常见 JMX），否则物流单号
    primary_tracking = waybill_no or track_no
    pack_state = str(record.get("state") or "").strip()
    return {
        "tracking_id": primary_tracking,
        "track_no": track_no,
        "waybill_no": waybill_no,
        "order_no": order_no,
        "local_sku": str(local_sku).strip(),
        "warehouse": WAREHOUSE_LABEL,
        "source": "langex",
        "pack_id": record.get("id"),
        "state": pack_state,
        "pack_state": pack_state,
        "qty": entry.get("amount"),
    }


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
    return {
        "local_sku": str(code).strip(),
        "avail": avail,
        "lock": lock,
        "broken": broken,
        "warehouse": WAREHOUSE_LABEL,
        "item_name": item.get("name") or "",
        "stock_id": record.get("id"),
        "source": "langex_open",
    }


def _extend_end_date(end_date: str, extra_days: int) -> str:
    raw = (end_date or "").strip()[:10]
    if not raw or extra_days <= 0:
        return end_date
    try:
        return (date.fromisoformat(raw) + timedelta(days=int(extra_days))).isoformat()
    except ValueError:
        return end_date


def fetch_langex_outbound_index(
    start_date: str,
    end_date: str,
    *,
    page_workers: int = DEFAULT_PAGE_WORKERS,
    commit_overlap_days: int = COMMIT_DATE_OVERLAP_DAYS,
    verbose: bool = True,
) -> list[dict[str, Any]]:
    """供 outbound_tracking / 毛利 使用的蓝舸出库索引（sendDates + commitDates 合并）。"""
    get_token()
    send_records = fetch_all_pack_pages(
        start_date,
        end_date,
        page_workers=page_workers,
        verbose=verbose,
    )
    commit_end = _extend_end_date(end_date, commit_overlap_days)
    if verbose and commit_end != end_date:
        print(
            f"[蓝舸仓] commitDates 区间 {start_date}~{commit_end} "
            f"(订单止日 {end_date} +{commit_overlap_days} 天，覆盖待处理/出库中滞后提交)"
        )
    commit_records = fetch_all_pack_pages_by_commit(
        start_date,
        commit_end,
        page_workers=page_workers,
        verbose=verbose,
    )
    records = _merge_pack_records_by_id(send_records, commit_records)
    entries: list[dict[str, Any]] = []
    for record in records:
        parsed = parse_pack_record(record)
        if parsed:
            entries.append(parsed)
    if verbose:
        print(
            f"[蓝舸仓] 解析完成 send={len(send_records)} commit={len(commit_records)} "
            f"合并={len(records)} 有效条目 {len(entries)}"
        )
    return entries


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
