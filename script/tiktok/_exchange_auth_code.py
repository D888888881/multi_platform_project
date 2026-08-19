"""一次性：用 auth_code 换 token 并写入 tiktok_open_api_config.py（不打印完整 token）。"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import requests

from tiktok_open_api_config import TIKTOK_APP_KEY, TIKTOK_APP_SECRET, TIKTOK_AUTH_DOMAIN

CONFIG_PATH = Path(__file__).resolve().parent / "tiktok_open_api_config.py"


def exchange(auth_code: str) -> tuple[str, str]:
    resp = requests.get(
        f"{TIKTOK_AUTH_DOMAIN}/api/v2/token/get",
        params={
            "app_key": TIKTOK_APP_KEY,
            "app_secret": TIKTOK_APP_SECRET,
            "auth_code": auth_code,
            "grant_type": "authorized_code",
        },
        timeout=30,
    )
    data = resp.json()
    if data.get("code") != 0:
        raise RuntimeError(f"换 token 失败: {data.get('message')} (code={data.get('code')})")
    token_data = data["data"]
    print(
        f"授权成功: seller={token_data.get('seller_name')} "
        f"region={token_data.get('seller_base_region')}"
    )
    return token_data["access_token"], token_data["refresh_token"]


def update_config(access_token: str, refresh_token: str) -> None:
    text = CONFIG_PATH.read_text(encoding="utf-8")
    text = re.sub(
        r'TIKTOK_ACCESS_TOKEN = os\.environ\.get\("TIKTOK_ACCESS_TOKEN", ".*?"\)',
        f'TIKTOK_ACCESS_TOKEN = os.environ.get("TIKTOK_ACCESS_TOKEN", "{access_token}")',
        text,
        count=1,
    )
    text = re.sub(
        r'TIKTOK_REFRESH_TOKEN = os\.environ\.get\(\s*\n?\s*"TIKTOK_REFRESH_TOKEN",\s*\n?\s*".*?"\s*,?\s*\n?\s*\)',
        f'TIKTOK_REFRESH_TOKEN = os.environ.get(\n    "TIKTOK_REFRESH_TOKEN",\n    "{refresh_token}",\n)',
        text,
        count=1,
        flags=re.DOTALL,
    )
    CONFIG_PATH.write_text(text, encoding="utf-8")
    print(f"已更新 {CONFIG_PATH.name}（access_token / refresh_token）")


def main() -> None:
    if len(sys.argv) < 2:
        print("用法: python _exchange_auth_code.py <auth_code>")
        raise SystemExit(1)
    access, refresh = exchange(sys.argv[1].strip())
    update_config(access, refresh)


if __name__ == "__main__":
    main()
