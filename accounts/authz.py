"""权限辅助：会话用户、角色、可见店铺。"""

from __future__ import annotations

from functools import wraps
from typing import Any, Callable

from django.contrib.auth import get_user_model
from django.http import HttpRequest

from portal_api.responses import fail

User = get_user_model()


def get_profile(user) -> Any | None:
    if user is None or not getattr(user, "is_authenticated", False):
        return None
    return getattr(user, "operator_profile", None)


def is_super_admin(user) -> bool:
    profile = get_profile(user)
    return bool(profile and profile.is_super_admin)


def is_finance(user) -> bool:
    profile = get_profile(user)
    return bool(profile and profile.is_finance)


def can_view_all_shops(user) -> bool:
    """超管与财务可看/算全部店铺。"""
    return is_super_admin(user) or is_finance(user)


def is_approved_user(user) -> bool:
    profile = get_profile(user)
    if profile is None:
        return False
    return profile.status == profile.ST_APPROVED


def require_login(view: Callable):
    @wraps(view)
    def wrapper(request: HttpRequest, *args, **kwargs):
        if not request.user.is_authenticated:
            return fail("未登录", status=401)
        if not getattr(request.user, "is_active", False):
            return fail("账号已禁用", status=403)
        profile = get_profile(request.user)
        if profile is None or profile.status != profile.ST_APPROVED:
            return fail("账号未通过审批或无权访问", status=403)
        return view(request, *args, **kwargs)

    return wrapper


def require_super_admin(view: Callable):
    @wraps(view)
    def wrapper(request: HttpRequest, *args, **kwargs):
        if not request.user.is_authenticated:
            return fail("未登录", status=401)
        if not is_super_admin(request.user):
            return fail("需要超级管理员权限", status=403)
        return view(request, *args, **kwargs)

    return wrapper


def require_super_or_finance(view: Callable):
    """超管或财务可访问（如毛利公式调整）。"""

    @wraps(view)
    def wrapper(request: HttpRequest, *args, **kwargs):
        if not request.user.is_authenticated:
            return fail("未登录", status=401)
        if not getattr(request.user, "is_active", False):
            return fail("账号已禁用", status=403)
        profile = get_profile(request.user)
        if profile is None or profile.status != profile.ST_APPROVED:
            return fail("账号未通过审批或无权访问", status=403)
        if not (is_super_admin(request.user) or is_finance(request.user)):
            return fail("需要超级管理员或财务权限", status=403)
        return view(request, *args, **kwargs)

    return wrapper


def visible_shop_ids(user) -> list[str] | None:
    """
    返回可见 shop_id 列表。
    None 表示超级管理员 / 财务可见全部。
    """
    if can_view_all_shops(user):
        return None
    ids = list(user.shop_assignments.values_list("shop_id", flat=True))
    return [str(sid) for sid in ids]


def shop_allowed(user, shop_id: str) -> bool:
    ids = visible_shop_ids(user)
    if ids is None:
        return True
    return str(shop_id) in ids


def _effective_feishu_notify_name(profile, user) -> str:
    """飞书匹配名：显式配置优先；若等于用户名则改用显示名。"""
    stored = ((profile.feishu_notify_name if profile else "") or "").strip()
    display = ((profile.display_name if profile else "") or "").strip()
    username = (user.username if user is not None else "") or ""
    if stored and stored.casefold() != username.casefold():
        return stored
    if display:
        return display
    return stored or username


def serialize_user(user) -> dict[str, Any]:
    profile = get_profile(user)
    shop_ids = [str(sid) for sid in user.shop_assignments.values_list("shop_id", flat=True)]
    role = profile.role if profile else ""
    return {
        "id": user.id,
        "username": user.username,
        "email": user.email or "",
        "display_name": (profile.display_name if profile else "") or user.username,
        "role": role,
        "role_label": (
            dict(profile.ROLE_CHOICES).get(role, "") if profile else ""
        ),
        "operator_type": profile.operator_type if profile else "",
        "operator_type_label": (
            dict(profile.TYPE_CHOICES).get(profile.operator_type, "")
            if profile
            else ""
        ),
        "status": profile.status if profile else "",
        "is_super_admin": bool(profile and profile.is_super_admin),
        "is_finance": bool(profile and profile.is_finance),
        "can_view_all_shops": can_view_all_shops(user),
        "shop_id": shop_ids[0] if shop_ids else None,
        "shop_ids": shop_ids,
        "feishu_notify_name": _effective_feishu_notify_name(profile, user),
        "feishu_receive_ids": (profile.feishu_receive_ids if profile else "") or "",
        "feishu_receive_id_type": (
            (profile.feishu_receive_id_type if profile else "") or "open_id"
        ),
    }
