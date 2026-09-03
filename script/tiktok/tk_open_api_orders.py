"""通过 TikTok Shop Open API 拉取订单，并转为毛利计算用的扁平结构。"""

from __future__ import annotations

import time

from transfer_time import format_ts
from tiktok_open_api_client import TikTokOpenAPIClient, TikTokOpenAPIError

OPEN_API_STATUS_MAP = {
    "UNPAID": "待付款",
    "ON_HOLD": "挂起",
    "AWAITING_SHIPMENT": "待发货",
    "PARTIALLY_SHIPPING": "部分发货",
    "AWAITING_COLLECTION": "待揽收",
    "IN_TRANSIT": "运输中",
    "DELIVERED": "已送达",
    "COMPLETED": "已完成",
    "CANCELLED": "已取消",
}

# 已是中文的 TK 状态原样返回
_KNOWN_CN_STATUS = frozenset(OPEN_API_STATUS_MAP.values())


def map_open_api_status(status: str | None) -> str:
    """Open API / OrderLine 英文状态 → 中文展示。"""
    if not status:
        return ""
    s = str(status).strip()
    if not s:
        return ""
    if s in _KNOWN_CN_STATUS:
        return s
    mapped = OPEN_API_STATUS_MAP.get(s.upper())
    if mapped:
        return mapped
    # 兼容带前缀/后缀的原始值
    upper = s.upper()
    for key, label in OPEN_API_STATUS_MAP.items():
        if key in upper:
            return label
    return s


def _safe_float(value) -> float:
    try:
        if value is None or value == "":
            return 0.0
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _order_quantity(line_items: list[dict]) -> int:
    if not line_items:
        return 0
    skus = [str(li.get("seller_sku") or "") for li in line_items]
    if len(set(skus)) == 1:
        return len(line_items)
    return 1


def flatten_open_api_order(order: dict, shop_label: str) -> dict:
    """将 Open API 订单结构转为与 flatten_order 一致的扁平字典。"""
    line_items = order.get("line_items") or []
    line = line_items[0] if line_items else {}
    payment = order.get("payment") or {}

    tracking = (
        order.get("tracking_number")
        or line.get("tracking_number")
        or "暂无订单"
    )

    return {
        "shop_name": shop_label,
        "main_order_id": str(order.get("id", "")),
        "sku": str(line.get("seller_sku", "") or ""),
        "quantity": _order_quantity(line_items),
        "main_order_origin_sale_price": _safe_float(
            payment.get("original_total_product_price")
        ),
        "seller_discount_total": _safe_float(payment.get("seller_discount")),
        "create_time": format_ts(str(order.get("create_time", ""))),
        "product_name": line.get("product_name", ""),
        "tracking_id": tracking,
        "order_status": map_open_api_status(order.get("status")),
        "weight_kg": 0.0,
        "image_url": line.get("sku_image", "") or "",
    }


def get_all_orders_open_api(
    time_range: list[str],
    shop_label: str = "open_api",
    *,
    page_size: int = 50,
    page_sleep: float = 0.3,
    print_result: bool = True,
    shop_id: str | None = None,
) -> list[dict]:
    """
    通过官方 Open API 拉取时间范围内全部订单（无需 Cookie / 代理）。

    :param time_range: [start_ms, end_ms] 毫秒时间戳字符串
    :param shop_label: 写入报表的店铺名
    :param shop_id: 若提供则从 Shop 表加载多店凭证
    :return: Open API 原始订单列表
    """
    sid = shop_id or shop_label
    try:
        client = TikTokOpenAPIClient.from_shop(sid)
    except Exception:
        client = TikTokOpenAPIClient()
    try:
        client.ensure_ready()
    except TikTokOpenAPIError as exc:
        raise RuntimeError(f"[Open API] 初始化失败: {exc}") from exc

    print(
        f"[Open API] 拉取订单 {shop_label}，"
        f"shop_cipher 前缀={(client.shop_cipher or '')[:24]}..."
    )
    orders = client.search_all_orders(
        time_range,
        page_size=page_size,
        page_sleep=page_sleep,
    )

    if print_result:
        print(f"=== Open API {shop_label} 全量拉取完成 === 共 {len(orders)} 条")
        for item in orders[:3]:
            flat = flatten_open_api_order(item, shop_label)
            print(
                "main_order_id:", flat["main_order_id"],
                "SKU:", flat["sku"],
                "quantity:", flat["quantity"],
                "price:", flat["main_order_origin_sale_price"],
                "discount:", flat["seller_discount_total"],
                "status:", flat["order_status"],
                "tracking:", flat["tracking_id"],
            )
        if len(orders) > 3:
            print(f"... 其余 {len(orders) - 3} 条已获取")

    return orders
