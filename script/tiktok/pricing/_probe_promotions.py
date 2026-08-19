"""探测店铺进行中促销活动结构（只读）。"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[3]
_TT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_TT))
sys.path.insert(0, str(_ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "multi_platform_project.settings")

import django

django.setup()

from tiktok_open_api_client import TikTokOpenAPIClient, TikTokOpenAPIError


SHOP = "TK-27UTOGRU.MX"
PRODUCT_ID = "1732246438831033094"
SKU_ID = "1731173120983795462"


def main() -> None:
    client = TikTokOpenAPIClient.from_shop(SHOP)
    client.ensure_ready()
    # monkey: ensure PUT later; for now POST search
    try:
        resp = client._request(
            "POST",
            "/promotion/202309/activities/search",
            body={"status": "ONGOING", "page_size": 20},
        )
    except TikTokOpenAPIError as e:
        print("search ONGOING failed:", e)
        try:
            resp = client._request(
                "POST",
                "/promotion/202309/activities/search",
                body={"page_size": 20},
            )
        except TikTokOpenAPIError as e2:
            print("search all failed:", e2)
            return

    data = resp.get("data") or {}
    acts = data.get("activities") or data.get("activity_list") or []
    print("activities count", len(acts), "keys", list(data.keys())[:20])
    if acts:
        print("sample activity keys", list(acts[0].keys()))
        print(json.dumps(acts[0], ensure_ascii=False, indent=2)[:2000])

    # get detail for each and look for product
    for a in acts[:30]:
        aid = a.get("activity_id") or a.get("id")
        if not aid:
            continue
        try:
            detail = client._request(
                "GET",
                f"/promotion/202309/activities/{aid}",
            )
        except TikTokOpenAPIError as e:
            print("get", aid, "fail", e)
            continue
        d = detail.get("data") or {}
        products = d.get("products") or d.get("product_list") or []
        title = d.get("title") or a.get("title")
        atype = d.get("activity_type") or a.get("activity_type")
        hit = False
        for p in products:
            pid = str(p.get("product_id") or p.get("id") or "")
            if pid == PRODUCT_ID:
                hit = True
                print("HIT activity", aid, title, atype)
                print(json.dumps(p, ensure_ascii=False, indent=2)[:2500])
                break
            for s in p.get("skus") or []:
                if str(s.get("id") or s.get("sku_id") or "") == SKU_ID:
                    hit = True
                    print("HIT sku activity", aid, title, atype)
                    print(json.dumps(p, ensure_ascii=False, indent=2)[:2500])
                    break
            if hit:
                break
        if not hit and products:
            # print first product structure once
            pass

    # also get product detail for sale_price
    try:
        prod = client._request("GET", f"/product/202309/products/{PRODUCT_ID}")
        skus = (prod.get("data") or {}).get("skus") or []
        for s in skus:
            if str(s.get("id")) == SKU_ID:
                print("PRODUCT SKU price", json.dumps(s.get("price"), ensure_ascii=False, indent=2))
                print("list_price", s.get("list_price"))
                break
    except TikTokOpenAPIError as e:
        print("get product fail", e)


if __name__ == "__main__":
    main()
