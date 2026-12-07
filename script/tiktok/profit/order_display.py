"""毛利明细展示：组合 Local SKU 拆行、单价列、仓库货盘名称。"""

from __future__ import annotations

import copy
from typing import Any

# 拆行后第 2+ 行清零（整单收入/费用/毛利不重复展示）
_SPLIT_FOLLOW_ZERO_KEYS = frozenset(
    {
        "origin_sale_price_mxn",
        "seller_discount_mxn",
        "net_sales_mxn",
        "sales",
        "refund",
        "platform_commission",
        "influencer_commission",
        "influencer_ad_commission",
        "last_mile_fee",
        "last_mile_extra_fee",
        "iva_tax",
        "isr_tax",
        "platform_net_receipt",
        "ad_fee",
        "warehouse_op_fee",
        "warehouse_storage_fee",
        "purchase_cost_total",
        "headway_cost_total",
        "gross_profit",
    }
)

_LINGXING_SLOT_LABELS = {
    "mz2": "美妆2号货盘",
    "sun": "孙总",
    "liulin": "刘林",
    "liulin2": "刘林二号仓",
}

_WAREHOUSE_RAW_TO_DISPLAY = {
    "蓝舸仓": "蓝舸",
    "蓝舸": "蓝舸",
    "美妆3号仓": "美妆3号货盘",
    "美妆2号仓": "美妆2号货盘",
    "孙总": "孙总",
    "刘林": "刘林",
    "刘林二号仓": "刘林二号仓",
    "刘林2号仓": "刘林二号仓",
}


def split_local_sku_parts(local_sku: str) -> list[str]:
    """多个本地 SKU（+ 连接）拆成部件列表；单 SKU 返回单元素。"""
    raw = str(local_sku or "").strip()
    if not raw:
        return []
    if "+" not in raw:
        return [raw]
    parts = [p.strip() for p in raw.split("+") if p.strip()]
    if len(parts) <= 1:
        return [raw]
    try:
        from oversell.sku_alias import coerce_known_local_sku

        out: list[str] = []
        for p in parts:
            c = coerce_known_local_sku(p) or p
            if c:
                out.append(c)
        if len(out) > 1:
            return out
    except Exception:
        pass
    return parts if len(parts) > 1 else [raw]


def _parse_cost_parts_qty_map(cost_parts: str) -> dict[str, int]:
    """解析 calc 写入的 cost_parts，如 AFS-MX112-3×1+AFS-MX112-2×1。"""
    out: dict[str, int] = {}
    raw = str(cost_parts or "").strip()
    if not raw:
        return out
    for seg in raw.split("+"):
        piece = seg.strip()
        if not piece:
            continue
        if "×" not in piece:
            continue
        sku_part, _, qraw = piece.rpartition("×")
        sku = str(sku_part).strip()
        if not sku or not str(qraw).strip().isdigit():
            continue
        q = max(1, int(qraw))
        out[sku] = out.get(sku, 0) + q
        upper = sku.upper()
        if upper != sku:
            out[upper] = out.get(upper, 0) + q
    return out


def _quantities_from_outbound_lines(
    parts: list[str],
    outbound_lines: Any,
) -> list[int] | None:
    if not isinstance(outbound_lines, list) or not parts:
        return None
    qty_map: dict[str, int] = {}
    for item in outbound_lines:
        if not isinstance(item, dict):
            continue
        sku = str(item.get("local_sku") or "").strip()
        if not sku:
            continue
        q = max(1, int(item.get("qty") or 1))
        qty_map[sku] = qty_map.get(sku, 0) + q
        upper = sku.upper()
        if upper != sku:
            qty_map[upper] = qty_map.get(upper, 0) + q
    out: list[int] = []
    for p in parts:
        q = qty_map.get(p)
        if q is None:
            q = qty_map.get(p.upper())
        if q is None:
            return None
        out.append(int(q))
    return out


def _part_quantities(
    seller_sku: str,
    order_qty: int,
    parts: list[str],
    *,
    cost_parts: str = "",
    outbound_lines: Any = None,
) -> list[int]:
    """
    拆行数量：优先出库明细 / cost_parts；否则按 physical 合计反推 TikTok 行件数。

    ProfitOrder.qty 多为出库 physical 合计（如 3），不是每 SKU 的数量。
    """
    from_outbound = _quantities_from_outbound_lines(parts, outbound_lines)
    if from_outbound:
        return from_outbound

    qty_map = _parse_cost_parts_qty_map(cost_parts)
    if qty_map and len(parts) > 1:
        mapped: list[int] = []
        ok = True
        for p in parts:
            q = qty_map.get(p) or qty_map.get(p.upper())
            if q is None:
                ok = False
                break
            mapped.append(int(q))
        if ok and mapped:
            return mapped

    physical = max(1, int(order_qty or 1))
    if len(parts) <= 1:
        return [physical]

    # physical 合计 ÷ SKU 段数 ≈ TikTok 订单行 qty（组合买 1 套出 3 件 → 每段 1）
    line_qty = max(1, physical // len(parts)) if physical >= len(parts) else 1
    try:
        from oversell.sku_naming import expand_deduct_targets

        targets = expand_deduct_targets(
            str(seller_sku or "").strip(),
            line_qty=line_qty,
        )
        if len(targets) == len(parts):
            return [max(1, int(q)) for _, q in targets]
    except Exception:
        pass
    if physical % len(parts) == 0:
        per = max(1, physical // len(parts))
        return [per] * len(parts)
    return [1] * len(parts)


def _with_ci_keys(price_map: dict[str, float]) -> dict[str, float]:
    out = dict(price_map)
    for key, value in list(price_map.items()):
        upper = str(key or "").strip().upper()
        if upper and upper not in out:
            out[upper] = value
    return out


def _lookup_unit_prices(
    purchase_price: dict[str, float] | None,
    headway_price: dict[str, float] | None,
) -> tuple[dict[str, float], dict[str, float]]:
    if purchase_price is not None and headway_price is not None:
        return _with_ci_keys(purchase_price), _with_ci_keys(headway_price)
    try:
        from profit.engine import load_purchase_and_headway_price

        purchase, headway = load_purchase_and_headway_price()
        return _with_ci_keys(purchase), _with_ci_keys(headway)
    except Exception:
        try:
            from profit.cost_catalog import load_price_maps

            purchase, headway = load_price_maps()
            return _with_ci_keys(purchase), _with_ci_keys(headway)
        except Exception:
            return {}, {}


def _unit_price_for_sku(price_map: dict[str, float], sku: str) -> float:
    """该本地 SKU 1 件的目录采购/头程单价。"""
    key = str(sku or "").strip()
    if not key or not price_map:
        return 0.0
    if key in price_map:
        return float(price_map.get(key) or 0.0)
    return float(price_map.get(key.upper(), 0.0) or 0.0)


def _infer_lingxing_slot_label(local_sku: str) -> str | None:
    try:
        from oversell_app.models import StockSnapshot
    except Exception:
        return None
    sku = str(local_sku or "").strip()
    if not sku:
        return None
    snap = (
        StockSnapshot.objects.filter(local_sku=sku).first()
        or StockSnapshot.objects.filter(local_sku__iexact=sku).first()
    )
    if snap is None:
        return None
    slots = snap.warehouse_avail or {}
    if not isinstance(slots, dict):
        return None
    best_key = None
    best = 0
    for key in ("mz2", "sun", "liulin", "liulin2"):
        v = int(slots.get(key) or 0)
        if v > best:
            best = v
            best_key = key
    if best_key and best > 0:
        return _LINGXING_SLOT_LABELS.get(best_key)
    return None


def display_warehouse_label(raw: str, *, local_sku: str = "") -> str:
    w = str(raw or "").strip()
    if not w:
        return ""
    if w in _WAREHOUSE_RAW_TO_DISPLAY:
        mapped = _WAREHOUSE_RAW_TO_DISPLAY[w]
        if mapped:
            return mapped
    if w in ("领星", "lingxing"):
        inferred = _infer_lingxing_slot_label(local_sku)
        return inferred or "领星"
    return w


def expand_profit_order_rows(
    row: dict[str, Any],
    *,
    purchase_price: dict[str, float] | None = None,
    headway_price: dict[str, float] | None = None,
) -> list[dict[str, Any]]:
    """一条 ProfitOrder 序列化 dict → 展示用 1~N 行。"""
    purchase_map, headway_map = _lookup_unit_prices(purchase_price, headway_price)
    parts = split_local_sku_parts(str(row.get("local_sku") or ""))
    if not parts:
        parts = [str(row.get("local_sku") or "")]
    qtys = _part_quantities(
        str(row.get("seller_sku") or ""),
        int(row.get("qty") or 1),
        parts,
        cost_parts=str(row.get("cost_parts") or ""),
        outbound_lines=row.get("outbound_lines"),
    )
    if len(qtys) < len(parts):
        qtys = qtys + [1] * (len(parts) - len(qtys))

    multi = len(parts) > 1
    out: list[dict[str, Any]] = []
    for idx, (part, pq) in enumerate(zip(parts, qtys)):
        line = copy.deepcopy(row)
        line["local_sku"] = part
        line["qty"] = int(pq)
        line["warehouse"] = display_warehouse_label(
            str(row.get("warehouse") or ""),
            local_sku=part,
        )
        unit_p = _unit_price_for_sku(purchase_map, part)
        unit_h = _unit_price_for_sku(headway_map, part)
        # 单个采购 / 单头程：该本地 SKU 1 件目录价；采购成本/头程成本保持原订单合计不拆
        line["purchase_unit_cny"] = round(unit_p, 4)
        line["headway_unit_cny"] = round(unit_h, 4)
        if multi and idx > 0:
            for key in _SPLIT_FOLLOW_ZERO_KEYS:
                if key in line:
                    line[key] = 0
        line["display_split_index"] = idx
        line["display_split_of"] = len(parts)
        out.append(line)
    return out


def expand_profit_order_rows_batch(
    rows: list[dict[str, Any]],
    *,
    purchase_price: dict[str, float] | None = None,
    headway_price: dict[str, float] | None = None,
) -> list[dict[str, Any]]:
    purchase_map, headway_map = _lookup_unit_prices(purchase_price, headway_price)
    expanded: list[dict[str, Any]] = []
    for row in rows:
        expanded.extend(
            expand_profit_order_rows(
                row,
                purchase_price=purchase_map,
                headway_price=headway_map,
            )
        )
    return expanded
