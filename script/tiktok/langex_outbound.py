"""蓝舸仓出库拉取（通过开放平台 Open API）。"""

from __future__ import annotations

from typing import Any

from langex_open_api import (
    DEFAULT_PAGE_WORKERS,
    WAREHOUSE_LABEL,
    fetch_all_pack_pages,
    fetch_langex_outbound_index,
    fetch_pack_page as _fetch_pack_page_open,
    parse_pack_record,
)


def fetch_pack_page(page: int, start_date: str, end_date: str, *, page_size: int = 100):
    """兼容旧签名：按发货日拉取出库单页。"""
    return _fetch_pack_page_open(
        page,
        page_size=page_size,
        send_dates=[start_date, end_date],
    )


def parse_langex_record(record: dict[str, Any]) -> dict[str, Any] | None:
    return parse_pack_record(record)


__all__ = [
    "DEFAULT_PAGE_WORKERS",
    "WAREHOUSE_LABEL",
    "fetch_all_pack_pages",
    "fetch_langex_outbound_index",
    "fetch_pack_page",
    "parse_langex_record",
]
