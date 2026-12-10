"""限价管理默认配置（可用环境变量覆盖）。"""

from __future__ import annotations

import os

# 飞书：TK及多平台共享产品价格 / 定价表
PRICE_SPREADSHEET_TOKEN = os.environ.get(
    "SELLING_PRICE_FEISHU_SPREADSHEET",
    "AkiusAjMihYZz2tY0a6cNxdrnDc",
).strip()
PRICE_SHEET_ID = os.environ.get("SELLING_PRICE_FEISHU_SHEET", "A1Zy9F").strip()

# 飞书：墨西哥出货费用明细
LOGISTICS_SPREADSHEET_TOKEN = os.environ.get(
    "SELLING_PRICE_LOGISTICS_SPREADSHEET",
    "FK6CsE97ehV84JtDzNcciwjLnFb",
).strip()
LOGISTICS_SHEET_ID = os.environ.get(
    "SELLING_PRICE_LOGISTICS_SHEET",
    "0rrWNo",
).strip()

# 起飞/开船后默认到货月数
ETA_MONTHS = int(os.environ.get("SELLING_PRICE_ETA_MONTHS", "2") or 2)

# 订单成交价对比回看天数
ORDER_COMPARE_LOOKBACK_DAYS = int(
    os.environ.get("SELLING_PRICE_ORDER_LOOKBACK_DAYS", "14") or 14
)

# 视为持平的容差（MXN）
PRICE_EQUAL_EPS = float(os.environ.get("SELLING_PRICE_EQUAL_EPS", "0.5") or 0.5)

# 近期到货提醒：eta 落在今天起 N 天内
ARRIVAL_ALERT_DAYS = int(os.environ.get("SELLING_PRICE_ARRIVAL_ALERT_DAYS", "14") or 14)

# 近期限价同步提醒：synced_at 落在近 N 天
PRICE_UPDATE_ALERT_DAYS = int(
    os.environ.get("SELLING_PRICE_UPDATE_ALERT_DAYS", "7") or 7
)

# 表头别名 → 内部字段（飞书/上传通用）
PRICE_HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    "multi_sku": ("多平台sku", "多平台 sku", "参考sku", "货号"),
    "tk_sku": ("tk平台sku", "tk sku", "tiktok sku"),
    "supplier_sku": ("新供应商sku", "供应商sku", "邮政库房sku", "库房sku", "备货供应商sku"),
    "product_name": ("货号名称", "品名", "产品名称", "商品名称"),
    "project_group": ("项目组",),
    "status": ("状态", "产品状态"),
    "in_transit_qty": ("在途数量", "在途", "在途件数"),
    "selling_price_mxn": ("售价", "销售限价", "限价", "tk售价", "定价"),
    "cost_cny": ("产品成本", "采购成本", "成本", "头程", "头程费"),
}

LOGISTICS_HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    "batch_date": ("日期",),
    "raw_sku": ("sku", "货号", "多平台sku"),
    "product_name": ("品名", "货号名称", "产品名称"),
    "qty": ("数量", "箱数"),
    "piece_qty": ("件数",),
    "weight_kg": ("重量", "重量kg", "毛重"),
    "volume_m3": ("体积", "体积m3"),
    "depart_at": ("起飞/开船时间", "起飞开船时间", "起飞", "开船", "开航"),
    "eta_from_sheet": ("预计到货", "到货", "预计到货时间"),
    "remark": ("备注",),
}
