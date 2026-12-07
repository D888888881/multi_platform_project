"""探测蓝舸 Open API：对比 filter 组合与 total/条数（本地运行，需 密钥.txt）。

用法（在 script/tiktok 目录）:
  python tools/probe_langex_api.py
  python tools/probe_langex_api.py --start 2026-09-06 --end 2026-09-07
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_ORDER_DIR = Path(__file__).resolve().parent.parent
if str(_ORDER_DIR) not in sys.path:
    sys.path.insert(0, str(_ORDER_DIR))

from langex_open_api import (  # noqa: E402
    BASE_URL,
    _pack_date_range,
    fetch_all_pack_pages,
    fetch_houses,
    fetch_pack_page,
    login,
    load_langex_credentials,
    parse_pack_code_date,
    parse_pack_record,
    resolve_langex_entity_id,
)

# 文档「出库单查询」在 Open 网关上的路径（body: current/size/args；非 /api/pack/query/sku）
DOC_PACK_QUERY_PATH = "/api/pack/query"


def _date_fields(record: dict) -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in record.items():
        kl = k.lower()
        if any(x in kl for x in ("date", "time", "send", "commit")):
            out[k] = str(v)[:32]
    code_d = parse_pack_code_date(record)
    if code_d:
        out["code_date"] = code_d.isoformat()
    return out


def _probe_doc_pack_query(args: dict, token: str, *, current: int = 1, size: int = 20) -> dict:
    """文档 POST /pack/query 形态：Open 网关用 /api/pack/query + {current,size,args}。"""
    import requests

    url = f"{BASE_URL}{DOC_PACK_QUERY_PATH}"
    body = {"current": current, "size": size, "args": args}
    headers = {
        "X-Token": token,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    r = requests.post(url, headers=headers, json=body, timeout=(15, 90))
    try:
        data = r.json()
    except Exception:
        return {
            "path": DOC_PACK_QUERY_PATH,
            "status": r.status_code,
            "raw": r.text[:200],
        }
    records = data.get("records") if isinstance(data, dict) else None
    records = records or data.get("values") or []
    sample = records[0] if records else {}
    parsed = parse_pack_record(sample) if isinstance(sample, dict) and sample else None
    return {
        "path": DOC_PACK_QUERY_PATH,
        "status": r.status_code,
        "total": data.get("total") if isinstance(data, dict) else None,
        "records_n": len(records),
        "sample_keys": list(sample.keys())[:12] if isinstance(sample, dict) else [],
        "sample_mirrorNo": (sample.get("mirrorNo") or sample.get("orderNo") if isinstance(sample, dict) else None),
        "sample_waybillNo": sample.get("waybillNo") if isinstance(sample, dict) else None,
        "parse_pack_record_ok": parsed is not None,
        "detail": (data.get("detail") or data.get("title") or "")[:120]
        if isinstance(data, dict)
        else "",
        "args": args,
    }


def _probe_raw(path: str, payload: dict, token: str) -> dict:
    import requests

    url = f"{BASE_URL}{path}"
    headers = {
        "X-Token": token,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    r = requests.post(url, headers=headers, json=payload, timeout=(15, 60))
    try:
        body = r.json()
    except Exception:
        body = {"raw": r.text[:200]}
    vals = body.get("values") if isinstance(body, dict) else None
    vals = vals or []
    sample = vals[0] if vals else {}
    return {
        "path": path,
        "status": r.status_code,
        "total": body.get("total") if isinstance(body, dict) else None,
        "page1_n": len(vals),
        "date_fields": _date_fields(sample) if isinstance(sample, dict) else {},
        "filter": payload.get("filter"),
        "detail": (body.get("detail") or body.get("title") or "")[:120]
        if isinstance(body, dict)
        else "",
    }


def _run_doc_pack_query_probe(start: str, end: str, token: str) -> None:
    houses = fetch_houses()
    house_id = str(houses[0].get("id") or "") if houses else ""
    print(f"=== 文档出库单 POST {DOC_PACK_QUERY_PATH} (current/size/args) ===")
    print(f"gateway: {BASE_URL}\n")

    cases: list[tuple[str, dict]] = [
        ("baseline_代发+house", {"type": "代发", "houseId": house_id}),
        ("expectDates", {"type": "代发", "houseId": house_id, "expectDates": [start, end]}),
        ("shipDates", {"type": "代发", "houseId": house_id, "shipDates": [start, end]}),
        ("commitDates", {"type": "代发", "houseId": house_id, "commitDates": [start, end]}),
        ("history_false", {"type": "代发", "houseId": house_id, "history": False}),
        ("history_true", {"type": "代发", "houseId": house_id, "history": True}),
        (
            "states+expectDates",
            {
                "type": "代发",
                "houseId": house_id,
                "states": ["已出库"],
                "expectDates": [start, end],
            },
        ),
        ("mirrorNos_sample", {"type": "代发", "mirrorNos": ["585603862278341746"]}),
    ]
    for name, doc_args in cases:
        row = _probe_doc_pack_query(doc_args, token)
        row["case"] = name
        print(json.dumps(row, ensure_ascii=False))

    print(
        "\n[文档接口结论] "
        "Open 网关请用 /api/pack/query + args.shipDates（records + lines）。 "
        "生产默认走 shipDates 单趟 + parse_pack_record(lines)；"
        "LANGEX_PACK_DOC_DATE_QUERY=0 可回退 sku 翻页。"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="蓝舸 Open API 出库 filter 探测")
    parser.add_argument(
        "--doc",
        action="store_true",
        help="探测文档 POST /pack/query 形态（Open: /api/pack/query + current/size/args）",
    )
    parser.add_argument("--start", default="2026-09-06")
    parser.add_argument("--end", default="2026-09-07")
    args = parser.parse_args()

    start, end = args.start[:10], args.end[:10]
    dr = _pack_date_range(start, end)
    key, sec = load_langex_credentials()
    token = login(key, sec)

    if args.doc:
        _run_doc_pack_query_probe(start, end, token)
        return

    try:
        entity_id = resolve_langex_entity_id(verbose=True)
    except Exception as exc:
        entity_id = ""
        print(f"[warn] entityId 不可用: {exc}")

    print(f"=== 蓝舸 Open API 探测 {start} ~ {end} ===")
    print(f"gateway: {BASE_URL}  (401 响应 instance 多为 /v1/... 内部路由)\n")

    cases = [
        (
            "A_sendDates_only",
            {"page": "1", "size": "100", "filter": {"sendDates": [start, end]}},
        ),
        (
            "B_sendDates_datetime",
            {"page": "1", "size": "100", "filter": {"sendDates": dr}},
        ),
        (
            "C_entity+type+sendDates",
            {
                "page": "1",
                "size": "100",
                "filter": {
                    "entityId": entity_id,
                    "type": "一件代发",
                    "sendDates": dr,
                },
            },
        ),
        (
            "D_no_filter",
            {"page": "1", "size": "100", "filter": {}},
        ),
        (
            "E_commitDates",
            {"page": "1", "size": "100", "filter": {"commitDates": dr}},
        ),
        (
            "F_entity+commitDates",
            {
                "page": "1",
                "size": "100",
                "filter": {"entityId": entity_id, "commitDates": dr},
            },
        ),
    ]

    results = []
    for name, payload in cases:
        if "entityId" in payload.get("filter", {}) and not entity_id:
            print(f"{name}: skip (无 entityId)")
            continue
        row = _probe_raw("/api/pack/query/sku", payload, token)
        row["case"] = name
        results.append(row)
        print(json.dumps(row, ensure_ascii=False))

    # 对比 fetch_pack_page（走 _enrich_pack_filter）
    _, items, total = fetch_pack_page(1, send_dates=dr)
    print(
        "\nfetch_pack_page( enriched ):",
        json.dumps(
            {
                "total": total,
                "page1_n": len(items),
                "date_fields": _date_fields(items[0]) if items else {},
            },
            ensure_ascii=False,
        ),
    )

    # 第 2 页是否仍有数据（顺序翻页 sanity）
    _, items2, _ = fetch_pack_page(2, send_dates=dr)
    print(f"page2_n={len(items2)}")

    # 客户端 code 日期早停拉取（与生产 fetch_all_pack_pages 相同逻辑）
    print("\n--- fetch_all_pack_pages（code 日期早停）---")
    packs = fetch_all_pack_pages(start, end, verbose=True)
    print(json.dumps({"in_range_n": len(packs)}, ensure_ascii=False))

    totals = {r["case"]: r.get("total") for r in results}
    if totals.get("A_sendDates_only") == totals.get("D_no_filter") and totals.get("D_no_filter"):
        print(
            "\n[结论] sendDates / entityId / commitDates 的 API total 均相同 → "
            "Open API 服务端 filter 未生效；已改用 pack.code 内嵌日期（C260907…）客户端筛选 + 倒序早停。"
        )
    if entity_id and totals.get("C_entity+type+sendDates") == totals.get("D_no_filter"):
        print(
            "\n[结论] 即使补 entityId+type，total 仍不变 → "
            "entityId 仅门户库龄需要，出库拉取不依赖它。"
        )


if __name__ == "__main__":
    main()
