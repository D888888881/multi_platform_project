# -*- coding: utf-8 -*-
"""MXN→CNY 汇率拉取与写入公式配置。"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any


class ExchangeRateError(RuntimeError):
    pass


def _http_json(url: str, *, timeout: float = 15.0) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "multi-platform-profit/1.0", "Accept": "application/json"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        raise ExchangeRateError(f"HTTP {exc.code}: {url}") from exc
    except Exception as exc:
        raise ExchangeRateError(f"请求失败: {exc}") from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ExchangeRateError("响应不是合法 JSON") from exc
    if not isinstance(data, dict):
        raise ExchangeRateError("响应格式异常")
    return data


def fetch_mxn_to_cny() -> tuple[float, str]:
    """
    拉取 1 MXN = ? CNY。
    返回 (rate, source_label)。多源回退。
    """
    errors: list[str] = []

    # 1) Frankfurter（ECB 衍生，免费无 key）
    try:
        data = _http_json("https://api.frankfurter.app/latest?from=MXN&to=CNY")
        rates = data.get("rates") if isinstance(data.get("rates"), dict) else {}
        val = rates.get("CNY")
        if val is None:
            raise ExchangeRateError("Frankfurter 无 CNY")
        rate = float(val)
        if not (0.01 <= rate <= 10):
            raise ExchangeRateError(f"Frankfurter 汇率异常: {rate}")
        return rate, "frankfurter"
    except Exception as exc:
        errors.append(f"frankfurter: {exc}")

    # 2) open.er-api.com
    try:
        data = _http_json("https://open.er-api.com/v6/latest/MXN")
        if str(data.get("result") or "").lower() not in ("", "success"):
            # 有的版本 result=success
            if data.get("result") and data.get("result") != "success":
                raise ExchangeRateError(f"er-api result={data.get('result')}")
        rates = data.get("rates") if isinstance(data.get("rates"), dict) else {}
        val = rates.get("CNY")
        if val is None:
            raise ExchangeRateError("er-api 无 CNY")
        rate = float(val)
        if not (0.01 <= rate <= 10):
            raise ExchangeRateError(f"er-api 汇率异常: {rate}")
        return rate, "open.er-api"
    except Exception as exc:
        errors.append(f"er-api: {exc}")

    raise ExchangeRateError("全部汇率源失败: " + " | ".join(errors))


def refresh_exchange_rate(*, updated_by: str = "system") -> dict[str, Any]:
    """拉取并写入 ProfitFormulaConfig.exchange_rate，刷新缓存。"""
    from django.utils import timezone
    from oversell_app.models import ProfitFormulaConfig
    from profit.formula_settings import invalidate_rates_cache

    rate, source = fetch_mxn_to_cny()
    cfg = ProfitFormulaConfig.get_solo()
    old = float(cfg.exchange_rate or 0)
    now = timezone.now()
    cfg.exchange_rate = rate
    cfg.exchange_rate_updated_at = now
    cfg.exchange_rate_source = str(source)[:64]
    if updated_by:
        cfg.updated_by = str(updated_by)[:64]
    cfg.updated_at = now
    cfg.save(
        update_fields=[
            "exchange_rate",
            "exchange_rate_updated_at",
            "exchange_rate_source",
            "updated_by",
            "updated_at",
        ]
    )
    invalidate_rates_cache()
    return {
        "exchange_rate": rate,
        "previous_rate": old,
        "source": source,
        "updated_by": cfg.updated_by,
        "exchange_rate_updated_at": now.isoformat(),
        "updated_at": now.isoformat(),
    }
