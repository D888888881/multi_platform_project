"""芯宏 WMS Open API 密钥连通性测试（Tenant 鉴权 + WMS 库存/仓库）。

WMS 业务接口 Header（除授权外必填）：
  AUTH-TOKEN: accessToken
  CLIENT-CODE: ClientCode
  AUTH-TYPE: client_code

用法：
  cd script/tiktok
  python xinhong_test_credentials.py --client-code xxx --secret-id xxx --secret-key xxx
  python xinhong_test_credentials.py --file file/芯宏密钥.txt

退出码：0=WMS 可用；1=仅 Tenant 通过；2=verify/token 失败
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

TENANT_BASE_DEFAULT = "https://open-tenant-api.xhsnw.com"
WMS_BASE_DEFAULT = "https://open-wms-api.xhsnw.com"
DEFAULT_SECRET_FILE = Path(__file__).resolve().parent / "file" / "芯宏密钥.txt"
HTTP_TIMEOUT = (15, 45)
AUTH_TYPE_WMS = "client_code"


@dataclass(frozen=True)
class XinhongCredential:
    client_code: str
    secret_id: str
    secret_key: str
    label: str = "芯宏"


def build_wms_headers(client_code: str, access_token: str) -> dict[str, str]:
    """V1.0 WMS 网关鉴权 Header（文档：除授权接口外均必填）。"""
    return {
        "Content-Type": "application/json",
        "AUTH-TOKEN": access_token,
        "CLIENT-CODE": client_code,
        "AUTH-TYPE": AUTH_TYPE_WMS,
    }


def _redact_json(obj: Any) -> Any:
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            lk = str(k).lower().replace("_", "-")
            if lk in {"auth-token", "accesstoken", "refreshtoken", "token"} and isinstance(
                v, str
            ) and v:
                out[k] = v[:12] + "…[REDACTED]"
            else:
                out[k] = _redact_json(v)
        return out
    if isinstance(obj, list):
        return [_redact_json(x) for x in obj]
    return obj


def _print_step(title: str, resp: requests.Response) -> dict[str, Any] | None:
    print(f"\n=== {title} HTTP {resp.status_code} ===")
    try:
        body = resp.json()
    except Exception:
        print(resp.text[:800])
        return None
    print(json.dumps(_redact_json(body), ensure_ascii=False, indent=2)[:4000])
    return body if isinstance(body, dict) else None


def load_credential_from_file(path: Path) -> XinhongCredential:
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError(f"密钥文件为空: {path}")

    blocks = [b.strip() for b in re.split(r"\n\s*\n", text) if b.strip()]
    block = blocks[0]
    lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
    label = "芯宏"
    client_code = secret_id = secret_key = ""
    for ln in lines:
        if m := re.match(r"clientCode\s*[：:]\s*(\S+)", ln, re.I):
            client_code = m.group(1).strip()
        elif m := re.match(r"secretId\s*[：:]\s*(\S+)", ln, re.I):
            secret_id = m.group(1).strip()
        elif m := re.match(r"secretKey\s*[：:]\s*(\S+)", ln, re.I):
            secret_key = m.group(1).strip()
        elif not re.match(r"(clientCode|secretId|secretKey)\s*[：:]", ln, re.I):
            label = ln
    if not (client_code and secret_id and secret_key):
        raise ValueError(
            f"密钥文件格式需含 clientCode / secretId / secretKey: {path}"
        )
    return XinhongCredential(client_code, secret_id, secret_key, label)


def load_credential_from_env_or_args(args: argparse.Namespace) -> XinhongCredential:
    if args.file:
        return load_credential_from_file(Path(args.file))
    client_code = (
        args.client_code or os.environ.get("XINHONG_CLIENT_CODE", "").strip()
    )
    secret_id = args.secret_id or os.environ.get("XINHONG_SECRET_ID", "").strip()
    secret_key = args.secret_key or os.environ.get("XINHONG_SECRET_KEY", "").strip()
    if client_code and secret_id and secret_key:
        return XinhongCredential(client_code, secret_id, secret_key)
    if DEFAULT_SECRET_FILE.exists():
        return load_credential_from_file(DEFAULT_SECRET_FILE)
    raise ValueError(
        "请提供 --client-code/--secret-id/--secret-key，"
        "或环境变量 XINHONG_CLIENT_CODE / XINHONG_SECRET_ID / XINHONG_SECRET_KEY，"
        f"或创建 {DEFAULT_SECRET_FILE}"
    )


def verify_credential(tenant_base: str, cred: XinhongCredential) -> tuple[bool, str | None]:
    url = tenant_base.rstrip("/") + "/action/tenant/credential/verify"
    resp = requests.post(
        url,
        json={
            "clientCode": cred.client_code,
            "secretId": cred.secret_id,
            "secretKey": cred.secret_key,
        },
        timeout=HTTP_TIMEOUT,
    )
    body = _print_step("1. 凭证校验 verify", resp)
    if not resp.ok or not body:
        return False, None
    seller = (body.get("data") or {}).get("sellerCode")
    return body.get("code") == 200, str(seller or "").strip() or None


def fetch_token(
    tenant_base: str, cred: XinhongCredential
) -> tuple[bool, str | None, dict[str, Any]]:
    url = tenant_base.rstrip("/") + "/action/tenant/token/credential"
    resp = requests.post(
        url,
        json={
            "authType": "1",
            "clientCode": cred.client_code,
            "secretId": cred.secret_id,
            "secretKey": cred.secret_key,
        },
        timeout=HTTP_TIMEOUT,
    )
    body = _print_step("2. 获取 accessToken", resp) or {}
    data = body.get("data") or {}
    token = str(data.get("accessToken") or "").strip()
    ok = resp.ok and body.get("code") == 200 and bool(token)
    if ok:
        print(
            f"\nToken 摘要: expires={data.get('accessTokenExpiration')} "
            f"authType={data.get('authType')}"
        )
    return ok, token or None, data


def _wms_ok(body: dict[str, Any] | None) -> bool:
    if not body:
        return False
    code = body.get("code")
    return code in (0, 200, "0", "200")


def _print_curl(url: str, headers: dict[str, str], payload: dict[str, Any]) -> None:
    parts = []
    for k, v in headers.items():
        if k.upper() in {"AUTH-TOKEN", "TOKEN"}:
            parts.append(f"-H '{k}: {v[:16]}…'")
        else:
            parts.append(f"-H '{k}: {v}'")
    body = json.dumps(payload, ensure_ascii=False)
    print(f"curl -X POST '{url}' {' '.join(parts)} -d '{body}'")


def test_wms_endpoint(
    wms_base: str,
    cred: XinhongCredential,
    access_token: str,
    path: str,
    title: str,
    payload: dict[str, Any],
    *,
    headers: dict[str, str] | None = None,
) -> bool:
    url = wms_base.rstrip("/") + path
    req_headers = headers or build_wms_headers(cred.client_code, access_token)
    resp = requests.post(url, headers=req_headers, json=payload, timeout=HTTP_TIMEOUT)
    body = _print_step(title, resp)
    if not resp.ok:
        return False
    return _wms_ok(body if isinstance(body, dict) else None)


def probe_inventory_auth(
    wms_base: str,
    cred: XinhongCredential,
    access_token: str,
) -> None:
    """对比正确 Header 与旧版错误 Header（Token）。"""
    path = "/v2/scminventory/InventorySearch"
    url = wms_base.rstrip("/") + path
    payload = {
        "warehouse_code": "",
        "sku": "",
        "customer_sku": "",
        "current": 1,
        "size": 50,
    }
    variants: list[tuple[str, dict[str, str]]] = [
        (
            "文档 AUTH-TOKEN + CLIENT-CODE + AUTH-TYPE",
            build_wms_headers(cred.client_code, access_token),
        ),
        (
            "旧版错误 Header Token",
            {
                "Content-Type": "application/json",
                "Token": access_token,
            },
        ),
    ]
    print("\n========== Header 对比探测 ==========")
    for name, hdrs in variants:
        resp = requests.post(url, headers=hdrs, json=payload, timeout=HTTP_TIMEOUT)
        try:
            body = resp.json()
        except Exception:
            body = {"raw": resp.text[:120]}
        status = body.get("status") if isinstance(body, dict) else None
        code = body.get("code") if isinstance(body, dict) else None
        msg = (body.get("message") or body.get("msg") or "") if isinstance(body, dict) else ""
        ok = resp.ok and _wms_ok(body if isinstance(body, dict) else None)
        print(
            f"{'OK' if ok else 'FAIL'} [{name}] HTTP {resp.status_code} "
            f"status={status} code={code} msg={str(msg)[:50]}"
        )


def run_test(
    cred: XinhongCredential,
    *,
    tenant_base: str = TENANT_BASE_DEFAULT,
    wms_base: str = WMS_BASE_DEFAULT,
    inventory_size: int = 5,
    probe_inventory: bool = False,
) -> int:
    print(f"测试应用: {cred.label} · clientCode={cred.client_code}")
    print(f"Tenant: {tenant_base}")
    print(f"WMS:    {wms_base}")

    ok_verify, seller = verify_credential(tenant_base, cred)
    if not ok_verify:
        print("\n结论: verify 失败，请检查三件套是否正确。")
        return 2

    ok_token, access_token, _ = fetch_token(tenant_base, cred)
    if not ok_token or not access_token:
        print("\n结论: 获取 accessToken 失败。")
        return 2

    wh_payload = {"seller_code": seller or "", "current": 1, "size": 20}
    inv_payload = {
        "warehouse_code": "",
        "sku": "",
        "customer_sku": "",
        "current": 1,
        "size": max(1, min(100, inventory_size)),
    }
    wms_hdr = build_wms_headers(cred.client_code, access_token)
    print("\n--- WMS 标准 Header ---")
    print(
        "AUTH-TOKEN=<accessToken>  CLIENT-CODE="
        f"{cred.client_code}  AUTH-TYPE={AUTH_TYPE_WMS}"
    )

    inv_url = wms_base.rstrip("/") + "/v2/scminventory/InventorySearch"
    print("\n--- InventorySearch curl 示例 ---")
    _print_curl(inv_url, wms_hdr, inv_payload)

    wh_ok = test_wms_endpoint(
        wms_base,
        cred,
        access_token,
        "/v2/scmwarehouseinfo/warehouseInfo",
        "3. 仓库列表 warehouseInfo",
        wh_payload,
    )
    inv_ok = test_wms_endpoint(
        wms_base,
        cred,
        access_token,
        "/v2/scminventory/InventorySearch",
        "4. 库存 InventorySearch",
        inv_payload,
    )

    if probe_inventory:
        probe_inventory_auth(wms_base, cred, access_token)

    print("\n========== 汇总 ==========")
    print(f"verify / token : OK  (sellerCode={seller or '?'})")
    print(f"warehouseInfo  : {'OK' if wh_ok else 'FAIL'}")
    print(f"InventorySearch: {'OK' if inv_ok else 'FAIL'}")
    if wh_ok and inv_ok:
        print("WMS Open API 可用，可以开始对接库存同步。")
        return 0
    if not (wh_ok or inv_ok):
        print(
            "若仍为 51001：确认应用类型是否含 WMS/物流，或业务域名是否为 open-wms-api.xhsnw.com。"
        )
    return 1 if not (wh_ok and inv_ok) else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="芯宏 Open API 密钥连通性测试")
    parser.add_argument("--client-code", help="ClientCode")
    parser.add_argument("--secret-id", help="SecretId")
    parser.add_argument("--secret-key", help="SecretKey")
    parser.add_argument(
        "--file",
        help=f"密钥文件路径（默认 {DEFAULT_SECRET_FILE}）",
    )
    parser.add_argument("--tenant-base", default=TENANT_BASE_DEFAULT)
    parser.add_argument("--wms-base", default=WMS_BASE_DEFAULT)
    parser.add_argument("--inventory-size", type=int, default=5)
    parser.add_argument(
        "--probe-inventory",
        action="store_true",
        help="对比 AUTH-* Header 与旧版 Token Header",
    )
    args = parser.parse_args(argv)
    try:
        cred = load_credential_from_env_or_args(args)
    except ValueError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2
    return run_test(
        cred,
        tenant_base=args.tenant_base,
        wms_base=args.wms_base,
        inventory_size=args.inventory_size,
        probe_inventory=bool(args.probe_inventory),
    )


if __name__ == "__main__":
    raise SystemExit(main())
