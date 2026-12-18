"""TikTok 订单信息 / 订单详情 API。"""

from __future__ import annotations

from io import BytesIO

from django.http import HttpResponse
from django.views.decorators.http import require_GET

from accounts.authz import require_login, shop_allowed, visible_shop_ids

from .responses import fail, ok


def _shop_scope(request) -> list[str] | None:
    """None = 全部可见；list = 限定店铺。"""
    ids = visible_shop_ids(request.user)
    if ids is None:
        return None
    return [str(x).strip() for x in ids if str(x or "").strip()]


def _resolve_shop_ids(request):
    """
    解析请求中的 shop_id / shop_ids。
    成功返回 list[str] | None；失败返回 fail Response。
    """
    scope = _shop_scope(request)
    raw_multi = (request.GET.get("shop_ids") or "").strip()
    raw_one = (request.GET.get("shop_id") or "").strip()

    requested: list[str] = []
    if raw_multi:
        for part in raw_multi.replace("，", ",").split(","):
            s = part.strip()
            if s:
                requested.append(s)
    elif raw_one:
        requested.append(raw_one)

    if requested:
        for sid in requested:
            if not shop_allowed(request.user, sid):
                return fail("无权查看该店铺", status=403)
        if scope is not None:
            allowed = set(scope)
            requested = [s for s in requested if s in allowed]
            if not requested:
                return fail("无权查看该店铺", status=403)
        return requested

    return scope


def _apply_operator_filter(shop_ids, request):
    """
    按运营用户收窄店铺范围。
    成功返回 list[str] | None；失败返回 fail Response。
    """
    raw = (request.GET.get("operator_user_id") or "").strip()
    if not raw:
        return shop_ids
    try:
        uid = int(raw)
    except ValueError:
        return fail("operator_user_id must be an integer", status=400)

    from oversell.order_portal.service import apply_operator_shop_scope

    return apply_operator_shop_scope(shop_ids, uid)


def _common_filters(request) -> dict:
    return {
        "start": (request.GET.get("start") or "").strip(),
        "end": (request.GET.get("end") or "").strip(),
        "q": (request.GET.get("q") or "").strip(),
        "status": (request.GET.get("status") or "").strip(),
        "langex_pack_state": (request.GET.get("langex_pack_state") or "").strip(),
        "price_limit_status": (request.GET.get("price_limit_status") or "").strip(),
        # 空 = 默认仅正常订单；__all__ = 含寄样品
        "order_type": (request.GET.get("order_type") or "").strip(),
    }


@require_GET
@require_login
def orders_list(request):
    try:
        from . import tiktok_bridge  # noqa: F401
        from oversell.order_portal.service import list_orders

        resolved = _resolve_shop_ids(request)
        if hasattr(resolved, "status_code"):
            return resolved
        scoped = _apply_operator_filter(resolved, request)
        if hasattr(scoped, "status_code"):
            return scoped
        shop_ids = scoped

        try:
            page = max(int(request.GET.get("page") or 1), 1)
        except ValueError:
            return fail("page must be an integer", status=400)
        try:
            page_size = min(max(int(request.GET.get("page_size") or 25), 1), 100)
        except ValueError:
            return fail("page_size must be an integer", status=400)

        filters = _common_filters(request)
        data = list_orders(
            shop_ids=shop_ids,
            page=page,
            page_size=page_size,
            **filters,
        )
        return ok(data)
    except Exception as exc:
        return fail(f"加载订单列表失败: {exc}", status=500)


@require_GET
@require_login
def orders_summary(request):
    try:
        from . import tiktok_bridge  # noqa: F401
        from oversell.order_portal.service import summarize_orders

        resolved = _resolve_shop_ids(request)
        if hasattr(resolved, "status_code"):
            return resolved
        scoped = _apply_operator_filter(resolved, request)
        if hasattr(scoped, "status_code"):
            return scoped
        shop_ids = scoped
        filters = _common_filters(request)
        data = summarize_orders(shop_ids=shop_ids, **filters)
        return ok(data)
    except Exception as exc:
        return fail(f"加载订单合计失败: {exc}", status=500)


@require_GET
@require_login
def orders_export(request):
    """按日期区间导出订单信息 Excel（沿用当前筛选）。"""
    try:
        from . import tiktok_bridge  # noqa: F401
        from oversell.order_portal.service import export_orders_workbook

        resolved = _resolve_shop_ids(request)
        if hasattr(resolved, "status_code"):
            return resolved
        scoped = _apply_operator_filter(resolved, request)
        if hasattr(scoped, "status_code"):
            return scoped
        shop_ids = scoped
        filters = _common_filters(request)
        if not filters["start"] or not filters["end"]:
            return fail("导出必须指定开始与结束日期", status=400)

        try:
            wb, meta = export_orders_workbook(shop_ids=shop_ids, **filters)
        except ValueError as exc:
            return fail(str(exc), status=400)

        buf = BytesIO()
        wb.save(buf)
        buf.seek(0)
        filename = meta.get("filename") or "orders.xlsx"
        resp = HttpResponse(
            buf.getvalue(),
            content_type=(
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            ),
        )
        resp["Content-Disposition"] = f'attachment; filename="{filename}"'
        resp["X-Export-Count"] = str(meta.get("count") or 0)
        resp["X-Export-Total"] = str(meta.get("total") or 0)
        resp["X-Export-Truncated"] = "1" if meta.get("truncated") else "0"
        return resp
    except Exception as exc:
        return fail(f"导出订单失败: {exc}", status=500)


@require_GET
@require_login
def orders_detail(request):
    try:
        from . import tiktok_bridge  # noqa: F401
        from oversell.order_portal.service import build_order_detail

        shop_id = (request.GET.get("shop_id") or "").strip()
        order_id = (request.GET.get("order_id") or "").strip()
        if not shop_id or not order_id:
            return fail("shop_id 与 order_id 必填", status=400)
        if not shop_allowed(request.user, shop_id):
            return fail("无权查看该店铺", status=403)

        data = build_order_detail(shop_id, order_id)
        if data is None:
            return fail("订单不存在", status=404)
        return ok(data)
    except Exception as exc:
        return fail(f"加载订单详情失败: {exc}", status=500)
