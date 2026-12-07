"""防超卖主循环 / CLI。

用法（在 script/tiktok 目录下）:
  python -m oversell.runner once
  python -m oversell.runner once --full-stock
  python -m oversell.runner once --full-orders
  python -m oversell.runner metrics
  python -m oversell.runner loop          # 启用 Celery Beat 周期任务
  python -m oversell.runner loop --stop   # 禁用 Beat
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

_ORDER_DIR = Path(__file__).resolve().parent.parent
if str(_ORDER_DIR) not in sys.path:
    sys.path.insert(0, str(_ORDER_DIR))

from . import config as cfg
from .actions import evaluate_actions
from .compute import recompute_all_metrics
from .db import db_backend_label, init_db, set_cursor
from .export_report import export_metrics_csv
from .ingest_orders import ingest_orders
from .mapper import (
    apply_existing_maps,
    refresh_outbound_maps,
    repair_create_dates,
)
from .stock import (
    deduct_stock_for_new_orders,
    stock_baseline_needs_sync,
    sync_langex_stock_baseline,
    sync_lingxing_stock_baseline,
    sync_xinhong_stock_baseline,
)

JOB_LAST_START = "oversell_job_last_start"
JOB_LAST_END = "oversell_job_last_end"
JOB_LAST_STATUS = "oversell_job_last_status"
JOB_LAST_ERROR = "oversell_job_last_error"
JOB_LAST_DURATION_SEC = "oversell_job_last_duration_sec"
JOB_LOOP_INTERVAL_MIN = "oversell_job_loop_interval_min"
JOB_LOOP_MODE = "oversell_job_loop_mode"  # once | loop


def _iso_now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


def run_once(
    *,
    skip_orders: bool = False,
    skip_stock: bool = False,
    skip_outbound: bool = False,
    skip_deduct: bool = False,
    skip_profit: bool = False,
    full_outbound: bool = False,
    full_orders: bool = False,
    full_stock: bool = False,
    stock_async: bool = True,
    verbose: bool = True,
) -> None:
    from .rule_settings import ensure_runtime_config

    ensure_runtime_config()
    init_db()
    t0 = time.time()
    set_cursor(JOB_LAST_START, _iso_now())
    set_cursor(JOB_LAST_STATUS, "running")
    set_cursor(JOB_LAST_ERROR, "")
    try:
        _run_once_body(
            skip_orders=skip_orders,
            skip_stock=skip_stock,
            skip_outbound=skip_outbound,
            skip_deduct=skip_deduct,
            skip_profit=skip_profit,
            full_outbound=full_outbound,
            full_orders=full_orders,
            full_stock=full_stock,
            stock_async=stock_async,
            verbose=verbose,
        )
        set_cursor(JOB_LAST_STATUS, "ok")
    except Exception as exc:
        set_cursor(JOB_LAST_STATUS, "error")
        set_cursor(JOB_LAST_ERROR, str(exc)[:500])
        raise
    finally:
        set_cursor(JOB_LAST_END, _iso_now())
        set_cursor(JOB_LAST_DURATION_SEC, f"{time.time() - t0:.1f}")


def _list_enabled_shop_ids() -> list[str]:
    """启用中的 TikTok 店铺；失败时回退 DEFAULT_SHOP_ID。"""
    try:
        import os
        import django

        os.environ.setdefault("DJANGO_SETTINGS_MODULE", "multi_platform_project.settings")
        if not django.apps.apps.ready:
            django.setup()
        from oversell_app.models import Shop

        ids = list(
            Shop.objects.filter(platform="tiktok", enabled=True)
            .order_by("shop_id")
            .values_list("shop_id", flat=True)
        )
        if ids:
            return [str(x) for x in ids]
    except Exception as exc:
        print(f"[oversell] 读取 Shop 失败，回退 {cfg.DEFAULT_SHOP_ID}: {exc}")
    return [cfg.DEFAULT_SHOP_ID]


def _ingest_one_shop(shop_id: str, *, full_orders: bool, verbose: bool) -> tuple[str, int | str]:
    from django.db import close_old_connections

    close_old_connections()
    try:
        n = ingest_orders(force_full=full_orders, shop_id=shop_id, verbose=verbose)
        return shop_id, int(n)
    except Exception as exc:
        return shop_id, str(exc)
    finally:
        close_old_connections()


def _run_once_body(
    *,
    skip_orders: bool = False,
    skip_stock: bool = False,
    skip_outbound: bool = False,
    skip_deduct: bool = False,
    skip_profit: bool = False,
    full_outbound: bool = False,
    full_orders: bool = False,
    full_stock: bool = False,
    stock_async: bool = True,
    verbose: bool = True,
) -> None:
    from concurrent.futures import ThreadPoolExecutor, as_completed

    shop_ids = _list_enabled_shop_ids()
    ingest_plan = cfg.resolve_shop_ingest_workers(len(shop_ids))
    ingest_workers = int(ingest_plan["workers"])
    if verbose:
        print(
            f"[oversell] 开始一轮 DRY_RUN={cfg.DRY_RUN} "
            f"店铺数={len(shop_ids)} 拉单并发={ingest_workers} "
            f"(目标={ingest_plan['desired']} CPU顶={ingest_plan['cpu_cap']} "
            f"模式={ingest_plan['mode']}) "
            f"健康周转≤{cfg.DAYS_HEALTHY}天 "
            f"畅销阈值 V≥{cfg.V_HOT}"
        )
        print(
            "[oversell] 流水线: "
            "多店订单并发入库 → 字典映射 → 出库补学 → "
            "库存对账(异步) → 扣库存 → 脏SKU打标签/消息 → 后置增量毛利"
        )

    dirty_skus: set[str] = set()
    force_all_metrics = False

    if not skip_orders:
        workers = max(1, ingest_workers)
        stagger = max(0.0, float(getattr(cfg, "SHOP_INGEST_SUBMIT_INTERVAL_SEC", 0) or 0))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = []
            for sid in shop_ids:
                futs.append(
                    pool.submit(
                        _ingest_one_shop,
                        sid,
                        full_orders=full_orders,
                        verbose=verbose,
                    )
                )
                if stagger > 0:
                    time.sleep(stagger)
            for fut in as_completed(futs):
                sid, result = fut.result()
                if isinstance(result, str):
                    print(f"[oversell] 店铺 {sid} 拉单失败: {result}")
                elif verbose:
                    print(f"[oversell] 店铺 {sid} 入库行数 {result}")
        repair_create_dates(verbose=verbose)
        dirty_skus |= apply_existing_maps(
            rebuild_seller_maps=True,
            verbose=verbose,
        )

    if not skip_outbound:
        refresh_outbound_maps(force_full=full_outbound, verbose=verbose)
        dirty_skus |= apply_existing_maps(
            rebuild_seller_maps=False,
            verbose=verbose,
        )
    elif skip_orders:
        dirty_skus |= apply_existing_maps(
            rebuild_seller_maps=True,
            verbose=verbose,
        )

    if not skip_stock:
        if stock_async:
            # 耗时的蓝舸拉取/补货独立 Celery 任务，避免拖慢防超卖轮询
            try:
                from oversell_app.tasks import enqueue_stock_sync_job

                need = bool(full_stock) or stock_baseline_needs_sync(force=False)
                if need:
                    info = enqueue_stock_sync_job(
                        force=True,
                        # 轮询只对账本地基线，不自动推 TikTok 补货
                        skip_replenish=True,
                        recompute=True,
                        trigger="oversell_loop",
                        created_by="system",
                        only_if_needed=False,
                    )
                    if verbose:
                        job = info.get("job")
                        jid = getattr(job, "id", None) if job is not None else None
                        if info.get("enqueued"):
                            print(
                                f"[oversell] 已投递蓝舸库存异步任务 job=#{jid}"
                            )
                        else:
                            print(
                                f"[oversell] 蓝舸库存未投递 "
                                f"reason={info.get('reason')} job=#{jid}"
                            )
                elif verbose:
                    print(
                        f"[oversell] 蓝舸库存未到对账周期"
                        f"（{cfg.STOCK_RECONCILE_HOURS}h），跳过投递"
                    )
            except Exception as exc:
                if verbose:
                    print(
                        f"[oversell] 投递蓝舸库存任务失败，回退同步执行: {exc}"
                    )
                sync_info = sync_langex_stock_baseline(
                    force=full_stock, skip_replenish=True, verbose=verbose
                )
                lx_info = sync_lingxing_stock_baseline(
                    force=full_stock, verbose=verbose
                )
                xh_info = sync_xinhong_stock_baseline(
                    force=full_stock, verbose=verbose
                )
                if int(sync_info.get("upserted") or 0) > 0 or int(
                    lx_info.get("upserted") or 0
                ) > 0 or int(xh_info.get("upserted") or 0) > 0:
                    force_all_metrics = True
        else:
            sync_info = sync_langex_stock_baseline(
                force=full_stock, skip_replenish=True, verbose=verbose
            )
            lx_info = sync_lingxing_stock_baseline(
                force=full_stock, verbose=verbose
            )
            xh_info = sync_xinhong_stock_baseline(
                force=full_stock, verbose=verbose
            )
            if int(sync_info.get("upserted") or 0) > 0 or int(
                lx_info.get("upserted") or 0
            ) > 0 or int(xh_info.get("upserted") or 0) > 0:
                force_all_metrics = True

    if not skip_deduct:
        deduct_info = deduct_stock_for_new_orders(verbose=verbose)
        dirty_skus |= set(deduct_info.get("dirty_skus") or set())

    try:
        from .stock_zero_list import detect_stock_zero_events

        detect_stock_zero_events(verbose=verbose)
    except Exception as exc:
        if verbose:
            print(f"[oversell] 断货清单检测跳过: {exc}")

    # 可卖预算击穿 / 空仓仍出单：每轮必检（不依赖 dirty_skus）
    try:
        from .budget_guard import check_and_enforce_budget_breach

        breach_info = check_and_enforce_budget_breach(verbose=verbose)
        if int(breach_info.get("zeroed") or 0) > 0 or int(
            breach_info.get("breaches") or 0
        ) > 0:
            from .sku_alias import expand_skus_to_communities

            for it in breach_info.get("items") or []:
                sku = str(it.get("canonical_sku") or "").strip()
                if sku:
                    dirty_skus.add(sku)
            dirty_skus = expand_skus_to_communities(dirty_skus)
    except Exception as exc:
        if verbose:
            print(f"[oversell] 预算击穿检测失败: {exc}")

    # 指标全局一份；动作按 SKU 关联到有销量的店铺写消息/调零
    def _before_actions() -> None:
        try:
            from .feishu_notify import ensure_feishu_directory_fresh

            ensure_feishu_directory_fresh(verbose=verbose)
        except Exception as exc:
            if verbose:
                print(f"[oversell] 飞书通讯录同步跳过: {exc}")

    if force_all_metrics:
        recompute_all_metrics(force_all=True, verbose=verbose)
        _before_actions()
        evaluate_actions(verbose=verbose)
    elif dirty_skus:
        recompute_all_metrics(only_skus=dirty_skus, verbose=verbose)
        _before_actions()
        evaluate_actions(verbose=verbose)
    else:
        if verbose:
            print("[oversell] 本轮无库存/映射变化，跳过标签重算与动作评估")

    csv_path = export_metrics_csv()
    if verbose:
        print(f"[oversell] 完成。DB={db_backend_label()} shops={shop_ids}")
        print(f"[oversell] 标签报表: {csv_path}")

    if not skip_profit:
        try:
            from profit.sync import recompute_after_oversell

            if verbose:
                print("[oversell] 开始后置增量毛利（复用 OrderLine，不重复拉单）…")
            result = recompute_after_oversell(shop_ids, verbose=verbose)
            if verbose:
                if result.get("skipped"):
                    print(
                        f"[oversell] 后置毛利跳过 reason={result.get('reason')} "
                        f"pending={result.get('pending_shops')}"
                    )
                else:
                    print(
                        f"[oversell] 后置毛利完成 written={result.get('written')} "
                        f"batch={len(result.get('batch_shops') or [])} "
                        f"pending={result.get('pending_shops')} "
                        f"profit_sum={result.get('profit_sum')} "
                        f"sales_sum={result.get('sales_sum')}"
                    )
        except Exception as exc:
            print(f"[oversell] 后置毛利失败（不影响防超卖结果）: {exc}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="TikTok 防超卖（蓝舸真库存）")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_once = sub.add_parser("once", help="跑一轮")
    p_once.add_argument("--skip-orders", action="store_true")
    p_once.add_argument("--skip-stock", action="store_true", help="跳过蓝舸库存基线逻辑")
    p_once.add_argument("--skip-outbound", action="store_true")
    p_once.add_argument("--skip-deduct", action="store_true", help="跳过本地库存扣减")
    p_once.add_argument(
        "--full-outbound",
        action="store_true",
        help="强制全量回看蓝舸出库（忽略增量游标）",
    )
    p_once.add_argument(
        "--full-orders",
        action="store_true",
        help="强制回看近 14 天订单（忽略增量游标）",
    )
    p_once.add_argument(
        "--full-stock",
        action="store_true",
        help="强制从蓝舸重同步库存基线（默认异步投递 Celery）",
    )
    p_once.add_argument(
        "--stock-inline",
        action="store_true",
        help="同步阻塞执行蓝舸库存（调试用；默认异步不挡主轮询）",
    )
    p_once.add_argument(
        "--skip-profit",
        action="store_true",
        help="跳过后置增量毛利（默认防超卖结束后自动算近2日毛利）",
    )

    sub.add_parser("metrics", help="仅全量重算指标与动作（不拉单、不扣库存）")

    p_phantom = sub.add_parser("purge-phantom-skus", help="清理假 local_sku（如 *-1PC-2HC）")
    p_phantom.add_argument(
        "--apply",
        action="store_true",
        help="实际删除（默认仅预览）",
    )

    p_loop = sub.add_parser(
        "loop",
        help="启用 Celery Beat 周期任务（需另开 worker + beat 进程）",
    )
    p_loop.add_argument(
        "--minutes",
        type=float,
        default=cfg.POLL_INTERVAL_MINUTES,
        help="间隔分钟",
    )
    p_loop.add_argument(
        "--stop",
        action="store_true",
        help="禁用 Beat 周期任务",
    )

    p_test = sub.add_parser("test-metrics", help="本地公式自测（不调 API）")

    args = parser.parse_args(argv)

    if args.cmd == "test-metrics":
        from .metrics import compute_sku_metrics, effective_avail

        m = compute_sku_metrics(
            "DEMO",
            avail=500,
            sold_3d=80,
            sold_7d=140,
            sold_14d=160,
            first_sale_date="2025-01-01",
        )
        print(m)
        print("effective_avail(500,v)", effective_avail(500, m.v))
        m2 = compute_sku_metrics(
            "DEMO2",
            avail=3000,
            sold_3d=80,
            sold_7d=140,
            sold_14d=160,
            first_sale_date="2025-01-01",
        )
        print(m2)
        return

    if args.cmd == "metrics":
        init_db()
        recompute_all_metrics(force_all=True, verbose=True)
        evaluate_actions(verbose=True)
        print(f"[oversell] 标签报表: {export_metrics_csv()}")
        return

    if args.cmd == "purge-phantom-skus":
        from .phantom_sku import purge_phantom_local_skus

        purge_phantom_local_skus(dry_run=not bool(args.apply), verbose=True)
        if args.apply:
            recompute_all_metrics(force_all=True, verbose=True)
        return

    if args.cmd == "once":
        set_cursor(JOB_LOOP_MODE, "once")
        run_once(
            skip_orders=args.skip_orders,
            skip_stock=args.skip_stock,
            skip_outbound=args.skip_outbound,
            skip_deduct=args.skip_deduct,
            skip_profit=args.skip_profit,
            full_outbound=args.full_outbound,
            full_orders=args.full_orders,
            full_stock=args.full_stock,
            stock_async=not bool(args.stock_inline),
        )
        return

    if args.cmd == "loop":
        from .job_manager import start_loop, stop_loop, status_snapshot

        if args.stop:
            result = stop_loop()
            print(f"[oversell] {result.get('message')}")
            return

        minutes = max(1.0, float(args.minutes))
        result = start_loop(minutes)
        print(f"[oversell] {result.get('message')}")
        if result.get("hint"):
            print(f"[oversell] {result['hint']}")
        snap = status_snapshot()
        print(
            f"[oversell] scheduler={snap.get('scheduler')} "
            f"enabled={snap.get('enabled')} interval={snap.get('interval_minutes')}min"
        )
        print(
            "[oversell] 注意：网页/CLI 只负责启停 Beat 任务；"
            "请保持 Redis + celery worker + celery beat 常驻。"
        )
        return


if __name__ == "__main__":
    main()
