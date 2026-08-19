"""邮箱验证码。"""

from __future__ import annotations

import random
from datetime import timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone

from .models import EmailVerificationCode

CODE_TTL_MINUTES = 10


def issue_email_code(email: str, *, purpose: str = EmailVerificationCode.PURPOSE_REGISTER) -> str:
    code = f"{random.randint(0, 999999):06d}"
    EmailVerificationCode.objects.create(
        email=email.strip().lower(),
        code=code,
        purpose=purpose,
        expires_at=timezone.now() + timedelta(minutes=CODE_TTL_MINUTES),
    )
    subject = "【Alfonso】注册验证码"
    body = (
        f"您的注册验证码是：{code}\n"
        f"有效期 {CODE_TTL_MINUTES} 分钟。如非本人操作请忽略。\n"
    )
    from_email = getattr(settings, "DEFAULT_FROM_EMAIL", None) or "noreply@alfonso.local"
    send_mail(subject, body, from_email, [email], fail_silently=False)
    return code


def verify_email_code(email: str, code: str, *, purpose: str = EmailVerificationCode.PURPOSE_REGISTER) -> bool:
    email_n = email.strip().lower()
    code_n = str(code or "").strip()
    if not email_n or not code_n:
        return False
    row = (
        EmailVerificationCode.objects.filter(
            email=email_n,
            purpose=purpose,
            used=False,
            expires_at__gte=timezone.now(),
        )
        .order_by("-id")
        .first()
    )
    if row is None or row.code != code_n:
        return False
    row.used = True
    row.save(update_fields=["used"])
    return True
