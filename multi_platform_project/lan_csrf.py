"""开发期：信任局域网私网 Origin，避免手机经 Vite 访问时 CSRF 拒请。"""

from __future__ import annotations

import re
from urllib.parse import urlparse

from django.conf import settings

_PRIVATE_HOST_RE = re.compile(
    r"^(?:"
    r"localhost|"
    r"127\.0\.0\.1|"
    r"192\.168\.\d{1,3}\.\d{1,3}|"
    r"10\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
    r"172\.(?:1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3}"
    r")$"
)


class TrustLanOriginMiddleware:
    """仅 DEBUG：把私网 Origin 动态加入 CSRF_TRUSTED_ORIGINS。"""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if getattr(settings, "DEBUG", False):
            origin = (request.META.get("HTTP_ORIGIN") or "").strip()
            if origin:
                try:
                    parsed = urlparse(origin)
                    host = (parsed.hostname or "").strip().lower()
                    if parsed.scheme in ("http", "https") and _PRIVATE_HOST_RE.match(host):
                        trusted = list(getattr(settings, "CSRF_TRUSTED_ORIGINS", []) or [])
                        if origin not in trusted:
                            trusted.append(origin)
                            settings.CSRF_TRUSTED_ORIGINS = trusted
                except Exception:
                    pass
        return self.get_response(request)
