"""防超卖 / 毛利业务模型（TikTok 订单 / 蓝舸库存 / 多店）。"""

from __future__ import annotations

from django.db import models
from django.utils import timezone


class Shop(models.Model):
    """多平台店铺注册表；TikTok 存 Open API 凭证。"""

    TEAM_HONGGE = "hongge"
    TEAM_LIPING = "liping"
    TEAM_CHOICES = (
        (TEAM_HONGGE, "TikTok团队"),
        (TEAM_LIPING, "多平台团队"),
    )

    shop_id = models.CharField(max_length=64, primary_key=True)
    platform = models.CharField(max_length=16, default="tiktok", db_index=True)
    name = models.CharField(max_length=128, blank=True, default="")
    enabled = models.BooleanField(default=True, db_index=True)
    # 多应用：每店可有独立 Partner App（tk-6 / tk-13 可能不同 app_key）
    app_key = models.CharField(max_length=64, blank=True, default="")
    app_secret = models.CharField(max_length=128, blank=True, default="")
    tiktok_shop_cipher = models.CharField(max_length=512, blank=True, default="")
    access_token = models.TextField(blank=True, default="")
    refresh_token = models.TextField(blank=True, default="")
    timezone_offset_hours = models.IntegerField(default=-6)
    # 经营配置（毛利核算读取；佣金/账号费/注册日仅超管与财务可改）
    team = models.CharField(
        max_length=16, blank=True, default="", choices=TEAM_CHOICES, db_index=True
    )
    shop_commission_rate = models.FloatField(default=0.06)
    need_account_fee = models.BooleanField(default=False)
    account_fee_cny = models.FloatField(default=0)
    registered_at = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "oversell_shop"

    def __str__(self) -> str:
        return f"{self.shop_id}({self.name or self.platform})"

    def team_label(self) -> str:
        return dict(self.TEAM_CHOICES).get(self.team, "") or "—"

    def is_commission_exempt(self, as_of=None) -> bool:
        """注册未满 3 个月可免店铺佣金。"""
        if not self.registered_at:
            return False
        from datetime import date, timedelta

        ref = as_of or date.today()
        if isinstance(ref, str):
            ref = date.fromisoformat(ref[:10])
        return ref < (self.registered_at + timedelta(days=90))

    def effective_shop_commission_rate(self, as_of=None) -> float:
        if self.is_commission_exempt(as_of=as_of):
            return 0.0
        return float(self.shop_commission_rate or 0)


class OrderLine(models.Model):
    line_key = models.CharField(max_length=128, primary_key=True)
    shop_id = models.CharField(max_length=64, default="default", db_index=True)
    order_id = models.CharField(max_length=64, db_index=True)
    seller_sku = models.CharField(max_length=128, blank=True, default="", db_index=True)
    qty = models.IntegerField(default=1)
    tracking_id = models.CharField(max_length=128, blank=True, default="", db_index=True)
    product_id = models.CharField(max_length=64, blank=True, default="")
    sku_id = models.CharField(max_length=64, blank=True, default="")
    product_name = models.CharField(max_length=512, blank=True, default="")
    # TikTok Open API line_items.sku_image
    image_url = models.CharField(max_length=1024, blank=True, default="")
    status = models.CharField(max_length=64, blank=True, default="")
    paid_at = models.CharField(max_length=32, blank=True, default="")
    recipient_state = models.CharField(max_length=128, blank=True, default="", db_index=True)
    recipient_city = models.CharField(max_length=128, blank=True, default="")
    create_date = models.CharField(max_length=16, blank=True, default="", db_index=True)
    # 毛利用：Open API payment 字段（订单金额按行均摊或订单级写入首行）
    origin_sale_price_mxn = models.FloatField(null=True, blank=True)
    seller_discount_mxn = models.FloatField(null=True, blank=True)
    local_sku = models.CharField(max_length=128, blank=True, null=True, db_index=True)
    map_status = models.CharField(
        max_length=32, default="pending", db_index=True
    )
    stock_deducted = models.BooleanField(default=False, db_index=True)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "oversell_order_line"
        indexes = [
            models.Index(fields=["create_date", "local_sku"]),
            models.Index(fields=["stock_deducted", "local_sku"]),
            models.Index(fields=["shop_id", "create_date"]),
            models.Index(fields=["shop_id", "order_id"]),
            models.Index(
                fields=["status", "stock_deducted"],
                name="oversell_ol_status_deduct_idx",
            ),
            models.Index(
                fields=["local_sku", "status"],
                name="oversell_ol_local_status_idx",
            ),
        ]

    def __str__(self) -> str:
        return self.line_key


class MapSellerSku(models.Model):
    """卖家 SKU → 本地 SKU；按店隔离。"""

    id = models.BigAutoField(primary_key=True)
    shop_id = models.CharField(max_length=64, default="default", db_index=True)
    seller_sku = models.CharField(max_length=128, db_index=True)
    local_sku = models.CharField(max_length=128)
    hits = models.IntegerField(default=1)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "oversell_map_seller_sku"
        constraints = [
            models.UniqueConstraint(
                fields=["shop_id", "seller_sku"],
                name="uniq_shop_seller_sku",
            )
        ]

    def __str__(self) -> str:
        return f"{self.shop_id}:{self.seller_sku} → {self.local_sku}"


class MapTracking(models.Model):
    tracking_id = models.CharField(max_length=128, primary_key=True)
    local_sku = models.CharField(max_length=128)
    source = models.CharField(max_length=32, blank=True, default="")
    # 蓝舸出库 state（未提交/待处理/出库中/已出库/已作废）；非蓝舸来源可为空
    pack_state = models.CharField(max_length=32, blank=True, default="")
    # 仓库实际出库件数（芯宏/蓝舸明细）；毛利 physical_qty 优先参考
    outbound_qty = models.IntegerField(null=True, blank=True)
    # 仓配出库单号：蓝舸 pack.code / 芯宏 WO… / 领星 outboundOrderNo
    outbound_order_no = models.CharField(max_length=128, blank=True, default="")
    # 领星来源：实际出库的领星账号（刘林/刘林二号仓/孙总/美妆2号仓）；其它来源为空
    outbound_warehouse = models.CharField(max_length=64, blank=True, default="")
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "oversell_map_tracking"

    def __str__(self) -> str:
        return f"{self.tracking_id} → {self.local_sku}"


class StockSnapshot(models.Model):
    local_sku = models.CharField(max_length=128, primary_key=True)
    avail = models.IntegerField(default=0)
    # 最近一次蓝舸全量同步的 avail（展示/防超卖；每次同步都更新）
    langex_avail = models.IntegerField(null=True, blank=True)
    # 最近一次领星 OMS 全量同步的 avail（可与蓝舸叠加）
    lingxing_avail = models.IntegerField(null=True, blank=True)
    # 最近一次芯宏 WMS 全量同步的 avail（可与蓝舸/领星叠加）
    xinhong_avail = models.IntegerField(null=True, blank=True)
    # 六货盘分量：langex / liulin / liulin2 / sun / mz2 / mz3（JSON）
    warehouse_avail = models.JSONField(default=dict, blank=True)
    # 补货水位：仅在成功推送 TikTok 补货后抬升；自动同步不抬，避免吃掉到货信号
    replenish_watermark = models.IntegerField(null=True, blank=True)
    replenish_watermark_at = models.DateTimeField(null=True, blank=True)
    # 待补货：库存同步发现蓝舸 langex 相对本地基线上涨时打标，人工确认后推送
    pending_replenish_delta = models.IntegerField(null=True, blank=True)
    pending_replenish_from = models.IntegerField(null=True, blank=True)
    pending_replenish_to = models.IntegerField(null=True, blank=True)
    pending_replenish_at = models.DateTimeField(null=True, blank=True)
    # 最近一次「执行补货」结果（成功实改并清除待补时一并清空）
    pending_replenish_attempt_status = models.CharField(max_length=16, blank=True, default="")
    pending_replenish_attempt_msg = models.CharField(max_length=512, blank=True, default="")
    pending_replenish_attempt_at = models.DateTimeField(null=True, blank=True)
    # 防超卖可卖预算：TopN 按真库存写入后生效；到货补货成功时累加；出单净扣减击穿则紧急全关
    oversell_budget = models.IntegerField(null=True, blank=True)
    oversell_budget_at = models.DateTimeField(null=True, blank=True)
    lock_qty = models.IntegerField(default=0)
    broken = models.IntegerField(default=0)
    source = models.CharField(max_length=32, blank=True, default="langex")
    # 加权平均在库天数（蓝舸/领星合并）；空表示尚未同步到库龄
    stock_age_days = models.FloatField(null=True, blank=True)
    age_qty_0_30 = models.IntegerField(default=0)
    age_qty_31_60 = models.IntegerField(default=0)
    age_qty_61_90 = models.IntegerField(default=0)
    age_qty_90_plus = models.IntegerField(default=0)
    # 按批次库龄明细：[{"days": 238, "qty": 38}, ...]，供首页库龄结构按件数分档
    age_batch_lines = models.JSONField(default=list, blank=True)
    age_source = models.CharField(max_length=64, blank=True, default="")
    age_synced_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "oversell_stock_snapshot"

    def __str__(self) -> str:
        return f"{self.local_sku} avail={self.avail}"


class StockDeductionLog(models.Model):
    line_key = models.CharField(max_length=128, primary_key=True)
    order_id = models.CharField(max_length=64, blank=True, default="")
    local_sku = models.CharField(max_length=128, db_index=True)
    # 订单映射身份；实际扣减库存的 SKU 写在 local_sku（共同体择优后可能不同）
    ordered_local_sku = models.CharField(max_length=128, blank=True, default="")
    qty = models.IntegerField()
    avail_before = models.IntegerField()
    avail_after = models.IntegerField()
    action = models.CharField(max_length=16, default="deduct")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "oversell_stock_deduction_log"

    def __str__(self) -> str:
        return f"{self.line_key}:{self.action}:{self.qty}"


class PendingReplenishAttemptLog(models.Model):
    """待补货每次执行/人工清除的持久记录（同一 SKU 可有多条，按 executed_at 区分）。"""

    local_sku = models.CharField(max_length=128, db_index=True)
    executed_at = models.DateTimeField(default=timezone.now, db_index=True)
    status = models.CharField(max_length=16)
    message = models.CharField(max_length=512, blank=True, default="")
    delta = models.IntegerField(null=True, blank=True)
    from_langex = models.IntegerField(null=True, blank=True)
    to_langex = models.IntegerField(null=True, blank=True)
    success_link_count = models.IntegerField(null=True, blank=True)
    job_id = models.IntegerField(null=True, blank=True)
    dry_run = models.BooleanField(default=False)

    class Meta:
        db_table = "oversell_pending_replenish_attempt_log"
        ordering = ["-executed_at", "-id"]

    def __str__(self) -> str:
        return f"{self.local_sku} {self.status} @{self.executed_at}"


class SkuMetrics(models.Model):
    local_sku = models.CharField(max_length=128, primary_key=True)
    avail = models.IntegerField(null=True, blank=True)
    sold_3d = models.FloatField(null=True, blank=True)
    sold_7d = models.FloatField(null=True, blank=True)
    sold_14d = models.FloatField(null=True, blank=True)
    v = models.FloatField(null=True, blank=True)
    days_left = models.FloatField(null=True, blank=True)
    sales_tag = models.CharField(max_length=32, blank=True, default="")
    life_tag = models.CharField(max_length=32, blank=True, default="")
    v_band = models.CharField(max_length=32, blank=True, default="")
    days_band = models.CharField(max_length=32, blank=True, default="")
    first_sale_date = models.CharField(max_length=16, blank=True, null=True)
    # 运营手动状态：与 sales_tag 正交，畅销/正常/滞销均可标记清尾
    is_clearance = models.BooleanField(default=False, db_index=True)
    clearance_set_at = models.DateTimeField(null=True, blank=True)
    # 断货中（人工标记）：最多自动调库存一次，之后静默直至补货到货或人工取消
    is_stockout = models.BooleanField(default=False, db_index=True)
    stockout_set_at = models.DateTimeField(null=True, blank=True)
    stockout_adjusted = models.BooleanField(default=False, db_index=True)
    stockout_adjusted_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "oversell_sku_metrics"

    def __str__(self) -> str:
        return f"{self.local_sku} {self.sales_tag}"


class StockoutEpisode(models.Model):
    """断货中开闭记录：一条覆盖「开启 → 取消」；运营看自己开启的，超管看全部。"""

    CANCEL_NONE = ""
    CANCEL_USER = "user"
    CANCEL_SYSTEM = "system"
    CANCEL_SOURCE_CHOICES = (
        (CANCEL_NONE, "未取消"),
        (CANCEL_USER, "用户取消"),
        (CANCEL_SYSTEM, "系统取消"),
    )

    id = models.BigAutoField(primary_key=True)
    local_sku = models.CharField(max_length=128, db_index=True)
    canonical_sku = models.CharField(max_length=128, db_index=True, blank=True, default="")
    community_members = models.JSONField(default=list, blank=True)

    opened_at = models.DateTimeField(default=timezone.now, db_index=True)
    opened_by = models.ForeignKey(
        "auth.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="stockout_opened",
    )
    opened_by_username = models.CharField(max_length=150, blank=True, default="")
    opened_by_display_name = models.CharField(max_length=64, blank=True, default="")

    canceled_at = models.DateTimeField(null=True, blank=True, db_index=True)
    cancel_source = models.CharField(
        max_length=16,
        blank=True,
        default=CANCEL_NONE,
        choices=CANCEL_SOURCE_CHOICES,
        db_index=True,
    )
    canceled_by = models.ForeignKey(
        "auth.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="stockout_canceled",
    )
    canceled_by_username = models.CharField(max_length=150, blank=True, default="")
    canceled_by_display_name = models.CharField(max_length=64, blank=True, default="")
    cancel_note = models.CharField(max_length=255, blank=True, default="")

    is_open = models.BooleanField(default=True, db_index=True)

    class Meta:
        db_table = "oversell_stockout_episode"
        ordering = ["-id"]
        indexes = [
            models.Index(fields=["opened_by", "-opened_at"]),
            models.Index(fields=["is_open", "canonical_sku"]),
        ]

    def __str__(self) -> str:
        st = "open" if self.is_open else self.cancel_source or "closed"
        return f"{self.local_sku}:{st}"


class StockZeroEvent(models.Model):
    """断货清单：共同体库存从 >0 变为 ≤0 时写入；补货后自动关闭。"""

    id = models.BigAutoField(primary_key=True)
    local_sku = models.CharField(max_length=128, db_index=True)
    canonical_sku = models.CharField(max_length=128, db_index=True, blank=True, default="")
    community_members = models.JSONField(default=list, blank=True)
    prev_avail = models.IntegerField(default=0)
    current_avail = models.IntegerField(default=0)
    zeroed_at = models.DateTimeField(default=timezone.now, db_index=True)
    event_date = models.DateField(db_index=True)
    is_open = models.BooleanField(default=True, db_index=True)
    restocked_at = models.DateTimeField(null=True, blank=True)
    adjusted_at = models.DateTimeField(null=True, blank=True)
    todo_seen = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        db_table = "oversell_stock_zero_event"
        ordering = ["-zeroed_at", "-id"]
        indexes = [
            models.Index(fields=["event_date", "-zeroed_at"]),
            models.Index(fields=["is_open", "todo_seen", "-zeroed_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.local_sku} {self.prev_avail}->0 @{self.zeroed_at:%Y-%m-%d}"


class ActionLog(models.Model):
    id = models.BigAutoField(primary_key=True)
    local_sku = models.CharField(max_length=128, db_index=True)
    sales_tag = models.CharField(max_length=32, blank=True, default="")
    level = models.CharField(max_length=32, blank=True, default="")
    action = models.CharField(max_length=64, blank=True, default="")
    detail = models.TextField(blank=True, default="")
    dry_run = models.BooleanField(default=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "oversell_action_log"
        ordering = ["-id"]

    def __str__(self) -> str:
        return f"{self.local_sku}:{self.action}"


class AlertCooldown(models.Model):
    cooldown_key = models.CharField(max_length=255, primary_key=True)
    last_sent_at = models.FloatField()

    class Meta:
        db_table = "oversell_alert_cooldown"

    def __str__(self) -> str:
        return self.cooldown_key


class PortalMessage(models.Model):
    """站内消息：notify 仅提醒 / command 可执行确认。"""

    MSG_NOTIFY = "notify"
    MSG_COMMAND = "command"
    MSG_TYPE_CHOICES = (
        (MSG_NOTIFY, "提醒"),
        (MSG_COMMAND, "可执行"),
    )

    ST_UNREAD = "unread"
    ST_READ = "read"
    ST_PENDING = "pending"
    ST_EXECUTED = "executed"
    ST_DISMISSED = "dismissed"
    ST_FAILED = "failed"
    STATUS_CHOICES = (
        (ST_UNREAD, "未读"),
        (ST_READ, "已读"),
        (ST_PENDING, "待执行"),
        (ST_EXECUTED, "已执行"),
        (ST_DISMISSED, "已忽略"),
        (ST_FAILED, "失败"),
    )

    id = models.BigAutoField(primary_key=True)
    shop_id = models.CharField(max_length=64, default="default", db_index=True)
    msg_type = models.CharField(max_length=16, choices=MSG_TYPE_CHOICES, db_index=True)
    category = models.CharField(max_length=32, default="oversell", db_index=True)
    level = models.CharField(max_length=32, blank=True, default="")
    title = models.CharField(max_length=256, blank=True, default="")
    body = models.TextField(blank=True, default="")
    local_sku = models.CharField(max_length=128, blank=True, default="", db_index=True)
    action_code = models.CharField(max_length=64, blank=True, default="")
    payload = models.JSONField(default=dict, blank=True)
    status = models.CharField(
        max_length=16, choices=STATUS_CHOICES, default=ST_UNREAD, db_index=True
    )
    action_log_id = models.BigIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    updated_at = models.DateTimeField(default=timezone.now)
    executed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "oversell_portal_message"
        ordering = ["-id"]
        indexes = [
            models.Index(fields=["shop_id", "status"]),
            models.Index(fields=["shop_id", "msg_type", "status"]),
        ]

    def __str__(self) -> str:
        return f"{self.id}:{self.msg_type}:{self.title[:40]}"


class RunCursor(models.Model):
    key = models.CharField(max_length=128, primary_key=True)
    # 覆盖区间 JSON 可能变长，勿用过短 CharField
    value = models.TextField(blank=True, default="")

    class Meta:
        db_table = "oversell_run_cursor"

    def __str__(self) -> str:
        return f"{self.key}={self.value}"


class ProfitOrder(models.Model):
    """订单级毛利结果（按店隔离）。"""

    id = models.BigAutoField(primary_key=True)
    shop_id = models.CharField(max_length=64, db_index=True)
    order_id = models.CharField(max_length=64, db_index=True)
    seller_sku = models.CharField(max_length=128, blank=True, default="")
    local_sku = models.CharField(max_length=128, blank=True, default="")
    # 成本行拆分：AFS-MX112-3×1+AFS-MX112-2×1（导出/展示按 SKU 数量）
    cost_parts = models.CharField(max_length=512, blank=True, default="")
    qty = models.IntegerField(default=1)
    status = models.CharField(max_length=64, blank=True, default="")
    create_time = models.CharField(max_length=32, blank=True, default="")
    create_date = models.CharField(max_length=16, blank=True, default="", db_index=True)
    tracking_id = models.CharField(max_length=128, blank=True, default="")
    product_name = models.CharField(max_length=512, blank=True, default="")
    warehouse = models.CharField(max_length=64, blank=True, default="")
    # 仓配出库单号（蓝舸 C… / 芯宏 WO… / 领星 outboundOrderNo）
    outbound_order_number = models.CharField(max_length=128, blank=True, default="")
    # 蓝舸出库状态：已作废/未提交不计入销售额/毛利；未匹配表示无出库单
    langex_pack_state = models.CharField(
        max_length=32, blank=True, default="", db_index=True
    )

    origin_sale_price_mxn = models.FloatField(default=0)
    seller_discount_mxn = models.FloatField(default=0)
    net_sales_mxn = models.FloatField(default=0)
    sales = models.FloatField(default=0)
    refund = models.FloatField(default=0)
    platform_commission = models.FloatField(default=0)
    influencer_commission = models.FloatField(default=0)
    influencer_ad_commission = models.FloatField(default=0)
    last_mile_fee = models.FloatField(default=0)
    # 尾程额外费用（CNY）：按订单固定扣 MXN 再换汇，与件数无关
    last_mile_extra_fee = models.FloatField(default=0)
    iva_tax = models.FloatField(default=0)
    isr_tax = models.FloatField(default=0)
    platform_net_receipt = models.FloatField(default=0)
    ad_fee = models.FloatField(default=0)
    warehouse_op_fee = models.FloatField(default=0)
    warehouse_storage_fee = models.FloatField(default=0)
    purchase_cost_total = models.FloatField(default=0)
    headway_cost_total = models.FloatField(default=0)
    gross_profit = models.FloatField(default=0)

    calc_version = models.CharField(max_length=32, blank=True, default="v1")
    computed_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "oversell_profit_order"
        constraints = [
            models.UniqueConstraint(
                fields=["shop_id", "order_id"],
                name="uniq_shop_profit_order",
            )
        ]
        indexes = [
            models.Index(fields=["shop_id", "create_date"]),
            models.Index(fields=["shop_id", "gross_profit"]),
        ]

    def __str__(self) -> str:
        return f"{self.shop_id}:{self.order_id} gp={self.gross_profit}"


class ProfitComputeRun(models.Model):
    """一次毛利计算任务记录（按店铺 + 日期区间 + 触发来源）。"""

    TRIGGER_PORTAL = "portal"
    TRIGGER_REALTIME = "realtime"
    TRIGGER_CHOICES = (
        (TRIGGER_PORTAL, "门户手动计算"),
        (TRIGGER_REALTIME, "实时/定时"),
    )

    id = models.BigAutoField(primary_key=True)
    shop_id = models.CharField(max_length=64, db_index=True)
    start_date = models.CharField(max_length=16, db_index=True)
    end_date = models.CharField(max_length=16, db_index=True)
    order_count = models.IntegerField(default=0)
    active_order_count = models.IntegerField(default=0)
    cancelled_count = models.IntegerField(default=0)
    profit_sum = models.FloatField(default=0)
    sales_sum = models.FloatField(default=0)
    source = models.CharField(max_length=64, blank=True, default="")
    trigger = models.CharField(
        max_length=16,
        choices=TRIGGER_CHOICES,
        default=TRIGGER_REALTIME,
        db_index=True,
    )
    calc_version = models.CharField(max_length=32, blank=True, default="v1")
    computed_at = models.DateTimeField(default=timezone.now, db_index=True)
    updated_at = models.DateTimeField(default=timezone.now)
    # 门户异步任务 #id；全店并发时多店 run 共用同一 portal_job_id
    portal_job_id = models.PositiveIntegerField(null=True, blank=True, db_index=True)

    class Meta:
        db_table = "oversell_profit_compute_run"
        constraints = [
            models.UniqueConstraint(
                fields=["shop_id", "start_date", "end_date", "trigger"],
                name="uniq_shop_profit_run_range_trigger",
            )
        ]
        indexes = [
            models.Index(fields=["-computed_at"]),
            models.Index(fields=["shop_id", "-computed_at"]),
            models.Index(fields=["trigger", "-computed_at"]),
        ]
        ordering = ["-computed_at", "-id"]

    def __str__(self) -> str:
        return f"{self.shop_id} {self.start_date}~{self.end_date} [{self.trigger}]"


class ProfitJob(models.Model):
    """门户异步毛利计算任务（进度/防重；与 ProfitComputeRun 结果档案分离）。"""

    ST_QUEUED = "queued"
    ST_RUNNING = "running"
    ST_SUCCEEDED = "succeeded"
    ST_FAILED = "failed"
    ST_CANCELLED = "cancelled"
    STATUS_CHOICES = (
        (ST_QUEUED, "排队中"),
        (ST_RUNNING, "计算中"),
        (ST_SUCCEEDED, "成功"),
        (ST_FAILED, "失败"),
        (ST_CANCELLED, "已取消"),
    )
    ACTIVE_STATUSES = (ST_QUEUED, ST_RUNNING)

    id = models.BigAutoField(primary_key=True)
    status = models.CharField(
        max_length=16, choices=STATUS_CHOICES, default=ST_QUEUED, db_index=True
    )
    start_date = models.CharField(max_length=16, db_index=True)
    end_date = models.CharField(max_length=16, db_index=True)
    shop_ids = models.JSONField(default=list, blank=True)
    total_shops = models.PositiveIntegerField(default=0)
    done_shops = models.PositiveIntegerField(default=0)
    failed_shops = models.PositiveIntegerField(default=0)
    current_shop_id = models.CharField(max_length=64, blank=True, default="")
    message = models.CharField(max_length=512, blank=True, default="")
    error = models.CharField(max_length=1024, blank=True, default="")
    shop_results = models.JSONField(default=list, blank=True)
    cancel_requested = models.BooleanField(default=False)
    fetch_alliance = models.BooleanField(default=True)
    force_full_outbound = models.BooleanField(default=False)
    celery_task_id = models.CharField(max_length=64, blank=True, default="")
    created_by = models.CharField(max_length=64, blank=True, default="")
    created_by_user_id = models.PositiveIntegerField(null=True, blank=True, db_index=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    updated_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        db_table = "oversell_profit_job"
        indexes = [
            models.Index(fields=["status", "-updated_at"]),
            models.Index(fields=["-created_at"]),
        ]
        ordering = ["-id"]

    def __str__(self) -> str:
        return f"ProfitJob#{self.id}[{self.status}] {self.done_shops}/{self.total_shops}"

    @property
    def progress_pct(self) -> float:
        total = int(self.total_shops or 0)
        if total <= 0:
            return 0.0
        return round(100.0 * float(self.done_shops or 0) / float(total), 1)


class FinanceSettlementExportJob(models.Model):
    """店铺财务：结算单按订单异步导出（支持全店复用）。"""

    ST_QUEUED = "queued"
    ST_RUNNING = "running"
    ST_SUCCEEDED = "succeeded"
    ST_FAILED = "failed"
    ST_CANCELLED = "cancelled"
    STATUS_CHOICES = (
        (ST_QUEUED, "排队中"),
        (ST_RUNNING, "导出中"),
        (ST_SUCCEEDED, "成功"),
        (ST_FAILED, "失败"),
        (ST_CANCELLED, "已取消"),
    )
    ACTIVE_STATUSES = (ST_QUEUED, ST_RUNNING)

    id = models.BigAutoField(primary_key=True)
    status = models.CharField(
        max_length=16, choices=STATUS_CHOICES, default=ST_QUEUED, db_index=True
    )
    is_all_shops = models.BooleanField(default=False, db_index=True)
    shop_id = models.CharField(max_length=64, blank=True, default="", db_index=True)
    settle_start = models.CharField(max_length=16, db_index=True)
    settle_end = models.CharField(max_length=16, db_index=True)
    shop_ids = models.JSONField(default=list, blank=True)
    total_shops = models.PositiveIntegerField(default=0)
    done_shops = models.PositiveIntegerField(default=0)
    failed_shops = models.PositiveIntegerField(default=0)
    total_statements = models.PositiveIntegerField(default=0)
    done_statements = models.PositiveIntegerField(default=0)
    current_shop_id = models.CharField(max_length=64, blank=True, default="")
    row_count = models.PositiveIntegerField(default=0)
    total_amount = models.FloatField(default=0)
    currency = models.CharField(max_length=16, blank=True, default="MXN")
    file_path = models.CharField(max_length=512, blank=True, default="")
    warnings = models.JSONField(default=list, blank=True)
    message = models.CharField(max_length=512, blank=True, default="")
    error = models.CharField(max_length=1024, blank=True, default="")
    reused_from_job_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    force_refresh = models.BooleanField(default=False)
    cancel_requested = models.BooleanField(default=False)
    celery_task_id = models.CharField(max_length=64, blank=True, default="")
    created_by = models.CharField(max_length=64, blank=True, default="")
    created_by_user_id = models.PositiveIntegerField(null=True, blank=True, db_index=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    updated_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        db_table = "oversell_finance_settlement_export_job"
        indexes = [
            models.Index(
                fields=[
                    "is_all_shops",
                    "settle_start",
                    "settle_end",
                    "status",
                    "-id",
                ],
                name="fin_settle_job_lookup_idx",
            ),
            models.Index(fields=["status", "-updated_at"]),
            models.Index(fields=["-created_at"]),
        ]
        ordering = ["-id"]

    def __str__(self) -> str:
        scope = "all" if self.is_all_shops else (self.shop_id or "?")
        return (
            f"FinanceSettlementExportJob#{self.id}[{self.status}] "
            f"{scope} {self.settle_start}~{self.settle_end}"
        )

    @property
    def progress_pct(self) -> float:
        stmts = int(self.total_statements or 0)
        shops = int(self.total_shops or 0)
        if stmts > 0:
            return round(
                100.0 * float(self.done_statements or 0) / float(stmts), 1
            )
        if shops > 0:
            return round(100.0 * float(self.done_shops or 0) / float(shops), 1)
        if self.status == self.ST_SUCCEEDED:
            return 100.0
        return 0.0


class FinanceOverviewExportRecord(models.Model):
    """店铺财务：同步 Excel 导出存档（默认保留约 30 天，供二次下载）。"""

    KIND_OVERVIEW = "overview"
    KIND_UNSETTLED = "unsettled"
    KIND_CHOICES = (
        (KIND_OVERVIEW, "全店汇总导出"),
        (KIND_UNSETTLED, "未结算明细导出"),
    )

    id = models.BigAutoField(primary_key=True)
    kind = models.CharField(
        max_length=16, choices=KIND_CHOICES, default=KIND_OVERVIEW, db_index=True
    )
    start = models.CharField(max_length=16, blank=True, default="")
    end = models.CharField(max_length=16, blank=True, default="")
    shop_id = models.CharField(max_length=64, blank=True, default="", db_index=True)
    shop_count = models.PositiveIntegerField(default=0)
    filename = models.CharField(max_length=255, blank=True, default="")
    file_path = models.CharField(max_length=512, blank=True, default="")
    file_size = models.PositiveIntegerField(default=0)
    warnings = models.JSONField(default=list, blank=True)
    created_by = models.CharField(max_length=64, blank=True, default="")
    created_by_user_id = models.PositiveIntegerField(
        null=True, blank=True, db_index=True
    )
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        db_table = "oversell_finance_overview_export_record"
        indexes = [
            models.Index(fields=["-created_at"]),
            models.Index(fields=["kind", "-created_at"]),
            models.Index(fields=["created_by_user_id", "-created_at"]),
        ]
        ordering = ["-id"]

    def __str__(self) -> str:
        return (
            f"FinanceOverviewExportRecord#{self.id}[{self.kind}] "
            f"{self.start}~{self.end}"
        )


class StockSyncJob(models.Model):
    """门户/定时异步蓝舸库存同步（进度/防重；与防超卖主轮询解耦）。"""

    ST_QUEUED = "queued"
    ST_RUNNING = "running"
    ST_SUCCEEDED = "succeeded"
    ST_FAILED = "failed"
    ST_CANCELLED = "cancelled"
    STATUS_CHOICES = (
        (ST_QUEUED, "排队中"),
        (ST_RUNNING, "同步中"),
        (ST_SUCCEEDED, "成功"),
        (ST_FAILED, "失败"),
        (ST_CANCELLED, "已取消"),
    )
    ACTIVE_STATUSES = (ST_QUEUED, ST_RUNNING)

    PHASE_QUEUED = "queued"
    PHASE_FETCH = "fetch"
    PHASE_WRITE = "write"
    PHASE_REPLENISH = "replenish"
    PHASE_METRICS = "metrics"
    PHASE_DONE = "done"

    id = models.BigAutoField(primary_key=True)
    status = models.CharField(
        max_length=16, choices=STATUS_CHOICES, default=ST_QUEUED, db_index=True
    )
    phase = models.CharField(max_length=16, blank=True, default=PHASE_QUEUED)
    progress_pct = models.FloatField(default=0.0)
    total_units = models.PositiveIntegerField(default=0)
    done_units = models.PositiveIntegerField(default=0)
    force = models.BooleanField(default=True)
    skip_replenish = models.BooleanField(default=True)
    recompute = models.BooleanField(default=True)
    stock_source = models.CharField(
        max_length=16,
        choices=(
            ("langex", "蓝舸"),
            ("lingxing", "领星"),
            ("xinhong", "芯宏"),
            ("replenish", "待补货推送"),
        ),
        default="langex",
    )
    trigger = models.CharField(max_length=32, blank=True, default="portal")
    message = models.CharField(max_length=512, blank=True, default="")
    error = models.CharField(max_length=1024, blank=True, default="")
    result = models.JSONField(default=dict, blank=True)
    cancel_requested = models.BooleanField(default=False)
    celery_task_id = models.CharField(max_length=64, blank=True, default="")
    created_by = models.CharField(max_length=64, blank=True, default="")
    created_by_user_id = models.PositiveIntegerField(null=True, blank=True, db_index=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    updated_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        db_table = "oversell_stock_sync_job"
        indexes = [
            models.Index(fields=["status", "-updated_at"]),
            models.Index(fields=["-created_at"]),
        ]
        ordering = ["-id"]

    def __str__(self) -> str:
        return (
            f"StockSyncJob#{self.id}[{self.status}/{self.phase}] "
            f"{self.progress_pct}%"
        )


class InventoryAdjustJob(models.Model):
    """消息确认/自动调库存异步任务（与防超卖主轮询解耦）。"""

    ST_QUEUED = "queued"
    ST_RUNNING = "running"
    ST_SUCCEEDED = "succeeded"
    ST_FAILED = "failed"
    ST_CANCELLED = "cancelled"
    STATUS_CHOICES = (
        (ST_QUEUED, "排队中"),
        (ST_RUNNING, "执行中"),
        (ST_SUCCEEDED, "成功"),
        (ST_FAILED, "失败"),
        (ST_CANCELLED, "已取消"),
    )
    ACTIVE_STATUSES = (ST_QUEUED, ST_RUNNING)

    PHASE_QUEUED = "queued"
    PHASE_PLAN = "plan"
    PHASE_APPLY = "apply"
    PHASE_DONE = "done"

    id = models.BigAutoField(primary_key=True)
    status = models.CharField(
        max_length=16, choices=STATUS_CHOICES, default=ST_QUEUED, db_index=True
    )
    phase = models.CharField(max_length=16, blank=True, default=PHASE_QUEUED)
    progress_pct = models.FloatField(default=0.0)
    total_units = models.PositiveIntegerField(default=0)
    done_units = models.PositiveIntegerField(default=0)
    message_id = models.PositiveIntegerField(db_index=True)
    local_sku = models.CharField(max_length=128, blank=True, default="", db_index=True)
    keep_top_n = models.IntegerField(null=True, blank=True)
    avail = models.IntegerField(null=True, blank=True)
    dry_run = models.BooleanField(default=True)
    auto = models.BooleanField(default=False)
    trigger = models.CharField(max_length=32, blank=True, default="portal")
    message = models.CharField(max_length=512, blank=True, default="")
    error = models.CharField(max_length=1024, blank=True, default="")
    result = models.JSONField(default=dict, blank=True)
    cancel_requested = models.BooleanField(default=False)
    celery_task_id = models.CharField(max_length=64, blank=True, default="")
    created_by = models.CharField(max_length=64, blank=True, default="")
    created_by_user_id = models.PositiveIntegerField(null=True, blank=True, db_index=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    updated_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        db_table = "oversell_inventory_adjust_job"
        indexes = [
            models.Index(fields=["status", "-updated_at"]),
            models.Index(fields=["message_id", "status"]),
            models.Index(fields=["-created_at"]),
        ]
        ordering = ["-id"]

    def __str__(self) -> str:
        return (
            f"InventoryAdjustJob#{self.id}[msg={self.message_id} "
            f"{self.status}/{self.phase}] {self.progress_pct}%"
        )


class BulkZeroLinksJob(models.Model):
    """SKU 链接页：零库存一键调零 / 单 SKU 调零（异步）。"""

    ST_QUEUED = "queued"
    ST_RUNNING = "running"
    ST_SUCCEEDED = "succeeded"
    ST_FAILED = "failed"
    ST_CANCELLED = "cancelled"
    STATUS_CHOICES = (
        (ST_QUEUED, "排队中"),
        (ST_RUNNING, "执行中"),
        (ST_SUCCEEDED, "成功"),
        (ST_FAILED, "失败"),
        (ST_CANCELLED, "已取消"),
    )
    ACTIVE_STATUSES = (ST_QUEUED, ST_RUNNING)

    MODE_EMPTY = "empty"
    MODE_ONE = "one"
    MODE_CHOICES = (
        (MODE_EMPTY, "零库存批量"),
        (MODE_ONE, "单 SKU"),
    )

    PHASE_QUEUED = "queued"
    PHASE_PLAN = "plan"
    PHASE_APPLY = "apply"
    PHASE_DONE = "done"

    id = models.BigAutoField(primary_key=True)
    status = models.CharField(
        max_length=16, choices=STATUS_CHOICES, default=ST_QUEUED, db_index=True
    )
    phase = models.CharField(max_length=16, blank=True, default=PHASE_QUEUED)
    progress_pct = models.FloatField(default=0.0)
    total_units = models.PositiveIntegerField(default=0)
    done_units = models.PositiveIntegerField(default=0)
    mode = models.CharField(
        max_length=16, choices=MODE_CHOICES, default=MODE_EMPTY, db_index=True
    )
    local_sku = models.CharField(max_length=128, blank=True, default="", db_index=True)
    limit_skus = models.PositiveIntegerField(default=500)
    dry_run = models.BooleanField(default=False)
    trigger = models.CharField(max_length=32, blank=True, default="portal")
    message = models.CharField(max_length=512, blank=True, default="")
    error = models.CharField(max_length=1024, blank=True, default="")
    result = models.JSONField(default=dict, blank=True)
    cancel_requested = models.BooleanField(default=False)
    celery_task_id = models.CharField(max_length=64, blank=True, default="")
    created_by = models.CharField(max_length=64, blank=True, default="")
    created_by_user_id = models.PositiveIntegerField(null=True, blank=True, db_index=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    updated_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        db_table = "oversell_bulk_zero_links_job"
        indexes = [
            models.Index(fields=["status", "-updated_at"]),
            models.Index(fields=["-created_at"]),
        ]
        ordering = ["-id"]

    def __str__(self) -> str:
        return (
            f"BulkZeroLinksJob#{self.id}[{self.mode}/{self.status}] "
            f"{self.progress_pct}%"
        )


class PendingAddInvDismiss(models.Model):
    """待加库存清单：人工移除的本地 SKU（跨扫描保留）。"""

    local_sku = models.CharField(max_length=128, primary_key=True)
    note = models.CharField(max_length=256, blank=True, default="")
    created_by = models.CharField(max_length=64, blank=True, default="")
    created_by_user_id = models.PositiveIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        db_table = "oversell_pending_add_inv_dismiss"

    def __str__(self) -> str:
        return self.local_sku


class PendingAddInvScanJob(models.Model):
    """SKU 链接页：蓝舸有库存 + 线上缓存库存为 0 的批量扫描任务。"""

    ST_QUEUED = "queued"
    ST_RUNNING = "running"
    ST_SUCCEEDED = "succeeded"
    ST_FAILED = "failed"
    ST_CANCELLED = "cancelled"
    STATUS_CHOICES = (
        (ST_QUEUED, "排队中"),
        (ST_RUNNING, "执行中"),
        (ST_SUCCEEDED, "成功"),
        (ST_FAILED, "失败"),
        (ST_CANCELLED, "已取消"),
    )
    ACTIVE_STATUSES = (ST_QUEUED, ST_RUNNING)

    PHASE_QUEUED = "queued"
    PHASE_REFRESH = "refresh"
    PHASE_SCAN = "scan"
    PHASE_DONE = "done"

    id = models.BigAutoField(primary_key=True)
    status = models.CharField(
        max_length=16, choices=STATUS_CHOICES, default=ST_QUEUED, db_index=True
    )
    phase = models.CharField(max_length=16, blank=True, default=PHASE_QUEUED)
    progress_pct = models.FloatField(default=0.0)
    total_units = models.PositiveIntegerField(default=0)
    done_units = models.PositiveIntegerField(default=0)
    trigger = models.CharField(max_length=32, blank=True, default="portal")
    message = models.CharField(max_length=512, blank=True, default="")
    error = models.CharField(max_length=1024, blank=True, default="")
    result = models.JSONField(default=dict, blank=True)
    cancel_requested = models.BooleanField(default=False)
    celery_task_id = models.CharField(max_length=64, blank=True, default="")
    created_by = models.CharField(max_length=64, blank=True, default="")
    created_by_user_id = models.PositiveIntegerField(null=True, blank=True, db_index=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    updated_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        db_table = "oversell_pending_add_inv_scan_job"
        indexes = [
            models.Index(fields=["status", "-updated_at"]),
            models.Index(fields=["-created_at"]),
        ]
        ordering = ["-id"]

    def __str__(self) -> str:
        return f"PendingAddInvScanJob#{self.id}[{self.status}] {self.progress_pct}%"


class InventoryAdjustLog(models.Model):
    """TikTok 虚拟库存逐链接调整流水。"""

    id = models.BigAutoField(primary_key=True)
    batch_id = models.CharField(max_length=36, blank=True, default="", db_index=True)

    shop_id = models.CharField(max_length=64, db_index=True)
    shop_name = models.CharField(max_length=128, blank=True, default="")
    local_sku = models.CharField(max_length=128, blank=True, default="", db_index=True)
    seller_sku = models.CharField(max_length=256, blank=True, default="", db_index=True)
    product_id = models.CharField(max_length=64, blank=True, default="", db_index=True)
    sku_id = models.CharField(max_length=64, blank=True, default="", db_index=True)

    qty_before = models.IntegerField(null=True, blank=True)
    qty_after = models.IntegerField(default=0)
    dry_run = models.BooleanField(default=False, db_index=True)
    ok = models.BooleanField(default=False, db_index=True)
    skipped = models.BooleanField(default=False)
    error = models.CharField(max_length=512, blank=True, default="")

    trigger = models.CharField(max_length=32, blank=True, default="", db_index=True)
    action_code = models.CharField(max_length=32, blank=True, default="")
    message_id = models.PositiveIntegerField(null=True, blank=True, db_index=True)
    inventory_adjust_job_id = models.PositiveIntegerField(
        null=True, blank=True, db_index=True
    )
    bulk_zero_job_id = models.PositiveIntegerField(null=True, blank=True, db_index=True)
    created_by = models.CharField(max_length=64, blank=True, default="")
    created_by_user_id = models.PositiveIntegerField(null=True, blank=True)

    computed_at = models.DateTimeField(default=timezone.now, db_index=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        db_table = "oversell_inventory_adjust_log"
        indexes = [
            models.Index(fields=["-computed_at"]),
            models.Index(fields=["shop_id", "-computed_at"]),
            models.Index(fields=["local_sku", "-computed_at"]),
            models.Index(fields=["product_id", "-computed_at"]),
        ]
        ordering = ["-id"]

    def __str__(self) -> str:
        return (
            f"InvAdjLog#{self.id}[{self.shop_id}/{self.product_id}/{self.sku_id}] "
            f"→{self.qty_after}"
        )


class ProfitFormulaConfig(models.Model):
    """毛利公式系数（单例：pk=1）。修改后下次计算立即生效。"""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    exchange_rate = models.FloatField(default=0.392126107756254)
    # 尾程额外：每笔订单固定 MXN（与件数无关），计算时 × 汇率 → CNY
    last_mile_extra_mxn = models.FloatField(default=8.0)
    # 样品订单固定尾程 MXN（净销售≈0 的订单）
    sample_last_mile_mxn = models.FloatField(default=49.0)
    refund_rate = models.FloatField(default=0.02)
    platform_commission_rate = models.FloatField(default=0.06)
    last_mile_rate = models.FloatField(default=0.08)
    ad_shop_rate = models.FloatField(default=0.08)
    iva_rate = models.FloatField(default=0.08)
    isr_rate = models.FloatField(default=0.025)
    tax_divisor = models.FloatField(default=1.16)
    wh2_storage_rate = models.FloatField(default=0.02)
    wh3_storage_rate = models.FloatField(default=0.02)
    version_label = models.CharField(max_length=32, blank=True, default="v1")
    note = models.CharField(max_length=255, blank=True, default="")
    updated_by = models.CharField(max_length=64, blank=True, default="")
    updated_at = models.DateTimeField(default=timezone.now)
    exchange_rate_updated_at = models.DateTimeField(null=True, blank=True)
    exchange_rate_source = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        db_table = "oversell_profit_formula_config"

    def __str__(self) -> str:
        return f"ProfitFormula[{self.version_label}]"

    @classmethod
    def get_solo(cls) -> "ProfitFormulaConfig":
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def as_rates(self) -> dict:
        return {
            "exchange_rate": float(self.exchange_rate),
            "last_mile_extra_mxn": float(self.last_mile_extra_mxn),
            "sample_last_mile_mxn": float(self.sample_last_mile_mxn),
            "refund_rate": float(self.refund_rate),
            "platform_commission_rate": float(self.platform_commission_rate),
            "last_mile_rate": float(self.last_mile_rate),
            "ad_shop_rate": float(self.ad_shop_rate),
            "iva_rate": float(self.iva_rate),
            "isr_rate": float(self.isr_rate),
            "tax_divisor": float(self.tax_divisor),
            "wh2_storage_rate": float(self.wh2_storage_rate),
            "wh3_storage_rate": float(self.wh3_storage_rate),
            "version_label": self.version_label or "v1",
        }


class OperatorPerformanceTarget(models.Model):
    """运营月度业绩目标（首页完成进度读取）。"""

    user_id = models.IntegerField(db_index=True)
    period_month = models.CharField(max_length=7, db_index=True)  # YYYY-MM
    target_sales = models.FloatField(default=0)
    target_profit = models.FloatField(default=0)
    target_orders = models.IntegerField(default=0)
    note = models.CharField(max_length=255, blank=True, default="")
    updated_by = models.CharField(max_length=64, blank=True, default="")
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "oversell_operator_performance_target"
        constraints = [
            models.UniqueConstraint(
                fields=["user_id", "period_month"],
                name="uniq_operator_perf_target_month",
            )
        ]

    def __str__(self) -> str:
        return f"OpTarget[{self.user_id}@{self.period_month}]"


class OversellRuleConfig(models.Model):
    """防超卖 / 销量标签规则（单例 pk=1）。页面可改，巡检前 apply 到 config。"""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    values = models.JSONField(default=dict, blank=True)
    note = models.CharField(max_length=255, blank=True, default="")
    updated_by = models.CharField(max_length=64, blank=True, default="")
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "oversell_rule_config"

    def __str__(self) -> str:
        return f"OversellRule[{self.updated_by or 'system'}]"

    @classmethod
    def get_solo(cls) -> "OversellRuleConfig":
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class LangexProduct(models.Model):
    """蓝舸 SKU 主数据（重量/尺寸；毛利操作费用）。"""

    local_sku = models.CharField(max_length=128, unique=True, db_index=True)
    product_name = models.CharField(max_length=512, blank=True, default="")
    weight_kg = models.FloatField(default=0)
    length_cm = models.FloatField(default=0)
    width_cm = models.FloatField(default=0)
    height_cm = models.FloatField(default=0)
    langex_item_id = models.CharField(max_length=64, blank=True, default="")
    source = models.CharField(max_length=256, blank=True, default="langex_api")
    updated_by = models.CharField(max_length=64, blank=True, default="")
    synced_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "oversell_langex_product"
        indexes = [
            models.Index(fields=["-synced_at"]),
            models.Index(fields=["-updated_at"]),
        ]
        ordering = ["local_sku"]

    def __str__(self) -> str:
        return f"{self.local_sku} {self.weight_kg}kg"


class PurchaseHeadwayCost(models.Model):
    """产品信息 / 采购价 / 头程单价（毛利核算用；SKU 唯一）。"""

    local_sku = models.CharField(max_length=128, unique=True, db_index=True)
    platform = models.CharField(max_length=64, blank=True, default="")
    purchase_price = models.FloatField(default=0)
    headway_price = models.FloatField(default=0)
    total_cost = models.FloatField(default=0)
    product_name = models.CharField(max_length=256, blank=True, default="")
    image_key = models.CharField(max_length=128, blank=True, default="")
    image_file = models.CharField(max_length=256, blank=True, default="")
    # 图片来源：excel(老图) / tiktok(商品链接图) / manual(手工上传)；image_prev_file 为被覆盖前的旧图，可回退
    image_source = models.CharField(max_length=16, blank=True, default="excel")
    image_prev_file = models.CharField(max_length=256, blank=True, default="")
    image_tk_uri = models.CharField(max_length=160, blank=True, default="")
    image_updated_at = models.DateTimeField(null=True, blank=True)
    size_cm = models.CharField(max_length=64, blank=True, default="")
    volume_m3 = models.FloatField(default=0)
    weight_kg = models.FloatField(default=0)
    warehouse_op_fee_mxn = models.FloatField(default=0)
    listed_at = models.DateTimeField(null=True, blank=True)
    spu = models.CharField(max_length=64, blank=True, default="", db_index=True)
    spu_name = models.CharField(max_length=256, blank=True, default="")
    project_group = models.CharField(max_length=64, blank=True, default="", db_index=True)
    product_status = models.CharField(max_length=64, blank=True, default="", db_index=True)
    product_tag = models.CharField(max_length=64, blank=True, default="", db_index=True)
    updated_by = models.CharField(max_length=64, blank=True, default="")
    updated_at = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "oversell_purchase_headway_cost"
        indexes = [
            models.Index(fields=["-updated_at"]),
            models.Index(fields=["spu", "local_sku"]),
            models.Index(fields=["project_group", "product_status"]),
        ]
        ordering = ["local_sku"]

    def __str__(self) -> str:
        return f"{self.local_sku} P={self.purchase_price} H={self.headway_price}"


class RefundRateMonth(models.Model):
    """项目组退货率：月份列（如 2025 年 7 月）。"""

    id = models.BigAutoField(primary_key=True)
    year = models.IntegerField(db_index=True)
    month = models.IntegerField(db_index=True)
    label = models.CharField(max_length=32, blank=True, default="")
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "oversell_refund_rate_month"
        constraints = [
            models.UniqueConstraint(
                fields=["year", "month"],
                name="uniq_refund_rate_year_month",
            )
        ]
        ordering = ["year", "month"]

    def __str__(self) -> str:
        return self.label or f"{self.year}-{self.month:02d}"


class ProjectGroupRefundRate(models.Model):
    """项目组 × 月份 退货率单元格。"""

    id = models.BigAutoField(primary_key=True)
    project_group = models.CharField(max_length=64, db_index=True)
    month = models.ForeignKey(
        RefundRateMonth,
        on_delete=models.CASCADE,
        related_name="rates",
    )
    rate = models.FloatField(default=0)
    updated_by = models.CharField(max_length=64, blank=True, default="")
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "oversell_project_group_refund_rate"
        constraints = [
            models.UniqueConstraint(
                fields=["project_group", "month"],
                name="uniq_refund_group_month",
            )
        ]
        ordering = ["project_group"]

    def __str__(self) -> str:
        return f"{self.project_group}@{self.month_id}={self.rate}"


class SkuAliasGroup(models.Model):
    """
    多产品库存共同体：同行「多平台SKU / TK平台SKU / 新供应商SKU」共享库存池。
    日销与标签按共同体汇总；扣库存时在成员间择优。
    """

    id = models.BigAutoField(primary_key=True)
    # 展示用主 SKU（优先多平台列）
    canonical_sku = models.CharField(max_length=128, db_index=True)
    note = models.CharField(max_length=255, blank=True, default="")
    updated_by = models.CharField(max_length=64, blank=True, default="")
    updated_at = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "oversell_sku_alias_group"
        ordering = ["canonical_sku"]

    def __str__(self) -> str:
        return f"AliasGroup#{self.id}:{self.canonical_sku}"


class SkuAliasMember(models.Model):
    ROLE_MULTI = "multi"
    ROLE_TK = "tk"
    ROLE_SUPPLIER = "supplier"
    ROLE_EXTRA = "extra"
    ROLE_CHOICES = (
        (ROLE_MULTI, "多平台SKU"),
        (ROLE_TK, "TK平台SKU"),
        (ROLE_SUPPLIER, "新供应商SKU"),
        (ROLE_EXTRA, "其它别名"),
    )
    # 扣库列优先级：新供应商 > 多平台 > TK/其它（数值越小越优先）
    ROLE_DEDUCT_PRIORITY = {
        ROLE_SUPPLIER: 0,
        ROLE_MULTI: 1,
        ROLE_TK: 2,
        ROLE_EXTRA: 3,
    }

    id = models.BigAutoField(primary_key=True)
    group = models.ForeignKey(
        SkuAliasGroup,
        on_delete=models.CASCADE,
        related_name="members",
    )
    local_sku = models.CharField(max_length=128, unique=True, db_index=True)
    role = models.CharField(
        max_length=16, choices=ROLE_CHOICES, default=ROLE_MULTI, db_index=True
    )

    class Meta:
        db_table = "oversell_sku_alias_member"
        ordering = ["group_id", "role", "local_sku"]

    def __str__(self) -> str:
        return f"{self.local_sku}({self.role})→G{self.group_id}"

    @property
    def deduct_priority(self) -> int:
        return int(self.ROLE_DEDUCT_PRIORITY.get(self.role, 9))


class SkuAliasChangeLog(models.Model):
    """多产品映射：飞书每日同步产生的变更记录（保留 30 天）。"""

    TYPE_ADD = "add"
    TYPE_MODIFY = "modify"
    TYPE_REMOVE = "remove"
    TYPE_BASELINE = "baseline"
    TYPE_CHOICES = (
        (TYPE_ADD, "新增"),
        (TYPE_MODIFY, "修改"),
        (TYPE_REMOVE, "删除"),
        (TYPE_BASELINE, "首次覆盖"),
    )

    id = models.BigAutoField(primary_key=True)
    change_type = models.CharField(max_length=16, choices=TYPE_CHOICES, db_index=True)
    canonical_sku = models.CharField(max_length=128, blank=True, default="", db_index=True)
    before = models.JSONField(default=list, blank=True)
    after = models.JSONField(default=list, blank=True)
    summary = models.CharField(max_length=512, blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        db_table = "oversell_sku_alias_change_log"
        ordering = ["-id"]


class SkuAliasSyncState(models.Model):
    """多产品映射飞书同步状态（单行 pk=1）；last_seen_log_id 为全局已读水位。"""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    last_seen_log_id = models.BigIntegerField(default=0)
    baseline_done = models.BooleanField(default=False)
    last_ok = models.BooleanField(null=True, blank=True)
    last_started_at = models.DateTimeField(null=True, blank=True)
    last_finished_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True, default="")
    last_stats = models.JSONField(default=dict, blank=True)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "oversell_sku_alias_sync_state"

    @classmethod
    def get_solo(cls) -> "SkuAliasSyncState":
        obj, _ = cls.objects.get_or_create(id=1)
        return obj


class SkuNamingRuleDoc(models.Model):
    """商家 SKU 命名规则说明（页面可编辑；解析逻辑以代码为准）。"""

    id = models.BigAutoField(primary_key=True)
    sort_order = models.IntegerField(default=0, db_index=True)
    category = models.CharField(max_length=64, blank=True, default="")
    title = models.CharField(max_length=128, blank=True, default="")
    rule_text = models.TextField(blank=True, default="")
    example_text = models.TextField(blank=True, default="")
    note = models.TextField(blank=True, default="")
    updated_by = models.CharField(max_length=64, blank=True, default="")
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "oversell_sku_naming_rule_doc"
        ordering = ["sort_order", "id"]

    def __str__(self) -> str:
        return f"{self.sort_order}:{self.title or self.category}"


class ListingInventoryCache(models.Model):
    """SKU 链接页：TikTok 线上虚拟库存快照（手动刷新后写入）。"""

    id = models.BigAutoField(primary_key=True)
    shop_id = models.CharField(max_length=64, db_index=True)
    product_id = models.CharField(max_length=64, db_index=True)
    sku_id = models.CharField(max_length=64, db_index=True)
    inventory = models.IntegerField(null=True, blank=True)
    product_status = models.CharField(max_length=64, blank=True, default="")
    error = models.CharField(max_length=512, blank=True, default="")
    fetched_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        db_table = "oversell_listing_inventory_cache"
        constraints = [
            models.UniqueConstraint(
                fields=["shop_id", "product_id", "sku_id"],
                name="uniq_listing_inv_cache",
            )
        ]
        indexes = [
            models.Index(fields=["shop_id", "product_id"]),
        ]

    def __str__(self) -> str:
        return f"{self.shop_id}:{self.product_id}:{self.sku_id}={self.inventory}"


class ListingPriceCache(models.Model):
    """价格调整页：TikTok 链接现价快照（手动「加载现价」后写入）。"""

    id = models.BigAutoField(primary_key=True)
    shop_id = models.CharField(max_length=64, db_index=True)
    product_id = models.CharField(max_length=64, db_index=True)
    sku_id = models.CharField(max_length=64, db_index=True)
    local_sku = models.CharField(max_length=128, blank=True, default="", db_index=True)
    price_mxn = models.FloatField(null=True, blank=True)
    currency = models.CharField(max_length=8, blank=True, default="MXN")
    error = models.CharField(max_length=512, blank=True, default="")
    fetched_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        db_table = "oversell_listing_price_cache"
        constraints = [
            models.UniqueConstraint(
                fields=["shop_id", "product_id", "sku_id"],
                name="uniq_listing_price_cache",
            )
        ]
        indexes = [
            models.Index(fields=["local_sku", "fetched_at"]),
            models.Index(fields=["shop_id", "product_id"]),
        ]

    def __str__(self) -> str:
        return f"{self.shop_id}:{self.product_id}:{self.sku_id}={self.price_mxn}"


class ShopListingSku(models.Model):
    """TikTok 链接落库（ListingLink）：Product API 同步的 shop×product×sku。

    覆盖从未出单的链接；SKU 链接页与订单/映射来源合并展示。
    """

    MATCH_MAP = "map"
    MATCH_NAMING = "naming"
    MATCH_STOCK = "stock"
    MATCH_UNMATCHED = "unmatched"
    MATCH_MANUAL = "manual"
    MATCH_CHOICES = (
        (MATCH_MAP, "映射表"),
        (MATCH_NAMING, "命名规则"),
        (MATCH_STOCK, "库存精确匹配"),
        (MATCH_UNMATCHED, "未匹配"),
        (MATCH_MANUAL, "人工"),
    )

    id = models.BigAutoField(primary_key=True)
    shop_id = models.CharField(max_length=64, db_index=True)
    product_id = models.CharField(max_length=64, db_index=True)
    sku_id = models.CharField(max_length=64, db_index=True)
    seller_sku = models.CharField(max_length=256, blank=True, default="", db_index=True)
    product_title = models.CharField(max_length=512, blank=True, default="")
    product_status = models.CharField(max_length=64, blank=True, default="")
    local_sku = models.CharField(max_length=128, blank=True, default="", db_index=True)
    match_source = models.CharField(
        max_length=16, blank=True, default=MATCH_UNMATCHED, choices=MATCH_CHOICES
    )
    is_active = models.BooleanField(default=True, db_index=True)
    api_update_time = models.BigIntegerField(null=True, blank=True)
    first_seen_at = models.DateTimeField(default=timezone.now)
    last_seen_at = models.DateTimeField(default=timezone.now, db_index=True)
    matched_at = models.DateTimeField(null=True, blank=True)
    synced_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "oversell_shop_listing_sku"
        constraints = [
            models.UniqueConstraint(
                fields=["shop_id", "product_id", "sku_id"],
                name="uniq_shop_listing_sku",
            )
        ]
        indexes = [
            models.Index(fields=["local_sku", "is_active"]),
            models.Index(fields=["shop_id", "seller_sku"]),
            models.Index(fields=["shop_id", "is_active"]),
        ]

    def __str__(self) -> str:
        return f"{self.shop_id}:{self.seller_sku}->{self.local_sku or '?'}"


class ProductCatalogSyncState(models.Model):
    """全量/增量拉品水位（单例）。"""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    last_full_at = models.DateTimeField(null=True, blank=True)
    last_incremental_at = models.DateTimeField(null=True, blank=True)
    last_mode = models.CharField(max_length=16, blank=True, default="")
    last_ok = models.BooleanField(default=False)
    last_stats = models.JSONField(default=dict, blank=True)
    last_error = models.CharField(max_length=512, blank=True, default="")
    # 增量水位：Unix 秒；下次 incremental 用 update_time_ge
    watermark_ts = models.BigIntegerField(null=True, blank=True)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "oversell_product_catalog_sync_state"

    def __str__(self) -> str:
        return f"CatalogSync[{self.last_mode}]"

    @classmethod
    def get_solo(cls) -> "ProductCatalogSyncState":
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class FeishuDirectoryCache(models.Model):
    """飞书通讯录姓名→open_id 缓存（单例）。巡检时刷新，发消息只读库。"""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    users = models.JSONField(
        default=list,
        blank=True,
        help_text="[{name, open_id, user_id}, ...]",
    )
    user_count = models.PositiveIntegerField(default=0)
    scope_dept_count = models.PositiveIntegerField(default=0)
    last_error = models.CharField(max_length=512, blank=True, default="")
    synced_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "oversell_feishu_directory_cache"

    def __str__(self) -> str:
        return f"FeishuDirectory[{self.user_count}]"

    @classmethod
    def get_solo(cls) -> "FeishuDirectoryCache":
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class SkuSellingPriceLimit(models.Model):
    """飞书定价表同步的 SKU 销售限价（对比订单成交价用）。"""

    SOURCE_FEISHU = "feishu"
    SOURCE_UPLOAD = "upload"
    SOURCE_PORTAL = "portal"
    SOURCE_CHOICES = (
        (SOURCE_FEISHU, "飞书"),
        (SOURCE_UPLOAD, "上传"),
        (SOURCE_PORTAL, "门户"),
    )

    local_sku = models.CharField(max_length=128, primary_key=True)
    multi_sku = models.CharField(max_length=128, blank=True, default="", db_index=True)
    tk_sku = models.CharField(max_length=128, blank=True, default="", db_index=True)
    supplier_sku = models.CharField(max_length=128, blank=True, default="")
    product_name = models.CharField(max_length=512, blank=True, default="")
    project_group = models.CharField(max_length=64, blank=True, default="", db_index=True)
    status = models.CharField(max_length=64, blank=True, default="", db_index=True)
    in_transit_qty = models.IntegerField(null=True, blank=True)
    selling_price_mxn = models.FloatField(null=True, blank=True, db_index=True)
    cost_cny = models.FloatField(null=True, blank=True)
    source = models.CharField(
        max_length=16, blank=True, default=SOURCE_FEISHU, choices=SOURCE_CHOICES
    )
    row_hash = models.CharField(max_length=64, blank=True, default="")
    synced_at = models.DateTimeField(null=True, blank=True)
    # 仅当销售限价数值变化时刷新（手工改价 / 飞书价变）
    price_changed_at = models.DateTimeField(null=True, blank=True, db_index=True)
    updated_by = models.CharField(max_length=64, blank=True, default="")
    updated_at = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "oversell_sku_selling_price_limit"
        indexes = [
            models.Index(fields=["project_group", "status"]),
            models.Index(fields=["-synced_at"]),
            models.Index(fields=["-price_changed_at"]),
        ]
        ordering = ["local_sku"]

    def __str__(self) -> str:
        return f"{self.local_sku}={self.selling_price_mxn}"


class SkuLogisticsShipment(models.Model):
    """飞书出货明细：起飞/开船 → 预计到货（默认 +2 个月）。"""

    id = models.BigAutoField(primary_key=True)
    local_sku = models.CharField(max_length=128, blank=True, default="", db_index=True)
    raw_sku = models.CharField(max_length=128, blank=True, default="", db_index=True)
    product_name = models.CharField(max_length=512, blank=True, default="")
    batch_date = models.DateField(null=True, blank=True, db_index=True)
    depart_at = models.DateField(null=True, blank=True, db_index=True)
    eta_at = models.DateField(null=True, blank=True, db_index=True)
    eta_from_sheet = models.DateField(null=True, blank=True)
    eta_is_default = models.BooleanField(default=True)
    qty = models.FloatField(null=True, blank=True)
    piece_qty = models.FloatField(null=True, blank=True)
    weight_kg = models.FloatField(null=True, blank=True)
    volume_m3 = models.FloatField(null=True, blank=True)
    remark = models.CharField(max_length=512, blank=True, default="")
    source = models.CharField(max_length=16, blank=True, default="feishu")
    feishu_row_key = models.CharField(max_length=128, blank=True, default="", unique=True)
    synced_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "oversell_sku_logistics_shipment"
        indexes = [
            models.Index(fields=["local_sku", "eta_at"]),
            models.Index(fields=["depart_at"]),
            models.Index(fields=["-synced_at"]),
        ]
        ordering = ["-depart_at", "-id"]

    def __str__(self) -> str:
        return f"{self.local_sku or self.raw_sku} depart={self.depart_at}"


class PricingRuleConfig(models.Model):
    """调价运行开关（单例 pk=1）。价格调整页可改，执行前 apply 到 pricing.config。"""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    values = models.JSONField(default=dict, blank=True)
    note = models.CharField(max_length=255, blank=True, default="")
    updated_by = models.CharField(max_length=64, blank=True, default="")
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "pricing_rule_config"

    def __str__(self) -> str:
        return f"PricingRule[{self.updated_by or 'system'}]"

    @classmethod
    def get_solo(cls) -> "PricingRuleConfig":
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class SellingPriceSyncState(models.Model):
    """限价/物流飞书同步水位（按 source_key 分表）。"""

    KEY_PRICE = "price"
    KEY_LOGISTICS = "logistics"

    source_key = models.CharField(max_length=32, primary_key=True)
    spreadsheet_token = models.CharField(max_length=128, blank=True, default="")
    sheet_id = models.CharField(max_length=64, blank=True, default="")
    last_ok = models.BooleanField(default=False)
    last_started_at = models.DateTimeField(null=True, blank=True)
    last_finished_at = models.DateTimeField(null=True, blank=True)
    last_row_count = models.IntegerField(default=0)
    last_upserted = models.IntegerField(default=0)
    last_error = models.CharField(max_length=1024, blank=True, default="")
    last_stats = models.JSONField(default=dict, blank=True)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "oversell_selling_price_sync_state"

    def __str__(self) -> str:
        return f"SellingPriceSync[{self.source_key}] ok={self.last_ok}"

