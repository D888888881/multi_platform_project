"""经营概览 · 价格调整 API。"""

from __future__ import annotations

import json

from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods

from accounts.authz import (
    is_finance,
    is_super_admin,
    require_login,
    require_super_or_finance,
    shop_allowed,
    visible_shop_ids,
)

from .responses import fail, ok


def _shop_scope(request) -> list[str] | None:
    ids = visible_shop_ids(request.user)
    if ids is None:
        return None
    return [str(x).strip() for x in ids if str(x or "").strip()]


def _parse_body(request) -> dict:
    try:
        raw = request.body.decode("utf-8") if request.body else "{}"
        data = json.loads(raw or "{}")
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


@require_GET
@require_login
def price_adjust_skus(request):
    """本地 SKU 列表（含链接数 / 限价）。"""
    try:
        from . import tiktok_bridge  # noqa: F401
        from pricing.manual_adjust import list_adjust_skus

        try:
            page = max(int(request.GET.get("page") or 1), 1)
        except ValueError:
            return fail("page must be an integer", status=400)
        try:
            page_size = min(max(int(request.GET.get("page_size") or 30), 1), 100)
        except ValueError:
            return fail("page_size must be an integer", status=400)

        data = list_adjust_skus(
            q=(request.GET.get("q") or "").strip(),
            shop_ids=_shop_scope(request),
            page=page,
            page_size=page_size,
        )
        return ok(data)
    except Exception as exc:
        return fail(f"加载调价 SKU 失败: {exc}", status=500)


@require_GET
@require_login
def price_adjust_listings(request):
    """某本地 SKU 的在售链接明细（默认读现价缓存）。"""
    try:
        from . import tiktok_bridge  # noqa: F401
        from pricing.manual_adjust import list_adjust_listings

        sku = (request.GET.get("local_sku") or request.GET.get("sku") or "").strip()
        if not sku:
            return fail("local_sku 必填", status=400)
        live_raw = (request.GET.get("fetch_live_price") or "0").strip().lower()
        fetch_live = live_raw in {"1", "true", "yes", "on"}
        data = list_adjust_listings(
            sku,
            shop_ids=_shop_scope(request),
            fetch_live_price=fetch_live,
        )
        return ok(data)
    except Exception as exc:
        return fail(f"加载链接失败: {exc}", status=500)


@csrf_exempt
@require_http_methods(["POST"])
@require_login
def price_adjust_refresh_prices(request):
    """手动加载/刷新某本地 SKU 下全部链接现价并写入缓存。"""
    try:
        from . import tiktok_bridge  # noqa: F401
        from pricing.manual_adjust import refresh_prices_for_local_sku

        body = _parse_body(request)
        sku = str(
            body.get("local_sku") or body.get("sku") or request.GET.get("local_sku") or ""
        ).strip()
        if not sku:
            return fail("local_sku 必填", status=400)
        data = refresh_prices_for_local_sku(sku, shop_ids=_shop_scope(request))
        return ok(data)
    except Exception as exc:
        return fail(f"加载现价失败: {exc}", status=500)


@csrf_exempt
@require_http_methods(["POST"])
@require_login
def price_adjust_preview(request):
    """预览改价（目标价 / 涨跌% / 加减金额）。"""
    try:
        from . import tiktok_bridge  # noqa: F401
        from pricing.manual_adjust import preview_adjust

        body = _parse_body(request)
        targets = body.get("targets") or body.get("items") or []
        if not isinstance(targets, list):
            return fail("targets 须为数组", status=400)

        # 店铺权限校验
        scope = _shop_scope(request)
        filtered = []
        for t in targets:
            if not isinstance(t, dict):
                continue
            sid = str(t.get("shop_id") or "").strip()
            if not sid:
                continue
            if not shop_allowed(request.user, sid):
                return fail(f"无权操作店铺 {sid}", status=403)
            if scope is not None and sid not in set(scope):
                continue
            filtered.append(t)

        mode = str(body.get("mode") or "absolute").strip()
        try:
            value = float(body.get("value"))
        except (TypeError, ValueError):
            return fail("value 须为数字", status=400)

        allow_below = bool(body.get("allow_below_limit"))
        # 低于限价放行仅超管/财务
        if allow_below and not (
            is_super_admin(request.user) or is_finance(request.user)
        ):
            return fail("无权允许低于限价改价", status=403)

        variant_scope = str(
            body.get("variant_scope") or body.get("scope") or "sku"
        ).strip()
        data = preview_adjust(
            filtered,
            mode=mode,
            value=value,
            allow_below_limit=allow_below,
            variant_scope=variant_scope,
        )
        return ok(data)
    except Exception as exc:
        return fail(f"预览失败: {exc}", status=500)


@csrf_exempt
@require_http_methods(["POST"])
@require_super_or_finance
def price_adjust_execute(request):
    """确认执行改价（超管/财务）。"""
    try:
        from . import tiktok_bridge  # noqa: F401
        from pricing.manual_adjust import execute_adjust

        body = _parse_body(request)
        items = body.get("items") or body.get("targets") or []
        if not isinstance(items, list) or not items:
            return fail("items 不能为空", status=400)

        for t in items:
            if not isinstance(t, dict):
                continue
            sid = str(t.get("shop_id") or "").strip()
            if sid and not shop_allowed(request.user, sid):
                return fail(f"无权操作店铺 {sid}", status=403)

        allow_below = bool(body.get("allow_below_limit"))
        # dry_run / sync_promotion 以门户配置为准；仅当请求显式传入才覆盖
        dry_flag = None if "dry_run" not in body else bool(body.get("dry_run"))
        sync_flag = (
            None if "sync_promotion" not in body else bool(body.get("sync_promotion"))
        )

        data = execute_adjust(
            items,
            dry_run=dry_flag,
            sync_promotion=sync_flag,
            allow_below_limit=allow_below,
        )
        return ok(data)
    except Exception as exc:
        return fail(f"执行改价失败: {exc}", status=500)


@require_GET
@require_super_or_finance
def price_adjust_rules(_request):
    """读取调价运行配置（超管/财务）。"""
    try:
        from . import tiktok_bridge  # noqa: F401
        from pricing.rule_settings import public_payload

        return ok(public_payload())
    except Exception as exc:
        return fail(f"读取调价配置失败: {exc}", status=500)


@csrf_exempt
@require_http_methods(["PUT", "POST"])
@require_super_or_finance
def price_adjust_rules_update(request):
    """保存调价运行配置（超管/财务），立即生效。"""
    body = _parse_body(request)
    values = body.get("values") if isinstance(body.get("values"), dict) else body
    if not isinstance(values, dict):
        return fail("values 必须是对象", status=400)

    note = str(body.get("note") or "")
    profile = getattr(request.user, "operator_profile", None)
    updated_by = (
        (profile.display_name if profile and profile.display_name else "")
        or request.user.username
    )

    try:
        from . import tiktok_bridge  # noqa: F401
        from pricing.rule_settings import public_payload, save_values

        save_values(values, updated_by=updated_by, note=note)
        return ok(public_payload())
    except ValueError as exc:
        return fail(str(exc), status=400)
    except Exception as exc:
        return fail(f"保存调价配置失败: {exc}", status=500)
