"""用 TikTok 商品链接图片刷新产品图（限价管理 / 产品信息共用 PurchaseHeadwayCost.image_file）。

分两步，先出对比、人工确认，再应用：
  1) build  : 选链接 -> 订单行图(免费) + get_product SKU 图 -> 下载缩略图到暂存目录 -> 候选 jsonl
  2) compare: 生成新旧对比 HTML（人工抽查）
  3) apply  : 确认后写入（旧图备份，可回退）

运行：python script/tiktok/oversell/sku_image_sync.py build|compare
"""
from __future__ import annotations

import hashlib
import html
import json
import os
import re
import sys
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
DATA_DIR = Path(__file__).resolve().parent / "data"
CAND_PATH = DATA_DIR / "sku_image_candidates.jsonl"
COMPARE_HTML = DATA_DIR / "sku_image_compare.html"
STAGING_SUBDIR = "sku_image_staging"

_URI_RE = re.compile(r"(tos-[A-Za-z0-9_-]+/[0-9a-zA-Z]+)")
_lock = threading.Lock()


def _setup() -> None:
    sys.path.insert(0, str(ROOT / "script" / "tiktok"))
    sys.path.insert(0, str(ROOT))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "multi_platform_project.settings")
    import django

    django.setup()


def image_uri(url_or_uri: str) -> str:
    """图片唯一标识（去掉 ~tplv 变换和签名参数）。"""
    m = _URI_RE.search(url_or_uri or "")
    return m.group(1) if m else ""


def _pick_sku_image(product: dict[str, Any], sku_id: str) -> tuple[dict[str, Any] | None, str]:
    """返回 (图片对象, 来源 sku_img / main_image)。"""
    for s in product.get("skus") or []:
        if str(s.get("id") or "") != str(sku_id):
            continue
        for attr in s.get("sales_attributes") or []:
            img = attr.get("sku_img")
            if isinstance(img, dict) and (img.get("uri") or img.get("urls")):
                return img, "sku_img"
        break
    mains = product.get("main_images") or []
    if mains and isinstance(mains[0], dict):
        return mains[0], "main_image"
    return None, ""


def _url_of(img: dict[str, Any], *, thumb: bool) -> str:
    keys = ("thumb_urls", "urls") if thumb else ("urls", "thumb_urls")
    for k in keys:
        arr = img.get(k) or []
        if arr:
            return str(arr[0])
    return ""


def _download(url: str, dest: Path) -> bool:
    import requests

    if dest.exists() and dest.stat().st_size > 0:
        return True
    try:
        r = requests.get(url, timeout=20)
        if r.status_code != 200 or not r.content:
            return False
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(r.content)
        return True
    except Exception:
        return False


def _choose_listings(skus: list[str]) -> dict[str, list[dict[str, str]]]:
    """每个本地 SKU 选最多 3 条候选链接：有出单的优先，其次映射表命中、最近同步。"""
    from django.db.models import Count
    from oversell_app.models import OrderLine, ShopListingSku

    sku_set = set(skus)
    sold: dict[tuple[str, str, str], int] = {}
    for r in (
        OrderLine.objects.filter(local_sku__in=sku_set)
        .exclude(product_id="")
        .exclude(sku_id="")
        .values("shop_id", "product_id", "sku_id")
        .annotate(n=Count("line_key"))
    ):
        sold[(r["shop_id"], r["product_id"], r["sku_id"])] = r["n"]

    prio = {"manual": 0, "map": 1, "naming": 2, "stock": 3, "unmatched": 9}
    cands: dict[str, list[tuple]] = defaultdict(list)
    qs = ShopListingSku.objects.filter(
        local_sku__in=sku_set, is_active=True, product_status="ACTIVATE"
    ).values("shop_id", "product_id", "sku_id", "seller_sku", "local_sku", "match_source", "last_seen_at")
    for r in qs.iterator(chunk_size=5000):
        key = (r["shop_id"], r["product_id"], r["sku_id"])
        cands[r["local_sku"]].append(
            (
                -sold.get(key, 0),
                prio.get(r["match_source"], 9),
                -(r["last_seen_at"].timestamp() if r["last_seen_at"] else 0),
                r,
            )
        )
    out: dict[str, list[dict[str, str]]] = {}
    for sku, rows in cands.items():
        rows.sort(key=lambda x: x[:3])
        seen_prod = set()
        picked = []
        for _, _, _, r in rows:
            pk = (r["shop_id"], r["product_id"])
            if pk in seen_prod:
                continue
            seen_prod.add(pk)
            picked.append({k: str(r[k]) for k in ("shop_id", "product_id", "sku_id", "seller_sku")})
            if len(picked) >= 3:
                break
        out[sku] = picked
    return out


def _order_images(skus: list[str]) -> dict[str, dict[str, str]]:
    """订单行自带 sku_image：每个本地 SKU 取最近一条（免费）。"""
    from oversell_app.models import OrderLine

    best: dict[str, tuple[str, str, str]] = {}
    qs = (
        OrderLine.objects.filter(local_sku__in=set(skus))
        .exclude(image_url="")
        .order_by("create_date")
        .values_list("local_sku", "create_date", "image_url", "shop_id")
    )
    for sku, cd, url, shop in qs.iterator(chunk_size=5000):
        best[sku] = (cd, url, shop)  # 升序覆盖 => 最后留下最新
    return {
        sku: {"order_url": url, "order_uri": image_uri(url), "order_date": cd, "order_shop": shop}
        for sku, (cd, url, shop) in best.items()
    }


def build(workers: int = 8, limit: int | None = None) -> None:
    _setup()
    from django.conf import settings
    from oversell_app.models import PurchaseHeadwayCost
    from tiktok_open_api_client import TikTokOpenAPIClient

    skus = list(PurchaseHeadwayCost.objects.values_list("local_sku", flat=True))
    if limit:
        skus = skus[:limit]
    print(f"[build] 产品信息 SKU {len(skus)}")

    listings = _choose_listings(skus)
    orders = _order_images(skus)
    print(f"[build] 有候选链接 {len(listings)}；订单行有图 {len(orders)}")

    done: set[str] = set()
    if CAND_PATH.exists():
        for line in CAND_PATH.read_text(encoding="utf-8").splitlines():
            try:
                done.add(json.loads(line)["local_sku"])
            except Exception:
                pass
    print(f"[build] 已完成 {len(done)}（断点续跑）")

    media = Path(settings.MEDIA_ROOT)
    stage_dir = media / STAGING_SUBDIR
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    by_shop: dict[str, list[str]] = defaultdict(list)
    no_listing: list[str] = []
    for sku in skus:
        if sku in done:
            continue
        lst = listings.get(sku)
        if not lst:
            no_listing.append(sku)
            continue
        by_shop[lst[0]["shop_id"]].append(sku)

    def write(rec: dict[str, Any]) -> None:
        with _lock:
            with CAND_PATH.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    for sku in no_listing:  # 无在售链接：只用订单图
        o = orders.get(sku) or {}
        write({"local_sku": sku, "status": "no_listing" if not o else "order_only", **o})

    def work_shop(shop_id: str) -> None:
        try:
            client = TikTokOpenAPIClient.from_shop(shop_id)
            client.ensure_ready()
        except Exception as exc:
            for sku in by_shop[shop_id]:
                o = orders.get(sku) or {}
                write({"local_sku": sku, "status": "shop_error", "error": str(exc)[:200], **o})
            return
        cache: dict[str, dict[str, Any] | None] = {}
        for sku in by_shop[shop_id]:
            o = orders.get(sku) or {}
            rec: dict[str, Any] = {"local_sku": sku, "status": "no_image", **o}
            for lk in listings[sku]:
                if lk["shop_id"] != shop_id:
                    continue  # 备选链接在别的店，首轮只用主选店
                pid = lk["product_id"]
                if pid not in cache:
                    try:
                        d = client.get_product(pid)
                        cache[pid] = d.get("data") or d
                    except Exception as exc:
                        cache[pid] = None
                        rec["error"] = str(exc)[:200]
                prod = cache[pid]
                if not prod:
                    continue
                img, src = _pick_sku_image(prod, lk["sku_id"])
                if not img:
                    continue
                uri = img.get("uri") or image_uri(_url_of(img, thumb=False))
                thumb_url = _url_of(img, thumb=True)
                full_url = _url_of(img, thumb=False)
                safe = hashlib.md5(sku.encode()).hexdigest()[:12]
                rel = f"{STAGING_SUBDIR}/{safe}.jpg"
                ok_dl = _download(thumb_url or full_url, media / rel) if (thumb_url or full_url) else False
                rec.update(
                    {
                        "status": "ok" if ok_dl else "download_failed",
                        "tk_shop": lk["shop_id"],
                        "tk_product_id": pid,
                        "tk_sku_id": lk["sku_id"],
                        "tk_seller_sku": lk["seller_sku"],
                        "tk_title": str(prod.get("title") or "")[:200],
                        "tk_image_kind": src,
                        "tk_uri": uri,
                        "tk_full_url": full_url,
                        "tk_thumb_url": thumb_url,
                        "staging_file": rel if ok_dl else "",
                    }
                )
                rec.pop("error", None)
                break
            write(rec)
            time.sleep(0.15)

    t0 = time.time()
    shops = list(by_shop.keys())
    print(f"[build] 待处理店铺 {len(shops)}，SKU {sum(len(v) for v in by_shop.values())}")
    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(work_shop, shops))
    print(f"[build] 完成 {time.time() - t0:.0f}s -> {CAND_PATH}")


def load_candidates() -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    if CAND_PATH.exists():
        for line in CAND_PATH.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
                out[r["local_sku"]] = r
            except Exception:
                pass
    return out


def _dhash(path: Path, size: int = 12) -> int | None:
    try:
        from PIL import Image

        with Image.open(path) as im:
            g = im.convert("L").resize((size + 1, size))
            px = list(g.getdata())
        bits = 0
        for y in range(size):
            for x in range(size):
                bits = (bits << 1) | (1 if px[y * (size + 1) + x] > px[y * (size + 1) + x + 1] else 0)
        return bits
    except Exception:
        return None


def _dist(a: int | None, b: int | None) -> int:
    if a is None or b is None:
        return 999
    return bin(a ^ b).count("1")


SAME_DIST = 18  # 12x12=144 位，<=18 视为同一张图（容忍压缩/缩放）


def compare() -> None:
    """生成新旧对比 HTML；并输出统计。"""
    _setup()
    from django.conf import settings
    from oversell_app.models import PurchaseHeadwayCost

    media = Path(settings.MEDIA_ROOT)
    cands = load_candidates()
    costs = {c.local_sku: c for c in PurchaseHeadwayCost.objects.all()}

    # 订单行图下载（仅用于核对，存暂存目录）
    order_dir = media / STAGING_SUBDIR / "order"

    def _dl_order(sku: str) -> None:
        r = cands.get(sku) or {}
        if r.get("order_url") and r.get("status") == "ok":
            safe = hashlib.md5(sku.encode()).hexdigest()[:12]
            _download(r["order_url"], order_dir / f"{safe}.jpg")

    with ThreadPoolExecutor(max_workers=12) as ex:
        list(ex.map(_dl_order, list(costs.keys())))

    stats: dict[str, int] = defaultdict(int)
    rows: list[tuple[str, str, str]] = []  # (分类, sku, html)
    verdicts: dict[str, str] = {}
    for sku, c in costs.items():
        r = cands.get(sku) or {}
        old_ok = bool(c.image_file) and (media / c.image_file).exists()
        has_new = r.get("status") == "ok"
        kind = r.get("tk_image_kind") or ""
        safe = hashlib.md5(sku.encode()).hexdigest()[:12]
        order_path = order_dir / f"{safe}.jpg"
        h_new = _dhash(media / r["staging_file"]) if has_new else None
        h_old = _dhash(media / c.image_file) if old_ok else None
        h_ord = _dhash(order_path) if order_path.exists() else None
        d_old = _dist(h_new, h_old)
        d_ord_new = _dist(h_ord, h_new)
        d_ord_old = _dist(h_ord, h_old)
        if not has_new:
            cat = "无新图"
        elif not old_ok:
            cat = "补图(原无图)"
        elif d_old <= SAME_DIST:
            cat = "一致(无需更新)"
        elif h_ord is not None and d_ord_new <= SAME_DIST:
            cat = "A 链接图=订单图(建议替换)"
        elif h_ord is not None and d_ord_old <= SAME_DIST:
            cat = "C 订单图=旧图(链接图疑似不同款,待核)"
        elif h_ord is not None:
            cat = "D 三者都不同(需人工)"
        else:
            cat = "B 仅链接图,无订单图佐证"
        if kind == "main_image" and cat.startswith(("A", "B", "C", "D")):
            cat += " [主图兜底]"
        verdicts[sku] = cat
        stats[cat] += 1
        if not has_new or cat.startswith("一致"):
            continue
        old_src = f"file:///{(media / c.image_file).as_posix()}" if old_ok else ""
        new_src = f"file:///{(media / r['staging_file']).as_posix()}"
        order_html = (
            f'<img loading="lazy" src="file:///{order_path.as_posix()}" width="120">'
            if order_path.exists()
            else "-"
        )
        rows.append(
            (
                cat,
                sku,
                f"<tr data-cat='{cat}'><td>{html.escape(sku)}<br><small>{html.escape(c.product_name or '')[:30]}</small></td>"
                f"<td>{'<img loading=lazy src=' + chr(34) + old_src + chr(34) + ' width=120>' if old_src else '无'}</td>"
                f"<td><img loading='lazy' src='{new_src}' width='120'></td>"
                f"<td>{order_html}</td>"
                f"<td><small>{cat}<br>{html.escape(r.get('tk_image_kind') or '')}<br>"
                f"店铺 {html.escape(r.get('tk_shop') or '')}<br>链接 {html.escape(r.get('tk_product_id') or '')}<br>"
                f"{html.escape(r.get('tk_title') or '')[:40]}</small></td></tr>",
            )
        )
    rows.sort(key=lambda x: (x[0], x[1]))
    (DATA_DIR / "sku_image_verdicts.json").write_text(
        json.dumps(verdicts, ensure_ascii=False), encoding="utf-8"
    )
    head = "".join(f"<li>{k}: {v}</li>" for k, v in sorted(stats.items(), key=lambda x: -x[1]))
    doc = (
        "<html><meta charset='utf-8'><body style='font-family:sans-serif'>"
        f"<h3>产品图新旧对比（共 {len(costs)}，可替换 {len(rows)}）</h3><ul>{head}</ul>"
        "<table border='1' cellpadding='4' style='border-collapse:collapse'>"
        "<tr><th>SKU</th><th>现有图</th><th>链接新图</th><th>订单行图</th><th>说明</th></tr>"
        + "".join(r[2] for r in rows)
        + "</table></body></html>"
    )
    COMPARE_HTML.write_text(doc, encoding="utf-8")
    print(dict(stats))
    print(f"[compare] -> {COMPARE_HTML}")


def _download_hires(c: dict[str, Any], dest: Path) -> bool:
    """优先 600px，其次 thumb，其次原图；都失败则复制暂存缩略图。"""
    thumb = c.get("tk_thumb_url") or ""
    full = c.get("tk_full_url") or ""
    tries = []
    if "300:300" in thumb:
        tries.append(thumb.replace("300:300", "600:600"))
    if thumb:
        tries.append(thumb)
    if full:
        tries.append(full)
    for u in tries:
        if _download(u, dest):
            return True
    return False


def apply(include_prefixes: tuple[str, ...] = ("A", "B", "D", "补图")) -> dict[str, int]:
    """把确认过的新图写入 PurchaseHeadwayCost；旧图备份在 image_prev_file。

    默认不含「主图兜底」与 C 类（订单图=旧图、链接图疑似不同款）。
    """
    _setup()
    import shutil

    from django.conf import settings
    from django.utils import timezone
    from oversell_app.models import PurchaseHeadwayCost
    from profit.cost_catalog import invalidate_cost_cache

    media = Path(settings.MEDIA_ROOT)
    cands = load_candidates()
    verdicts = json.loads((DATA_DIR / "sku_image_verdicts.json").read_text(encoding="utf-8"))
    now = timezone.now()
    stat = {"applied": 0, "skipped": 0, "failed": 0}

    wanted = []
    for sku, cat in verdicts.items():
        if "主图兜底" in cat or cat.startswith(("C", "一致", "无新图")):
            stat["skipped"] += 1
            continue
        if not cat.startswith(include_prefixes):
            stat["skipped"] += 1
            continue
        wanted.append(sku)

    def fetch(sku: str) -> tuple[str, str]:
        c = cands[sku]
        safe = hashlib.md5(sku.encode()).hexdigest()[:12]
        rel = f"sku_info_images/tk_{safe}.jpg"
        dest = media / rel
        if _download_hires(c, dest):
            return sku, rel
        stage = media / c.get("staging_file", "")
        if c.get("staging_file") and stage.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(stage, dest)
            return sku, rel
        return sku, ""

    with ThreadPoolExecutor(max_workers=12) as ex:
        results = list(ex.map(fetch, wanted))

    costs = {c.local_sku: c for c in PurchaseHeadwayCost.objects.filter(local_sku__in=wanted)}
    to_update = []
    for sku, rel in results:
        obj = costs.get(sku)
        if not obj or not rel:
            stat["failed"] += 1
            continue
        c = cands[sku]
        if obj.image_source != "tiktok" and obj.image_file:
            obj.image_prev_file = obj.image_file
        obj.image_file = rel
        obj.image_source = "tiktok"
        obj.image_tk_uri = (c.get("tk_uri") or "")[:160]
        obj.image_updated_at = now
        to_update.append(obj)
        stat["applied"] += 1
    if to_update:
        PurchaseHeadwayCost.objects.bulk_update(
            to_update,
            ["image_file", "image_source", "image_prev_file", "image_tk_uri", "image_updated_at"],
            batch_size=500,
        )
    invalidate_cost_cache()
    print(stat)
    return stat


def rollback() -> int:
    """把 TikTok 链接图回退为 image_prev_file。"""
    _setup()
    from oversell_app.models import PurchaseHeadwayCost
    from profit.cost_catalog import invalidate_cost_cache

    n = 0
    for obj in PurchaseHeadwayCost.objects.filter(image_source="tiktok").exclude(image_prev_file=""):
        obj.image_file = obj.image_prev_file
        obj.image_source = "excel"
        obj.image_tk_uri = ""
        obj.save(update_fields=["image_file", "image_source", "image_tk_uri"])
        n += 1
    invalidate_cost_cache()
    print(f"回退 {n} 条")
    return n


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "build"
    if cmd == "apply":
        apply()
        sys.exit(0)
    if cmd == "rollback":
        rollback()
        sys.exit(0)
    if cmd == "build":
        lim = int(sys.argv[2]) if len(sys.argv) > 2 else None
        build(limit=lim)
    elif cmd == "compare":
        compare()
    else:
        print("usage: build [limit] | compare")
