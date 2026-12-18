"""限价管理 API。"""

from __future__ import annotations

import csv
import io
import json

from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods

from accounts.authz import require_login, require_super_or_finance, visible_shop_ids

from .responses import fail, ok


def _shop_scope(request) -> list[str] | None:
    ids = visible_shop_ids(request.user)
    if ids is None:
        return None
    return [str(x).strip() for x in ids if str(x or "").strip()]


def _parse_sku_list(raw: str) -> list[str]:
    text = (raw or "").replace("，", ",").replace(";", "\n").replace("；", "\n")
    parts: list[str] = []
    for line in text.splitlines():
        for chunk in line.split(","):
            s = chunk.strip()
            if s:
                parts.append(s)
    # 去重保序
    seen: set[str] = set()
    out: list[str] = []
    for s in parts:
        if s in seen:
            continue
        seen.add(s)
        out.append(s)
    return out[:500]


@require_GET
@require_login
def selling_price_list(request):
    try:
        from . import tiktok_bridge  # noqa: F401
        from oversell.selling_price.service import list_board

        skus = _parse_sku_list(request.GET.get("skus") or "")
        page = int(request.GET.get("page") or 1)
        page_size = int(request.GET.get("page_size") or 20)
        data = list_board(
            q=(request.GET.get("q") or "").strip(),
            skus=skus or None,
            project_group=(request.GET.get("project_group") or "").strip(),
            product_tag=(request.GET.get("product_tag") or "").strip(),
            status=(request.GET.get("status") or "").strip(),
            has_price=(request.GET.get("has_price") or "").strip(),
            has_low=(request.GET.get("has_low") or "").strip(),
            has_high=(request.GET.get("has_high") or "").strip(),
            arrival_soon=(request.GET.get("arrival_soon") or "").strip(),
            page=page,
            page_size=page_size,
            shop_ids=_shop_scope(request),
        )
        return ok(data)
    except Exception as exc:
        return fail(f"加载限价列表失败: {exc}", status=500)


@require_GET
@require_login
def selling_price_shops(request):
    """上架店铺弹窗：已上架 + 未上架。"""
    try:
        from . import tiktok_bridge  # noqa: F401
        from oversell.selling_price.service import get_shop_listing_modal

        sku = (request.GET.get("local_sku") or request.GET.get("sku") or "").strip()
        if not sku:
            return fail("local_sku required", status=400)
        team = (request.GET.get("team") or "").strip()
        data = get_shop_listing_modal(
            sku,
            team=team,
            allowed_shop_ids=_shop_scope(request),
        )
        if not data.get("ok", True) and data.get("error"):
            return fail(str(data.get("error")), status=400, data=data)
        return ok(data)
    except Exception as exc:
        return fail(f"加载上架店铺失败: {exc}", status=500)


@csrf_exempt
@require_http_methods(["POST"])
@require_login
@require_super_or_finance
def selling_price_update(request):
    """编辑限价 / 名称 / 标签等主数据。"""
    try:
        from . import tiktok_bridge  # noqa: F401
        from oversell.selling_price.service import update_sku_price_info

        try:
            body = json.loads(request.body.decode("utf-8") or "{}")
        except Exception:
            return fail("invalid json", status=400)
        sku = str(body.get("local_sku") or body.get("sku") or "").strip()
        if not sku:
            return fail("local_sku required", status=400)

        def _opt_float(key: str):
            if key not in body or body.get(key) is None or body.get(key) == "":
                return None
            return float(body.get(key))

        def _opt_str(key: str):
            if key not in body:
                return None
            return str(body.get(key) if body.get(key) is not None else "")

        user = getattr(request.user, "username", "") or "portal"
        data = update_sku_price_info(
            local_sku=sku,
            selling_price_mxn=_opt_float("selling_price_mxn"),
            product_name=_opt_str("product_name"),
            project_group=_opt_str("project_group"),
            product_tag=_opt_str("product_tag"),
            spu=_opt_str("spu"),
            spu_name=_opt_str("spu_name"),
            new_local_sku=_opt_str("new_local_sku"),
            updated_by=user,
        )
        return ok(data)
    except ValueError as exc:
        return fail(str(exc), status=400)
    except Exception as exc:
        return fail(f"保存失败: {exc}", status=500)


@require_GET
@require_login
def selling_price_image(request, item_id: int):
    """产品图（登录可读，避免毛利配置管理员权限挡住限价页缩略图）。"""
    import mimetypes
    from pathlib import Path

    from django.conf import settings
    from django.http import FileResponse, Http404

    from oversell_app.models import PurchaseHeadwayCost

    obj = PurchaseHeadwayCost.objects.filter(pk=int(item_id)).first()
    if obj is None:
        raise Http404("not found")
    rel = str(getattr(obj, "image_file", "") or "").strip()
    if not rel:
        raise Http404("no image")
    path = Path(settings.MEDIA_ROOT) / rel.replace("\\", "/")
    if not path.is_file():
        raise Http404("file missing")
    content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    resp = FileResponse(path.open("rb"), content_type=content_type)
    # 换图后最多 5 分钟内生效，避免浏览器长期缓存旧图
    resp["Cache-Control"] = "private, max-age=300"
    return resp


@csrf_exempt
@require_http_methods(["POST"])
@require_login
@require_super_or_finance
def selling_price_upload_image(request):
    """编辑弹窗上传产品图：multipart file + local_sku。"""
    try:
        from . import tiktok_bridge  # noqa: F401
        from oversell.selling_price.service import upload_sku_image

        sku = (request.POST.get("local_sku") or request.POST.get("sku") or "").strip()
        f = request.FILES.get("file") or request.FILES.get("image")
        if not sku:
            return fail("local_sku required", status=400)
        if not f:
            return fail("缺少图片文件", status=400)
        raw = f.read()
        user = getattr(request.user, "username", "") or "portal"
        data = upload_sku_image(
            local_sku=sku,
            file_bytes=raw,
            filename=getattr(f, "name", "") or "upload.jpg",
            updated_by=user,
        )
        return ok(data)
    except ValueError as exc:
        return fail(str(exc), status=400)
    except Exception as exc:
        return fail(f"上传图片失败: {exc}", status=500)


@require_GET
@require_login
def selling_price_links(request):
    try:
        from . import tiktok_bridge  # noqa: F401
        from oversell.selling_price.service import get_price_links

        sku = (request.GET.get("local_sku") or request.GET.get("sku") or "").strip()
        if not sku:
            return fail("local_sku required", status=400)
        side = (request.GET.get("side") or "low").strip()
        start = (request.GET.get("start") or "").strip()[:10]
        end = (request.GET.get("end") or "").strip()[:10]
        try:
            page = int(request.GET.get("page") or 1)
        except (TypeError, ValueError):
            page = 1
        try:
            page_size = int(request.GET.get("page_size") or 50)
        except (TypeError, ValueError):
            page_size = 50
        data = get_price_links(
            sku,
            side=side,
            shop_ids=_shop_scope(request),
            start=start,
            end=end,
            page=page,
            page_size=page_size,
        )
        return ok(data)
    except Exception as exc:
        return fail(f"加载链接对比失败: {exc}", status=500)


@require_GET
@require_login
def selling_price_sync_status(request):
    try:
        from . import tiktok_bridge  # noqa: F401
        from oversell.selling_price.service import sync_status_payload

        return ok(sync_status_payload())
    except Exception as exc:
        return fail(f"读取同步状态失败: {exc}", status=500)


@require_GET
@require_login
def selling_price_alerts(request):
    try:
        from . import tiktok_bridge  # noqa: F401
        from oversell.selling_price.service import list_alerts

        return ok(list_alerts())
    except Exception as exc:
        return fail(f"加载提醒失败: {exc}", status=500)


@csrf_exempt
@require_http_methods(["POST"])
@require_login
@require_super_or_finance
def selling_price_sync(request):
    """手动同步飞书定价表 + 物流表。"""
    try:
        from . import tiktok_bridge  # noqa: F401
        from oversell.selling_price.sync import sync_all

        body = {}
        if request.body:
            try:
                body = json.loads(request.body.decode("utf-8") or "{}")
            except Exception:
                body = {}
        which = str(body.get("which") or "all").strip().lower()
        user = getattr(request.user, "username", "") or "portal"
        if which == "price":
            from oversell.selling_price.sync import sync_price_from_feishu

            result = {"price": sync_price_from_feishu(updated_by=user), "logistics": None}
            result["ok"] = bool(result["price"].get("ok"))
        elif which == "logistics":
            from oversell.selling_price.sync import sync_logistics_from_feishu

            result = {"price": None, "logistics": sync_logistics_from_feishu()}
            result["ok"] = bool(result["logistics"].get("ok"))
        else:
            result = sync_all(updated_by=user)
        return ok(result)
    except Exception as exc:
        return fail(f"同步失败: {exc}", status=500)


@csrf_exempt
@require_http_methods(["POST"])
@require_login
@require_super_or_finance
def selling_price_upload(request):
    """
    上传 Excel（.xlsx）或 CSV 作为飞书替代源。
    multipart: file + kind=price|logistics
    或 JSON: {kind, rows: [[...], ...]}
    """
    try:
        from . import tiktok_bridge  # noqa: F401
        from oversell.selling_price.util import workbook_to_rows

        kind = (request.POST.get("kind") or "").strip().lower()
        rows: list[list] = []
        if request.FILES.get("file"):
            kind = kind or (request.POST.get("kind") or "price")
            f = request.FILES["file"]
            raw = f.read()
            rows = workbook_to_rows(raw, filename=getattr(f, "name", "") or "")
            if not rows:
                return fail("表格为空或无法解析", status=400)
        else:
            try:
                body = json.loads(request.body.decode("utf-8") or "{}")
            except Exception:
                return fail("invalid json or missing file", status=400)
            kind = str(body.get("kind") or "price").strip().lower()
            rows = body.get("rows") or []
            if not isinstance(rows, list):
                return fail("rows must be a 2D array", status=400)

        user = getattr(request.user, "username", "") or "upload"
        if kind == "logistics":
            from oversell.selling_price.sync import sync_logistics_from_rows

            result = sync_logistics_from_rows(rows)
        else:
            from oversell.selling_price.sync import sync_price_from_rows

            result = sync_price_from_rows(rows, updated_by=user)
        if not result.get("ok"):
            return fail(result.get("error") or "上传解析失败", status=400, data=result)
        return ok(result)
    except Exception as exc:
        return fail(f"上传失败: {exc}", status=500)


@require_GET
@require_login
def selling_price_export(request):
    """导出当前筛选（CSV 文本放在 JSON 里，前端下载）。"""
    try:
        import csv as csv_mod

        from . import tiktok_bridge  # noqa: F401
        from oversell.selling_price.service import list_board

        skus = _parse_sku_list(request.GET.get("skus") or "")
        data = list_board(
            q=(request.GET.get("q") or "").strip(),
            skus=skus or None,
            project_group=(request.GET.get("project_group") or "").strip(),
            product_tag=(request.GET.get("product_tag") or "").strip(),
            status=(request.GET.get("status") or "").strip(),
            has_price=(request.GET.get("has_price") or "").strip(),
            has_low=(request.GET.get("has_low") or "").strip(),
            has_high=(request.GET.get("has_high") or "").strip(),
            arrival_soon=(request.GET.get("arrival_soon") or "").strip(),
            page=1,
            page_size=5000,
            shop_ids=_shop_scope(request),
        )
        buf = io.StringIO()
        w = csv_mod.writer(buf)
        w.writerow(
            [
                "local_sku",
                "product_name",
                "project_group",
                "product_tag",
                "spu",
                "pack_info",
                "selling_price_mxn",
                "pre_sale_price_mxn",
                "avail",
                "sold_yesterday",
                "sold_7d",
                "sold_14d",
                "forecast_7d",
                "days_left",
                "depart_at",
                "eta_at",
                "arrival_14d_qty",
                "low_count",
                "high_count",
                "listing_count",
            ]
        )
        for it in data.get("items") or []:
            w.writerow(
                [
                    it.get("local_sku"),
                    it.get("product_name"),
                    it.get("project_group"),
                    it.get("product_tag"),
                    it.get("spu"),
                    it.get("pack_info"),
                    it.get("selling_price_mxn"),
                    it.get("pre_sale_price_mxn"),
                    it.get("avail"),
                    it.get("sold_yesterday"),
                    it.get("sold_7d"),
                    it.get("sold_14d"),
                    it.get("forecast_7d"),
                    it.get("days_left"),
                    it.get("depart_at"),
                    it.get("eta_at"),
                    it.get("arrival_14d_qty"),
                    it.get("low_count"),
                    it.get("high_count"),
                    it.get("listing_count"),
                ]
            )
        return ok({"filename": "selling_price_export.csv", "csv": buf.getvalue()})
    except Exception as exc:
        return fail(f"导出失败: {exc}", status=500)
