"""毛利公式系数：默认值 + Django 单例配置读取。"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

# 与历史 tk_profit_calc 模块常量一致（无库配置时回落）
DEFAULT_RATES: dict[str, Any] = {
    "exchange_rate": 0.392126107756254,
    "last_mile_extra_mxn": 8.0,
    "sample_last_mile_mxn": 49.0,
    "refund_rate": 0.02,
    "platform_commission_rate": 0.06,
    "last_mile_rate": 0.08,
    "ad_shop_rate": 0.08,
    "iva_rate": 0.08,
    "isr_rate": 0.025,
    "tax_divisor": 1.16,
    "wh2_storage_rate": 0.02,
    "wh3_storage_rate": 0.02,
    "version_label": "v1",
}

RATE_FIELDS = (
    "exchange_rate",
    "last_mile_extra_mxn",
    "sample_last_mile_mxn",
    "refund_rate",
    "platform_commission_rate",
    "last_mile_rate",
    "ad_shop_rate",
    "iva_rate",
    "isr_rate",
    "tax_divisor",
    "wh2_storage_rate",
    "wh3_storage_rate",
)

# UI 展示：字段 → (中文名, 说明, 展示为百分比)
RATE_META: list[dict[str, Any]] = [
    {
        "key": "exchange_rate",
        "label": "汇率（MXN→CNY）",
        "hint": "可日更/手动刷新；销售额 = 净销售(MXN) × 汇率",
        "percent": False,
    },
    {
        "key": "last_mile_extra_mxn",
        "label": "尾程额外费用（MXN/单）",
        "hint": "按订单固定扣，与件数无关；再 × 汇率计 CNY",
        "percent": False,
    },
    {
        "key": "sample_last_mile_mxn",
        "label": "样品订单尾程（MXN/单）",
        "hint": "样品单（净销售≈0）尾程固定 MXN，再 × 汇率计 CNY；净销售仍按原价−折扣",
        "percent": False,
    },
    {
        "key": "refund_rate",
        "label": "预估退款率",
        "hint": "退款预估 = 净销售 × 退款率",
        "percent": True,
    },
    {
        "key": "platform_commission_rate",
        "label": "平台佣金率",
        "hint": "平台佣金 = 净销售 × 佣金率",
        "percent": True,
    },
    {
        "key": "last_mile_rate",
        "label": "尾程费率",
        "hint": "尾程 = 销售额(CNY) × 尾程费率",
        "percent": True,
    },
    {
        "key": "ad_shop_rate",
        "label": "店铺广告费率",
        "hint": "广告费 = 销售额(CNY) × 广告费率",
        "percent": True,
    },
    {
        "key": "iva_rate",
        "label": "IVA 税率",
        "hint": "IVA = (净销售-退款)/税基除数 × IVA",
        "percent": True,
    },
    {
        "key": "isr_rate",
        "label": "ISR 税率",
        "hint": "ISR = (净销售-退款)/税基除数 × ISR",
        "percent": True,
    },
    {
        "key": "tax_divisor",
        "label": "税基除数",
        "hint": "通常为 1.16（含税还原）",
        "percent": False,
    },
    {
        "key": "wh2_storage_rate",
        "label": "仓储费率（全仓）",
        "hint": "所有店铺/仓库统一：仓储费 = 销售额(CNY) × 费率，默认 2%",
        "percent": True,
    },
]

_cache: dict[str, Any] | None = None


def invalidate_rates_cache() -> None:
    global _cache
    _cache = None


def default_rates() -> dict[str, Any]:
    return deepcopy(DEFAULT_RATES)


def load_rates(*, use_cache: bool = True) -> dict[str, Any]:
    """读取当前生效公式；Django 未就绪或库无记录时回落默认。"""
    global _cache
    if use_cache and _cache is not None:
        return deepcopy(_cache)

    rates = default_rates()
    try:
        from django.apps import apps

        if not apps.ready:
            return rates
        from oversell_app.models import ProfitFormulaConfig

        cfg = ProfitFormulaConfig.get_solo()
        rates.update(cfg.as_rates())
    except Exception:
        pass

    if use_cache:
        _cache = deepcopy(rates)
    return deepcopy(rates)


def save_rates(
    patch: dict[str, Any],
    *,
    updated_by: str = "",
    note: str = "",
    version_label: str | None = None,
) -> dict[str, Any]:
    """写入单例配置并刷新缓存。"""
    from django.utils import timezone
    from oversell_app.models import ProfitFormulaConfig

    cfg = ProfitFormulaConfig.get_solo()
    for key in RATE_FIELDS:
        if key not in patch:
            continue
        try:
            val = float(patch[key])
        except (TypeError, ValueError) as e:
            raise ValueError(f"{key} 必须是数字") from e
        if key == "exchange_rate" and not (0.01 <= val <= 10):
            raise ValueError("汇率应在 0.01～10 之间")
        if key == "last_mile_extra_mxn" and not (0 <= val <= 500):
            raise ValueError("尾程额外费用应在 0～500 MXN/单")
        if key == "sample_last_mile_mxn" and not (0 <= val <= 500):
            raise ValueError("样品尾程应在 0～500 MXN/单")
        if key == "tax_divisor" and not (1.0 <= val <= 2.0):
            raise ValueError("税基除数应在 1～2 之间")
        if key.endswith("_rate") and not (0 <= val <= 1):
            raise ValueError(f"{key} 比例应在 0～1 之间（如 8% 填 0.08）")
        setattr(cfg, key, val)

    # 全仓统一仓储：改 wh2 时同步 wh3，避免旧字段残留
    if "wh2_storage_rate" in patch and "wh3_storage_rate" not in patch:
        cfg.wh3_storage_rate = float(cfg.wh2_storage_rate)
    elif "wh3_storage_rate" in patch and "wh2_storage_rate" not in patch:
        cfg.wh2_storage_rate = float(cfg.wh3_storage_rate)

    if version_label is not None:
        cfg.version_label = str(version_label).strip() or cfg.version_label
    if note is not None and str(note).strip():
        cfg.note = str(note).strip()[:255]
    if updated_by:
        cfg.updated_by = str(updated_by)[:64]
    cfg.updated_at = timezone.now()
    cfg.save()
    invalidate_rates_cache()
    return {
        **cfg.as_rates(),
        "note": cfg.note,
        "updated_by": cfg.updated_by,
        "updated_at": cfg.updated_at.isoformat() if cfg.updated_at else None,
        "exchange_rate_updated_at": (
            cfg.exchange_rate_updated_at.isoformat()
            if cfg.exchange_rate_updated_at
            else None
        ),
        "exchange_rate_source": cfg.exchange_rate_source or "",
    }


def formula_public_payload() -> dict[str, Any]:
    rates = load_rates(use_cache=False)
    meta = {m["key"]: m for m in RATE_META}
    try:
        from oversell_app.models import ProfitFormulaConfig

        cfg = ProfitFormulaConfig.get_solo()
        extra = {
            "note": cfg.note,
            "updated_by": cfg.updated_by,
            "updated_at": cfg.updated_at.isoformat() if cfg.updated_at else None,
            "exchange_rate_updated_at": (
                cfg.exchange_rate_updated_at.isoformat()
                if cfg.exchange_rate_updated_at
                else None
            ),
            "exchange_rate_source": cfg.exchange_rate_source or "",
        }
    except Exception:
        extra = {
            "note": "",
            "updated_by": "",
            "updated_at": None,
            "exchange_rate_updated_at": None,
            "exchange_rate_source": "",
        }
    return {
        "rates": {k: rates[k] for k in RATE_FIELDS},
        "version_label": rates.get("version_label") or "v1",
        "fields": RATE_META,
        "formula_text": (
            "毛利 = 销售额"
            " − 退款 − 平台佣金 − 达人佣金 − 达人广告佣金"
            " − 尾程 − 尾程额外(或样品尾程) − IVA − ISR − 广告费 − 仓操作费 − 仓储费(销售额×费率) − 采购 − 头程"
        ),
        **extra,
        "field_meta": meta,
    }
