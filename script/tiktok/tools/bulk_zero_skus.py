"""批量将指定本地 SKU 关联 TikTok 链接虚拟库存调零。"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ORDER_DIR = ROOT / "script" / "tiktok"
if str(ORDER_DIR) not in sys.path:
    sys.path.insert(0, str(ORDER_DIR))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "multi_platform_project.settings")

import django

django.setup()

from oversell.rule_settings import ensure_runtime_config  # noqa: E402
from oversell.sku_links import zero_links_for_local_sku  # noqa: E402


def load_skus(path: Path) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        sku = line.strip()
        if not sku or sku.startswith("#"):
            continue
        key = sku.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(sku)
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="批量调零本地 SKU 关联链接虚拟库存")
    parser.add_argument(
        "--file",
        default=str(ORDER_DIR / "file" / "mistake_replenish_skus.txt"),
        help="SKU 列表文件，一行一个",
    )
    parser.add_argument("--dry-run", action="store_true", help="演练，不改线上")
    parser.add_argument(
        "--force",
        action="store_true",
        help="跳过共同体 avail>0 检查（误操作恢复用）",
    )
    parser.add_argument(
        "--out",
        default=str(ORDER_DIR / "file" / "mistake_replenish_zero_result.json"),
        help="结果 JSON 输出路径",
    )
    args = parser.parse_args()

    ensure_runtime_config()
    skus = load_skus(Path(args.file))
    if not skus:
        print("SKU 列表为空")
        sys.exit(1)

    dry_run = bool(args.dry_run)
    require_empty = not bool(args.force)
    print(f"SKU 数={len(skus)} dry_run={dry_run} require_empty_community={require_empty}")

    results: list[dict] = []
    ok_n = 0
    fail_n = 0
    skip_n = 0
    link_ok = 0

    t0 = time.time()
    for i, sku in enumerate(skus, 1):
        print(f"[{i}/{len(skus)}] {sku} …", flush=True)
        try:
            res = zero_links_for_local_sku(
                sku,
                dry_run=dry_run,
                require_empty_community=require_empty,
                skip_already_zero=True,
                log_meta={
                    "trigger": "manual",
                    "action_code": "zero_one",
                    "created_by": "bulk_zero_skus",
                },
            )
        except Exception as exc:
            res = {"ok": False, "local_sku": sku, "error": str(exc)}

        item = {
            "local_sku": sku,
            "ok": bool(res.get("ok")),
            "error": res.get("error"),
            "community_avail": res.get("community_avail"),
            "link_update_count": res.get("link_update_count"),
            "success_count": res.get("success_count"),
            "skipped_incomplete": int(res.get("incomplete_count") or 0),
            "skipped_already_zero": int(res.get("skipped_already_zero_count") or 0),
        }
        results.append(item)

        if item["ok"]:
            ok_n += 1
            link_ok += int(item["success_count"] or 0)
            if int(item["link_update_count"] or 0) == 0 and int(item["skipped_already_zero"] or 0) > 0:
                skip_n += 1
        else:
            fail_n += 1
            print(f"  FAIL: {item['error']}", flush=True)

    summary = {
        "sku_total": len(skus),
        "sku_ok": ok_n,
        "sku_fail": fail_n,
        "sku_already_zero": skip_n,
        "link_success": link_ok,
        "dry_run": dry_run,
        "require_empty_community": require_empty,
        "elapsed_sec": round(time.time() - t0, 1),
        "items": results,
    }

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print(
        f"完成: sku_ok={ok_n} sku_fail={fail_n} already_zero={skip_n} "
        f"link_success={link_ok} elapsed={summary['elapsed_sec']}s"
    )
    print(f"结果: {out_path}")


if __name__ == "__main__":
    main()
