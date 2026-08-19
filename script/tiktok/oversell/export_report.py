"""导出 sku_metrics 为 CSV，便于人工核对标签。"""

from __future__ import annotations

import csv
from pathlib import Path

from . import config as cfg
from .db import init_db, list_sku_metrics


def export_metrics_csv(path: Path | None = None) -> Path:
    init_db()
    out = path or (cfg.DATA_DIR / "sku_metrics.csv")
    cfg.DATA_DIR.mkdir(parents=True, exist_ok=True)
    rows = list_sku_metrics()
    # 与旧 CSV 列顺序对齐
    preferred = [
        "local_sku",
        "avail",
        "sold_3d",
        "sold_7d",
        "sold_14d",
        "v",
        "days_left",
        "sales_tag",
        "life_tag",
        "v_band",
        "days_band",
        "first_sale_date",
        "updated_at",
    ]
    tag_rank = {"畅销": 1, "正常": 2, "滞销": 3}

    def _sort_key(r: dict) -> tuple:
        return (tag_rank.get(r.get("sales_tag") or "", 4), -(float(r.get("v") or 0)))

    rows = sorted(rows, key=_sort_key)
    fieldnames = preferred if rows else preferred
    with out.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k) for k in fieldnames})
    return out
