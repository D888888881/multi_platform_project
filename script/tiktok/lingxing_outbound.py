"""领星 OMS 小包出库（Open API 入口，兼容旧 import）。"""

from __future__ import annotations

from typing import Any

from lingxing_open_api import (
    fetch_lingxing_outbound_index,
    load_lingxing_accounts,
    parse_lingxing_outbound_detail,
)


def parse_lingxing_record(record: dict[str, Any], warehouse: str) -> dict[str, Any] | None:
    """兼容网页网关/详情结构：取首条 tracking + sku。"""
    entries = parse_lingxing_outbound_detail(record, warehouse=warehouse)
    return entries[0] if entries else None


__all__ = [
    "fetch_lingxing_outbound_index",
    "load_lingxing_accounts",
    "parse_lingxing_outbound_detail",
    "parse_lingxing_record",
]

if __name__ == "__main__":
    from datetime import date

    start = f"{date.today().isoformat()} 00:00:00"
    end = f"{date.today().isoformat()} 23:59:59"
    for row in fetch_lingxing_outbound_index(start, end)[:10]:
        print(row["tracking_id"], row["local_sku"], row["warehouse"])
