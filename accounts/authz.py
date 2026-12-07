"""权限辅助：会话用户、角色、可见店铺。"""

from __future__ import annotations

from functools import wraps
from typing import Any, Callable

from django.contrib.auth import get_user_model
from django.http import HttpRequest

from portal_api.responses import fail

User = get_user_model()

VALID_TEAMS = frozenset({"hongge", "liping"})


def get_profile(user) -> Any | None:
    if user is None or not getattr(user, "is_authenticated", False):
        return None
    return getattr(user, "operator_profile", None)


def is_super_admin(user) -> bool:
    profile = get_profile(user)
    return bool(profile and profile.is_super_admin)


def is_team_admin(user) -> bool:
    profile = get_profile(user)
    return bool(profile and profile.is_team_admin)


def is_finance(user) -> bool:
    profile = get_profile(user)
    return bool(profile and profile.is_finance)


def can_edit_inventory(user) -> bool:
    """SKU 链接补库存 / 调零等供应链写操作。"""
    return is_super_admin(user) or is_team_admin(user)


def can_view_all_shops(user) -> bool:
    """超管与财务可看/算全部店铺；团队管理员仅本团队全部店铺（见 visible_shop_ids）。"""
    return is_super_admin(user) or is_finance(user)


def user_team(user) -> str:
    profile = get_profile(user)
    if not profile:
        return ""
    team = str(profile.team or "").strip()
    return team if team in VALID_TEAMS else ""


def team_label(team: str) -> str:
    from accounts.models import OperatorProfile

    return dict(OperatorProfile.TEAM_CHOICES).get(str(team or "").strip(), "") or ""


def effective_team_filter(user, requested_team: str = "") -> str:
    """团队管理员强制为本团队；超管/财务/运营可按请求筛选。"""
    if is_team_admin(user):
        return user_team(user)
    req = str(requested_team or "").strip()
    return req if req in VALID_TEAMS else ""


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


def require_inventory_admin(view: Callable):
    """超级管理员或团队管理员（SKU 链接库存写操作）。"""

    @wraps(view)
    def wrapper(request: HttpRequest, *args, **kwargs):
        if not request.user.is_authenticated:
            return fail("未登录", status=401)
        if not getattr(request.user, "is_active", False):
            return fail("账号已禁用", status=403)
        profile = get_profile(request.user)
        if profile is None or profile.status != profile.ST_APPROVED:
            return fail("账号未通过审批或无权访问", status=403)
        if not can_edit_inventory(request.user):
            return fail("需要超级管理员或团队管理员权限", status=403)
        return view(request, *args, **kwargs)

    return wrapper


def can_edit_profit_config(user) -> bool:
    """毛利配置页：超管 / 财务 / 团队管理员可读写。"""
    return is_super_admin(user) or is_finance(user) or is_team_admin(user)


def can_edit_operator_performance_config(user) -> bool:
    """运营业绩目标：超管 / 团队管理员（团队管理员仅本团队）。"""
    return is_super_admin(user) or is_team_admin(user)


def team_member_user_ids(user) -> set[int] | None:
    """
    团队管理员 → 本团队运营 + 管理员本人 user_id 集合。
    超管 / 财务 → None（不限制）。
    """
    if not is_team_admin(user):
        return None
    team = user_team(user)
    if not team:
        return set()
    from accounts.models import OperatorProfile

    ids = {
        int(uid)
        for uid in OperatorProfile.objects.filter(
            team=team,
            role=OperatorProfile.ROLE_OPERATOR,
            status=OperatorProfile.ST_APPROVED,
        ).values_list("user_id", flat=True)
    }
    self_id = int(getattr(user, "id", 0) or 0)
    if self_id:
        ids.add(self_id)
    return ids


def overview_visible_shop_ids(user) -> list[str] | None:
    """
    总览大盘店铺范围：超管 / 财务 / 团队管理员 → 全店（None）。
    普通运营 → 绑定店铺。
    （SKU 链接等仍用 visible_shop_ids 按团队/绑定店限制。）
    """
    if is_super_admin(user) or is_finance(user) or is_team_admin(user):
        return None
    ids = list(user.shop_assignments.values_list("shop_id", flat=True))
    return [str(sid) for sid in ids]


def require_super_or_finance(view: Callable):
    """超管或财务可访问（映射规则、卖家 SKU 映射等）。"""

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


def require_operator_performance_config_admin(view: Callable):
    """超管 / 团队管理员（运营业绩目标；团队管理员仅本团队）。"""

    @wraps(view)
    def wrapper(request: HttpRequest, *args, **kwargs):
        if not request.user.is_authenticated:
            return fail("未登录", status=401)
        if not getattr(request.user, "is_active", False):
            return fail("账号已禁用", status=403)
        profile = get_profile(request.user)
        if profile is None or profile.status != profile.ST_APPROVED:
            return fail("账号未通过审批或无权访问", status=403)
        if not can_edit_operator_performance_config(request.user):
            return fail("需要超级管理员或团队管理员权限", status=403)
        return view(request, *args, **kwargs)

    return wrapper


def require_profit_config_admin(view: Callable):
    """超管 / 财务 / 团队管理员（毛利配置读写）。"""

    @wraps(view)
    def wrapper(request: HttpRequest, *args, **kwargs):
        if not request.user.is_authenticated:
            return fail("未登录", status=401)
        if not getattr(request.user, "is_active", False):
            return fail("账号已禁用", status=403)
        profile = get_profile(request.user)
        if profile is None or profile.status != profile.ST_APPROVED:
            return fail("账号未通过审批或无权访问", status=403)
        if not can_edit_profit_config(request.user):
            return fail("需要超级管理员、财务或团队管理员权限", status=403)
        return view(request, *args, **kwargs)

    return wrapper


def visible_shop_ids(user) -> list[str] | None:
    """
    返回可见 shop_id 列表。
    None 表示超级管理员 / 财务可见全部。
    团队管理员：本团队全部启用店铺。
    普通运营：绑定店铺。
    """
    if is_super_admin(user) or is_finance(user):
        return None
    if is_team_admin(user):
        team = user_team(user)
        if not team:
            return []
        from oversell_app.models import Shop

        return [
            str(sid)
            for sid in Shop.objects.filter(enabled=True, team=team).values_list(
                "shop_id", flat=True
            )
        ]
    ids = list(user.shop_assignments.values_list("shop_id", flat=True))
    return [str(sid) for sid in ids]


def shop_allowed(user, shop_id: str) -> bool:
    ids = visible_shop_ids(user)
    if ids is None:
        return True
    return str(shop_id) in ids


def shop_in_user_team(user, shop_id: str) -> bool:
    """校验店铺是否落在用户可管理范围内。"""
    if is_super_admin(user) or is_finance(user):
        return True
    return shop_allowed(user, shop_id)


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
    team = user_team(user) if profile else ""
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
        "team": team,
        "team_label": team_label(team) if team else "",
        "status": profile.status if profile else "",
        "is_super_admin": bool(profile and profile.is_super_admin),
        "is_team_admin": is_team_admin(user),
        "is_finance": bool(profile and profile.is_finance),
        "can_view_all_shops": can_view_all_shops(user),
        "can_view_overview_all_shops": (
            is_super_admin(user) or is_finance(user) or is_team_admin(user)
        ),
        "can_edit_inventory": can_edit_inventory(user),
        "team_filter_locked": is_team_admin(user),
        "shop_id": shop_ids[0] if shop_ids else None,
        "shop_ids": shop_ids,
        "feishu_notify_name": _effective_feishu_notify_name(profile, user),
        "feishu_receive_ids": (profile.feishu_receive_ids if profile else "") or "",
        "feishu_receive_id_type": (
            (profile.feishu_receive_id_type if profile else "") or "open_id"
        ),
    }
