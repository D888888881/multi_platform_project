"""跨店 TopN 链接：按 3/7 加权日销分配蓝舸真库存，其余调零。"""

from __future__ import annotations

import os
import sys
from collections import defaultdict
from datetime import date, timedelta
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
from .metrics import daily_avg

LISTING_LOOKBACK_DAYS = 30
# SKU 链接页单 SKU 人工调零：共同体合计库存 ≤ 此值时可操作
ZERO_ONE_COMMUNITY_AVAIL_MAX = 10


def inventory_adjust_terminal_ok(result: dict[str, Any] | None) -> bool:
    """调库存是否视为门户「已执行」（含部分成功：绝大多数链接已改、仅少数 API 硬失败）。"""
    r = result or {}
    return bool(r.get("ok")) or bool(r.get("partial_success"))


def community_allows_manual_zero_one(
    community_avail: int,
    *,
    max_avail: int | None = None,
    local_sku: str | None = None,
    alias: Any | None = None,
) -> bool:
    if local_sku:
        from .manual_zero_whitelist import is_manual_zero_whitelisted

        if is_manual_zero_whitelisted(local_sku, alias):
            return True
    cap = ZERO_ONE_COMMUNITY_AVAIL_MAX if max_avail is None else int(max_avail)
    return int(community_avail or 0) <= cap


def manual_zero_one_block_reason(
    community_avail: int,
    *,
    max_avail: int | None = None,
    local_sku: str | None = None,
    alias: Any | None = None,
) -> str | None:
    if community_allows_manual_zero_one(
        community_avail,
        max_avail=max_avail,
        local_sku=local_sku,
        alias=alias,
    ):
        return None
    cap = ZERO_ONE_COMMUNITY_AVAIL_MAX if max_avail is None else int(max_avail)
    av = int(community_avail or 0)
    return (
        f"共同体库存合计 avail={av}>{cap}，已拒绝调零"
        f"（仅当 avail≤{cap} 时可操作）。"
    )

# 占位/无效 ID，一律视为缺 ID，不发 TikTok 请求
_INVALID_LISTING_ID_TOKENS = frozenset(
    {"", "0", "null", "none", "undefined", "nan", "-"}
)


def listing_has_api_ids(row: dict[str, Any] | None) -> bool:
    """
    是否具备调库存/读库存所需的 shop_id + product_id + sku_id。
    incomplete 标记或任一 ID 缺失/占位 → False（调用方应跳过，勿请求）。
    """
    if not isinstance(row, dict):
        return False
    if row.get("incomplete"):
        return False
    sh = str(row.get("shop_id") or "").strip()
    pid = str(row.get("product_id") or "").strip()
    sid = str(row.get("sku_id") or "").strip()
    if not sh:
        return False
    if pid.lower() in _INVALID_LISTING_ID_TOKENS:
        return False
    if sid.lower() in _INVALID_LISTING_ID_TOKENS:
        return False
    return True


def partition_listings_by_ids(
    links: list[dict[str, Any]] | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """拆成可请求 / 缺 ID 两组。"""
    complete: list[dict[str, Any]] = []
    incomplete: list[dict[str, Any]] = []
    for lk in links or []:
        if listing_has_api_ids(lk):
            complete.append(lk)
        else:
            incomplete.append(lk)
    return complete, incomplete


def _setup_django() -> None:
    import django

    django.setup()


def listing_velocity_37(sold_3d: float, sold_7d: float) -> float:
    """链接日销（仅分配用）：3/7 加权，默认三天 70%、七天 30%。"""
    w3 = float(cfg.LISTING_V_WEIGHT_3D)
    w7 = float(cfg.LISTING_V_WEIGHT_7D)
    s = w3 + w7
    if s <= 1e-12:
        w3, w7, s = 0.7, 0.3, 1.0
    return (w3 / s) * daily_avg(sold_3d, 3) + (w7 / s) * daily_avg(sold_7d, 7)


def allocate_by_weights(avail: int, weights: list[float]) -> list[int]:
    """按权重分配整数库存，总和恰为 avail（最大余数法）。"""
    n = len(weights)
    if n == 0:
        return []
    avail_i = max(0, int(avail))
    if avail_i <= 0:
        return [0] * n
    total_w = float(sum(max(0.0, float(w)) for w in weights))
    if total_w <= 1e-12:
        # 日销全 0：均分
        base = avail_i // n
        rem = avail_i - base * n
        out = [base] * n
        for i in range(rem):
            out[i] += 1
        return out
    raw = [avail_i * max(0.0, float(w)) / total_w for w in weights]
    floors = [int(x) for x in raw]
    rem = avail_i - sum(floors)
    order = sorted(
        range(n),
        key=lambda i: (-(raw[i] - floors[i]), i),
    )
    for i in range(rem):
        floors[order[i % n]] += 1
    return floors


def allocate_reserve_units(v: float | None = None) -> int:
    """
    链接分配安全垫件数：max(固定件数, ceil(V×天数))。
    默认 max(3, ceil(V×0.3))；组合装按当前 SKU 自己的 V。
    """
    import math

    units = max(0, int(getattr(cfg, "ALLOCATE_RESERVE_UNITS", 3) or 0))
    days = max(0.0, float(getattr(cfg, "ALLOCATE_RESERVE_DAYS", 0.3) or 0.0))
    day_part = 0
    if days > 0 and v is not None:
        day_part = int(math.ceil(max(0.0, float(v)) * days))
    return max(units, day_part)


def _sku_velocity_for_reserve(local_sku: str) -> float:
    """读取当前 SKU 加权日销 V（SkuMetrics）；无则 0。"""
    sku = str(local_sku or "").strip()
    if not sku:
        return 0.0
    try:
        _setup_django()
        from oversell_app.models import SkuMetrics

        row = SkuMetrics.objects.filter(local_sku=sku).only("v").first()
        if row is None or row.v is None:
            return 0.0
        return max(0.0, float(row.v))
    except Exception:
        return 0.0


def compute_allocate_budget(
    avail: int,
    *,
    local_sku: str = "",
    v: float | None = None,
) -> dict[str, Any]:
    """真库存 → 预留 / 可分配（可分配为 0 时应对全链接调零）。"""
    raw = max(0, int(avail or 0))
    v_f = float(v) if v is not None else _sku_velocity_for_reserve(local_sku)
    reserve = allocate_reserve_units(v_f)
    allocatable = max(0, raw - reserve)
    return {
        "avail": raw,
        "v": round(v_f, 4),
        "reserve": int(reserve),
        "allocatable": int(allocatable),
        "reserve_units": max(0, int(getattr(cfg, "ALLOCATE_RESERVE_UNITS", 3) or 0)),
        "reserve_days": float(getattr(cfg, "ALLOCATE_RESERVE_DAYS", 0.3) or 0.0),
        "all_zero": allocatable <= 0,
    }


def rank_listings_for_local_sku(
    shop_id: str | None,
    local_sku: str,
    *,
    lookback_days: int = LISTING_LOOKBACK_DAYS,
) -> list[dict[str, Any]]:
    """
    按链接 3/7 加权日销降序。
    shop_id 为 None / "" / "*" 时跨全店；否则仅该店（兼容旧调用）。
    共同体成员订单一并纳入。
    """
    _setup_django()
    from oversell_app.models import MapSellerSku, OrderLine

    from .sku_alias import community_members
    from .link_guard import (
        effective_seller_for_link,
        link_belongs_to_plan_local_sku,
        load_catalog_by_listing_keys,
    )

    sku = str(local_sku or "").strip()
    if not sku:
        return []
    members = community_members(sku)

    today = date.today()
    start_7 = (today - timedelta(days=6)).isoformat()
    start_3 = (today - timedelta(days=2)).isoformat()
    start_look = (today - timedelta(days=max(7, lookback_days))).isoformat()

    sid_filter = str(shop_id or "").strip()
    cross_shop = sid_filter in {"", "*", "all", "ALL"}

    def _base_qs(start: str):
        qs = (
            OrderLine.objects.filter(local_sku__in=members, create_date__gte=start)
            .exclude(status__in=("CANCELLED", "已取消"))
        )
        if not cross_shop:
            qs = qs.filter(shop_id=sid_filter)
        return qs

    rows = list(
        _base_qs(start_look).values(
            "shop_id", "product_id", "sku_id", "seller_sku", "qty", "create_date"
        )
    )

    if not rows:
        map_qs = MapSellerSku.objects.filter(local_sku__in=members)
        if not cross_shop:
            map_qs = map_qs.filter(shop_id=sid_filter)
        seller_pairs = list(map_qs.values_list("shop_id", "seller_sku"))
        if seller_pairs:
            from django.db.models import Q

            q = Q()
            for sh, seller in seller_pairs:
                q |= Q(shop_id=sh, seller_sku=seller)
            rows = list(
                OrderLine.objects.filter(q, create_date__gte=start_look)
                .exclude(status__in=("CANCELLED", "已取消"))
                .values(
                    "shop_id",
                    "product_id",
                    "sku_id",
                    "seller_sku",
                    "qty",
                    "create_date",
                )
            )

    agg_3: dict[tuple[str, str, str], int] = defaultdict(int)
    agg_7: dict[tuple[str, str, str], int] = defaultdict(int)
    agg_all: dict[tuple[str, str, str], int] = defaultdict(int)
    seller_by_listing: dict[tuple[str, str, str], str] = {}

    listing_keys = {
        (
            str(r.get("shop_id") or "").strip(),
            str(r.get("product_id") or "").strip(),
            str(r.get("sku_id") or "").strip(),
        )
        for r in rows
        if str(r.get("shop_id") or "").strip()
        and str(r.get("product_id") or "").strip()
        and str(r.get("sku_id") or "").strip()
    }
    catalog_map = load_catalog_by_listing_keys(listing_keys)

    for r in rows:
        sh = str(r.get("shop_id") or "").strip()
        pid = str(r.get("product_id") or "").strip()
        sk = str(r.get("sku_id") or "").strip()
        seller = str(r.get("seller_sku") or "").strip()
        if not sh or not pid or not sk:
            continue
        link_row = {
            "shop_id": sh,
            "product_id": pid,
            "sku_id": sk,
            "seller_sku": seller,
        }
        if not link_belongs_to_plan_local_sku(
            sku, link_row, catalog_map=catalog_map
        ):
            continue
        eff_seller = effective_seller_for_link(link_row, catalog_map=catalog_map)
        try:
            q = int(r.get("qty") or 1)
        except (TypeError, ValueError):
            q = 1
        if q <= 0:
            q = 1
        key = (sh, pid, sk)
        seller_by_listing[key] = eff_seller or seller
        d = str(r.get("create_date") or "")[:10]
        agg_all[key] += q
        if d >= start_7:
            agg_7[key] += q
        if d >= start_3:
            agg_3[key] += q

    ranked: list[dict[str, Any]] = []
    for key, sold_look in agg_all.items():
        s3 = float(agg_3.get(key, 0))
        s7 = float(agg_7.get(key, 0))
        v = listing_velocity_37(s3, s7)
        ranked.append(
            {
                "shop_id": key[0],
                "product_id": key[1],
                "sku_id": key[2],
                "seller_sku": seller_by_listing.get(key, ""),
                "sold_3d": s3,
                "sold_7d": s7,
                "v": round(v, 4),
                "sold_qty": int(sold_look),
            }
        )

    ranked.sort(
        key=lambda x: (
            -float(x["v"]),
            -float(x["sold_7d"]),
            -float(x["sold_3d"]),
            x["shop_id"],
            x["product_id"],
            x["sku_id"],
        )
    )
    from .listing_status import filter_onsale_links, remap_links_to_onsale_catalog

    ranked = remap_links_to_onsale_catalog(ranked, local_sku=sku)
    ranked.sort(
        key=lambda x: (
            -float(x.get("v") or 0),
            -float(x.get("sold_7d") or 0),
            -float(x.get("sold_3d") or 0),
            x.get("shop_id") or "",
            x.get("product_id") or "",
            x.get("sku_id") or "",
        )
    )
    return filter_onsale_links(ranked)


def _catalog_listings_extra(
    local_sku: str,
    *,
    shop_id: str | None,
    seen: set[tuple[str, str, str]],
) -> list[dict[str, Any]]:
    """
    商品同步落库中、尚未出现在动销排名里的链接。
    一律视为待调零候选（不进 TopN 分配），堵住「从未出单突然动销」的超卖口子。
    """
    _setup_django()
    from oversell_app.models import ShopListingSku

    from .sku_alias import community_members
    from .link_guard import filter_links_for_plan, link_belongs_to_plan_local_sku

    sku = str(local_sku or "").strip()
    if not sku:
        return []
    members = community_members(sku)
    sid_filter = str(shop_id or "").strip()
    cross_shop = sid_filter in {"", "*", "all", "ALL"}

    qs = ShopListingSku.objects.filter(
        local_sku__in=members,
        is_active=True,
        product_status__iexact="ACTIVATE",
    ).exclude(product_id="").exclude(sku_id="")
    if not cross_shop:
        qs = qs.filter(shop_id=sid_filter)

    out: list[dict[str, Any]] = []
    extra_seen: set[tuple[str, str, str]] = set()
    for r in qs.values("shop_id", "product_id", "sku_id", "seller_sku", "product_status"):
        sh = str(r.get("shop_id") or "").strip()
        pid = str(r.get("product_id") or "").strip()
        sk = str(r.get("sku_id") or "").strip()
        if not sh or not pid or not sk:
            continue
        key = (sh, pid, sk)
        if key in seen or key in extra_seen:
            continue
        link_row = {
            "shop_id": sh,
            "product_id": pid,
            "sku_id": sk,
            "seller_sku": str(r.get("seller_sku") or "").strip(),
        }
        if not link_belongs_to_plan_local_sku(sku, link_row):
            continue
        extra_seen.add(key)
        out.append(
            {
                "shop_id": sh,
                "product_id": pid,
                "sku_id": sk,
                "seller_sku": link_row["seller_sku"],
                "sold_3d": 0.0,
                "sold_7d": 0.0,
                "v": 0.0,
                "sold_qty": 0,
                "link_source": "catalog",
                "product_status": str(r.get("product_status") or "") or "ACTIVATE",
            }
        )
    out.sort(key=lambda x: (x["shop_id"], x["seller_sku"], x["product_id"], x["sku_id"]))
    return out


def plan_allocate_listings(
    local_sku: str,
    keep_top_n: int,
    avail: int,
    *,
    shop_id: str | None = None,
    v: float | None = None,
) -> dict[str, Any]:
    """生成跨店 TopN 分配预览（不调 API）。

    TopN 仅来自近窗动销排名；商品同步中未出单链接并入 to_zero。
    分配量 = max(0, avail - max(预留件数, ceil(V×预留天数)))；
    可分配为 0 时 TopN 与其余一律 target=0。
    """
    from .link_guard import filter_links_for_plan

    keep_n = max(0, int(keep_top_n or cfg.ALLOCATE_KEEP_TOP))
    budget = compute_allocate_budget(int(avail or 0), local_sku=local_sku, v=v)
    ranked = rank_listings_for_local_sku(shop_id, local_sku)
    kept = ranked[:keep_n]
    to_zero = list(ranked[keep_n:])
    seen = {
        (
            str(x.get("shop_id") or ""),
            str(x.get("product_id") or ""),
            str(x.get("sku_id") or ""),
        )
        for x in ranked
    }
    catalog_extra = _catalog_listings_extra(local_sku, shop_id=shop_id, seen=seen)
    to_zero.extend(catalog_extra)

    kept, rejected_kept = filter_links_for_plan(local_sku, kept)
    to_zero, rejected_zero = filter_links_for_plan(local_sku, to_zero)
    rejected = rejected_kept + rejected_zero

    from .db import stock_avail_map
    from .combo_bundle import apply_combo_rules_to_plan

    stock_map = stock_avail_map()
    kept, to_zero, combo_moved = apply_combo_rules_to_plan(kept, to_zero, stock_map)

    weights = [float(x.get("v") or 0) for x in kept]
    # 可分配为 0：全链接调零（TopN 也写 0）
    qtys = allocate_by_weights(int(budget["allocatable"]), weights)
    total_w = sum(weights)
    for i, row in enumerate(kept):
        row["target_qty"] = qtys[i] if i < len(qtys) else 0
        row["share_pct"] = (
            round(100.0 * weights[i] / total_w, 2)
            if total_w > 1e-12
            else round(100.0 / max(len(kept), 1), 2)
        )
        row.setdefault("link_source", "order")
    for row in to_zero:
        row["target_qty"] = 0
        row["share_pct"] = 0.0
        row.setdefault("link_source", "order")
    allocate_mode = "v37_share_reserve_zero" if budget["all_zero"] else "v37_share"
    return {
        "local_sku": local_sku,
        "avail": int(budget["avail"]),
        "reserve": int(budget["reserve"]),
        "allocatable": int(budget["allocatable"]),
        "v": budget["v"],
        "reserve_units": budget["reserve_units"],
        "reserve_days": budget["reserve_days"],
        "all_zero": bool(budget["all_zero"]),
        "keep_top_n": keep_n,
        "kept": kept,
        "to_zero": to_zero,
        "listing_count": len(kept) + len(to_zero),
        "catalog_zero_count": len(catalog_extra),
        "combo_moved_to_zero_count": combo_moved,
        "allocate_mode": allocate_mode,
        "rejected_cross_community": rejected,
        "rejected_cross_community_count": len(rejected),
    }


def _is_skippable_inventory_error(err: str | None) -> bool:
    """商品状态不可改库存（冻结/平台下架/删除等）→ 跳过，不判整单失败。"""
    s = str(err or "").lower()
    if not s:
        return False
    needles = (
        "not available for this operation",
        "current status is not available",
        "product is deleted",
        "product has been deleted",
        "freeze",
        "frozen",
        "platform_deactivated",
        # TikTok 正式报错：仅允许 DRAFT/PENDING/FAILED/ACTIVATE/SELLER_DEACTIVATED
        "operation not allowed",
        "must be in one of these statuses",
        "cannot perform this operation on this product",
    )
    return any(n in s for n in needles)


def _humanize_inventory_error(err: str | None) -> str:
    raw = str(err or "").strip()
    if _is_skippable_inventory_error(raw):
        return (
            "商品当前状态不可改库存（常见：冻结 FREEZE / 平台下架 / 已删除）。"
            "已跳过该链接；请在卖家中心恢复为上架(ACTIVATE)后再处理。"
        )
    low = raw.lower()
    if "minimum allowed open stock" in low:
        return (
            "TikTok 拒绝：改后可售库存会低于平台允许的最小值"
            "（常见：待发货占用、活动锁库存、渠道最小库存）。"
            "请在卖家中心查看该规格占用/活动，或暂不将该链接调零。"
        )
    return raw or "未知错误"


def _extract_warehouse_ids_from_sku(sku_obj: dict[str, Any] | None) -> list[str]:
    """从商品详情 SKU 对象提取全部 warehouse_id（保序去重）。"""
    if not isinstance(sku_obj, dict):
        return []
    out: list[str] = []
    seen: set[str] = set()

    def _add(wid: Any) -> None:
        s = str(wid or "").strip()
        if not s or s in seen:
            return
        seen.add(s)
        out.append(s)

    inv = sku_obj.get("inventory")
    if isinstance(inv, list):
        for x in inv:
            if isinstance(x, dict):
                _add(x.get("warehouse_id") or x.get("warehouseId"))
    for key in ("warehouse_inventory_list", "warehouse_inventory", "stock_infos"):
        wh = sku_obj.get(key)
        if not isinstance(wh, list):
            continue
        for x in wh:
            if isinstance(x, dict):
                _add(x.get("warehouse_id") or x.get("warehouseId"))
    return out


def _inventory_items_for_update(
    quantity: int,
    *,
    warehouse_ids: list[str] | None = None,
    sku_obj: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """
    组装 inventory/update 的 inventory 数组。

    多仓商品必须带齐每个 warehouse_id，否则 TikTok 会报：
    Parameter `warehouse_ids and warehouse_details` is invalid ...
    """
    qty = int(quantity or 0)
    wids = list(warehouse_ids or [])
    if not wids:
        wids = _extract_warehouse_ids_from_sku(sku_obj)
    if wids:
        return [{"warehouse_id": wid, "quantity": qty} for wid in wids]
    return [{"quantity": qty}]


def _dedupe_inventory_skus(skus: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """同一商品内按 sku_id 去重，避免一次请求里重复 id 导致整单失败。"""
    merged: dict[str, dict[str, Any]] = {}
    for s in skus:
        sid = str(s.get("id") or "").strip()
        if not sid:
            continue
        merged[sid] = {"id": sid, "quantity": int(s.get("quantity") or 0)}
    return list(merged.values())


def _partial_inventory_failures(resp: dict[str, Any] | None) -> list[str]:
    """code=0 时仍可能带部分 SKU 失败，不能把整单当成全部写成功。"""
    if not isinstance(resp, dict):
        return []
    data = resp.get("data")
    if not isinstance(data, dict):
        return []
    msgs: list[str] = []
    for key in ("errors", "failed_skus", "failed_sku_list", "sku_errors"):
        rows = data.get(key)
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            code = row.get("code")
            msg = str(row.get("message") or row.get("error") or row.get("detail") or "").strip()
            if code in (None, 0, "0") and not msg:
                continue
            sid = str(row.get("sku_id") or row.get("id") or "").strip()
            msgs.append(f"{sid}: {msg or '更新失败'}" if sid else (msg or "更新失败"))
    return msgs


def _inventory_call_result(
    sh: str,
    pid: str,
    skus: list[dict[str, Any]],
    *,
    ok: bool,
    skipped: bool = False,
    error: str = "",
    error_raw: str = "",
    product_status: str = "",
    response_code: Any = None,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "shop_id": sh,
        "product_id": pid,
        "skus": [s["id"] for s in skus],
        "quantities": [s.get("quantity", 0) for s in skus],
        "ok": ok,
        "skipped": skipped,
    }
    if error:
        row["error"] = error
    if error_raw:
        row["error_raw"] = error_raw
    if product_status:
        row["product_status"] = product_status
    if response_code is not None:
        row["response_code"] = response_code
    return row


def _update_one_product_for_shop(
    sh: str,
    pid: str,
    skus: list[dict[str, Any]],
) -> dict[str, Any]:
    """单店单商品：get_product 校验状态 + inventory/update（线程内独立 client）。

    详情拉不到时不写库存。否则会漏掉仓库，接口仍返回成功，链接看起来没调到 0。
    """
    from django.db import close_old_connections

    from tiktok_open_api_client import TikTokOpenAPIClient, TikTokOpenAPIError

    from .listing_status import is_onsale_product_status

    close_old_connections()
    skus = _dedupe_inventory_skus(skus)
    try:
        try:
            client = TikTokOpenAPIClient.from_shop(sh)
        except Exception:
            client = TikTokOpenAPIClient()
        client.ensure_ready()
        sku_by_id: dict[str, dict[str, Any]] = {}
        product_status = ""
        try:
            detail = client.get_product(pid)
        except Exception as exc:
            return _inventory_call_result(
                sh,
                pid,
                skus,
                ok=False,
                error=f"拉取商品详情失败，未改库存: {exc}",
                error_raw=str(exc),
            )
        data = detail.get("data") if isinstance(detail, dict) else None
        if isinstance(data, dict):
            product_status = str(data.get("status") or "").strip()
            for s in data.get("skus") or []:
                if isinstance(s, dict) and s.get("id") is not None:
                    sku_by_id[str(s.get("id"))] = s

        if product_status and not is_onsale_product_status(product_status):
            return _inventory_call_result(
                sh,
                pid,
                skus,
                ok=False,
                skipped=True,
                error=f"非在售状态({product_status})，已跳过调库存",
                product_status=product_status,
            )
        if not sku_by_id:
            return _inventory_call_result(
                sh,
                pid,
                skus,
                ok=False,
                skipped=True,
                error="商品详情没有 SKU，未改库存",
            )
        missing = [s for s in skus if str(s["id"]) not in sku_by_id]
        present = [s for s in skus if str(s["id"]) in sku_by_id]
        if not present:
            return _inventory_call_result(
                sh,
                pid,
                skus,
                ok=False,
                skipped=True,
                error="商品详情中未找到 SKU，未改库存: "
                + ",".join(str(s["id"]) for s in missing[:8]),
            )

        # 过期规格跳过，其余规格继续改，避免一条脏 sku_id 拖死整商品
        payload_skus = [
            {
                "id": s["id"],
                "inventory": _inventory_items_for_update(
                    int(s.get("quantity") or 0),
                    sku_obj=sku_by_id.get(str(s["id"])),
                ),
            }
            for s in present
        ]
        try:
            resp = client.update_product_inventory(pid, payload_skus)
            partial = _partial_inventory_failures(resp if isinstance(resp, dict) else None)
            if partial:
                return _inventory_call_result(
                    sh,
                    pid,
                    present,
                    ok=False,
                    error="部分 SKU 未改成功: " + "; ".join(partial[:6]),
                    response_code=(resp or {}).get("code") if isinstance(resp, dict) else None,
                )
            row = _inventory_call_result(
                sh,
                pid,
                present,
                ok=True,
                response_code=resp.get("code") if isinstance(resp, dict) else None,
            )
            if missing:
                row["warning"] = (
                    "商品详情中未找到 SKU，已跳过: "
                    + ",".join(str(s["id"]) for s in missing[:8])
                )
                row["skipped_sku_ids"] = [str(s["id"]) for s in missing]
            return row
        except TikTokOpenAPIError as e:
            err = str(e)
            skip = _is_skippable_inventory_error(err)
            return _inventory_call_result(
                sh,
                pid,
                skus,
                ok=False,
                skipped=skip,
                error=_humanize_inventory_error(err) if skip else err,
                error_raw=err,
            )
        except Exception as e:
            err = str(e)
            skip = _is_skippable_inventory_error(err)
            return _inventory_call_result(
                sh,
                pid,
                skus,
                ok=False,
                skipped=skip,
                error=_humanize_inventory_error(err) if skip else err,
                error_raw=err,
            )
    finally:
        close_old_connections()


def _apply_inventory_updates(
    updates: list[dict[str, Any]],
    *,
    dry_run: bool,
    progress_callback=None,
    shop_workers: int | None = None,
    product_workers_per_shop: int | None = None,
    log_meta: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """
    updates: [{shop_id, product_id, sku_id, quantity}, ...]
    按 shop+product 批量调用 inventory/update；店与店可并行。
    缺 ID 的条目直接记为 skipped，不发请求。
    """
    from concurrent.futures import ThreadPoolExecutor, as_completed

    by_shop_product: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    api_results: list[dict[str, Any]] = []
    for u in updates:
        sh = str(u.get("shop_id") or "").strip()
        pid = str(u.get("product_id") or "").strip()
        sid = str(u.get("sku_id") or "").strip()
        if not listing_has_api_ids(
            {"shop_id": sh, "product_id": pid, "sku_id": sid, "incomplete": u.get("incomplete")}
        ):
            api_results.append(
                {
                    "shop_id": sh,
                    "product_id": pid,
                    "sku_id": sid,
                    "skus": [sid] if sid else [],
                    "quantities": [int(u.get("quantity") or 0)],
                    "ok": False,
                    "skipped": True,
                    "error": "缺 product_id/sku_id，已跳过请求",
                }
            )
            continue
        qty = int(u.get("quantity") or 0)
        bucket = by_shop_product[(sh, pid)]
        for existing in bucket:
            if existing["id"] == sid:
                existing["quantity"] = qty
                break
        else:
            bucket.append({"id": sid, "quantity": qty})

    def _emit(done: int, total: int, message: str, shop_id: str = "") -> None:
        if not progress_callback:
            return
        try:
            progress_callback(
                {
                    "phase": "apply",
                    "done": done,
                    "total": max(1, total),
                    "message": message,
                    "current_shop_id": shop_id,
                }
            )
        except Exception:
            pass

    def _finalize_logs() -> None:
        try:
            from .adjust_log import persist_inventory_adjust_logs

            persist_inventory_adjust_logs(
                updates,
                api_results,
                dry_run=dry_run,
                log_meta=log_meta,
            )
        except Exception:
            pass

    if dry_run:
        items = list(by_shop_product.items())
        for i, ((sh, pid), skus) in enumerate(items, start=1):
            api_results.append(
                {
                    "shop_id": sh,
                    "product_id": pid,
                    "skus": [s["id"] for s in skus],
                    "quantities": [s["quantity"] for s in skus],
                    "simulated": True,
                    "ok": True,
                }
            )
            _emit(i, len(items), f"演练写库存 {i}/{len(items)}", sh)
        _finalize_logs()
        return api_results

    # 按店分组：店间并行；店内按商品并行（每商品独立 client，受 INVENTORY_PRODUCT_WORKERS_PER_SHOP 限制）
    by_shop: dict[str, list[tuple[str, list[dict[str, Any]]]]] = defaultdict(list)
    for (sh, pid), skus in by_shop_product.items():
        by_shop[sh].append((pid, skus))

    shops = sorted(by_shop.keys())
    if not shops:
        _finalize_logs()
        return api_results

    plan = cfg.resolve_replenish_shop_workers(len(shops))
    workers = int(shop_workers) if shop_workers and shop_workers > 0 else int(plan["workers"])
    workers = max(1, min(workers, len(shops)))

    def _one_shop(sh: str) -> list[dict[str, Any]]:
        from django.db import close_old_connections

        close_old_connections()
        products = list(by_shop[sh])
        if not products:
            return []
        if product_workers_per_shop is not None and int(product_workers_per_shop) > 0:
            per_shop = int(product_workers_per_shop)
        else:
            per_shop = max(1, int(getattr(cfg, "INVENTORY_PRODUCT_WORKERS_PER_SHOP", 4) or 4))
        per_shop = min(max(1, per_shop), len(products))
        def _expand_result(row: dict[str, Any]) -> list[dict[str, Any]]:
            rows = [row]
            skipped_ids = [str(x) for x in (row.get("skipped_sku_ids") or []) if str(x)]
            if not skipped_ids:
                return rows
            qty_by_id = {
                str(sid): int(qty)
                for sid, qty in zip(row.get("skus") or [], row.get("quantities") or [])
            }
            # present 结果里已不含 skipped；数量从原 products 里补
            for pid2, skus2 in products:
                if pid2 != str(row.get("product_id") or ""):
                    continue
                for s in skus2:
                    qty_by_id.setdefault(str(s.get("id") or ""), int(s.get("quantity") or 0))
            rows.append(
                {
                    "shop_id": sh,
                    "product_id": row.get("product_id"),
                    "skus": skipped_ids,
                    "quantities": [qty_by_id.get(sid, 0) for sid in skipped_ids],
                    "ok": False,
                    "skipped": True,
                    "error": str(row.get("warning") or "商品详情中未找到 SKU，已跳过"),
                }
            )
            return rows

        if per_shop <= 1:
            out_seq: list[dict[str, Any]] = []
            for pid, skus in products:
                out_seq.extend(_expand_result(_update_one_product_for_shop(sh, pid, skus)))
            return out_seq
        out: list[dict[str, Any]] = []
        with ThreadPoolExecutor(max_workers=per_shop) as pool:
            futs = {
                pool.submit(_update_one_product_for_shop, sh, pid, skus): pid
                for pid, skus in products
            }
            for fut in as_completed(futs):
                pid = futs[fut]
                try:
                    out.extend(_expand_result(fut.result()))
                except Exception as exc:
                    skus = next((s for p, s in products if p == pid), [])
                    out.append(
                        {
                            "shop_id": sh,
                            "product_id": pid,
                            "skus": [s["id"] for s in skus],
                            "quantities": [s.get("quantity", 0) for s in skus],
                            "ok": False,
                            "error": str(exc),
                        }
                    )
        close_old_connections()
        return out

    _emit(0, len(shops), f"按店并发写库存 0/{len(shops)}（并发={workers}）")
    done_shops = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(_one_shop, sh): sh for sh in shops}
        for fut in as_completed(futs):
            sh = futs[fut]
            try:
                api_results.extend(fut.result())
            except Exception as exc:
                for pid, skus in by_shop.get(sh, []):
                    api_results.append(
                        {
                            "shop_id": sh,
                            "product_id": pid,
                            "skus": [s["id"] for s in skus],
                            "quantities": [s.get("quantity", 0) for s in skus],
                            "ok": False,
                            "error": str(exc),
                        }
                    )
            done_shops += 1
            _emit(
                done_shops,
                len(shops),
                f"写库存店铺 {done_shops}/{len(shops)}：{sh}",
                sh,
            )

    # 并发下详情/写库存偶发失败时，串行再补一轮，避免少数链接漏调后又被缓存成 0。
    failed_at: dict[tuple[str, str], int] = {}
    for idx, row in enumerate(api_results):
        if row.get("ok") is False and not row.get("skipped") and row.get("product_id"):
            failed_at[(str(row.get("shop_id") or ""), str(row.get("product_id") or ""))] = idx
    if failed_at:
        import time

        _emit(0, len(failed_at), f"补调失败链接 0/{len(failed_at)}")
        done_retry = 0
        for (sh, pid), idx in failed_at.items():
            skus = next((s for p, s in by_shop.get(sh, []) if p == pid), [])
            if not skus:
                continue
            time.sleep(0.3)
            api_results[idx] = _update_one_product_for_shop(sh, pid, skus)
            done_retry += 1
            _emit(done_retry, len(failed_at), f"补调失败链接 {done_retry}/{len(failed_at)}", sh)

    _finalize_logs()
    return api_results


def execute_allocate_and_zero(
    local_sku: str,
    keep_top_n: int | None = None,
    *,
    avail: int | None = None,
    dry_run: bool | None = None,
    shop_id: str | None = None,
    progress_callback=None,
    log_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    跨全店（或指定店）保留 TopN：
    - TopN 虚拟库存 = 蓝舸 avail × (链接3/7日销 / TopN日销之和)
    - 其余链接虚拟库存 = 0
    """
    if dry_run is None:
        dry_run = bool(cfg.DRY_RUN)
    keep_n = int(keep_top_n if keep_top_n is not None else cfg.ALLOCATE_KEEP_TOP)

    def _emit(ev: dict[str, Any]) -> None:
        if progress_callback:
            try:
                progress_callback(ev)
            except Exception:
                pass

    if avail is None:
        _setup_django()
        from oversell_app.models import StockSnapshot

        snap = StockSnapshot.objects.filter(local_sku=local_sku).first()
        avail = int(snap.avail or 0) if snap else 0

    _emit({"phase": "plan", "done": 0, "total": 1, "message": "计算 TopN 分配方案…"})
    plan = plan_allocate_listings(
        local_sku, keep_n, int(avail or 0), shop_id=shop_id
    )
    kept_raw = plan["kept"]
    to_zero_raw = plan["to_zero"]
    rejected_guard = list(plan.get("rejected_cross_community") or [])
    reserve = int(plan.get("reserve") or 0)
    allocatable = int(plan.get("allocatable") or 0)
    all_zero = bool(plan.get("all_zero"))
    kept, kept_incomplete = partition_listings_by_ids(kept_raw)
    to_zero, zero_incomplete = partition_listings_by_ids(to_zero_raw)
    from .link_guard import filter_links_for_plan

    kept, rej_k = filter_links_for_plan(local_sku, kept)
    to_zero, rej_z = filter_links_for_plan(local_sku, to_zero)
    rejected_guard.extend(rej_k)
    rejected_guard.extend(rej_z)
    if rejected_guard:
        from .link_guard_audit import log_cross_community_rejections

        log_cross_community_rejections(
            local_sku,
            rejected_guard,
            action="allocate_execute",
            dry_run=bool(dry_run),
            extra={"keep_top_n": keep_n},
        )
    incomplete_links = kept_incomplete + zero_incomplete
    budget_txt = (
        f"真库存 {int(avail or 0)} / 预留 {reserve} / 可分配 {allocatable}"
        + ("（预留耗尽·全调零）" if all_zero else "")
    )
    _emit(
        {
            "phase": "plan",
            "done": 1,
            "total": 1,
            "message": (
                f"方案就绪：{budget_txt}；"
                f"保留 {len(kept)} / 调零 {len(to_zero)}"
                f"（缺 ID {len(incomplete_links)}"
                f"，跨共同体剔除 {len(rejected_guard)}）"
            ),
        }
    )

    if not kept and not to_zero:
        return {
            "ok": False,
            "error": "无法解析可操作链接（缺 product_id/sku_id 或近无销量）",
            "local_sku": local_sku,
            "keep_top_n": keep_n,
            "avail": int(avail or 0),
            "reserve": reserve,
            "allocatable": allocatable,
            "v": plan.get("v"),
            "all_zero": all_zero,
            "kept": [],
            "zeroed": [],
            "dry_run": dry_run,
            "allocate_mode": plan.get("allocate_mode") or "v37_share",
            "incomplete_count": len(incomplete_links),
            "incomplete": [
                {
                    "shop_id": x.get("shop_id"),
                    "seller_sku": x.get("seller_sku"),
                    "reason": "缺 product_id/sku_id",
                }
                for x in incomplete_links[:50]
            ],
        }

    updates: list[dict[str, Any]] = []
    for row in kept:
        updates.append(
            {
                "shop_id": row["shop_id"],
                "product_id": row["product_id"],
                "sku_id": row["sku_id"],
                "quantity": int(row.get("target_qty") or 0),
                "seller_sku": row.get("seller_sku"),
                "local_sku": local_sku,
            }
        )
    for row in to_zero:
        updates.append(
            {
                "shop_id": row["shop_id"],
                "product_id": row["product_id"],
                "sku_id": row["sku_id"],
                "quantity": 0,
                "seller_sku": row.get("seller_sku"),
                "local_sku": local_sku,
            }
        )

    adj_meta = dict(log_meta or {})
    adj_meta.setdefault("local_sku", local_sku)
    adj_meta.setdefault("action_code", "allocate")
    adj_meta.setdefault("dry_run", bool(dry_run))
    api_results = _apply_inventory_updates(
        updates,
        dry_run=dry_run,
        progress_callback=progress_callback,
        log_meta=adj_meta,
    )
    skipped = [r for r in api_results if r.get("skipped")]
    hard_failed = [
        r for r in api_results if r.get("ok") is False and not r.get("skipped")
    ]
    ok_n = sum(1 for r in api_results if r.get("ok") is True)
    if all_zero:
        note = (
            f"真库存 {int(avail or 0)} ≤ 预留 {reserve}（日销 V={plan.get('v')}），"
            f"可分配 0 → 全链接调零 {len(kept) + len(to_zero)} 条"
            f"（含未出单商品同步 {int(plan.get('catalog_zero_count') or 0)}）；"
            f"成功 {ok_n}/{len(api_results)}"
        )
    else:
        note = (
            f"跨店 Top{keep_n} 按链接日销分配可卖库存 {allocatable}"
            f"（真库存 {int(avail or 0)} − 预留 {reserve}）；"
            f"其余 {len(to_zero)} 条调零"
            f"（含未出单商品同步 {int(plan.get('catalog_zero_count') or 0)}）；"
            f"成功 {ok_n}/{len(api_results)}"
        )
    if incomplete_links:
        note += f"；缺 ID 跳过 {len(incomplete_links)} 条（未请求）"
    if rejected_guard:
        note += f"；跨共同体剔除 {len(rejected_guard)} 条（未请求）"
    if skipped:
        note += f"；跳过不可改状态 {len(skipped)} 个"

    # LIVE 成功写入后落可卖预算（供后续击穿检测）
    budget_meta: dict[str, Any] | None = None
    stockout_meta: dict[str, Any] | None = None
    if (not dry_run) and ok_n > 0 and len(hard_failed) == 0:
        try:
            from .budget_guard import set_oversell_budget

            # 可卖预算按实际写到链接上的可分配量（已扣预留）
            budget_meta = set_oversell_budget(local_sku, int(allocatable))
            if budget_meta.get("ok"):
                note += f"；已记可卖预算 {budget_meta.get('budget')}"
        except Exception as exc:
            budget_meta = {"ok": False, "error": str(exc)}
            note += f"；预算写入失败: {exc}"
        try:
            from .stockout import mark_stockout_adjusted_if_needed

            stockout_meta = mark_stockout_adjusted_if_needed(
                local_sku, dry_run=False
            )
            if stockout_meta.get("ok") and stockout_meta.get("stockout_adjusted"):
                note += "；断货中已记一次调整"
        except Exception as exc:
            stockout_meta = {"ok": False, "error": str(exc)}
            note += f"；断货标记失败: {exc}"

    partial_success = ok_n > 0 and len(hard_failed) > 0
    err_text = (
        "; ".join(
            _humanize_inventory_error(str(f.get("error") or "")) for f in hard_failed
        )
        if hard_failed
        else None
    )
    return {
        "ok": len(hard_failed) == 0,
        "partial_success": partial_success,
        "success_api_count": ok_n,
        "failed_api_count": len(hard_failed),
        "skipped_api_count": len(skipped),
        "error": err_text,
        "warning": (
            "; ".join(
                f"{s.get('shop_id')}/{s.get('product_id')}: {s.get('error')}"
                for s in skipped
            )
            if skipped
            else None
        ),
        "local_sku": local_sku,
        "keep_top_n": keep_n,
        "avail": int(avail or 0),
        "reserve": reserve,
        "allocatable": allocatable,
        "v": plan.get("v"),
        "all_zero": all_zero,
        "kept": kept,
        "zeroed": to_zero,
        "to_zero": to_zero,
        "listing_count": plan["listing_count"],
        "catalog_zero_count": int(plan.get("catalog_zero_count") or 0),
        "rejected_cross_community_count": len(rejected_guard),
        "rejected_cross_community": rejected_guard[:100],
        "allocate_mode": plan.get("allocate_mode") or "v37_share",
        "api_results": api_results,
        "skipped": skipped,
        "incomplete_count": len(incomplete_links),
        "incomplete": [
            {
                "shop_id": x.get("shop_id"),
                "seller_sku": x.get("seller_sku"),
                "reason": "缺 product_id/sku_id",
            }
            for x in incomplete_links[:50]
        ],
        "dry_run": dry_run,
        "note": note,
        "oversell_budget": budget_meta,
        "stockout": stockout_meta,
    }


def execute_zero_others(
    shop_id: str,
    local_sku: str,
    keep_top_n: int,
    *,
    dry_run: bool | None = None,
    lookback_days: int = LISTING_LOOKBACK_DAYS,
    avail: int | None = None,
) -> dict[str, Any]:
    """
    兼容旧入口：默认改为「跨全店」分配+调零（忽略单店限制）。
    shop_id 仅写入返回字段便于日志；实际排名跨所有店。
    """
    _ = lookback_days
    result = execute_allocate_and_zero(
        local_sku,
        keep_top_n,
        avail=avail,
        dry_run=dry_run,
        shop_id=None,
    )
    result["shop_id"] = shop_id
    return result
