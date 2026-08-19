"""TikTok Shop Open API 凭证（勿提交到公开仓库，可用环境变量覆盖）。"""

from __future__ import annotations

import os

TIKTOK_OPEN_API_DOMAIN = os.environ.get(
    "TIKTOK_OPEN_API_DOMAIN", "https://open-api.tiktokglobalshop.com"
)
TIKTOK_AUTH_DOMAIN = os.environ.get(
    "TIKTOK_AUTH_DOMAIN", "https://auth.tiktok-shops.com"
)

TIKTOK_APP_KEY = os.environ.get("TIKTOK_APP_KEY", "6kkjhn0i0u88d")
TIKTOK_APP_SECRET = os.environ.get(
    "TIKTOK_APP_SECRET", "01a1ee0c25bef3ca3f0a3c10d67711efb91c684c"
)

# 授权后保存；access_token 过期后用 refresh_token 刷新
TIKTOK_ACCESS_TOKEN = os.environ.get("TIKTOK_ACCESS_TOKEN", "ROW_LgeQ6QAAAADyK333zVAkyhtxn1s9DLWBR2VKyBAWSEATs3ZxnfzYQxtfbmGnOSSGmAyYMeZQQrgByKBKlPo3UXJTw2I1Co-e1NvKXuJBxTY2q7Nl5lNWCKcznbZmHjLksocLIIdr32Pg0wxeTH4X3psaDM3vOCpFgNxceCgxojciGagz10i0NcAGsP53g36XVIfxai69cvotReDccFV2Icqcj2Nv20-7")
TIKTOK_REFRESH_TOKEN = os.environ.get(
    "TIKTOK_REFRESH_TOKEN",
    "ROW_tCtzygAAAAAasKwxISElBq2KpJCZMYcX7DW_APx31b-6PvSiZF2yHKTsu11HmQQLzOBXFi37Yts",
)
TIKTOK_SHOP_CIPHER = os.environ.get("TIKTOK_SHOP_CIPHER", "")
