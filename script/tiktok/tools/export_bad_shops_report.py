"""导出调零失败涉及的失效店铺报告。"""
from __future__ import annotations

import os
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ORDER_DIR = ROOT / "script" / "tiktok"
sys.path.insert(0, str(ORDER_DIR))
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "multi_platform_project.settings")

import django

django.setup()

from oversell_app.models import InventoryAdjustLog, Shop  # noqa: E402

BAD_SHOPS = ["TK-20JILe", "TK-41-KEKUOU-MALL"]
START = datetime(2026, 8, 26, 1, 40, 0, tzinfo=timezone.utc)
END = datetime(2026, 8, 26, 3, 20, 0, tzinfo=timezone.utc)


def main() -> None:
    fail_qs = InventoryAdjustLog.objects.filter(
        action_code="zero_one",
        computed_at__gte=START,
        computed_at__lte=END,
        dry_run=False,
        ok=False,
        skipped=False,
        shop_id__in=BAD_SHOPS,
    )

    by_shop_sku: dict[str, set[str]] = defaultdict(set)
    by_shop_err: dict[str, dict[str, int]] = defaultdict(
        lambda: {"token_invalid": 0, "inactive": 0}
    )
    for r in fail_qs.iterator(5000):
        err = str(r.error or "")
        if "seller status invalid" in err:
            by_shop_err[r.shop_id]["token_invalid"] += 1
        elif "inactive" in err.lower():
            by_shop_err[r.shop_id]["inactive"] += 1
        by_shop_sku[r.shop_id].add(r.local_sku)

    out_dir = ORDER_DIR / "file"
    summary = out_dir / "mistake_replenish_bad_shops.tsv"
    lines = [
        "shop_id\tshop_name\tenabled\terror_token_invalid_links\terror_inactive_links\taffected_skus\terror_detail",
    ]
    for sid in BAD_SHOPS:
        s = Shop.objects.filter(pk=sid).first()
        e = by_shop_err[sid]
        lines.append(
            "\t".join(
                [
                    sid,
                    (s.name if s else sid),
                    str(s.enabled if s else ""),
                    str(e["token_invalid"]),
                    str(e["inactive"]),
                    str(len(by_shop_sku[sid])),
                    "seller status invalid + seller account inactive",
                ]
            )
        )
    summary.write_text("\n".join(lines) + "\n", encoding="utf-8")

    for sid in BAD_SHOPS:
        safe = sid.replace("-", "_")
        sku_file = out_dir / f"mistake_replenish_bad_shop_{safe}_skus.txt"
        sku_file.write_text("\n".join(sorted(by_shop_sku[sid])) + "\n", encoding="utf-8")

    print(f"written: {summary}")


if __name__ == "__main__":
    main()
