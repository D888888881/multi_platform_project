"""蓝舸补货增量 → TikTok 关联链接虚拟库存各 +Δ。

补货策略（2026-08）：
- 仅门户「刷新蓝舸库存」手动触发（stock.skip_replenish=False）
- 防超卖轮询只对账本地基线，不自动推 TikTok
- 增量相对「补货水位」replenish_watermark，不是每次同步都会抬的 langex_avail
- 推送量 = (当前蓝舸 − 水位) + 水位之后净扣减销量（还原被卖出冲掉的到货）
- 按店铺并发；单店内一次读库存、批量写
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from . import config as cfg


def detect_langex_increases(
    stock: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """
    对比补货水位，找出应推送 TikTok 的到货量。

    - 水位 replenish_watermark：仅补货成功后抬升；自动/仅同步不抬
    - 无水位时回退 langex_avail；仍无则跳过（首次只建基线）
    - 推送量 = (new − watermark) + 区间净扣减（deduct − restore）
    - 小于 REPLENISH_MIN_DELTA 忽略
    - 同一共同体多成员取最大 Δ，避免同一链接重复加
    """
    from django.utils.dateparse import parse_datetime
    from oversell_app.models import StockDeductionLog, StockSnapshot

    from .db import get_cursor
    from .sku_alias import community_canonical, community_members

    if not stock:
        return []

    min_delta = max(1, int(getattr(cfg, "REPLENISH_MIN_DELTA", 1) or 1))
    keys = [str(s).strip() for s in stock.keys() if str(s).strip()]
    existing_rows = list(StockSnapshot.objects.filter(local_sku__in=keys))
    by_exact = {s.local_sku: s for s in existing_rows}
    by_ci = {s.local_sku.lower(): s for s in existing_rows}

    baseline_fallback_at: datetime | None = None
    raw_cursor = get_cursor(cfg.STOCK_BASELINE_CURSOR, "") or ""
    if raw_cursor:
        try:
            baseline_fallback_at = parse_datetime(str(raw_cursor))
        except Exception:
            baseline_fallback_at = None

    # sku -> (new_avail, watermark, watermark_at, members)
    candidates: list[dict[str, Any]] = []
    member_set: set[str] = set()
    earliest_at: datetime | None = None

    for sku_raw, info in stock.items():
        sku = str(sku_raw or "").strip()
        if not sku:
            continue
        new_avail = int((info or {}).get("avail") or 0)
        obj = by_exact.get(sku) or by_ci.get(sku.lower())
        if obj is None:
            continue
        wm_raw = getattr(obj, "replenish_watermark", None)
        lx_raw = getattr(obj, "langex_avail", None)
        if wm_raw is not None:
            watermark = int(wm_raw)
        elif lx_raw is not None:
            watermark = int(lx_raw)
        else:
            continue
        wm_at = getattr(obj, "replenish_watermark_at", None) or baseline_fallback_at
        members = [m for m in community_members(sku) if m] or [sku]
        member_set.update(members)
        if wm_at is not None:
            if earliest_at is None or wm_at < earliest_at:
                earliest_at = wm_at
        candidates.append(
            {
                "local_sku": sku,
                "new_avail": new_avail,
                "watermark": watermark,
                "watermark_at": wm_at,
                "members": members,
                "canonical": community_canonical(sku),
            }
        )

    sold_logs: list[dict[str, Any]] = []
    if member_set and earliest_at is not None:
        sold_logs = list(
            StockDeductionLog.objects.filter(
                local_sku__in=list(member_set),
                created_at__gte=earliest_at,
                action__in=["deduct", "restore"],
            ).values("local_sku", "action", "qty", "created_at")
        )

    raw: list[dict[str, Any]] = []
    for c in candidates:
        wm_at = c["watermark_at"]
        members = set(c["members"])
        net_sold = 0
        if wm_at is not None:
            for log in sold_logs:
                if log["local_sku"] not in members:
                    continue
                if log["created_at"] < wm_at:
                    continue
                qty = int(log["qty"] or 0)
                if log["action"] == "deduct":
                    net_sold += qty
                else:
                    net_sold -= qty

        watermark = int(c["watermark"])
        new_avail = int(c["new_avail"])
        net = new_avail - watermark
        delta = net + max(0, net_sold)
        if delta < min_delta:
            continue
        raw.append(
            {
                "local_sku": c["local_sku"],
                "old_avail": watermark,
                "new_avail": new_avail,
                "delta": delta,
                "net_change": net,
                "sold_since": max(0, net_sold),
                "canonical": c["canonical"],
            }
        )

    best: dict[str, dict[str, Any]] = {}
    for row in raw:
        ckey = str(row["canonical"])
        prev = best.get(ckey)
        if prev is None or int(row["delta"]) > int(prev["delta"]):
            best[ckey] = row
    return list(best.values())


def advance_replenish_watermarks(
    rows: list[dict[str, Any]],
    *,
    at: datetime | None = None,
) -> int:
    """补货成功后抬升水位到本次蓝舸 new_avail。"""
    from django.utils import timezone
    from oversell_app.models import StockSnapshot

    if not rows:
        return 0
    now = at or timezone.now()
    by_sku = {
        str(r.get("local_sku") or "").strip(): int(r.get("new_avail") or 0)
        for r in rows
        if str(r.get("local_sku") or "").strip()
    }
    if not by_sku:
        return 0
    objs = list(StockSnapshot.objects.filter(local_sku__in=list(by_sku.keys())))
    by_ci = {o.local_sku.lower(): o for o in objs}
    to_update: list = []
    for sku, new_avail in by_sku.items():
        obj = by_ci.get(sku.lower())
        if obj is None:
            continue
        obj.replenish_watermark = int(new_avail)
        obj.replenish_watermark_at = now
        to_update.append(obj)
    if to_update:
        StockSnapshot.objects.bulk_update(
            to_update,
            ["replenish_watermark", "replenish_watermark_at"],
            batch_size=max(100, int(cfg.DB_BULK_BATCH_SIZE)),
        )
    return len(to_update)


def replenish_listings_by_delta(
    local_sku: str,
    delta: int,
    *,
    dry_run: bool | None = None,
    old_avail: int | None = None,
    new_avail: int | None = None,
) -> dict[str, Any]:
    """
    给 local_sku（含共同体）关联的每条可解析链接：当前虚拟库存 + delta。
    TikTok API 为绝对值 SET，故先 GET 再 SET。
    """
    from .inventory_zero import _apply_inventory_updates, partition_listings_by_ids
    from .sku_links import fetch_listing_inventories, list_links_for_local_sku, save_inventory_cache

    if dry_run is None:
        dry_run = bool(cfg.DRY_RUN)

    sku = str(local_sku or "").strip()
    d = int(delta or 0)
    if not sku or d <= 0:
        return {
            "ok": False,
            "local_sku": sku,
            "delta": d,
            "error": "local_sku 或 delta 无效",
            "link_update_count": 0,
        }

    links = list_links_for_local_sku(sku)
    from .db import stock_avail_map
    from .link_guard import filter_links_for_plan
    from .link_guard_audit import log_cross_community_rejections
    from .combo_bundle import combo_link_status

    stock_map = stock_avail_map()

    links, rejected = filter_links_for_plan(sku, links)
    if rejected:
        log_cross_community_rejections(
            sku,
            rejected,
            action="replenish",
            dry_run=bool(dry_run),
        )
    if not links:
        return {
            "ok": True,
            "local_sku": sku,
            "delta": d,
            "old_avail": old_avail,
            "new_avail": new_avail,
            "dry_run": dry_run,
            "link_update_count": 0,
            "success_count": 0,
            "warning": "无关联链接",
            "details": [],
            "api_results": [],
        }

    complete, incomplete = partition_listings_by_ids(links)
    skipped: list[dict[str, Any]] = []
    for lk in incomplete:
        skipped.append(
            {
                "shop_id": lk.get("shop_id"),
                "seller_sku": lk.get("seller_sku"),
                "reason": "缺 product_id/sku_id",
            }
        )

    invs = fetch_listing_inventories(complete, persist=True) if complete else []
    inv_map: dict[tuple[str, str, str], dict[str, Any]] = {}
    for r in invs:
        key = (
            str(r.get("shop_id") or ""),
            str(r.get("product_id") or ""),
            str(r.get("sku_id") or ""),
        )
        inv_map[key] = r

    updates: list[dict[str, Any]] = []
    details: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()

    for lk in complete:
        sh = str(lk.get("shop_id") or "").strip()
        pid = str(lk.get("product_id") or "").strip()
        sid = str(lk.get("sku_id") or "").strip()
        key = (sh, pid, sid)
        if key in seen:
            continue
        seen.add(key)
        cst = combo_link_status(str(lk.get("seller_sku") or ""), stock_map)
        if cst.get("combo_blocked"):
            skipped.append(
                {
                    "shop_id": sh,
                    "product_id": pid,
                    "sku_id": sid,
                    "seller_sku": lk.get("seller_sku"),
                    "reason": "组合成员缺货，跳过补货（仅约束组合链接）",
                }
            )
            continue
        inv_row = inv_map.get(key) or {}
        if inv_row.get("skipped"):
            skipped.append(
                {
                    "shop_id": sh,
                    "product_id": pid,
                    "sku_id": sid,
                    "seller_sku": lk.get("seller_sku"),
                    "reason": inv_row.get("error") or "缺 product_id/sku_id",
                }
            )
            continue
        if not inv_row.get("ok") or inv_row.get("inventory") is None:
            skipped.append(
                {
                    "shop_id": sh,
                    "product_id": pid,
                    "sku_id": sid,
                    "seller_sku": lk.get("seller_sku"),
                    "reason": inv_row.get("error") or "无法读取当前虚拟库存",
                }
            )
            continue
        cur = int(inv_row["inventory"])
        new_qty = cur + d
        updates.append(
            {
                "shop_id": sh,
                "product_id": pid,
                "sku_id": sid,
                "quantity": new_qty,
                "seller_sku": lk.get("seller_sku"),
                "local_sku": sku,
                "qty_before": cur,
            }
        )
        details.append(
            {
                "shop_id": sh,
                "product_id": pid,
                "sku_id": sid,
                "seller_sku": lk.get("seller_sku"),
                "from": cur,
                "to": new_qty,
                "delta": d,
            }
        )

    api_results = (
        _apply_inventory_updates(
            updates,
            dry_run=dry_run,
            log_meta={
                "local_sku": sku,
                "action_code": "replenish",
                "trigger": "replenish",
            },
        )
        if updates
        else []
    )

    if not dry_run and updates:
        cache_rows = []
        for ar in api_results:
            if not (ar.get("ok") or ar.get("skipped")):
                continue
            sh = str(ar.get("shop_id") or "")
            pid = str(ar.get("product_id") or "")
            for sid, qty in zip(ar.get("skus") or [], ar.get("quantities") or []):
                cache_rows.append(
                    {
                        "shop_id": sh,
                        "product_id": pid,
                        "sku_id": str(sid),
                        "inventory": int(qty),
                        "error": str(ar.get("error") or ""),
                    }
                )
        if cache_rows:
            save_inventory_cache(cache_rows)

    hard_failed = [
        r for r in api_results if r.get("ok") is False and not r.get("skipped")
    ]
    ok_n = sum(1 for r in api_results if r.get("ok") is True)
    skip_api = [r for r in api_results if r.get("skipped")]

    return {
        "ok": len(hard_failed) == 0,
        "local_sku": sku,
        "delta": d,
        "old_avail": old_avail,
        "new_avail": new_avail,
        "dry_run": dry_run,
        "link_update_count": len(updates),
        "success_count": ok_n,
        "rejected_cross_community_count": len(rejected),
        "skipped_fetch_count": len(skipped),
        "skipped_api_count": len(skip_api),
        "error": (
            "; ".join(str(f.get("error")) for f in hard_failed[:10])
            if hard_failed
            else None
        ),
        "details": details[:100],
        "skipped": skipped[:50],
        "api_results": api_results,
    }


def _replenish_one_shop_jobs(
    shop_id: str,
    jobs: list[dict[str, Any]],
    *,
    dry_run: bool,
    should_cancel=None,
) -> dict[str, Any]:
    """
    单店高效补货：
    1) 汇总本店全部链接，一次 GET（按商品去重）
    2) 算好全部绝对值更新，一次批量 SET（按商品打包）
    全程单店串行，不并行链接，避免单店限流。
    """
    from django.db import close_old_connections

    from .inventory_zero import _apply_inventory_updates
    from .sku_links import fetch_listing_inventories, save_inventory_cache

    close_old_connections()
    sh = str(shop_id or "").strip()
    cancelled = False

    def _stop() -> bool:
        try:
            return bool(should_cancel and should_cancel())
        except Exception:
            return False

    # (product_id, sku_id) -> meta；同链接多 SKU 任务取最大 delta
    link_meta: dict[tuple[str, str], dict[str, Any]] = {}
    all_links: list[dict[str, Any]] = []

    try:
        if _stop():
            return {"shop_id": sh, "partials": [], "cancelled": True}

        for job in jobs:
            if _stop():
                cancelled = True
                break
            sku = str(job.get("local_sku") or "").strip()
            delta = int(job.get("delta") or 0)
            if not sku or delta <= 0:
                continue
            for lk in list(job.get("links") or []):
                pid = str(lk.get("product_id") or "").strip()
                sid = str(lk.get("sku_id") or "").strip()
                if not pid or not sid:
                    continue
                key = (pid, sid)
                prev = link_meta.get(key)
                if prev is None or delta > int(prev.get("delta") or 0):
                    link_meta[key] = {
                        "local_sku": sku,
                        "delta": delta,
                        "old_avail": job.get("old_avail"),
                        "new_avail": job.get("new_avail"),
                        "seller_sku": lk.get("seller_sku"),
                        "product_id": pid,
                        "sku_id": sid,
                    }
                    all_links.append(
                        {
                            "shop_id": sh,
                            "product_id": pid,
                            "sku_id": sid,
                            "seller_sku": lk.get("seller_sku"),
                        }
                    )

        if cancelled or not link_meta:
            return {"shop_id": sh, "partials": [], "cancelled": cancelled}

        if _stop():
            return {"shop_id": sh, "partials": [], "cancelled": True}

        # 一次拉本店全部涉及商品的库存
        invs = fetch_listing_inventories(all_links, persist=True)
        if _stop():
            return {"shop_id": sh, "partials": [], "cancelled": True}

        inv_map = {
            (
                str(r.get("shop_id") or ""),
                str(r.get("product_id") or ""),
                str(r.get("sku_id") or ""),
            ): r
            for r in invs
        }

        updates: list[dict[str, Any]] = []
        # local_sku -> 聚合结果
        by_sku: dict[str, dict[str, Any]] = {}

        def _acc(sku: str, delta: int, old_a: Any, new_a: Any) -> dict[str, Any]:
            if sku not in by_sku:
                by_sku[sku] = {
                    "ok": True,
                    "local_sku": sku,
                    "shop_id": sh,
                    "delta": delta,
                    "old_avail": old_a,
                    "new_avail": new_a,
                    "link_update_count": 0,
                    "success_count": 0,
                    "skipped_fetch_count": 0,
                    "skipped_api_count": 0,
                    "error": None,
                    "details": [],
                    "skipped": [],
                    "api_results": [],
                }
            return by_sku[sku]

        for (pid, sid), meta in link_meta.items():
            sku = str(meta["local_sku"])
            delta = int(meta["delta"])
            acc = _acc(sku, delta, meta.get("old_avail"), meta.get("new_avail"))
            key = (sh, pid, sid)
            inv_row = inv_map.get(key) or {}
            if (
                inv_row.get("skipped")
                or not inv_row.get("ok")
                or inv_row.get("inventory") is None
            ):
                acc["skipped_fetch_count"] += 1
                acc["skipped"].append(
                    {
                        "shop_id": sh,
                        "product_id": pid,
                        "sku_id": sid,
                        "seller_sku": meta.get("seller_sku"),
                        "reason": inv_row.get("error") or "无法读取当前虚拟库存",
                    }
                )
                continue
            cur = int(inv_row["inventory"])
            new_qty = cur + delta
            updates.append(
                {
                    "shop_id": sh,
                    "product_id": pid,
                    "sku_id": sid,
                    "quantity": new_qty,
                    "_local_sku": sku,
                }
            )
            acc["details"].append(
                {
                    "shop_id": sh,
                    "product_id": pid,
                    "sku_id": sid,
                    "seller_sku": meta.get("seller_sku"),
                    "from": cur,
                    "to": new_qty,
                    "delta": delta,
                }
            )

        if _stop():
            return {
                "shop_id": sh,
                "partials": list(by_sku.values()),
                "cancelled": True,
            }

        # 一次批量写本店全部更新（底层按 product 打包）
        api_results = (
            _apply_inventory_updates(
                updates,
                dry_run=dry_run,
                log_meta={
                    "local_sku": sku,
                    "action_code": "replenish",
                    "trigger": "replenish",
                },
            )
            if updates
            else []
        )

        # 回填每 SKU 的成功数
        ok_keys: set[tuple[str, str, str]] = set()
        for ar in api_results:
            sh2 = str(ar.get("shop_id") or "")
            pid = str(ar.get("product_id") or "")
            if ar.get("ok"):
                for sid in ar.get("skus") or []:
                    ok_keys.add((sh2, pid, str(sid)))
            elif ar.get("skipped"):
                for u in updates:
                    if u["product_id"] == pid:
                        acc = by_sku.get(str(u.get("_local_sku") or ""))
                        if acc:
                            acc["skipped_api_count"] += 1
            else:
                err = str(ar.get("error") or "更新失败")
                for u in updates:
                    if u["product_id"] == pid:
                        acc = by_sku.get(str(u.get("_local_sku") or ""))
                        if acc:
                            acc["ok"] = False
                            prev = acc.get("error")
                            acc["error"] = f"{prev}; {err}" if prev else err

        for u in updates:
            sku = str(u.get("_local_sku") or "")
            acc = by_sku.get(sku)
            if not acc:
                continue
            acc["link_update_count"] += 1
            key = (str(u["shop_id"]), str(u["product_id"]), str(u["sku_id"]))
            if key in ok_keys or dry_run:
                acc["success_count"] += 1
            acc["api_results"] = api_results

        if not dry_run and clean_updates:
            cache_rows = []
            for ar in api_results:
                if not (ar.get("ok") or ar.get("skipped")):
                    continue
                for sid, qty in zip(ar.get("skus") or [], ar.get("quantities") or []):
                    cache_rows.append(
                        {
                            "shop_id": sh,
                            "product_id": str(ar.get("product_id") or ""),
                            "sku_id": str(sid),
                            "inventory": int(qty),
                            "error": str(ar.get("error") or ""),
                        }
                    )
            if cache_rows:
                save_inventory_cache(cache_rows)

        return {
            "shop_id": sh,
            "partials": list(by_sku.values()),
            "cancelled": False,
        }
    finally:
        close_old_connections()


def apply_langex_replenish(
    stock: dict[str, dict[str, Any]],
    *,
    dry_run: bool | None = None,
    verbose: bool = True,
    progress_callback=None,
    should_cancel=None,
    force: bool = False,
) -> dict[str, Any]:
    """
    检测 Δ>0 并推送到关联链接。

    force=True：门户手动「同时推送补货」（仍受 DRY_RUN）。
    force=False：拒绝推送（自动补货已废弃；轮询固定 skip_replenish）。

    并发：按店铺约 1/4；单店一次读+批量写。
    """
    from collections import defaultdict
    from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
    import threading

    from .rule_settings import ensure_runtime_config

    ensure_runtime_config()

    increases = detect_langex_increases(stock)
    if dry_run is None:
        dry_run = bool(cfg.DRY_RUN)

    def _emit(event: dict[str, Any]) -> None:
        if progress_callback:
            try:
                progress_callback(event)
            except Exception:
                pass

    summary: dict[str, Any] = {
        "increases_detected": len(increases),
        "auto_on": auto_on,
        "dry_run": dry_run,
        "force": bool(force),
        "sku_count": 0,
        "link_updates": 0,
        "success_skus": 0,
        "failed_skus": 0,
        "skipped": 0,
        "cancelled": False,
        "shop_workers": 0,
        "shop_count": 0,
        "items": [],
    }

    if not increases:
        if verbose:
            print("[oversell] 蓝舸补货检测：无 avail 增加")
        _emit({"done": 1, "total": 1, "message": "无库存增量，跳过补货"})
        return summary

    if verbose:
        preview = ", ".join(
            (
                f"{r['local_sku']}:{r['old_avail']}→{r['new_avail']}"
                f"(+{r['delta']}"
                f"|净{r.get('net_change', r['delta'])}"
                f"|销{r.get('sold_since', 0)})"
            )
            for r in increases[:15]
        )
        more = f" 等{len(increases)}个" if len(increases) > 15 else ""
        print(f"[oversell] 蓝舸补货检测：{len(increases)} 个 SKU 待补（{preview}{more}）")

    if not force:
        summary["skipped"] = 1
        if verbose:
            print(
                "[oversell] 跳过 TikTok 加库存（仅门户勾选「同时推送补货」时推送）"
            )
        _emit(
            {
                "done": 1,
                "total": 1,
                "message": "非手动补货，已跳过推送",
            }
        )
        return summary

    from .inventory_zero import partition_listings_by_ids
    from .sku_links import list_links_for_local_sku

    shop_jobs: dict[str, list[dict[str, Any]]] = defaultdict(list)
    incomplete_global: list[dict[str, Any]] = []
    for row in increases:
        sku = str(row["local_sku"])
        delta = int(row["delta"])
        links = list_links_for_local_sku(sku)
        complete, incomplete = partition_listings_by_ids(links)
        for lk in incomplete:
            incomplete_global.append(
                {
                    "local_sku": sku,
                    "shop_id": lk.get("shop_id"),
                    "seller_sku": lk.get("seller_sku"),
                    "reason": "缺 product_id/sku_id",
                }
            )
        by_shop: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for lk in complete:
            sid = str(lk.get("shop_id") or "").strip()
            if sid:
                by_shop[sid].append(lk)
        for sid, lks in by_shop.items():
            shop_jobs[sid].append(
                {
                    "local_sku": sku,
                    "delta": delta,
                    "old_avail": int(row["old_avail"]),
                    "new_avail": int(row["new_avail"]),
                    "links": lks,
                }
            )

    shops = sorted(shop_jobs.keys())
    plan = cfg.resolve_replenish_shop_workers(len(shops))
    workers = int(plan["workers"])
    summary["shop_workers"] = workers
    summary["shop_count"] = len(shops)

    if not shops:
        if verbose:
            print("[oversell] 补货：增量 SKU 均无可解析链接，跳过推送")
        _emit({"done": 1, "total": 1, "message": "无店铺可推送（链接缺 ID）"})
        return summary

    if verbose:
        print(
            f"[oversell] 手动补货按店并发：涉及 {len(shops)} 店，"
            f"并发={workers}（目标={plan['desired']} CPU顶={plan['cpu_cap']}）；"
            f"单店一次读库存+批量写"
        )

    _emit(
        {
            "done": 0,
            "total": len(shops),
            "message": f"补货按店并发启动 {workers}/{len(shops)}…",
        }
    )

    by_sku: dict[str, dict[str, Any]] = {}
    for row in increases:
        sku = str(row["local_sku"])
        by_sku[sku] = {
            "ok": True,
            "local_sku": sku,
            "delta": int(row["delta"]),
            "old_avail": int(row["old_avail"]),
            "new_avail": int(row["new_avail"]),
            "dry_run": dry_run,
            "link_update_count": 0,
            "success_count": 0,
            "skipped_fetch_count": 0,
            "skipped_api_count": 0,
            "error": None,
            "details": [],
            "skipped": [],
            "api_results": [],
            "shops_touched": 0,
        }
    for inc in incomplete_global:
        sku = str(inc.get("local_sku") or "")
        if sku in by_sku:
            by_sku[sku]["skipped"].append(inc)
            by_sku[sku]["skipped_fetch_count"] += 1

    cancelled = False
    done_shops = 0
    cancel_flag = threading.Event()

    def _local_should_cancel() -> bool:
        if cancel_flag.is_set():
            return True
        try:
            if should_cancel and should_cancel():
                cancel_flag.set()
                return True
        except Exception:
            pass
        return False

    pending = list(shops)
    in_flight: dict[Any, str] = {}
    submitted = 0

    def _merge_shop_out(sh: str, shop_out: dict[str, Any]) -> None:
        if shop_out.get("cancelled"):
            cancel_flag.set()
        for partial in shop_out.get("partials") or []:
            sku = str(partial.get("local_sku") or "")
            acc = by_sku.get(sku)
            if acc is None:
                continue
            acc["shops_touched"] += 1
            acc["link_update_count"] += int(partial.get("link_update_count") or 0)
            acc["success_count"] += int(partial.get("success_count") or 0)
            acc["skipped_fetch_count"] += int(partial.get("skipped_fetch_count") or 0)
            acc["skipped_api_count"] += int(partial.get("skipped_api_count") or 0)
            acc["details"].extend(list(partial.get("details") or []))
            acc["skipped"].extend(list(partial.get("skipped") or []))
            acc["api_results"].extend(list(partial.get("api_results") or []))
            if not partial.get("ok"):
                acc["ok"] = False
                err = str(partial.get("error") or f"{sh} 失败")
                prev = acc.get("error")
                acc["error"] = f"{prev}; {err}" if prev else err

    with ThreadPoolExecutor(max_workers=workers) as pool:

        def _submit_available() -> None:
            nonlocal submitted
            while len(in_flight) < workers and pending and not cancel_flag.is_set():
                if _local_should_cancel():
                    pending.clear()
                    break
                sh = pending.pop(0)
                fut = pool.submit(
                    _replenish_one_shop_jobs,
                    sh,
                    shop_jobs[sh],
                    dry_run=dry_run,
                    should_cancel=_local_should_cancel,
                )
                in_flight[fut] = sh
                submitted += 1

        _submit_available()
        while in_flight:
            done_set, _ = wait(list(in_flight.keys()), return_when=FIRST_COMPLETED)
            for fut in done_set:
                sh = in_flight.pop(fut)
                done_shops += 1
                try:
                    shop_out = fut.result()
                except Exception as exc:
                    if verbose:
                        print(f"[oversell] 补货店铺 {sh} 异常: {exc}")
                    shop_out = {
                        "shop_id": sh,
                        "partials": [],
                        "cancelled": False,
                        "error": str(exc),
                    }
                    for job in shop_jobs.get(sh, []):
                        sku = str(job.get("local_sku") or "")
                        if sku in by_sku:
                            by_sku[sku]["ok"] = False
                            err = f"{sh}: {exc}"
                            prev = by_sku[sku].get("error")
                            by_sku[sku]["error"] = f"{prev}; {err}" if prev else err
                _merge_shop_out(sh, shop_out)

                if cancel_flag.is_set() or _local_should_cancel():
                    cancelled = True
                    pending.clear()
                    _emit(
                        {
                            "done": done_shops,
                            "total": len(shops),
                            "message": (
                                f"取消中：已停投递，等待在飞店铺结束"
                                f"（完成 {done_shops}/{submitted}，剩余在飞 {len(in_flight)}）"
                            ),
                            "current_shop_id": sh,
                        }
                    )
                else:
                    _emit(
                        {
                            "done": done_shops,
                            "total": len(shops),
                            "message": f"补货店铺 {done_shops}/{len(shops)}：{sh}",
                            "current_shop_id": sh,
                        }
                    )
                    _submit_available()

            if not cancelled:
                _submit_available()

    if cancel_flag.is_set():
        cancelled = True

    items = list(by_sku.values())
    for it in items:
        it["details"] = (it.get("details") or [])[:100]
        it["skipped"] = (it.get("skipped") or [])[:50]

    ok_n = sum(1 for it in items if it.get("ok"))
    fail_n = len(items) - ok_n
    link_updates = sum(int(it.get("link_update_count") or 0) for it in items)

    # 实改且未取消：对推送成功的 SKU 抬升补货水位（演练 DRY_RUN 不抬，可重试）
    advanced = 0
    budget_bumped = 0
    if not dry_run and not cancelled:
        to_advance = [
            {
                "local_sku": it["local_sku"],
                "new_avail": it.get("new_avail"),
                "delta": it.get("delta"),
            }
            for it in items
            if it.get("ok") and int(it.get("success_count") or 0) > 0
        ]
        advanced = advance_replenish_watermarks(to_advance)
        try:
            from .budget_guard import bump_oversell_budget_for_replenish

            budget_bumped = bump_oversell_budget_for_replenish(to_advance)
        except Exception as exc:
            if verbose:
                print(f"[oversell] 补货抬预算失败: {exc}")
        stockout_cleared = 0
        try:
            from .stockout import clear_stockout_for_replenish_rows

            stockout_cleared = clear_stockout_for_replenish_rows(to_advance)
        except Exception as exc:
            if verbose:
                print(f"[oversell] 补货解除断货中失败: {exc}")
    else:
        stockout_cleared = 0

    summary.update(
        {
            "sku_count": len(items),
            "link_updates": link_updates,
            "success_skus": ok_n,
            "failed_skus": fail_n,
            "cancelled": cancelled,
            "watermarks_advanced": advanced,
            "budgets_bumped": budget_bumped,
            "stockout_cleared": stockout_cleared,
            "items": items,
        }
    )
    if verbose:
        mode = "演练" if dry_run else "实改"
        print(
            f"[oversell] 蓝舸补货完成（{mode}）："
            f"{ok_n}/{len(items)} SKU，{len(shops)} 店并发={workers}，"
            f"合计尝试更新 {link_updates} 条链接"
            + (f"；水位抬升 {advanced}" if advanced else "")
            + (f"；预算累加 {budget_bumped}" if budget_bumped else "")
            + (f"；解除断货 {stockout_cleared}" if stockout_cleared else "")
            + ("；已取消" if cancelled else "")
        )
    return summary
