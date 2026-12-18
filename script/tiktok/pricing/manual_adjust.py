"""人工价格调整：按本地 SKU / 单链接预览与执行改价。"""

from __future__ import annotations

import os
import re
import sys
from datetime import date, timedelta
from pathlib import Path
from statistics import median
from typing import Any

_ORDER_DIR = Path(__file__).resolve().parent.parent
_PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(_ORDER_DIR) not in sys.path:
    sys.path.insert(0, str(_ORDER_DIR))
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "multi_platform_project.settings")

from . import config as cfg
from .executor import execute_price_update

MAX_EXECUTE_LINKS = 200
PRICE_LOOKBACK_DAYS = 14
_SKU_SPACE_RE = re.compile(r"[\s\u00a0\u1680\u2000-\u200b\u202f\u205f\u3000]+")


def _setup_django() -> None:
    import django

    django.setup()


def normalize_sku_label(raw: str) -> str:
    """规整 SKU 显示：压缩异常空白，去掉首尾空格。"""
    s = _SKU_SPACE_RE.sub(" ", str(raw or "")).strip()
    return s


_ADJUST_LIST_CACHE: dict[tuple, tuple[float, list, set]] = {}
_SELLER_MARK_RE = re.compile(r"^[\(（]([A-Za-z]{1,8})[\)）]\s*")


def _load_real_local_skus() -> set[str]:
    """防超卖 / 蓝舸真实存在的本地 SKU（指标表 ∪ 蓝舸产品 ∪ 共同体成员）。"""
    from oversell_app.models import LangexProduct, SkuAliasMember, SkuMetrics

    out: set[str] = set()
    for model in (SkuMetrics, LangexProduct, SkuAliasMember):
        for v in model.objects.values_list("local_sku", flat=True):
            s = str(v or "").strip()
            if s:
                out.add(s)
    return out


def canonicalize_adjust_local_sku(
    raw: str,
    *,
    resolve_known: bool = True,
) -> tuple[str, str]:
    """
    价格调整口径：去掉卖家字母标后的真实本地 SKU。
    返回 (canonical_local_sku, seller_mark_letter)；字母标仅用于展示，不参与库存键。

    resolve_known=False 时只做去标/空白规整（列表全量合并时用，避免逐条打白名单）。
    """
    s = normalize_sku_label(raw)
    mark = ""
    # 卖家括号标：(A) / （GJ） / (gris) / （hei）…，可叠多层
    while True:
        m = _SELLER_MARK_RE.match(s)
        if not m:
            break
        if not mark:
            mark = (m.group(1) or "").upper()
        s = normalize_sku_label(s[m.end() :])
    if not s:
        return "", mark
    if not resolve_known:
        return s, mark
    try:
        from oversell.sku_alias import coerce_known_local_sku, community_canonical

        known = coerce_known_local_sku(s)
        if known:
            return str(known), mark
        canon = str(community_canonical(s) or "").strip()
        if canon:
            known2 = coerce_known_local_sku(canon)
            if known2:
                return str(known2), mark
            return normalize_sku_label(canon), mark
    except Exception:
        pass
    return s, mark


def _listing_local_sku_keys(sku: str) -> list[str]:
    """展开目录查询键：共同体成员 + 目录里带字母标的脏 local_sku。"""
    from oversell.sku_alias import community_members
    from oversell_app.models import ShopListingSku

    canon, _mark = canonicalize_adjust_local_sku(sku)
    if not canon:
        return []
    keys: list[str] = []
    for m in list(community_members(canon) or [canon]):
        m = normalize_sku_label(m)
        if m and m not in keys:
            keys.append(m)
    if canon not in keys:
        keys.insert(0, canon)

    # 脏编码常以干净 SKU 为后缀，用 contains 缩小候选再二次归一
    needle = canon
    try:
        for raw in (
            ShopListingSku.objects.filter(local_sku__icontains=needle)
            .exclude(local_sku="")
            .values_list("local_sku", flat=True)
            .distinct()[:400]
        ):
            c, _ = canonicalize_adjust_local_sku(str(raw))
            if c == canon or c in keys:
                r = str(raw or "").strip()
                if r and r not in keys:
                    keys.append(r)
    except Exception:
        pass
    return keys


def _load_price_cache_map(
    keys: list[tuple[str, str, str]],
) -> dict[tuple[str, str, str], dict[str, Any]]:
    """(shop, product, sku) → {price_mxn, fetched_at, error}"""
    from oversell_app.models import ListingPriceCache

    if not keys:
        return {}
    shop_ids = {k[0] for k in keys}
    wanted = set(keys)
    out: dict[tuple[str, str, str], dict[str, Any]] = {}
    for row in ListingPriceCache.objects.filter(shop_id__in=shop_ids).values(
        "shop_id", "product_id", "sku_id", "price_mxn", "fetched_at", "error"
    ):
        key = (
            str(row["shop_id"] or ""),
            str(row["product_id"] or ""),
            str(row["sku_id"] or ""),
        )
        if key not in wanted:
            continue
        out[key] = {
            "price_mxn": row.get("price_mxn"),
            "fetched_at": row.get("fetched_at"),
            "error": str(row.get("error") or ""),
        }
    return out


def _price_cache_max_at(local_skus: list[str]) -> dict[str, Any]:
    """local_sku → 最近一次现价缓存时间。"""
    from django.db.models import Max
    from oversell_app.models import ListingPriceCache

    if not local_skus:
        return {}
    rows = (
        ListingPriceCache.objects.filter(local_sku__in=local_skus)
        .values("local_sku")
        .annotate(m=Max("fetched_at"))
    )
    return {str(r["local_sku"]): r.get("m") for r in rows if r.get("local_sku")}


def _upsert_price_cache(
    rows: list[dict[str, Any]],
) -> None:
    from django.utils import timezone
    from oversell_app.models import ListingPriceCache

    now = timezone.now()
    for r in rows:
        shop_id = str(r.get("shop_id") or "").strip()
        product_id = str(r.get("product_id") or "").strip()
        sku_id = str(r.get("sku_id") or "").strip()
        if not shop_id or not product_id or not sku_id:
            continue
        ListingPriceCache.objects.update_or_create(
            shop_id=shop_id,
            product_id=product_id,
            sku_id=sku_id,
            defaults={
                "local_sku": str(r.get("local_sku") or "").strip()[:128],
                "price_mxn": r.get("price_mxn"),
                "currency": str(r.get("currency") or "MXN")[:8],
                "error": str(r.get("error") or "")[:512],
                "fetched_at": now,
            },
        )


def _limit_map(skus: list[str]) -> dict[str, float | None]:
    from oversell_app.models import SkuSellingPriceLimit

    out: dict[str, float | None] = {s: None for s in skus}
    if not skus:
        return out
    for row in SkuSellingPriceLimit.objects.filter(local_sku__in=skus).values(
        "local_sku", "selling_price_mxn", "product_name"
    ):
        sku = str(row["local_sku"])
        try:
            v = float(row["selling_price_mxn"]) if row["selling_price_mxn"] is not None else None
        except (TypeError, ValueError):
            v = None
        out[sku] = v if v is not None and v > 0 else None
    return out


def _name_map(skus: list[str]) -> dict[str, str]:
    from oversell_app.models import PurchaseHeadwayCost, SkuSellingPriceLimit

    out: dict[str, str] = {}
    if not skus:
        return out
    for row in SkuSellingPriceLimit.objects.filter(local_sku__in=skus).values(
        "local_sku", "product_name"
    ):
        name = str(row.get("product_name") or "").strip()
        if name:
            out[str(row["local_sku"])] = name
    missing = [s for s in skus if s not in out]
    if missing:
        for row in PurchaseHeadwayCost.objects.filter(local_sku__in=missing).values(
            "local_sku", "product_name"
        ):
            name = str(row.get("product_name") or "").strip()
            if name:
                out.setdefault(str(row["local_sku"]), name)
    return out


def _recent_listing_prices(
    keys: list[tuple[str, str, str]],
    *,
    lookback_days: int = PRICE_LOOKBACK_DAYS,
) -> dict[tuple[str, str, str], float]:
    """(shop_id, product_id, sku_id) → 近窗订单中位单价。"""
    from oversell_app.models import OrderLine

    if not keys:
        return {}
    shop_ids = {k[0] for k in keys}
    product_ids = {k[1] for k in keys}
    sku_ids = {k[2] for k in keys}
    start = (date.today() - timedelta(days=max(1, lookback_days))).isoformat()
    buckets: dict[tuple[str, str, str], list[float]] = {k: [] for k in keys}
    wanted = set(keys)
    qs = (
        OrderLine.objects.filter(
            shop_id__in=shop_ids,
            product_id__in=product_ids,
            sku_id__in=sku_ids,
            create_date__gte=start,
        )
        .exclude(status__in=("CANCELLED", "已取消"))
        .values("shop_id", "product_id", "sku_id", "origin_sale_price_mxn", "qty")
    )
    for row in qs:
        key = (
            str(row["shop_id"] or ""),
            str(row["product_id"] or ""),
            str(row["sku_id"] or ""),
        )
        if key not in wanted:
            continue
        try:
            origin = float(row.get("origin_sale_price_mxn") or 0)
            qty = max(1, int(row.get("qty") or 1))
        except (TypeError, ValueError):
            continue
        if origin <= 0:
            continue
        buckets[key].append(origin / qty)
    out: dict[tuple[str, str, str], float] = {}
    for key, vals in buckets.items():
        if vals:
            out[key] = round(float(median(vals)), 2)
    return out


def compute_new_price(
    current: float | None,
    *,
    mode: str,
    value: float,
) -> float | None:
    """
    mode:
      - absolute / target：目标价 = value
      - pct：相对现价涨跌百分比（+10 = 涨 10%）
      - delta：相对现价加减金额
    """
    m = (mode or "absolute").strip().lower()
    if m in {"absolute", "target", "abs"}:
        return round(float(value), 2) if float(value) > 0 else None
    if current is None or float(current) <= 0:
        return None
    cur = float(current)
    if m in {"pct", "percent", "百分比"}:
        return round(cur * (1.0 + float(value) / 100.0), 2)
    if m in {"delta", "amount", "加减"}:
        return round(cur + float(value), 2)
    return None


def _money_amount(raw: Any) -> float | None:
    """解析金额：支持纯数字，或 TikTok price 对象。

    get_product 常见结构::
      {"currency": "MXN", "sale_price": "231.67", "tax_exclusive_price": "231.67"}
    改价接口则用 ``amount``。
    """
    if isinstance(raw, dict):
        for key in (
            "sale_price",
            "tax_exclusive_price",
            "amount",
            "price",
            "list_price",
            "original_price",
        ):
            if key in raw and raw.get(key) not in (None, ""):
                amt = _money_amount(raw.get(key))
                if amt is not None:
                    return amt
        return None
    try:
        if raw is None or raw == "":
            return None
        v = float(raw)
        return v if v > 0 else None
    except (TypeError, ValueError):
        return None


def _sku_retail_from_api_row(sku_row: dict[str, Any]) -> float | None:
    """从 get_product 的 sku 行解析零售价。"""
    for key in ("price", "sale_price", "list_price", "original_price"):
        amt = _money_amount(sku_row.get(key))
        if amt is not None:
            return round(amt, 2)
    return None


def _fetch_one_product_prices(
    shop_id: str,
    product_id: str,
    client: Any,
) -> dict[tuple[str, str, str], float]:
    """单商品 get_product → sku 零售价。"""
    out: dict[tuple[str, str, str], float] = {}
    try:
        resp = client.get_product(product_id)
    except Exception:
        return out
    data = resp.get("data") or resp
    if not isinstance(data, dict):
        return out
    for s in data.get("skus") or []:
        if not isinstance(s, dict):
            continue
        sid = str(s.get("id") or s.get("sku_id") or "").strip()
        if not sid:
            continue
        price = _sku_retail_from_api_row(s)
        if price is not None:
            out[(shop_id, product_id, sid)] = price
    return out


def _live_product_prices(
    product_keys: list[tuple[str, str]],
    *,
    max_workers: int = 8,
) -> dict[tuple[str, str, str], float]:
    """(shop_id, product_id) → 并行拉取各 sku 实时零售价。"""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    from tiktok_open_api_client import TikTokOpenAPIClient

    out: dict[tuple[str, str, str], float] = {}
    by_shop: dict[str, set[str]] = {}
    for shop_id, product_id in product_keys:
        if shop_id and product_id:
            by_shop.setdefault(shop_id, set()).add(product_id)

    for shop_id, pids in by_shop.items():
        try:
            client = TikTokOpenAPIClient.from_shop(shop_id)
            client.ensure_ready()
        except Exception:
            continue
        pid_list = list(pids)
        workers = max(1, min(int(max_workers or 8), len(pid_list)))
        if workers == 1:
            for pid in pid_list:
                out.update(_fetch_one_product_prices(shop_id, pid, client))
            continue
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = {
                pool.submit(_fetch_one_product_prices, shop_id, pid, client): pid
                for pid in pid_list
            }
            for fut in as_completed(futs):
                try:
                    out.update(fut.result() or {})
                except Exception:
                    continue
    return out


def _resolve_anchor_local_skus(anchors: list[dict[str, Any]]) -> set[str]:
    """从锚点取本地 SKU；缺失时用目录反查。"""
    from oversell_app.models import ShopListingSku

    out: set[str] = set()
    missing_keys: list[tuple[str, str, str]] = []
    for a in anchors:
        loc = str(a.get("local_sku") or "").strip()
        if loc:
            out.add(loc)
        else:
            missing_keys.append(
                (
                    str(a.get("shop_id") or ""),
                    str(a.get("product_id") or ""),
                    str(a.get("sku_id") or ""),
                )
            )
    if missing_keys:
        shop_ids = {k[0] for k in missing_keys if k[0]}
        qs = ShopListingSku.objects.filter(shop_id__in=shop_ids).values(
            "shop_id", "product_id", "sku_id", "local_sku"
        )
        wanted = set(missing_keys)
        for r in qs:
            key = (
                str(r["shop_id"] or ""),
                str(r["product_id"] or ""),
                str(r["sku_id"] or ""),
            )
            if key in wanted:
                loc = str(r.get("local_sku") or "").strip()
                if loc:
                    out.add(loc)
    return out


def _expand_local_sku_links(
    anchors: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """按本地 SKU（含共同体）展开全部在售链接，口径对齐 SKU 链接详情。"""
    from oversell.sku_alias import community_members
    from oversell_app.models import Shop, ShopListingSku

    if not anchors:
        return []

    seed_skus = _resolve_anchor_local_skus(anchors)
    members: set[str] = set()
    for sku in seed_skus:
        members.update(community_members(sku) or [sku])
    if not members:
        # 无本地 SKU 时退回仅锚点，避免误扩同商品其它货
        out = []
        for a in anchors:
            row = dict(a)
            row["variant_role"] = "anchor"
            out.append(row)
        return out

    qs = (
        ShopListingSku.objects.filter(
            local_sku__in=list(members),
            is_active=True,
            product_status__iexact="ACTIVATE",
        )
        .exclude(product_id="")
        .exclude(sku_id="")
        .values(
            "shop_id",
            "product_id",
            "sku_id",
            "seller_sku",
            "product_title",
            "local_sku",
        )
    )

    shop_ids = {str(r["shop_id"] or "") for r in qs}
    shop_ids.update(str(a.get("shop_id") or "") for a in anchors)
    shop_names = {
        str(s.shop_id): (s.name or s.shop_id)
        for s in Shop.objects.filter(shop_id__in=[x for x in shop_ids if x])
    }
    anchor_keys = {
        (str(a["shop_id"]), str(a["product_id"]), str(a["sku_id"])) for a in anchors
    }
    anchor_meta = {
        (str(a["shop_id"]), str(a["product_id"]), str(a["sku_id"])): a for a in anchors
    }

    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for r in qs:
        full = (
            str(r["shop_id"] or ""),
            str(r["product_id"] or ""),
            str(r["sku_id"] or ""),
        )
        if not full[2] or full in seen:
            continue
        seen.add(full)
        meta = anchor_meta.get(full) or {}
        out.append(
            {
                "shop_id": full[0],
                "product_id": full[1],
                "sku_id": full[2],
                "local_sku": str(meta.get("local_sku") or r.get("local_sku") or ""),
                "seller_sku": str(meta.get("seller_sku") or r.get("seller_sku") or ""),
                "shop_name": str(
                    meta.get("shop_name") or shop_names.get(full[0], full[0])
                ),
                "product_title": str(
                    meta.get("product_title") or r.get("product_title") or ""
                ),
                "current_price_mxn": meta.get("current_price_mxn"),
                "variant_role": "anchor" if full in anchor_keys else "sibling",
            }
        )

    # 锚点若不在目录，仍保留
    for a in anchors:
        full = (str(a["shop_id"]), str(a["product_id"]), str(a["sku_id"]))
        if full in seen or not full[2]:
            continue
        seen.add(full)
        row = dict(a)
        row["variant_role"] = "anchor"
        row.setdefault("shop_name", shop_names.get(full[0], full[0]))
        out.append(row)
    return out


def _promo_prices_by_product(
    shop_id: str,
    product_ids: set[str],
) -> dict[tuple[str, str], float]:
    """(product_id, sku_id) → 进行中固定活动价。"""
    from tiktok_open_api_client import TikTokOpenAPIClient

    from .promotions import _sku_activity_amount, list_ongoing_activities

    if not shop_id or not product_ids:
        return {}
    try:
        client = TikTokOpenAPIClient.from_shop(shop_id)
        client.ensure_ready()
        activities = list_ongoing_activities(client)
    except Exception:
        return {}

    out: dict[tuple[str, str], float] = {}
    for summary in activities:
        aid = str(summary.get("id") or summary.get("activity_id") or "").strip()
        if not aid:
            continue
        try:
            detail_resp = client.get_promotion_activity(aid)
        except Exception:
            continue
        detail = detail_resp.get("data") or {}
        for p in detail.get("products") or []:
            pid = str(p.get("id") or p.get("product_id") or "").strip()
            if pid not in product_ids:
                continue
            for s in p.get("skus") or []:
                sid = str(s.get("id") or s.get("sku_id") or "").strip()
                amt = _sku_activity_amount(s)
                if sid and amt is not None and amt > 0:
                    # 多活动取更低促销价
                    key = (pid, sid)
                    prev = out.get(key)
                    out[key] = amt if prev is None else min(prev, amt)
    return out


def list_adjust_skus(
    *,
    q: str = "",
    shop_ids: list[str] | None = None,
    page: int = 1,
    page_size: int = 30,
) -> dict[str, Any]:
    """本地 SKU 汇总：链接数 / 店铺数 / 限价 / 现价缓存时间。

    目录里偶发把（A）/ (F) 等卖家字母标写进 local_sku；此处归一成真实本地 SKU 再合并。
    """
    _setup_django()
    from collections import defaultdict

    from django.db.models import Count
    from oversell.sku_alias import community_members
    from oversell_app.models import ShopListingSku

    page = max(1, int(page or 1))
    page_size = min(max(int(page_size or 30), 1), 100)
    base_qs = (
        ShopListingSku.objects.filter(is_active=True, product_status="ACTIVATE")
        .exclude(local_sku="")
        .exclude(product_id="")
        .exclude(sku_id="")
    )
    if shop_ids is not None:
        base_qs = base_qs.filter(shop_id__in=list(shop_ids))

    needle = normalize_sku_label(q)
    needle_canon, _ = canonicalize_adjust_local_sku(needle) if needle else ("", "")

    # 全量按 raw local_sku 聚合后在内存归一合并（约两千级，避免脏编码漏合并）
    import time as _time

    cache_key = tuple(sorted(str(s) for s in shop_ids)) if shop_ids is not None else ("*",)
    hit = _ADJUST_LIST_CACHE.get(cache_key)
    if hit and _time.monotonic() - hit[0] < 60:
        raw_rows, real_skus = hit[1], hit[2]
    else:
        raw_rows = list(
            base_qs.values("local_sku")
            .annotate(
                listing_count=Count("id"),
                shop_count=Count("shop_id", distinct=True),
            )
            .order_by("local_sku")
        )
        real_skus = _load_real_local_skus()
        _ADJUST_LIST_CACHE[cache_key] = (_time.monotonic(), raw_rows, real_skus)

    merged: dict[str, dict[str, Any]] = {}
    mark_votes: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    raw_keys_by_canon: dict[str, list[str]] = defaultdict(list)

    for r in raw_rows:
        raw = str(r.get("local_sku") or "").strip()
        # 全量合并只做去字母标；白名单解析留给当前页
        canon, mark = canonicalize_adjust_local_sku(raw, resolve_known=False)
        if not canon:
            continue
        # 仅展示蓝舸/防超卖里真实存在的本地 SKU，过滤 jia ju、卖家自编码等
        if canon not in real_skus:
            continue
        if raw and raw not in raw_keys_by_canon[canon]:
            raw_keys_by_canon[canon].append(raw)
        if mark:
            mark_votes[canon][mark] += int(r.get("listing_count") or 0)
        slot = merged.get(canon)
        link_n = int(r.get("listing_count") or 0)
        shop_n = int(r.get("shop_count") or 0)
        if not slot:
            merged[canon] = {
                "local_sku": canon,
                "listing_count": link_n,
                "shop_count": shop_n,
            }
        else:
            slot["listing_count"] = int(slot["listing_count"] or 0) + link_n
            # 跨脏编码店铺去重在下方仅对当前页精确重算
            slot["shop_count"] = max(int(slot.get("shop_count") or 0), shop_n)

    ordered = sorted(merged.keys())
    if needle:
        n_u = needle.upper()
        nc_u = (needle_canon or "").upper()
        ordered = [
            sku
            for sku in ordered
            if n_u in sku.upper()
            or (nc_u and nc_u in sku.upper())
            or any(n_u in normalize_sku_label(raw).upper() for raw in raw_keys_by_canon.get(sku, []))
        ]

    total = len(ordered)
    offset = (page - 1) * page_size
    page_skus = ordered[offset : offset + page_size]

    keys_by_sku: dict[str, list[str]] = {}
    all_lookup: list[str] = []
    for sku in page_skus:
        keys = list(community_members(sku) or [sku])
        for raw in raw_keys_by_canon.get(sku, []):
            if raw not in keys:
                keys.append(raw)
        keys_by_sku[sku] = keys
        all_lookup.extend(keys)

    if page_skus and all_lookup:
        # 一次查出当前页涉及的 raw 键，再按 canon 汇总，避免 N+1
        recount_rows = list(
            base_qs.filter(local_sku__in=list(dict.fromkeys(all_lookup)))
            .values("local_sku")
            .annotate(
                listing_count=Count("id"),
                shop_count=Count("shop_id", distinct=True),
            )
        )
        # shop 精确去重：拉 shop_id 集合（仅当前页键）
        shop_pairs = list(
            base_qs.filter(local_sku__in=list(dict.fromkeys(all_lookup))).values_list(
                "local_sku", "shop_id"
            )
        )
        shops_by_raw: dict[str, set[str]] = defaultdict(set)
        links_by_raw: dict[str, int] = {
            str(r["local_sku"]): int(r["listing_count"] or 0) for r in recount_rows
        }
        for loc, sid in shop_pairs:
            if sid:
                shops_by_raw[str(loc)].add(str(sid))

        for sku in page_skus:
            keys = keys_by_sku.get(sku) or [sku]
            link_n = sum(links_by_raw.get(k, 0) for k in keys)
            shops: set[str] = set()
            for k in keys:
                shops |= shops_by_raw.get(k, set())
            merged[sku]["listing_count"] = int(link_n)
            merged[sku]["shop_count"] = len(shops)
            # 字母标：合并脏编码选票
            for k in keys:
                _c, mk = canonicalize_adjust_local_sku(k, resolve_known=False)
                if mk:
                    mark_votes[sku][mk] += links_by_raw.get(k, 1)

    limits = _limit_map(page_skus)
    cache_keys = list(dict.fromkeys(all_lookup + page_skus))
    cache_at = _price_cache_max_at(cache_keys)

    items = []
    for sku in page_skus:
        slot = merged[sku]
        votes = mark_votes.get(sku) or {}
        seller_mark = max(votes.items(), key=lambda kv: kv[1])[0] if votes else ""
        display_sku, _ = canonicalize_adjust_local_sku(sku, resolve_known=True)
        display_sku = display_sku or sku
        fetched = cache_at.get(display_sku) or cache_at.get(sku)
        if not fetched:
            for k in keys_by_sku.get(sku) or []:
                fetched = cache_at.get(k)
                if fetched:
                    break
        items.append(
            {
                "local_sku": display_sku,
                "seller_mark": seller_mark,
                "product_name": "",
                "listing_count": int(slot.get("listing_count") or 0),
                "shop_count": int(slot.get("shop_count") or 0),
                "limit_price_mxn": limits.get(display_sku) or limits.get(sku),
                "price_cached_at": fetched.isoformat() if fetched else None,
            }
        )
    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, (total + page_size - 1) // page_size) if total else 1,
    }


def _catalog_listings_for_sku(
    sku: str,
    *,
    shop_ids: list[str] | None = None,
) -> tuple[list[str], list[dict[str, Any]]]:
    from oversell.sku_alias import community_members
    from oversell_app.models import ShopListingSku

    canon, _ = canonicalize_adjust_local_sku(sku)
    canon = canon or normalize_sku_label(sku)
    lookup_keys = _listing_local_sku_keys(canon)
    display_members = list(community_members(canon) or [canon])
    qs = (
        ShopListingSku.objects.filter(
            local_sku__in=list(lookup_keys),
            is_active=True,
            product_status="ACTIVATE",
        )
        .exclude(product_id="")
        .exclude(sku_id="")
    )
    if shop_ids is not None:
        qs = qs.filter(shop_id__in=list(shop_ids))

    seen: set[tuple[str, str, str]] = set()
    listings: list[dict[str, Any]] = []
    for r in qs.values(
        "shop_id", "product_id", "sku_id", "seller_sku", "product_title", "local_sku"
    ):
        key = (
            str(r["shop_id"] or ""),
            str(r["product_id"] or ""),
            str(r["sku_id"] or ""),
        )
        if not all(key) or key in seen:
            continue
        seen.add(key)
        row_canon, _ = canonicalize_adjust_local_sku(str(r.get("local_sku") or canon))
        listings.append(
            {
                "shop_id": key[0],
                "product_id": key[1],
                "sku_id": key[2],
                "seller_sku": normalize_sku_label(str(r.get("seller_sku") or "")),
                "product_title": str(r.get("product_title") or ""),
                "local_sku": row_canon or canon,
                "link_source": "catalog",
            }
        )
    return display_members, listings


def _attach_listing_meta(
    sku: str,
    members: list[str],
    listings: list[dict[str, Any]],
    *,
    prefer_cache: bool = True,
    live_map: dict[tuple[str, str, str], float] | None = None,
) -> dict[str, Any]:
    from oversell_app.models import Shop

    live_map = live_map or {}
    keys = [(x["shop_id"], x["product_id"], x["sku_id"]) for x in listings]
    cache_map = _load_price_cache_map(keys) if prefer_cache else {}

    need_order = [
        k
        for k in keys
        if k not in live_map
        and (
            k not in cache_map
            or cache_map[k].get("price_mxn") in (None, "", 0)
        )
    ]
    order_map = _recent_listing_prices(need_order) if need_order else {}

    shop_names = {
        str(s.shop_id): (s.name or s.shop_id)
        for s in Shop.objects.filter(shop_id__in={x["shop_id"] for x in listings})
    }
    limit = _limit_map([sku]).get(sku)
    names = _name_map([sku])
    latest_cache_at = None
    for row in listings:
        key = (row["shop_id"], row["product_id"], row["sku_id"])
        row["shop_name"] = shop_names.get(row["shop_id"], row["shop_id"])
        row["limit_price_mxn"] = limit
        cached = cache_map.get(key) or {}
        cat = cached.get("fetched_at")
        if cat and (latest_cache_at is None or cat > latest_cache_at):
            latest_cache_at = cat
        if key in live_map:
            row["current_price_mxn"] = live_map[key]
            row["price_source"] = "product_api"
            row["price_cached_at"] = None
        elif cached.get("price_mxn") not in (None, ""):
            try:
                row["current_price_mxn"] = float(cached["price_mxn"])
            except (TypeError, ValueError):
                row["current_price_mxn"] = None
            row["price_source"] = "cache"
            row["price_cached_at"] = cat.isoformat() if cat else None
        elif key in order_map:
            row["current_price_mxn"] = order_map[key]
            row["price_source"] = "order_median"
            row["price_cached_at"] = None
        else:
            row["current_price_mxn"] = None
            row["price_source"] = "unknown"
            row["price_cached_at"] = cat.isoformat() if cat else None

    listings.sort(
        key=lambda x: (
            str(x.get("shop_name") or ""),
            str(x.get("seller_sku") or ""),
            str(x.get("product_id") or ""),
        )
    )
    return {
        "local_sku": normalize_sku_label(sku),
        "product_name": names.get(sku) or "",
        "community_members": [normalize_sku_label(m) for m in members],
        "limit_price_mxn": limit,
        "listing_count": len(listings),
        "price_cached_at": latest_cache_at.isoformat() if latest_cache_at else None,
        "items": listings,
    }


def list_adjust_listings(
    local_sku: str,
    *,
    shop_ids: list[str] | None = None,
    fetch_live_price: bool = False,
) -> dict[str, Any]:
    """某本地 SKU 下在售链接（默认读现价缓存，不打 TikTok）。"""
    _setup_django()
    sku = normalize_sku_label(local_sku)
    if not sku:
        return {"local_sku": "", "items": [], "limit_price_mxn": None, "error": "local_sku 必填"}

    members, listings = _catalog_listings_for_sku(sku, shop_ids=shop_ids)
    live_map: dict[tuple[str, str, str], float] = {}
    if fetch_live_price and listings:
        live_map = _live_product_prices(
            list({(x["shop_id"], x["product_id"]) for x in listings}),
            max_workers=8,
        )
        # 写入缓存
        cache_rows = []
        for row in listings:
            key = (row["shop_id"], row["product_id"], row["sku_id"])
            price = live_map.get(key)
            cache_rows.append(
                {
                    "shop_id": row["shop_id"],
                    "product_id": row["product_id"],
                    "sku_id": row["sku_id"],
                    "local_sku": row["local_sku"],
                    "price_mxn": price,
                    "error": "" if price is not None else "no_price_in_product_api",
                }
            )
        _upsert_price_cache(cache_rows)

    return _attach_listing_meta(
        sku, members, listings, prefer_cache=True, live_map=live_map
    )


def refresh_prices_for_local_sku(
    local_sku: str,
    *,
    shop_ids: list[str] | None = None,
) -> dict[str, Any]:
    """手动加载/刷新该本地 SKU 下全部链接现价并写入缓存。"""
    return list_adjust_listings(
        local_sku, shop_ids=shop_ids, fetch_live_price=True
    )


def preview_adjust(
    targets: list[dict[str, Any]],
    *,
    mode: str,
    value: float,
    allow_below_limit: bool = False,
    variant_scope: str = "local_sku",
) -> dict[str, Any]:
    """预览改价结果（不调改价 API；会尽量拉实时价）。

    variant_scope:
      - selected：只改传入的链接
      - local_sku：扩成该本地 SKU（含共同体）下全部链接，口径对齐 SKU 链接详情
    """
    _setup_django()
    from .rule_settings import ensure_runtime_config

    ensure_runtime_config()
    raw_scope = (variant_scope or "local_sku").strip().lower()
    # 兼容旧参数：product/all → local_sku；sku → selected
    if raw_scope in {"selected", "sku", "link", "仅所选"}:
        scope = "selected"
    else:
        scope = "local_sku"

    anchors: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for t in targets or []:
        shop_id = str(t.get("shop_id") or "").strip()
        product_id = str(t.get("product_id") or "").strip()
        sku_id = str(t.get("sku_id") or "").strip()
        if not shop_id or not product_id or not sku_id:
            continue
        key = (shop_id, product_id, sku_id)
        if key in seen:
            continue
        seen.add(key)
        anchors.append(
            {
                "shop_id": shop_id,
                "product_id": product_id,
                "sku_id": sku_id,
                "local_sku": str(t.get("local_sku") or "").strip(),
                "seller_sku": str(t.get("seller_sku") or ""),
                "shop_name": str(t.get("shop_name") or ""),
                "product_title": str(t.get("product_title") or ""),
                "current_price_mxn": t.get("current_price_mxn"),
                "variant_role": "anchor",
            }
        )

    if not anchors:
        return {
            "ok": False,
            "error": "没有可预览的链接",
            "items": [],
            "ready_count": 0,
            "blocked_count": 0,
            "variant_scope": scope,
        }

    cleaned = (
        _expand_local_sku_links(anchors) if scope == "local_sku" else list(anchors)
    )

    # 现价：优先 Product API，再订单中位价 / 入参
    product_keys = list({(x["shop_id"], x["product_id"]) for x in cleaned})
    live_map = _live_product_prices(product_keys)
    all_keys = [(x["shop_id"], x["product_id"], x["sku_id"]) for x in cleaned]
    order_map = _recent_listing_prices(all_keys)

    for row in cleaned:
        key = (row["shop_id"], row["product_id"], row["sku_id"])
        current_f: float | None = None
        source = "unknown"
        if key in live_map:
            current_f = live_map[key]
            source = "product_api"
        else:
            raw = row.get("current_price_mxn")
            try:
                current_f = float(raw) if raw not in (None, "") else None
            except (TypeError, ValueError):
                current_f = None
            if current_f is not None and current_f > 0:
                source = "input"
            elif key in order_map:
                current_f = order_map[key]
                source = "order_median"
            else:
                current_f = None
        row["current_price_mxn"] = current_f
        row["price_source"] = source

    # 促销现价（按店拉进行中活动；仅匹配已展开链接的 sku）
    promo_map: dict[tuple[str, str, str], float] = {}
    by_shop_products: dict[str, set[str]] = {}
    wanted_skus = {
        (x["shop_id"], x["product_id"], x["sku_id"]) for x in cleaned
    }
    for x in cleaned:
        by_shop_products.setdefault(x["shop_id"], set()).add(x["product_id"])
    for shop_id, pids in by_shop_products.items():
        for (pid, sid), amt in _promo_prices_by_product(shop_id, pids).items():
            key = (shop_id, pid, sid)
            if key in wanted_skus:
                promo_map[key] = amt

    # SKU 维度：目标价 = 该 SKU 全部链接统一目标；涨跌%/加减各自套用
    m = (mode or "absolute").strip().lower()
    skus = list({x["local_sku"] for x in cleaned if x["local_sku"]})
    limits = _limit_map(skus)

    items: list[dict[str, Any]] = []
    ready = 0
    blocked = 0
    for row in cleaned:
        key = (row["shop_id"], row["product_id"], row["sku_id"])
        current_f = row.get("current_price_mxn")
        try:
            current_f = float(current_f) if current_f not in (None, "") else None
        except (TypeError, ValueError):
            current_f = None

        apply_mode = m
        apply_value = float(value)
        note_bits: list[str] = []
        if scope == "local_sku" and row.get("variant_role") == "sibling":
            note_bits.append("同本地SKU链接")
        new_price = compute_new_price(current_f, mode=apply_mode, value=apply_value)
        # 目标价模式不依赖现价，可直接落地
        if m in {"absolute", "target", "abs"} and float(value) > 0:
            new_price = round(float(value), 2)
            if scope == "local_sku":
                note_bits.append("SKU统一目标价")

        promo_cur = promo_map.get(key)
        promo_new: float | None = None
        if promo_cur is not None and new_price is not None and new_price > 0:
            from .promotions import _calc_new_promo_price

            promo_new = _calc_new_promo_price(
                float(promo_cur),
                step_pct=None,
                old_retail=current_f,
                new_retail=float(new_price),
                mode=str(getattr(cfg, "PROMO_SYNC_MODE", "target") or "target"),
            )

        limit = limits.get(row["local_sku"]) if row["local_sku"] else None
        status = "ready"
        if new_price is None or new_price <= 0:
            status = "blocked"
            note_bits.append("无法计算新价（涨跌%/加减需有现价；目标价须 > 0）")
        elif limit is not None and new_price < float(limit) - 0.01 and not allow_below_limit:
            status = "blocked"
            note_bits.append(f"新价 {new_price:.2f} 低于限价 {float(limit):.2f}")
        elif limit is not None and new_price < float(limit) - 0.01 and allow_below_limit:
            note_bits.append(f"低于限价 {float(limit):.2f}（已允许）")

        if status == "ready":
            ready += 1
        else:
            blocked += 1

        items.append(
            {
                **row,
                "current_price_mxn": current_f,
                "new_price_mxn": new_price,
                "current_promo_mxn": promo_cur,
                "new_promo_mxn": promo_new,
                "limit_price_mxn": limit,
                "status": status,
                "note": "；".join(note_bits),
                "apply_mode": apply_mode,
                "apply_value": apply_value,
            }
        )

    items.sort(
        key=lambda x: (
            str(x.get("local_sku") or ""),
            str(x.get("shop_name") or ""),
            0 if x.get("variant_role") == "anchor" else 1,
            str(x.get("seller_sku") or ""),
        )
    )

    return {
        "ok": True,
        "mode": mode,
        "value": value,
        "variant_scope": scope,
        "allow_below_limit": bool(allow_below_limit),
        "items": items,
        "ready_count": ready,
        "blocked_count": blocked,
        "total": len(items),
        "expanded_count": (
            max(0, len(cleaned) - len(anchors)) if scope == "local_sku" else 0
        ),
    }


def execute_adjust(
    items: list[dict[str, Any]],
    *,
    dry_run: bool | None = None,
    sync_promotion: bool | None = None,
    allow_below_limit: bool = False,
) -> dict[str, Any]:
    """对预览通过的链接逐条改价。"""
    _setup_django()
    from .rule_settings import ensure_runtime_config

    ensure_runtime_config()
    if dry_run is None:
        dry_run = bool(cfg.DRY_RUN)
    if sync_promotion is None:
        sync_promotion = bool(cfg.SYNC_PROMOTION_PRICE)

    prepared: list[dict[str, Any]] = []
    for row in items or []:
        if str(row.get("status") or "ready") == "blocked":
            continue
        shop_id = str(row.get("shop_id") or "").strip()
        product_id = str(row.get("product_id") or "").strip()
        sku_id = str(row.get("sku_id") or "").strip()
        local_sku = str(row.get("local_sku") or "").strip()
        try:
            new_price = float(row.get("new_price_mxn"))
        except (TypeError, ValueError):
            continue
        if not shop_id or not product_id or not sku_id or new_price <= 0:
            continue
        prepared.append(
            {
                "shop_id": shop_id,
                "product_id": product_id,
                "sku_id": sku_id,
                "local_sku": local_sku,
                "seller_sku": str(row.get("seller_sku") or ""),
                "current_price_mxn": row.get("current_price_mxn"),
                "new_price_mxn": round(new_price, 2),
                "limit_price_mxn": row.get("limit_price_mxn"),
            }
        )

    if not prepared:
        return {
            "ok": False,
            "error": "没有可执行的链接",
            "dry_run": dry_run,
            "results": [],
            "success": 0,
            "failed": 0,
        }
    if len(prepared) > MAX_EXECUTE_LINKS:
        return {
            "ok": False,
            "error": f"单次最多执行 {MAX_EXECUTE_LINKS} 条链接，当前 {len(prepared)}",
            "dry_run": dry_run,
            "results": [],
            "success": 0,
            "failed": 0,
        }

    # 再次校验限价
    skus = list({x["local_sku"] for x in prepared if x["local_sku"]})
    limits = _limit_map(skus)
    results: list[dict[str, Any]] = []
    success = 0
    failed = 0
    for row in prepared:
        limit = limits.get(row["local_sku"])
        if (
            limit is not None
            and row["new_price_mxn"] < float(limit) - 0.01
            and not allow_below_limit
        ):
            results.append(
                {
                    **row,
                    "ok": False,
                    "error": f"低于限价 {float(limit):.2f}",
                    "dry_run": dry_run,
                }
            )
            failed += 1
            continue
        res = execute_price_update(
            row["shop_id"],
            product_id=row["product_id"],
            sku_id=row["sku_id"],
            local_sku=row["local_sku"],
            new_price_mxn=row["new_price_mxn"],
            current_price_mxn=row.get("current_price_mxn"),
            floor_price_mxn=None if allow_below_limit else limit,
            dry_run=dry_run,
            sync_promotion=sync_promotion,
        )
        ok = bool(res.get("ok"))
        if ok:
            success += 1
        else:
            failed += 1
        results.append(
            {
                **row,
                "ok": ok,
                "error": res.get("error"),
                "dry_run": bool(res.get("dry_run")),
                "partial": bool(res.get("partial")),
                "promotion_sync": res.get("promotion_sync"),
                "note": res.get("note"),
            }
        )

    # LIVE 成功：把新价写入现价缓存，前端列表可直接回写
    if not dry_run:
        cache_rows = [
            {
                "shop_id": r["shop_id"],
                "product_id": r["product_id"],
                "sku_id": r["sku_id"],
                "local_sku": r.get("local_sku") or "",
                "price_mxn": r["new_price_mxn"],
                "currency": "MXN",
                "error": "",
            }
            for r in results
            if r.get("ok") and r.get("new_price_mxn") is not None
        ]
        if cache_rows:
            try:
                _upsert_price_cache(cache_rows)
            except Exception:
                pass

    return {
        "ok": failed == 0,
        "dry_run": dry_run,
        "success": success,
        "failed": failed,
        "total": len(results),
        "results": results,
        "note": (
            "DRY_RUN：未真实改价"
            if dry_run
            else f"成功 {success} / 失败 {failed}"
        ),
    }
