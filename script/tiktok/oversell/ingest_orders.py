"""TikTok 订单增量入库（按 line_item 拆行）。"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

_ORDER_DIR = Path(__file__).resolve().parent.parent
if str(_ORDER_DIR) not in sys.path:
    sys.path.insert(0, str(_ORDER_DIR))

from outbound_tracking import normalize_tracking_id
from tiktok_open_api_client import TikTokOpenAPIClient
from transfer_time import format_ts

from . import config as cfg
from .db import get_cursor, init_db, set_cursor, bulk_upsert_order_lines
from .mx_state import parse_recipient_geo

ORDER_CURSOR_KEY = "tiktok_orders_last_end_ms"


def order_cursor_key(shop_id: str | None = None) -> str:
    sid = shop_id or cfg.DEFAULT_SHOP_ID
    return f"{ORDER_CURSOR_KEY}:{sid}"


def _to_create_date(create_time: Any, utc_offset_hours: int = -6) -> str:
    """Open API create_time → YYYY-MM-DD（店铺本地日，默认 UTC-6）。"""
    try:
        ts = int(create_time)
        if ts > 10_000_000_000:
            ts //= 1000
        utc_time = datetime.fromtimestamp(ts, tz=timezone.utc)
        local_time = utc_time.astimezone(timezone(timedelta(hours=utc_offset_hours)))
        return local_time.strftime("%Y-%m-%d")
    except Exception:
        text = format_ts(str(create_time or ""))
        if text:
            try:
                date_part = text.split()[0].replace("/", "-")
                y, m, d = date_part.split("-")
                return f"{int(y):04d}-{int(m):02d}-{int(d):02d}"
            except Exception:
                pass
        return datetime.now().strftime("%Y-%m-%d")


def _format_paid_at(create_time: Any, utc_offset_hours: int = -6) -> str:
    try:
        ts = int(create_time)
        if ts > 10_000_000_000:
            ts //= 1000
        utc_time = datetime.fromtimestamp(ts, tz=timezone.utc)
        local_time = utc_time.astimezone(timezone(timedelta(hours=utc_offset_hours)))
        return local_time.strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return format_ts(str(create_time or ""))


def _safe_float(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def expand_order_lines(
    order: dict[str, Any],
    *,
    shop_id: str | None = None,
    utc_offset_hours: int = -6,
) -> list[dict[str, Any]]:
    order_id = str(order.get("id") or "")
    status = str(order.get("status") or "")
    create_date = _to_create_date(order.get("create_time"), utc_offset_hours)
    paid_at = _format_paid_at(order.get("create_time"), utc_offset_hours)
    order_tracking = normalize_tracking_id(
        order.get("tracking_number") or order.get("tracking_no")
    )
    payment = order.get("payment") or {}
    origin = _safe_float(payment.get("original_total_product_price"))
    discount = _safe_float(payment.get("seller_discount"))
    sid = shop_id or cfg.DEFAULT_SHOP_ID
    recipient_state, recipient_city = parse_recipient_geo(order)

    line_items = order.get("line_items") or []
    if not line_items:
        return []

    rows: list[dict[str, Any]] = []
    for idx, line in enumerate(line_items):
        line_id = str(line.get("id") or f"{order_id}_{idx}")
        seller_sku = str(line.get("seller_sku") or "").strip()
        tracking = normalize_tracking_id(line.get("tracking_number")) or order_tracking
        qty = line.get("quantity")
        try:
            qty_i = int(qty) if qty is not None else 1
        except (TypeError, ValueError):
            qty_i = 1
        if qty_i <= 0:
            qty_i = 1

        # 订单级金额写到每一行（毛利聚合时取首行非空即可）
        rows.append(
            {
                "line_key": f"{order_id}:{line_id}",
                "shop_id": sid,
                "order_id": order_id,
                "seller_sku": seller_sku,
                "qty": qty_i,
                "tracking_id": tracking or "",
                "product_id": str(line.get("product_id") or ""),
                "sku_id": str(line.get("sku_id") or ""),
                "product_name": str(line.get("product_name") or ""),
                "image_url": str(
                    line.get("sku_image") or line.get("skuImage") or ""
                ).strip()[:1024],
                "status": status,
                "paid_at": paid_at,
                "recipient_state": recipient_state,
                "recipient_city": recipient_city,
                "create_date": create_date,
                "origin_sale_price_mxn": origin,
                "seller_discount_mxn": discount,
                "local_sku": None,
                "map_status": (
                    cfg.MAP_STATUS_CANCELLED_SKIP
                    if cfg.is_cancelled_status(status)
                    else "pending"
                ),
            }
        )
    return rows


def _resolve_time_range(
    *,
    lookback_days: int | None,
    force_full: bool,
    shop_id: str | None = None,
) -> tuple[list[str], str]:
    """返回 [start_ms, end_ms] 与模式说明。"""
    now = datetime.now(tz=timezone.utc)
    end_ms = int(now.timestamp() * 1000)
    cursor_key = order_cursor_key(shop_id)
    last_raw = get_cursor(cursor_key, "")
    # 兼容旧全局游标
    if not last_raw and (shop_id or cfg.DEFAULT_SHOP_ID) == cfg.DEFAULT_SHOP_ID:
        last_raw = get_cursor(ORDER_CURSOR_KEY, "")

    if force_full or not last_raw:
        days = lookback_days if lookback_days is not None else cfg.ORDER_LOOKBACK_DAYS
        start = now - timedelta(days=days)
        mode = "全量"
    else:
        try:
            last_ms = int(last_raw)
            overlap_h = max(0, int(cfg.ORDER_INCREMENTAL_OVERLAP_HOURS))
            start_ms = last_ms - overlap_h * 3600 * 1000
            min_start = now - timedelta(days=cfg.ORDER_LOOKBACK_DAYS)
            min_start_ms = int(min_start.timestamp() * 1000)
            if start_ms < min_start_ms:
                start_ms = min_start_ms
            start = datetime.fromtimestamp(start_ms / 1000, tz=timezone.utc)
            mode = "增量"
        except ValueError:
            days = lookback_days if lookback_days is not None else cfg.ORDER_LOOKBACK_DAYS
            start = now - timedelta(days=days)
            mode = "全量(游标无效)"

    start_ms = int(start.timestamp() * 1000)
    return [str(start_ms), str(end_ms)], mode


def ingest_orders(
    *,
    lookback_days: int | None = None,
    force_full: bool = False,
    shop_id: str | None = None,
    verbose: bool = True,
) -> int:
    """
    拉取订单并 upsert。
    - 首次 / force_full：回看 ORDER_LOOKBACK_DAYS
    - 之后：从上次结束时间起增量，重叠 ORDER_INCREMENTAL_OVERLAP_HOURS
    """
    init_db()
    sid = shop_id or cfg.DEFAULT_SHOP_ID
    time_range, mode = _resolve_time_range(
        lookback_days=lookback_days,
        force_full=force_full,
        shop_id=sid,
    )

    try:
        client = TikTokOpenAPIClient.from_shop(sid)
    except Exception:
        client = TikTokOpenAPIClient()
    client.ensure_ready()
    if verbose:
        print(
            f"[oversell] 拉取订单{mode} shop={sid}: "
            f"{datetime.fromtimestamp(int(time_range[0])/1000, tz=timezone.utc).isoformat()} ~ "
            f"{datetime.fromtimestamp(int(time_range[1])/1000, tz=timezone.utc).isoformat()}"
            "（顺序翻页）"
        )
    orders = client.search_all_orders(time_range, page_size=50, page_sleep=0.25)
    if verbose:
        print(f"[oversell] 订单数 {len(orders)}")

    # 店铺时区
    tz_off = -6
    try:
        from oversell_app.models import Shop

        shop = Shop.objects.filter(pk=sid).first()
        if shop is not None:
            tz_off = int(shop.timezone_offset_hours)
    except Exception:
        pass

    rows: list[dict] = []
    for order in orders:
        rows.extend(
            expand_order_lines(order, shop_id=sid, utc_offset_hours=tz_off)
        )
    written = bulk_upsert_order_lines(rows)

    set_cursor(order_cursor_key(sid), time_range[1])
    if verbose:
        print(f"[oversell] 订单行 bulk upsert {written} 条，游标更新为 {time_range[1]}")
    return written
