"""领星 OMS 开放平台 API（api.xlwms.com）：签名、库存、小包出库。"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import time
from datetime import date
from pathlib import Path
from typing import Any

import requests

from fetch_config import DEFAULT_PAGE_WORKERS

BASE_URL = "https://api.xlwms.com/openapi"
DEFAULT_PAGE_SIZE = 20
HTTP_TIMEOUT = (15, 60)

_DEFAULT_SECRET_FILE = Path(__file__).resolve().parent / "file" / "领星密钥.txt"
_FILE_DIR = Path(__file__).resolve().parent / "file"


class LingxingOpenAPIError(RuntimeError):
    pass


def _sort_data_json(data: dict[str, Any]) -> str:
    def sort_obj(obj: Any) -> Any:
        if isinstance(obj, dict):
            return {k: sort_obj(obj[k]) for k in sorted(obj.keys(), key=str.lower)}
        if isinstance(obj, list):
            return [sort_obj(x) for x in obj]
        return obj

    return json.dumps(sort_obj(data), separators=(",", ":"), ensure_ascii=False)


def build_authcode(app_key: str, app_secret: str, data: dict[str, Any], req_time: str) -> str:
    data_json = _sort_data_json(data)
    parts = sorted(
        [("appKey", app_key), ("data", data_json), ("reqTime", req_time)],
        key=lambda x: x[0].lower(),
    )
    plain = "".join(v for _, v in parts)
    return hmac.new(app_secret.encode(), plain.encode(), hashlib.sha256).hexdigest()


def load_lingxing_credentials(
    account_label: str = "美妆2号仓",
    secret_file: str | Path | None = None,
) -> tuple[str, str]:
    """从环境变量或领星密钥文件读取 appKey / appSecret。"""
    env_key = os.environ.get("LINGXING_APP_KEY", "").strip()
    env_secret = os.environ.get("LINGXING_APP_SECRET", "").strip()
    if env_key and env_secret:
        return env_key, env_secret

    path = Path(secret_file) if secret_file else _DEFAULT_SECRET_FILE
    if not path.exists():
        raise LingxingOpenAPIError(
            f"找不到领星密钥：请设置 LINGXING_APP_KEY/SECRET 或创建 {path}"
        )

    text = path.read_text(encoding="utf-8")
    block_re = re.compile(
        rf"{re.escape(account_label)}\s*[：:]?\s*(.*?)(?=\n\s*\S+?\s*[：:]|\Z)",
        re.DOTALL | re.IGNORECASE,
    )
    block = block_re.search(text)
    scope = block.group(1) if block else text
    key_match = re.search(r"appKey\s*[：:]\s*(\S+)", scope, re.IGNORECASE)
    secret_match = re.search(r"appSecret\s*[：:]\s*(\S+)", scope, re.IGNORECASE)
    if not key_match or not secret_match:
        raise LingxingOpenAPIError(
            f"密钥文件需含 appKey / appSecret（可选账号块「{account_label}」）: {path}"
        )
    return key_match.group(1).strip(), secret_match.group(1).strip()


def oms_post(
    path: str,
    data: dict[str, Any],
    *,
    app_key: str,
    app_secret: str,
) -> dict[str, Any]:
    req_time = str(int(time.time()))
    authcode = build_authcode(app_key, app_secret, data, req_time)
    body = {"appKey": app_key, "reqTime": req_time, "data": data}
    url = f"{BASE_URL}{path}?authcode={authcode}"
    resp = requests.post(url, json=body, timeout=HTTP_TIMEOUT)
    if resp.status_code >= 400:
        raise LingxingOpenAPIError(
            f"领星 OMS HTTP {resp.status_code} {path}: {resp.text[:200]}"
        )
    result = resp.json()
    if result.get("code") not in (200, "200"):
        raise LingxingOpenAPIError(
            f"领星 OMS 失败 {path}: code={result.get('code')} msg={result.get('msg')}"
        )
    return result


def fetch_outbound_page_list(
    start_time: str,
    end_time: str,
    *,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
    app_key: str | None = None,
    app_secret: str | None = None,
    account_label: str = "美妆2号仓",
) -> dict[str, Any]:
    if not app_key or not app_secret:
        app_key, app_secret = load_lingxing_credentials(account_label)
    return oms_post(
        "/v1/outboundOrder/pageList",
        {
            "page": page,
            "pageSize": page_size,
            "timeType": "orderCreateTime",
            "startTime": start_time,
            "endTime": end_time,
        },
        app_key=app_key,
        app_secret=app_secret,
    )


def fetch_all_outbound_page_list(
    start_time: str,
    end_time: str,
    *,
    page_size: int = DEFAULT_PAGE_SIZE,
    app_key: str | None = None,
    app_secret: str | None = None,
    account_label: str = "美妆2号仓",
    verbose: bool = True,
) -> list[dict[str, Any]]:
    if not app_key or not app_secret:
        app_key, app_secret = load_lingxing_credentials(account_label)

    first = fetch_outbound_page_list(
        start_time,
        end_time,
        page=1,
        page_size=page_size,
        app_key=app_key,
        app_secret=app_secret,
    )
    data = first.get("data") or {}
    records: list[dict[str, Any]] = list(data.get("records") or [])
    total = int(data.get("total") or 0)
    total_pages = max(1, (total + page_size - 1) // page_size if total else 1)

    if verbose:
        print(
            f"[领星-{account_label}] pageList {start_time}~{end_time} "
            f"第1页 {len(records)} 条，共 {total} 条 / {total_pages} 页"
        )

    for page in range(2, total_pages + 1):
        result = fetch_outbound_page_list(
            start_time,
            end_time,
            page=page,
            page_size=page_size,
            app_key=app_key,
            app_secret=app_secret,
        )
        page_records = (result.get("data") or {}).get("records") or []
        records.extend(page_records)
        if verbose:
            print(f"[领星-{account_label}] 第 {page}/{total_pages} 页 +{len(page_records)} 累计 {len(records)}")

    return records


def save_outbound_page_list_today(
    *,
    day: date | None = None,
    account_label: str = "美妆2号仓",
    output_path: str | Path | None = None,
    app_key: str | None = None,
    app_secret: str | None = None,
    page_size: int = DEFAULT_PAGE_SIZE,
    verbose: bool = True,
) -> Path:
    """拉取指定日（默认今天）的 pageList 并保存 JSON。"""
    day = day or date.today()
    start_time = f"{day.isoformat()} 00:00:00"
    end_time = f"{day.isoformat()} 23:59:59"
    if not app_key or not app_secret:
        app_key, app_secret = load_lingxing_credentials(account_label)

    records = fetch_all_outbound_page_list(
        start_time,
        end_time,
        page_size=page_size,
        app_key=app_key,
        app_secret=app_secret,
        account_label=account_label,
        verbose=verbose,
    )

    out = Path(output_path) if output_path else _FILE_DIR / f"领星_pageList_{day.isoformat()}.json"
    payload = {
        "account": account_label,
        "date": day.isoformat(),
        "startTime": start_time,
        "endTime": end_time,
        "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source": "lingxing_oms_open_api",
        "endpoint": "/v1/outboundOrder/pageList",
        "total": len(records),
        "records": records,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    if verbose:
        print(f"[领星-{account_label}] 已保存 {len(records)} 条 -> {out}")
    return out


if __name__ == "__main__":
    save_outbound_page_list_today()
