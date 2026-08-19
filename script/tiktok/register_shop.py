"""注册 / 更新 TikTok 店铺凭证到 oversell_shop。

日常一键添加（回调 URL + 密钥 + 密码）请用:
  python script/tiktok/add_shop_from_auth.py "https://wangxian/?app_key=...&code=ROW_..." ^
    --key APP_KEY --secret APP_SECRET --shop-id tk-32

其它用法（项目根目录）:
  # 同步 tk-13（旧店 CACTUS，用 config 里的 app）
  python script/tiktok/register_shop.py --sync-tk13

  # 用授权回调里的 code 注册/刷新任意店（如 tk-6 / tk-32）
  python script/tiktok/register_shop.py --sync-shop --shop-id tk-32 ^
    --seller-name "SAVOYETTE Mall" ^
    --auth-code "ROW_...." ^
    --app-key YOUR_KEY --app-secret YOUR_SECRET
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_TIKTOK = Path(__file__).resolve().parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
if str(_TIKTOK) not in sys.path:
    sys.path.insert(0, str(_TIKTOK))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "multi_platform_project.settings")

import django

django.setup()

from django.db import transaction
from django.utils import timezone

from oversell_app.models import (
    MapSellerSku,
    OrderLine,
    PortalMessage,
    ProfitOrder,
    Shop,
)
from tiktok_open_api_client import TikTokOpenAPIClient, TikTokOpenAPIError
from tiktok_open_api_config import (
    TIKTOK_ACCESS_TOKEN,
    TIKTOK_APP_KEY,
    TIKTOK_APP_SECRET,
    TIKTOK_REFRESH_TOKEN,
)


def _migrate_shop_id(old: str, new: str) -> None:
    if old == new:
        return
    for Model in (OrderLine, MapSellerSku, ProfitOrder, PortalMessage):
        n = Model.objects.filter(shop_id=old).update(shop_id=new)
        print(f"  {Model.__name__}: {old} → {new} 更新 {n} 行")


def ensure_tk13() -> Shop:
    """原 default / CACTUS MALL → tk-13。"""
    client = TikTokOpenAPIClient()
    client.ensure_ready()
    cipher = client.shop_cipher or ""
    now = timezone.now()
    shop, created = Shop.objects.update_or_create(
        shop_id="tk-13",
        defaults={
            "platform": "tiktok",
            "name": "TK-13 / CACTUS MALL",
            "enabled": True,
            "app_key": TIKTOK_APP_KEY,
            "app_secret": TIKTOK_APP_SECRET,
            "tiktok_shop_cipher": cipher,
            "access_token": client.access_token or TIKTOK_ACCESS_TOKEN,
            "refresh_token": client.refresh_token or TIKTOK_REFRESH_TOKEN,
            "timezone_offset_hours": -6,
            "updated_at": now,
        },
    )
    print(f"[tk-13] {'created' if created else 'updated'} cipher={cipher[:24]}...")
    if Shop.objects.filter(pk="default").exists():
        with transaction.atomic():
            _migrate_shop_id("default", "tk-13")
            Shop.objects.filter(pk="default").update(
                enabled=False, name="default(已迁至TK-13)"
            )
    return shop


def ensure_shop(
    *,
    shop_id: str,
    access_token: str,
    refresh_token: str,
    app_key: str,
    app_secret: str,
    seller_name: str,
) -> Shop:
    """按 shop_id 注册/更新任意独立 Partner App 店铺。"""
    sid = shop_id.strip()
    if not sid:
        raise ValueError("shop_id required")
    display_prefix = sid.upper() if sid.lower().startswith("tk-") else sid
    client = TikTokOpenAPIClient(
        access_token=access_token,
        refresh_token=refresh_token,
        shop_cipher="",
        app_key=app_key,
        app_secret=app_secret,
    )
    cipher = ""
    resolved_name = seller_name
    try:
        shops = client.get_authorized_shops().get("data", {}).get("shops") or []
        if shops:
            cipher = shops[0].get("cipher") or ""
            resolved_name = shops[0].get("name") or seller_name
    except Exception as e:
        print(f"[{sid}] WARN 无法拉取 shop_cipher: {e}")
        print(
            f"[{sid}] 请在 Partner Center 为该 App 勾选 "
            "authorization / order 等 scope 后重新授权。"
        )

    now = timezone.now()
    shop, created = Shop.objects.update_or_create(
        shop_id=sid,
        defaults={
            "platform": "tiktok",
            "name": f"{display_prefix} / {resolved_name}",
            "enabled": True,
            "app_key": app_key,
            "app_secret": app_secret,
            "tiktok_shop_cipher": cipher,
            "access_token": access_token,
            "refresh_token": refresh_token,
            "timezone_offset_hours": -6,
            "updated_at": now,
        },
    )
    print(
        f"[{sid}] {'created' if created else 'updated'} "
        f"name={shop.name} cipher={'OK' if cipher else 'EMPTY'}"
    )
    return shop


def ensure_tk6(
    *,
    access_token: str,
    refresh_token: str,
    app_key: str,
    app_secret: str,
    seller_name: str = "GlamourDivino",
) -> Shop:
    """兼容旧接口：tk-6。"""
    return ensure_shop(
        shop_id="tk-6",
        access_token=access_token,
        refresh_token=refresh_token,
        app_key=app_key,
        app_secret=app_secret,
        seller_name=seller_name,
    )


def exchange_and_register_shop(
    *,
    shop_id: str,
    auth_code: str,
    app_key: str,
    app_secret: str,
    seller_name: str,
) -> Shop:
    client = TikTokOpenAPIClient(app_key=app_key, app_secret=app_secret)
    data = client.get_token_by_auth_code(auth_code)
    return ensure_shop(
        shop_id=shop_id,
        access_token=data["access_token"],
        refresh_token=data.get("refresh_token") or "",
        app_key=app_key,
        app_secret=app_secret,
        seller_name=str(data.get("seller_name") or seller_name),
    )


def exchange_and_register_tk6(auth_code: str, app_key: str, app_secret: str) -> Shop:
    return exchange_and_register_shop(
        shop_id="tk-6",
        auth_code=auth_code,
        app_key=app_key,
        app_secret=app_secret,
        seller_name="GlamourDivino",
    )


def list_shops() -> None:
    print("--- 当前启用店铺 ---")
    for s in Shop.objects.filter(enabled=True).order_by("shop_id"):
        key = (s.app_key or "")[:8]
        print(
            f"  {s.shop_id}: {s.name} app_key={key}... "
            f"cipher={'Y' if s.tiktok_shop_cipher else 'N'}"
        )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="注册 TikTok 店铺")
    parser.add_argument("--sync-tk13", action="store_true")
    parser.add_argument("--sync-tk6", action="store_true")
    parser.add_argument("--sync-shop", action="store_true", help="按 --shop-id 注册/刷新")
    parser.add_argument("--shop-id", default="")
    parser.add_argument("--seller-name", default="")
    parser.add_argument("--auth-code", default="")
    parser.add_argument("--app-key", default=os.environ.get("TIKTOK_APP_KEY", ""))
    parser.add_argument(
        "--app-secret", default=os.environ.get("TIKTOK_APP_SECRET", "")
    )
    parser.add_argument("--list", action="store_true")
    args = parser.parse_args(argv)

    did = False
    if args.sync_tk13:
        ensure_tk13()
        did = True
    if args.sync_tk6:
        if not args.auth_code or not args.app_key or not args.app_secret:
            raise SystemExit(
                "tk-6 需要 --auth-code --app-key --app-secret（或环境变量）"
            )
        try:
            exchange_and_register_tk6(args.auth_code, args.app_key, args.app_secret)
        except TikTokOpenAPIError as e:
            raise SystemExit(f"换 token 失败: {e}") from e
        did = True
    if args.sync_shop:
        if not args.shop_id or not args.auth_code or not args.app_key or not args.app_secret:
            raise SystemExit(
                "--sync-shop 需要 --shop-id --auth-code --app-key --app-secret"
            )
        try:
            exchange_and_register_shop(
                shop_id=args.shop_id,
                auth_code=args.auth_code,
                app_key=args.app_key,
                app_secret=args.app_secret,
                seller_name=args.seller_name or args.shop_id,
            )
        except TikTokOpenAPIError as e:
            raise SystemExit(f"换 token 失败: {e}") from e
        did = True

    if args.list or not did:
        if not did:
            ensure_tk13()
            if Shop.objects.filter(pk="tk-6").exists():
                print("[tk-6] 已存在，跳过（用 --sync-tk6 --auth-code 刷新）")
            if Shop.objects.filter(pk="tk-32").exists():
                print("[tk-32] 已存在，跳过（用 --sync-shop --shop-id tk-32 刷新）")
        list_shops()
        return

    list_shops()


if __name__ == "__main__":
    main()
