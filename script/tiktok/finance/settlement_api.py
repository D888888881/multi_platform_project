"""TikTok Shop 财务：Open API 拉取与概览汇总。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo

_MX = ZoneInfo("America/Mexico_City")


def _safe_float(v: Any) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _money_field(row: dict[str, Any], *keys: str) -> tuple[float, str]:
    for key in keys:
        raw = row.get(key)
        if isinstance(raw, dict):
            # TikTok Open API 常见 { currency, value }；部分文档写作 { currency, amount }
            amt = raw.get("value")
            if amt is None:
                amt = raw.get("amount")
            cur = str(raw.get("currency") or "").strip()
            if amt is not None and str(amt).strip():
                return _safe_float(amt), cur
            continue
        flat_val = row.get(f"{key}_value")
        if flat_val is not None and str(flat_val).strip():
            flat_cur = str(row.get(f"{key}_currency") or row.get("currency") or "").strip()
            return _safe_float(flat_val), flat_cur
        if raw is not None and str(raw).strip():
            cur_key = key.replace("_value", "_currency").replace("_amount", "_currency")
            cur = str(row.get(cur_key) or row.get("currency") or "").strip()
            return _safe_float(raw), cur
    return 0.0, ""


def mexico_day_range_unix(start: str, end: str) -> tuple[int, int]:
    """墨西哥日历日 [start, end] → Unix 秒 [start_inclusive, end_exclusive)。"""
    s = date.fromisoformat(str(start).strip())
    e = date.fromisoformat(str(end).strip())
    start_ts = int(datetime(s.year, s.month, s.day, tzinfo=_MX).timestamp())
    end_ts = int((datetime(e.year, e.month, e.day, tzinfo=_MX) + timedelta(days=1)).timestamp())
    return start_ts, end_ts


def _in_unix_range(ts: Any, start_ts: int, end_ts: int) -> bool:
    if ts is None:
        return False
    try:
        t = int(float(ts))
    except (TypeError, ValueError):
        return False
    return start_ts <= t < end_ts


def normalize_payment(row: dict[str, Any]) -> dict[str, Any]:
    amount, currency = _money_field(row, "amount", "payment_amount", "settlement_amount")
    if not currency:
        _, currency = _money_field(row, "payment_amount_before_exchange")
    before_amt, before_cur = _money_field(row, "payment_amount_before_exchange")
    settle_amt, settle_cur = _money_field(row, "settlement_amount")
    reserve_amt, reserve_cur = _money_field(row, "reserve_amount")
    status = str(row.get("status") or row.get("payment_status") or "").strip().upper()
    return {
        "payment_id": str(row.get("id") or row.get("payment_id") or "").strip(),
        "amount": round(amount, 4),
        "currency": currency or before_cur or settle_cur or "MXN",
        "bank_account": str(row.get("bank_account") or "").strip(),
        "status": status,
        "create_time": row.get("create_time"),
        "paid_time": row.get("paid_time"),
        "exchange_rate": row.get("exchange_rate"),
        "payment_amount_before_exchange": round(before_amt, 4) if before_amt else None,
        "payment_amount_before_exchange_currency": before_cur or None,
        "settlement_amount": round(settle_amt, 4) if settle_amt else None,
        "settlement_amount_currency": settle_cur or None,
        "reserve_amount": round(reserve_amt, 4) if reserve_amt else None,
        "reserve_amount_currency": reserve_cur or None,
    }


def normalize_statement(row: dict[str, Any]) -> dict[str, Any]:
    amount, currency = _money_field(row, "settlement_amount", "settlement_amount_value")
    if not amount:
        amount, currency = _money_field(row, "revenue_amount", "net_sales_amount")
    return {
        "statement_id": str(row.get("id") or row.get("statement_id") or "").strip(),
        "statement_time": row.get("statement_time"),
        "settlement_amount": round(amount, 4),
        "currency": currency or str(row.get("currency") or "").strip() or "MXN",
        "payment_id": str(row.get("payment_id") or "").strip(),
        "payment_status": str(row.get("payment_status") or "").strip().upper(),
        "revenue_amount": round(_money_field(row, "revenue_amount")[0], 4),
        "fee_amount": round(_money_field(row, "fee_amount")[0], 4),
    }


def _extract_rows(data: dict[str, Any], *keys: str) -> list[dict[str, Any]]:
    for key in keys:
        rows = data.get(key)
        if isinstance(rows, list):
            return [r for r in rows if isinstance(r, dict)]
    return []


def _paginate_finance(
    client: Any,
    fetch_page,
    *list_keys: str,
    max_pages: int = 80,
    should_cancel: Callable[[], bool] | None = None,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    page_token = ""
    keys = list_keys or ("items",)
    for _ in range(max(1, int(max_pages))):
        if should_cancel and should_cancel():
            break
        resp = fetch_page(page_token)
        data = resp.get("data") or {}
        out.extend(_extract_rows(data, *keys))
        next_token = str(data.get("next_page_token") or "").strip()
        if not next_token or next_token == page_token:
            break
        page_token = next_token
    return out


def _fetch_unsettled_for_overview(
    client: Any,
    *,
    include_all_items: bool = False,
    max_pages: int = 250,
) -> tuple[float, float, str, int, list[dict[str, Any]], bool, list[str]]:
    """未结算汇总 + 明细：复用同一次 Open API 拉取（首页含 total/sum，按需翻页明细）。"""
    warnings: list[str] = []
    resp = client.get_unsettled_transactions(page_size=50, page_token="")
    data = resp.get("data") or {}
    total_count = int(data.get("total_count") or 0)
    api_sum = round(_safe_float(data.get("sum_est_settlement_amount")), 4)
    api_rev = round(_safe_float(data.get("sum_est_revenue_amount")), 4)
    currency = "MXN"
    raw_rows: list[dict[str, Any]] = [
        r for r in (data.get("transactions") or []) if isinstance(r, dict)
    ]
    if raw_rows:
        currency = str(raw_rows[0].get("currency") or currency).strip() or currency

    items_partial = False
    if include_all_items and total_count > len(raw_rows):
        page_token = str(data.get("next_page_token") or "").strip()
        pages = 1
        while page_token and pages < max_pages:
            pages += 1
            next_resp = client.get_unsettled_transactions(
                page_size=50,
                page_token=page_token,
            )
            next_data = next_resp.get("data") or {}
            batch = [
                r for r in (next_data.get("transactions") or []) if isinstance(r, dict)
            ]
            raw_rows.extend(batch)
            next_token = str(next_data.get("next_page_token") or "").strip()
            if not next_token or next_token == page_token:
                break
            page_token = next_token
        if len(raw_rows) < total_count:
            items_partial = True
            warnings.append(
                f"未结算明细仅加载 {len(raw_rows)}/{total_count} 笔（已达翻页上限）"
            )
    elif total_count > len(raw_rows):
        items_partial = True

    if not api_sum and total_count > 0:
        api_sum = round(
            sum(
                _money_field(r, "est_settlement_amount", "settlement_amount")[0]
                for r in raw_rows
            ),
            4,
        )

    items = [normalize_unsettled_transaction(r) for r in raw_rows]
    items.sort(
        key=lambda r: int(r.get("order_create_time_unix") or 0),
        reverse=True,
    )
    return (
        api_sum,
        api_rev,
        currency or "MXN",
        total_count or len(items),
        items,
        items_partial,
        warnings,
    )


def _sum_unsettled(client: Any) -> tuple[float, float, str, int]:
    """仅汇总（导出全店金额用，不拉明细）。"""
    total, rev, currency, count, _items, _partial, _warnings = _fetch_unsettled_for_overview(
        client,
        include_all_items=False,
    )
    return total, rev, currency, count


def _pending_statement_totals(
    statement_rows: list[dict[str, Any]],
) -> tuple[float, float, str]:
    """周期内待打款结算单：settlement 与 revenue 两套口径。"""
    settlement_total = 0.0
    revenue_total = 0.0
    currency = ""
    for row in statement_rows:
        pay_status = str(row.get("payment_status") or "").strip().upper()
        if pay_status == "PAID":
            continue
        norm = normalize_statement(row)
        settlement_total += float(norm["settlement_amount"] or 0)
        revenue_total += float(norm["revenue_amount"] or 0)
        if norm["currency"] and not currency:
            currency = str(norm["currency"])
    return round(settlement_total, 4), round(revenue_total, 4), currency


def _fetch_shop_period_paid_and_net(
    client: Any,
    *,
    start: str,
    end: str,
    max_pages: int = 40,
) -> tuple[float | None, float | None, list[str]]:
    """单店周期内已回款 + 待打款结算单（与财务页 full 概览口径一致）。"""
    warnings: list[str] = []
    start_ts, end_ts = mexico_day_range_unix(start, end)
    paid_total = 0.0
    try:
        paid_rows = _paginate_finance(
            client,
            lambda tok: client.get_payments(
                page_size=50,
                page_token=tok,
                create_time_ge=start_ts,
                create_time_lt=end_ts,
                payment_status="PAID",
            ),
            "payments",
            max_pages=max_pages,
        )
        for row in paid_rows:
            norm = normalize_payment(row)
            if norm["status"] != "PAID":
                continue
            amt = float(norm["amount"] or norm.get("settlement_amount") or 0)
            paid_ts = norm.get("paid_time") or norm.get("create_time")
            if _in_unix_range(paid_ts, start_ts, end_ts) or _in_unix_range(
                norm.get("create_time"), start_ts, end_ts
            ):
                paid_total += amt
    except Exception as exc:
        warnings.append(f"已回款拉取失败: {exc}")
        paid_total = None

    net_earnings: float | None = 0.0
    try:
        statement_rows = _paginate_finance(
            client,
            lambda tok: client.get_statements(
                page_size=50,
                page_token=tok,
                statement_time_ge=start_ts,
                statement_time_lt=end_ts,
            ),
            "statements",
            max_pages=max_pages,
        )
        net_earnings, _net_rev, _cur = _pending_statement_totals(statement_rows)
    except Exception as exc:
        warnings.append(f"待打款结算单拉取失败: {exc}")
        net_earnings = None

    if paid_total is not None:
        paid_total = round(paid_total, 4)
    if net_earnings is not None:
        net_earnings = round(float(net_earnings), 4)
    return paid_total, net_earnings, warnings


def _payment_is_paid_success(norm: dict[str, Any]) -> bool:
    """付款历史口径：仅 status=PAID 视为已付款成功。"""
    return str(norm.get("status") or "").strip().upper() == "PAID"


def _sum_processing(
    client: Any,
    *,
    start_ts: int,
    end_ts: int,
    max_pages: int = 20,
) -> tuple[float, str, int, list[str]]:
    """正在处理合计：与付款历史一致，周期内非 PAID（含处理中/失败等）的 amount 合计。"""
    warnings: list[str] = []
    processing_total = 0.0
    pay_currency = ""
    processing_count = 0
    try:
        payment_rows = _paginate_finance(
            client,
            lambda tok: client.get_payments(
                page_size=50,
                page_token=tok,
                create_time_ge=start_ts,
                create_time_lt=end_ts,
            ),
            "payments",
            max_pages=max_pages,
        )
        if len(payment_rows) >= max_pages * 50:
            warnings.append(
                "正在处理金额可能未拉全（付款历史翻页达上限），请缩小日期范围后刷新"
            )
        for row in payment_rows:
            norm = normalize_payment(row)
            if _payment_is_paid_success(norm):
                continue
            create_ts = norm.get("create_time")
            if create_ts is not None and not _in_unix_range(create_ts, start_ts, end_ts):
                continue
            amt = float(norm["amount"] or norm.get("settlement_amount") or 0)
            processing_total += amt
            cur = str(norm["currency"] or "")
            if cur and not pay_currency:
                pay_currency = cur
            processing_count += 1
    except Exception as exc:
        warnings.append(f"正在处理付款汇总失败: {exc}")
    return round(processing_total, 4), pay_currency, processing_count, warnings


def _overview_notes() -> dict[str, str]:
    return {
        "net_earnings": "Open API 可复现：周期内 payment_status≠PAID 的结算单 settlement_amount 合计",
        "net_earnings_revenue": "同上条件的 revenue_amount 合计；卖家中心「净收益」常介于两者之间或含未公开调整",
        "paid_out": "周期内实际打款全额（与付款历史一致；卖家「已到账」卡片可能只计本周归属部分）",
        "processing": "与付款历史一致：所选周期内 status 非 PAID 的付款 amount 合计（含处理中、失败等）",
        "unsettled": "Open API sum_est_settlement_amount 实时快照；与卖家中心通常差 1%～5%（查询时间不同）",
        "unsettled_revenue": "Open API sum_est_revenue_amount，仅供对照",
    }


def fetch_finance_overview(
    client: Any,
    *,
    start: str,
    end: str,
    mode: str = "full",
) -> dict[str, Any]:
    """财务概览四宫格：净收益 / 已回款 / 正在处理 / 未结算。

    mode=quick：仅拉未结算快照 + 少量处理中付款（1～2 次 API），用于短间隔刷新。
    mode=full：周期内结算单 / 已回款全量翻页 + 处理中付款，用于首次或完整刷新。
    """
    refresh_mode = str(mode or "full").strip().lower()
    if refresh_mode not in ("quick", "full"):
        refresh_mode = "full"

    start_ts, end_ts = mexico_day_range_unix(start, end)
    warnings: list[str] = []
    fetched_at = datetime.now(timezone.utc).isoformat()

    unsettled_total = 0.0
    unsettled_revenue = 0.0
    unsettled_currency = "MXN"
    unsettled_count = 0
    try:
        (
            unsettled_total,
            unsettled_revenue,
            unsettled_currency,
            unsettled_count,
            _unsettled_items,
            _unsettled_items_partial,
            unsettled_warnings,
        ) = _fetch_unsettled_for_overview(
            client,
            include_all_items=False,
        )
        warnings.extend(unsettled_warnings)
    except Exception as exc:
        warnings.append(f"未结算数据拉取失败: {exc}")

    proc_pages = 2 if refresh_mode == "quick" else 20
    processing_total, pay_currency, processing_count, proc_warnings = _sum_processing(
        client,
        start_ts=start_ts,
        end_ts=end_ts,
        max_pages=proc_pages,
    )
    warnings.extend(proc_warnings)

    if refresh_mode == "quick":
        currency = pay_currency or unsettled_currency or "MXN"
        return {
            "start": start,
            "end": end,
            "currency": currency,
            "fetched_at": fetched_at,
            "refresh_mode": "quick",
            "partial": True,
            "processing": processing_total,
            "unsettled": round(unsettled_total, 4),
            "unsettled_revenue": round(unsettled_revenue, 4),
            "processing_payment_count": processing_count,
            "unsettled_transaction_count": unsettled_count,
            "warnings": warnings,
            "notes": _overview_notes(),
        }

    statement_rows: list[dict[str, Any]] = []
    net_earnings = 0.0
    net_earnings_revenue = 0.0
    stmt_currency = ""
    try:
        statement_rows = _paginate_finance(
            client,
            lambda tok: client.get_statements(
                page_size=50,
                page_token=tok,
                statement_time_ge=start_ts,
                statement_time_lt=end_ts,
            ),
            "statements",
            max_pages=40,
        )
        net_earnings, net_earnings_revenue, stmt_currency = _pending_statement_totals(
            statement_rows
        )
    except Exception as exc:
        warnings.append(f"结算单拉取失败: {exc}")

    paid_total = 0.0
    paid_count = 0
    try:
        paid_rows = _paginate_finance(
            client,
            lambda tok: client.get_payments(
                page_size=50,
                page_token=tok,
                create_time_ge=start_ts,
                create_time_lt=end_ts,
                payment_status="PAID",
            ),
            "payments",
            max_pages=40,
        )
        for row in paid_rows:
            norm = normalize_payment(row)
            if norm["status"] != "PAID":
                continue
            amt = float(norm["amount"] or norm.get("settlement_amount") or 0)
            cur = str(norm["currency"] or "")
            if cur and not pay_currency:
                pay_currency = cur
            paid_ts = norm.get("paid_time") or norm.get("create_time")
            if _in_unix_range(paid_ts, start_ts, end_ts) or _in_unix_range(
                norm.get("create_time"), start_ts, end_ts
            ):
                paid_total += amt
                paid_count += 1
    except Exception as exc:
        warnings.append(f"已回款数据拉取失败: {exc}")

    currency = pay_currency or stmt_currency or unsettled_currency or "MXN"
    return {
        "start": start,
        "end": end,
        "currency": currency,
        "fetched_at": fetched_at,
        "refresh_mode": "full",
        "partial": False,
        "net_earnings": round(net_earnings, 4),
        "net_earnings_revenue": round(net_earnings_revenue, 4),
        "paid_out": round(paid_total, 4),
        "processing": processing_total,
        "unsettled": round(unsettled_total, 4),
        "unsettled_revenue": round(unsettled_revenue, 4),
        "statement_count": len(statement_rows),
        "paid_payment_count": paid_count,
        "processing_payment_count": processing_count,
        "unsettled_transaction_count": unsettled_count,
        "warnings": warnings,
        "notes": _overview_notes(),
    }


def fetch_payments_page(
    client: Any,
    *,
    page: int = 1,
    page_size: int = 20,
    payment_status: str = "",
    start: str = "",
    end: str = "",
) -> dict[str, Any]:
    page = max(int(page or 1), 1)
    page_size = min(max(int(page_size or 20), 1), 50)
    create_time_ge = None
    create_time_lt = None
    if start and end:
        create_time_ge, create_time_lt = mexico_day_range_unix(start, end)

    page_token = ""
    target_page = page
    items: list[dict[str, Any]] = []
    next_page_token = ""

    for idx in range(1, target_page + 1):
        resp = client.get_payments(
            page_size=page_size,
            page_token=page_token,
            payment_status=payment_status or None,
            create_time_ge=create_time_ge,
            create_time_lt=create_time_lt,
        )
        data = resp.get("data") or {}
        rows = data.get("payments") or []
        next_page_token = str(data.get("next_page_token") or "").strip()
        if idx == target_page:
            for row in rows:
                if isinstance(row, dict):
                    items.append(normalize_payment(row))
        if idx < target_page:
            if not next_page_token:
                items = []
                break
            page_token = next_page_token
            continue
        break

    has_more = bool(next_page_token)
    total_hint = (
        (page - 1) * page_size + len(items) + (page_size if has_more else 0)
        if has_more
        else (page - 1) * page_size + len(items)
    )

    return {
        "items": items,
        "page": page,
        "page_size": page_size,
        "total": total_hint,
        "has_more": has_more,
        "next_page_token": next_page_token if has_more else "",
    }


_UNSETTLED_REASON_LABELS = {
    "WAITING_FOR_PACKAGE_DELIVERY": "待发货",
    "ORDER_DELIVERED_AND_AWAITING_SETTLEMENT": "已送达待结算",
    "WAITING_FOR_COMPLETED_REFUND/RETURN": "退款/退货处理中",
}

_PAYMENT_STATUS_LABELS = {
    "PAID": "已付款",
    "PROCESSING": "处理中",
    "FAILED": "失败",
}

UNSETTLED_SUMMARY_COLUMNS: list[tuple[str, str]] = [
    ("shop_label", "店铺"),
    ("paid_out", "已回款"),
    ("unsettled_amount", "未结算"),
    ("net_earnings", "待打款结算单"),
    ("error_info", "异常信息"),
]


def _format_shop_export_error_info(
    warnings: list[str] | None,
    *,
    shop_label: str,
) -> str:
    """导出未结算表：合并单店拉取过程中的告警（去掉重复的店铺前缀）。"""
    prefix = f"{str(shop_label or '').strip()}: "
    parts: list[str] = []
    for raw in warnings or []:
        msg = str(raw or "").strip()
        if not msg:
            continue
        if prefix and msg.startswith(prefix):
            msg = msg[len(prefix) :].strip()
        if msg and msg not in parts:
            parts.append(msg)
    return "；".join(parts)

PAYMENT_MULTI_EXPORT_COLUMNS: list[tuple[str, str]] = [
    ("shop_label", "店铺"),
    ("payment_id", "付款ID"),
    ("amount", "金额"),
    ("bank_account", "收款账户"),
    ("status", "状态"),
    ("create_time", "已发起发款"),
    ("processing_time", "处理中"),
    ("paid_time", "银行已确认"),
]


def _shop_display_label(shop_id: str, shop_name: str) -> str:
    sid = str(shop_id or "").strip()
    name = str(shop_name or "").strip()
    if not name or name.casefold() == sid.casefold():
        return sid
    return f"{sid} / {name}"


def _fmt_mx_datetime(ts: Any) -> str:
    if ts is None or str(ts).strip() == "":
        return ""
    try:
        sec = int(float(ts))
    except (TypeError, ValueError):
        return str(ts)
    return datetime.fromtimestamp(sec, tz=_MX).strftime("%Y-%m-%d %H:%M:%S")


def _fmt_mx_date_slash(ts: Any) -> str:
    if ts is None or str(ts).strip() == "":
        return ""
    try:
        sec = int(float(ts))
    except (TypeError, ValueError):
        return str(ts)
    return datetime.fromtimestamp(sec, tz=_MX).strftime("%Y/%m/%d")


def _id_str(raw: Any) -> str:
    if raw is None:
        return ""
    try:
        if isinstance(raw, float):
            return str(int(raw))
    except (TypeError, ValueError):
        pass
    s = str(raw).strip()
    if "e+" in s.lower():
        try:
            return str(int(float(s)))
        except (TypeError, ValueError):
            return s
    return s


_PAYMENT_STATUS_ZH: dict[str, str] = {
    "PAID": "已付款",
    "PROCESSING": "处理中",
    "FAILED": "失败",
    "CANCELLED": "已取消",
}


_TX_STATUS_ZH: dict[str, str] = {
    "SETTLED": "已结算",
    "UNSETTLED": "未结算",
}


def _settlement_status_label(payment_status: str, tx_status: str) -> str:
    ps = str(payment_status or "").strip().upper()
    if ps:
        return _PAYMENT_STATUS_ZH.get(ps, ps)
    ts = str(tx_status or "").strip().upper()
    if ts:
        return _TX_STATUS_ZH.get(ts, ts)
    return ""


def _settlement_tx_type(tx: dict[str, Any]) -> str:
    order_id = str(tx.get("order_id") or "").strip()
    if order_id:
        return "订单"
    adj, _ = _money_field(tx, "adjustment_amount")
    if adj:
        return "调整单"
    return "其他"


def unsettled_reason_label(code: str) -> str:
    raw = str(code or "").strip()
    return _UNSETTLED_REASON_LABELS.get(raw, raw or "—")


def normalize_unsettled_transaction(row: dict[str, Any]) -> dict[str, Any]:
    settle_amt, _ = _money_field(row, "est_settlement_amount", "settlement_amount")
    rev_amt, currency = _money_field(row, "est_revenue_amount", "revenue_amount")
    fee_amt, _ = _money_field(row, "est_fee_amount", "fee_amount")
    if not currency:
        currency = str(row.get("currency") or "").strip()
    reason_raw = str(row.get("unsettled_reason") or row.get("reason") or "").strip()
    create_ts = row.get("order_create_time")
    create_unix = None
    try:
        if create_ts is not None and str(create_ts).strip():
            create_unix = int(float(create_ts))
    except (TypeError, ValueError):
        create_unix = None
    return {
        "order_id": str(row.get("order_id") or row.get("id") or "").strip(),
        "order_create_time": _fmt_mx_datetime(create_ts),
        "order_create_time_unix": create_unix,
        "unsettled_reason_code": reason_raw,
        "unsettled_reason": unsettled_reason_label(reason_raw),
        "status": str(row.get("status") or "UNSETTLED").strip(),
        "currency": currency or "MXN",
        "est_settlement_amount": round(settle_amt, 4),
        "est_revenue_amount": round(rev_amt, 4),
        "est_fee_amount": round(fee_amt, 4),
        "estimated_settlement": str(row.get("estimated_settlement") or "").strip(),
    }


UNSETTLED_DETAIL_EXPORT_COLUMNS: list[tuple[str, str]] = [
    ("order_id", "订单ID"),
    ("order_create_time", "订单创建日期"),
    ("estimated_settlement", "预计结算时间"),
    ("unsettled_reason", "未结算原因"),
    ("est_settlement_amount", "预计结算金额"),
    ("currency", "币种"),
]

UNSETTLED_REASON_OPTIONS: list[tuple[str, str]] = [
    ("", "全部原因"),
    ("WAITING_FOR_PACKAGE_DELIVERY", "待发货"),
    ("ORDER_DELIVERED_AND_AWAITING_SETTLEMENT", "已送达待结算"),
    ("WAITING_FOR_COMPLETED_REFUND/RETURN", "退款/退货处理中"),
]


def _unsettled_reason_matches(row: dict[str, Any], reason: str) -> bool:
    code = str(reason or "").strip()
    if not code:
        return True
    raw = str(row.get("unsettled_reason_code") or "").strip()
    return raw == code or code in raw


def fetch_unsettled_filtered(
    client: Any,
    *,
    start: str = "",
    end: str = "",
    reason: str = "",
    order_id: str = "",
    max_pages: int = 250,
) -> tuple[list[dict[str, Any]], list[str]]:
    """按下单日期 / 未结算原因 / 订单号筛选未结算明细。"""
    warnings: list[str] = []
    search_time_ge = None
    search_time_lt = None
    if start and end:
        search_time_ge, search_time_lt = mexico_day_range_unix(start, end)

    rows = _paginate_finance(
        client,
        lambda tok: client.get_unsettled_transactions(
            page_size=50,
            page_token=tok,
            search_time_ge=search_time_ge,
            search_time_lt=search_time_lt,
        ),
        "transactions",
        "unsettled_transactions",
        max_pages=max_pages,
    )
    if len(rows) >= max_pages * 50:
        warnings.append("未结算明细可能未拉全（已达翻页上限）")

    normalized = [
        normalize_unsettled_transaction(r) for r in rows if isinstance(r, dict)
    ]
    if reason:
        normalized = [r for r in normalized if _unsettled_reason_matches(r, reason)]
    q = str(order_id or "").strip()
    if q:
        normalized = [r for r in normalized if q in str(r.get("order_id") or "")]
    normalized.sort(
        key=lambda r: int(r.get("order_create_time_unix") or 0),
        reverse=True,
    )
    return normalized, warnings


def fetch_unsettled_detail_page(
    client: Any,
    *,
    start: str = "",
    end: str = "",
    reason: str = "",
    order_id: str = "",
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    page = max(int(page or 1), 1)
    page_size = min(max(int(page_size or 20), 1), 100)
    rows, warnings = fetch_unsettled_filtered(
        client,
        start=start,
        end=end,
        reason=reason,
        order_id=order_id,
    )
    total = len(rows)
    offset = (page - 1) * page_size
    items = rows[offset : offset + page_size]
    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "has_more": offset + len(items) < total,
        "warnings": warnings,
    }


def build_unsettled_detail_workbook(
    *,
    shop_label: str,
    rows: list[dict[str, Any]],
    start: str,
    end: str,
    reason: str,
    exported_at: str,
):
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "未结算详情"
    ws.append(["店铺", shop_label])
    if start and end:
        ws.append(["订单创建日期", f"{start} ~ {end}"])
    if reason:
        ws.append(["未结算原因", unsettled_reason_label(reason)])
    ws.append(["导出时间", exported_at])
    ws.append(["笔数", len(rows)])
    amt = round(sum(float(r.get("est_settlement_amount") or 0) for r in rows), 4)
    ws.append(["预计结算金额合计", amt])
    ws.append([])
    ws.append([label for _, label in UNSETTLED_DETAIL_EXPORT_COLUMNS])
    for row in rows:
        ws.append([row.get(key) for key, _ in UNSETTLED_DETAIL_EXPORT_COLUMNS])
    return wb


def _fetch_one_shop_unsettled_summary(
    shop_id: str,
    shop_name: str,
    *,
    open_client: Callable[[str], Any],
) -> dict[str, Any]:
    shop_label = _shop_display_label(shop_id, shop_name)
    out: dict[str, Any] = {
        "shop_id": shop_id,
        "shop_name": shop_name,
        "shop_label": shop_label,
        "unsettled_amount": None,
        "unsettled_count": 0,
        "currency": "MXN",
        "error": "",
    }
    try:
        client = open_client(shop_id)
        if hasattr(client, "ensure_ready"):
            client.ensure_ready()
        unsettled_total, _, currency, count = _sum_unsettled(client)
        out["unsettled_amount"] = round(unsettled_total, 4)
        out["unsettled_count"] = int(count or 0)
        out["currency"] = currency or "MXN"
    except Exception as exc:
        out["error"] = str(exc)
    return out


def fetch_unsettled_summary_all_shops(
    shops: list[tuple[str, str]],
    *,
    open_client: Callable[[str], Any],
) -> tuple[list[dict[str, Any]], int]:
    """全店未结算汇总（金额 + 笔数），50% 并发。"""
    workers = finance_export_worker_count(len(shops))
    order_index = {shop_id: idx for idx, (shop_id, _) in enumerate(shops)}
    results: list[dict[str, Any]] = []

    if len(shops) <= 1:
        for shop_id, shop_name in shops:
            results.append(
                _fetch_one_shop_unsettled_summary(
                    shop_id, shop_name, open_client=open_client
                )
            )
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [
                pool.submit(
                    _fetch_one_shop_unsettled_summary,
                    shop_id,
                    shop_name,
                    open_client=open_client,
                )
                for shop_id, shop_name in shops
            ]
            for fut in as_completed(futures):
                try:
                    results.append(fut.result())
                except Exception as exc:
                    results.append(
                        {
                            "shop_id": "",
                            "shop_label": "",
                            "unsettled_amount": None,
                            "unsettled_count": 0,
                            "currency": "MXN",
                            "error": str(exc),
                        }
                    )

    results.sort(key=lambda r: order_index.get(str(r.get("shop_id") or ""), 10**9))
    return results, workers


def _normalize_payment_export(row: dict[str, Any]) -> dict[str, Any]:
    norm = normalize_payment(row)
    status = str(norm.get("status") or "").strip().upper()
    create_fmt = _fmt_mx_datetime(norm.get("create_time"))
    processing_fmt = create_fmt if status in ("PROCESSING", "PAID") else ""
    paid_fmt = ""
    if status == "PAID":
        paid_fmt = _fmt_mx_datetime(norm.get("paid_time") or norm.get("create_time"))
    return {
        "payment_id": norm.get("payment_id") or "",
        "amount": norm.get("amount") or 0,
        "bank_account": norm.get("bank_account") or "",
        "status": _PAYMENT_STATUS_LABELS.get(status, status or "—"),
        "create_time": create_fmt,
        "processing_time": processing_fmt,
        "paid_time": paid_fmt,
    }


def fetch_all_unsettled_transactions(
    client: Any,
    *,
    max_pages: int = 250,
) -> tuple[list[dict[str, Any]], list[str], float, int]:
    """全量未结算交易（历史全部，不限日期）。"""
    warnings: list[str] = []
    first = client.get_unsettled_transactions(page_size=50, page_token="")
    data = first.get("data") or {}
    total_count = int(data.get("total_count") or 0)
    api_sum = round(_safe_float(data.get("sum_est_settlement_amount")), 4)

    rows = _paginate_finance(
        client,
        lambda tok: client.get_unsettled_transactions(page_size=50, page_token=tok),
        "transactions",
        "unsettled_transactions",
        max_pages=max_pages,
    )
    if total_count and len(rows) < total_count:
        warnings.append(
            f"未结算仅拉取 {len(rows)}/{total_count} 笔，请稍后重试或联系管理员提高翻页上限"
        )

    normalized = [normalize_unsettled_transaction(r) for r in rows if isinstance(r, dict)]
    normalized.sort(key=lambda r: r.get("order_create_time") or "")
    return normalized, warnings, api_sum, total_count or len(normalized)


def fetch_all_payments_in_range(
    client: Any,
    *,
    start: str,
    end: str,
    max_pages: int = 250,
) -> tuple[list[dict[str, Any]], list[str]]:
    """周期内全部付款历史（不限 status）。"""
    warnings: list[str] = []
    start_ts, end_ts = mexico_day_range_unix(start, end)
    rows = _paginate_finance(
        client,
        lambda tok: client.get_payments(
            page_size=50,
            page_token=tok,
            create_time_ge=start_ts,
            create_time_lt=end_ts,
        ),
        "payments",
        max_pages=max_pages,
    )
    if len(rows) >= max_pages * 50:
        warnings.append("付款历史可能未拉全（已达翻页上限），请缩小日期范围后重试")

    normalized = [_normalize_payment_export(r) for r in rows if isinstance(r, dict)]
    normalized.sort(key=lambda r: r.get("create_time") or "", reverse=True)
    return normalized, warnings


def build_finance_export_workbook_all_shops(
    *,
    start: str,
    end: str,
    unsettled_summary: list[dict[str, Any]],
    payment_rows: list[dict[str, Any]],
    exported_at: str,
):
    from openpyxl import Workbook

    wb = Workbook()

    ws_u = wb.active
    ws_u.title = "未结算"
    ws_u.append(["周期", f"{start} ~ {end}"])
    ws_u.append(["导出时间", exported_at])
    ws_u.append(
        [
            "说明",
            "已回款/待打款结算单为所选周期内口径；未结算为 Open API 实时快照（与财务页四宫格一致）",
        ]
    )
    ws_u.append([])
    ws_u.append([label for _, label in UNSETTLED_SUMMARY_COLUMNS])
    total_paid = 0.0
    total_unsettled = 0.0
    total_net = 0.0
    paid_ok = True
    unsettled_ok = True
    net_ok = True

    for row in unsettled_summary:
        ws_u.append([row.get(key) for key, _ in UNSETTLED_SUMMARY_COLUMNS])
        for val, acc in (
            (row.get("paid_out"), "paid"),
            (row.get("unsettled_amount"), "unsettled"),
            (row.get("net_earnings"), "net"),
        ):
            if val is None:
                if acc == "paid":
                    paid_ok = False
                elif acc == "unsettled":
                    unsettled_ok = False
                else:
                    net_ok = False
                continue
            try:
                f = float(val)
            except (TypeError, ValueError):
                if acc == "paid":
                    paid_ok = False
                elif acc == "unsettled":
                    unsettled_ok = False
                else:
                    net_ok = False
                continue
            if acc == "paid":
                total_paid += f
            elif acc == "unsettled":
                total_unsettled += f
            else:
                total_net += f

    ws_u.append([])
    total_cells: list[Any] = [
        "合计",
        round(total_paid, 4) if paid_ok else "—",
        round(total_unsettled, 4) if unsettled_ok else "—",
        round(total_net, 4) if net_ok else "—",
    ]
    while len(total_cells) < len(UNSETTLED_SUMMARY_COLUMNS):
        total_cells.append("")
    ws_u.append(total_cells)

    ws_p = wb.create_sheet("付款历史")
    ws_p.append(["周期", f"{start} ~ {end}"])
    ws_p.append(["导出时间", exported_at])
    ws_p.append(["笔数", len(payment_rows)])
    amt_sum = round(sum(float(r.get("amount") or 0) for r in payment_rows), 4)
    ws_p.append(["金额合计", amt_sum])
    ws_p.append([])
    ws_p.append([label for _, label in PAYMENT_MULTI_EXPORT_COLUMNS])
    for row in payment_rows:
        ws_p.append([row.get(key) for key, _ in PAYMENT_MULTI_EXPORT_COLUMNS])

    return wb


def finance_export_worker_count(shop_count: int) -> int:
    """批量导出并发数：店铺数的 50% 向上取整，至少 1。"""
    if shop_count <= 0:
        return 1
    return max(1, (shop_count + 1) // 2)


def _fetch_one_shop_finance_export(
    shop_id: str,
    shop_name: str,
    *,
    start: str,
    end: str,
    open_client: Callable[[str], Any],
) -> dict[str, Any]:
    """单店拉取未结算汇总 + 周期内付款（供线程池调用）。"""
    shop_label = _shop_display_label(shop_id, shop_name)
    out: dict[str, Any] = {
        "shop_id": shop_id,
        "shop_label": shop_label,
        "paid_out": None,
        "unsettled_amount": None,
        "net_earnings": None,
        "payment_rows": [],
        "warnings": [],
    }
    try:
        client = open_client(shop_id)
        if hasattr(client, "ensure_ready"):
            client.ensure_ready()
    except Exception as exc:
        out["warnings"].append(f"{shop_label}: Open API 不可用 — {exc}")
        return out

    try:
        unsettled_total, _, _currency, _count = _sum_unsettled(client)
        out["unsettled_amount"] = round(unsettled_total, 4)
    except Exception as exc:
        out["warnings"].append(f"{shop_label}: 未结算拉取失败 — {exc}")

    try:
        paid_out, net_earnings, metric_warnings = _fetch_shop_period_paid_and_net(
            client, start=start, end=end
        )
        out["paid_out"] = paid_out
        out["net_earnings"] = net_earnings
        for msg in metric_warnings:
            out["warnings"].append(f"{shop_label}: {msg}")
    except Exception as exc:
        out["warnings"].append(f"{shop_label}: 周期指标拉取失败 — {exc}")

    try:
        start_ts, end_ts = mexico_day_range_unix(start, end)
        _proc_total, _cur, _cnt, proc_warnings = _sum_processing(
            client, start_ts=start_ts, end_ts=end_ts, max_pages=2
        )
        for msg in proc_warnings:
            out["warnings"].append(f"{shop_label}: {msg}")
    except Exception as exc:
        out["warnings"].append(f"{shop_label}: 处理中付款探测失败 — {exc}")

    try:
        rows, p_warn = fetch_all_payments_in_range(client, start=start, end=end)
        for msg in p_warn:
            out["warnings"].append(f"{shop_label}: {msg}")
        for row in rows:
            row["shop_label"] = shop_label
            out["payment_rows"].append(row)
    except Exception as exc:
        out["warnings"].append(f"{shop_label}: 付款历史拉取失败 — {exc}")

    return out


def export_finance_excel_all_shops(
    shops: list[tuple[str, str]],
    *,
    start: str,
    end: str,
    open_client,
) -> tuple[Any, list[str], int]:
    """全店导出：未结算汇总表 + 周期内付款历史明细表（按店铺数 50% 并发）。"""
    warnings: list[str] = []
    workers = finance_export_worker_count(len(shops))
    order_index = {shop_id: idx for idx, (shop_id, _) in enumerate(shops)}
    shop_results: list[dict[str, Any]] = []

    if len(shops) <= 1:
        for shop_id, shop_name in shops:
            shop_results.append(
                _fetch_one_shop_finance_export(
                    shop_id,
                    shop_name,
                    start=start,
                    end=end,
                    open_client=open_client,
                )
            )
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [
                pool.submit(
                    _fetch_one_shop_finance_export,
                    shop_id,
                    shop_name,
                    start=start,
                    end=end,
                    open_client=open_client,
                )
                for shop_id, shop_name in shops
            ]
            for fut in as_completed(futures):
                try:
                    shop_results.append(fut.result())
                except Exception as exc:
                    warnings.append(f"店铺任务异常: {exc}")

    shop_results.sort(key=lambda r: order_index.get(str(r.get("shop_id") or ""), 10**9))

    unsettled_summary: list[dict[str, Any]] = []
    payment_rows: list[dict[str, Any]] = []
    for item in shop_results:
        warnings.extend(item.get("warnings") or [])
        shop_label = str(item.get("shop_label") or "")
        unsettled_summary.append(
            {
                "shop_label": shop_label,
                "paid_out": item.get("paid_out"),
                "unsettled_amount": item.get("unsettled_amount"),
                "net_earnings": item.get("net_earnings"),
                "error_info": _format_shop_export_error_info(
                    item.get("warnings"),
                    shop_label=shop_label,
                ),
            }
        )
        payment_rows.extend(item.get("payment_rows") or [])

    payment_rows.sort(
        key=lambda r: (str(r.get("shop_label") or ""), str(r.get("create_time") or "")),
        reverse=True,
    )
    exported_at = datetime.now(_MX).strftime("%Y-%m-%d %H:%M:%S")
    wb = build_finance_export_workbook_all_shops(
        start=start,
        end=end,
        unsettled_summary=unsettled_summary,
        payment_rows=payment_rows,
        exported_at=exported_at,
    )
    return wb, warnings, workers


# Open API 金额字段（与 SETTLEMENT_ORDER_EXPORT_COLUMNS 中金额列 key 一致）
_SETTLEMENT_AMOUNT_API_KEYS: tuple[str, ...] = (
    "settlement_amount",
    "net_sales_amount",
    "gross_sales_amount",
    "seller_discount_amount",
    "gross_sales_refund_amount",
    "shipping_cost_amount",
    "shipping_fee_amount",
    "customer_paid_shipping_fee_amount",
    "platform_shipping_fee_discount_amount",
    "return_shipping_fee_amount",
    "sales_tax_amount",
    "platform_commission_amount",
    "fee_amount",
    "transaction_fee_amount",
    "sales_tax_payment_amount",
    "isr_income_tax_amount",
    "iva_vat_amount",
    "pit_amount",
    "affiliate_commission_amount",
    "affiliate_commission_before_pit",
    "affiliate_partner_commission_amount",
    "affiliate_ads_commission_amount",
    "adjustment_amount",
    "customer_payment_amount",
    "customer_refund_amount",
    "seller_discount_refund_amount",
    "platform_discount_amount",
    "platform_discount_refund_amount",
    "shipping_cost_discount_amount",
    "customer_shipping_fee_offset_amount",
    "actual_return_shipping_fee_amount",
    "actual_shipping_fee_amount",
    "promo_shipping_incentive_amount",
    "refund_administration_fee_amount",
    "referral_fee_amount",
)

SETTLEMENT_ORDER_EXPORT_COLUMNS: list[tuple[str, str]] = [
    ("shop_label", "店铺"),
    ("statement_time", "结算日期"),
    ("statement_id", "结算单 ID"),
    ("payment_id", "付款 ID"),
    ("status_label", "状态"),
    ("currency", "货币"),
    ("type", "交易类型"),
    ("order_id", "订单ID/调整单ID"),
    ("sku_id", "SKU ID"),
    ("quantity", "数量"),
    ("product_name", "商品名称"),
    ("sku_name", "SKU 名称"),
    ("order_create_time", "订单创建日期"),
    ("order_delivered_time", "订单送达日期"),
    ("settlement_amount", "结算总金额"),
    ("net_sales_amount", "净商品销售额"),
    ("gross_sales_amount", "商品原价小计"),
    ("seller_discount_amount", "商家资助的折扣"),
    ("gross_sales_refund_amount", "商品退款"),
    ("shipping_cost_amount", "净运费"),
    ("shipping_fee_amount", "运费"),
    ("customer_paid_shipping_fee_amount", "客户支付的运费"),
    ("platform_shipping_fee_discount_amount", "TikTok Shop 承担的运费"),
    ("return_shipping_fee_amount", "退货运费"),
    ("sales_tax_amount", "税费"),
    ("platform_commission_amount", "平台佣金费"),
    ("fee_amount", "服务费"),
    ("sfp_service_fee", "SFP 服务费"),
    ("transaction_fee_amount", "每件成交商品的费用"),
    ("sales_tax_payment_amount", "税款"),
    ("isr_income_tax_amount", "ISR"),
    ("iva_vat_amount", "IVA"),
    ("pit_amount", "Cedular 税"),
    ("affiliate_commission_amount", "联盟佣金"),
    ("affiliate_commission_before_pit", "预计联盟佣金"),
    ("affiliate_partner_commission_amount", "支付给联盟服务商的佣金"),
    ("affiliate_ads_commission_amount", "支付给达人的店铺广告佣金"),
    ("affiliate_ads_partner_commission", "支付给联盟服务商的店铺广告佣金"),
    ("gmv_max_ad_fee", "GMV Max 广告费"),
    ("adjustment_amount", "调整金额"),
    ("adjustment_reason", "调整原因"),
    ("related_order_id", "相关订单 ID"),
    ("customer_payment_amount", "客户付款"),
    ("customer_refund_amount", "客户退款"),
    ("seller_co_funded_discount", "商家共同赞助优惠券折扣"),
    ("seller_co_funded_discount_refund", "商家共同赞助优惠券折扣退款"),
    ("platform_discount_amount", "平台折扣"),
    ("platform_co_funded_discount", "平台共同赞助优惠券折扣"),
    ("platform_co_funded_discount_refund", "平台共同赞助优惠券折扣退款"),
    ("customer_shipping_fee_before_discount", "客户实付运费（折扣前）"),
    ("shipping_cost_discount_amount", "商家运费折扣"),
    ("customer_shipping_fee_offset_amount", "客户享受的 TikTok Shop 运费折扣"),
    ("est_billed_weight", "预计包裹计费重量"),
    ("billed_weight", "计费包裹重量"),
    ("handover_method", "交接方式"),
    ("logistics_option", "物流选项"),
]

SETTLEMENT_EXPORT_LABEL_TO_KEY: dict[str, str] = {
    label: key for key, label in SETTLEMENT_ORDER_EXPORT_COLUMNS
}
SETTLEMENT_EXPORT_LABEL_TO_KEY.update(
    {
        "结算单ID": "statement_id",
        "结算时间": "statement_time",
        "订单/调整单ID": "order_id",
        "类型": "type",
        "结算金额": "settlement_amount",
        "币种": "currency",
    }
)


def _make_settlement_row_blank() -> dict[str, Any]:
    row: dict[str, Any] = {key: "" for key, _ in SETTLEMENT_ORDER_EXPORT_COLUMNS}
    for key in _SETTLEMENT_AMOUNT_API_KEYS:
        row[key] = 0
    return row


_SETTLEMENT_ROW_BLANK = _make_settlement_row_blank()


def _settlement_amounts_from_src(src: dict[str, Any]) -> dict[str, float]:
    out: dict[str, float] = {}
    for key in _SETTLEMENT_AMOUNT_API_KEYS:
        amt, _ = _money_field(src, key)
        out[key] = round(amt, 4)
    return out


def _settlement_empty_row_template(
    *,
    shop_label: str,
    stmt_id: str,
    stmt_time: Any,
    payment_id: str,
    payment_status: str,
    currency: str,
) -> dict[str, Any]:
    row = _SETTLEMENT_ROW_BLANK.copy()
    row["shop_label"] = shop_label
    row["statement_id"] = stmt_id
    row["statement_time"] = _fmt_mx_date_slash(stmt_time)
    row["payment_id"] = payment_id or "/"
    row["status_label"] = _settlement_status_label(payment_status, "")
    row["currency"] = currency or "MXN"
    return row


def _build_settlement_detail_row(
    tx: dict[str, Any],
    sku: dict[str, Any] | None,
    *,
    shop_label: str,
    stmt_id: str,
    stmt_time: Any,
    payment_id: str,
    payment_status: str,
    currency_default: str,
) -> dict[str, Any]:
    src = sku if sku is not None else tx
    amounts = _settlement_amounts_from_src(src)
    _, cur = _money_field(src, "settlement_amount")
    currency = cur or str(src.get("currency") or tx.get("currency") or currency_default or "MXN")

    order_id = str(tx.get("order_id") or "").strip()
    tx_id = _id_str(tx.get("id"))
    row_id = order_id or tx_id

    qty_raw = sku.get("quantity") if sku else tx.get("quantity")
    try:
        quantity = int(float(qty_raw)) if qty_raw is not None and str(qty_raw).strip() else ""
    except (TypeError, ValueError):
        quantity = ""

    row = _settlement_empty_row_template(
        shop_label=shop_label,
        stmt_id=stmt_id,
        stmt_time=stmt_time,
        payment_id=payment_id,
        payment_status=payment_status,
        currency=currency,
    )
    row.update(amounts)
    row["currency"] = currency
    row["type"] = _settlement_tx_type(tx)
    row["status_label"] = _settlement_status_label(
        payment_status,
        str(tx.get("status") or ""),
    )
    row["order_id"] = row_id
    row["sku_id"] = _id_str(sku.get("sku_id")) if sku else ""
    row["quantity"] = quantity
    row["product_name"] = str((sku or {}).get("product_name") or "").strip()
    row["sku_name"] = str((sku or {}).get("sku_name") or "").strip()
    create_ts = tx.get("order_create_time") or src.get("order_create_time")
    row["order_create_time"] = _fmt_mx_date_slash(create_ts)
    row["customer_shipping_fee_before_discount"] = amounts.get(
        "customer_paid_shipping_fee_amount", 0
    )
    return row


def _expand_statement_transactions_to_rows(
    tx_rows: list[dict[str, Any]],
    *,
    shop_label: str,
    stmt: dict[str, Any],
    stmt_id: str,
    stmt_time: Any,
) -> list[dict[str, Any]]:
    norm_stmt = normalize_statement(stmt)
    payment_id = str(norm_stmt.get("payment_id") or "").strip() or "/"
    payment_status = str(norm_stmt.get("payment_status") or "").strip()
    currency_default = str(norm_stmt.get("currency") or "MXN")

    out: list[dict[str, Any]] = []
    for tx in tx_rows:
        if not isinstance(tx, dict):
            continue
        skus = tx.get("sku_statement_transactions")
        if isinstance(skus, list) and skus:
            for sku in skus:
                if isinstance(sku, dict):
                    out.append(
                        _build_settlement_detail_row(
                            tx,
                            sku,
                            shop_label=shop_label,
                            stmt_id=stmt_id,
                            stmt_time=stmt_time,
                            payment_id=payment_id,
                            payment_status=payment_status,
                            currency_default=currency_default,
                        )
                    )
        else:
            out.append(
                _build_settlement_detail_row(
                    tx,
                    None,
                    shop_label=shop_label,
                    stmt_id=stmt_id,
                    stmt_time=stmt_time,
                    payment_id=payment_id,
                    payment_status=payment_status,
                    currency_default=currency_default,
                )
            )
    return out


def validate_settlement_export_range(start: str, end: str) -> str | None:
    """结算单导出日期：墨西哥日历日、同月、最短 1 天、结束不超过今日。"""
    if not start or not end:
        return "settle_start 与 settle_end 必填（墨西哥日历日）"
    try:
        s = date.fromisoformat(str(start).strip())
        e = date.fromisoformat(str(end).strip())
    except ValueError:
        return "日期格式须为 YYYY-MM-DD"
    today = datetime.now(_MX).date()
    if e > today:
        return f"结束日期不能超过墨西哥今日（{today.isoformat()}）"
    if s > e:
        return "开始日期不能晚于结束日期"
    if s.strftime("%Y-%m") != e.strftime("%Y-%m"):
        return "单次导出最多选择同一自然月内的区间"
    return None


def _statement_row_id(row: dict[str, Any]) -> str:
    return _id_str(row.get("id") or row.get("statement_id"))


def fetch_shop_settlement_order_rows(
    client: Any,
    *,
    shop_id: str,
    shop_name: str,
    settle_start: str,
    settle_end: str,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
    max_statement_pages: int = 120,
    max_tx_pages: int = 80,
) -> tuple[list[dict[str, Any]], list[str], int]:
    """单店：按结算时间拉 statements → statement_transactions。"""
    warnings: list[str] = []
    shop_label = _shop_display_label(shop_id, shop_name)
    start_ts, end_ts = mexico_day_range_unix(settle_start, settle_end)
    statement_rows = _paginate_finance(
        client,
        lambda tok: client.get_statements(
            page_size=50,
            page_token=tok,
            statement_time_ge=start_ts,
            statement_time_lt=end_ts,
        ),
        "statements",
        max_pages=max_statement_pages,
        should_cancel=should_cancel,
    )
    out: list[dict[str, Any]] = []
    total_stmts = len(statement_rows)
    for idx, stmt in enumerate(statement_rows, start=1):
        if should_cancel and should_cancel():
            warnings.append(f"{shop_label}: 已取消")
            break
        if not isinstance(stmt, dict):
            continue
        stmt_id = _statement_row_id(stmt)
        if not stmt_id:
            warnings.append(f"{shop_label}: 跳过无 ID 结算单")
            continue
        stmt_time = stmt.get("statement_time")
        tx_rows = _paginate_finance(
            client,
            lambda tok, sid=stmt_id: client.get_statement_transactions(
                sid,
                page_size=50,
                page_token=tok,
            ),
            "statement_transactions",
            "transactions",
            max_pages=max_tx_pages,
            should_cancel=should_cancel,
        )
        if should_cancel and should_cancel():
            warnings.append(f"{shop_label}: 已取消")
            break
        if not tx_rows:
            norm_stmt = normalize_statement(stmt)
            summary = _settlement_empty_row_template(
                shop_label=shop_label,
                stmt_id=stmt_id,
                stmt_time=stmt_time,
                payment_id=str(norm_stmt.get("payment_id") or "").strip() or "/",
                payment_status=str(norm_stmt.get("payment_status") or "").strip(),
                currency=str(norm_stmt.get("currency") or "MXN"),
            )
            summary["type"] = "结算单汇总"
            summary["settlement_amount"] = float(norm_stmt.get("settlement_amount") or 0)
            out.append(summary)
        else:
            out.extend(
                _expand_statement_transactions_to_rows(
                    tx_rows,
                    shop_label=shop_label,
                    stmt=stmt,
                    stmt_id=stmt_id,
                    stmt_time=stmt_time,
                )
            )
        if on_progress:
            on_progress(
                {
                    "shop_id": shop_id,
                    "done_statements": idx,
                    "total_statements": total_stmts,
                }
            )
    out.sort(
        key=lambda r: (
            str(r.get("shop_label") or ""),
            str(r.get("statement_time") or ""),
            str(r.get("order_create_time") or ""),
            str(r.get("order_id") or ""),
            str(r.get("sku_id") or ""),
        )
    )
    return out, warnings, total_stmts


def build_settlement_orders_workbook(
    *,
    settle_start: str,
    settle_end: str,
    rows: list[dict[str, Any]],
    exported_at: str,
    scope_label: str,
):
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "结算单按订单"
    ws.append(["结算区间", f"{settle_start} ~ {settle_end}"])
    ws.append(["导出时间", exported_at])
    ws.append(["范围", scope_label])
    ws.append(["行数", len(rows)])
    total_amt = round(
        sum(float(r.get("settlement_amount") or 0) for r in rows),
        4,
    )
    ws.append(["金额合计", total_amt])
    ws.append([])
    ws.append([label for _, label in SETTLEMENT_ORDER_EXPORT_COLUMNS])
    for row in rows:
        ws.append([row.get(key) for key, _ in SETTLEMENT_ORDER_EXPORT_COLUMNS])
    return wb


def read_settlement_orders_workbook_preview(
    path: Any,
    *,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    """从已导出 Excel 读取明细分页（跳过元数据行）。"""
    from openpyxl import load_workbook

    page = max(int(page or 1), 1)
    page_size = min(max(int(page_size or 20), 1), 100)
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb.active
        rows_iter = ws.iter_rows(values_only=True)
        meta: dict[str, Any] = {}
        header: list[str] = []
        data_rows: list[list[Any]] = []
        header_found = False
        for row in rows_iter:
            cells = [("" if c is None else c) for c in row]
            if not header_found:
                if len(cells) >= 2 and cells[0] == "结算区间":
                    meta["range"] = str(cells[1])
                elif len(cells) >= 2 and cells[0] == "导出时间":
                    meta["exported_at"] = str(cells[1])
                elif len(cells) >= 2 and cells[0] == "范围":
                    meta["scope"] = str(cells[1])
                elif len(cells) >= 2 and cells[0] == "行数":
                    try:
                        meta["row_count"] = int(float(cells[1]))
                    except (TypeError, ValueError):
                        meta["row_count"] = 0
                elif len(cells) >= 2 and cells[0] == "金额合计":
                    try:
                        meta["total_amount"] = float(cells[1])
                    except (TypeError, ValueError):
                        meta["total_amount"] = 0
                elif cells and (
                    cells[0] == "店铺"
                    or cells[0] == "结算日期"
                    or str(cells[0]).strip() == "结算单 ID"
                ):
                    header = [str(c).strip() for c in cells]
                    header_found = True
                continue
            if header_found:
                data_rows.append(cells)
        total = len(data_rows)
        start_i = (page - 1) * page_size
        end_i = start_i + page_size
        slice_rows = data_rows[start_i:end_i]
        items: list[dict[str, Any]] = []
        for cells in slice_rows:
            item: dict[str, Any] = {}
            for i, label in enumerate(header):
                if i >= len(cells):
                    break
                key = SETTLEMENT_EXPORT_LABEL_TO_KEY.get(label)
                if key:
                    item[key] = cells[i]
            items.append(item)
        return {
            "meta": meta,
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "has_more": end_i < total,
        }
    finally:
        wb.close()


def run_settlement_export_for_shops(
    shops: list[tuple[str, str]],
    *,
    settle_start: str,
    settle_end: str,
    open_client: Callable[[str], Any],
    on_shop_start: Callable[[str], None] | None = None,
    on_shop_progress: Callable[[dict[str, Any]], None] | None = None,
    on_shop_done: Callable[[dict[str, Any]], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> tuple[list[dict[str, Any]], list[str], int, int]:
    """多店结算单按订单导出（50% 店铺并发）。"""
    warnings: list[str] = []
    workers = finance_export_worker_count(len(shops))
    order_index = {shop_id: idx for idx, (shop_id, _) in enumerate(shops)}
    shop_results: list[dict[str, Any]] = []
    total_statements = 0

    def _one(shop_id: str, shop_name: str) -> dict[str, Any]:
        if should_cancel and should_cancel():
            return {
                "shop_id": shop_id,
                "ok": False,
                "rows": [],
                "warnings": ["已取消"],
                "statement_count": 0,
            }
        if on_shop_start:
            on_shop_start(shop_id)
        try:
            client = open_client(shop_id)
            if hasattr(client, "ensure_ready"):
                client.ensure_ready()

            def _prog(ev: dict[str, Any]) -> None:
                if on_shop_progress:
                    on_shop_progress({**ev, "shop_id": shop_id})

            rows, w, stmt_count = fetch_shop_settlement_order_rows(
                client,
                shop_id=shop_id,
                shop_name=shop_name,
                settle_start=settle_start,
                settle_end=settle_end,
                on_progress=_prog,
                should_cancel=should_cancel,
            )
            cancelled = bool(should_cancel and should_cancel())
            return {
                "shop_id": shop_id,
                "shop_label": _shop_display_label(shop_id, shop_name),
                "ok": not cancelled,
                "cancelled": cancelled,
                "rows": rows if not cancelled else [],
                "warnings": w,
                "statement_count": stmt_count,
            }
        except Exception as exc:
            return {
                "shop_id": shop_id,
                "shop_label": _shop_display_label(shop_id, shop_name),
                "ok": False,
                "rows": [],
                "warnings": [str(exc)],
                "statement_count": 0,
            }

    if len(shops) <= 1:
        for shop_id, shop_name in shops:
            if should_cancel and should_cancel():
                break
            shop_results.append(_one(shop_id, shop_name))
            if should_cancel and should_cancel():
                break
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {
                pool.submit(_one, shop_id, shop_name): shop_id
                for shop_id, shop_name in shops
            }
            for fut in as_completed(futures):
                if should_cancel and should_cancel():
                    break
                try:
                    shop_results.append(fut.result())
                except Exception as exc:
                    shop_results.append(
                        {
                            "shop_id": futures.get(fut, ""),
                            "ok": False,
                            "rows": [],
                            "warnings": [str(exc)],
                            "statement_count": 0,
                        }
                    )

    shop_results.sort(key=lambda r: order_index.get(str(r.get("shop_id") or ""), 10**9))
    all_rows: list[dict[str, Any]] = []
    cancelled = bool(should_cancel and should_cancel())
    for item in shop_results:
        label = str(item.get("shop_label") or item.get("shop_id") or "")
        for msg in item.get("warnings") or []:
            warnings.append(f"{label}: {msg}")
        total_statements += int(item.get("statement_count") or 0)
        if item.get("ok") and not item.get("cancelled"):
            all_rows.extend(item.get("rows") or [])
        if on_shop_done:
            on_shop_done(item)
        if item.get("cancelled"):
            cancelled = True

    all_rows.sort(
        key=lambda r: (
            str(r.get("shop_label") or ""),
            str(r.get("statement_time") or ""),
            str(r.get("order_create_time") or ""),
        )
    )
    if cancelled:
        warnings.append("导出已取消")
    return all_rows, warnings, workers, total_statements
