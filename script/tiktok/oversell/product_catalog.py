"""TikTok Product API 全量/增量拉品 → 挂本地 SKU。

覆盖「从未出单」的链接；与订单链路互补。
性能：全量放低峰、分页 100、按店串行、批量写库；增量用 update_time 水位。
"""

from __future__ import annotations

import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

_ORDER_DIR = Path(__file__).resolve().parent.parent
_PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(_ORDER_DIR) not in sys.path:
    sys.path.insert(0, str(_ORDER_DIR))
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "multi_platform_project.settings")

# 全量默认拉全部状态；增量可只拉 ACTIVATE 以减量（仍建议全量补漏）
DEFAULT_STATUS = "ALL"
PAGE_SIZE = 100
# 详情补全并发：避免打爆限流
DETAIL_WORKERS = 4
BULK_BATCH = 200


def _setup_django() -> None:
    import django

    django.setup()


def _extract_skus(product: dict[str, Any]) -> list[dict[str, Any]]:
    skus = product.get("skus") or product.get("sku_list") or []
    if isinstance(skus, list):
        return [s for s in skus if isinstance(s, dict)]
    return []


def _product_id(product: dict[str, Any]) -> str:
    return str(product.get("id") or product.get("product_id") or "").strip()


def _sku_id(sku: dict[str, Any]) -> str:
    return str(sku.get("id") or sku.get("sku_id") or "").strip()


def _seller_sku(sku: dict[str, Any]) -> str:
    return str(
        sku.get("seller_sku")
        or sku.get("sellerSku")
        or sku.get("code")
        or ""
    ).strip()


def _product_title(product: dict[str, Any]) -> str:
    t = product.get("title") or product.get("product_name") or product.get("name") or ""
    if isinstance(t, dict):
        t = t.get("default") or t.get("en") or next(iter(t.values()), "")
    return str(t or "")[:512]


def _product_status(product: dict[str, Any]) -> str:
    return str(product.get("status") or product.get("product_status") or "")[:64]


def _api_update_time(product: dict[str, Any]) -> int | None:
    for key in ("update_time", "updated_at", "update_time_ms"):
        v = product.get(key)
        if v is None:
            continue
        try:
            n = int(v)
        except (TypeError, ValueError):
            continue
        # 毫秒 → 秒
        if n > 10_000_000_000:
            n //= 1000
        return n
    return None


def match_local_sku(
    seller_sku: str,
    *,
    shop_id: str,
    seller_map: dict[tuple[str, str], str],
    known_locals: set[str],
    alias_resolve,
) -> tuple[str, str, bool]:
    """
    返回 (local_sku, match_source, map_conflict)。
    默认 MapSellerSku → 命名 → 库存精确；若 Map 与命名跨共同体冲突，以命名为准。
    """
    from oversell_app.models import ShopListingSku

    from .link_guard import local_sku_same_community
    from .sku_naming import (
        has_seller_mark_prefix,
        naming_base_candidates,
        parse_seller_sku,
        strip_seller_mark_prefix,
    )

    seller = str(seller_sku or "").strip()
    shop = str(shop_id or "").strip()
    if not seller:
        return "", ShopListingSku.MATCH_UNMATCHED, False

    mapped = str(seller_map.get((shop, seller)) or "").strip()
    if mapped and has_seller_mark_prefix(mapped):
        mapped = strip_seller_mark_prefix(mapped)

    parsed = parse_seller_sku(seller)
    candidates: list[str] = []
    for part in parsed.parts or []:
        for c in naming_base_candidates(part):
            resolved = alias_resolve(c) if alias_resolve else c
            if resolved and resolved not in candidates:
                candidates.append(resolved)
            if c not in candidates:
                candidates.append(c)

    named_owner = ""
    for c in candidates:
        # 跳过仍带（A）/(G) 的脏候选，优先干净本地 SKU
        if has_seller_mark_prefix(c):
            continue
        if c in known_locals:
            named_owner = c
            break
    if not named_owner:
        for raw in (seller, parsed.body or seller):
            clean = strip_seller_mark_prefix(str(raw or "").strip())
            if clean and not has_seller_mark_prefix(clean) and clean in known_locals:
                named_owner = clean
                break
    if not named_owner and seller in known_locals and not has_seller_mark_prefix(seller):
        named_owner = seller
    if not named_owner:
        body = parsed.body or seller
        if body in known_locals and not has_seller_mark_prefix(body):
            named_owner = body

    if named_owner and mapped and named_owner != mapped:
        if not local_sku_same_community(named_owner, mapped):
            return named_owner, ShopListingSku.MATCH_NAMING, True

    if mapped and (not known_locals or mapped in known_locals):
        return mapped, ShopListingSku.MATCH_MAP, False
    if mapped:
        return mapped, ShopListingSku.MATCH_MAP, False

    if named_owner:
        return named_owner, ShopListingSku.MATCH_NAMING, False

    return "", ShopListingSku.MATCH_UNMATCHED, False


def _load_known_locals() -> set[str]:
    from oversell_app.models import SkuAliasMember, StockSnapshot

    from .sku_naming import has_seller_mark_prefix, strip_seller_mark_prefix

    known = set(StockSnapshot.objects.values_list("local_sku", flat=True))
    known.update(SkuAliasMember.objects.values_list("local_sku", flat=True))
    out: set[str] = set()
    for x in known:
        raw = str(x or "").strip()
        if not raw:
            continue
        clean = strip_seller_mark_prefix(raw)
        if clean and not has_seller_mark_prefix(clean):
            out.add(clean)
        elif not has_seller_mark_prefix(raw):
            out.add(raw)
    return out


def _load_seller_map(shop_ids: list[str] | None = None) -> dict[tuple[str, str], str]:
    from oversell_app.models import MapSellerSku

    qs = MapSellerSku.objects.all()
    if shop_ids:
        qs = qs.filter(shop_id__in=shop_ids)
    out: dict[tuple[str, str], str] = {}
    for sh, seller, loc in qs.values_list("shop_id", "seller_sku", "local_sku"):
        out[(str(sh), str(seller))] = str(loc)
    return out


def _ensure_product_skus(
    client,
    product: dict[str, Any],
    *,
    fetch_detail: bool,
) -> dict[str, Any]:
    """列表若无 skus，按需拉详情补全。"""
    if _extract_skus(product):
        return product
    if not fetch_detail:
        return product
    pid = _product_id(product)
    if not pid:
        return product
    try:
        detail = client.get_product(pid)
        data = detail.get("data") or detail
        if isinstance(data, dict) and (_product_id(data) or _extract_skus(data)):
            # 合并标题/状态
            merged = dict(product)
            merged.update({k: v for k, v in data.items() if v is not None})
            return merged
    except Exception as exc:
        print(f"[catalog] get_product 失败 {pid}: {exc}")
    return product


def sync_shop_catalog(
    shop_id: str,
    *,
    mode: str = "full",
    status: str = DEFAULT_STATUS,
    update_time_ge: int | None = None,
    fetch_detail_if_no_skus: bool = True,
    bump_map: bool = True,
    mark_missing_inactive: bool = True,
    known_locals: set[str] | None = None,
    seller_map: dict[tuple[str, str], str] | None = None,
    verbose: bool = True,
) -> dict[str, Any]:
    """单店拉品并 upsert ShopListingSku。"""
    _setup_django()
    from django.utils import timezone
    from oversell_app.models import ShopListingSku
    from tiktok_open_api_client import TikTokOpenAPIClient, TikTokOpenAPIError

    from .db import bump_seller_sku_map
    from .sku_links import _AliasIndex

    sid = str(shop_id or "").strip()
    if not sid:
        return {"ok": False, "shop_id": shop_id, "error": "empty_shop_id"}

    known = known_locals if known_locals is not None else _load_known_locals()
    smap = seller_map if seller_map is not None else _load_seller_map([sid])
    alias = _AliasIndex()

    started = timezone.now()
    started_ts = int(time.time())
    try:
        client = TikTokOpenAPIClient.from_shop(sid)
        client.ensure_ready()
    except Exception as exc:
        return {"ok": False, "shop_id": sid, "error": str(exc)}

    products: list[dict[str, Any]] = []
    try:
        for p in client.iter_products(
            status=status,
            page_size=PAGE_SIZE,
            update_time_ge=update_time_ge if mode == "incremental" else None,
        ):
            products.append(p)
    except TikTokOpenAPIError as exc:
        return {"ok": False, "shop_id": sid, "error": str(exc)}

    # 补全无 skus 的商品详情（有限并发）
    need_detail = [
        p for p in products if fetch_detail_if_no_skus and not _extract_skus(p)
    ]
    if need_detail:
        by_id = {_product_id(p): p for p in products if _product_id(p)}
        with ThreadPoolExecutor(max_workers=DETAIL_WORKERS) as pool:
            futs = {
                pool.submit(_ensure_product_skus, client, p, fetch_detail=True): _product_id(p)
                for p in need_detail
            }
            for fut in as_completed(futs):
                pid = futs[fut]
                try:
                    merged = fut.result()
                    if pid and isinstance(merged, dict):
                        by_id[pid] = merged
                except Exception as exc:
                    if verbose:
                        print(f"[catalog] detail fail {pid}: {exc}")
        products = list(by_id.values()) if by_id else products

    rows_out: list[dict[str, Any]] = []
    max_api_ts = update_time_ge or 0
    for product in products:
        pid = _product_id(product)
        if not pid:
            continue
        title = _product_title(product)
        pstatus = _product_status(product)
        api_ts = _api_update_time(product)
        if api_ts and api_ts > max_api_ts:
            max_api_ts = api_ts
        skus = _extract_skus(product)
        if not skus:
            # 无 SKU 时仍记一条占位（sku_id=product_id），便于排查
            skus = [{"id": pid, "seller_sku": ""}]
        for sku in skus:
            sk = _sku_id(sku) or pid
            seller = _seller_sku(sku)
            local, src, map_conflict = match_local_sku(
                seller,
                shop_id=sid,
                seller_map=smap,
                known_locals=known,
                alias_resolve=alias.resolve_named,
            )
            rows_out.append(
                {
                    "shop_id": sid,
                    "product_id": pid,
                    "sku_id": sk,
                    "seller_sku": seller,
                    "product_title": title,
                    "product_status": pstatus,
                    "local_sku": local,
                    "match_source": src,
                    "map_conflict": bool(map_conflict),
                    "api_update_time": api_ts,
                }
            )
            if bump_map and local and seller and src in (
                ShopListingSku.MATCH_NAMING,
                ShopListingSku.MATCH_STOCK,
            ):
                try:
                    bump_seller_sku_map(seller, local, shop_id=sid)
                    smap[(sid, seller)] = local
                except Exception:
                    pass

    # upsert：按店一次加载已有行
    existing: dict[tuple[str, str, str], Any] = {}
    existing_qs = ShopListingSku.objects.filter(shop_id=sid)
    for obj in existing_qs.only(
        "id",
        "shop_id",
        "product_id",
        "sku_id",
        "seller_sku",
        "local_sku",
        "match_source",
        "first_seen_at",
    ):
        existing[(obj.shop_id, obj.product_id, obj.sku_id)] = obj

    now = timezone.now()
    to_create: list[Any] = []
    to_update: list[Any] = []
    matched_n = 0
    unmatched_n = 0
    map_conflict_n = 0
    seen_keys: set[tuple[str, str, str]] = set()

    for r in rows_out:
        key = (r["shop_id"], r["product_id"], r["sku_id"])
        seen_keys.add(key)
        if r.get("map_conflict"):
            map_conflict_n += 1
        if r["local_sku"]:
            matched_n += 1
        else:
            unmatched_n += 1
        obj = existing.get(key)
        if obj is None:
            to_create.append(
                ShopListingSku(
                    shop_id=r["shop_id"],
                    product_id=r["product_id"],
                    sku_id=r["sku_id"],
                    seller_sku=r["seller_sku"],
                    product_title=r["product_title"],
                    product_status=r["product_status"],
                    local_sku=r["local_sku"],
                    match_source=r["match_source"],
                    is_active=True,
                    api_update_time=r["api_update_time"],
                    first_seen_at=now,
                    last_seen_at=now,
                    matched_at=now if r["local_sku"] else None,
                    synced_at=now,
                )
            )
            continue
        obj.seller_sku = r["seller_sku"] or obj.seller_sku
        obj.product_title = r["product_title"] or obj.product_title
        obj.product_status = r["product_status"] or obj.product_status
        obj.api_update_time = r["api_update_time"] or obj.api_update_time
        obj.is_active = True
        obj.last_seen_at = now
        obj.synced_at = now
        # 人工匹配不覆盖
        if obj.match_source != ShopListingSku.MATCH_MANUAL:
            if r["local_sku"]:
                if obj.local_sku != r["local_sku"] or obj.match_source != r["match_source"]:
                    obj.local_sku = r["local_sku"]
                    obj.match_source = r["match_source"]
                    obj.matched_at = now
            elif not obj.local_sku:
                obj.match_source = ShopListingSku.MATCH_UNMATCHED
        to_update.append(obj)

    if to_create:
        ShopListingSku.objects.bulk_create(to_create, batch_size=BULK_BATCH, ignore_conflicts=True)
    if to_update:
        ShopListingSku.objects.bulk_update(
            to_update,
            fields=[
                "seller_sku",
                "product_title",
                "product_status",
                "local_sku",
                "match_source",
                "is_active",
                "api_update_time",
                "last_seen_at",
                "matched_at",
                "synced_at",
            ],
            batch_size=BULK_BATCH,
        )

    deactivated = 0
    if mark_missing_inactive and mode == "full":
        # 本轮未见的仍标 active；其余本店 active 置 false
        qs = ShopListingSku.objects.filter(shop_id=sid, is_active=True).exclude(
            last_seen_at__gte=started
        )
        deactivated = qs.update(is_active=False, synced_at=now)

    if verbose:
        print(
            f"[catalog] shop={sid} mode={mode} products={len(products)} "
            f"skus={len(rows_out)} matched={matched_n} unmatched={unmatched_n} "
            f"map_conflict={map_conflict_n} "
            f"create={len(to_create)} update={len(to_update)} off={deactivated}"
        )

    return {
        "ok": True,
        "shop_id": sid,
        "mode": mode,
        "products": len(products),
        "skus": len(rows_out),
        "matched": matched_n,
        "unmatched": unmatched_n,
        "map_conflict": map_conflict_n,
        "created": len(to_create),
        "updated": len(to_update),
        "deactivated": deactivated,
        "max_api_ts": max_api_ts or started_ts,
        "duration_sec": round(time.time() - started_ts, 2),
    }


def sync_all_shops(
    *,
    mode: str = "full",
    shop_ids: list[str] | None = None,
    status: str = DEFAULT_STATUS,
    update_time_ge: int | None = None,
    verbose: bool = True,
) -> dict[str, Any]:
    """多店串行全量/增量（降低限流风险）。"""
    _setup_django()
    from django.utils import timezone
    from oversell_app.models import ProductCatalogSyncState, Shop

    qs = Shop.objects.filter(enabled=True, platform="tiktok")
    if shop_ids:
        qs = qs.filter(shop_id__in=[str(x) for x in shop_ids])
    shops = list(qs.values_list("shop_id", flat=True))

    state = ProductCatalogSyncState.get_solo()
    if mode == "incremental" and update_time_ge is None:
        update_time_ge = int(state.watermark_ts or 0) or None
        # 略回拨 1 小时，防边界漏品
        if update_time_ge:
            update_time_ge = max(0, int(update_time_ge) - 3600)

    known = _load_known_locals()
    smap = _load_seller_map(list(shops))

    results: list[dict[str, Any]] = []
    t0 = time.time()
    watermark = int(state.watermark_ts or 0)
    err: str | None = None

    for sid in shops:
        try:
            r = sync_shop_catalog(
                sid,
                mode=mode,
                status=status,
                update_time_ge=update_time_ge if mode == "incremental" else None,
                mark_missing_inactive=(mode == "full"),
                known_locals=known,
                seller_map=smap,
                verbose=verbose,
            )
            results.append(r)
            if r.get("ok") and int(r.get("max_api_ts") or 0) > watermark:
                watermark = int(r["max_api_ts"])
            if not r.get("ok"):
                err = str(r.get("error") or "shop_failed")
        except Exception as exc:
            results.append({"ok": False, "shop_id": sid, "error": str(exc)})
            err = str(exc)
            if verbose:
                print(f"[catalog] shop={sid} EXCEPTION {exc}")

    ok_n = sum(1 for r in results if r.get("ok"))
    stats = {
        "mode": mode,
        "shops": len(shops),
        "ok_shops": ok_n,
        "products": sum(int(r.get("products") or 0) for r in results),
        "skus": sum(int(r.get("skus") or 0) for r in results),
        "matched": sum(int(r.get("matched") or 0) for r in results),
        "unmatched": sum(int(r.get("unmatched") or 0) for r in results),
        "duration_sec": round(time.time() - t0, 2),
        "shop_results": results,
    }

    now = timezone.now()
    state.last_mode = mode
    state.last_ok = ok_n == len(shops) and not err
    state.last_stats = {
        k: v for k, v in stats.items() if k != "shop_results"
    }
    state.last_error = (err or "")[:512]
    if watermark:
        state.watermark_ts = watermark
    if mode == "full":
        state.last_full_at = now
    else:
        state.last_incremental_at = now
    state.updated_at = now
    state.save()

    if verbose:
        print(
            f"[catalog] ALL done mode={mode} shops={ok_n}/{len(shops)} "
            f"skus={stats['skus']} matched={stats['matched']} "
            f"{stats['duration_sec']}s"
        )
    return {"ok": state.last_ok, **stats}


def rematch_unmatched(*, shop_id: str | None = None, limit: int = 0) -> dict[str, Any]:
    """仅对未匹配行重跑本地规则（不调 API）。"""
    _setup_django()
    from django.utils import timezone
    from oversell_app.models import ShopListingSku

    from .db import bump_seller_sku_map
    from .sku_links import _AliasIndex

    qs = ShopListingSku.objects.filter(
        is_active=True,
        match_source=ShopListingSku.MATCH_UNMATCHED,
    )
    if shop_id:
        qs = qs.filter(shop_id=shop_id)
    if limit and limit > 0:
        qs = qs[: int(limit)]

    rows = list(qs)
    known = _load_known_locals()
    shops = list({r.shop_id for r in rows})
    smap = _load_seller_map(shops)
    alias = _AliasIndex()
    now = timezone.now()
    changed = 0
    for r in rows:
        local, src, _map_conflict = match_local_sku(
            r.seller_sku,
            shop_id=r.shop_id,
            seller_map=smap,
            known_locals=known,
            alias_resolve=alias.resolve_named,
        )
        if not local:
            continue
        r.local_sku = local
        r.match_source = src
        r.matched_at = now
        r.synced_at = now
        changed += 1
        if src in (ShopListingSku.MATCH_NAMING, ShopListingSku.MATCH_STOCK) and r.seller_sku:
            bump_seller_sku_map(r.seller_sku, local, shop_id=r.shop_id)
    if rows:
        ShopListingSku.objects.bulk_update(
            rows,
            fields=["local_sku", "match_source", "matched_at", "synced_at"],
            batch_size=BULK_BATCH,
        )
    return {"ok": True, "scanned": len(rows), "matched": changed}


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="TikTok Product 全量/增量拉品")
    parser.add_argument(
        "cmd",
        choices=["full", "incremental", "rematch", "once"],
        help="full=全量 once=同 full；incremental=按水位；rematch=仅重匹配",
    )
    parser.add_argument("--shop", action="append", default=[], help="限定 shop_id，可多次")
    parser.add_argument("--status", default=DEFAULT_STATUS)
    parser.add_argument("--since", type=int, default=0, help="incremental 的 update_time_ge")
    args = parser.parse_args(argv)

    if args.cmd == "rematch":
        r = rematch_unmatched(shop_id=args.shop[0] if args.shop else None)
        print(r)
        return 0 if r.get("ok") else 1

    mode = "incremental" if args.cmd == "incremental" else "full"
    r = sync_all_shops(
        mode=mode,
        shop_ids=args.shop or None,
        status=args.status,
        update_time_ge=args.since or None,
    )
    return 0 if r.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
