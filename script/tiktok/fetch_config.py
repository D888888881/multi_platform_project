"""各平台 API 拉取并发配置（统一入口，改这里即可）。"""

from __future__ import annotations

# 分页并发（蓝舸库存/出库、领星出库等）
DEFAULT_PAGE_WORKERS = 30

# 详情/逐条解析并发（芯宏出库详情、TikTok 订单详情等）
DETAIL_WORKERS = 30

# Open API 联盟佣金逐单并发
ALLIANCE_WORKERS = 30

# 芯宏 WMS OrderSearch：每批 platformOrderCodeList 上限（接口文档常见为 20）
XINHONG_ORDER_SEARCH_BATCH = 20
# 多批 OrderSearch 并发（单批仍 ≤20 单；过大易限流）
XINHONG_ORDER_SEARCH_WORKERS = 12
# 芯宏 WMS OrderListPage：每页条数（文档最大 50）
XINHONG_ORDER_LIST_PAGE_SIZE = 50
# createdAt 单次查询最大跨度（天，含首尾）
XINHONG_ORDER_LIST_MAX_SPAN_DAYS = 10
# OrderListPage 为主路径时，是否再用 OrderSearch 补本地平台单（易刷屏且多数为 0 命中）
XINHONG_OUTBOUND_SUPPLEMENT_ORDER_SEARCH = False
# WMS 网关 502/503/504 重试次数（含首次请求）
XINHONG_WMS_GATEWAY_RETRIES = 4
# OrderListPage 翻页间隔（秒），减轻深分页压网关
XINHONG_ORDER_LIST_PAGE_SLEEP_SEC = 0.4

# 同时打 auth.tiktok-shops.com 刷新 token 的上限（补货/多店并行）
TIKTOK_AUTH_REFRESH_MAX_CONCURRENT = 4
# 进程内信任 Shop 表 access_token 的时长（秒）；过期后仍可用，401 再 refresh
TIKTOK_DB_TOKEN_TRUST_SECONDS = 1800
# token/refresh 连接与读超时（connect 过短易 auth ConnectTimeout）
TIKTOK_AUTH_CONNECT_TIMEOUT = 30
TIKTOK_AUTH_READ_TIMEOUT = 60
# 进入 refresh 前随机等待上限（秒），错开齐射
TIKTOK_AUTH_REFRESH_JITTER_SEC = 0.4

# open-api.tiktokglobalshop.com：connect 建连 / read 等响应（秒）
TIKTOK_OPEN_API_CONNECT_TIMEOUT = 25
TIKTOK_OPEN_API_READ_TIMEOUT = 90
