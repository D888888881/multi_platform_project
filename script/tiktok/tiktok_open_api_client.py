"""TikTok Shop Partner API 轻量客户端（签名 + token 刷新）。"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from tiktok_open_api_config import (
    TIKTOK_ACCESS_TOKEN,
    TIKTOK_APP_KEY,
    TIKTOK_APP_SECRET,
    TIKTOK_AUTH_DOMAIN,
    TIKTOK_OPEN_API_DOMAIN,
    TIKTOK_REFRESH_TOKEN,
    TIKTOK_SHOP_CIPHER,
)


class TikTokOpenAPIError(RuntimeError):
    def __init__(self, message: str, *, code: int | None = None, payload: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.payload = payload


def _build_http_session() -> requests.Session:
    """带重试的 Session，应对 TikTok 偶发断连 / 5xx / 429。"""
    # 联盟佣金默认并发 30，池过小会刷 Connection pool is full 警告（非业务失败）
    try:
        from fetch_config import ALLIANCE_WORKERS

        pool_size = max(10, int(ALLIANCE_WORKERS) + 4)
    except Exception:
        pool_size = 34
    retry = Retry(
        total=4,
        connect=4,
        read=4,
        backoff_factor=1.5,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET", "POST", "PUT", "DELETE"],
        raise_on_status=False,
    )
    session = requests.Session()
    adapter = HTTPAdapter(
        max_retries=retry,
        pool_connections=pool_size,
        pool_maxsize=pool_size,
    )
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


_RETRYABLE_API_CODES = frozenset({105001, 36009002})  # 限流 / 内部错误等可重试


def _sign(path: str, params: dict[str, Any], body: str = "", *, app_secret: str) -> str:
    filtered = {
        k: str(v)
        for k, v in params.items()
        if k not in {"sign", "access_token"} and v is not None
    }
    concat = path + "".join(k + filtered[k] for k in sorted(filtered))
    if body:
        concat += body
    sign_base = app_secret + concat + app_secret
    return hmac.new(
        app_secret.encode(),
        sign_base.encode(),
        hashlib.sha256,
    ).hexdigest()


class TikTokOpenAPIClient:
    def __init__(
        self,
        access_token: str | None = None,
        refresh_token: str | None = None,
        shop_cipher: str | None = None,
        *,
        app_key: str | None = None,
        app_secret: str | None = None,
    ) -> None:
        self.app_key = app_key or TIKTOK_APP_KEY
        self.app_secret = app_secret or TIKTOK_APP_SECRET
        self.access_token = access_token or TIKTOK_ACCESS_TOKEN
        self.refresh_token = refresh_token or TIKTOK_REFRESH_TOKEN
        self.shop_cipher = shop_cipher or TIKTOK_SHOP_CIPHER
        self._session = _build_http_session()
        self.shop_id: str | None = None

    @classmethod
    def from_shop(cls, shop_id: str) -> "TikTokOpenAPIClient":
        """从 Django Shop 表加载凭证（多店 / 多 app）。"""
        import os
        import django

        os.environ.setdefault("DJANGO_SETTINGS_MODULE", "multi_platform_project.settings")
        if not django.apps.apps.ready:
            django.setup()
        from oversell_app.models import Shop

        shop = Shop.objects.filter(pk=shop_id, enabled=True).first()
        if shop is None:
            raise TikTokOpenAPIError(f"店铺不存在或未启用: {shop_id}")
        client = cls(
            access_token=shop.access_token or None,
            refresh_token=shop.refresh_token or None,
            shop_cipher=shop.tiktok_shop_cipher or None,
            app_key=shop.app_key or None,
            app_secret=shop.app_secret or None,
        )
        client.shop_id = shop_id
        return client

    def persist_tokens(self) -> None:
        """把刷新后的 token 写回 Shop（若有 shop_id）。"""
        if not self.shop_id:
            return
        import os
        import django

        os.environ.setdefault("DJANGO_SETTINGS_MODULE", "multi_platform_project.settings")
        if not django.apps.apps.ready:
            django.setup()
        from django.utils import timezone
        from oversell_app.models import Shop

        Shop.objects.filter(pk=self.shop_id).update(
            access_token=self.access_token or "",
            refresh_token=self.refresh_token or "",
            tiktok_shop_cipher=self.shop_cipher or "",
            updated_at=timezone.now(),
        )

    def refresh_access_token(self) -> dict[str, Any]:
        resp = self._session.get(
            f"{TIKTOK_AUTH_DOMAIN}/api/v2/token/refresh",
            params={
                "app_key": self.app_key,
                "app_secret": self.app_secret,
                "refresh_token": self.refresh_token,
                "grant_type": "refresh_token",
            },
            timeout=30,
        )
        data = resp.json()
        if data.get("code") != 0:
            raise TikTokOpenAPIError(
                f"刷新 token 失败: {data.get('message')}",
                code=data.get("code"),
                payload=data,
            )
        token_data = data["data"]
        self.access_token = token_data["access_token"]
        if token_data.get("refresh_token"):
            self.refresh_token = token_data["refresh_token"]
        try:
            self.persist_tokens()
        except Exception:
            pass
        return token_data

    def get_token_by_auth_code(self, auth_code: str) -> dict[str, Any]:
        """用授权码换 access/refresh token。"""
        resp = self._session.get(
            f"{TIKTOK_AUTH_DOMAIN}/api/v2/token/get",
            params={
                "app_key": self.app_key,
                "app_secret": self.app_secret,
                "auth_code": auth_code,
                "grant_type": "authorized_code",
            },
            timeout=30,
        )
        data = resp.json()
        if data.get("code") != 0:
            raise TikTokOpenAPIError(
                f"换取 token 失败: {data.get('message')}",
                code=data.get("code"),
                payload=data,
            )
        token_data = data["data"]
        self.access_token = token_data["access_token"]
        self.refresh_token = token_data.get("refresh_token") or self.refresh_token
        return token_data

    def _request(
        self,
        method: str,
        path: str,
        *,
        query: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
        need_shop_cipher: bool = True,
        timeout: float = 45.0,
        max_attempts: int = 4,
    ) -> dict[str, Any]:
        if not self.access_token:
            self.refresh_access_token()

        last_err: Exception | None = None
        for attempt in range(1, max_attempts + 1):
            query = dict(query or {})
            query["app_key"] = self.app_key
            query["timestamp"] = str(int(time.time()))
            if need_shop_cipher and self.shop_cipher:
                query["shop_cipher"] = self.shop_cipher

            body_text = (
                json.dumps(body, separators=(",", ":"), ensure_ascii=False) if body else ""
            )
            query["sign"] = _sign(path, query, body_text, app_secret=self.app_secret)

            headers = {
                "content-type": "application/json",
                "x-tts-access-token": self.access_token,
            }
            url = f"{TIKTOK_OPEN_API_DOMAIN}{path}"
            method_u = method.upper()
            try:
                if method_u == "GET":
                    resp = self._session.get(
                        url, params=query, headers=headers, timeout=timeout
                    )
                elif method_u == "PUT":
                    resp = self._session.put(
                        url,
                        params=query,
                        headers=headers,
                        data=body_text.encode("utf-8") if body_text else None,
                        timeout=timeout,
                    )
                elif method_u == "DELETE":
                    resp = self._session.delete(
                        url,
                        params=query,
                        headers=headers,
                        data=body_text.encode("utf-8") if body_text else None,
                        timeout=timeout,
                    )
                else:
                    resp = self._session.post(
                        url,
                        params=query,
                        headers=headers,
                        data=body_text.encode("utf-8") if body_text else None,
                        timeout=timeout,
                    )
            except requests.RequestException as exc:
                last_err = exc
                if attempt < max_attempts:
                    sleep_s = min(2.0 * attempt, 8.0)
                    print(
                        f"[Open API] 网络异常 {type(exc).__name__}，"
                        f"{sleep_s:.0f}s 后重试 ({attempt}/{max_attempts})..."
                    )
                    # IncompleteRead / 断连后重建 Session，避免复用坏连接
                    try:
                        self._session.close()
                    except Exception:
                        pass
                    self._session = _build_http_session()
                    time.sleep(sleep_s)
                    continue
                raise TikTokOpenAPIError(
                    f"网络请求失败（已重试 {max_attempts} 次）: {exc}"
                ) from exc

            if resp.status_code == 401 and attempt < max_attempts:
                self.refresh_access_token()
                continue

            try:
                data = resp.json()
            except ValueError as exc:
                if attempt < max_attempts:
                    time.sleep(min(2.0 * attempt, 8.0))
                    continue
                raise TikTokOpenAPIError(
                    f"非 JSON 响应 HTTP {resp.status_code}: {resp.text[:300]}"
                ) from exc

            api_code = data.get("code")
            if api_code != 0:
                if (
                    attempt < max_attempts
                    and (
                        resp.status_code in {429, 500, 502, 503, 504}
                        or api_code in _RETRYABLE_API_CODES
                    )
                ):
                    sleep_s = min(2.0 * attempt, 8.0)
                    print(
                        f"[Open API] API code={api_code}，"
                        f"{sleep_s:.0f}s 后重试 ({attempt}/{max_attempts})..."
                    )
                    time.sleep(sleep_s)
                    continue
                msg = str(data.get("message") or "unknown error")
                if api_code == 105005 or (
                    "access scope" in msg.lower() or "not authorized to access the endpoint" in msg.lower()
                ):
                    msg = (
                        "应用缺少改价接口权限（scope）。请到 TikTok Partner Center "
                        "为应用开通商品价格/商品编辑相关权限，并让店铺重新授权后重试。"
                        f" 原始信息: {data.get('message')}"
                    )
                raise TikTokOpenAPIError(
                    f"API 失败 HTTP {resp.status_code}: {msg}",
                    code=api_code,
                    payload=data,
                )
            return data

        raise TikTokOpenAPIError(
            f"API 请求失败（已重试 {max_attempts} 次）: {last_err}"
        )

    def get_authorized_shops(self) -> dict[str, Any]:
        return self._request(
            "GET",
            "/authorization/202309/shops",
            need_shop_cipher=False,
        )

    def ensure_ready(self) -> None:
        """刷新 token 并确保 shop_cipher 已加载。"""
        try:
            self.refresh_access_token()
        except TikTokOpenAPIError:
            if not self.access_token:
                raise
        if not self.shop_cipher:
            shops = self.get_authorized_shops().get("data", {}).get("shops", [])
            if not shops:
                raise TikTokOpenAPIError("未获取到已授权店铺，请检查 Partner Center 权限")
            self.shop_cipher = shops[0].get("cipher", "")

    def search_orders_page(
        self,
        *,
        page_size: int = 50,
        page_token: str = "",
        create_time_ge: int | None = None,
        create_time_lt: int | None = None,
    ) -> dict[str, Any]:
        query: dict[str, Any] = {"page_size": page_size}
        # page_token 必须放在 query；与 body 里的时间筛选一起用才能正确翻页
        if page_token:
            query["page_token"] = page_token

        body: dict[str, Any] = {}
        if create_time_ge is not None:
            body["create_time_ge"] = create_time_ge
        if create_time_lt is not None:
            body["create_time_lt"] = create_time_lt

        return self._request(
            "POST",
            "/order/202309/orders/search",
            query=query,
            body=body or None,
        )

    def search_orders(self, page_size: int = 10) -> dict[str, Any]:
        # page_size 属于 query 参数，不是 body（官方文档 / SDK 约定）
        return self.search_orders_page(page_size=page_size)

    def search_all_orders(
        self,
        time_range_ms: list[str],
        *,
        page_size: int = 50,
        page_sleep: float = 0.3,
    ) -> list[dict[str, Any]]:
        """按毫秒时间范围翻页拉取全部订单（search 响应已含 payment / line_items）。"""
        import time as time_mod

        self.ensure_ready()
        create_time_ge = int(time_range_ms[0]) // 1000
        create_time_lt = int(time_range_ms[1]) // 1000
        all_orders: list[dict[str, Any]] = []
        page_token = ""
        page_no = 0
        total_count = None

        while True:
            page_no += 1
            resp = self.search_orders_page(
                page_size=page_size,
                page_token=page_token,
                create_time_ge=create_time_ge,
                create_time_lt=create_time_lt,
            )
            data = resp.get("data") or {}
            orders = data.get("orders") or []
            if total_count is None:
                total_count = data.get("total_count")
            if not orders:
                break
            all_orders.extend(orders)
            print(
                f"[Open API] 第 {page_no} 页: {len(orders)} 条"
                + (f"，累计 {len(all_orders)}/{total_count}" if total_count else "")
            )
            page_token = data.get("next_page_token") or ""
            if not page_token:
                break
            if total_count is not None and len(all_orders) >= total_count:
                break
            time_mod.sleep(page_sleep)
        return all_orders

    def get_order_detail(self, order_ids: list[str]) -> dict[str, Any]:
        return self._request(
            "GET",
            "/order/202507/orders",
            query={"ids": ",".join(order_ids)},
        )

    def get_order_statement_transactions(self, order_id: str) -> dict[str, Any]:
        """
        获取订单结算流水（含联盟佣金）。
        GET /finance/202309/orders/{order_id}/statement_transactions
        """
        return self._request(
            "GET",
            f"/finance/202309/orders/{order_id}/statement_transactions",
            timeout=60.0,
        )

    def ship_package_dry_info(self, package_id: str) -> dict[str, str]:
        return {
            "method": "POST",
            "path": f"/fulfillment/202309/packages/{package_id}/ship",
            "note": "会真实发货，测试脚本默认不调用",
        }

    def update_product_inventory(
        self,
        product_id: str,
        skus: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """
        更新商品 SKU 虚拟库存。
        POST /product/202309/products/{product_id}/inventory/update

        skus 示例::
            [{"id": "<sku_id>", "inventory": [{"quantity": 0}]}]
            # 多仓商品必须带齐每个仓：
            [{"id": "<sku_id>", "inventory": [
                {"warehouse_id": "<wh1>", "quantity": 0},
                {"warehouse_id": "<wh2>", "quantity": 0},
            ]}]
        """
        pid = str(product_id or "").strip()
        if not pid:
            raise TikTokOpenAPIError("product_id 不能为空")
        if not skus:
            raise TikTokOpenAPIError("skus 不能为空")
        self.ensure_ready()
        return self._request(
            "POST",
            f"/product/202309/products/{pid}/inventory/update",
            body={"skus": skus},
            timeout=60.0,
        )

    def update_product_prices(
        self,
        product_id: str,
        skus: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """
        更新商品 SKU 售价。
        POST /product/202309/products/{product_id}/prices/update

        skus 示例::
            [{"id": "<sku_id>", "price": {"amount": "199.00", "currency": "MXN"}}]

        注意：``price`` 必须是对象；若传字符串，API 会报
        ``param price type invalid. actual type:string, expected type:struct``。
        """
        pid = str(product_id or "").strip()
        if not pid:
            raise TikTokOpenAPIError("product_id 不能为空")
        if not skus:
            raise TikTokOpenAPIError("skus 不能为空")
        self.ensure_ready()
        return self._request(
            "POST",
            f"/product/202309/products/{pid}/prices/update",
            body={"skus": skus},
            timeout=60.0,
        )

    def search_products(
        self,
        *,
        status: str = "ALL",
        page_size: int = 100,
        page_token: str = "",
        update_time_ge: int | None = None,
        update_time_lt: int | None = None,
    ) -> dict[str, Any]:
        """
        POST /product/202309/products/search

        page_size / page_token 放 query（与官方 PHP SDK / 订单接口一致）；
        status、update_time_* 放 body。
        """
        self.ensure_ready()
        ps = max(1, min(int(page_size or 100), 100))
        query: dict[str, Any] = {"page_size": ps}
        if page_token:
            query["page_token"] = page_token
        body: dict[str, Any] = {}
        if status:
            body["status"] = str(status)
        if update_time_ge is not None:
            body["update_time_ge"] = int(update_time_ge)
        if update_time_lt is not None:
            body["update_time_lt"] = int(update_time_lt)
        return self._request(
            "POST",
            "/product/202309/products/search",
            query=query,
            body=body or None,
            timeout=60.0,
        )

    def list_products(
        self,
        *,
        status: str = "ALL",
        page_size: int = 100,
        page_token: str = "",
    ) -> dict[str, Any]:
        """GET /product/202309/products（search 不可用时的兜底）。"""
        self.ensure_ready()
        query: dict[str, Any] = {
            "page_size": max(1, min(int(page_size or 100), 100)),
        }
        if status:
            query["status"] = str(status)
        if page_token:
            query["page_token"] = page_token
        return self._request(
            "GET",
            "/product/202309/products",
            query=query,
            timeout=60.0,
        )

    def iter_products(
        self,
        *,
        status: str = "ALL",
        page_size: int = 100,
        update_time_ge: int | None = None,
        update_time_lt: int | None = None,
        prefer_search: bool = True,
        max_pages: int = 5000,
    ):
        """
        分页拉取全部商品摘要。优先 search；若首包失败则回退 list。
        yield: product dict（含 id / title / status / skus?）
        """
        use_search = prefer_search
        page_token = ""
        for _ in range(max(1, int(max_pages))):
            if use_search:
                try:
                    resp = self.search_products(
                        status=status,
                        page_size=page_size,
                        page_token=page_token,
                        update_time_ge=update_time_ge,
                        update_time_lt=update_time_lt,
                    )
                except TikTokOpenAPIError as exc:
                    # 增量字段不被支持时，去掉时间过滤再试一次；仍失败则切 list
                    msg = str(exc).lower()
                    if update_time_ge is not None or update_time_lt is not None:
                        if "update_time" in msg or "param" in msg:
                            update_time_ge = None
                            update_time_lt = None
                            continue
                    use_search = False
                    page_token = ""
                    continue
            else:
                if update_time_ge is not None or update_time_lt is not None:
                    # list 接口通常不支持时间过滤，调用方应改走全量
                    pass
                resp = self.list_products(
                    status=status, page_size=page_size, page_token=page_token
                )

            data = resp.get("data") or {}
            products = data.get("products") or data.get("product_list") or []
            for p in products:
                if isinstance(p, dict):
                    yield p
            next_token = str(
                data.get("next_page_token") or data.get("page_token") or ""
            ).strip()
            if not next_token or next_token == page_token:
                break
            page_token = next_token

    def get_product(self, product_id: str) -> dict[str, Any]:
        """GET /product/202309/products/{product_id}"""
        pid = str(product_id or "").strip()
        if not pid:
            raise TikTokOpenAPIError("product_id 不能为空")
        self.ensure_ready()
        return self._request("GET", f"/product/202309/products/{pid}", timeout=60.0)

    def search_promotion_activities(
        self,
        *,
        status: str | None = "ONGOING",
        page_size: int = 50,
        page_token: str = "",
    ) -> dict[str, Any]:
        """POST /promotion/202309/activities/search"""
        self.ensure_ready()
        body: dict[str, Any] = {"page_size": max(1, min(int(page_size), 100))}
        if status:
            body["status"] = status
        if page_token:
            body["page_token"] = page_token
        return self._request(
            "POST",
            "/promotion/202309/activities/search",
            body=body,
            timeout=60.0,
        )

    def get_promotion_activity(self, activity_id: str) -> dict[str, Any]:
        """GET /promotion/202309/activities/{activity_id}"""
        aid = str(activity_id or "").strip()
        if not aid:
            raise TikTokOpenAPIError("activity_id 不能为空")
        self.ensure_ready()
        return self._request(
            "GET",
            f"/promotion/202309/activities/{aid}",
            timeout=60.0,
        )

    def update_promotion_activity_products(
        self,
        activity_id: str,
        products: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """
        PUT /promotion/202309/activities/{activity_id}/products
        products 示例（FLASHSALE + VARIATION）::
            [{
              "id": "<product_id>",
              "skus": [{
                "id": "<sku_id>",
                "activity_price_amount": "139.00",
                "quantity_limit": -1,
                "quantity_per_user": -1
              }]
            }]
        """
        aid = str(activity_id or "").strip()
        if not aid:
            raise TikTokOpenAPIError("activity_id 不能为空")
        if not products:
            raise TikTokOpenAPIError("products 不能为空")
        self.ensure_ready()
        return self._request(
            "PUT",
            f"/promotion/202309/activities/{aid}/products",
            body={"activity_id": aid, "products": products},
            timeout=60.0,
        )

    def remove_promotion_activity_products(
        self,
        activity_id: str,
        *,
        product_ids: list[str] | None = None,
        sku_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """DELETE /promotion/202309/activities/{activity_id}/products"""
        aid = str(activity_id or "").strip()
        if not aid:
            raise TikTokOpenAPIError("activity_id 不能为空")
        body: dict[str, Any] = {}
        if product_ids:
            body["product_ids"] = [str(x) for x in product_ids if x]
        if sku_ids:
            body["sku_ids"] = [str(x) for x in sku_ids if x]
        if not body:
            raise TikTokOpenAPIError("需要 product_ids 或 sku_ids")
        self.ensure_ready()
        return self._request(
            "DELETE",
            f"/promotion/202309/activities/{aid}/products",
            body=body,
            timeout=60.0,
        )
