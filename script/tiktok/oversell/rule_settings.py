"""防超卖运行时规则：DB 单例覆盖 config 默认值，页面可动态调整。"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from . import config as cfg

# 可被页面修改的字段（其余如路径、状态集合仍固定在 config.py）
RULE_KEYS: tuple[str, ...] = (
    "DRY_RUN",
    "AUTO_ADJUST_INVENTORY",
    "BUDGET_BREACH_DETECT",
    "BUDGET_BREACH_AUTO_ZERO",
    "BUDGET_BREACH_COOLDOWN_SECONDS",
    "STOCK_SAFETY_BUFFER_UNITS",
    "STOCK_SAFETY_BUFFER_DAYS",
    "REPLENISH_ELIGIBLE_RATIO",
    "ALERT_COOLDOWN_SECONDS",
    "WEIGHT_3D",
    "WEIGHT_7D",
    "WEIGHT_14D",
    "V_HOT",
    "V_MID_HIGH",
    "V_MID",
    "V_LOW",
    "DAYS_HEALTHY",
    "DAYS_LONG",
    "DAYS_TOO_LONG",
    "LIFE_NEW_DAYS",
    "LIFE_MID_DAYS",
    "LISTING_V_WEIGHT_3D",
    "LISTING_V_WEIGHT_7D",
    "ALLOCATE_KEEP_TOP",
    "ALLOCATE_RESERVE_UNITS",
    "ALLOCATE_RESERVE_DAYS",
    "HOT_WARN_DAYS",
    "HOT_STRONG_DAYS",
    "HOT_EMERGENCY_DAYS",
    "HOT_KEEP_TOP_STRONG",
    "HOT_KEEP_TOP_EMERGENCY",
    "NORMAL_SOFT_DAYS",
    "NORMAL_STANDARD_DAYS",
    "NORMAL_ESCALATE_DAYS",
    "NORMAL_SUGGEST_TOP_SOFT",
    "NORMAL_SUGGEST_TOP_STANDARD",
    "NORMAL_SUGGEST_TOP_ESCALATE",
    "FEISHU_APP_ID",
    "FEISHU_APP_SECRET",
    "FEISHU_NOTIFY_USERNAMES",
    "FEISHU_DIR_SYNC_HOURS",
    "PRODUCT_CATALOG_FULL_ENABLED",
    "PRODUCT_CATALOG_FULL_HOUR",
    "PRODUCT_CATALOG_FULL_MINUTE",
    "PRODUCT_CATALOG_FULL_DAY_OF_WEEK",
)

FIELD_META: list[dict[str, Any]] = [
    {
        "key": "DRY_RUN",
        "group": "runtime",
        "group_label": "运行开关",
        "label": "DRY_RUN 建议模式",
        "hint": "true=不改 TikTok 虚拟库存（可自动演练）；false=允许真实改库存",
        "type": "bool",
    },
    {
        "key": "AUTO_ADJUST_INVENTORY",
        "group": "runtime",
        "group_label": "运行开关",
        "label": "自动调库存",
        "hint": "开启后：可执行消息创建即自动执行（含待确认档）；是否真改线上仍看 DRY_RUN。关闭则需人工在消息页确认",
        "type": "bool",
    },
    {
        "key": "BUDGET_BREACH_DETECT",
        "group": "runtime",
        "group_label": "运行开关",
        "label": "可卖预算击穿检测",
        "hint": "TopN 写入真库存后记账；出单净额超过预算，或空仓仍出单时告警/紧急全关",
        "type": "bool",
    },
    {
        "key": "BUDGET_BREACH_AUTO_ZERO",
        "group": "runtime",
        "group_label": "运行开关",
        "label": "预算击穿自动全关",
        "hint": "检测到击穿/空仓动销后立刻将该共同体全部链接调 0；是否真改线上仍看 DRY_RUN",
        "type": "bool",
    },
    {
        "key": "BUDGET_BREACH_COOLDOWN_SECONDS",
        "group": "runtime",
        "group_label": "运行开关",
        "label": "预算击穿冷却（秒）",
        "hint": "同一 SKU 同一原因重复紧急全关的最短间隔，默认 1800=30 分钟",
        "type": "number",
        "min": 60,
        "max": 86400,
    },
    {
        "key": "STOCK_SAFETY_BUFFER_UNITS",
        "group": "runtime",
        "group_label": "运行开关",
        "label": "库存安全缓冲（件）",
        "hint": "决策 avail 至少再扣这么多件",
        "type": "number",
        "min": 0,
        "max": 1000,
    },
    {
        "key": "STOCK_SAFETY_BUFFER_DAYS",
        "group": "runtime",
        "group_label": "运行开关",
        "label": "库存安全缓冲（天）",
        "hint": "额外扣 V×天数；最终缓冲=max(件数, V×天数)",
        "type": "number",
        "min": 0,
        "max": 30,
    },
    {
        "key": "REPLENISH_ELIGIBLE_RATIO",
        "group": "runtime",
        "group_label": "运行开关",
        "label": "待补货可执行倍数",
        "hint": "标记时库存 ≥ 原蓝舸×该倍数才可执行补货，默认 2.1；推送量仍为 to−from",
        "type": "number",
        "min": 1,
        "max": 20,
    },
    {
        "key": "ALERT_COOLDOWN_SECONDS",
        "group": "runtime",
        "group_label": "运行开关",
        "label": "告警冷却（秒）",
        "hint": "同 SKU+同级别重复推送的最短间隔，默认 7200=2小时",
        "type": "number",
        "min": 0,
        "max": 86400,
    },
    {
        "key": "WEIGHT_3D",
        "group": "sku_velocity",
        "group_label": "SKU 加权日销（标签/可卖天数）",
        "label": "近3日权重",
        "hint": "V = w3×(近3天/3) + w7×(近7天/7) + w14×(近14天/14)，权重会自动归一",
        "type": "number",
        "min": 0,
        "max": 1,
    },
    {
        "key": "WEIGHT_7D",
        "group": "sku_velocity",
        "group_label": "SKU 加权日销（标签/可卖天数）",
        "label": "近7日权重",
        "hint": "默认 0.3",
        "type": "number",
        "min": 0,
        "max": 1,
    },
    {
        "key": "WEIGHT_14D",
        "group": "sku_velocity",
        "group_label": "SKU 加权日销（标签/可卖天数）",
        "label": "近14日权重",
        "hint": "默认 0.2",
        "type": "number",
        "min": 0,
        "max": 1,
    },
    {
        "key": "V_HOT",
        "group": "sales_tag",
        "group_label": "销量标签阈值",
        "label": "高销门槛 V_HOT",
        "hint": "日销≥此值视为高销档（畅销需同时周转健康），默认 20",
        "type": "number",
        "min": 0,
        "max": 1000,
    },
    {
        "key": "V_MID_HIGH",
        "group": "sales_tag",
        "group_label": "销量标签阈值",
        "label": "中高销门槛",
        "hint": "默认 5",
        "type": "number",
        "min": 0,
        "max": 1000,
    },
    {
        "key": "V_MID",
        "group": "sales_tag",
        "group_label": "销量标签阈值",
        "label": "中销门槛",
        "hint": "默认 2",
        "type": "number",
        "min": 0,
        "max": 1000,
    },
    {
        "key": "V_LOW",
        "group": "sales_tag",
        "group_label": "销量标签阈值",
        "label": "低销门槛",
        "hint": "默认 0.5；低于此为极低",
        "type": "number",
        "min": 0,
        "max": 1000,
    },
    {
        "key": "DAYS_HEALTHY",
        "group": "sales_tag",
        "group_label": "销量标签阈值",
        "label": "周转健康上限（天）",
        "hint": "可卖天数≤此值算健康，默认 98（14周）",
        "type": "number",
        "min": 1,
        "max": 2000,
    },
    {
        "key": "DAYS_LONG",
        "group": "sales_tag",
        "group_label": "销量标签阈值",
        "label": "周转偏长上限（天）",
        "hint": "默认 182（26周）",
        "type": "number",
        "min": 1,
        "max": 2000,
    },
    {
        "key": "DAYS_TOO_LONG",
        "group": "sales_tag",
        "group_label": "销量标签阈值",
        "label": "周转过长上限（天）",
        "hint": "超过此值或 V=0 视为积压，默认 364",
        "type": "number",
        "min": 1,
        "max": 5000,
    },
    {
        "key": "LIFE_NEW_DAYS",
        "group": "sales_tag",
        "group_label": "销量标签阈值",
        "label": "新品天数",
        "hint": "首次动销起≤此天数=新品，默认 90",
        "type": "number",
        "min": 1,
        "max": 730,
    },
    {
        "key": "LIFE_MID_DAYS",
        "group": "sales_tag",
        "group_label": "销量标签阈值",
        "label": "中品天数上限",
        "hint": "新品～此天数=中品，之后老品，默认 180",
        "type": "number",
        "min": 1,
        "max": 730,
    },
    {
        "key": "LISTING_V_WEIGHT_3D",
        "group": "listing_alloc",
        "group_label": "链接分配日销（仅 TopN）",
        "label": "链接近3日权重",
        "hint": "仅用于跨店 TopN 排名与分配比例，默认 0.7",
        "type": "number",
        "min": 0,
        "max": 1,
    },
    {
        "key": "LISTING_V_WEIGHT_7D",
        "group": "listing_alloc",
        "group_label": "链接分配日销（仅 TopN）",
        "label": "链接近7日权重",
        "hint": "默认 0.3",
        "type": "number",
        "min": 0,
        "max": 1,
    },
    {
        "key": "ALLOCATE_KEEP_TOP",
        "group": "listing_alloc",
        "group_label": "链接分配日销（仅 TopN）",
        "label": "默认保留 TopN",
        "hint": "分配入口默认 Top 数，通常与畅销 Keep 一致",
        "type": "int",
        "min": 1,
        "max": 20,
    },
    {
        "key": "ALLOCATE_RESERVE_UNITS",
        "group": "listing_alloc",
        "group_label": "链接分配日销（仅 TopN）",
        "label": "分配预留件数",
        "hint": "链接实写前至少预留件数；最终预留=max(件数, ceil(V×天数))，默认 3",
        "type": "number",
        "min": 0,
        "max": 1000,
    },
    {
        "key": "ALLOCATE_RESERVE_DAYS",
        "group": "listing_alloc",
        "group_label": "链接分配日销（仅 TopN）",
        "label": "分配预留天数",
        "hint": "按 SKU 日销 V 预留天数；默认 0.3。可分配=0 时全链接调零",
        "type": "number",
        "min": 0,
        "max": 30,
    },
    {
        "key": "HOT_WARN_DAYS",
        "group": "hot_action",
        "group_label": "畅销防超卖动作",
        "label": "预警可卖天数",
        "hint": "≤此天只推消息不改库存，默认 7",
        "type": "number",
        "min": 0,
        "max": 60,
    },
    {
        "key": "HOT_STRONG_DAYS",
        "group": "hot_action",
        "group_label": "畅销防超卖动作",
        "label": "强告警可卖天数",
        "hint": "≤此天跨店 TopN 分配+其余调零，默认 5",
        "type": "number",
        "min": 0,
        "max": 60,
    },
    {
        "key": "HOT_EMERGENCY_DAYS",
        "group": "hot_action",
        "group_label": "畅销防超卖动作",
        "label": "紧急可卖天数",
        "hint": "≤此天紧急分配调零，默认 3",
        "type": "number",
        "min": 0,
        "max": 60,
    },
    {
        "key": "HOT_KEEP_TOP_STRONG",
        "group": "hot_action",
        "group_label": "畅销防超卖动作",
        "label": "强告警保留 TopN",
        "hint": "默认 3",
        "type": "int",
        "min": 1,
        "max": 20,
    },
    {
        "key": "HOT_KEEP_TOP_EMERGENCY",
        "group": "hot_action",
        "group_label": "畅销防超卖动作",
        "label": "紧急保留 TopN",
        "hint": "默认 3",
        "type": "int",
        "min": 1,
        "max": 20,
    },
    {
        "key": "NORMAL_SOFT_DAYS",
        "group": "normal_action",
        "group_label": "正常标签动作",
        "label": "软告警可卖天数",
        "hint": "≤此天待人工确认，默认 7",
        "type": "number",
        "min": 0,
        "max": 60,
    },
    {
        "key": "NORMAL_STANDARD_DAYS",
        "group": "normal_action",
        "group_label": "正常标签动作",
        "label": "标准告警可卖天数",
        "hint": "默认 5",
        "type": "number",
        "min": 0,
        "max": 60,
    },
    {
        "key": "NORMAL_ESCALATE_DAYS",
        "group": "normal_action",
        "group_label": "正常标签动作",
        "label": "升级告警可卖天数",
        "hint": "默认 3",
        "type": "number",
        "min": 0,
        "max": 60,
    },
    {
        "key": "NORMAL_SUGGEST_TOP_SOFT",
        "group": "normal_action",
        "group_label": "正常标签动作",
        "label": "软告警建议 TopN",
        "hint": "默认 5",
        "type": "int",
        "min": 1,
        "max": 20,
    },
    {
        "key": "NORMAL_SUGGEST_TOP_STANDARD",
        "group": "normal_action",
        "group_label": "正常标签动作",
        "label": "标准告警建议 TopN",
        "hint": "默认 3",
        "type": "int",
        "min": 1,
        "max": 20,
    },
    {
        "key": "NORMAL_SUGGEST_TOP_ESCALATE",
        "group": "normal_action",
        "group_label": "正常标签动作",
        "label": "升级告警建议 TopN",
        "hint": "默认 2",
        "type": "int",
        "min": 1,
        "max": 20,
    },
    {
        "key": "FEISHU_APP_ID",
        "group": "feishu",
        "group_label": "飞书通知",
        "label": "飞书 App ID",
        "hint": "自建应用 App ID；需开通机器人 + 读通讯录 + 发消息权限",
        "type": "string",
    },
    {
        "key": "FEISHU_APP_SECRET",
        "group": "feishu",
        "group_label": "飞书通知",
        "label": "飞书 App Secret",
        "hint": "应用密钥",
        "type": "string",
        "secret": True,
    },
    {
        "key": "FEISHU_NOTIFY_USERNAMES",
        "group": "feishu",
        "group_label": "飞书通知",
        "label": "超管抄送用户名",
        "hint": "凡在此列名的账号，每次飞书推送（含巡检新建消息、补货/调库存等）都会收到；可填登录用户名、显示名或飞书员工姓名；用英文逗号 , 或中文逗号 ， 分隔均可。店铺运营另按绑店推送",
        "type": "string",
    },
    {
        "key": "FEISHU_DIR_SYNC_HOURS",
        "group": "feishu",
        "group_label": "飞书通知",
        "label": "通讯录缓存时长（小时）",
        "hint": "自动刷新间隔；也可点下方「立即刷新通讯录」。发消息只读缓存。默认 12",
        "type": "number",
        "min": 1,
        "max": 168,
    },
    {
        "key": "PRODUCT_CATALOG_FULL_ENABLED",
        "group": "catalog",
        "group_label": "商品目录同步",
        "label": "启用全量拉品定时任务",
        "hint": "从 TikTok 拉全店商品/SKU 到本地目录（ShopListingSku）；保存后立即更新 Celery Beat",
        "type": "bool",
    },
    {
        "key": "PRODUCT_CATALOG_FULL_HOUR",
        "group": "catalog",
        "group_label": "商品目录同步",
        "label": "全量执行时刻（时，北京时间）",
        "hint": "0–23；与下方「分」「星期」组合为 cron",
        "type": "int",
        "min": 0,
        "max": 23,
    },
    {
        "key": "PRODUCT_CATALOG_FULL_MINUTE",
        "group": "catalog",
        "group_label": "商品目录同步",
        "label": "全量执行时刻（分，北京时间）",
        "hint": "0–59；默认 0 即凌晨",
        "type": "int",
        "min": 0,
        "max": 59,
    },
    {
        "key": "PRODUCT_CATALOG_FULL_DAY_OF_WEEK",
        "group": "catalog",
        "group_label": "商品目录同步",
        "label": "全量执行星期",
        "hint": "0=周日 … 6=周六；7=每天。增量仍为每 6 小时（0/6/12/18:40 北京时间）",
        "type": "int",
        "min": 0,
        "max": 7,
    },
]

_cache: dict[str, Any] | None = None
_applied_token: str | None = None


def default_values() -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key in RULE_KEYS:
        out[key] = getattr(cfg, key)
    return out


def _coerce(key: str, raw: Any, *, ftype: str) -> Any:
    if ftype == "bool":
        if isinstance(raw, bool):
            return raw
        if isinstance(raw, (int, float)):
            return bool(raw)
        s = str(raw).strip().lower()
        if s in {"1", "true", "yes", "y", "on"}:
            return True
        if s in {"0", "false", "no", "n", "off"}:
            return False
        raise ValueError(f"{key} 必须是布尔值")
    if ftype == "string":
        return str(raw if raw is not None else "").strip()
    if ftype == "int":
        try:
            return int(float(raw))
        except (TypeError, ValueError) as e:
            raise ValueError(f"{key} 必须是整数") from e
    try:
        return float(raw)
    except (TypeError, ValueError) as e:
        raise ValueError(f"{key} 必须是数字") from e


def _meta_by_key() -> dict[str, dict[str, Any]]:
    return {m["key"]: m for m in FIELD_META}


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
        val = _coerce(key, raw, ftype=str(m.get("type") or "number"))
        if m.get("type") not in {"bool", "string"}:
            lo = m.get("min")
            hi = m.get("max")
            if lo is not None and val < lo:
                raise ValueError(f"{m['label']}（{key}）不能小于 {lo}")
            if hi is not None and val > hi:
                raise ValueError(f"{m['label']}（{key}）不能大于 {hi}")
        out[key] = val

    # 畅销/正常阈值应递减：warn ≥ strong ≥ emergency
    if not (
        float(out["HOT_WARN_DAYS"])
        >= float(out["HOT_STRONG_DAYS"])
        >= float(out["HOT_EMERGENCY_DAYS"])
    ):
        raise ValueError("畅销阈值需满足：预警天数 ≥ 强告警 ≥ 紧急")
    if not (
        float(out["NORMAL_SOFT_DAYS"])
        >= float(out["NORMAL_STANDARD_DAYS"])
        >= float(out["NORMAL_ESCALATE_DAYS"])
    ):
        raise ValueError("正常阈值需满足：软告警 ≥ 标准 ≥ 升级")
    if not (
        float(out["DAYS_HEALTHY"])
        < float(out["DAYS_LONG"])
        < float(out["DAYS_TOO_LONG"])
    ):
        raise ValueError("周转天数需满足：健康 < 偏长 < 过长")
    if float(out["LIFE_NEW_DAYS"]) >= float(out["LIFE_MID_DAYS"]):
        raise ValueError("新品天数须小于中品天数上限")

    w_sku = float(out["WEIGHT_3D"]) + float(out["WEIGHT_7D"]) + float(out["WEIGHT_14D"])
    if w_sku <= 1e-12:
        raise ValueError("SKU 日销三项权重之和不能为 0")
    w_list = float(out["LISTING_V_WEIGHT_3D"]) + float(out["LISTING_V_WEIGHT_7D"])
    if w_list <= 1e-12:
        raise ValueError("链接日销两项权重之和不能为 0")

    return out


def apply_to_config(values: dict[str, Any] | None = None) -> dict[str, Any]:
    """把生效值写回 oversell.config 模块属性，供现有 cfg.XXX 读取。"""
    import sys

    global _applied_token
    vals = values if values is not None else load_values(use_cache=True)
    # 可能同时存在 oversell.config 与 script.tiktok.oversell.config 两份模块对象；
    # 只写其中一份会导致 AUTO_ADJUST 等开关“页面已开、巡检仍关”。
    targets = {cfg}
    for name, mod in list(sys.modules.items()):
        if mod is None:
            continue
        if name in {"oversell.config", "script.tiktok.oversell.config"} or str(
            name
        ).endswith(".oversell.config"):
            targets.add(mod)
    for mod in targets:
        for key in RULE_KEYS:
            if key in vals:
                setattr(mod, key, vals[key])
    _applied_token = "|".join(f"{k}={vals.get(k)}" for k in RULE_KEYS)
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
        from oversell_app.models import OversellRuleConfig

        row = OversellRuleConfig.get_solo()
        stored = row.values if isinstance(row.values, dict) else {}
        for key in RULE_KEYS:
            if key in stored:
                meta = _meta_by_key().get(key) or {}
                try:
                    values[key] = _coerce(
                        key, stored[key], ftype=str(meta.get("type") or "number")
                    )
                except ValueError:
                    continue
    except Exception:
        pass

    if use_cache:
        _cache = deepcopy(values)
    return deepcopy(values)


def ensure_runtime_config() -> dict[str, Any]:
    """巡检/动作前调用：加载 DB 并应用到 config。"""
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
    from oversell_app.models import OversellRuleConfig

    normalized = validate_and_normalize(patch)
    row = OversellRuleConfig.get_solo()
    row.values = {k: normalized[k] for k in RULE_KEYS}
    if note is not None and str(note).strip():
        row.note = str(note).strip()[:255]
    if updated_by:
        row.updated_by = str(updated_by)[:64]
    row.updated_at = timezone.now()
    row.save()
    invalidate_cache()
    apply_to_config(normalized)
    try:
        from oversell.catalog_job import apply_schedule_from_config

        apply_schedule_from_config(normalized)
    except Exception:
        pass
    return normalized


def public_payload() -> dict[str, Any]:
    values = load_values(use_cache=False)
    apply_to_config(values)
    try:
        from oversell_app.models import OversellRuleConfig

        row = OversellRuleConfig.get_solo()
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

    feishu_dir: dict[str, Any] = {
        "user_count": 0,
        "synced_at": None,
        "fresh": False,
        "last_error": "",
        "sync_hours": float(values.get("FEISHU_DIR_SYNC_HOURS") or 12),
    }
    try:
        from oversell.feishu_notify import is_directory_fresh
        from oversell_app.models import FeishuDirectoryCache

        cache = FeishuDirectoryCache.get_solo()
        feishu_dir = {
            "user_count": int(cache.user_count or 0),
            "synced_at": cache.synced_at.isoformat() if cache.synced_at else None,
            "fresh": is_directory_fresh(),
            "last_error": cache.last_error or "",
            "sync_hours": float(values.get("FEISHU_DIR_SYNC_HOURS") or 12),
            "scope_dept_count": int(cache.scope_dept_count or 0),
        }
    except Exception:
        pass

    product_catalog: dict[str, Any] = {}
    try:
        from oversell.catalog_job import status_snapshot

        product_catalog = status_snapshot()
    except Exception:
        pass

    return {
        "values": {k: values[k] for k in RULE_KEYS},
        "fields": FIELD_META,
        "groups": groups,
        "feishu_directory": feishu_dir,
        "product_catalog": product_catalog,
        "logic_summary": (
            "SKU 标签/可卖天数用 3/7/14 加权日销；"
            "跨店 TopN 分配用链接 3/7 日销比例分蓝舸真库存；"
            "分配前预留 max(件数, ceil(V×天数))，可分配为 0 则全链接调零；"
            "写入真库存后记可卖预算，到货补货累加；出单超过预算或空仓仍出单则紧急全关；"
            "蓝舸补货仅门户待补货清单执行；可执行条件为标记库存≥原蓝舸×倍数（默认 2.1）；"
            "轮询不自动加库存；"
            "自动调库存 + DRY_RUN 开关；"
            "运营在个人中心配置飞书匹配名；超管可额外抄送名单；"
            "通讯录可自动按小时刷新，也可手动立即刷新；"
            "商品目录全量/增量拉品可在「商品目录同步」调整北京时间。"
        ),
        **extra,
    }
