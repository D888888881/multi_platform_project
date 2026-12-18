"""用户确认后执行改价（零售价 + 进行中促销活动价）。"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

_ORDER_DIR = Path(__file__).resolve().parent.parent
_PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(_ORDER_DIR) not in sys.path:
    sys.path.insert(0, str(_ORDER_DIR))
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "multi_platform_project.settings")

from . import config as cfg
from .promotions import (
    find_promotions_for_sku,
    promotions_snapshot_for_message,
    sync_promotion_prices,
)


def execute_price_update(
    shop_id: str,
    *,
    product_id: str,
    sku_id: str,
    local_sku: str,
    new_price_mxn: float,
    current_price_mxn: float | None = None,
    floor_price_mxn: float | None = None,
    step_pct: float | None = None,
    dry_run: bool | None = None,
    currency: str = "MXN",
    sync_promotion: bool | None = None,
    known_promotions: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """
    调用 TikTok Open API：
    1) 更新 SKU 零售价
    2) 同步进行中秒杀/一口价等固定活动价（可选）
    """
    from .rule_settings import ensure_runtime_config

    ensure_runtime_config()
    if dry_run is None:
        dry_run = bool(cfg.DRY_RUN)
    if sync_promotion is None:
        sync_promotion = bool(cfg.SYNC_PROMOTION_PRICE)

    pid = str(product_id or "").strip()
    sid = str(sku_id or "").strip()
    price = round(float(new_price_mxn), 2)

    if not pid or not sid:
        return {
            "ok": False,
            "error": "缺少 product_id / sku_id",
            "shop_id": shop_id,
            "local_sku": local_sku,
            "dry_run": dry_run,
        }

    if floor_price_mxn is not None and price < float(floor_price_mxn) - 0.01:
        return {
            "ok": False,
            "error": f"新价 MX${price:.2f} 低于保本 MX${floor_price_mxn:.2f}",
            "shop_id": shop_id,
            "local_sku": local_sku,
            "dry_run": dry_run,
        }

    payload: dict[str, Any] = {
        "product_id": pid,
        "sku_id": sid,
        "new_price_mxn": price,
        "currency": currency,
        "current_price_mxn": current_price_mxn,
        "floor_price_mxn": floor_price_mxn,
        "step_pct": step_pct,
    }

    if dry_run:
        promo_preview = None
        if sync_promotion:
            try:
                from tiktok_open_api_client import TikTokOpenAPIClient

                client = TikTokOpenAPIClient.from_shop(shop_id)
                client.ensure_ready()
                hits = known_promotions or find_promotions_for_sku(
                    client, product_id=pid, sku_id=sid
                )
                promo_preview = sync_promotion_prices(
                    client,
                    product_id=pid,
                    sku_id=sid,
                    new_retail_mxn=price,
                    old_retail_mxn=(
                        float(current_price_mxn) if current_price_mxn is not None else None
                    ),
                    step_pct=step_pct,
                    currency=currency,
                    hits=hits,
                    dry_run=True,
                )
                payload["promotions"] = promotions_snapshot_for_message(hits)
            except Exception as exc:
                promo_preview = {"ok": False, "error": str(exc), "dry_run": True}
        return {
            "ok": True,
            "error": None,
            "shop_id": shop_id,
            "local_sku": local_sku,
            "dry_run": True,
            "simulated": True,
            **payload,
            "promotion_sync": promo_preview,
            "note": "DRY_RUN：未调用 TikTok 改价 / 促销 API",
        }

    from tiktok_open_api_client import TikTokOpenAPIClient, TikTokOpenAPIError

    try:
        client = TikTokOpenAPIClient.from_shop(shop_id)
        client.ensure_ready()

        hits = known_promotions
        if sync_promotion and hits is None:
            try:
                hits = find_promotions_for_sku(client, product_id=pid, sku_id=sid)
                payload["promotions"] = promotions_snapshot_for_message(hits)
            except Exception as exc:
                hits = []
                payload["promotions"] = {
                    "has_promotion": False,
                    "error": str(exc),
                    "items": [],
                }

        resp = client.update_product_prices(
            pid,
            [
                {
                    "id": sid,
                    "price": {
                        "amount": f"{price:.2f}",
                        "currency": currency,
                    },
                }
            ],
        )

        promo_result = None
        if sync_promotion:
            promo_result = sync_promotion_prices(
                client,
                product_id=pid,
                sku_id=sid,
                new_retail_mxn=price,
                old_retail_mxn=(
                    float(current_price_mxn) if current_price_mxn is not None else None
                ),
                step_pct=step_pct,
                currency=currency,
                hits=hits,
                dry_run=False,
            )

        retail_ok = True
        promo_ok = True if promo_result is None else bool(promo_result.get("ok"))
        err = None
        if promo_result and not promo_ok:
            parts = [
                e.get("error")
                for e in (promo_result.get("errors") or [])
                if e.get("error")
            ]
            err = "零售价已更新，但促销价同步失败: " + (
                "; ".join(parts) if parts else "unknown"
            )

        return {
            "ok": retail_ok and promo_ok,
            "error": err,
            "shop_id": shop_id,
            "local_sku": local_sku,
            "dry_run": False,
            **payload,
            "api_response": resp,
            "promotion_sync": promo_result,
            "partial": bool(err),
        }
    except TikTokOpenAPIError as exc:
        return {
            "ok": False,
            "error": str(exc),
            "shop_id": shop_id,
            "local_sku": local_sku,
            "dry_run": False,
            **payload,
        }


def execute_from_portal_message(msg: Any) -> dict[str, Any]:
    """从 PortalMessage 解析 payload 并改价。"""
    payload = msg.payload or {}
    dry_run = bool(payload.get("test_simulate"))
    step = payload.get("step_pct")
    try:
        step_pct = float(step) if step is not None else None
    except (TypeError, ValueError):
        step_pct = None

    # 消息里已附带的促销快照无 product_snapshot，执行时重新拉取详情
    return execute_price_update(
        str(msg.shop_id or "default"),
        product_id=str(payload.get("product_id") or ""),
        sku_id=str(payload.get("sku_id") or ""),
        local_sku=str(msg.local_sku or ""),
        new_price_mxn=float(payload.get("new_price_mxn") or 0),
        current_price_mxn=payload.get("current_price_mxn"),
        floor_price_mxn=payload.get("floor_price_mxn"),
        step_pct=step_pct,
        dry_run=dry_run,
        sync_promotion=True,
    )
