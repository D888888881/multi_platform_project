"""调价运行时规则：DB 单例覆盖 pricing.config，价格调整页可改。"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from . import config as cfg

RULE_KEYS: tuple[str, ...] = (
    "DRY_RUN",
    "SYNC_PROMOTION_PRICE",
    "PROMO_SYNC_MODE",
    "PROMO_ONGOING_FLASH_FALLBACK",
)

FIELD_META: list[dict[str, Any]] = [
    {
        "key": "DRY_RUN",
        "group": "runtime",
        "group_label": "运行开关",
        "label": "DRY_RUN 演练模式",
        "hint": "true=只模拟改价，不调用 TikTok；false=真实改零售价/促销价",
        "type": "bool",
    },
    {
        "key": "SYNC_PROMOTION_PRICE",
        "group": "runtime",
        "group_label": "运行开关",
        "label": "同步促销/秒杀价",
        "hint": "改零售价后，同步进行中秒杀/一口价等固定活动价",
        "type": "bool",
    },
    {
        "key": "PROMO_SYNC_MODE",
        "group": "promo",
        "group_label": "促销同步策略",
        "label": "促销价同步模式",
        "hint": "target=促销价直接改成新零售价；ratio=按零售变动比例；step=有 step_pct 时同幅，否则回落 ratio",
        "type": "choice",
        "choices": [
            {"value": "target", "label": "目标价（=新零售价）"},
            {"value": "ratio", "label": "按零售变动比例"},
            {"value": "step", "label": "同幅阶梯（无 step 则按比例）"},
        ],
    },
    {
        "key": "PROMO_ONGOING_FLASH_FALLBACK",
        "group": "promo",
        "group_label": "促销同步策略",
        "label": "进行中秒杀改不了时",
        "hint": "remove=移出秒杀让零售价生效；error=直接失败留给人工",
        "type": "choice",
        "choices": [
            {"value": "remove", "label": "移出秒杀"},
            {"value": "error", "label": "报错留给人工"},
        ],
    },
]

_cache: dict[str, Any] | None = None


def default_values() -> dict[str, Any]:
    return {
        "DRY_RUN": bool(getattr(cfg, "DRY_RUN", True)),
        "SYNC_PROMOTION_PRICE": bool(getattr(cfg, "SYNC_PROMOTION_PRICE", True)),
        "PROMO_SYNC_MODE": str(getattr(cfg, "PROMO_SYNC_MODE", "step") or "step"),
        "PROMO_ONGOING_FLASH_FALLBACK": str(
            getattr(cfg, "PROMO_ONGOING_FLASH_FALLBACK", "remove") or "remove"
        ),
    }


def _meta_by_key() -> dict[str, dict[str, Any]]:
    return {m["key"]: m for m in FIELD_META}


def _coerce(key: str, raw: Any, *, ftype: str) -> Any:
    if ftype == "bool":
        if isinstance(raw, bool):
            return raw
        if isinstance(raw, (int, float)):
            return bool(raw)
        s = str(raw or "").strip().lower()
        if s in {"1", "true", "yes", "on", "y"}:
            return True
        if s in {"0", "false", "no", "off", "n", ""}:
            return False
        raise ValueError(f"{key} 必须是布尔值")
    if ftype == "choice" or ftype == "string":
        return str(raw if raw is not None else "").strip()
    try:
        return float(raw)
    except (TypeError, ValueError) as e:
        raise ValueError(f"{key} 必须是数字") from e


def validate_and_normalize(patch: dict[str, Any]) -> dict[str, Any]:
    meta = _meta_by_key()
    base = default_values()
    try:
        current = load_values(use_cache=False)
        base.update(current)
    except Exception:
        pass

    out = deepcopy(base)
    for key, raw in patch.items():
        if key not in meta:
            continue
        m = meta[key]
        ftype = str(m.get("type") or "string")
        val = _coerce(key, raw, ftype=ftype)
        if ftype == "choice":
            allowed = {str(c["value"]) for c in (m.get("choices") or [])}
            if val not in allowed:
                raise ValueError(
                    f"{m['label']}（{key}）须为: {', '.join(sorted(allowed))}"
                )
        out[key] = val
    return out


def apply_to_config(values: dict[str, Any] | None = None) -> dict[str, Any]:
    """把生效值写回 pricing.config（含可能的多模块副本）。"""
    import sys

    vals = values if values is not None else load_values(use_cache=True)
    targets = {cfg}
    for name, mod in list(sys.modules.items()):
        if mod is None:
            continue
        if name in {"pricing.config", "script.tiktok.pricing.config"} or str(
            name
        ).endswith(".pricing.config"):
            targets.add(mod)
    for mod in targets:
        for key in RULE_KEYS:
            if key in vals:
                setattr(mod, key, vals[key])
    return vals


def invalidate_cache() -> None:
    global _cache
    _cache = None


def load_values(*, use_cache: bool = True) -> dict[str, Any]:
    global _cache
    if use_cache and _cache is not None:
        return deepcopy(_cache)

    values = default_values()
    try:
        from django.apps import apps

        if not apps.ready:
            return values
        from oversell_app.models import PricingRuleConfig

        row = PricingRuleConfig.get_solo()
        stored = row.values if isinstance(row.values, dict) else {}
        for key in RULE_KEYS:
            if key in stored:
                meta = _meta_by_key().get(key) or {}
                try:
                    values[key] = _coerce(
                        key,
                        stored[key],
                        ftype=str(meta.get("type") or "string"),
                    )
                except ValueError:
                    continue
    except Exception:
        pass

    if use_cache:
        _cache = deepcopy(values)
    return deepcopy(values)


def ensure_runtime_config() -> dict[str, Any]:
    """改价执行前调用：加载 DB 并应用到 pricing.config。"""
    vals = load_values(use_cache=False)
    apply_to_config(vals)
    return vals


def save_values(
    patch: dict[str, Any],
    *,
    updated_by: str = "",
    note: str = "",
) -> dict[str, Any]:
    from django.utils import timezone
    from oversell_app.models import PricingRuleConfig

    normalized = validate_and_normalize(patch)
    row = PricingRuleConfig.get_solo()
    row.values = {k: normalized[k] for k in RULE_KEYS}
    if note is not None and str(note).strip():
        row.note = str(note).strip()[:255]
    if updated_by:
        row.updated_by = str(updated_by)[:64]
    row.updated_at = timezone.now()
    row.save()
    invalidate_cache()
    apply_to_config(normalized)
    return normalized


def public_payload() -> dict[str, Any]:
    values = load_values(use_cache=False)
    apply_to_config(values)
    try:
        from oversell_app.models import PricingRuleConfig

        row = PricingRuleConfig.get_solo()
        extra = {
            "note": row.note or "",
            "updated_by": row.updated_by or "",
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        }
    except Exception:
        extra = {"note": "", "updated_by": "", "updated_at": None}

    groups: list[dict[str, Any]] = []
    seen: set[str] = set()
    for m in FIELD_META:
        g = str(m["group"])
        if g in seen:
            continue
        seen.add(g)
        groups.append({"id": g, "label": m["group_label"]})

    return {
        "values": {k: values[k] for k in RULE_KEYS},
        "fields": FIELD_META,
        "groups": groups,
        "logic_summary": (
            "改价先更新零售价，再按开关同步秒杀/一口价活动价；"
            "DRY_RUN=true 时只演练不调 TikTok；"
            "进行中秒杀若禁止改活动价，可按兜底策略移出秒杀或报错。"
        ),
        **extra,
    }
