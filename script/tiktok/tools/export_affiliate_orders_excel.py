"""
多店联盟订单明细导出（字段对齐 TikTok 卖家后台「联盟订单」Excel）。

数据源：POST /affiliate_seller/202410/orders/search
补充：同时间段 orders/search 补 商品名称、支付金额、付款方式、订单运费等。

示例：
  python script/tiktok/tools/export_affiliate_orders_excel.py --year 2026 --months 8,9,10
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
TIKTOK = Path(__file__).resolve().parents[1]
for p in (ROOT, TIKTOK):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "multi_platform_project.settings")

import django

django.setup()

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from oversell_app.models import Shop
from tiktok_open_api_client import TikTokOpenAPIClient, TikTokOpenAPIError

DEFAULT_SHOP_TOKENS = [
    "TK-3-LUMEAMX",
    "TK-6",
    "TK-13",
    "TK-27UTOGRU.MX",
    "TK-29-GREEDY",
    "TK-42",
    "TK-43",
    "TK-46",
    "TK-49",
    "TK-50",
    "TK-53",
    "TK-54",
    "TK-55",
    "TK-58",
    "TK-59",
    "TK-60",
    "TK-61",
    "TK-62",
    "TK-66",
    "TK-67",
]

# 与卖家后台导出列顺序一致；多店时在末尾追加店铺列
PORTAL_HEADERS = (
    "订单 ID",
    "商品 ID",
    "商品名称",
    "SKU ID",
    "SKU 名称",
    "卖家 SKU",
    "商品价格",
    "支付金额",
    "货币单位",
    "下单时间",
    "已全额退款",
    "付款方式",
    "订单状态",
    "达人用户名",
    "内容形式",
    "达人 ID",
    "内容 ID",
    "room_session_id",
    "标准佣金率",
    "定向佣金率",
    "标准佣金比例",
    "定向佣金比例",
    "佣金",
    "店铺广告佣金率",
    "店铺广告佣金比例",
    "预估合计佣金率",
    "预估合计佣金",
    "结算时间",
    "支付时间",
    "订单运费",
    "佣金结算状态",
)
EXTRA_SHOP_HEADERS = ("店铺ID", "店铺名称")
SHEET_HEADERS = PORTAL_HEADERS + EXTRA_SHOP_HEADERS

CONTENT_TYPE_CN = {
    "SHOP": "橱窗",
    "VIDEO": "视频",
    "LIVE": "直播",
    "PRE_LIVE": "直播预热",
    "PROMOTION_PAGE": "推广页",
    "LINKSHARE": "链接分享",
}

SETTLEMENT_STATUS_CN = {
    "UNKNOWN": "未知",
    "AWAITING PAYMENT": "待付款",
    "AWAITING_PAYMENT": "待付款",
    "TO-SETTLE": "待结算",
    "TO_SETTLE": "待结算",
    "SETTLED": "已结算",
    "INELIGIBLE": "不符合结算",
}


def _strip_shop_label(raw: str) -> str:
    s = str(raw or "").strip()
    if "/" in s:
        s = s.split("/", 1)[0].strip()
    return s


def _shop_id_lookup_candidates(raw: str) -> list[str]:
    """生成 portal/Excel 里可能出现的 shop_id 写法（含 tk-42 → tk-42-）。"""
    s = _strip_shop_label(raw)
    if not s:
        return []
    out: list[str] = []

    def add(x: str) -> None:
        x = (x or "").strip()
        if x and x not in out:
            out.append(x)

    add(s)
    low = s.lower()
    add(low)
    add(low.rstrip("-") + "-")
    m = re.fullmatch(r"(?i)tk-(\d+)", low.rstrip("-"))
    if m:
        base = f"tk-{m.group(1)}"
        add(base)
        add(base + "-")
    return out


def _find_shop_by_token(
    token: str,
    *,
    require_enabled: bool = True,
) -> Shop | None:
    for cid in _shop_id_lookup_candidates(token):
        qs = Shop.objects.filter(shop_id__iexact=cid)
        if require_enabled:
            qs = qs.filter(enabled=True)
        hit = qs.first()
        if hit:
            return hit

    low = _strip_shop_label(token).lower().rstrip("-")
    m = re.fullmatch(r"tk-(\d+)", low)
    if m:
        prefix = f"tk-{m.group(1)}"
        qs = Shop.objects.filter(shop_id__iregex=rf"^{re.escape(prefix)}(-|$)")
        if require_enabled:
            qs = qs.filter(enabled=True)
        rows = list(qs.order_by("shop_id"))
        if len(rows) == 1:
            return rows[0]
        for sh in rows:
            if sh.shop_id.lower() in (prefix + "-", prefix):
                return sh
        if rows:
            return rows[0]

    slug = low.replace(" ", "")
    if slug and slug != low:
        qs = Shop.objects.filter(shop_id__iexact=slug)
        if require_enabled:
            qs = qs.filter(enabled=True)
        hit = qs.first()
        if hit:
            return hit
    return None


def resolve_shop_ids(
    tokens: list[str],
    *,
    include_disabled: bool = False,
) -> list[tuple[str, str]]:
    seen_resolved: set[str] = set()
    out: list[tuple[str, str]] = []
    for tok in tokens:
        label = _strip_shop_label(tok)
        if not label:
            continue
        shop = _find_shop_by_token(tok, require_enabled=not include_disabled)
        if not shop and not include_disabled:
            disabled = _find_shop_by_token(tok, require_enabled=False)
            if disabled and not disabled.enabled:
                print(
                    f"[warn] 店铺已注册但未启用 enabled=False: {tok} → DB:{disabled.shop_id}，"
                    f"加 --include-disabled 可导出"
                )
                continue
        if not shop:
            print(
                f"[warn] DB 未匹配店铺: {tok}（尝试过 {', '.join(_shop_id_lookup_candidates(tok)[:4])}…）"
            )
            continue
        if shop.shop_id in seen_resolved:
            continue
        seen_resolved.add(shop.shop_id)
        if shop.shop_id.lower() != label.lower().rstrip("-"):
            print(f"[info] 店号映射: {tok} → {shop.shop_id}")
        out.append((shop.shop_id, (shop.name or shop.shop_id).strip()))
    return out


def _month_unix_range(year: int, month: int, utc_offset_hours: int) -> tuple[int, int, str]:
    tz = timezone(timedelta(hours=int(utc_offset_hours)))
    start = datetime(year, month, 1, 0, 0, 0, tzinfo=tz)
    if month == 12:
        end = datetime(year + 1, 1, 1, 0, 0, 0, tzinfo=tz)
    else:
        end = datetime(year, month + 1, 1, 0, 0, 0, tzinfo=tz)
    return int(start.timestamp()), int(end.timestamp()), f"{year}-{month:02d}"


def _fmt_ts(ts: Any, utc_offset_hours: int) -> str:
    try:
        sec = int(ts)
    except (TypeError, ValueError):
        return str(ts or "")
    tz = timezone(timedelta(hours=int(utc_offset_hours)))
    return datetime.fromtimestamp(sec, tz=tz).strftime("%Y-%m-%d %H:%M:%S")


def _money(obj: Any) -> tuple[str, str]:
    if not isinstance(obj, dict):
        return "", ""
    return str(obj.get("amount") or "").strip(), str(obj.get("currency") or "").strip()


def _bp_to_rate_str(bp: Any) -> str:
    """API 万分比 → 与后台相近的「率」展示（1550 → 15.5）。"""
    try:
        v = int(str(bp).strip())
    except (TypeError, ValueError):
        return str(bp or "")
    return f"{v / 100:.2f}"


def _bp_to_pct_str(bp: Any) -> str:
    try:
        v = int(str(bp).strip())
    except (TypeError, ValueError):
        s = str(bp or "").strip()
        return s if s.endswith("%") else s
    return f"{v / 100:.2f}%"


def _sum_money(a: dict | None, b: dict | None) -> str:
    def _f(x: dict | None) -> float:
        if not isinstance(x, dict):
            return 0.0
        try:
            return float(str(x.get("amount") or "0").replace(",", ""))
        except ValueError:
            return 0.0

    total = _f(a) + _f(b)
    if abs(total) < 1e-9:
        return ""
    cur = (a or b or {}).get("currency") or ""
    return f"{total:.2f}" + (f" {cur}" if cur else "")


def _estimated_total_rate_bp(sku: dict[str, Any]) -> str:
    parts = []
    for k in ("commission_rate", "partner_commission_rate", "shop_ads_commission_rate"):
        try:
            v = int(str(sku.get(k) or "").strip())
            if v:
                parts.append(v)
        except (TypeError, ValueError):
            pass
    if not parts:
        return ""
    return str(sum(parts))


def _build_order_enrich(client: TikTokOpenAPIClient, ge: int, lt: int) -> dict[str, Any]:
    """orders/search 补全商品名、支付、运费等。"""
    time_range_ms = [str(ge * 1000), str(lt * 1000)]
    orders = client.search_all_orders(time_range_ms, page_size=50, page_sleep=0.2)
    out: dict[str, Any] = {}
    for o in orders:
        oid = str(o.get("id") or "")
        if not oid:
            continue
        payment = o.get("payment") or {}
        shipping = (
            payment.get("shipping_fee")
            or payment.get("original_shipping_fee")
            or payment.get("seller_shipping_fee")
        )
        paid_time = o.get("paid_time") or payment.get("paid_time")
        method = (
            payment.get("payment_method_name")
            or payment.get("payment_method")
            or payment.get("payment_method_type")
        )
        lines: dict[str, dict] = {}
        for li in o.get("line_items") or []:
            if not isinstance(li, dict):
                continue
            sk = str(li.get("sku_id") or "")
            sp = li.get("sale_price") or li.get("original_price") or {}
            lines[sk] = {
                "product_name": li.get("product_name") or "",
                "sale_price": _money(sp)[0],
                "currency": _money(sp)[1] or payment.get("currency"),
                "line_payment": li.get("original_price") or li.get("sale_price"),
            }
        out[oid] = {
            "order_status": o.get("status") or "",
            "payment_method": method or "",
            "shipping_fee": shipping,
            "paid_time": paid_time,
            "payment_currency": payment.get("currency") or "",
            "lines": lines,
        }
    return out


def _row_from_affiliate_sku(
    *,
    shop_id: str,
    shop_name: str,
    order: dict[str, Any],
    sku: dict[str, Any],
    enrich: dict[str, Any],
    utc_offset_hours: int,
) -> dict[str, Any]:
    oid = str(order.get("id") or "")
    ex = enrich.get(oid) or {}
    sk_id = str(sku.get("sku_id") or "")
    line = (ex.get("lines") or {}).get(sk_id) or {}

    price_amt, price_cur = _money(sku.get("price"))
    if not price_amt and line.get("sale_price"):
        price_amt = str(line.get("sale_price"))
    currency = price_cur or line.get("currency") or ex.get("payment_currency") or ""

    qty = int(sku.get("quantity") or 1)
    pay_amt = ""
    if price_amt:
        try:
            pay_amt = f"{float(price_amt) * qty:.2f}"
        except ValueError:
            pay_amt = price_amt

    comm_amt, _ = _money(sku.get("estimated_paid_commission"))
    if str(sku.get("settlement_status") or "").upper() == "SETTLED":
        actual, _ = _money(sku.get("actual_paid_commission"))
        if actual:
            comm_amt = actual

    content_type = str(sku.get("content_type") or "").upper()
    content_id = str(sku.get("content_id") or "")
    room_session = content_id if content_type == "LIVE" else ""

    std_bp = sku.get("commission_rate")
    tgt_bp = sku.get("partner_commission_rate")
    ads_bp = sku.get("shop_ads_commission_rate")

    fully = str(sku.get("fully_return") or "").strip()
    if fully.lower() in ("yes", "true", "1"):
        fully_cn = "是"
    elif fully.lower() in ("no", "false", "0"):
        fully_cn = "否"
    else:
        fully_cn = fully or ""

    settle_key = str(sku.get("settlement_status") or "").strip().upper().replace("_", " ")
    settle_cn = SETTLEMENT_STATUS_CN.get(settle_key) or SETTLEMENT_STATUS_CN.get(
        str(sku.get("settlement_status") or ""), str(sku.get("settlement_status") or "")
    )

    shipping = ex.get("shipping_fee")
    if shipping is not None and shipping != "":
        shipping_s = str(shipping)
    else:
        shipping_s = ""

    return {
        "订单 ID": oid,
        "商品 ID": str(sku.get("product_id") or ""),
        "商品名称": str(line.get("product_name") or sku.get("sku_name") or ""),
        "SKU ID": sk_id,
        "SKU 名称": str(sku.get("sku_name") or ""),
        "卖家 SKU": str(sku.get("seller_sku") or ""),
        "商品价格": price_amt,
        "支付金额": pay_amt,
        "货币单位": currency,
        "下单时间": _fmt_ts(order.get("create_time"), utc_offset_hours),
        "已全额退款": fully_cn,
        "付款方式": str(ex.get("payment_method") or ""),
        "订单状态": str(ex.get("order_status") or order.get("status") or ""),
        "达人用户名": str(sku.get("creator_username") or ""),
        "内容形式": CONTENT_TYPE_CN.get(content_type, content_type or ""),
        "达人 ID": str(sku.get("creator_id") or ""),
        "内容 ID": content_id,
        "room_session_id": room_session,
        "标准佣金率": _bp_to_rate_str(std_bp),
        "定向佣金率": _bp_to_rate_str(tgt_bp),
        "标准佣金比例": _bp_to_pct_str(std_bp),
        "定向佣金比例": _bp_to_pct_str(tgt_bp),
        "佣金": comm_amt,
        "店铺广告佣金率": _bp_to_rate_str(ads_bp),
        "店铺广告佣金比例": _bp_to_pct_str(ads_bp),
        "预估合计佣金率": _bp_to_rate_str(_estimated_total_rate_bp(sku)),
        "预估合计佣金": _sum_money(
            sku.get("estimated_paid_commission"),
            sku.get("estimated_paid_shop_ads_commission"),
        ),
        "结算时间": _fmt_ts(order.get("delivery_time"), utc_offset_hours),
        "支付时间": _fmt_ts(ex.get("paid_time"), utc_offset_hours),
        "订单运费": shipping_s,
        "佣金结算状态": settle_cn,
        "店铺ID": shop_id,
        "店铺名称": shop_name,
    }


def _collect_shop_month(
    shop_id: str,
    shop_name: str,
    year: int,
    month: int,
    *,
    utc_offset_hours: int,
    enrich_orders: bool,
) -> list[dict[str, Any]]:
    ge, lt, ym = _month_unix_range(year, month, utc_offset_hours)
    client = TikTokOpenAPIClient.from_shop(shop_id)
    client.ensure_ready()
    print(f"[{shop_id}] {ym} 拉联盟订单 [{ge}, {lt}) ...")
    try:
        aff_orders = client.search_all_seller_affiliate_orders(
            create_time_ge=ge,
            create_time_lt=lt,
            page_size=100,
        )
    except TikTokOpenAPIError as exc:
        print(f"[error] {shop_id} 联盟 API: {exc}")
        return []

    enrich: dict[str, Any] = {}
    if enrich_orders and aff_orders:
        print(f"[{shop_id}] {ym} 补拉 orders/search 用于商品名/支付信息 ...")
        try:
            enrich = _build_order_enrich(client, ge, lt)
        except Exception as exc:
            print(f"[warn] {shop_id} 订单补全失败: {exc}")

    rows: list[dict] = []
    for order in aff_orders:
        if not isinstance(order, dict):
            continue
        for sku in order.get("skus") or []:
            if not isinstance(sku, dict):
                continue
            rows.append(
                _row_from_affiliate_sku(
                    shop_id=shop_id,
                    shop_name=shop_name,
                    order=order,
                    sku=sku,
                    enrich=enrich,
                    utc_offset_hours=utc_offset_hours,
                )
            )
    print(f"[{shop_id}] {ym} 联盟 SKU 行 {len(rows)}")
    return rows


def _write_portal_sheet(ws, rows: list[dict], header_font: Font) -> None:
    ws.append(list(SHEET_HEADERS))
    for c in ws[1]:
        c.font = header_font
    for r in rows:
        ws.append([r.get(h, "") for h in SHEET_HEADERS])
    for col in range(1, len(SHEET_HEADERS) + 1):
        letter = get_column_letter(col)
        max_len = 8
        for row_idx in range(1, min(ws.max_row, 500) + 1):
            val = ws.cell(row_idx, col).value
            if val is not None:
                max_len = max(max_len, min(len(str(val)), 52))
        ws.column_dimensions[letter].width = min(max_len + 2, 44)


def export_excel(path: Path, rows: list[dict], *, year: int, months: list[int]) -> None:
    wb = Workbook()
    hf = Font(bold=True)
    ws = wb.active
    ws.title = "联盟订单明细"
    _write_portal_sheet(ws, rows, hf)

    meta = wb.create_sheet("说明")
    meta.append(["项", "值"])
    meta.append(["年份", year])
    meta.append(["月份", ",".join(str(m) for m in months)])
    meta.append(["明细行数", len(rows)])
    meta.append(["API", "affiliate_seller/202410/orders/search"])
    meta.append(["字段", "对齐卖家后台联盟订单导出"])

    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    print(f"[done] Excel -> {path} ({len(rows)} 行)")


def main() -> int:
    parser = argparse.ArgumentParser(description="导出联盟订单明细（后台同字段）")
    parser.add_argument("--year", type=int, default=2026)
    parser.add_argument("--months", type=str, default="8,9,10")
    parser.add_argument("--shops", type=str, default="")
    parser.add_argument("--out", type=str, default="")
    parser.add_argument(
        "--no-enrich",
        action="store_true",
        help="不补拉 orders/search（更快，但商品名称/支付金额等可能为空）",
    )
    parser.add_argument(
        "--include-disabled",
        action="store_true",
        help="包含 enabled=False 的店铺",
    )
    parser.add_argument(
        "--list-shops",
        action="store_true",
        help="列出 DB 中 TikTok 店铺 ID 后退出",
    )
    args = parser.parse_args()

    if args.list_shops:
        for s in Shop.objects.filter(platform="tiktok").order_by("shop_id"):
            flag = "启用" if s.enabled else "停用"
            print(f"{s.shop_id}\t{flag}\t{s.name or ''}")
        return 0

    months = sorted({int(x.strip()) for x in args.months.split(",") if x.strip()})
    tokens = (
        [x.strip() for x in args.shops.split(",") if x.strip()]
        if args.shops
        else DEFAULT_SHOP_TOKENS
    )
    shops = resolve_shop_ids(tokens, include_disabled=args.include_disabled)
    if not shops:
        print("没有可用店铺")
        return 1

    all_rows: list[dict] = []
    for shop_id, shop_name in shops:
        shop = Shop.objects.get(pk=shop_id)
        offset = int(shop.timezone_offset_hours or -6)
        for month in months:
            try:
                all_rows.extend(
                    _collect_shop_month(
                        shop_id,
                        shop_name,
                        args.year,
                        month,
                        utc_offset_hours=offset,
                        enrich_orders=not args.no_enrich,
                    )
                )
            except Exception as exc:
                print(f"[error] {shop_id} {args.year}-{month:02d}: {exc}")

    month_tag = "-".join(f"{m:02d}" for m in months)
    out_path = Path(args.out) if args.out else (
        TIKTOK / "file" / f"affiliate_orders_{args.year}_m{month_tag}.xlsx"
    )
    export_excel(out_path, all_rows, year=args.year, months=months)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
