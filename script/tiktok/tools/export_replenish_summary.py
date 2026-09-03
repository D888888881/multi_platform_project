"""导出指定库存同步任务的补货 SKU 汇总。"""
from __future__ import annotations

import argparse
import os
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "multi_platform_project.settings")

import django

django.setup()

from django.db.models import Sum  # noqa: E402

from oversell_app.models import (  # noqa: E402
    InventoryAdjustLog,
    StockDeductionLog,
    StockSnapshot,
    StockSyncJob,
)


def _sold_since(snap: StockSnapshot) -> int:
    wm_at = getattr(snap, "replenish_watermark_at", None)
    if wm_at is None:
        return 0
    sku = snap.local_sku
    deduct = (
        StockDeductionLog.objects.filter(
            local_sku=sku, created_at__gte=wm_at, action="deduct"
        ).aggregate(q=Sum("qty"))["q"]
        or 0
    )
    restore = (
        StockDeductionLog.objects.filter(
            local_sku=sku, created_at__gte=wm_at, action="restore"
        ).aggregate(q=Sum("qty"))["q"]
        or 0
    )
    return max(0, int(deduct) - int(restore))


def aggregate_job(job_id: int) -> tuple[list[dict], StockSyncJob]:
    job = StockSyncJob.objects.get(pk=job_id)
    start, end = job.started_at, job.finished_at

    by_sku: dict[str, dict] = defaultdict(
        lambda: {
            "local_sku": "",
            "links": 0,
            "ok": 0,
            "fail": 0,
            "skip": 0,
            "shops": set(),
        }
    )

    for r in InventoryAdjustLog.objects.filter(
        action_code="replenish",
        computed_at__gte=start,
        computed_at__lte=end,
        dry_run=False,
    ).iterator(chunk_size=2000):
        sku = (r.local_sku or "").strip()
        if not sku:
            continue
        acc = by_sku[sku]
        acc["local_sku"] = sku
        acc["links"] += 1
        if r.ok:
            acc["ok"] += 1
        elif r.skipped:
            acc["skip"] += 1
        else:
            acc["fail"] += 1
        if r.shop_id:
            acc["shops"].add(r.shop_id)

    snaps = {
        s.local_sku: s
        for s in StockSnapshot.objects.filter(local_sku__in=list(by_sku.keys()))
    }

    rows: list[dict] = []
    for sku, acc in by_sku.items():
        snap = snaps.get(sku)
        wm_at_in_job = bool(
            snap
            and snap.replenish_watermark_at
            and start <= snap.replenish_watermark_at <= end
        )
        lx = int(getattr(snap, "langex_avail", 0) or 0) if snap else None
        wm = (
            int(snap.replenish_watermark)
            if snap and snap.replenish_watermark is not None
            else None
        )
        delta_est = None
        if snap and wm is not None and not wm_at_in_job:
            delta_est = lx - wm + _sold_since(snap)
            if delta_est <= 0:
                delta_est = None
        rows.append(
            {
                "local_sku": sku,
                "delta_est": delta_est,
                "langex_avail": lx,
                "watermark": wm,
                "wm_advanced": wm_at_in_job,
                "links": acc["links"],
                "ok": acc["ok"],
                "fail": acc["fail"],
                "skip": acc["skip"],
                "shops": len(acc["shops"]),
            }
        )

    rows.sort(
        key=lambda x: (
            -(x["delta_est"] or 0),
            -x["ok"],
            x["local_sku"],
        )
    )
    return rows, job


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--job-id", type=int, default=31)
    parser.add_argument(
        "--out",
        type=str,
        default=str(
            Path(__file__).resolve().parent.parent
            / "file"
            / "replenish_20260825_afternoon.tsv"
        ),
    )
    args = parser.parse_args()

    rows, job = aggregate_job(args.job_id)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)

    lines = [
        "local_sku\tdelta_est\tlangex_avail\twatermark\twm_advanced\tlinks\tok\tfail\tskip\tshops",
    ]
    for r in rows:
        lines.append(
            "\t".join(
                [
                    r["local_sku"],
                    "" if r["delta_est"] is None else str(r["delta_est"]),
                    "" if r["langex_avail"] is None else str(r["langex_avail"]),
                    "" if r["watermark"] is None else str(r["watermark"]),
                    "Y" if r["wm_advanced"] else "N",
                    str(r["links"]),
                    str(r["ok"]),
                    str(r["fail"]),
                    str(r["skip"]),
                    str(r["shops"]),
                ]
            )
        )
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")

    result = job.result or {}
    with_delta = [r for r in rows if r["delta_est"]]
    advanced = [r for r in rows if r["wm_advanced"]]

    print(f"job#{job.id} {job.started_at} ~ {job.finished_at}")
    print(f"status={job.status} created_by={job.created_by or '-'}")
    print(
        f"replenish_skus={result.get('replenish_skus')} "
        f"replenish_increases={result.get('replenish_increases')}"
    )
    print(f"log_sku_count={len(rows)} with_delta_est={len(with_delta)} wm_advanced={len(advanced)}")
    print(f"total_ok_links={sum(r['ok'] for r in rows)}")
    print(f"written: {out}")


if __name__ == "__main__":
    main()
