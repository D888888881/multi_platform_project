"""飞书电子表格只读客户端。"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

import requests

from oversell import config as cfg
from oversell.feishu_notify import get_tenant_access_token
from oversell.rule_settings import load_values


class FeishuSheetsError(RuntimeError):
    pass


def _ensure_feishu_cfg() -> None:
    vals = load_values()
    for k, v in vals.items():
        if str(k).startswith("FEISHU_"):
            setattr(cfg, k, v)


def _headers() -> dict[str, str]:
    _ensure_feishu_cfg()
    token = get_tenant_access_token(force=False)
    if not token:
        raise FeishuSheetsError(
            "飞书 App 未配置或取 token 失败，请在防超卖规则里填写 FEISHU_APP_ID / SECRET"
        )
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json; charset=utf-8",
    }


def fetch_sheet_values(
    spreadsheet_token: str,
    sheet_id: str,
    *,
    range_a1: str | None = None,
    max_cols: str = "AZ",
) -> list[list[Any]]:
    """
    读取工作表二维数组（含表头）。
    需要应用具备 sheets:spreadsheet:readonly，且文档已分享给该应用。
    """
    ss = str(spreadsheet_token or "").strip()
    sid = str(sheet_id or "").strip()
    if not ss or not sid:
        raise FeishuSheetsError("spreadsheet_token / sheet_id 不能为空")

    rng = range_a1 or f"{sid}!A1:{max_cols}5000"
    enc = quote(rng, safe="!:")
    url = f"https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/{ss}/values/{enc}"
    resp = requests.get(
        url,
        headers=_headers(),
        params={"valueRenderOption": "ToString", "dateTimeRenderOption": "FormattedString"},
        timeout=90,
    )
    data = resp.json() if resp.content else {}
    code = int(data.get("code") or 0)
    if code != 0:
        msg = str(data.get("msg") or data.get("error") or resp.text[:300])
        if code == 99991672 or "permission" in msg.lower() or "scope" in msg.lower():
            raise FeishuSheetsError(
                "飞书应用缺少电子表格只读权限，或文档未分享给该应用。"
                "请开通 sheets:spreadsheet:readonly 并把表格分享给应用后重试。"
                f" detail={msg}"
            )
        raise FeishuSheetsError(f"飞书读表失败 code={code}: {msg}")

    values = ((data.get("data") or {}).get("valueRange") or {}).get("values") or []
    if not isinstance(values, list):
        return []
    return values
