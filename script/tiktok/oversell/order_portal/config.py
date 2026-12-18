"""订单限价比对配置（可用环境变量覆盖）。"""

from __future__ import annotations

import os

# 合计件数达到该阈值时，限价标准再减 MULTI_PIECE_LIMIT_DISCOUNT_MXN
MULTI_PIECE_QTY_THRESHOLD = int(
    os.environ.get("ORDER_PRICE_LIMIT_MULTI_QTY_THRESHOLD", "2") or 2
)

# 多件限价减免（MXN），对齐 datashelper：199×2-20=378
MULTI_PIECE_LIMIT_DISCOUNT_MXN = float(
    os.environ.get("ORDER_PRICE_LIMIT_MULTI_DISCOUNT_MXN", "20") or 20
)

# 销售与限价「符合」容差（MXN）
PRICE_LIMIT_EQUAL_EPS = float(
    os.environ.get("ORDER_PRICE_LIMIT_EQUAL_EPS", "0.005") or 0.005
)

# 带限价状态筛选时，最多在内存中扫描的订单数
LIST_SCAN_CAP = int(os.environ.get("ORDER_PORTAL_LIST_SCAN_CAP", "8000") or 8000)
