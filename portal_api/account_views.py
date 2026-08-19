"""认证 / 注册审批 / 店铺绑定 / 首页统计 / 今日榜单。"""

from __future__ import annotations

import base64
import json
from datetime import date, timedelta

from django.contrib.auth import authenticate, get_user_model, login, logout
from django.db.models import Count, Q, Sum
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt, ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_http_methods

from accounts.authz import (
    can_view_all_shops,
    is_finance,
    is_super_admin,
    require_login,
    require_super_admin,
    require_super_or_finance,
    serialize_user,
    visible_shop_ids,
)
from accounts.captcha_util import create_captcha, verify_captcha
from accounts.email_codes import issue_email_code, verify_email_code
from accounts.models import (
    OperatorProfile,
    ShopAssignment,
    ShopBindRequest,
)
from oversell_app.models import OrderLine, ProfitOrder, Shop
from portal_api.responses import fail, ok

User = get_user_model()

# 未付款：保留订单行，但不计入销售额 / 毛利
UNPAID_STATUSES = ("UNPAID", "ON_HOLD", "待付款", "挂起")


def _is_unpaid_status(status: str | None) -> bool:
    s = str(status or "").strip()
    if not s:
        return False
    if s in UNPAID_STATUSES:
        return True
    return s.upper() in {"UNPAID", "ON_HOLD"}


def _sum_sales_excl_unpaid():
    """聚合销售额：未付款、出库「已作废/未提交」按 0。"""
    from django.db.models import Case, FloatField, Value, When

    from . import tiktok_bridge  # noqa: F401
    from langex_pack_state import LANGEX_PACK_STATES_EXCLUDED

    return Sum(
        Case(
            When(status__in=UNPAID_STATUSES, then=Value(0.0)),
            When(langex_pack_state__in=LANGEX_PACK_STATES_EXCLUDED, then=Value(0.0)),
            default="sales",
            output_field=FloatField(),
        )
    )


def _sum_profit_excl_unpaid():
    """聚合毛利：未付款、出库「已作废/未提交」按 0。"""
    from django.db.models import Case, FloatField, Value, When

    from . import tiktok_bridge  # noqa: F401
    from langex_pack_state import LANGEX_PACK_STATES_EXCLUDED

    return Sum(
        Case(
            When(status__in=UNPAID_STATUSES, then=Value(0.0)),
            When(langex_pack_state__in=LANGEX_PACK_STATES_EXCLUDED, then=Value(0.0)),
            default="gross_profit",
            output_field=FloatField(),
        )
    )


def _money_for_display(
    status: str | None,
    sales: float,
    profit: float,
    *,
    langex_pack_state: str | None = None,
) -> tuple[float, float]:
    if _is_unpaid_status(status):
        return 0.0, 0.0
    from . import tiktok_bridge  # noqa: F401
    from langex_pack_state import is_langex_pack_counted

    if not is_langex_pack_counted(langex_pack_state):
        return 0.0, 0.0
    return float(sales or 0), float(profit or 0)


def _profit_detail_sort_spec(group_by: str, raw: str) -> tuple[str, bool]:
    """解析毛利明细 sort：-sales 降序；sales 升序。"""
    s = (raw or "").strip()
    if s.startswith("-"):
        desc, key = True, s[1:].strip()
    elif s.startswith("+"):
        desc, key = False, s[1:].strip()
    elif s:
        desc, key = False, s
    else:
        desc, key = True, ""
    shop_allowed = {"orders", "profit_orders", "sales", "gross_profit", "shop_id"}
    order_allowed = {"sales", "gross_profit", "create_date", "order_id", "shop_id"}
    allowed = shop_allowed if group_by == "shop" else order_allowed
    if key not in allowed:
        key = "sales" if group_by == "shop" else "order_id"
        desc = True
    return key, desc


def _shop_detail_sort_value(
    sid: str,
    *,
    sort_key: str,
    ol_by_shop: dict[str, int],
    profit_by_shop: dict[str, dict],
) -> float | int | str:
    pr = profit_by_shop.get(sid) or {}
    if sort_key == "orders":
        return int(ol_by_shop.get(sid) or 0)
    if sort_key == "profit_orders":
        return int(pr.get("profit_orders") or 0)
    if sort_key == "gross_profit":
        return float(pr.get("profit") or 0)
    if sort_key == "shop_id":
        return str(sid).lower()
    return float(pr.get("sales") or 0)


def _body(request) -> dict:
    try:
        return json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        return {}


@ensure_csrf_cookie
@require_GET
def auth_csrf(_request):
    return ok({"csrf": True})


@require_GET
def auth_captcha(_request):
    try:
        key, png = create_captcha()
    except Exception as e:
        return fail(f"验证码生成失败: {e}", status=500)
    b64 = base64.b64encode(png).decode("ascii")
    return ok({"captcha_key": key, "image_base64": f"data:image/png;base64,{b64}"})


@csrf_exempt
@require_http_methods(["POST"])
def auth_send_email_code(request):
    data = _body(request)
    email = str(data.get("email") or "").strip().lower()
    captcha_key = str(data.get("captcha_key") or "")
    captcha_code = str(data.get("captcha_code") or "")
    if not email or "@" not in email:
        return fail("请填写有效邮箱")
    if not verify_captcha(captcha_key, captcha_code):
        return fail("图片验证码错误或已过期")
    if User.objects.filter(email__iexact=email).exists():
        return fail("该邮箱已注册")
    try:
        issue_email_code(email)
    except Exception as e:
        return fail(f"邮件发送失败: {e}", status=500)
    return ok({"sent": True, "message": "验证码已发送到邮箱"})


@csrf_exempt
@require_http_methods(["POST"])
def auth_register(request):
    data = _body(request)
    username = str(data.get("username") or "").strip()
    password = str(data.get("password") or "")
    email = str(data.get("email") or "").strip().lower()
    display_name = str(data.get("display_name") or "").strip() or username
    operator_type = str(data.get("operator_type") or OperatorProfile.TYPE_GENERAL)
    email_code = str(data.get("email_code") or "").strip()
    captcha_key = str(data.get("captcha_key") or "")
    captcha_code = str(data.get("captcha_code") or "")

    valid_types = {c[0] for c in OperatorProfile.TYPE_CHOICES}
    if operator_type not in valid_types:
        return fail("无效的账号类型")
    if not username or len(username) < 3:
        return fail("用户名至少 3 位")
    if not password or len(password) < 6:
        return fail("密码至少 6 位")
    if not email or "@" not in email:
        return fail("请填写有效邮箱")
    if not verify_captcha(captcha_key, captcha_code):
        return fail("图片验证码错误或已过期")
    if not verify_email_code(email, email_code):
        return fail("邮箱验证码错误或已过期")
    if User.objects.filter(username__iexact=username).exists():
        return fail("用户名已存在")
    if User.objects.filter(email__iexact=email).exists():
        return fail("邮箱已注册")

    # 财务类型：角色为 finance；其余为运营
    if operator_type == OperatorProfile.TYPE_FINANCE:
        role = OperatorProfile.ROLE_FINANCE
    else:
        role = OperatorProfile.ROLE_OPERATOR

    user = User.objects.create_user(
        username=username,
        email=email,
        password=password,
    )
    # 兼容 last_login NOT NULL 的库表
    user.is_active = False
    user.last_login = timezone.now()
    user.save(update_fields=["is_active", "last_login"])
    OperatorProfile.objects.create(
        user=user,
        role=role,
        operator_type=operator_type,
        status=OperatorProfile.ST_PENDING,
        display_name=display_name,
        updated_at=timezone.now(),
    )
    return ok(
        {
            "pending": True,
            "message": "注册已提交，请等待超级管理员审批通过后再登录",
        }
    )


@csrf_exempt
@require_http_methods(["POST"])
def auth_login(request):
    data = _body(request)
    username = str(data.get("username") or "").strip()
    password = str(data.get("password") or "")
    captcha_key = str(data.get("captcha_key") or "")
    captcha_code = str(data.get("captcha_code") or "")
    if not username or not password:
        return fail("请输入用户名和密码")
    if not verify_captcha(captcha_key, captcha_code):
        return fail("图片验证码错误或已过期")

    user = authenticate(request, username=username, password=password)
    if user is None:
        # 也可能是未激活：区分提示
        raw = User.objects.filter(username__iexact=username).first()
        if raw is not None:
            profile = getattr(raw, "operator_profile", None)
            if profile and profile.status == OperatorProfile.ST_PENDING:
                return fail("账号待超级管理员审批，暂不可登录")
            if profile and profile.status == OperatorProfile.ST_REJECTED:
                return fail(f"注册已被拒绝：{profile.reject_reason or '无理由'}")
            if not raw.is_active:
                if profile and profile.status == OperatorProfile.ST_APPROVED:
                    return fail("账号已禁用，请联系管理员")
                return fail("账号未激活")
        return fail("用户名或密码错误")

    profile = getattr(user, "operator_profile", None)
    if profile is None:
        return fail("账号缺少运营档案，请联系管理员")
    if profile.status != OperatorProfile.ST_APPROVED:
        return fail("账号未通过审批")

    login(request, user)
    return ok({"user": serialize_user(user)})


@csrf_exempt
@require_http_methods(["POST"])
def auth_logout(request):
    logout(request)
    return ok({"logged_out": True})


@require_GET
def auth_me(request):
    if not request.user.is_authenticated:
        return fail("未登录", status=401)
    profile = getattr(request.user, "operator_profile", None)
    if profile is None or profile.status != OperatorProfile.ST_APPROVED:
        return fail("账号未通过审批", status=403)
    return ok({"user": serialize_user(request.user)})


@csrf_exempt
@require_http_methods(["POST", "PATCH"])
@require_login
def auth_profile_update(request):
    """个人中心：更新显示名、邮箱、飞书接收人。"""
    from django.utils import timezone

    body = _body(request)
    profile = getattr(request.user, "operator_profile", None)
    if profile is None:
        return fail("无运营档案", status=400)

    update_fields: list[str] = []
    if "display_name" in body:
        name = str(body.get("display_name") or "").strip()[:64]
        if not name:
            return fail("显示名不能为空")
        profile.display_name = name
        update_fields.append("display_name")

    if "email" in body:
        email = str(body.get("email") or "").strip()[:254]
        request.user.email = email
        request.user.save(update_fields=["email"])

    if "feishu_notify_name" in body:
        name = str(body.get("feishu_notify_name") or "").strip()[:64]
        # 空则存空，序列化时回退 username
        profile.feishu_notify_name = name
        update_fields.append("feishu_notify_name")

    if "feishu_receive_ids" in body:
        raw = str(body.get("feishu_receive_ids") or "")
        parts: list[str] = []
        seen: set[str] = set()
        for chunk in raw.replace("\n", ",").replace(";", ",").split(","):
            s = chunk.strip()
            if not s or s in seen:
                continue
            seen.add(s)
            parts.append(s)
        profile.feishu_receive_ids = "\n".join(parts)
        update_fields.append("feishu_receive_ids")

    if "feishu_receive_id_type" in body:
        id_type = str(body.get("feishu_receive_id_type") or "open_id").strip()
        if id_type not in {"open_id", "user_id", "email"}:
            return fail("飞书接收人 ID 类型须为 open_id / user_id / email")
        profile.feishu_receive_id_type = id_type
        update_fields.append("feishu_receive_id_type")

    if update_fields:
        profile.updated_at = timezone.now()
        update_fields.append("updated_at")
        profile.save(update_fields=update_fields)

    return ok({"user": serialize_user(request.user)})


@require_GET
@require_super_admin
def auth_pending_registrations(_request):
    qs = (
        OperatorProfile.objects.filter(status=OperatorProfile.ST_PENDING)
        .select_related("user")
        .order_by("id")
    )
    items = [
        {
            "user_id": p.user_id,
            "username": p.user.username,
            "email": p.user.email,
            "display_name": p.display_name,
            "operator_type": p.operator_type,
            "operator_type_label": dict(OperatorProfile.TYPE_CHOICES).get(
                p.operator_type, ""
            ),
            "role": p.role,
            "role_label": dict(OperatorProfile.ROLE_CHOICES).get(p.role, ""),
            "created_at": p.created_at.isoformat() if p.created_at else None,
        }
        for p in qs
    ]
    return ok({"items": items, "total": len(items)})


@require_GET
@require_super_admin
def auth_registration_history(request):
    """注册审批记录（已通过 / 已拒绝）。"""
    try:
        limit = min(max(int(request.GET.get("limit") or 50), 1), 200)
    except ValueError:
        return fail("limit must be an integer", status=400)
    qs = (
        OperatorProfile.objects.filter(
            status__in=(OperatorProfile.ST_APPROVED, OperatorProfile.ST_REJECTED)
        )
        .exclude(reviewed_at__isnull=True)
        .select_related("user", "reviewed_by")
        .order_by("-reviewed_at", "-id")[:limit]
    )
    items = []
    for p in qs:
        reviewer = p.reviewed_by
        items.append(
            {
                "user_id": p.user_id,
                "username": p.user.username,
                "email": p.user.email,
                "display_name": p.display_name or p.user.username,
                "operator_type": p.operator_type,
                "operator_type_label": dict(OperatorProfile.TYPE_CHOICES).get(
                    p.operator_type, ""
                ),
                "status": p.status,
                "status_label": dict(OperatorProfile.STATUS_CHOICES).get(p.status, ""),
                "reject_reason": p.reject_reason,
                "reviewed_by": (
                    getattr(getattr(reviewer, "operator_profile", None), "display_name", None)
                    or (reviewer.username if reviewer else "")
                ),
                "reviewed_at": p.reviewed_at.isoformat() if p.reviewed_at else None,
                "created_at": p.created_at.isoformat() if p.created_at else None,
            }
        )
    return ok({"items": items, "total": len(items)})


@require_GET
@require_super_admin
def auth_users_list(_request):
    """用户管理列表（超管）。"""
    qs = (
        OperatorProfile.objects.select_related("user")
        .all()
        .order_by("-created_at", "id")
    )
    items = []
    for p in qs:
        u = p.user
        shop_ids = list(
            ShopAssignment.objects.filter(user=u).values_list("shop_id", flat=True)
        )
        items.append(
            {
                "user_id": u.id,
                "username": u.username,
                "email": u.email or "",
                "display_name": p.display_name or u.username,
                "role": p.role,
                "role_label": dict(OperatorProfile.ROLE_CHOICES).get(p.role, ""),
                "operator_type": p.operator_type,
                "operator_type_label": dict(OperatorProfile.TYPE_CHOICES).get(
                    p.operator_type, ""
                ),
                "status": p.status,
                "status_label": dict(OperatorProfile.STATUS_CHOICES).get(p.status, ""),
                "is_active": bool(u.is_active),
                "is_super_admin": bool(p.is_super_admin),
                "shop_ids": [str(x) for x in shop_ids],
                "shop_count": len(shop_ids),
                "created_at": p.created_at.isoformat() if p.created_at else None,
                "last_login": u.last_login.isoformat() if u.last_login else None,
            }
        )
    return ok({"items": items, "total": len(items)})


@csrf_exempt
@require_http_methods(["POST"])
@require_super_admin
def auth_user_set_active(request, user_id: int):
    """启用 / 禁用用户。"""
    data = _body(request)
    if "is_active" not in data:
        return fail("is_active required", status=400)
    want_active = bool(data.get("is_active"))
    if user_id == request.user.id:
        return fail("不能禁用或操作自己的账号", status=400)

    profile = (
        OperatorProfile.objects.select_related("user").filter(user_id=user_id).first()
    )
    if profile is None:
        return fail("用户不存在", status=404)
    if profile.is_super_admin:
        return fail("不能禁用超级管理员", status=400)
    if want_active and profile.status != OperatorProfile.ST_APPROVED:
        return fail("仅已通过审批的用户可以启用", status=400)

    profile.user.is_active = want_active
    profile.user.save(update_fields=["is_active"])
    profile.updated_at = timezone.now()
    profile.save(update_fields=["updated_at"])
    return ok(
        {
            "user_id": user_id,
            "is_active": bool(profile.user.is_active),
            "status": profile.status,
        }
    )


@csrf_exempt
@require_http_methods(["POST"])
@require_super_admin
def auth_user_delete(request, user_id: int):
    """删除用户（级联删除运营档案与店铺绑定）。"""
    if user_id == request.user.id:
        return fail("不能删除自己的账号", status=400)
    profile = (
        OperatorProfile.objects.select_related("user").filter(user_id=user_id).first()
    )
    if profile is None:
        user = User.objects.filter(pk=user_id).first()
        if user is None:
            return fail("用户不存在", status=404)
        if user.is_superuser:
            return fail("不能删除系统超管", status=400)
        username = user.username
        user.delete()
        return ok({"deleted": True, "user_id": user_id, "username": username})

    if profile.is_super_admin:
        return fail("不能删除超级管理员", status=400)
    username = profile.user.username
    profile.user.delete()
    return ok({"deleted": True, "user_id": user_id, "username": username})


@csrf_exempt
@require_http_methods(["POST"])
@require_super_admin
def auth_review_registration(request, user_id: int):
    data = _body(request)
    approve = bool(data.get("approve"))
    reason = str(data.get("reason") or "").strip()
    profile = (
        OperatorProfile.objects.select_related("user").filter(user_id=user_id).first()
    )
    if profile is None:
        return fail("用户不存在", status=404)
    if profile.status != OperatorProfile.ST_PENDING:
        return fail("该申请已处理")

    profile.reviewed_by = request.user
    profile.reviewed_at = timezone.now()
    profile.updated_at = timezone.now()
    if approve:
        profile.status = OperatorProfile.ST_APPROVED
        profile.reject_reason = ""
        profile.user.is_active = True
        profile.user.save(update_fields=["is_active"])
    else:
        profile.status = OperatorProfile.ST_REJECTED
        profile.reject_reason = reason or "未通过"
    profile.save()
    return ok({"user": serialize_user(profile.user), "status": profile.status})


@require_GET
@require_login
def auth_pending_counts(request):
    """待办数量：注册审批、店铺绑定申请（超管）。"""
    reg = 0
    shop = 0
    if is_super_admin(request.user):
        reg = OperatorProfile.objects.filter(status=OperatorProfile.ST_PENDING).count()
        shop = ShopBindRequest.objects.filter(status=ShopBindRequest.ST_PENDING).count()
    return ok({"pending_registrations": reg, "pending_shop_binds": shop})


# ---------- 店铺管理 / 绑定 ----------


def _shop_bind_status(shop_id: str) -> dict:
    asg = ShopAssignment.objects.filter(shop_id=shop_id).select_related("user").first()
    pending = (
        ShopBindRequest.objects.filter(shop_id=shop_id, status=ShopBindRequest.ST_PENDING)
        .order_by("-id")
        .first()
    )
    if asg:
        status = "bound"
        operator = {
            "user_id": asg.user_id,
            "username": asg.user.username,
            "display_name": getattr(asg.user, "operator_profile", None)
            and asg.user.operator_profile.display_name
            or asg.user.username,
        }
    else:
        status = "unbound"
        operator = None
    pending_info = None
    if pending:
        pending_info = {
            "id": pending.id,
            "action": pending.action,
            "user_id": pending.user_id,
            "username": pending.user.username,
            "created_at": pending.created_at.isoformat() if pending.created_at else None,
        }
        if pending.action == ShopBindRequest.ACTION_BIND:
            status = "pending_bind"
        elif pending.action == ShopBindRequest.ACTION_UNBIND:
            status = "pending_unbind"
    return {"bind_status": status, "operator": operator, "pending": pending_info}


def _shop_finance_fields(s: Shop) -> dict:
    exempt = s.is_commission_exempt()
    return {
        "team": s.team or "",
        "team_label": s.team_label(),
        "shop_commission_rate": float(s.shop_commission_rate or 0),
        "effective_shop_commission_rate": float(s.effective_shop_commission_rate()),
        "commission_exempt": exempt,
        "need_account_fee": bool(s.need_account_fee),
        "account_fee_cny": float(s.account_fee_cny or 0),
        "registered_at": s.registered_at.isoformat() if s.registered_at else None,
        "can_edit_finance_fields": False,  # filled per-request
    }


@require_GET
@require_login
def shops_manage_list(request):
    """店铺管理列表：运营看未绑定+自己的；超管/财务看全部。"""
    status_f = (request.GET.get("status") or "").strip()  # unbound/bound/pending_bind/...
    team_f = (request.GET.get("team") or "").strip()
    q = (request.GET.get("q") or "").strip()
    try:
        page = max(int(request.GET.get("page") or 1), 1)
    except ValueError:
        return fail("page must be int", status=400)
    try:
        page_size = min(max(int(request.GET.get("page_size") or 20), 1), 100)
    except ValueError:
        return fail("page_size must be int", status=400)

    qs = Shop.objects.filter(enabled=True).order_by("shop_id")
    if q:
        qs = qs.filter(Q(shop_id__icontains=q) | Q(name__icontains=q))
    if team_f in {Shop.TEAM_HONGGE, Shop.TEAM_LIPING}:
        qs = qs.filter(team=team_f)

    my_shop_ids = list(
        ShopAssignment.objects.filter(user=request.user).values_list("shop_id", flat=True)
    )
    view_all = can_view_all_shops(request.user)
    can_edit = is_super_admin(request.user) or is_finance(request.user)

    items_all = []
    for s in qs:
        meta = _shop_bind_status(s.shop_id)
        row = {
            "shop_id": s.shop_id,
            "name": s.name or s.shop_id,
            "platform": s.platform,
            "enabled": s.enabled,
            **meta,
            **_shop_finance_fields(s),
            "can_edit_finance_fields": can_edit,
        }
        if not view_all:
            # 运营：未绑定 / 待审绑定 / 自己的店
            if row["bind_status"] == "bound" and s.shop_id not in my_shop_ids:
                continue
            if row["bind_status"] == "pending_unbind" and s.shop_id not in my_shop_ids:
                if row.get("operator") and row["operator"]["user_id"] != request.user.id:
                    continue
        if status_f and row["bind_status"] != status_f:
            continue
        items_all.append(row)

    total = len(items_all)
    start = (page - 1) * page_size
    page_items = items_all[start : start + page_size]
    return ok(
        {
            "items": page_items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "my_shop_ids": my_shop_ids,
            "is_super_admin": is_super_admin(request.user),
            "can_edit_finance_fields": can_edit,
            "team_options": [
                {"value": Shop.TEAM_HONGGE, "label": "红哥团队"},
                {"value": Shop.TEAM_LIPING, "label": "李平团队"},
            ],
        }
    )


@csrf_exempt
@require_http_methods(["POST"])
@require_super_or_finance
def shops_update_finance(request):
    """
    超管/财务更新店铺经营字段：团队、店铺佣金、账号费用、注册时间。
    body: shop_id + 可选字段
    """
    data = _body(request)
    shop_id = str(data.get("shop_id") or "").strip()
    if not shop_id:
        return fail("需要 shop_id")
    shop = Shop.objects.filter(pk=shop_id).first()
    if shop is None:
        return fail("店铺不存在", status=404)

    updated: list[str] = []
    if "team" in data:
        team = str(data.get("team") or "").strip()
        if team and team not in {Shop.TEAM_HONGGE, Shop.TEAM_LIPING}:
            return fail("团队须为 hongge / liping 或留空")
        shop.team = team
        updated.append("team")

    if "shop_commission_rate" in data:
        try:
            rate = float(data.get("shop_commission_rate"))
        except (TypeError, ValueError):
            return fail("店铺佣金须为数字（如 0.06）")
        if not (0 <= rate <= 1):
            return fail("店铺佣金应在 0～1 之间（6% 填 0.06）")
        shop.shop_commission_rate = rate
        updated.append("shop_commission_rate")

    if "need_account_fee" in data:
        shop.need_account_fee = bool(data.get("need_account_fee"))
        updated.append("need_account_fee")

    if "account_fee_cny" in data:
        try:
            fee = float(data.get("account_fee_cny"))
        except (TypeError, ValueError):
            return fail("账号费用金额须为数字")
        if fee < 0:
            return fail("账号费用不能为负")
        shop.account_fee_cny = fee
        updated.append("account_fee_cny")

    if "registered_at" in data:
        raw = data.get("registered_at")
        if raw in (None, ""):
            shop.registered_at = None
        else:
            try:
                shop.registered_at = date.fromisoformat(str(raw)[:10])
            except ValueError:
                return fail("注册时间须为 YYYY-MM-DD")
        updated.append("registered_at")

    if not updated:
        return fail("未提供可更新字段")

    shop.updated_at = timezone.now()
    shop.save()
    return ok(
        {
            "shop_id": shop.shop_id,
            **_shop_finance_fields(shop),
            "can_edit_finance_fields": True,
            "updated_fields": updated,
            "message": "已保存店铺经营配置",
        }
    )


@csrf_exempt
@require_http_methods(["POST"])
@require_login
def shops_bind_request(request):
    """运营申请绑定/解绑。"""
    data = _body(request)
    shop_id = str(data.get("shop_id") or "").strip()
    action = str(data.get("action") or "").strip()
    reason = str(data.get("reason") or "").strip()
    if action not in {ShopBindRequest.ACTION_BIND, ShopBindRequest.ACTION_UNBIND}:
        return fail("action 必须是 bind 或 unbind")
    shop = Shop.objects.filter(pk=shop_id, enabled=True).first()
    if shop is None:
        return fail("店铺不存在", status=404)

    if ShopBindRequest.objects.filter(
        shop_id=shop_id, status=ShopBindRequest.ST_PENDING
    ).exists():
        return fail("该店铺已有待审批申请")

    asg = ShopAssignment.objects.filter(shop_id=shop_id).first()

    if action == ShopBindRequest.ACTION_BIND:
        if asg is not None:
            return fail("店铺已被绑定")
    else:
        if asg is None or asg.user_id != request.user.id:
            return fail("只能申请解绑自己绑定的店铺")

    req = ShopBindRequest.objects.create(
        shop_id=shop_id,
        user=request.user,
        action=action,
        reason=reason,
        status=ShopBindRequest.ST_PENDING,
        updated_at=timezone.now(),
    )
    return ok({"id": req.id, "status": req.status, "message": "已提交申请，等待管理员审批"})


@csrf_exempt
@require_http_methods(["POST"])
@require_super_admin
def shops_bind_review(request, request_id: int):
    data = _body(request)
    approve = bool(data.get("approve"))
    note = str(data.get("note") or "").strip()
    req = (
        ShopBindRequest.objects.select_related("user")
        .filter(pk=request_id)
        .first()
    )
    if req is None:
        return fail("申请不存在", status=404)
    if req.status != ShopBindRequest.ST_PENDING:
        return fail("申请已处理")

    req.reviewed_by = request.user
    req.reviewed_at = timezone.now()
    req.review_note = note
    req.updated_at = timezone.now()

    if not approve:
        req.status = ShopBindRequest.ST_REJECTED
        req.save()
        return ok({"status": req.status})

    if req.action == ShopBindRequest.ACTION_BIND:
        if ShopAssignment.objects.filter(shop_id=req.shop_id).exists():
            req.status = ShopBindRequest.ST_REJECTED
            req.review_note = "店铺已被他人绑定"
            req.save()
            return fail("店铺已被绑定")
        ShopAssignment.objects.create(
            shop_id=req.shop_id,
            user=req.user,
            assigned_by=request.user,
            note=note or "审批通过绑定",
            updated_at=timezone.now(),
        )
    else:
        deleted, _ = ShopAssignment.objects.filter(
            shop_id=req.shop_id, user=req.user
        ).delete()
        if not deleted:
            req.status = ShopBindRequest.ST_REJECTED
            req.review_note = "绑定关系不存在"
            req.save()
            return fail("绑定关系不存在")

    req.status = ShopBindRequest.ST_APPROVED
    req.save()
    return ok({"status": req.status})


@csrf_exempt
@require_http_methods(["POST"])
@require_super_admin
def shops_admin_assign(request):
    """超管主动分配店铺给运营。"""
    data = _body(request)
    shop_id = str(data.get("shop_id") or "").strip()
    user_id = data.get("user_id")
    note = str(data.get("note") or "").strip()
    if not shop_id or not user_id:
        return fail("需要 shop_id 与 user_id")
    shop = Shop.objects.filter(pk=shop_id, enabled=True).first()
    if shop is None:
        return fail("店铺不存在", status=404)
    user = User.objects.filter(pk=user_id).select_related("operator_profile").first()
    if user is None:
        return fail("用户不存在", status=404)
    profile = getattr(user, "operator_profile", None)
    if profile is None or profile.status != OperatorProfile.ST_APPROVED:
        return fail("只能分配给已审批通过的运营")

    # 取消相关 pending；若店已绑定他人则先解绑再分配
    ShopBindRequest.objects.filter(
        shop_id=shop_id, status=ShopBindRequest.ST_PENDING
    ).update(status=ShopBindRequest.ST_CANCELLED, updated_at=timezone.now())
    ShopAssignment.objects.filter(shop_id=shop_id).exclude(user=user).delete()

    obj, _ = ShopAssignment.objects.update_or_create(
        shop_id=shop_id,
        defaults={
            "user": user,
            "assigned_by": request.user,
            "note": note or "管理员分配",
            "updated_at": timezone.now(),
        },
    )
    return ok({"shop_id": obj.shop_id, "user_id": obj.user_id})


@csrf_exempt
@require_http_methods(["POST"])
@require_super_admin
def shops_admin_unbind(request):
    data = _body(request)
    shop_id = str(data.get("shop_id") or "").strip()
    if not shop_id:
        return fail("需要 shop_id")
    n, _ = ShopAssignment.objects.filter(shop_id=shop_id).delete()
    ShopBindRequest.objects.filter(
        shop_id=shop_id, status=ShopBindRequest.ST_PENDING
    ).update(status=ShopBindRequest.ST_CANCELLED, updated_at=timezone.now())
    if not n:
        return fail("该店铺当前未绑定")
    return ok({"unbound": True, "shop_id": shop_id})


@require_GET
@require_super_admin
def shops_operators_list(_request):
    qs = (
        OperatorProfile.objects.filter(
            status=OperatorProfile.ST_APPROVED,
            role=OperatorProfile.ROLE_OPERATOR,
        )
        .select_related("user")
        .order_by("user__username")
    )
    items = []
    for p in qs:
        shop_ids = [
            str(sid)
            for sid in ShopAssignment.objects.filter(user=p.user).values_list(
                "shop_id", flat=True
            )
        ]
        items.append(
            {
                "user_id": p.user_id,
                "username": p.user.username,
                "display_name": p.display_name or p.user.username,
                "operator_type": p.operator_type,
                "shop_ids": shop_ids,
                "shop_id": shop_ids[0] if shop_ids else None,
            }
        )
    return ok({"items": items})


# ---------- 首页店铺数据 / 今日榜单 ----------


def _mexico_today_str() -> str:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    return datetime.now(ZoneInfo("America/Mexico_City")).date().isoformat()


def _mexico_today_date() -> date:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    return datetime.now(ZoneInfo("America/Mexico_City")).date()


def _today_str() -> str:
    return _mexico_today_str()


def _shop_day_stats(shop_id: str, day: str) -> dict:
    """单店今日统计（兼容）；批量场景请用 _shop_day_stats_batch。"""
    return _shop_day_stats_batch([shop_id], day).get(
        str(shop_id),
        {
            "orders": 0,
            "sales": 0.0,
            "profit": 0.0,
            "profit_ready": False,
            "sales_source": "none",
        },
    )


def _shop_day_stats_batch(shop_ids: list[str], day: str) -> dict[str, dict]:
    """
    批量今日统计：订单数来自 OrderLine 去重；销售额/毛利来自 ProfitOrder。
    一次 OrderLine + 一次 ProfitOrder，避免按店 N+1。
    """
    ids = [str(s) for s in shop_ids if s]
    empty = {
        "orders": 0,
        "sales": 0.0,
        "profit": 0.0,
        "profit_ready": False,
        "sales_source": "none",
    }
    out: dict[str, dict] = {sid: dict(empty) for sid in ids}
    if not ids:
        return out

    cancelled = ("CANCELLED", "已取消")
    for row in (
        OrderLine.objects.filter(shop_id__in=ids, create_date=day)
        .exclude(status__in=cancelled)
        .values("shop_id")
        .annotate(orders=Count("order_id", distinct=True))
    ):
        sid = str(row["shop_id"])
        if sid in out:
            out[sid]["orders"] = int(row["orders"] or 0)

    for row in (
        ProfitOrder.objects.filter(shop_id__in=ids, create_date=day)
        .values("shop_id")
        .annotate(
            sales=_sum_sales_excl_unpaid(),
            profit=_sum_profit_excl_unpaid(),
            orders=Count("id"),
        )
    ):
        sid = str(row["shop_id"])
        if sid not in out:
            continue
        profit_rows = int(row["orders"] or 0)
        if profit_rows > 0:
            out[sid].update(
                {
                    "sales": float(row["sales"] or 0),
                    "profit": float(row["profit"] or 0),
                    "profit_ready": True,
                    "sales_source": "profit",
                }
            )
    return out


def _profit_range_by_shop_batch(
    shop_ids: list[str], start: str, end: str
) -> dict[str, dict]:
    """批量区间毛利聚合：shop_id → {orders, sales, profit}。"""
    ids = [str(s) for s in shop_ids if s]
    out: dict[str, dict] = {
        sid: {"orders": 0, "sales": 0.0, "profit": 0.0} for sid in ids
    }
    if not ids:
        return out
    for row in (
        ProfitOrder.objects.filter(
            shop_id__in=ids, create_date__gte=start, create_date__lte=end
        )
        .values("shop_id")
        .annotate(
            sales=_sum_sales_excl_unpaid(),
            profit=_sum_profit_excl_unpaid(),
            orders=Count("id"),
        )
    ):
        sid = str(row["shop_id"])
        if sid not in out:
            continue
        out[sid] = {
            "orders": int(row["orders"] or 0),
            "sales": float(row["sales"] or 0),
            "profit": float(row["profit"] or 0),
        }
    return out


def _operator_by_shop_map(
    shop_ids: list[str] | None = None,
) -> dict[str, dict]:
    """
    shop_id → {user_id, display_name, username, operator_type, operator_type_label}
    同一店多绑定取第一条（与原先 .first() 一致）。
    """
    qs = ShopAssignment.objects.select_related("user", "user__operator_profile")
    if shop_ids is not None:
        qs = qs.filter(shop_id__in=shop_ids)
    out: dict[str, dict] = {}
    for asg in qs:
        sid = str(asg.shop_id)
        if sid in out:
            continue
        profile = getattr(asg.user, "operator_profile", None)
        op_type = profile.operator_type if profile else ""
        display_name = (profile.display_name if profile else "") or asg.user.username
        out[sid] = {
            "user_id": int(asg.user_id),
            "display_name": display_name or "—",
            "username": asg.user.username,
            "operator_type": op_type,
            "operator_type_label": (
                dict(OperatorProfile.TYPE_CHOICES).get(op_type, "") if profile else ""
            ),
        }
    return out


def _daily_trend_for_shops(shop_ids: list[str], start: str, end: str) -> list[dict]:
    """按 create_date 汇总可见店铺毛利；缺日补 0。

    shop_ids 为空列表时返回全 0（不回落成全店数据）。
    """
    from datetime import datetime as dt

    start_d = dt.strptime(start, "%Y-%m-%d").date()
    end_d = dt.strptime(end, "%Y-%m-%d").date()

    def _empty_days() -> list[dict]:
        out: list[dict] = []
        cur = start_d
        while cur <= end_d:
            out.append(
                {"date": cur.isoformat(), "sales": 0.0, "profit": 0.0, "orders": 0}
            )
            cur += timedelta(days=1)
        return out

    if not shop_ids:
        return _empty_days()

    by_day: dict[str, dict] = {}
    qs = ProfitOrder.objects.filter(
        shop_id__in=shop_ids,
        create_date__gte=start,
        create_date__lte=end,
    )
    for row in (
        qs.values("create_date")
        .annotate(
            sales=_sum_sales_excl_unpaid(),
            profit=_sum_profit_excl_unpaid(),
            orders=Count("id"),
        )
        .order_by("create_date")
    ):
        raw = row["create_date"]
        if hasattr(raw, "isoformat"):
            d = raw.isoformat()[:10]
        else:
            d = str(raw or "")[:10]
        if not d:
            continue
        by_day[d] = {
            "date": d,
            "sales": round(float(row["sales"] or 0), 2),
            "profit": round(float(row["profit"] or 0), 2),
            "orders": int(row["orders"] or 0),
        }

    out: list[dict] = []
    cur = start_d
    while cur <= end_d:
        key = cur.isoformat()
        out.append(
            by_day.get(
                key,
                {"date": key, "sales": 0.0, "profit": 0.0, "orders": 0},
            )
        )
        cur += timedelta(days=1)
    return out


@require_GET
@require_login
def home_shop_stats(request):
    """首页：关联店铺（或全店）今日/近7天经营表 + 按日趋势。"""
    today_d = _mexico_today_date()
    today = today_d.isoformat()
    start_7 = (today_d - timedelta(days=6)).isoformat()
    # 近 30 日（含今天）：供首页「月趋势」；前端可切半月（近 15 日）
    start_30 = (today_d - timedelta(days=29)).isoformat()
    shop_ids = visible_shop_ids(request.user)
    shops_qs = Shop.objects.filter(enabled=True)
    if shop_ids is not None:
        shops_qs = shops_qs.filter(shop_id__in=shop_ids)

    shop_list = list(shops_qs.order_by("shop_id"))
    visible_ids = [s.shop_id for s in shop_list]

    day_stats = _shop_day_stats_batch(visible_ids, today)
    d7_stats = _profit_range_by_shop_batch(visible_ids, start_7, today)
    op_by_shop = _operator_by_shop_map(visible_ids)

    rows = []
    operators_map: dict[int, dict] = {}
    for s in shop_list:
        sid = s.shop_id
        today_stats = day_stats.get(sid) or {}
        profit_7 = d7_stats.get(sid) or {}
        op = op_by_shop.get(sid)
        op_uid = int(op["user_id"]) if op else None
        op_name = op["display_name"] if op else "—"
        if op and op_uid is not None and op_uid not in operators_map:
            operators_map[op_uid] = {
                "user_id": op_uid,
                "display_name": op_name,
                "username": op["username"],
            }
        rows.append(
            {
                "shop_id": sid,
                "shop_name": s.name or sid,
                "operator": op_name,
                "operator_user_id": op_uid,
                "today_orders": int(today_stats.get("orders") or 0),
                "today_sales": round(float(today_stats.get("sales") or 0), 2),
                "today_profit": round(float(today_stats.get("profit") or 0), 2),
                "profit_ready": bool(today_stats.get("profit_ready")),
                "sales_source": today_stats.get("sales_source") or "none",
                "d7_orders": int(profit_7.get("orders") or 0),
                "d7_sales": round(float(profit_7.get("sales") or 0), 2),
                "d7_profit": round(float(profit_7.get("profit") or 0), 2),
            }
        )

    totals = {
        "today_sales": round(sum(r["today_sales"] for r in rows), 2),
        "today_profit": round(sum(r["today_profit"] for r in rows), 2),
        "today_orders": sum(r["today_orders"] for r in rows),
    }
    # 近7日 / 近30日趋势：历史日只读毛利表；「今天」与上方 KPI / 柱状图同口径
    live_today_pt = {
        "date": today,
        "sales": totals["today_sales"],
        "profit": totals["today_profit"],
        "orders": totals["today_orders"],
    }
    yesterday = (today_d - timedelta(days=1)).isoformat()

    if start_7 < today:
        daily_trend = _daily_trend_for_shops(visible_ids, start_7, yesterday)
    else:
        daily_trend = []
    daily_trend = [
        p for p in daily_trend if str(p.get("date") or "")[:10] != today
    ]
    daily_trend.append(dict(live_today_pt))

    if start_30 < today:
        monthly_trend = _daily_trend_for_shops(visible_ids, start_30, yesterday)
    else:
        monthly_trend = []
    monthly_trend = [
        p for p in monthly_trend if str(p.get("date") or "")[:10] != today
    ]
    monthly_trend.append(dict(live_today_pt))

    operators = sorted(
        operators_map.values(),
        key=lambda x: (x["display_name"] or x["username"] or "").lower(),
    )

    return ok(
        {
            "date": today,
            "is_super_admin": is_super_admin(request.user),
            "items": rows,
            "operators": operators,
            "daily_trend": daily_trend,
            "monthly_trend": monthly_trend,
            "totals": totals,
        }
    )


@require_GET
@require_login
def home_profit_detail(request):
    """首页毛利明细：订单口径与首页 KPI 一致（OrderLine 去重，排除取消）。

    销售/毛利仍取 ProfitOrder（已核算）；未核算订单销售/毛利显示为 0。
    """
    today = _mexico_today_str()
    start = (request.GET.get("start") or request.GET.get("start_date") or "").strip()
    end = (request.GET.get("end") or request.GET.get("end_date") or "").strip()
    day = (request.GET.get("date") or "").strip()
    if day and not start and not end:
        start = end = day
    if not start:
        start = today
    if not end:
        end = today
    if start > today:
        start = today
    if end > today:
        end = today
    if start > end:
        start, end = end, start

    shop_id = (request.GET.get("shop_id") or "").strip()
    seller_sku = (request.GET.get("seller_sku") or "").strip()
    local_sku = (request.GET.get("local_sku") or "").strip()
    group_by = (request.GET.get("group_by") or "order").strip().lower()
    if group_by not in {"order", "shop"}:
        group_by = "order"
    sort_raw = (request.GET.get("sort") or "").strip()
    sort_key, sort_desc = _profit_detail_sort_spec(group_by, sort_raw)

    try:
        page = max(int(request.GET.get("page") or 1), 1)
    except ValueError:
        return fail("page must be an integer", status=400)
    try:
        page_size = min(max(int(request.GET.get("page_size") or 50), 1), 200)
    except ValueError:
        return fail("page_size must be an integer", status=400)

    cancelled = ("CANCELLED", "已取消")
    visible = visible_shop_ids(request.user)

    ol = OrderLine.objects.filter(
        create_date__gte=start, create_date__lte=end
    ).exclude(status__in=cancelled)
    if visible is not None:
        ol = ol.filter(shop_id__in=visible)
    if shop_id:
        if visible is not None and shop_id not in set(visible):
            return fail("shop not visible", status=403)
        ol = ol.filter(shop_id=shop_id)
    if seller_sku:
        ol = ol.filter(seller_sku__icontains=seller_sku)
    if local_sku:
        ol = ol.filter(local_sku__icontains=local_sku)

    # 与首页 KPI 同口径的订单集合（含代表日期供排序）
    from django.db.models import Min

    order_keys = list(
        ol.values("shop_id", "order_id").annotate(create_date=Min("create_date"))
    )
    order_total = len(order_keys)

    # 已核算毛利：同一可见范围 + 日期；SKU 筛选时限制在上述订单内
    pq = ProfitOrder.objects.filter(create_date__gte=start, create_date__lte=end)
    if visible is not None:
        pq = pq.filter(shop_id__in=visible)
    if shop_id:
        pq = pq.filter(shop_id=shop_id)
    if seller_sku or local_sku:
        key_set = {(str(k["shop_id"]), str(k["order_id"])) for k in order_keys}
        # 无匹配订单则毛利为空
        if not key_set:
            pq = pq.none()
        else:
            # 按店拆分 IN，避免超长 OR
            by_shop: dict[str, list[str]] = {}
            for sid, oid in key_set:
                by_shop.setdefault(sid, []).append(oid)
            q_or = Q()
            for sid, oids in by_shop.items():
                q_or |= Q(shop_id=sid, order_id__in=oids)
            pq = pq.filter(q_or)

    money = pq.aggregate(
        sales=_sum_sales_excl_unpaid(),
        profit=_sum_profit_excl_unpaid(),
        profit_orders=Count("id"),
    )
    summary = {
        "orders": order_total,
        "profit_orders": int(money["profit_orders"] or 0),
        "sales": round(float(money["sales"] or 0), 2),
        "profit": round(float(money["profit"] or 0), 2),
    }

    if group_by == "shop":
        ol_by_shop = {
            str(r["shop_id"]): int(r["orders"] or 0)
            for r in ol.values("shop_id").annotate(
                orders=Count("order_id", distinct=True)
            )
        }
        profit_by_shop = {
            str(r["shop_id"]): r
            for r in pq.values("shop_id").annotate(
                sales=_sum_sales_excl_unpaid(),
                profit=_sum_profit_excl_unpaid(),
                profit_orders=Count("id"),
            )
        }
        shop_ids_sorted = sorted(
            set(ol_by_shop) | set(profit_by_shop),
            key=lambda sid: (
                -float((profit_by_shop.get(sid) or {}).get("sales") or 0),
                sid,
            ),
        )
        # 大小写不同的 shop_id 合并为一条（以订单侧优先，否则毛利侧）
        canon_map: dict[str, str] = {}
        for sid in shop_ids_sorted:
            k = sid.casefold()
            if k not in canon_map:
                canon_map[k] = sid
            else:
                # 已有 canonical：把订单/毛利数合并进 canonical
                keep = canon_map[k]
                if sid != keep:
                    ol_by_shop[keep] = int(ol_by_shop.get(keep) or 0) + int(
                        ol_by_shop.pop(sid, 0) or 0
                    )
                    a = profit_by_shop.get(keep) or {}
                    b = profit_by_shop.pop(sid, None) or {}
                    if b:
                        profit_by_shop[keep] = {
                            "shop_id": keep,
                            "sales": float(a.get("sales") or 0)
                            + float(b.get("sales") or 0),
                            "profit": float(a.get("profit") or 0)
                            + float(b.get("profit") or 0),
                            "profit_orders": int(a.get("profit_orders") or 0)
                            + int(b.get("profit_orders") or 0),
                        }
        def _shop_sort_tuple(sid: str) -> tuple:
            val = _shop_detail_sort_value(
                sid,
                sort_key=sort_key,
                ol_by_shop=ol_by_shop,
                profit_by_shop=profit_by_shop,
            )
            if isinstance(val, str):
                return (val,)
            num = float(val) if not isinstance(val, int) else val
            return (num, str(sid).lower())

        shop_ids_sorted = sorted(
            canon_map.values(),
            key=_shop_sort_tuple,
            reverse=sort_desc,
        )
        total = len(shop_ids_sorted)
        total_pages = max(1, (total + page_size - 1) // page_size) if total else 1
        if page > total_pages:
            page = total_pages
        offset = (page - 1) * page_size
        page_sids = shop_ids_sorted[offset : offset + page_size]
        names = {
            s.shop_id: (s.name or s.shop_id)
            for s in Shop.objects.filter(shop_id__in=page_sids)
        }
        items = []
        for sid in page_sids:
            pr = profit_by_shop.get(sid) or {}
            items.append(
                {
                    "shop_id": sid,
                    "shop_name": names.get(sid, sid),
                    "orders": int(ol_by_shop.get(sid) or 0),
                    "profit_orders": int(pr.get("profit_orders") or 0),
                    "sales": round(float(pr.get("sales") or 0), 2),
                    "gross_profit": round(float(pr.get("profit") or 0), 2),
                }
            )
    else:
        all_shop_ids = {str(k["shop_id"]) for k in order_keys}
        all_order_ids = {str(k["order_id"]) for k in order_keys}
        profit_map = {
            (str(p.shop_id), str(p.order_id)): p
            for p in ProfitOrder.objects.filter(
                shop_id__in=all_shop_ids,
                order_id__in=all_order_ids,
                create_date__gte=start,
                create_date__lte=end,
            )
        }

        def _order_sort_tuple(row: dict) -> tuple:
            sid = str(row.get("shop_id") or "")
            oid = str(row.get("order_id") or "")
            po = profit_map.get((sid, oid))
            cd = str(row.get("create_date") or "")
            if po is not None:
                sales_v, profit_v = _money_for_display(
                    po.status,
                    float(po.sales or 0),
                    float(po.gross_profit or 0),
                    langex_pack_state=getattr(po, "langex_pack_state", "") or "",
                )
            else:
                sales_v, profit_v = 0.0, 0.0
            if sort_key == "sales":
                return (sales_v, cd, oid, sid)
            if sort_key == "gross_profit":
                return (profit_v, cd, oid, sid)
            if sort_key == "create_date":
                return (cd, oid, sid)
            if sort_key == "shop_id":
                return (sid.lower(), oid, cd)
            return (oid, sid, cd)

        order_keys.sort(key=_order_sort_tuple, reverse=sort_desc)
        total = order_total
        total_pages = max(1, (total + page_size - 1) // page_size) if total else 1
        if page > total_pages:
            page = total_pages
        offset = (page - 1) * page_size
        page_keys = order_keys[offset : offset + page_size]

        items = []
        if page_keys:
            page_shop_ids = {str(k["shop_id"]) for k in page_keys}
            page_order_ids = {str(k["order_id"]) for k in page_keys}
            # 代表行：每单取一条 OrderLine（按 line_key）
            lines = list(
                OrderLine.objects.filter(
                    shop_id__in=page_shop_ids,
                    order_id__in=page_order_ids,
                    create_date__gte=start,
                    create_date__lte=end,
                )
                .exclude(status__in=cancelled)
                .order_by("shop_id", "order_id", "line_key")
            )
            line_by_key: dict[tuple[str, str], OrderLine] = {}
            for ln in lines:
                key = (str(ln.shop_id), str(ln.order_id))
                if key not in line_by_key:
                    line_by_key[key] = ln

            profits = {
                key: profit_map[key]
                for key in profit_map
                if key[0] in page_shop_ids and key[1] in page_order_ids
            }
            names = {
                s.shop_id: (s.name or s.shop_id)
                for s in Shop.objects.filter(shop_id__in=page_shop_ids)
            }
            for k in page_keys:
                sid = str(k["shop_id"])
                oid = str(k["order_id"])
                ln = line_by_key.get((sid, oid))
                po = profits.get((sid, oid))
                if po is not None:
                    sales_v, profit_v = _money_for_display(
                        po.status,
                        float(po.sales or 0),
                        float(po.gross_profit or 0),
                        langex_pack_state=getattr(po, "langex_pack_state", "") or "",
                    )
                    seller = po.seller_sku or (ln.seller_sku if ln else "")
                    local = po.local_sku or (ln.local_sku if ln else "") or ""
                    status = po.status or (ln.status if ln else "")
                    create_date = po.create_date or (ln.create_date if ln else "")
                    tracking = po.tracking_id or (ln.tracking_id if ln else "")
                    profit_ready = True
                else:
                    sales_v, profit_v = 0.0, 0.0
                    seller = ln.seller_sku if ln else ""
                    local = (ln.local_sku if ln else "") or ""
                    status = ln.status if ln else ""
                    create_date = ln.create_date if ln else ""
                    tracking = ln.tracking_id if ln else ""
                    profit_ready = False
                items.append(
                    {
                        "shop_id": sid,
                        "shop_name": names.get(sid, sid),
                        "order_id": oid,
                        "seller_sku": seller,
                        "local_sku": local,
                        "status": status,
                        "create_date": create_date,
                        "sales": round(sales_v, 2),
                        "gross_profit": round(profit_v, 2),
                        "tracking_id": tracking,
                        "profit_ready": profit_ready,
                    }
                )

    return ok(
        {
            "mexico_today": today,
            "start_date": start,
            "end_date": end,
            "date": start if start == end else f"{start}~{end}",
            "group_by": group_by,
            "sort": f"{'-' if sort_desc else ''}{sort_key}",
            "shop_id": shop_id,
            "seller_sku": seller_sku,
            "local_sku": local_sku,
            "page": page,
            "page_size": page_size,
            "total": total,
            "total_pages": total_pages,
            "summary": summary,
            "items": items,
        }
    )


@require_GET
@require_login
def leaderboard_today(request):
    """今日榜单：店铺维度 + 运营维度汇总（业务日=墨西哥城日历日）。"""
    mexico_today = _mexico_today_str()
    raw_date = (request.GET.get("date") or "").strip()
    today = raw_date or mexico_today
    if today > mexico_today:
        today = mexico_today
    sort = (request.GET.get("sort") or "-today_sales").strip()
    allowed = {
        "today_sales",
        "-today_sales",
        "today_profit",
        "-today_profit",
        "today_orders",
        "-today_orders",
        "avg_order_sales",
        "-avg_order_sales",
        "profit_rate",
        "-profit_rate",
    }
    if sort not in allowed:
        sort = "-today_sales"

    raw_op = (request.GET.get("operator_user_id") or request.GET.get("user_id") or "").strip()
    filter_uid: int | None = None
    if raw_op:
        try:
            filter_uid = int(raw_op)
        except ValueError:
            return fail("operator_user_id must be an integer", status=400)

    # 榜单对所有登录用户开放全平台绑定店数据（运营可看其他运营表现）
    assignments = ShopAssignment.objects.select_related(
        "user", "user__operator_profile"
    )
    if filter_uid is not None:
        assignments = assignments.filter(user_id=filter_uid)

    asg_list = list(assignments)
    shop_ids = list({str(a.shop_id) for a in asg_list})

    if shop_ids:
        day_stats_map = _shop_day_stats_batch(shop_ids, today)
        shop_names = {
            s.shop_id: (s.name or s.shop_id)
            for s in Shop.objects.filter(enabled=True, shop_id__in=shop_ids).only(
                "shop_id", "name"
            )
        }
    else:
        day_stats_map = {}
        shop_names = {}

    items = []
    operators_map: dict[int, dict] = {}
    for asg in asg_list:
        sid = str(asg.shop_id)
        day_stats = day_stats_map.get(sid) or {}
        sales = float(day_stats.get("sales") or 0)
        profit = float(day_stats.get("profit") or 0)
        orders = int(day_stats.get("orders") or 0)
        if sales <= 0 and abs(profit) <= 1e-9:
            # 筛选用运营仍收集
            profile = getattr(asg.user, "operator_profile", None)
            display_name = (profile.display_name if profile else "") or asg.user.username
            uid = int(asg.user_id)
            if uid not in operators_map:
                operators_map[uid] = {
                    "user_id": uid,
                    "display_name": display_name,
                    "username": asg.user.username,
                }
            continue
        profile = getattr(asg.user, "operator_profile", None)
        display_name = (profile.display_name if profile else "") or asg.user.username
        op_type = profile.operator_type if profile else ""
        avg_order_sales = round(sales / orders, 2) if orders else 0.0
        items.append(
            {
                "rank": 0,
                "user_id": asg.user_id,
                "username": asg.user.username,
                "display_name": display_name,
                "operator_type": op_type,
                "operator_type_label": (
                    dict(OperatorProfile.TYPE_CHOICES).get(op_type, "") if profile else ""
                ),
                "shop_id": sid,
                "shop_name": shop_names.get(sid) or sid,
                "shop_count": 1,
                "today_sales": round(sales, 2),
                "today_profit": round(profit, 2),
                "today_orders": orders,
                "avg_order_sales": avg_order_sales,
                "profit_rate": round((profit / sales * 100) if sales else 0.0, 2),
                "profit_ready": bool(day_stats.get("profit_ready")),
            }
        )
        uid = int(asg.user_id)
        if uid not in operators_map:
            operators_map[uid] = {
                "user_id": uid,
                "display_name": display_name,
                "username": asg.user.username,
            }

    # 运营维度：同一运营下绑定店铺合计
    by_op: dict[int, dict] = {}
    for row in items:
        uid = int(row["user_id"])
        if uid not in by_op:
            by_op[uid] = {
                "rank": 0,
                "user_id": uid,
                "username": row["username"],
                "display_name": row["display_name"],
                "operator_type": row["operator_type"],
                "operator_type_label": row["operator_type_label"],
                "shop_id": "",
                "shop_name": "",
                "shop_count": 0,
                "today_sales": 0.0,
                "today_profit": 0.0,
                "today_orders": 0,
                "avg_order_sales": 0.0,
                "profit_rate": 0.0,
                "profit_ready": True,
            }
        agg = by_op[uid]
        agg["shop_count"] += 1
        agg["today_sales"] = round(agg["today_sales"] + float(row["today_sales"]), 2)
        agg["today_profit"] = round(agg["today_profit"] + float(row["today_profit"]), 2)
        agg["today_orders"] += int(row["today_orders"])
        agg["profit_ready"] = agg["profit_ready"] and bool(row.get("profit_ready"))

    operator_items = []
    for agg in by_op.values():
        sales = float(agg["today_sales"])
        profit = float(agg["today_profit"])
        orders = int(agg["today_orders"])
        agg["avg_order_sales"] = round(sales / orders, 2) if orders else 0.0
        agg["profit_rate"] = round((profit / sales * 100) if sales else 0.0, 2)
        operator_items.append(agg)

    reverse = sort.startswith("-")
    key = sort.lstrip("-")

    def _sort_rank(rows: list[dict]) -> list[dict]:
        rows.sort(key=lambda x: float(x.get(key) or 0), reverse=reverse)
        for i, row in enumerate(rows, start=1):
            row["rank"] = i
        return rows

    items = _sort_rank(items)
    operator_items = _sort_rank(operator_items)

    # 筛选下拉：全部有绑定关系的运营（不要求当日有销售）
    ops_qs = ShopAssignment.objects.select_related("user", "user__operator_profile")
    ops_for_filter: dict[int, dict] = {}
    for asg in ops_qs:
        uid = int(asg.user_id)
        if uid in ops_for_filter:
            continue
        profile = getattr(asg.user, "operator_profile", None)
        ops_for_filter[uid] = {
            "user_id": uid,
            "display_name": (profile.display_name if profile else "")
            or asg.user.username,
            "username": asg.user.username,
        }
    # 合并本页已见运营，避免漏项
    for uid, op in operators_map.items():
        ops_for_filter.setdefault(uid, op)
    operators = sorted(
        ops_for_filter.values(),
        key=lambda x: (x["display_name"] or x["username"] or "").lower(),
    )

    return ok(
        {
            "date": today,
            "mexico_today": mexico_today,
            "sort": sort,
            "operator_user_id": filter_uid,
            "items": items,
            "operator_items": operator_items,
            "operators": operators,
            "total": len(items),
            "operator_total": len(operator_items),
        }
    )
