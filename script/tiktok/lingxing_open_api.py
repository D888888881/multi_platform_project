"""领星 OMS 开放平台 API（api.xlwms.com）：三账号库存、小包出库 Tracking 匹配。"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import time
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Iterator

import requests

BASE_URL = "https://api.xlwms.com/openapi"
DEFAULT_PAGE_SIZE = 20
STOCK_PAGE_SIZE = 100
DETAIL_BATCH_SIZE = 50
HTTP_TIMEOUT = (15, 90)
HTTP_RETRIES = 2
HTTP_RETRY_BACKOFF_SEC = 1.5

_DEFAULT_SECRET_FILE = Path(__file__).resolve().parent / "file" / "领星密钥.txt"
_FILE_DIR = Path(__file__).resolve().parent / "file"


class LingxingOpenAPIError(RuntimeError):
    pass


@dataclass(frozen=True)
class LingxingAccount:
    label: str
    app_key: str
    app_secret: str


def _sort_data_json(data: dict[str, Any]) -> str:
    def sort_obj(obj: Any) -> Any:
        if isinstance(obj, dict):
            return {k: sort_obj(obj[k]) for k in sorted(obj.keys(), key=str.lower)}
        if isinstance(obj, list):
            return [sort_obj(x) for x in obj]
        return obj

    return json.dumps(sort_obj(data), separators=(",", ":"), ensure_ascii=False)


def build_authcode(app_key: str, app_secret: str, data: dict[str, Any], req_time: str) -> str:
    data_json = _sort_data_json(data)
    parts = sorted(
        [("appKey", app_key), ("data", data_json), ("reqTime", req_time)],
        key=lambda x: x[0].lower(),
    )
    plain = "".join(v for _, v in parts)
    return hmac.new(app_secret.encode(), plain.encode(), hashlib.sha256).hexdigest()


def load_lingxing_accounts(secret_file: str | Path | None = None) -> list[LingxingAccount]:
    """读取全部领星 OMS 账号（环境变量单账号 或 领星密钥.txt 多账号块）。"""
    env_key = os.environ.get("LINGXING_APP_KEY", "").strip()
    env_secret = os.environ.get("LINGXING_APP_SECRET", "").strip()
    env_label = os.environ.get("LINGXING_ACCOUNT_LABEL", "领星").strip() or "领星"
    if env_key and env_secret:
        return [LingxingAccount(env_label, env_key, env_secret)]

    path = Path(secret_file) if secret_file else _DEFAULT_SECRET_FILE
    if not path.exists():
        raise LingxingOpenAPIError(
            f"找不到领星密钥文件: {path}（或设置 LINGXING_APP_KEY / LINGXING_APP_SECRET）"
        )

    text = path.read_text(encoding="utf-8")
    accounts: list[LingxingAccount] = []
    blocks = re.split(r"\n\s*\n", text.strip())
    for block in blocks:
        block = block.strip()
        if not block:
            continue
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        label = "领星"
        key_match = secret_match = None
        for ln in lines:
            if re.match(r"appKey\s*[：:]", ln, re.I):
                key_match = re.search(r"appKey\s*[：:]\s*(\S+)", ln, re.I)
            elif re.match(r"appSecret\s*[：:]", ln, re.I):
                secret_match = re.search(r"appSecret\s*[：:]\s*(\S+)", ln, re.I)
            elif not re.match(r"app", ln, re.I):
                label = ln
        if key_match and secret_match:
            accounts.append(
                LingxingAccount(
                    label=label,
                    app_key=key_match.group(1).strip(),
                    app_secret=secret_match.group(1).strip(),
                )
            )

    if not accounts:
        key_match = re.search(r"appKey\s*[：:]\s*(\S+)", text, re.I)
        secret_match = re.search(r"appSecret\s*[：:]\s*(\S+)", text, re.I)
        if key_match and secret_match:
            accounts.append(
                LingxingAccount(
                    "领星",
                    key_match.group(1).strip(),
                    secret_match.group(1).strip(),
                )
            )
    if not accounts:
        raise LingxingOpenAPIError(f"密钥文件格式错误: {path}")
    return accounts


def _oms_transport_retryable(exc: BaseException) -> bool:
    """SSL 断连、超时、连接重置等可重试；业务 JSON 错误不在此重试。"""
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


def oms_post(
    path: str,
    data: dict[str, Any],
    *,
    app_key: str,
    app_secret: str,
) -> dict[str, Any]:
    last_transport: BaseException | None = None
    url_path = path
    for attempt in range(1, max(1, HTTP_RETRIES) + 1):
        req_time = str(int(time.time()))
        authcode = build_authcode(app_key, app_secret, data, req_time)
        body = {"appKey": app_key, "reqTime": req_time, "data": data}
        url = f"{BASE_URL}{url_path}?authcode={authcode}"
        try:
            resp = requests.post(url, json=body, timeout=HTTP_TIMEOUT)
        except Exception as exc:
            if _oms_transport_retryable(exc) and attempt < HTTP_RETRIES:
                last_transport = exc
                delay = min(12.0, HTTP_RETRY_BACKOFF_SEC * attempt)
                print(
                    f"[领星] {url_path} 传输异常 {type(exc).__name__}，"
                    f"{delay:.1f}s 后重试 ({attempt}/{HTTP_RETRIES})"
                )
                time.sleep(delay)
                continue
            raise LingxingOpenAPIError(
                f"领星 OMS 传输失败 {url_path}: {exc}"
            ) from exc

        if resp.status_code >= 400:
            # 5xx 偶发可重试；4xx 视为配置/签名问题
            if resp.status_code >= 500 and attempt < HTTP_RETRIES:
                delay = min(12.0, HTTP_RETRY_BACKOFF_SEC * attempt)
                print(
                    f"[领星] {url_path} HTTP {resp.status_code}，"
                    f"{delay:.1f}s 后重试 ({attempt}/{HTTP_RETRIES})"
                )
                time.sleep(delay)
                continue
            raise LingxingOpenAPIError(
                f"领星 OMS HTTP {resp.status_code} {url_path}: {resp.text[:240]}"
            )
        result = resp.json()
        if result.get("code") not in (200, "200"):
            raise LingxingOpenAPIError(
                f"领星 OMS 失败 {url_path}: code={result.get('code')} msg={result.get('msg')}"
            )
        return result

    raise LingxingOpenAPIError(
        f"领星 OMS 传输失败 {url_path}: {last_transport}"
    )


def _chunked(items: list[str], size: int) -> Iterator[list[str]]:
    for i in range(0, len(items), size):
        yield items[i : i + size]


# ── 库存 ─────────────────────────────────────────────────────────────


def fetch_stock_page(
    page: int,
    *,
    page_size: int = STOCK_PAGE_SIZE,
    stock_type: int = 0,
    app_key: str,
    app_secret: str,
) -> tuple[list[dict[str, Any]], int]:
    result = oms_post(
        "/v1/integratedInventory/pageOpen",
        {"page": page, "pageSize": page_size, "stockType": stock_type},
        app_key=app_key,
        app_secret=app_secret,
    )
    data = result.get("data") or {}
    records = list(data.get("records") or [])
    total = int(data.get("total") or 0)
    return records, total


def fetch_all_stock_records(
    account: LingxingAccount,
    *,
    page_size: int = STOCK_PAGE_SIZE,
    verbose: bool = True,
) -> list[dict[str, Any]]:
    records, total = fetch_stock_page(
        1,
        page_size=page_size,
        app_key=account.app_key,
        app_secret=account.app_secret,
    )
    all_records = list(records)
    total_pages = max(1, (total + page_size - 1) // page_size if total else 1)
    if verbose:
        print(
            f"[领星-{account.label}] 库存第1页 {len(records)} 条，"
            f"共 {total} / {total_pages} 页"
        )
    for page in range(2, total_pages + 1):
        page_records, _ = fetch_stock_page(
            page,
            page_size=page_size,
            app_key=account.app_key,
            app_secret=account.app_secret,
        )
        all_records.extend(page_records)
        if verbose:
            print(f"[领星-{account.label}] 库存第 {page} 页 +{len(page_records)} 累计 {len(all_records)}")
    return all_records


def _default_stock_age_statistic_date() -> str:
    """领星库龄按库存统计日落库，默认查昨日（北京时间 16:00 后更新）。"""
    return (date.today() - timedelta(days=1)).isoformat()


def fetch_stock_age_page(
    page: int,
    *,
    page_size: int = STOCK_PAGE_SIZE,
    stock_item_type: int = 0,
    stock_type: int = 0,
    statistic_date: str | None = None,
    app_key: str,
    app_secret: str,
) -> tuple[list[dict[str, Any]], int]:
    """分页查询产品/箱/退货库龄。stockItemType: 0 产品库存 1 箱 2 退货。"""
    stat = statistic_date or _default_stock_age_statistic_date()
    result = oms_post(
        "/v1/integratedInventory/pageStockAge",
        {
            "page": page,
            "pageSize": page_size,
            "stockItemType": int(stock_item_type),
            "stockType": int(stock_type),
            "timeType": "statisticDate",
            "startTime": stat,
            "endTime": stat,
        },
        app_key=app_key,
        app_secret=app_secret,
    )
    data = result.get("data") or {}
    records = list(data.get("records") or [])
    total = int(data.get("total") or 0)
    return records, total


def fetch_all_stock_age_records(
    account: LingxingAccount,
    *,
    page_size: int = STOCK_PAGE_SIZE,
    stock_item_type: int = 0,
    statistic_date: str | None = None,
    verbose: bool = True,
) -> list[dict[str, Any]]:
    """拉取某账号库龄；统计日无数据时回退最近 7 天。"""
    from datetime import timedelta as _td

    dates_to_try: list[str] = []
    if statistic_date:
        dates_to_try.append(statistic_date)
    else:
        for days_back in range(1, 8):
            dates_to_try.append((date.today() - _td(days=days_back)).isoformat())

    for stat in dates_to_try:
        records, total = fetch_stock_age_page(
            1,
            page_size=page_size,
            stock_item_type=stock_item_type,
            statistic_date=stat,
            app_key=account.app_key,
            app_secret=account.app_secret,
        )
        all_records = list(records)
        total_pages = max(1, (total + page_size - 1) // page_size if total else 1)
        for page in range(2, total_pages + 1):
            page_records, _ = fetch_stock_age_page(
                page,
                page_size=page_size,
                stock_item_type=stock_item_type,
                statistic_date=stat,
                app_key=account.app_key,
                app_secret=account.app_secret,
            )
            all_records.extend(page_records)
        if all_records:
            if verbose:
                print(
                    f"[领星-{account.label}] 库龄 statisticDate={stat} "
                    f"{len(all_records)} 条"
                )
            return all_records
    if verbose:
        print(f"[领星-{account.label}] 库龄近 7 日无数据")
    return []


def parse_stock_age_record(record: dict[str, Any]) -> dict[str, Any] | None:
    """领星 pageStockAge 行 → 单批次库龄。"""
    try:
        from oversell.stock_age import age_fields_from_batch_lines, parse_lingxing_stock_age_batch

        parsed = parse_lingxing_stock_age_batch(record)
        if not parsed:
            return None
        _sku, days, qty = parsed
        return age_fields_from_batch_lines([{"days": days, "qty": qty}], source="lingxing")
    except Exception:
        return None


def fetch_lingxing_stock_age_by_slot(
    accounts: list[LingxingAccount] | None = None,
    *,
    statistic_date: str | None = None,
    verbose: bool = True,
) -> dict[str, dict[str, dict[str, Any]]]:
    """
    按领星账号拉库龄，返回 {slot_key: {local_sku: age_fields}}。
    与 fetch_lingxing_stock_by_slot 账号维度一致。
    """
    from oversell.warehouse_slots import lingxing_label_to_slot_key

    from collections import defaultdict

    accounts = accounts or load_lingxing_accounts()
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for account in accounts:
        slot_key = lingxing_label_to_slot_key(account.label)
        if not slot_key:
            continue
        slot_batches: dict[str, list[dict[str, Any]]] = defaultdict(list)
        records = fetch_all_stock_age_records(
            account,
            statistic_date=statistic_date,
            verbose=verbose,
        )
        for record in records:
            parsed = parse_stock_age_record(record)
            if not parsed:
                continue
            sku = str(record.get("sku") or "").strip()
            for line in parsed.get("age_batch_lines") or []:
                slot_batches[sku].append(line)
        slot_map: dict[str, dict[str, Any]] = {}
        try:
            from oversell.stock_age import age_fields_from_batch_lines

            for sku, lines in slot_batches.items():
                merged = age_fields_from_batch_lines(lines, source="lingxing")
                if merged:
                    slot_map[sku] = merged
        except Exception:
            slot_map = {}
        out[slot_key] = slot_map
    return out


def parse_stock_record(record: dict[str, Any], *, warehouse: str) -> dict[str, Any] | None:
    sku = str(record.get("sku") or "").strip()
    if not sku:
        return None
    detail = record.get("productStockDtl") or {}
    try:
        avail = int(detail.get("availableAmount") or 0)
    except (TypeError, ValueError):
        avail = 0
    try:
        lock_qty = int(detail.get("lockAmount") or 0)
    except (TypeError, ValueError):
        lock_qty = 0
    try:
        transport = int(detail.get("transportAmount") or 0)
    except (TypeError, ValueError):
        transport = 0
    wh = str(record.get("whCode") or warehouse or "").strip()
    out = {
        "local_sku": sku,
        "avail": avail,
        "lock": lock_qty,
        "broken": 0,
        "transport": transport,
        "warehouse": wh or warehouse,
        "source": "lingxing",
        "item_name": str(record.get("productName") or "").strip(),
    }
    try:
        from oversell.stock_age import extract_stock_age

        age = extract_stock_age(record, avail=avail, detail=detail if isinstance(detail, dict) else None)
        if age:
            out.update(age)
    except Exception:
        pass
    return out


def _merge_stock_entries(existing: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    """同 SKU 多账号/多行：avail / lock 累加，warehouse 记录来源。"""
    whs = list(existing.get("warehouses") or [])
    wh = str(incoming.get("warehouse") or "").strip()
    if wh and wh not in whs:
        whs.append(wh)
    return {
        **existing,
        "local_sku": existing.get("local_sku") or incoming.get("local_sku"),
        "avail": int(existing.get("avail") or 0) + int(incoming.get("avail") or 0),
        "lock": int(existing.get("lock") or 0) + int(incoming.get("lock") or 0),
        "broken": int(existing.get("broken") or 0) + int(incoming.get("broken") or 0),
        "transport": int(existing.get("transport") or 0) + int(incoming.get("transport") or 0),
        "warehouse": "+".join(whs) if whs else incoming.get("warehouse"),
        "warehouses": whs,
        "source": "lingxing",
    }


def fetch_lingxing_stock_map(
    accounts: list[LingxingAccount] | None = None,
    *,
    verbose: bool = True,
) -> dict[str, dict[str, Any]]:
    """
    拉取三账号库存合并为 {local_sku: {...}}。
    同一 SKU 出现在多个领星账号时 avail/lock 累加。
    """
    accounts = accounts or load_lingxing_accounts()
    stock_map: dict[str, dict[str, Any]] = {}
    merged_count = 0
    for account in accounts:
        records = fetch_all_stock_records(account, verbose=verbose)
        for record in records:
            parsed = parse_stock_record(record, warehouse=account.label)
            if not parsed:
                continue
            sku = parsed["local_sku"]
            if sku in stock_map:
                stock_map[sku] = _merge_stock_entries(stock_map[sku], parsed)
                merged_count += 1
            else:
                parsed["warehouses"] = [account.label]
                stock_map[sku] = parsed
    if verbose:
        print(
            f"[领星] 库存 SKU 数: {len(stock_map)}（{len(accounts)} 个账号"
            f"{f'，合并 {merged_count} 次' if merged_count else ''}）"
        )
    return stock_map


def fetch_lingxing_stock_by_slot(
    accounts: list[LingxingAccount] | None = None,
    *,
    verbose: bool = True,
) -> dict[str, dict[str, dict[str, Any]]]:
    """
    按领星账号（货盘）拉库存，不跨账号合并。
    返回 {slot_key: {local_sku: parsed_info}}，slot_key 见 oversell.warehouse_slots。
    """
    from oversell.warehouse_slots import lingxing_label_to_slot_key

    accounts = accounts or load_lingxing_accounts()
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for account in accounts:
        slot_key = lingxing_label_to_slot_key(account.label)
        if not slot_key:
            if verbose:
                print(f"[领星] 跳过未映射货盘账号: {account.label}")
            continue
        records = fetch_all_stock_records(account, verbose=verbose)
        slot_map: dict[str, dict[str, Any]] = {}
        for record in records:
            parsed = parse_stock_record(record, warehouse=account.label)
            if not parsed:
                continue
            sku = parsed["local_sku"]
            if sku in slot_map:
                slot_map[sku] = _merge_stock_entries(slot_map[sku], parsed)
            else:
                parsed["warehouses"] = [account.label]
                slot_map[sku] = parsed
        out[slot_key] = slot_map
        if verbose:
            print(f"[领星-{account.label}] 货盘 {slot_key}: {len(slot_map)} SKU")
    return out


# ── 出库 pageList + batch detail ─────────────────────────────────────


def fetch_outbound_page_list(
    start_time: str,
    end_time: str,
    *,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
    app_key: str,
    app_secret: str,
) -> dict[str, Any]:
    return oms_post(
        "/v1/outboundOrder/pageList",
        {
            "page": page,
            "pageSize": page_size,
            "timeType": "orderCreateTime",
            "startTime": start_time,
            "endTime": end_time,
        },
        app_key=app_key,
        app_secret=app_secret,
    )


def fetch_all_outbound_page_list(
    start_time: str,
    end_time: str,
    account: LingxingAccount,
    *,
    page_size: int = DEFAULT_PAGE_SIZE,
    verbose: bool = True,
) -> list[dict[str, Any]]:
    first = fetch_outbound_page_list(
        start_time,
        end_time,
        page=1,
        page_size=page_size,
        app_key=account.app_key,
        app_secret=account.app_secret,
    )
    data = first.get("data") or {}
    records: list[dict[str, Any]] = list(data.get("records") or [])
    total = int(data.get("total") or 0)
    total_pages = max(1, (total + page_size - 1) // page_size if total else 1)
    if verbose:
        print(
            f"[领星-{account.label}] 出库 pageList {start_time[:10]}~{end_time[:10]} "
            f"第1页 {len(records)} 条，共 {total} / {total_pages} 页"
        )
    for page in range(2, total_pages + 1):
        result = fetch_outbound_page_list(
            start_time,
            end_time,
            page=page,
            page_size=page_size,
            app_key=account.app_key,
            app_secret=account.app_secret,
        )
        page_records = (result.get("data") or {}).get("records") or []
        records.extend(page_records)
        if verbose:
            print(
                f"[领星-{account.label}] 出库第 {page}/{total_pages} 页 "
                f"+{len(page_records)} 累计 {len(records)}"
            )
    return records


def fetch_outbound_details_batch(
    outbound_order_nos: list[str],
    account: LingxingAccount,
) -> list[dict[str, Any]]:
    if not outbound_order_nos:
        return []
    result = oms_post(
        "/v1/outboundOrder/detail",
        {"outboundOrderNoList": outbound_order_nos},
        app_key=account.app_key,
        app_secret=account.app_secret,
    )
    return list(result.get("data") or [])


def _tracking_candidates(record: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for raw in (
        record.get("logisticsTrackNo"),
        record.get("trackNo"),
        *(record.get("logisticsTrackNos") or []),
    ):
        tid = str(raw or "").strip()
        if tid and tid not in out:
            out.append(tid)
    for pkg in record.get("expressList") or []:
        tid = str((pkg or {}).get("trackNo") or "").strip()
        if tid and tid not in out:
            out.append(tid)
    return out


def parse_lingxing_outbound_detail(
    record: dict[str, Any],
    *,
    warehouse: str,
) -> list[dict[str, Any]]:
    """详情单条 → 可能多个 tracking 键指向同一 local_sku。"""
    product_list = record.get("productList") or []
    if not product_list:
        return []
    local_sku = str((product_list[0] or {}).get("sku") or "").strip()
    if not local_sku:
        return []
    trackings = _tracking_candidates(record)
    if not trackings:
        return []
    # 仓库一律取「领星账号 label」（刘林/刘林二号仓/孙总/美妆2号仓）；
    # whCode 仅作参考（刘林与刘林二号仓共用 GFXD01，不能用来区分账号）
    wh = str(warehouse or "").strip() or str(record.get("whCode") or "").strip()
    wh_code = str(record.get("whCode") or "").strip()
    outbound_no = record.get("outboundOrderNo") or record.get("orderNo")
    try:
        from lingxing_pack_state import parse_lingxing_pack_state

        pack_state = parse_lingxing_pack_state(record)
    except ImportError:
        pack_state = str(record.get("statusName") or record.get("status") or "").strip()
    base = {
        "local_sku": local_sku,
        "warehouse": wh,
        "wh_code": wh_code,
        "source": "lingxing",
        "outbound_order_no": outbound_no,
        "platform_order_no": record.get("platformOrderNo"),
        "status": record.get("status"),
        "pack_state": pack_state,
        "state": pack_state,
    }
    return [{**base, "tracking_id": tid} for tid in trackings]


def fetch_lingxing_outbound_index(
    start_time: str,
    end_time: str,
    *,
    accounts: list[LingxingAccount] | None = None,
    page_size: int = DEFAULT_PAGE_SIZE,
    detail_batch_size: int = DETAIL_BATCH_SIZE,
    persist_tracking_maps: bool = True,
    verbose: bool = True,
) -> list[dict[str, Any]]:
    """
    三账号：pageList 翻页 + detail 批量补 SKU，返回 tracking 索引条目。
    """
    accounts = accounts or load_lingxing_accounts()
    entries: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    for account in accounts:
        page_rows = fetch_all_outbound_page_list(
            start_time,
            end_time,
            account,
            page_size=page_size,
            verbose=verbose,
        )
        page_by_no = {
            str(r.get("outboundOrderNo") or "").strip(): r
            for r in page_rows
            if str(r.get("outboundOrderNo") or "").strip()
        }
        order_nos = list(page_by_no.keys())
        if verbose and order_nos:
            batches = (len(order_nos) + detail_batch_size - 1) // detail_batch_size
            print(
                f"[领星-{account.label}] batch detail: {len(order_nos)} 单 / "
                f"{batches} 批（每批≤{detail_batch_size}）"
            )
        details: list[dict[str, Any]] = []
        for chunk in _chunked(order_nos, detail_batch_size):
            details.extend(fetch_outbound_details_batch(chunk, account))

        for record in details:
            no = str(record.get("outboundOrderNo") or record.get("orderNo") or "").strip()
            prev = page_by_no.get(no) or {}
            for key in ("status", "statusName", "substate", "substateName"):
                if record.get(key) in (None, "") and prev.get(key) not in (None, ""):
                    record[key] = prev[key]
            for entry in parse_lingxing_outbound_detail(record, warehouse=account.label):
                key = str(entry.get("tracking_id") or "").strip().upper()
                if not key or key in seen_keys:
                    continue
                seen_keys.add(key)
                entries.append(entry)

    if verbose:
        print(f"[领星] 出库索引有效条目 {len(entries)}（{len(accounts)} 账号）")

    if persist_tracking_maps and entries:
        try:
            from oversell.db import bulk_upsert_tracking_maps, init_db

            init_db()
            bulk_upsert_tracking_maps(
                [
                    {
                        "tracking_id": e["tracking_id"],
                        "local_sku": e["local_sku"],
                        "source": "lingxing",
                        "warehouse": e.get("warehouse") or "",
                        "pack_state": str(
                            e.get("pack_state") or e.get("state") or ""
                        ).strip(),
                    }
                    for e in entries
                ]
            )
            if verbose:
                print(f"[领星] 已写入 MapTracking {len(entries)} 条")
        except Exception as exc:
            if verbose:
                print(f"[领星] MapTracking 写入跳过: {exc}")

    return entries


def save_outbound_page_list_today(
    *,
    day: date | None = None,
    account_label: str | None = None,
    output_path: str | Path | None = None,
    page_size: int = DEFAULT_PAGE_SIZE,
    verbose: bool = True,
) -> Path:
    """调试：保存某日 pageList（不含 detail SKU）。"""
    day = day or date.today()
    start_time = f"{day.isoformat()} 00:00:00"
    end_time = f"{day.isoformat()} 23:59:59"
    accounts = load_lingxing_accounts()
    if account_label:
        accounts = [a for a in accounts if a.label == account_label] or accounts[:1]
    all_records: list[dict[str, Any]] = []
    for account in accounts:
        rows = fetch_all_outbound_page_list(
            start_time,
            end_time,
            account,
            page_size=page_size,
            verbose=verbose,
        )
        for row in rows:
            all_records.append({**row, "_account": account.label})
    out = Path(output_path) if output_path else _FILE_DIR / f"领星_pageList_{day.isoformat()}.json"
    payload = {
        "date": day.isoformat(),
        "startTime": start_time,
        "endTime": end_time,
        "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "total": len(all_records),
        "records": all_records,
    }
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    if verbose:
        print(f"[领星] pageList 已保存 {len(all_records)} 条 -> {out}")
    return out


if __name__ == "__main__":
    import sys

    if len(sys.argv) > 1 and sys.argv[1] == "stock":
        mp = fetch_lingxing_stock_map(verbose=True)
        sample = list(mp.items())[:5]
        print("库存样例:", sample)
    elif len(sys.argv) > 1 and sys.argv[1] == "outbound":
        start = f"{date.today().isoformat()} 00:00:00"
        end = f"{date.today().isoformat()} 23:59:59"
        rows = fetch_lingxing_outbound_index(start, end, verbose=True)
        print("出库样例:", rows[:3])
    else:
        save_outbound_page_list_today()
