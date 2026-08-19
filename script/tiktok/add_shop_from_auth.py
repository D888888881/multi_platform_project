"""从 TikTok 授权回调 URL 一键添加/刷新店铺。

你只需要准备：
  1. 授权回调链接（含 app_key + code）
  2. 密钥（app_key，可与 URL 中一致）
  3. 密码（app_secret）
  4. 内部店号 shop_id（如 tk-32；新店必填，同 app_key 刷新可省略）

用法（项目根目录）::

  .\\.venv\\Scripts\\python.exe script\\tiktok\\add_shop_from_auth.py ^
    \"https://wangxian/?app_key=xxx&code=ROW_xxx&locale=zh-CN&shop_region=MX\" ^
    --key YOUR_APP_KEY ^
    --secret YOUR_APP_SECRET ^
    --shop-id tk-32

也可位置参数::

  python script/tiktok/add_shop_from_auth.py \"URL\" KEY SECRET tk-32
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

_ROOT = Path(__file__).resolve().parents[2]
_TIKTOK = Path(__file__).resolve().parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
if str(_TIKTOK) not in sys.path:
    sys.path.insert(0, str(_TIKTOK))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "multi_platform_project.settings")

import django

django.setup()

from django.utils import timezone

from oversell_app.models import Shop
from register_shop import exchange_and_register_shop, list_shops
from tiktok_open_api_client import TikTokOpenAPIClient, TikTokOpenAPIError


def parse_auth_callback(url: str) -> dict[str, str]:
    """解析授权回调 URL，取出 app_key / code / locale / shop_region。"""
    text = (url or "").strip().strip('"').strip("'")
    if not text:
        raise ValueError("授权回调 URL 为空")

    # 允许用户只贴 query 段，或整段 URL
    if "://" not in text and "?" not in text and "code=" in text:
        text = "https://local/?" + text
    elif "://" not in text and text.startswith("?"):
        text = "https://local/" + text
    elif "://" not in text and ("app_key=" in text or "code=" in text):
        text = "https://local/?" + text

    parsed = urlparse(text)
    qs = parse_qs(parsed.query, keep_blank_values=False)

    def _one(name: str) -> str:
        vals = qs.get(name) or []
        return unquote(vals[0]).strip() if vals else ""

    app_key = _one("app_key")
    code = _one("code")
    if not code:
        # 兼容偶发把整段贴成 path 的情况
        m = re.search(r"(?:^|[?&])code=([^&]+)", text)
        if m:
            code = unquote(m.group(1)).strip()
    if not app_key:
        m = re.search(r"(?:^|[?&])app_key=([^&]+)", text)
        if m:
            app_key = unquote(m.group(1)).strip()

    if not code:
        raise ValueError("URL 中未找到 code（授权码）")
    if not code.startswith("ROW_") and not code.startswith("TTP_"):
        # 不强制，仅提示
        print(f"[warn] code 前缀不像常见授权码: {code[:12]}...")

    return {
        "app_key": app_key,
        "code": code,
        "locale": _one("locale"),
        "shop_region": _one("shop_region"),
    }


def _normalize_shop_id(raw: str) -> str:
    sid = (raw or "").strip()
    if not sid:
        return ""
    # 允许用户写 TK-32 / tk-32
    if re.fullmatch(r"(?i)tk-\d+", sid):
        return sid.lower()
    return sid


def resolve_shop_id(*, app_key: str, shop_id_arg: str) -> str:
    """新店需要内部店号；同 app_key 已存在则默认刷新该店。"""
    sid = _normalize_shop_id(shop_id_arg)
    if sid:
        return sid

    existing = (
        Shop.objects.filter(app_key=app_key, platform="tiktok")
        .exclude(shop_id="default")
        .order_by("shop_id")
    )
    if existing.count() == 1:
        found = existing.first()
        assert found is not None
        print(f"[info] 未指定 shop_id，按同 app_key 刷新已有店: {found.shop_id} ({found.name})")
        return found.shop_id
    if existing.count() > 1:
        ids = ", ".join(s.shop_id for s in existing)
        raise SystemExit(
            f"同 app_key 存在多家店（{ids}），请用 --shop-id 指定要刷新哪一家"
        )

    if sys.stdin.isatty():
        entered = input("新店请输入内部店号 shop_id（如 tk-32）: ").strip()
        sid = _normalize_shop_id(entered)
        if sid:
            return sid
    raise SystemExit(
        "新店必须提供 --shop-id（如 tk-32）。示例:\n"
        "  python script/tiktok/add_shop_from_auth.py \"URL\" --key KEY --secret SECRET --shop-id tk-32"
    )


def _fill_cipher_if_needed(shop: Shop) -> Shop:
    """注册后若 cipher 为空，再拉一次授权店铺列表补全。"""
    if shop.tiktok_shop_cipher:
        return shop
    print(f"[{shop.shop_id}] cipher 为空，尝试补拉 authorized shops ...")
    client = TikTokOpenAPIClient.from_shop(shop.shop_id)
    try:
        shops = client.get_authorized_shops().get("data", {}).get("shops") or []
    except TikTokOpenAPIError as e:
        print(f"[{shop.shop_id}] WARN 补拉 cipher 失败: {e}")
        return shop
    if not shops:
        print(f"[{shop.shop_id}] WARN 未返回授权店铺，cipher 仍为空")
        return shop
    info = shops[0]
    cipher = (info.get("cipher") or "").strip()
    api_name = (info.get("name") or "").strip()
    updates: list[str] = []
    if cipher:
        shop.tiktok_shop_cipher = cipher
        updates.append("tiktok_shop_cipher")
    if api_name:
        prefix = shop.shop_id.upper() if shop.shop_id.lower().startswith("tk-") else shop.shop_id
        shop.name = f"{prefix} / {api_name}"
        updates.append("name")
    if updates:
        shop.updated_at = timezone.now()
        updates.append("updated_at")
        shop.save(update_fields=updates)
        print(f"[{shop.shop_id}] 已补全 cipher={'OK' if cipher else 'EMPTY'} name={shop.name}")
    return shop


def add_shop_from_auth(
    *,
    callback_url: str,
    app_key: str,
    app_secret: str,
    shop_id: str = "",
    seller_name: str = "",
) -> Shop:
    parsed = parse_auth_callback(callback_url)
    key = (app_key or parsed.get("app_key") or "").strip()
    secret = (app_secret or "").strip()
    code = parsed["code"]
    if not key:
        raise SystemExit("缺少 app_key（请传 --key，或确保 URL 含 app_key=）")
    if not secret:
        raise SystemExit("缺少 app_secret（--secret / 密码）")
    if parsed.get("app_key") and parsed["app_key"] != key:
        print(
            f"[warn] URL 中 app_key={parsed['app_key']} 与传入密钥={key} 不一致，以传入密钥为准"
        )

    sid = resolve_shop_id(app_key=key, shop_id_arg=shop_id)
    region = parsed.get("shop_region") or ""
    print(
        f"[add] shop_id={sid} app_key={key[:8]}... "
        f"region={region or '-'} code={code[:16]}..."
    )

    try:
        shop = exchange_and_register_shop(
            shop_id=sid,
            auth_code=code,
            app_key=key,
            app_secret=secret,
            seller_name=seller_name or sid,
        )
    except TikTokOpenAPIError as e:
        raise SystemExit(f"换 token / 注册失败: {e}") from e

    shop = _fill_cipher_if_needed(shop)
    if not shop.tiktok_shop_cipher:
        print(
            f"[{shop.shop_id}] 注意: shop_cipher 仍为空，拉单可能失败。"
            "请到 Partner Center 确认 authorization 等 scope 后重新跑本脚本。"
        )
    return shop


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="从授权回调 URL + 密钥/密码 一键添加 TikTok 店铺",
    )
    parser.add_argument(
        "url",
        nargs="?",
        default="",
        help="授权回调完整 URL（含 app_key 与 code）",
    )
    parser.add_argument(
        "positional_key",
        nargs="?",
        default="",
        help="位置参数：密钥 app_key",
    )
    parser.add_argument(
        "positional_secret",
        nargs="?",
        default="",
        help="位置参数：密码 app_secret",
    )
    parser.add_argument(
        "positional_shop_id",
        nargs="?",
        default="",
        help="位置参数：内部店号，如 tk-32",
    )
    parser.add_argument("--url", dest="url_opt", default="", help="同位置参数 url")
    parser.add_argument("--key", "--app-key", dest="app_key", default="", help="密钥 app_key")
    parser.add_argument(
        "--secret", "--app-secret", "--password", dest="app_secret", default="", help="密码 app_secret"
    )
    parser.add_argument("--shop-id", default="", help="内部店号，如 tk-32（新店必填）")
    parser.add_argument("--seller-name", default="", help="可选，店铺展示名兜底")
    args = parser.parse_args(argv)

    url = (args.url_opt or args.url or "").strip()
    key = (args.app_key or args.positional_key or "").strip()
    secret = (args.app_secret or args.positional_secret or "").strip()
    shop_id = (args.shop_id or args.positional_shop_id or "").strip()

    if not url or not secret:
        parser.print_help()
        raise SystemExit(
            "\n至少需要授权 URL 与密码。示例:\n"
            '  python script/tiktok/add_shop_from_auth.py "https://wangxian/?app_key=...&code=ROW_..." '
            "--key APP_KEY --secret APP_SECRET --shop-id tk-32"
        )

    shop = add_shop_from_auth(
        callback_url=url,
        app_key=key,
        app_secret=secret,
        shop_id=shop_id,
        seller_name=args.seller_name,
    )
    print(
        f"[done] {shop.shop_id} | {shop.name} | "
        f"enabled={shop.enabled} | cipher={'Y' if shop.tiktok_shop_cipher else 'N'}"
    )
    list_shops()


if __name__ == "__main__":
    main()
