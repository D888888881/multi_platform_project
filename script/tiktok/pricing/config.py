"""调价引擎配置。"""

from __future__ import annotations

# 默认 DRY_RUN：只演练不真改价。门户「价格调整」页可覆盖并写入 PricingRuleConfig
DRY_RUN = True

# 进度死区：|deviation| ≤ 此值不调价
DEAD_ZONE = 0.15

# 按 sales_tag 的目标消化天数 → target_V = avail / target_days
TARGET_DAYS_BY_TAG: dict[str, int] = {
    "畅销": 21,
    "正常": 35,
    "滞销": 75,
}
DEFAULT_TARGET_DAYS = 35

# 调价阶梯（相对偏差 → 单次幅度）
RAISE_STEPS: tuple[tuple[float, float, str], ...] = (
    (0.50, 0.10, "raise_l3"),
    (0.30, 0.07, "raise_l2"),
    (0.15, 0.04, "raise_l1"),
)
CUT_STEPS: tuple[tuple[float, float, str], ...] = (
    (0.50, 0.10, "cut_l3"),
    (0.30, 0.07, "cut_l2"),
    (0.15, 0.04, "cut_l1"),
)

# 风控：单次最大涨/跌幅（与阶梯取 min）
MAX_RAISE_PCT = 0.15
MAX_CUT_PCT = 0.15

# 7 天累计涨幅护栏（相对基准价，防误操作；非业务上限）
MAX_RAISE_7D_PCT = 0.40

# 联盟佣金估算（保本价 buffer，MX 达人带货常见区间）
AFFILIATE_RATE_ASSUME = 0.10
AFFILIATE_AD_RATE_ASSUME = 0.03

# 消息冷却（同店同 SKU 同方向）
PRICING_COOLDOWN_SECONDS = 24 * 3600

# ── 促销价同步（秒杀 / 一口价活动）──────────────────────────────
# 改零售价后，同步改进行中活动的固定活动价，避免前台仍显示旧促销价
SYNC_PROMOTION_PRICE = True
# step=按 step_pct 同幅调促销价；ratio=按零售价变动比例；target=促销价直接改成 new_price
PROMO_SYNC_MODE = "step"
# 进行中的秒杀(FLASHSALE)平台禁止改活动价时：
# remove=从秒杀中移出该 SKU，让零售价/其他折扣生效；error=直接报错留给人工
PROMO_ONGOING_FLASH_FALLBACK = "remove"

# 近 N 天订单推断当前价 / 锚定链接
LISTING_LOOKBACK_DAYS = 30

# 滞销：已到 floor 仍卖不动 → 只提醒不降价
AT_FLOOR_EPSILON_MXN = 0.50

# ── 涨价场景（业务口径）────────────────────────────────────────
# 场景 A：日销 > 10 且可卖 ≤ 2 个月 → 库存紧张，积极涨价控速
TIGHT_V_THRESHOLD = 10.0
TIGHT_INVENTORY_DAYS = 60  # 2 个月

# 可卖天数越短，涨幅越大（仍受 MAX_RAISE_PCT 约束）
TIGHT_RAISE_STEPS: tuple[tuple[float, float, str], ...] = (
    (14.0, 0.10, "tight_l3"),  # ≤14 天
    (30.0, 0.07, "tight_l2"),  # ≤30 天
    (60.0, 0.05, "tight_l1"),  # ≤60 天
)

# 场景 B：畅销 + 可卖 > 100 天 → 库存充裕，仅温和微调涨价
HOT_LONG_RUNWAY_DAYS = 100.0
HOT_LONG_RUNWAY_MIN_V = 5.0  # 仍在动销才微调
HOT_LONG_RUNWAY_RAISE_PCT = 0.03  # 单次最多约 3%，避免大幅伤销量
