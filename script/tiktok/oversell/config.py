"""防超卖配置：周转按「天」计算（原 14 周 = 98 天）。"""

from __future__ import annotations

from pathlib import Path

# 数据目录（CSV 报表仍落本地；业务数据写入 Django MySQL）
OVERSELL_DIR = Path(__file__).resolve().parent
DATA_DIR = OVERSELL_DIR / "data"
DB_PATH = DATA_DIR / "oversell.db"  # 旧 SQLite 路径，已弃用，仅兼容提示

# 轮询
POLL_INTERVAL_MINUTES = 8
# 多店拉单并发：0=按店铺数动态估算；>0=固定覆盖（调试用）
SHOP_INGEST_WORKERS = 0
# 动态：目标并发 ≈ ceil(店铺数 × 比例)，例 105 店 → 32，且不超过 HARD_CAP
SHOP_INGEST_RATIO = 0.3
SHOP_INGEST_MIN_WORKERS = 2
# I/O 密集：线程上限 ≈ CPU核数 × 系数（拉单多为等网络，可高于核数）
SHOP_INGEST_CPU_FACTOR = 4
# 拉单并发绝对硬顶（与 CPU 顶取小；105×0.3≈32 通常先触比例而非本顶）
SHOP_INGEST_HARD_CAP = 50
# 向线程池逐个 submit 拉单任务的间隔（秒），错开 auth / open-api 齐射；0=关闭
SHOP_INGEST_SUBMIT_INTERVAL_SEC = 0.12
# 防超卖完成后延迟 N 秒再投递后置毛利（profit 队列），错开 loop worker / TikTok 出口
PROFIT_AFTER_OVERSELL_DELAY_SEC = 120
# 三仓出库刷新（领星/芯宏/蓝舸）并行拉取；写 MapTracking 仍按来源优先级
OUTBOUND_WAREHOUSE_PARALLEL = True
PAGE_WORKERS = 30  # 蓝舸库存/出库分页并发
# 待补货执行前拉实时库存：并发宜低，避免 Open API 401/限流
REPLENISH_LANGEX_PAGE_WORKERS = 4

ORDER_LOOKBACK_DAYS = 14  # 首次全量回看天数
ORDER_INCREMENTAL_OVERLAP_HOURS = 6  # 增量时再回看 N 小时防漏
OUTBOUND_LOOKBACK_DAYS = 14  # 首次全量回看天数
OUTBOUND_INCREMENTAL_OVERLAP_DAYS = 1  # 增量时再回看 1 天，防漏单
# 待映射出库：仅 create_date/paid_at 在此天数内视为「近期」，才触发三仓分页 / waybill 补查
PENDING_OUTBOUND_RECENT_DAYS = 7
# 蓝舸 waybill 单号补查每轮上限（防 400+ 串行 HTTP）
LANGEX_WAYBILL_LOOKUP_MAX_PER_RUN = 40
LANGEX_OUTBOUND_LAST_DATE = "langex_outbound_last_date"
LINGXING_OUTBOUND_LAST_DATE = "lingxing_outbound_last_date"
XINHONG_OUTBOUND_LAST_DATE = "xinhong_outbound_last_date"
# 蓝舸库存：默认仅首次（或 --full-stock）全量同步；之后靠新订单本地扣减
STOCK_BASELINE_CURSOR = "langex_stock_baseline_at"
LINGXING_STOCK_BASELINE_CURSOR = "lingxing_stock_baseline_at"
XINHONG_STOCK_BASELINE_CURSOR = "xinhong_stock_baseline_at"
# 距上次蓝舸全量同步超过该小时数则自动对账（防补货/调拨漂移）
STOCK_RECONCILE_HOURS = 24
# 可卖决策用的安全缓冲：effective_avail = max(0, avail - max(件数, V*天数))
STOCK_SAFETY_BUFFER_UNITS = 2
STOCK_SAFETY_BUFFER_DAYS = 1.0
DRY_RUN = True  # True：只生成动作，不调 TikTok 虚拟库存
# 自动调库存：True 时 command 类消息创建后自动执行（是否真改线上仍受 DRY_RUN 约束）
AUTO_ADJUST_INVENTORY = False
# 蓝舸补货：库存同步只打待补标记；门户「待补货清单 → 执行补货」手动推 TikTok
AUTO_REPLENISH_INVENTORY = False
# 补货最小推送量（还原到货量后）；小于此值视为噪声不推
REPLENISH_MIN_DELTA = 1
# 待补货可执行：标记时库存 to >= 原蓝舸 from × 倍数（默认 2.1）
REPLENISH_ELIGIBLE_RATIO = 2.1

# 可卖预算击穿 / 空仓仍出单：紧急全关（实改仍受 DRY_RUN）
BUDGET_BREACH_DETECT = True
BUDGET_BREACH_AUTO_ZERO = True
BUDGET_BREACH_COOLDOWN_SECONDS = 30 * 60  # 同 SKU 同原因最短间隔

# 补货推送：按「店铺」并发（各店独立 app_key/token）；单店内一次读+批量写
REPLENISH_SHOP_WORKERS = 0
REPLENISH_SHOP_RATIO = 0.25  # 约店铺数 1/4，例 50 店 → 13
REPLENISH_SHOP_MIN_WORKERS = 2
REPLENISH_SHOP_CPU_FACTOR = 2
REPLENISH_SHOP_HARD_CAP = 32
# 补货按店并发硬顶（店内已限流读/写；主要防 MySQL 连接与 auth 风暴）
REPLENISH_SHOP_MAX_WORKERS = 18
# 按店并发时，店内并行 get_product（勿用门户默认 16）
REPLENISH_LISTING_FETCH_WORKERS = 6
# 补货写库存：单店内并行改商品数
REPLENISH_PRODUCT_APPLY_WORKERS = 6

# 防超卖「待补货清单 · 执行补货」（多 SKU 整批）：降低 TikTok get_product 并发
# SKU 链接页单 SKU「一键加库存」走 bulk_set + INVENTORY_*，不受下列参数影响
PENDING_LIST_REPLENISH_SHOP_MAX_WORKERS = 2
PENDING_LIST_REPLENISH_SHOP_RATIO = 0.06
PENDING_LIST_REPLENISH_SHOP_MIN_WORKERS = 1
PENDING_LIST_REPLENISH_LISTING_FETCH_WORKERS = 1
PENDING_LIST_REPLENISH_PRODUCT_APPLY_WORKERS = 1
# 待补货批量：每拉一个 get_product 后休眠，减轻 TikTok SSL/断连
PENDING_LIST_REPLENISH_GET_PRODUCT_SLEEP_SEC = 0.45
PENDING_LIST_REPLENISH_FETCH_PRODUCT_BATCH = 80
# 待补货整批：全进程最多同时 get_product（跨店线程池共享，减轻 TikTok SSL 断连）
PENDING_LIST_REPLENISH_TIKTOK_GET_PRODUCT_GLOBAL = 2

# SKU 链接页：单店内并行改库存（每商品一次 get_product + update）
INVENTORY_PRODUCT_WORKERS_PER_SHOP = 4
# 刷新线上库存：按店铺并发拉 get_product 的上限
INVENTORY_FETCH_MAX_WORKERS = 16
# 单次 get_product 波次：按商品去重后每批拉多少个 product（避免按链接分批重复请求）
INVENTORY_FETCH_PRODUCT_BATCH = 400
# 单次刷新库存 API 最多处理的链接数（防误传超大 body）
INVENTORY_FETCH_MAX_LINKS = 10000
# 待加库存清单：近 N 小时内已刷新过库存的链接跳过 API（按链接粒度，非整 SKU）
PENDING_ADD_INV_CACHE_FRESH_HOURS = 48
# 待加库存：刷新阶段并发 get_product 上限（heavy 任务可高于门户单次刷新）
PENDING_ADD_INV_FETCH_MAX_WORKERS = 32
# 待加库存：蓝舸库存 ≤ 该值的 SKU 不刷新 TikTok 线上库存，且不出现在待加库存清单
PENDING_ADD_INV_SKIP_REFRESH_LANGEX_MAX = 5
# 待加库存清单：解析链接时每批 SKU 数（遗留；目录一次扫描后不再使用分批 collect）
PENDING_ADD_INV_COLLECT_CHUNK = 50

# 飞书：应用机器人发个人消息（按系统用户名匹配飞书员工姓名）
FEISHU_APP_ID = ""
FEISHU_APP_SECRET = ""
# 超管额外通知名单：系统用户名（须与飞书员工姓名一致），逗号/换行分隔
FEISHU_NOTIFY_USERNAMES = ""
# 通讯录缓存最长有效期（小时）；巡检时过期才全量拉取部门人员
FEISHU_DIR_SYNC_HOURS = 12
# SKU 链接页：飞书通知链接明细超过该条数时改发 Excel 附件
FEISHU_SKU_LINKS_NOTIFY_EXCEL_MIN_LINKS = 20
# 文本模式最多展示链接行数（超出部分提示见 Excel）
FEISHU_SKU_LINKS_NOTIFY_TEXT_LINK_LIMIT = 30
# 同一 SKU 批量设库存：该秒数内重复完成只发一条飞书（防连点/重复请求）
FEISHU_SKU_LINKS_NOTIFY_DEDUPE_SEC = 120

# TikTok 商品目录全量拉品（Celery Beat；时区固定 Asia/Shanghai）
PRODUCT_CATALOG_FULL_ENABLED = True
PRODUCT_CATALOG_FULL_HOUR = 0
PRODUCT_CATALOG_FULL_MINUTE = 0
# 0=周日 … 6=周六；7=每天
PRODUCT_CATALOG_FULL_DAY_OF_WEEK = 0

# 旧字段仅兼容，推送不再读取
FEISHU_RECEIVE_IDS = ""
FEISHU_RECEIVE_ID_TYPE = "open_id"

# 默认店铺（多店架构；历史数据回填用）
DEFAULT_SHOP_ID = "tk-13"

# 批量写库
DB_BULK_BATCH_SIZE = 500

# 加权日销 V（SKU 标签 / 可卖天数）：3/7/14
# V = 0.5*(近3天/3) + 0.3*(近7天/7) + 0.2*(近14天/14)
WEIGHT_3D = 0.5
WEIGHT_7D = 0.3
WEIGHT_14D = 0.2

# 链接级日销（仅跨店 TopN 分配库存）：3/7，三天 70%、七天 30%
LISTING_V_WEIGHT_3D = 0.7
LISTING_V_WEIGHT_7D = 0.3

# 日销阶梯（单/天）
V_HOT = 20.0
V_MID_HIGH = 5.0
V_MID = 2.0
V_LOW = 0.5

# 周转天数阶梯（原周数 × 7）
DAYS_HEALTHY = 98  # 14 周
DAYS_LONG = 182  # 26 周
DAYS_TOO_LONG = 364  # 52 周

# 生命周期（天）
LIFE_NEW_DAYS = 90  # 3 个月以内算新品
LIFE_MID_DAYS = 180  # 3～6 个月中品，之后老品

# 防超卖动作阈值（可卖天数 = avail / V）
HOT_WARN_DAYS = 7.0
HOT_STRONG_DAYS = 5.0
HOT_EMERGENCY_DAYS = 3.0
# 库存紧张：跨全店保留 TopN，按链接 3/7 日销比例分配蓝舸真库存
HOT_KEEP_TOP_STRONG = 3
HOT_KEEP_TOP_EMERGENCY = 3
ALLOCATE_KEEP_TOP = 3
# 链接分配安全垫：allocatable = max(0, avail - max(件数, ceil(V×天数)))
# 可分配为 0 时全链接调零（含 TopN）；组合装按当前 SKU 自己的 avail/V 扣
ALLOCATE_RESERVE_UNITS = 3
ALLOCATE_RESERVE_DAYS = 0.3

NORMAL_SOFT_DAYS = 7.0
NORMAL_STANDARD_DAYS = 5.0
NORMAL_ESCALATE_DAYS = 3.0
NORMAL_SUGGEST_TOP_SOFT = 5
NORMAL_SUGGEST_TOP_STANDARD = 3
NORMAL_SUGGEST_TOP_ESCALATE = 2

# 告警冷却（秒）：同 SKU+级别+动作重复 push 的最短间隔
ALERT_COOLDOWN_SECONDS = 6 * 3600

# 门户/飞书：同 SKU 待办被忽略/执行/失败后，在此小时内不再新建同类消息
PORTAL_ALERT_REPEAT_SUPPRESS_HOURS = 24

# 门户调零消息：超过该小时数未执行视为过期，执行前强制按当前真库存/链接重算方案
MESSAGE_EXECUTE_STALE_HOURS = 24
# 与消息页「正常 / 即将过期」分界一致：自动调库存仅执行创建未满该小时数的消息
MESSAGE_EXECUTE_FRESH_HOURS = 24

# 自动调库存失败后：同一条门户消息飞书失败通知去重（秒）
FEISHU_INVENTORY_ADJUST_FAIL_NOTIFY_DEDUPE_SEC = 6 * 3600

# 推送（可选）：企微/钉钉 webhook，空则只打日志；飞书个人见 FEISHU_* 
WEBHOOK_URL = ""

# 取消单状态（不计入销量、不扣库存、不要求 tracking；若已预扣则回加）
CANCELLED_STATUSES = frozenset({"CANCELLED", "已取消"})
# 未支付/挂起：通常无 tracking；靠 seller_sku 字典映射后预扣库存（防超卖），不计入日销
UNPAID_STATUSES = frozenset({"UNPAID", "ON_HOLD", "待付款", "挂起"})
MAP_STATUS_CANCELLED_SKIP = "cancelled_skip"  # 取消单无需出库映射
MAP_STATUS_UNPAID_PENDING = "unpaid_pending"  # 未支付且暂无 seller_sku 映射
# 映射优先级：本地 seller_sku 字典 → tracking；tracking 与字典冲突时以 tracking 为准并回写字典


def is_cancelled_status(status: str | None) -> bool:
    if not status:
        return False
    s = str(status).strip()
    if s in CANCELLED_STATUSES:
        return True
    return s.upper() == "CANCELLED"


def is_unpaid_status(status: str | None) -> bool:
    if not status:
        return False
    s = str(status).strip()
    if s in UNPAID_STATUSES:
        return True
    return s.upper() in {"UNPAID", "ON_HOLD"}


def is_non_deduct_status(status: str | None) -> bool:
    """仅取消单不扣；未支付只要已映射到 local_sku 就预扣。"""
    return is_cancelled_status(status)


def shop_ingest_cpu_cap() -> int:
    """
    按本机 CPU 估算拉单线程硬顶（I/O 密集可高于核数）。
    Linux / Windows 均用 os.cpu_count()；容器若限核，以可见逻辑核为准。
    """
    import os

    cpu = int(os.cpu_count() or 2)
    cpu = max(1, cpu)
    factor = max(1, int(SHOP_INGEST_CPU_FACTOR))
    hard = max(1, int(SHOP_INGEST_HARD_CAP))
    return max(int(SHOP_INGEST_MIN_WORKERS), min(hard, cpu * factor))


def resolve_shop_ingest_workers(shop_count: int) -> dict[str, int | str]:
    """
    计算本轮多店拉单 ThreadPool 并发。

    规则：
    1. SHOP_INGEST_WORKERS > 0 → 固定覆盖（仍不超过店铺数与 CPU 顶）
    2. 否则目标 = ceil(店铺数 × SHOP_INGEST_RATIO)，再夹到 [MIN, CPU顶, HARD_CAP, 店铺数]

    返回: workers / shop_count / desired / cpu_cap / mode
    """
    import math

    n = max(0, int(shop_count or 0))
    cpu_cap = shop_ingest_cpu_cap()
    if n <= 0:
        return {
            "workers": 1,
            "shop_count": 0,
            "desired": 1,
            "cpu_cap": cpu_cap,
            "mode": "empty",
        }

    fixed = int(SHOP_INGEST_WORKERS or 0)
    if fixed > 0:
        workers = max(1, min(fixed, n, cpu_cap))
        return {
            "workers": workers,
            "shop_count": n,
            "desired": fixed,
            "cpu_cap": cpu_cap,
            "mode": "fixed",
        }

    ratio = float(SHOP_INGEST_RATIO)
    if ratio <= 0:
        ratio = 0.3
    desired = max(1, int(math.ceil(n * ratio)))
    lo = max(1, int(SHOP_INGEST_MIN_WORKERS))
    # 下限不超过店铺数，避免 1 店被抬到 2
    floor = min(lo, n)
    workers = min(n, max(floor, min(desired, cpu_cap)))
    return {
        "workers": max(1, workers),
        "shop_count": n,
        "desired": desired,
        "cpu_cap": cpu_cap,
        "mode": "auto",
    }


def resolve_replenish_shop_workers(
    shop_count: int,
    *,
    profile: str = "default",
) -> dict[str, int | str]:
    """
    补货推送：按店铺并发数。

    目标 ≈ ceil(涉及店铺数 × REPLENISH_SHOP_RATIO)（默认 1/4）；单店内不并行链接。
    profile=pending_list：待补货清单整批执行，用更低的 PENDING_LIST_REPLENISH_*。
    """
    import math
    import os

    prof = str(profile or "default").strip().lower()
    pending_list = prof == "pending_list"

    n = max(0, int(shop_count or 0))
    cpu = max(1, int(os.cpu_count() or 2))
    factor = max(1, int(REPLENISH_SHOP_CPU_FACTOR))
    hard = max(1, int(REPLENISH_SHOP_HARD_CAP))
    min_w = (
        max(1, int(PENDING_LIST_REPLENISH_SHOP_MIN_WORKERS))
        if pending_list
        else max(1, int(REPLENISH_SHOP_MIN_WORKERS))
    )
    cpu_cap = max(min_w, min(hard, cpu * factor))
    if n <= 0:
        return {
            "workers": 1,
            "shop_count": 0,
            "desired": 1,
            "cpu_cap": cpu_cap,
            "mode": "empty",
            "profile": prof,
        }

    db_cap = max(
        1,
        int(
            PENDING_LIST_REPLENISH_SHOP_MAX_WORKERS
            if pending_list
            else (REPLENISH_SHOP_MAX_WORKERS or 8)
        ),
    )

    fixed = int(REPLENISH_SHOP_WORKERS or 0)
    if fixed > 0:
        workers = max(1, min(fixed, n, cpu_cap, db_cap))
        return {
            "workers": workers,
            "shop_count": n,
            "desired": fixed,
            "cpu_cap": cpu_cap,
            "mode": "fixed",
        }

    ratio = float(
        PENDING_LIST_REPLENISH_SHOP_RATIO if pending_list else REPLENISH_SHOP_RATIO
    )
    if ratio <= 0:
        ratio = 0.1 if pending_list else 0.2
    desired = max(1, int(math.ceil(n * ratio)))
    lo = min_w
    floor = min(lo, n)
    workers = min(n, max(floor, min(desired, cpu_cap)), db_cap)
    return {
        "workers": max(1, workers),
        "shop_count": n,
        "desired": desired,
        "cpu_cap": cpu_cap,
        "mode": "auto",
        "profile": prof,
    }
