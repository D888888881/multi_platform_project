"""毛利 CLI。

用法（在 script/tiktok 目录）:
  python -m profit.runner once --shop default
  python -m profit.runner once --shop default --start 2026-07-01 --end 2026-07-20
"""

from __future__ import annotations

import argparse
import sys
from datetime import date, timedelta
from pathlib import Path

_ORDER_DIR = Path(__file__).resolve().parent.parent
if str(_ORDER_DIR) not in sys.path:
    sys.path.insert(0, str(_ORDER_DIR))

from profit.sync import recompute_shop_profit


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="TikTok 毛利核算")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_once = sub.add_parser("once", help="重算并写入 ProfitOrder")
    p_once.add_argument("--shop", default="default")
    p_once.add_argument("--start", default="")
    p_once.add_argument("--end", default="")
    p_once.add_argument("--no-alliance", action="store_true")
    p_once.add_argument("--days", type=int, default=14, help="未指定日期时回看天数")

    args = parser.parse_args(argv)
    if args.cmd == "once":
        start = args.start
        end = args.end
        if not start or not end:
            end_d = date.today()
            start_d = end_d - timedelta(days=max(1, args.days))
            start = start_d.isoformat()
            end = end_d.isoformat()
        result = recompute_shop_profit(
            args.shop,
            start,
            end,
            fetch_alliance=not args.no_alliance,
            verbose=True,
        )
        print(f"[profit] done: {result}")


if __name__ == "__main__":
    main()
