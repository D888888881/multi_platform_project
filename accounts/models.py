"""运营账号、注册审批、店铺绑定。"""

from __future__ import annotations

from django.conf import settings
from django.db import models
from django.utils import timezone


class OperatorProfile(models.Model):
    """运营档案：挂在 Django User 上。"""

    ROLE_SUPER = "super_admin"
    ROLE_TEAM_ADMIN = "team_admin"
    ROLE_OPERATOR = "operator"
    ROLE_FINANCE = "finance"
    ROLE_CHOICES = (
        (ROLE_SUPER, "超级管理员"),
        (ROLE_TEAM_ADMIN, "团队管理员"),
        (ROLE_OPERATOR, "运营"),
        (ROLE_FINANCE, "财务"),
    )

    TEAM_HONGGE = "hongge"
    TEAM_LIPING = "liping"
    TEAM_CHOICES = (
        ("", "未指定"),
        (TEAM_HONGGE, "TikTok团队"),
        (TEAM_LIPING, "多平台团队"),
    )

    # 账号类型（注册时选择；财务走 ROLE_FINANCE）
    TYPE_SHOP = "shop_ops"
    TYPE_AFFILIATE = "affiliate_ops"
    TYPE_ADS = "ads_ops"
    TYPE_GENERAL = "general"
    TYPE_FINANCE = "finance"
    TYPE_CHOICES = (
        (TYPE_SHOP, "店铺运营"),
        (TYPE_AFFILIATE, "达人运营"),
        (TYPE_ADS, "投放运营"),
        (TYPE_GENERAL, "综合运营"),
        (TYPE_FINANCE, "财务"),
    )

    ST_PENDING = "pending"
    ST_APPROVED = "approved"
    ST_REJECTED = "rejected"
    STATUS_CHOICES = (
        (ST_PENDING, "待审批"),
        (ST_APPROVED, "已通过"),
        (ST_REJECTED, "已拒绝"),
    )

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="operator_profile",
    )
    role = models.CharField(
        max_length=32, choices=ROLE_CHOICES, default=ROLE_OPERATOR, db_index=True
    )
    operator_type = models.CharField(
        max_length=32, choices=TYPE_CHOICES, default=TYPE_GENERAL, db_index=True
    )
    team = models.CharField(
        max_length=16,
        blank=True,
        default="",
        db_index=True,
        help_text="所属团队：hongge=TikTok团队，liping=多平台团队",
    )
    status = models.CharField(
        max_length=16, choices=STATUS_CHOICES, default=ST_PENDING, db_index=True
    )
    display_name = models.CharField(max_length=64, blank=True, default="")
    # 飞书推送匹配名：须与飞书员工姓名一致；空则回退 username
    feishu_notify_name = models.CharField(
        max_length=64,
        blank=True,
        default="",
        help_text="飞书员工姓名（个人中心可改，默认等于显示名）",
    )
    # 旧字段保留兼容，推送已改为按姓名匹配
    feishu_receive_ids = models.TextField(
        blank=True,
        default="",
        help_text="飞书接收人 ID，多个用逗号或换行分隔（已弃用）",
    )
    feishu_receive_id_type = models.CharField(
        max_length=16,
        blank=True,
        default="open_id",
        help_text="open_id / user_id / email（已弃用）",
    )
    reject_reason = models.CharField(max_length=255, blank=True, default="")
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="reviewed_operators",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "accounts_operator_profile"

    def __str__(self) -> str:
        return f"{self.user.username}:{self.role}:{self.status}"

    @property
    def is_super_admin(self) -> bool:
        return self.role == self.ROLE_SUPER and self.status == self.ST_APPROVED

    @property
    def is_finance(self) -> bool:
        return self.role == self.ROLE_FINANCE and self.status == self.ST_APPROVED

    @property
    def is_team_admin(self) -> bool:
        return self.role == self.ROLE_TEAM_ADMIN and self.status == self.ST_APPROVED

    def team_label(self) -> str:
        return dict(self.TEAM_CHOICES).get(str(self.team or "").strip(), "") or ""

    @property
    def is_active_operator(self) -> bool:
        return self.status == self.ST_APPROVED


class EmailVerificationCode(models.Model):
    PURPOSE_REGISTER = "register"
    PURPOSE_CHOICES = ((PURPOSE_REGISTER, "注册"),)

    id = models.BigAutoField(primary_key=True)
    email = models.EmailField(db_index=True)
    code = models.CharField(max_length=8)
    purpose = models.CharField(
        max_length=32, choices=PURPOSE_CHOICES, default=PURPOSE_REGISTER
    )
    captcha_key = models.CharField(max_length=64, blank=True, default="")
    used = models.BooleanField(default=False)
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "accounts_email_code"
        indexes = [models.Index(fields=["email", "purpose", "used"])]


class ShopAssignment(models.Model):
    """店铺 ↔ 运营 当前绑定（一店一人；运营可绑定多店）。"""

    id = models.BigAutoField(primary_key=True)
    shop_id = models.CharField(max_length=64, unique=True, db_index=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="shop_assignments",
    )
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="shop_assignments_made",
    )
    note = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "accounts_shop_assignment"

    def __str__(self) -> str:
        return f"{self.shop_id} -> {self.user_id}"


class ShopBindRequest(models.Model):
    """绑定 / 解绑申请（运营发起，超管审批）。"""

    ACTION_BIND = "bind"
    ACTION_UNBIND = "unbind"
    ACTION_CHOICES = (
        (ACTION_BIND, "绑定"),
        (ACTION_UNBIND, "解绑"),
    )

    ST_PENDING = "pending"
    ST_APPROVED = "approved"
    ST_REJECTED = "rejected"
    ST_CANCELLED = "cancelled"
    STATUS_CHOICES = (
        (ST_PENDING, "待审批"),
        (ST_APPROVED, "已通过"),
        (ST_REJECTED, "已拒绝"),
        (ST_CANCELLED, "已取消"),
    )

    id = models.BigAutoField(primary_key=True)
    shop_id = models.CharField(max_length=64, db_index=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="shop_bind_requests",
    )
    action = models.CharField(max_length=16, choices=ACTION_CHOICES, db_index=True)
    status = models.CharField(
        max_length=16, choices=STATUS_CHOICES, default=ST_PENDING, db_index=True
    )
    reason = models.CharField(max_length=255, blank=True, default="")
    review_note = models.CharField(max_length=255, blank=True, default="")
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="reviewed_shop_binds",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "accounts_shop_bind_request"
        indexes = [
            models.Index(fields=["status", "action"]),
            models.Index(fields=["shop_id", "status"]),
        ]

    def __str__(self) -> str:
        return f"{self.action}:{self.shop_id}:{self.status}"
