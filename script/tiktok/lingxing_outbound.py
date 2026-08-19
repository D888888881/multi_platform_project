"""领星 OMS 小包出库单分页拉取（刘林 / 孙总 / 2号仓）。"""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

import requests

from fetch_config import DEFAULT_PAGE_WORKERS
from xlwms_track_sign import generate_track_key

OUTBOUND_PAGE_URL = "https://oms.xlwms.com/gateway/woms/outboundOrder/small/page"

# 孙总
AUTHORIZATION_SUNZONG = (
    "Bearer eyJ0eXAiOiJKV1QiLCJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIlN0IlMjJidXNpbmVzc1R5cGUlMjIlM0ElMjJvbXMlMjIlMkMlMjJsb2dpbkFjY291bnQlMjIlM0ElMjJBRlMxMjklMjIlMkMlMjJ1c2VyTmFtZUNuJTIyJTNBJTIyJTIyJTJDJTIydXNlck5hbWVFbiUyMiUzQSUyMiUyMiUyQyUyMmN1c3RvbWVyQ29kZSUyMiUzQSUyMjI4MjYyMDAlMjIlMkMlMjJ0ZW5hbnRDb2RlJTIyJTNBbnVsbCUyQyUyMnRlcm1pbmFsVHlwZSUyMiUzQW51bGwlN0QiLCJpc3MiOiJ4aW5nbGlhbi5zZWN1cml0eSIsImJ1c2luZXNzVHlwZSI6Im9tcyIsImV4cCI6MTc4MzY1NzgwNCwiaWF0IjoxNzgzNTcxNDA0LCJqdGkiOiJjNzE4OTk5MC00N2RjLTRkYzktYjczNC1jMGUzNTMyNmI0ODgifQ.LLF8gmyIkw4hfsCzihAxdPCnx_U3SaVxE3gBTHIcKAc"
)

# 刘林
AUTHORIZATION_LIULIN = (
    "Bearer eyJ0eXAiOiJKV1QiLCJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIlN0IlMjJidXNpbmVzc1R5cGUlMjIlM0ElMjJvbXMlMjIlMkMlMjJsb2dpbkFjY291bnQlMjIlM0ElMjJBbGZvbnNvJTIyJTJDJTIydXNlck5hbWVDbiUyMiUzQSUyMiUyMiUyQyUyMnVzZXJOYW1lRW4lMjIlM0ElMjIlMjIlMkMlMjJjdXN0b21lckNvZGUlMjIlM0ElMjIyODczMTMzJTIyJTJDJTIydGVuYW50Q29kZSUyMiUzQW51bGwlMkMlMjJ0ZXJtaW5hbFR5cGUlMjIlM0FudWxsJTdEIiwiaXNzIjoieGluZ2xpYW4uc2VjdXJpdHkiLCJidXNpbmVzc1R5cGUiOiJvbXMiLCJleHAiOjE3ODM3MzI3NzgsImlhdCI6MTc4MzY0NjM3OCwianRpIjoiNDljNjc5NDktN2JlYi00NGUyLWFiM2MtNjk2NDgxYmI5ODMxIn0.2SniTdJoa7KBxEtUKkgxxJeRzcRUdgyyxAJbyBHXDrk"
)

# 2号仓
AUTHORIZATION_WH2 = (
    "Bearer eyJ0eXAiOiJKV1QiLCJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIlN0IlMjJidXNpbmVzc1R5cGUlMjIlM0ElMjJvbXMlMjIlMkMlMjJsb2dpbkFjY291bnQlMjIlM0ElMjIxMzQzMDY2NjM2MiUyMiUyQyUyMnVzZXJOYW1lQ24lMjIlM0ElMjIlMjIlMkMlMjJ1c2VyTmFtZUVuJTIyJTNBJTIyJTIyJTJDJTIyY3VzdG9tZXJDb2RlJTIyJTNBJTIyNzM2ODA3OSUyMiUyQyUyMnRlbmFudENvZGUlMjIlM0FudWxsJTJDJTIydGVybWluYWxUeXBlJTIyJTNBbnVsbCU3RCIsImlzcyI6InhpbmdsaWFuLnNlY3VyaXR5IiwiYnVzaW5lc3NUeXBlIjoib21zIiwiZXhwIjoxNzgzNzQzNjU0LCJpYXQiOjE3ODM2NTcyNTQsImp0aSI6IjE2ZDA5ZjE4LTM4MzUtNDU1ZC1hMDM3LWU2YmFhMTZiMDNiOCJ9.OHgFAUshJ0mNsHGhJFXQQtRFmmwW2Ewb7ypcB1LYDwg"
)

# 兼容旧变量名
AUTHORIZATION = AUTHORIZATION_WH2
AUTHORIZATION1 = AUTHORIZATION_SUNZONG
AUTHORIZATION2 = AUTHORIZATION_LIULIN

LINGXING_ACCOUNTS: list[tuple[str, str]] = [
    ("刘林", AUTHORIZATION_LIULIN),
    ("孙总", AUTHORIZATION_SUNZONG),
    ("美妆2号仓", AUTHORIZATION_WH2),
]

COOKIES = {
    "sensorsdata2015jssdkcross": "%7B%22distinct_id%22%3A%2219f3f8e527d323-0773213865b29a8-4c657b58-3686400-19f3f8e527e1e16%22%2C%22first_id%22%3A%22%22%2C%22props%22%3A%7B%22%24latest_traffic_source_type%22%3A%22%E5%BC%95%E8%8D%90%E6%B5%81%E9%87%8F%22%2C%22%24latest_search_keyword%22%3A%22%E6%9C%AA%E5%8F%96%E5%88%B0%E5%80%BC%22%2C%22%24latest_referrer%22%3A%22https%3A%2F%2Fucn9ksxqg8lj.feishu.cn%2F%22%7D%2C%22identities%22%3A%22eyIkaWRlbnRpdHlfY29va2llX2lkIjoiMTlmM2Y4ZTUyN2QzMjMtMDc3MzIxMzg2NWIyOWE4LTRjNjU3YjU4LTM2ODY0MDAtMTlmM2Y4ZTUyN2UxZTE2In0%3D%22%2C%22history_login_id%22%3A%7B%22name%22%3A%22%22%2C%22value%22%3A%22%22%7D%7D",
    "_gid": "GA1.2.1132496420.1783477720",
    "_hjSessionUser_3119560": "eyJpZCI6ImIwY2E1YWJhLTVmMDItNTA2NC04NjlkLTU1YzRiNTJiMGZiMSIsImNyZWF0ZWQiOjE3ODM0Nzc3NDE5NzgsImV4aXN0aW5nIjp0cnVlfQ==",
    "_ga_NRLS16EKKE": "GS2.1.s1783564547$o4$g1$t1783567402$j60$l0$h0",
    "_ga": "GA1.1.1147590958.1783477720",
    "version": "prod",
    "TDC_itoken": "922684940%3A1783567448",
    "_hjSession_3119560": "eyJpZCI6IjA2YjBjNzEzLTNhNjgtNDdjMC05MTRiLWJkMmVmNjFiZDM4YSIsImMiOjE3ODM1ODk4MzIwMzksInMiOjAsInIiOjAsInNiIjowLCJzciI6MCwic2UiOjAsImZzIjowLCJzcCI6MH0=",
    "_ga_2HTV43T3DN": "GS2.1.s1783589832$o7$g0$t1783589832$j60$l0$h0",
    "prod": "always",
}


def build_outbound_payload(
    current: int = 1,
    size: int = 20,
    start_time: str = "2026-06-01 00:00:00",
    end_time: str = "2026-06-07 23:59:59",
) -> dict[str, Any]:
    return {
        "appendixFlag": "",
        "current": current,
        "endTime": end_time,
        "logisticsChannel": "",
        "orderNoType": "outboundOrderNo",
        "orderSourceList": [],
        "orderType": 1,
        "salesPlatform": "",
        "size": size,
        "startTime": start_time,
        "storeName": "",
        "timeType": "orderCreateTime",
        "transitStatusList": [],
        "varietyType": "",
    }


def serialize_body(payload: dict[str, Any]) -> str:
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False)


def _request_headers(authorization: str, track_key: str) -> dict[str, str]:
    return {
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8,en-GB;q=0.7,en-US;q=0.6",
        "Authorization": authorization,
        "Connection": "keep-alive",
        "Content-Type": "application/json;charset=UTF-8",
        "Origin": "https://oms.xlwms.com",
        "Referer": "https://oms.xlwms.com/warehouse/packet",
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
        "Track-Key": track_key,
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/150.0.0.0 Safari/537.36 Edg/150.0.0.0"
        ),
        "lang": "zh",
    }


def fetch_outbound_page(
    current: int = 1,
    size: int = 20,
    start_time: str = "2026-06-01 00:00:00",
    end_time: str = "2026-06-07 23:59:59",
    authorization: str = AUTHORIZATION_WH2,
    cookies: dict[str, str] | None = None,
) -> dict[str, Any]:
    payload = build_outbound_payload(current, size, start_time, end_time)
    body = serialize_body(payload)
    track_key = generate_track_key(body)
    response = requests.post(
        OUTBOUND_PAGE_URL,
        headers=_request_headers(authorization, track_key),
        cookies=cookies or COOKIES,
        data=body.encode("utf-8"),
        timeout=(10, 40),
    )
    response.raise_for_status()
    result = response.json()
    if result.get("code") not in (0, 200, "0", "200", None):
        raise RuntimeError(
            f"领星出库接口失败: code={result.get('code')}, "
            f"msg={result.get('msg') or result.get('message')}"
        )
    return result


def parse_lingxing_record(record: dict[str, Any], warehouse: str) -> dict[str, Any] | None:
    tracking_id = record.get("trackNo")
    product_list = record.get("productList") or []
    if not tracking_id or not product_list:
        return None
    local_sku = product_list[0].get("sku")
    if not local_sku:
        return None
    return {
        "tracking_id": str(tracking_id).strip(),
        "local_sku": str(local_sku).strip(),
        "warehouse": warehouse,
        "source": "lingxing",
        "outbound_order_no": record.get("outboundOrderNo") or record.get("orderNo"),
    }


def fetch_all_outbound_pages(
    size: int = 200,
    start_time: str = "2026-06-01 00:00:00",
    end_time: str = "2026-06-07 23:59:59",
    page_sleep: float = 0.0,
    page_workers: int = DEFAULT_PAGE_WORKERS,
    authorization: str = AUTHORIZATION_WH2,
    warehouse_label: str = "美妆2号仓",
    cookies: dict[str, str] | None = None,
    verbose: bool = True,
) -> list[dict[str, Any]]:
    def _fetch_page(current: int) -> tuple[int, list[dict[str, Any]], int | None, int | None]:
        result = fetch_outbound_page(
            current=current,
            size=size,
            start_time=start_time,
            end_time=end_time,
            authorization=authorization,
            cookies=cookies,
        )
        data = result.get("data") or {}
        records = data.get("records") or []
        total = data.get("total") or data.get("totalCount") or 0
        pages = data.get("pages") or ((total + size - 1) // size if total else 1)
        return current, records, total, pages

    first_current, first_records, total, pages = _fetch_page(1)
    all_records: list[dict[str, Any]] = list(first_records)
    if verbose:
        print(
            f"[领星-{warehouse_label}] 第 1 页: {len(first_records)} 条"
            + (f"，累计 {len(all_records)}/{total}" if total else f"，累计 {len(all_records)}")
        )

    if not first_records:
        if verbose:
            print(f"[领星-{warehouse_label}] 全量拉取完成，共 0 条")
        return all_records

    total_pages = max(1, int(pages or 1))
    if total_pages <= 1:
        if verbose:
            print(f"[领星-{warehouse_label}] 全量拉取完成，共 {len(all_records)} 条")
        return all_records

    remaining = list(range(2, total_pages + 1))
    workers = max(1, min(page_workers, len(remaining)))
    if verbose:
        print(
            f"[领星-{warehouse_label}] 共 {total_pages} 页，"
            f"并发拉取剩余 {len(remaining)} 页（workers={workers}）..."
        )

    page_results: dict[int, list[dict[str, Any]]] = {}
    errors: list[tuple[int, Exception]] = []
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {executor.submit(_fetch_page, page): page for page in remaining}
        done = 0
        for future in as_completed(futures):
            page_no = futures[future]
            done += 1
            try:
                current, records, _, _ = future.result()
                page_results[current] = records
                if verbose and (done % 5 == 0 or done == len(remaining)):
                    print(f"[领星-{warehouse_label}] 并发进度 {done}/{len(remaining)}")
            except Exception as exc:
                errors.append((page_no, exc))

    if errors:
        failed = ", ".join(f"p{p}:{type(e).__name__}" for p, e in errors[:5])
        raise RuntimeError(
            f"[领星-{warehouse_label}] {len(errors)} 页拉取失败: {failed}"
        ) from errors[0][1]

    for page in sorted(page_results):
        records = page_results[page]
        all_records.extend(records)
        if verbose:
            print(
                f"[领星-{warehouse_label}] 第 {page} 页: {len(records)} 条，"
                f"累计 {len(all_records)}"
            )
        if page_sleep > 0:
            time.sleep(page_sleep)

    if verbose:
        print(f"[领星-{warehouse_label}] 全量拉取完成，共 {len(all_records)} 条")
    return all_records


def fetch_lingxing_outbound_index(
    start_time: str,
    end_time: str,
    *,
    page_size: int = 200,
    page_workers: int = DEFAULT_PAGE_WORKERS,
    verbose: bool = True,
) -> list[dict[str, Any]]:
    """拉取三个领星账号出库并转为 tracking 索引条目。"""
    entries: list[dict[str, Any]] = []
    for warehouse_label, authorization in LINGXING_ACCOUNTS:
        records = fetch_all_outbound_pages(
            size=page_size,
            start_time=start_time,
            end_time=end_time,
            page_workers=page_workers,
            authorization=authorization,
            warehouse_label=warehouse_label,
            verbose=verbose,
        )
        for record in records:
            parsed = parse_lingxing_record(record, warehouse_label)
            if parsed:
                entries.append(parsed)
    return entries
