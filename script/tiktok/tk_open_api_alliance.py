"""通过 TikTok Shop Finance Open API 拉取联盟佣金（达人标准佣金 / 店铺广告佣金）。"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from fetch_config import ALLIANCE_WORKERS
from tiktok_open_api_client import TikTokOpenAPIClient, TikTokOpenAPIError

# 结算流水里佣金为卖方扣款（负数），毛利侧按正数成本处理
AFFILIATE_FIELDS = (
    ("affiliate_commission_amount", "influencer_commission_mxn"),
    ("affiliate_ads_commission_amount", "influencer_ad_commission_mxn"),
)


def _safe_abs_float(value) -> float:
    try:
        if value is None or value == "":
            return 0.0
        return abs(float(value))
    except (TypeError, ValueError):
        return 0.0


def parse_affiliate_from_statement(data: dict) -> dict[str, float]:
    """从 statement_transactions 响应汇总联盟佣金。"""
    result = {
        "influencer_commission_mxn": 0.0,
        "influencer_ad_commission_mxn": 0.0,
    }
    txs = (data.get("data") or data).get("statement_transactions") or []
    for tx in txs:
        for api_key, out_key in AFFILIATE_FIELDS:
            result[out_key] += _safe_abs_float(tx.get(api_key))
    return result


def fetch_order_affiliate_commission(
    client: TikTokOpenAPIClient,
    order_id: str,
    *,
    retries: int = 3,
) -> dict[str, float]:
    last_err: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            resp = client.get_order_statement_transactions(order_id)
            return parse_affiliate_from_statement(resp)
        except (TikTokOpenAPIError, OSError, TimeoutError) as exc:
            last_err = exc
            if attempt < retries:
                time.sleep(attempt * 1.5)
                continue
            raise
    raise RuntimeError(f"订单 {order_id} 联盟佣金拉取失败: {last_err}")


def get_alliance_order_index_open_api(
    order_ids: list[str],
    *,
    shop_id: str | None = None,
    workers: int = ALLIANCE_WORKERS,
    skip_empty: bool = True,
) -> dict[str, dict]:
    """
    按订单 ID 批量拉取联盟佣金索引（必须用对应店铺的 Open API 凭证）。

    返回:
      {
        order_id: {
          influencer_commission_mxn: float,
          influencer_ad_commission_mxn: float,
        }
      }
    """
    ids = [str(oid).strip() for oid in order_ids if oid]
    if skip_empty:
        ids = [oid for oid in ids if oid]
    # 去重保序
    seen: set[str] = set()
    unique_ids: list[str] = []
    for oid in ids:
        if oid not in seen:
            seen.add(oid)
            unique_ids.append(oid)

    if not unique_ids:
        return {}

    if shop_id:
        client = TikTokOpenAPIClient.from_shop(shop_id)
    else:
        client = TikTokOpenAPIClient()
    client.ensure_ready()

    index: dict[str, dict] = {}
    failed = 0
    with_commission = 0
    sample_keys: set[str] = set()

    def _one(oid: str) -> tuple[str, dict[str, float] | None, list[str]]:
        last_err: Exception | None = None
        for attempt in range(1, 4):
            try:
                resp = client.get_order_statement_transactions(oid)
                txs = (resp.get("data") or resp).get("statement_transactions") or []
                keys: list[str] = []
                if txs and isinstance(txs[0], dict):
                    keys = [
                        k
                        for k in txs[0].keys()
                        if "affiliate" in k.lower() or "commission" in k.lower()
                    ]
                return oid, parse_affiliate_from_statement(resp), keys
            except (TikTokOpenAPIError, OSError, TimeoutError) as exc:
                last_err = exc
                if attempt < 3:
                    time.sleep(attempt * 1.5)
                    continue
            except Exception:
                return oid, None, []
        _ = last_err
        return oid, None, []

    workers = max(1, min(workers, len(unique_ids)))
    label = shop_id or "default"
    print(f"[Open API 联盟佣金] shop={label} 拉取 {len(unique_ids)} 个订单，并发 {workers}...")
    done = 0
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [executor.submit(_one, oid) for oid in unique_ids]
        for future in as_completed(futures):
            oid, row, keys = future.result()
            done += 1
            for k in keys:
                sample_keys.add(k)
            if row is None:
                failed += 1
                index[oid] = {
                    "influencer_commission_mxn": 0.0,
                    "influencer_ad_commission_mxn": 0.0,
                }
            else:
                index[oid] = row
                if row["influencer_commission_mxn"] or row["influencer_ad_commission_mxn"]:
                    with_commission += 1
            if done % 20 == 0 or done == len(unique_ids):
                print(f"[Open API 联盟佣金] 进度 {done}/{len(unique_ids)}")

    print(
        f"[Open API 联盟佣金] shop={label} 完成: {len(index)} 单，"
        f"有佣金 {with_commission}，失败置 0: {failed}"
        + (f"；字段采样 {sorted(sample_keys)}" if sample_keys else "")
    )
    return index
