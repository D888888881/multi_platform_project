"""图片验证码（简易折线噪声 + 字符）。"""

from __future__ import annotations

import io
import random
import string
import uuid
from typing import Tuple

from django.core.cache import cache

CAPTCHA_TTL = 5 * 60


def _rand_code(n: int = 4) -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(random.choice(alphabet) for _ in range(n))


def create_captcha() -> Tuple[str, bytes]:
    """返回 (captcha_key, png_bytes)。"""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError as exc:
        raise RuntimeError("需要安装 Pillow：pip install pillow") from exc

    code = _rand_code(4)
    key = uuid.uuid4().hex
    cache.set(f"captcha:{key}", code.upper(), timeout=CAPTCHA_TTL)

    w, h = 120, 40
    img = Image.new("RGB", (w, h), (248, 250, 252))
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("arial.ttf", 22)
    except OSError:
        font = ImageFont.load_default()

    for _ in range(6):
        draw.line(
            (
                random.randint(0, w),
                random.randint(0, h),
                random.randint(0, w),
                random.randint(0, h),
            ),
            fill=(
                random.randint(160, 210),
                random.randint(160, 210),
                random.randint(160, 210),
            ),
            width=1,
        )

    for i, ch in enumerate(code):
        draw.text(
            (12 + i * 26, random.randint(6, 12)),
            ch,
            fill=(
                random.randint(20, 80),
                random.randint(20, 80),
                random.randint(20, 100),
            ),
            font=font,
        )

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return key, buf.getvalue()


def verify_captcha(key: str, code: str) -> bool:
    if not key or not code:
        return False
    cached = cache.get(f"captcha:{key}")
    if not cached:
        return False
    ok = str(cached).upper() == str(code).strip().upper()
    if ok:
        cache.delete(f"captcha:{key}")
    return ok
