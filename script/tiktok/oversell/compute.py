"""汇总销量并写入 sku_metrics（按多产品共同体汇总）。"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Iterable

from . import config as cfg
from .db import (
    bulk_upsert_sku_metrics,
    first_sale_dates,
    init_db,
    sales_by_sku_date,
    stock_avail_map,
)
from .metrics import compute_sku_metrics, window_sums
from .sku_alias import (
    community_avail_sum,
    community_canonical,
    community_members,
    ensure_alias_seeded,
    expand_skus_to_communities,
)


def _sales_rows_to_daily(sales_rows: list[dict]) -> dict[str, dict[str, float]]:
    """
    按本地 SKU 聚合日销；组合 ZH-(A+B) 订单会按卖家命名拆到各部件。
    sales_by_sku_date 已按 OrderLine.local_sku 聚合，这里再按共同体合并。
    """
    daily: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for r in sales_rows:
        sku = str(r.get("local_sku") or "").strip()
        if not sku:
            continue
        d = str(r.get("create_date") or "")[:10]
        q = float(r.get("qty") or 0)
        if not d or q == 0:
            continue
        # 销量记在订单 local_sku；共同体汇总时再合并
        daily[sku][d] += q
    return daily


def _merge_community_daily(
    daily: dict[str, dict[str, float]],
) -> dict[str, dict[str, float]]:
    """把同共同体成员日销合并到 canonical key。"""
    merged: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    seen_groups: set[str] = set()
    for sku, days in daily.items():
        canon = community_canonical(sku)
        for d, q in days.items():
            merged[canon][d] += q
        seen_groups.add(canon)
    # 无销量但有库存的共同体也要出现
    return merged


def recompute_all_metrics(
    *,
    only_skus: Iterable[str] | None = None,
    force_all: bool = False,
    verbose: bool = True,
) -> list[dict]:
    """
    重算标签。
    - force_all / only_skus is None：全量 SKU
    - only_skus：只重算脏 SKU（扩展到整共同体）
    日销 / V / avail 按共同体汇总；结果写到共同体每个成员行。
    """
    from .rule_settings import ensure_runtime_config

    ensure_runtime_config()
    ensure_alias_seeded()
    init_db()
    today = date.today()
    start = (today - timedelta(days=14)).isoformat()

    sales_rows = sales_by_sku_date(start, cfg.CANCELLED_STATUSES)
    daily_raw = _sales_rows_to_daily(sales_rows)
    daily_comm = _merge_community_daily(daily_raw)

    first_map = first_sale_dates()
    stock_map = stock_avail_map()
    from .phantom_sku import is_phantom_local_sku

    all_member_skus = {
        s
        for s in (set(daily_raw.keys()) | set(stock_map.keys()))
        if s and not is_phantom_local_sku(s)
    }
    all_canons = {community_canonical(s) for s in all_member_skus}
    all_canons |= set(daily_comm.keys())
    # MySQL PK 大小写不敏感：同 SKU 不同大小写只保留一个 canon（优先库存侧写法）
    canon_ci: dict[str, str] = {}
    for c in sorted(all_canons):
        low = c.lower()
        if low in canon_ci and c not in stock_map:
            continue
        if low in canon_ci and canon_ci[low] in stock_map and c not in stock_map:
            continue
        if c in stock_map or low not in canon_ci:
            canon_ci[low] = c
    all_canons = set(canon_ci.values())

    if force_all or only_skus is None:
        canons = all_canons
        scope = "全量共同体"
    else:
        wanted = expand_skus_to_communities({s for s in only_skus if s})
        canons = {community_canonical(s) for s in wanted} & all_canons
        canons |= {community_canonical(s) for s in wanted if s in daily_raw}
        # 脏路径也要按 lower 折叠，避免 1PC / 1pc 当成两个共同体
        dirty_ci: dict[str, str] = {}
        for c in sorted(canons):
            low = c.lower()
            if low in dirty_ci and c not in stock_map:
                continue
            if low in dirty_ci and dirty_ci[low] in stock_map and c not in stock_map:
                continue
            if c in stock_map or low not in dirty_ci:
                dirty_ci[low] = c
        canons = set(dirty_ci.values())
        scope = f"脏共同体={len(canons)}"

    if not canons:
        if verbose:
            print("[oversell] 指标计算跳过：无需要更新的 SKU")
        return []

    if verbose:
        print(
            f"[oversell] 指标计算开始（{scope}），"
            f"安全缓冲 units={cfg.STOCK_SAFETY_BUFFER_UNITS} "
            f"days={cfg.STOCK_SAFETY_BUFFER_DAYS}"
        )

    results: list[dict] = []
    metrics_objs = []
    try:
        from oversell_app.models import PurchaseHeadwayCost

        product_tag_map = {
            str(r.local_sku): (r.product_tag or "")
            for r in PurchaseHeadwayCost.objects.all().only("local_sku", "product_tag")
        }
    except Exception:
        product_tag_map = {}

    for canon in sorted(canons):
        members = community_members(canon)
        # 合并日销（已在 daily_comm）
        day_map = daily_comm.get(canon, {})
        # 若 canonical 无销量但成员有（合并遗漏），再补一次
        if not day_map:
            for m in members:
                for d, q in daily_raw.get(m, {}).items():
                    day_map[d] = day_map.get(d, 0) + q
        s3, s7, s14 = window_sums(day_map, today)
        raw_avail = community_avail_sum(canon, stock_map)
        # first_sale：取成员最早
        firsts = [first_map[m] for m in members if m in first_map and first_map[m]]
        first_sale = min(firsts) if firsts else first_map.get(canon)
        product_tag = ""
        for member in members:
            pt = (product_tag_map.get(member) or "").strip()
            if pt:
                product_tag = pt
                break

        m = compute_sku_metrics(
            canon,
            avail=raw_avail,
            sold_3d=s3,
            sold_7d=s7,
            sold_14d=s14,
            first_sale_date=first_sale,
            today=today,
            apply_safety_buffer=True,
            product_tag=product_tag or None,
        )
        # 写到每个成员，便于列表/链接页按任意别名查询
        for member in members:
            from copy import copy

            mm = copy(m)
            mm.local_sku = member
            metrics_objs.append(mm)
            results.append(
                {
                    "local_sku": member,
                    "canonical_sku": canon,
                    "avail": m.avail,
                    "raw_avail": raw_avail,
                    "community_avail": raw_avail,
                    "v": m.v,
                    "days_left": m.days_left,
                    "sales_tag": m.sales_tag,
                    "life_tag": m.life_tag,
                    "v_band": m.v_band,
                    "days_band": m.days_band,
                    "sold_3d": m.sold_3d,
                    "sold_7d": m.sold_7d,
                    "sold_14d": m.sold_14d,
                }
            )

    bulk_upsert_sku_metrics(metrics_objs)

    if verbose:
        tag_count: dict[str, int] = defaultdict(int)
        seen_c: set[str] = set()
        for r in results:
            c = r["canonical_sku"]
            if c in seen_c:
                continue
            seen_c.add(c)
            tag_count[r["sales_tag"]] += 1
        print(
            f"[oversell] 指标计算完成 共同体={len(seen_c)} 行={len(results)} "
            f"标签分布={dict(tag_count)}"
        )
    return results
