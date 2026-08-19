"""测试 TikTok Shop 官方 Open API（订单列表 / 详情；发货仅打印说明）。"""

from __future__ import annotations

import json

from tiktok_open_api_client import TikTokOpenAPIClient, TikTokOpenAPIError


def _preview(data: dict, limit: int = 1200) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)[:limit]


def main() -> None:
    client = TikTokOpenAPIClient()

    print("1) 刷新 access_token ...")
    try:
        token_data = client.refresh_access_token()
        print(
            f"   OK seller={token_data.get('seller_name')} "
            f"region={token_data.get('seller_base_region')}"
        )
        print(f"   access_token 前缀: {client.access_token[:24]}...")
    except TikTokOpenAPIError as exc:
        print(f"   FAIL: {exc}")
        return

    print("\n2) 获取 shop_cipher ...")
    try:
        shops_resp = client.get_authorized_shops()
        shops = shops_resp.get("data", {}).get("shops", [])
        if not shops:
            print("   FAIL: 未返回店铺列表")
            print(_preview(shops_resp))
            return
        shop = shops[0]
        client.shop_cipher = shop.get("cipher", "")
        print(
            f"   OK shop_id={shop.get('id')} "
            f"shop_cipher 前缀={client.shop_cipher[:24]}..."
        )
    except TikTokOpenAPIError as exc:
        print(f"   FAIL: {exc}")
        if exc.payload:
            print(_preview(exc.payload))
        print(
            "\n   若提示 scope 不足，请到 Partner Center 为 App 申请 "
            "'Shop authorized information' 等权限后重新授权。"
        )
        return

    print("\n3) 订单列表 GET /order/202309/orders/search ...")
    order_ids: list[str] = []
    try:
        orders_resp = client.search_orders(page_size=5)
        orders = orders_resp.get("data", {}).get("orders", [])
        print(f"   OK 返回 {len(orders)} 条")
        for item in orders[:3]:
            oid = item.get("id") or item.get("order_id")
            status = item.get("status")
            print(f"   - order_id={oid} status={status}")
            if oid:
                order_ids.append(str(oid))
        if not order_ids:
            print("   提示: 当前时间窗口内可能没有订单，接口本身已通。")
    except TikTokOpenAPIError as exc:
        print(f"   FAIL: {exc}")
        if exc.payload:
            print(_preview(exc.payload))
        return

    print("\n4) 订单详情 GET /order/202507/orders ...")
    if not order_ids:
        print("   SKIP: 无订单号可测")
    else:
        try:
            detail_resp = client.get_order_detail(order_ids[:1])
            print(f"   OK order_id={order_ids[0]}")
            print(_preview(detail_resp))
        except TikTokOpenAPIError as exc:
            print(f"   FAIL: {exc}")
            if exc.payload:
                print(_preview(exc.payload))

    print("\n5) 发货接口 ship-package-202309 ...")
    info = client.ship_package_dry_info("PACKAGE_ID_EXAMPLE")
    print(f"   SKIP（避免误发货）: {info['method']} {info['path']}")
    print(f"   {info['note']}")

    print(
        "\n若 1-4 通过，说明官方 API 已可用，可开始替换 Cookie 拉单方案。"
    )


if __name__ == "__main__":
    main()
