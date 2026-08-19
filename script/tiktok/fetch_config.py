"""各平台 API 拉取并发配置（统一入口，改这里即可）。"""

from __future__ import annotations

# 分页并发（蓝舸库存/出库、领星出库等）
DEFAULT_PAGE_WORKERS = 30

# 详情/逐条解析并发（芯宏出库详情、TikTok 订单详情等）
DETAIL_WORKERS = 30

# Open API 联盟佣金逐单并发
ALLIANCE_WORKERS = 30
