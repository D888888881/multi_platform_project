"""探测芯宏出库 Open API（OrderSearch）与 OMS 网页接口可用性。"""

from __future__ import annotations

import json
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from xinhong_open_api import load_xinhong_credential, search_outbound_orders, wms_post


def main() -> int:
    cred = load_xinhong_credential()
    print(f"WMS 应用: {cred.label} · clientCode={cred.client_code}")

    today = date.today()
    start = today - timedelta(days=7)
    payloads = [
        ("empty", {}),
        ("page_only", {"current": 1, "size": 5}),
        (
            "date_range",
            {
                "startTime": f"{start.isoformat()} 00:00:00",
                "endTime": f"{today.isoformat()} 23:59:59",
                "current": 1,
                "size": 5,
            },
        ),
        (
            "sendDates",
            {
                "sendDates": [start.isoformat(), today.isoformat()],
                "current": 1,
                "size": 5,
            },
        ),
    ]

    any_ok = False
    for name, payload in payloads:
        try:
            body = wms_post("/v2/scmorder/OrderSearch", payload, cred)
            data = body.get("data")
            if isinstance(data, dict):
                items = data.get("list") or data.get("records") or []
                total = data.get("total")
            elif isinstance(data, list):
                items, total = data, len(data)
            else:
                items, total = [], None
            print(f"[OrderSearch/{name}] OK total={total} items={len(items)}")
            any_ok = True
            if items:
                row = items[0]
                print(
                    "  sample:",
                    json.dumps(
                        {
                            "tracking": row.get("trackingNumber")
                            or row.get("tracking_number"),
                            "platformOrderCode": row.get("platformOrderCode")
                            or row.get("platform_order_code"),
                            "outboundOrderCode": row.get("outboundOrderCode")
                            or row.get("outbound_order_code"),
                            "keys_with_sku": [
                                k
                                for k in row.keys()
                                if "sku" in k.lower() or "product" in k.lower()
                            ][:8],
                        },
                        ensure_ascii=False,
                    ),
                )
        except Exception as exc:
            print(f"[OrderSearch/{name}] FAIL: {exc}")

    try:
        rows = search_outbound_orders(platform_order_codes=["0000000000000000000"])
        print(f"[OrderSearch/fake_platform] OK rows={len(rows)} (expect 0)")
        any_ok = True
    except Exception as exc:
        print(f"[OrderSearch/fake_platform] FAIL: {exc}")

    print("\n--- WMS OrderSearch 出库（近 7 天）---")
    try:
        from xinhong_outbound import fetch_xinhong_outbound_index

        st = f"{start.isoformat()} 00:00:00"
        et = f"{today.isoformat()} 23:59:59"
        rows = fetch_xinhong_outbound_index(st, et, verbose=True)
        print(f"出库有效索引: {len(rows)} 条")
        if rows:
            r = rows[0]
            print(f"  sample: {r.get('tracking_id')} -> {r.get('local_sku')}")
        return 0 if any_ok else 1
    except Exception as exc:
        print(f"出库 FAIL: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
