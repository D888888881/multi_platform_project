"""探测芯宏 OMS 出库 list 是否已含 tracking / customerSku / realQty / 状态（免 detail）。"""
from __future__ import annotations

import json
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from typing import Any

_ORDER_DIR = Path(__file__).resolve().parent.parent
if str(_ORDER_DIR) not in sys.path:
    sys.path.insert(0, str(_ORDER_DIR))

import xinhong_outbound as xo  # noqa: E402

REQUIRED_TOP_KEYS = (
    "tracking_number",
    "trackingNumber",
)
STATUS_KEYS = (
    "outbound_order_status",
    "outboundOrderStatus",
    "status",
    "statusName",
    "status_name",
)


def _item_has_tracking(item: dict[str, Any]) -> bool:
    return bool(item.get("tracking_number") or item.get("trackingNumber"))


def _list_field_audit(item: dict[str, Any]) -> dict[str, bool]:
    embedded = xo._products_from_oms_list_item(item)
    has_embedded = bool(embedded)
    has_real_qty = bool(embedded and xo._lines_have_real_qty(embedded))
    return {
        "tracking": _item_has_tracking(item),
        "top_customer_sku": bool(xo._local_sku_from_oms_list_item(item)),
        "embedded_products": has_embedded,
        "embedded_real_qty": has_real_qty,
        "seller_sku": bool(xo._seller_sku_from_oms_item(item)),
        "outbound_code": bool(
            item.get("outbound_order_code") or item.get("outboundOrderCode")
        ),
        "status_field": any(item.get(k) not in (None, "") for k in STATUS_KEYS),
    }


def _resolve_no_detail(item: dict[str, Any]) -> list[tuple[str, int]] | None:
    """与 _resolve_outbound_products_from_oms_item 相同，但禁止打 detail。"""
    seller = xo._seller_sku_from_oms_item(item)
    mapped = xo._lookup_seller_mapped_local(seller) if seller else ""
    if seller and mapped:
        return [(mapped, xo._ship_qty_from_seller_sku(seller))]

    list_sku = xo._local_sku_from_oms_list_item(item)
    if list_sku:
        embedded = xo._products_from_oms_list_item(item)
        if embedded and xo._lines_have_real_qty(embedded):
            lines = xo._normalize_outbound_product_lines(embedded)
            if lines:
                return lines
        return [(list_sku, max(1, xo._coerce_product_qty(item)))]

    embedded = xo._products_from_oms_list_item(item)
    if embedded and xo._lines_have_real_qty(embedded):
        lines = xo._normalize_outbound_product_lines(embedded)
        if lines:
            return lines

    if embedded:
        lines = xo._normalize_outbound_product_lines(embedded)
        if lines:
            return lines

    sku = xo._sku_from_product_line(item)
    return [(sku, 1)] if sku else None


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="芯宏 OMS list 字段完备性探测")
    parser.add_argument("--days", type=int, default=7, help="回看天数")
    parser.add_argument("--max-pages", type=int, default=3, help="最多拉 list 页数（每页 300）")
    parser.add_argument("--sample-keys", type=int, default=1, help="打印首条 list 原始 key 样本数")
    args = parser.parse_args()

    end = date.today()
    start = end - timedelta(days=max(1, args.days))
    st = f"{start.isoformat()} 00:00:00"
    et = f"{end.isoformat()} 23:59:59"
    print(f"=== 芯宏 OMS list 探测 {st} ~ {et} ===")

    all_items: list[dict[str, Any]] = []
    current = 1
    page_size = 300
    while current <= max(1, args.max_pages):
        result = xo.fetch_outbound_list_page(current, page_size, st, et)
        data = result.get("data") or {}
        items = data.get("list") or []
        total = data.get("total") or data.get("count")
        print(f"page {current}: {len(items)} rows (total={total})")
        if not items:
            break
        all_items.extend(items)
        if len(items) < page_size:
            break
        current += 1

    if not all_items:
        print("列表为空，无法探测")
        return

    for i, item in enumerate(all_items[: max(0, args.sample_keys)]):
        keys = sorted(item.keys())
        print(f"\n--- list[{i}] 顶层字段 ({len(keys)}) ---")
        print(", ".join(keys[:80]) + (" …" if len(keys) > 80 else ""))
        emb = xo._products_from_oms_list_item(item)
        if emb:
            ek = sorted(emb[0].keys()) if isinstance(emb[0], dict) else []
            print(f"    products[0] 字段 ({len(ek)}): {', '.join(ek[:40])}")

    audit_counter: Counter[str] = Counter()
    no_track = 0
    list_only_ok = 0
    need_detail = 0
    detail_would_help = 0
    mismatch = 0

    for item in all_items:
        if not _item_has_tracking(item):
            no_track += 1
            continue
        audit = _list_field_audit(item)
        for k, v in audit.items():
            if v:
                audit_counter[k] += 1

        lines_list = _resolve_no_detail(item)
        code = item.get("outbound_order_code") or item.get("outboundOrderCode")
        embedded = xo._products_from_oms_list_item(item)
        would_detail = bool(
            code
            and not (embedded and xo._lines_have_real_qty(embedded))
            and not (xo._seller_sku_from_oms_item(item) and xo._lookup_seller_mapped_local(xo._seller_sku_from_oms_item(item)))
            and not xo._local_sku_from_oms_list_item(item)
        )

        if lines_list:
            list_only_ok += 1
        else:
            need_detail += 1

        if would_detail:
            detail_would_help += 1
            if code:
                try:
                    products = xo.fetch_outbound_product_detail(str(code))
                    lines_full = xo._normalize_outbound_product_lines(products)
                    if lines_list and lines_full and lines_list != lines_full:
                        mismatch += 1
                    elif not lines_list and lines_full:
                        pass
                except Exception as exc:
                    print(f"detail fail {code}: {exc}")

    n = len(all_items)
    tracked = n - no_track
    print(f"\n=== 汇总（list 共 {n} 条，有 tracking {tracked} 条）===")
    for key in (
        "tracking",
        "top_customer_sku",
        "embedded_products",
        "embedded_real_qty",
        "seller_sku",
        "outbound_code",
        "status_field",
    ):
        c = audit_counter.get(key, 0)
        print(f"  {key}: {c}/{tracked} ({100 * c / tracked:.1f}%)" if tracked else f"  {key}: 0")

    print(f"\n  仅凭 list 可解析 SKU+件数: {list_only_ok}/{tracked}")
    print(f"  list 无法解析、需 detail: {need_detail}/{tracked}")
    print(f"  按当前业务规则会打 detail: {detail_would_help}/{tracked}")
    if mismatch:
        print(f"  list 与 detail 结果不一致: {mismatch} 条（抽样校验）")

    # 与正式 fetch 统计对照
    print("\n=== 正式 fetch_xinhong_outbound_oms_index 对照 ===")
    rows = xo.fetch_xinhong_outbound_oms_index(st, et, verbose=True)
    print(f"有效索引条目: {len(rows)}")


if __name__ == "__main__":
    main()
