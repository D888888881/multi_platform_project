"""店铺促销活动：检测进行中活动价，并在改价时同步。"""

from __future__ import annotations

from typing import Any

from . import config as cfg

# 带固定活动价、需与零售价一并改的活动类型
_FIXED_PRICE_TYPES = frozenset(
    {
        "FLASHSALE",
        "FIXED_PRICE",
        "DIRECT_DISCOUNT",  # 若 SKU 带 amount 则同步；仅有 discount% 则只提示
    }
)


def _f(v: Any) -> float | None:
    try:
        if v is None or v == "":
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def _sku_activity_amount(sku_row: dict[str, Any]) -> float | None:
    price = sku_row.get("activity_price")
    if isinstance(price, dict):
        return _f(price.get("amount"))
    return _f(sku_row.get("activity_price"))


def _calc_new_promo_price(
    old_promo: float,
    *,
    step_pct: float | None,
    old_retail: float | None,
    new_retail: float,
    mode: str,
) -> float:
    mode = (mode or cfg.PROMO_SYNC_MODE or "step").strip().lower()
    if mode == "target":
        return round(float(new_retail), 2)
    if mode == "ratio" and old_retail and old_retail > 0:
        return round(old_promo * (float(new_retail) / float(old_retail)), 2)
    # step：同幅百分比；无 step 时回落 ratio / 原价
    if step_pct is not None:
        return round(old_promo * (1.0 + float(step_pct)), 2)
    if old_retail and old_retail > 0:
        return round(old_promo * (float(new_retail) / float(old_retail)), 2)
    return round(old_promo, 2)


def list_ongoing_activities(client: Any, *, page_size: int = 50) -> list[dict[str, Any]]:
    """翻页拉取进行中活动摘要。"""
    out: list[dict[str, Any]] = []
    page_token = ""
    for _ in range(20):
        resp = client.search_promotion_activities(
            status="ONGOING", page_size=page_size, page_token=page_token
        )
        data = resp.get("data") or {}
        rows = data.get("activities") or []
        out.extend(rows)
        page_token = str(data.get("next_page_token") or data.get("page_token") or "")
        if not page_token or not rows:
            break
    return out


def find_promotions_for_sku(
    client: Any,
    *,
    product_id: str,
    sku_id: str,
    activities: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """
    查找包含指定 product/sku 的进行中促销。
    返回精简结构，便于写入消息 payload / 执行同步。
    """
    pid = str(product_id or "").strip()
    sid = str(sku_id or "").strip()
    if not pid or not sid:
        return []

    summaries = activities if activities is not None else list_ongoing_activities(client)
    hits: list[dict[str, Any]] = []

    for summary in summaries:
        aid = str(summary.get("id") or summary.get("activity_id") or "").strip()
        if not aid:
            continue
        try:
            detail_resp = client.get_promotion_activity(aid)
        except Exception as exc:
            hits.append(
                {
                    "activity_id": aid,
                    "title": summary.get("title") or "",
                    "activity_type": summary.get("activity_type") or "",
                    "status": summary.get("status") or "",
                    "error": str(exc),
                    "syncable": False,
                }
            )
            continue

        detail = detail_resp.get("data") or {}
        atype = str(detail.get("activity_type") or summary.get("activity_type") or "")
        products = detail.get("products") or []
        matched_product: dict[str, Any] | None = None
        matched_sku: dict[str, Any] | None = None
        for p in products:
            p_id = str(p.get("id") or p.get("product_id") or "")
            if p_id != pid:
                continue
            matched_product = p
            for s in p.get("skus") or []:
                if str(s.get("id") or s.get("sku_id") or "") == sid:
                    matched_sku = s
                    break
            break

        if matched_product is None or matched_sku is None:
            continue

        amount = _sku_activity_amount(matched_sku)
        discount = matched_sku.get("discount")
        discount_f = _f(discount)
        syncable = amount is not None and amount > 0 and atype in _FIXED_PRICE_TYPES
        # DIRECT_DISCOUNT 仅百分比、无固定价 → 改零售后会自动带动成交价，无需 PUT
        if atype == "DIRECT_DISCOUNT" and amount is None and discount_f is not None:
            syncable = False

        hits.append(
            {
                "activity_id": aid,
                "title": detail.get("title") or summary.get("title") or "",
                "activity_type": atype,
                "status": detail.get("status") or summary.get("status") or "",
                "product_id": pid,
                "sku_id": sid,
                "activity_price_mxn": amount,
                "discount_pct": discount_f,
                "quantity_limit": matched_sku.get("quantity_limit", -1),
                "quantity_per_user": matched_sku.get("quantity_per_user", -1),
                "product_snapshot": matched_product,
                "syncable": syncable,
            }
        )
    return hits


def promotions_snapshot_for_message(hits: list[dict[str, Any]]) -> dict[str, Any]:
    """写入消息的精简促销信息（去掉巨大 snapshot）。"""
    items = []
    for h in hits:
        items.append(
            {
                "activity_id": h.get("activity_id"),
                "title": h.get("title"),
                "activity_type": h.get("activity_type"),
                "status": h.get("status"),
                "activity_price_mxn": h.get("activity_price_mxn"),
                "discount_pct": h.get("discount_pct"),
                "syncable": bool(h.get("syncable")),
                "error": h.get("error"),
            }
        )
    syncable_n = sum(1 for x in items if x.get("syncable"))
    effective = None
    for x in items:
        if x.get("activity_price_mxn") is not None:
            v = float(x["activity_price_mxn"])
            effective = v if effective is None else min(effective, v)
    return {
        "has_promotion": bool(items),
        "syncable_count": syncable_n,
        "effective_promo_price_mxn": effective,
        "items": items,
        "warning": (
            f"存在进行中促销（有效促销价约 MX${effective:.2f}），确认执行将同步改活动价"
            if effective is not None
            else (
                "存在进行中促销活动，确认执行将尝试同步"
                if items
                else ""
            )
        ),
    }


def sync_promotion_prices(
    client: Any,
    *,
    product_id: str,
    sku_id: str,
    new_retail_mxn: float,
    old_retail_mxn: float | None = None,
    step_pct: float | None = None,
    currency: str = "MXN",
    hits: list[dict[str, Any]] | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """
    将固定活动价按策略同步到新水平。
    返回 {ok, updated, skipped, errors, details}
    """
    if not cfg.SYNC_PROMOTION_PRICE:
        return {
            "ok": True,
            "skipped": True,
            "reason": "SYNC_PROMOTION_PRICE=False",
            "updated": [],
            "errors": [],
        }

    promo_hits = hits
    if promo_hits is None:
        promo_hits = find_promotions_for_sku(
            client, product_id=product_id, sku_id=sku_id
        )

    updated: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    for h in promo_hits:
        if h.get("error"):
            errors.append(
                {
                    "activity_id": h.get("activity_id"),
                    "error": h.get("error"),
                }
            )
            continue
        if not h.get("syncable"):
            skipped.append(
                {
                    "activity_id": h.get("activity_id"),
                    "activity_type": h.get("activity_type"),
                    "reason": (
                        f"百分比折扣 {h.get('discount_pct')}%，改零售后自动生效"
                        if h.get("discount_pct") is not None
                        else "无可同步的固定活动价"
                    ),
                    "discount_pct": h.get("discount_pct"),
                }
            )
            continue

        old_promo = float(h["activity_price_mxn"])
        new_promo = _calc_new_promo_price(
            old_promo,
            step_pct=step_pct,
            old_retail=old_retail_mxn,
            new_retail=new_retail_mxn,
            mode=cfg.PROMO_SYNC_MODE,
        )
        if new_promo <= 0:
            errors.append(
                {
                    "activity_id": h.get("activity_id"),
                    "error": f"计算后活动价无效: {new_promo}",
                }
            )
            continue

        # 重建 products：保留同商品其他 SKU，只改目标 SKU
        # FLASHSALE / FIXED_PRICE + product_level=VARIATION 要求字段名为
        # sku.activity_price_amount（字符串金额），不是嵌套 activity_price.amount
        snapshot = h.get("product_snapshot") or {}
        skus_out: list[dict[str, Any]] = []
        for s in snapshot.get("skus") or []:
            s_id = str(s.get("id") or "")
            row: dict[str, Any] = {
                "id": s_id,
                "quantity_limit": s.get("quantity_limit", -1),
                "quantity_per_user": s.get("quantity_per_user", -1),
            }
            amt = _sku_activity_amount(s)
            if s_id == str(sku_id):
                row["activity_price_amount"] = f"{new_promo:.2f}"
            elif amt is not None:
                row["activity_price_amount"] = f"{amt:.2f}"
            # 百分比折扣活动若误入 syncable，保留 discount
            if s.get("discount") is not None:
                row["discount"] = str(s.get("discount"))
            skus_out.append(row)

        product_body = {
            "id": str(product_id),
            "skus": skus_out,
            "quantity_limit": snapshot.get("quantity_limit", -1),
            "quantity_per_user": snapshot.get("quantity_per_user", -1),
        }
        detail = {
            "activity_id": h.get("activity_id"),
            "title": h.get("title"),
            "activity_type": h.get("activity_type"),
            "old_activity_price_mxn": old_promo,
            "new_activity_price_mxn": new_promo,
        }
        if dry_run:
            updated.append({**detail, "dry_run": True})
            continue
        try:
            resp = client.update_promotion_activity_products(
                str(h["activity_id"]),
                [product_body],
            )
            updated.append({**detail, "api_response": resp})
        except Exception as exc:
            err_text = str(exc)
            # 进行中秒杀不可改价：按配置移出 SKU，否则零售价仍被秒杀价覆盖
            locked = (
                "cannot be edited" in err_text.lower()
                or "ongoing flash" in err_text.lower()
                or "进行中" in err_text
            )
            atype = str(h.get("activity_type") or "").upper()
            if (
                locked
                and atype == "FLASHSALE"
                and cfg.PROMO_ONGOING_FLASH_FALLBACK == "remove"
            ):
                try:
                    rm = client.remove_promotion_activity_products(
                        str(h["activity_id"]),
                        sku_ids=[str(sku_id)],
                    )
                    updated.append(
                        {
                            **detail,
                            "fallback": "removed_from_flash",
                            "note": (
                                "进行中秒杀禁止改活动价，已将该 SKU 移出秒杀，"
                                "前台将按零售价或其他折扣成交"
                            ),
                            "api_response": rm,
                        }
                    )
                    continue
                except Exception as rm_exc:
                    errors.append(
                        {
                            "activity_id": h.get("activity_id"),
                            "error": (
                                f"秒杀进行中无法改价，移出活动也失败: {rm_exc}"
                            ),
                            **detail,
                        }
                    )
                    continue
            errors.append(
                {
                    "activity_id": h.get("activity_id"),
                    "error": err_text,
                    **detail,
                }
            )

    return {
        "ok": len(errors) == 0,
        "updated": updated,
        "skipped": skipped,
        "errors": errors,
        "promo_count": len(promo_hits),
    }
