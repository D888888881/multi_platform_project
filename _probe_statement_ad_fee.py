# -*- coding: utf-8 -*-
"""探测 statement_transactions 是否含店铺广告费 / GMV Max 字段。"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TIKTOK = ROOT / "script" / "tiktok"
sys.path.insert(0, str(TIKTOK))
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "multi_platform_project.settings")

import django

django.setup()

from django.db.models import Q

from oversell_app.models import OrderLine, ProfitOrder
from tiktok_open_api_client import TikTokOpenAPIClient, TikTokOpenAPIError


AD_HINTS = (
    "ad",
    "ads",
    "gmv",
    "marketing",
    "campaign",
    "sponsor",
    "promo",
    "fee",
    "commission",
    "affiliate",
)


def interesting_keys(obj: dict) -> list[str]:
    keys = []
    for k in obj.keys():
        lk = str(k).lower()
        if any(h in lk for h in AD_HINTS):
            keys.append(str(k))
    return keys


def _walk_keys(obj, prefix: str = "") -> set[str]:
    found: set[str] = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            path = f"{prefix}.{k}" if prefix else str(k)
            found.add(path)
            found |= _walk_keys(v, path)
    elif isinstance(obj, list):
        for i, item in enumerate(obj[:3]):
            found |= _walk_keys(item, f"{prefix}[]")
    return found


def pick_samples(n: int = 12) -> list[tuple[str, str]]:
    """优先选已有达人佣金的订单（说明已结算），再补近期订单。"""
    pairs: list[tuple[str, str]] = []
    seen: set[str] = set()

    settled = (
        ProfitOrder.objects.filter(
            Q(influencer_commission__gt=0) | Q(influencer_ad_commission__gt=0)
        )
        .exclude(order_id="")
        .order_by("-computed_at")
        .values("shop_id", "order_id", "influencer_commission", "influencer_ad_commission")[:40]
    )
    for row in settled:
        sid = str(row["shop_id"] or "").strip()
        oid = str(row["order_id"] or "").strip()
        if not sid or not oid or oid in seen:
            continue
        seen.add(oid)
        pairs.append((sid, oid))
        if len(pairs) >= n:
            return pairs

    for row in ProfitOrder.objects.exclude(order_id="").order_by("-computed_at").values(
        "shop_id", "order_id"
    )[:80]:
        sid = str(row["shop_id"] or "").strip()
        oid = str(row["order_id"] or "").strip()
        if not sid or not oid or oid in seen:
            continue
        seen.add(oid)
        pairs.append((sid, oid))
        if len(pairs) >= n:
            break

    if len(pairs) < n:
        for row in (
            OrderLine.objects.exclude(status__in=("CANCELLED", "已取消", "UNPAID"))
            .exclude(order_id="")
            .order_by("-create_date")
            .values("shop_id", "order_id")[:80]
        ):
            sid = str(row["shop_id"] or "").strip()
            oid = str(row["order_id"] or "").strip()
            if not sid or not oid or oid in seen:
                continue
            seen.add(oid)
            pairs.append((sid, oid))
            if len(pairs) >= n:
                break
    return pairs


def main() -> None:
    samples = pick_samples(12)
    print(f"样例订单数: {len(samples)}")
    all_keys: set[str] = set()
    hint_hits: dict[str, int] = {}
    raw_samples: list[dict] = []
    nonempty = 0

    by_shop: dict[str, list[str]] = {}
    for sid, oid in samples:
        by_shop.setdefault(sid, []).append(oid)

    for shop_id, order_ids in by_shop.items():
        print(f"\n=== shop={shop_id} orders={order_ids} ===")
        try:
            client = TikTokOpenAPIClient.from_shop(shop_id)
            client.ensure_ready()
        except Exception as exc:
            print(f"  client 失败: {exc}")
            continue

        for oid in order_ids:
            try:
                resp = client.get_order_statement_transactions(oid)
            except TikTokOpenAPIError as exc:
                print(f"  order={oid} API错误: {exc}")
                continue
            except Exception as exc:
                print(f"  order={oid} 异常: {exc}")
                continue

            data = resp.get("data") if isinstance(resp, dict) else None
            all_keys |= _walk_keys(resp)
            txs = []
            if isinstance(data, dict):
                txs = data.get("statement_transactions") or []
            tx_n = len(txs) if isinstance(txs, list) else -1
            print(f"  order={oid} code={resp.get('code')} txs={tx_n}")

            if not isinstance(txs, list) or not txs:
                raw_samples.append(
                    {
                        "shop_id": shop_id,
                        "order_id": oid,
                        "code": resp.get("code"),
                        "message": resp.get("message"),
                        "data": data,
                        "txs_empty": True,
                    }
                )
                continue

            nonempty += 1
            tx0 = txs[0] if isinstance(txs[0], dict) else {}
            keys = list(tx0.keys()) if isinstance(tx0, dict) else []
            hints = interesting_keys(tx0) if isinstance(tx0, dict) else []
            for h in hints:
                hint_hits[h] = hint_hits.get(h, 0) + 1

            numeric_nonzero: dict[str, float] = {}
            for tx in txs:
                if not isinstance(tx, dict):
                    continue
                for k, v in tx.items():
                    try:
                        fv = float(v)
                    except (TypeError, ValueError):
                        continue
                    if abs(fv) > 1e-9:
                        numeric_nonzero[k] = numeric_nonzero.get(k, 0.0) + fv

            print(f"    tx字段数={len(keys)} hint字段={hints}")
            preview = ", ".join(f"{k}={v:.4f}" for k, v in sorted(numeric_nonzero.items())[:30])
            print(f"    非零数值字段={{{preview}}}")

            raw_samples.append(
                {
                    "shop_id": shop_id,
                    "order_id": oid,
                    "code": resp.get("code"),
                    "tx_count": len(txs),
                    "tx0_keys": keys,
                    "hint_keys": hints,
                    "numeric_nonzero": numeric_nonzero,
                    "tx0_sample": tx0,
                    "all_txs": txs[:5],
                }
            )

    print("\n======== 汇总 ========")
    print(f"有流水的订单数: {nonempty}/{len(samples)}")
    print(f"见到的全部字段路径数: {len(all_keys)}")
    print("hint 命中字段:", sorted(hint_hits.items(), key=lambda x: -x[1]))
    ad_like = [
        k
        for k in sorted(all_keys)
        if any(
            x in k.lower()
            for x in ("ad", "ads", "gmv", "marketing", "campaign", "sponsor")
        )
    ]
    print("疑似广告字段:", ad_like or "(无)")
    fee_like = [
        k for k in sorted(all_keys) if "fee" in k.lower() or "commission" in k.lower()
    ]
    print("fee/commission 字段:", fee_like or "(无)")

    out_dir = ROOT / "script" / "tiktok" / "file"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / "_probe_statement_transactions.json"
    out.write_text(
        json.dumps(
            {
                "nonempty_orders": nonempty,
                "all_keys": sorted(all_keys),
                "hint_hits": hint_hits,
                "ad_like_keys": ad_like,
                "fee_like_keys": fee_like,
                "samples": raw_samples,
            },
            ensure_ascii=False,
            indent=2,
            default=str,
        ),
        encoding="utf-8",
    )
    print(f"\n完整样例已写入: {out}")


if __name__ == "__main__":
    main()
