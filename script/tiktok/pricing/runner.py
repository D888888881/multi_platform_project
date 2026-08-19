"""调价引擎 CLI。

用法（在 script/tiktok 目录下）:
  python -m pricing.runner once      # 评估并推送待确认消息
  python -m pricing.runner test-floor ABX006  # 测算保本价
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_ORDER_DIR = Path(__file__).resolve().parent.parent
if str(_ORDER_DIR) not in sys.path:
    sys.path.insert(0, str(_ORDER_DIR))

from .evaluate import evaluate_pricing
from .floor_price import calc_floor_price_mxn


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="TikTok 调价引擎（控速，人工确认后改价）")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("once", help="评估调价建议并写入消息中心（待确认）")

    p_floor = sub.add_parser("test-floor", help="测算 local_sku 保本价 MXN")
    p_floor.add_argument("local_sku", help="local_sku")

    args = parser.parse_args(argv)

    if args.cmd == "once":
        evaluate_pricing(verbose=True)
        return

    if args.cmd == "test-floor":
        floor = calc_floor_price_mxn(args.local_sku)
        if floor is None:
            print(f"[pricing] {args.local_sku} 无法计算保本价（缺采购/头程？）")
        else:
            print(f"[pricing] {args.local_sku} floor_price_mxn = MX${floor:.2f}")
        return


if __name__ == "__main__":
    main()
