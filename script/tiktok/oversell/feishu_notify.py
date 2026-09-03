"""飞书开放平台：按系统用户名匹配员工姓名后发个人消息。

推送目标：
1) 受影响店铺绑定运营的系统用户名 / 显示名 → 匹配飞书员工姓名
2) 防超卖配置 FEISHU_NOTIFY_USERNAMES → 同上匹配

通讯录：
- 全量部门人员写入 FeishuDirectoryCache（巡检时按 FEISHU_DIR_SYNC_HOURS 刷新）
- 发消息只读库/内存，不次次递归拉部门
"""

from __future__ import annotations

import json
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import requests

from . import config as cfg

_TOKEN_CACHE: dict[str, Any] = {"token": "", "expire_at": 0.0}
_DIR_CACHE: dict[str, Any] = {
    "by_name": {},
    "expire_at": 0.0,
    "loaded_at": 0.0,
    "user_count": 0,
    "error": "",
    "from_db": False,
}


def _dir_ttl_seconds() -> float:
    hours = float(getattr(cfg, "FEISHU_DIR_SYNC_HOURS", 12) or 12)
    return max(3600.0, hours * 3600.0)


def parse_name_list(raw: str | None) -> list[str]:
    text = str(raw or "")
    parts: list[str] = []
    seen: set[str] = set()
    for chunk in text.replace("\n", ",").replace(";", ",").replace("、", ",").split(","):
        s = chunk.strip()
        if not s or s in seen:
            continue
        seen.add(s)
        parts.append(s)
    return parts


def get_tenant_access_token(*, force: bool = False) -> str:
    app_id = str(getattr(cfg, "FEISHU_APP_ID", "") or "").strip()
    app_secret = str(getattr(cfg, "FEISHU_APP_SECRET", "") or "").strip()
    if not app_id or not app_secret:
        return ""

    now = time.time()
    if (
        not force
        and _TOKEN_CACHE.get("token")
        and float(_TOKEN_CACHE.get("expire_at") or 0) > now + 60
    ):
        return str(_TOKEN_CACHE["token"])

    resp = requests.post(
        "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
        json={"app_id": app_id, "app_secret": app_secret},
        timeout=15,
    )
    data = resp.json() if resp.content else {}
    if int(data.get("code") or 0) != 0:
        raise RuntimeError(
            f"飞书取 token 失败: code={data.get('code')} msg={data.get('msg')}"
        )
    token = str(data.get("tenant_access_token") or "").strip()
    expire = int(data.get("expire") or 7200)
    _TOKEN_CACHE["token"] = token
    _TOKEN_CACHE["expire_at"] = now + max(60, expire - 120)
    return token


def _auth_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json; charset=utf-8",
    }


def _norm_name(name: str) -> str:
    return str(name or "").strip().casefold()


def _dedupe(items: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for x in items:
        if not x or x in seen:
            continue
        seen.add(x)
        out.append(x)
    return out


def _safe_json(resp: requests.Response) -> dict[str, Any]:
    try:
        data = resp.json()
        return data if isinstance(data, dict) else {}
    except Exception:
        text = (resp.text or "")[:200]
        raise RuntimeError(f"非 JSON 响应 HTTP {resp.status_code}: {text}")


def _list_scopes(token: str) -> dict[str, list[str]]:
    """应用通讯录权限范围：直接用户 + 可见部门。"""
    open_ids: list[str] = []
    dept_ids: list[str] = []
    page_token = ""
    for _ in range(50):
        params: dict[str, Any] = {
            "user_id_type": "open_id",
            "department_id_type": "open_department_id",
            "page_size": 100,
        }
        if page_token:
            params["page_token"] = page_token
        resp = requests.get(
            "https://open.feishu.cn/open-apis/contact/v3/scopes",
            headers=_auth_headers(token),
            params=params,
            timeout=20,
        )
        data = _safe_json(resp)
        if int(data.get("code") or 0) != 0:
            raise RuntimeError(
                f"飞书 scopes 失败: code={data.get('code')} msg={data.get('msg')}"
            )
        item = (data.get("data") or {}) if isinstance(data.get("data"), dict) else {}
        for uid in item.get("user_ids") or []:
            s = str(uid or "").strip()
            if s:
                open_ids.append(s)
        for did in item.get("department_ids") or []:
            s = str(did or "").strip()
            if s:
                dept_ids.append(s)
        page_token = str(item.get("page_token") or "")
        if not item.get("has_more") or not page_token:
            break
    return {
        "user_ids": _dedupe(open_ids),
        "department_ids": _dedupe(dept_ids),
    }


def _list_child_departments(token: str, department_id: str = "0") -> list[str]:
    ids: list[str] = []
    page_token = ""
    for _ in range(100):
        params: dict[str, Any] = {
            "department_id_type": "open_department_id",
            "fetch_child": True,
            "page_size": 50,
        }
        if page_token:
            params["page_token"] = page_token
        resp = requests.get(
            "https://open.feishu.cn/open-apis/contact/v3/departments/"
            f"{department_id}/children",
            headers=_auth_headers(token),
            params=params,
            timeout=20,
        )
        data = _safe_json(resp)
        if int(data.get("code") or 0) != 0:
            break
        item = (data.get("data") or {}) if isinstance(data.get("data"), dict) else {}
        for d in item.get("items") or []:
            if not isinstance(d, dict):
                continue
            did = str(
                d.get("open_department_id") or d.get("department_id") or ""
            ).strip()
            if did:
                ids.append(did)
        page_token = str(item.get("page_token") or "")
        if not item.get("has_more") or not page_token:
            break
    return ids


def _collect_all_department_ids(
    token: str, seed_dept_ids: list[str] | None = None
) -> list[str]:
    """scopes 部门 + 根部门 0 + 各层子部门。"""
    seeds = list(seed_dept_ids or [])
    if "0" not in seeds:
        seeds = ["0"] + seeds
    all_ids: list[str] = []
    seen: set[str] = set()
    for did in seeds:
        if did and did not in seen:
            seen.add(did)
            all_ids.append(did)
        try:
            for child in _list_child_departments(token, did):
                if child and child not in seen:
                    seen.add(child)
                    all_ids.append(child)
        except Exception:
            continue
    return all_ids


def _list_users_by_department(
    token: str, department_id: str = "0"
) -> list[dict[str, Any]]:
    """按部门拉直属用户（不含子部门）。"""
    users: list[dict[str, Any]] = []
    page_token = ""
    for _ in range(100):
        params: dict[str, Any] = {
            "department_id": department_id,
            "user_id_type": "open_id",
            "department_id_type": "open_department_id",
            "page_size": 50,
        }
        if page_token:
            params["page_token"] = page_token
        resp = requests.get(
            "https://open.feishu.cn/open-apis/contact/v3/users/find_by_department",
            headers=_auth_headers(token),
            params=params,
            timeout=20,
        )
        data = _safe_json(resp)
        if int(data.get("code") or 0) != 0:
            raise RuntimeError(
                f"飞书 find_by_department 失败: "
                f"code={data.get('code')} msg={data.get('msg')} dept={department_id}"
            )
        item = (data.get("data") or {}) if isinstance(data.get("data"), dict) else {}
        for u in item.get("items") or []:
            if isinstance(u, dict):
                users.append(u)
        page_token = str(item.get("page_token") or "")
        if not item.get("has_more") or not page_token:
            break
    return users


def _collect_open_ids_from_departments(
    token: str, dept_ids: list[str]
) -> tuple[list[str], list[str]]:
    open_ids: list[str] = []
    seen: set[str] = set()
    errors: list[str] = []
    for did in dept_ids:
        try:
            for u in _list_users_by_department(token, did):
                oid = str(u.get("open_id") or "").strip()
                if not oid or oid in seen:
                    continue
                seen.add(oid)
                open_ids.append(oid)
        except Exception as exc:
            errors.append(f"dept:{did}: {exc}")
    return open_ids, errors


def _get_user(token: str, open_id: str) -> dict[str, Any] | None:
    resp = requests.get(
        f"https://open.feishu.cn/open-apis/contact/v3/users/{open_id}",
        headers=_auth_headers(token),
        params={"user_id_type": "open_id"},
        timeout=15,
    )
    data = _safe_json(resp)
    if int(data.get("code") or 0) != 0:
        return None
    item = data.get("data") or {}
    user = item.get("user") if isinstance(item, dict) else None
    return user if isinstance(user, dict) else None


def _batch_get_users(token: str, open_ids: list[str]) -> list[dict[str, Any]]:
    users: list[dict[str, Any]] = []
    if not open_ids:
        return users

    def _one(oid: str) -> dict[str, Any] | None:
        try:
            return _get_user(token, oid)
        except Exception:
            return None

    workers = min(12, max(4, len(open_ids)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(_one, oid) for oid in open_ids]
        for fut in as_completed(futs):
            u = fut.result()
            if u:
                users.append(u)
    return users


def _index_users_by_name(
    users: list[dict[str, Any]],
) -> dict[str, list[dict[str, str]]]:
    by_name: dict[str, list[dict[str, str]]] = {}
    for u in users:
        user_obj = u.get("user") if isinstance(u.get("user"), dict) else u
        name = str(user_obj.get("name") or "").strip()
        open_id = str(user_obj.get("open_id") or "").strip()
        user_id = str(user_obj.get("user_id") or "").strip()
        if not name or not open_id:
            continue
        key = _norm_name(name)
        by_name.setdefault(key, []).append(
            {"name": name, "open_id": open_id, "user_id": user_id}
        )
    return by_name


def _set_memory_cache(
    by_name: dict[str, list[dict[str, str]]],
    *,
    from_db: bool = False,
    error: str = "",
) -> None:
    now = time.time()
    _DIR_CACHE["by_name"] = by_name
    _DIR_CACHE["expire_at"] = now + _dir_ttl_seconds()
    _DIR_CACHE["loaded_at"] = now
    _DIR_CACHE["user_count"] = sum(len(v) for v in by_name.values())
    _DIR_CACHE["error"] = error
    _DIR_CACHE["from_db"] = from_db


def _users_flat_from_by_name(
    by_name: dict[str, list[dict[str, str]]],
) -> list[dict[str, str]]:
    flat: list[dict[str, str]] = []
    seen: set[str] = set()
    for hits in by_name.values():
        for h in hits:
            oid = str(h.get("open_id") or "")
            if not oid or oid in seen:
                continue
            seen.add(oid)
            flat.append(
                {
                    "name": str(h.get("name") or ""),
                    "open_id": oid,
                    "user_id": str(h.get("user_id") or ""),
                }
            )
    return flat


def load_directory_from_db() -> dict[str, Any]:
    """从 MySQL 加载姓名索引到内存。"""
    try:
        from oversell_app.models import FeishuDirectoryCache

        row = FeishuDirectoryCache.get_solo()
        users = row.users if isinstance(row.users, list) else []
        by_name = _index_users_by_name(users)
        if not by_name:
            return {"ok": False, "cached": False, "user_count": 0, "source": "db_empty"}
        _set_memory_cache(by_name, from_db=True, error=row.last_error or "")
        synced_ts = row.synced_at.timestamp() if row.synced_at else 0.0
        return {
            "ok": True,
            "cached": True,
            "source": "db",
            "user_count": int(_DIR_CACHE["user_count"]),
            "synced_at": row.synced_at.isoformat() if row.synced_at else None,
            "age_hours": (
                round((time.time() - synced_ts) / 3600, 2) if synced_ts else None
            ),
        }
    except Exception as exc:
        return {"ok": False, "cached": False, "error": str(exc), "source": "db"}


def save_directory_to_db(
    by_name: dict[str, list[dict[str, str]]],
    *,
    scope_dept_count: int = 0,
    last_error: str = "",
) -> None:
    from django.utils import timezone
    from oversell_app.models import FeishuDirectoryCache

    flat = _users_flat_from_by_name(by_name)
    row = FeishuDirectoryCache.get_solo()
    row.users = flat
    row.user_count = len(flat)
    row.scope_dept_count = int(scope_dept_count or 0)
    row.last_error = str(last_error or "")[:512]
    row.synced_at = timezone.now()
    row.updated_at = timezone.now()
    row.save()


def is_directory_fresh() -> bool:
    try:
        from django.utils import timezone
        from oversell_app.models import FeishuDirectoryCache

        row = FeishuDirectoryCache.get_solo()
        if not row.synced_at or not row.user_count:
            return False
        ttl = timedelta(seconds=_dir_ttl_seconds())
        return row.synced_at >= timezone.now() - ttl
    except Exception:
        return False


def refresh_feishu_directory(*, force: bool = False) -> dict[str, Any]:
    """全量拉取通讯录（含各部门）写入 DB + 内存。"""
    now = time.time()
    if (
        not force
        and _DIR_CACHE.get("by_name")
        and float(_DIR_CACHE.get("expire_at") or 0) > now
    ):
        return {
            "ok": True,
            "cached": True,
            "source": "memory",
            "user_count": int(_DIR_CACHE.get("user_count") or 0),
        }

    if not force and is_directory_fresh():
        loaded = load_directory_from_db()
        if loaded.get("ok"):
            return loaded

    token = get_tenant_access_token()
    if not token:
        _DIR_CACHE["error"] = "empty_token"
        # 尝试退回旧 DB 缓存
        loaded = load_directory_from_db()
        if loaded.get("ok"):
            loaded["warning"] = "token_empty_used_stale_db"
            return loaded
        return {"ok": False, "error": "empty_token"}

    errors: list[str] = []
    open_ids: list[str] = []
    scope_depts: list[str] = []

    try:
        scopes = _list_scopes(token)
        open_ids.extend(scopes.get("user_ids") or [])
        scope_depts = list(scopes.get("department_ids") or [])
    except Exception as exc:
        errors.append(f"scopes: {exc}")

    try:
        all_depts = _collect_all_department_ids(token, scope_depts)
        dept_open_ids, dept_errs = _collect_open_ids_from_departments(
            token, all_depts
        )
        errors.extend(dept_errs[:10])
        open_ids.extend(dept_open_ids)
    except Exception as exc:
        errors.append(f"departments: {exc}")

    open_ids = _dedupe(open_ids)
    users = _batch_get_users(token, open_ids) if open_ids else []
    by_name = _index_users_by_name(users)

    if open_ids and not by_name:
        errors.append(
            "已拉到通讯录用户，但无姓名字段。请开通字段权限："
            "获取用户基本信息(contact:user.base:readonly)，发布后再试"
        )

    err_txt = "; ".join(errors[:5])
    if by_name:
        try:
            save_directory_to_db(
                by_name,
                scope_dept_count=len(scope_depts),
                last_error=err_txt,
            )
        except Exception as exc:
            errors.append(f"save_db: {exc}")
        _set_memory_cache(by_name, from_db=False, error=err_txt)
    else:
        # 拉取失败时尽量用旧缓存
        loaded = load_directory_from_db()
        if loaded.get("ok"):
            loaded["warning"] = "refresh_failed_used_stale_db"
            loaded["errors"] = errors[:10]
            return loaded
        _set_memory_cache({}, from_db=False, error=err_txt)

    return {
        "ok": bool(by_name),
        "cached": False,
        "source": "api",
        "user_count": int(_DIR_CACHE.get("user_count") or 0),
        "raw_user_count": len(open_ids),
        "scope_dept_count": len(scope_depts),
        "name_keys": len(by_name),
        "errors": errors[:10],
        "hint": (
            None
            if by_name
            else "需要权限 contact:user.base:readonly（获取用户基本信息）才能读到姓名并匹配"
        ),
    }


def ensure_feishu_directory_fresh(*, force: bool = False, verbose: bool = False) -> dict[str, Any]:
    """巡检调用：缓存未过期则只读库；过期才全量同步。"""
    if not str(getattr(cfg, "FEISHU_APP_ID", "") or "").strip():
        return {"ok": True, "skipped": "no_app"}
    if not force and is_directory_fresh():
        loaded = load_directory_from_db()
        if verbose:
            print(
                f"[oversell] 飞书通讯录缓存有效 "
                f"users={loaded.get('user_count')} age_h={loaded.get('age_hours')}"
            )
        return loaded
    if verbose:
        print("[oversell] 飞书通讯录缓存过期/为空，开始全量同步…")
    info = refresh_feishu_directory(force=True)
    if verbose:
        print(
            f"[oversell] 飞书通讯录同步完成 ok={info.get('ok')} "
            f"users={info.get('user_count')} source={info.get('source')}"
        )
    return info


def match_feishu_user_by_names(*candidates: str) -> dict[str, str] | None:
    """只读内存/DB 匹配，不触发全量拉部门。"""
    by_name: dict[str, list[dict[str, str]]] = _DIR_CACHE.get("by_name") or {}
    if not by_name:
        load_directory_from_db()
        by_name = _DIR_CACHE.get("by_name") or {}
    if not by_name:
        # 库空时才被迫拉一次
        refresh_feishu_directory(force=True)
        by_name = _DIR_CACHE.get("by_name") or {}

    tried: set[str] = set()
    for raw in candidates:
        name = str(raw or "").strip()
        if not name:
            continue
        key = _norm_name(name)
        if key in tried:
            continue
        tried.add(key)
        hits = by_name.get(key) or []
        if hits:
            return dict(hits[0])
    return None


def collect_shop_ids_from_payload(
    payload: dict[str, Any] | None,
    result: dict[str, Any] | None = None,
) -> list[str]:
    shops: list[str] = []
    seen: set[str] = set()

    def _add(sid: Any) -> None:
        s = str(sid or "").strip()
        if not s or s in seen:
            return
        seen.add(s)
        shops.append(s)

    for blob in (payload or {}, result or {}):
        for key in ("kept", "to_zero", "zeroed", "api_results"):
            rows = blob.get(key) or []
            if not isinstance(rows, list):
                continue
            for row in rows:
                if isinstance(row, dict):
                    _add(row.get("shop_id"))
        affected = blob.get("affected_shop_ids")
        if isinstance(affected, list):
            for sid in affected:
                _add(sid)
    return shops


def resolve_feishu_targets(
    shop_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    from django.contrib.auth import get_user_model

    from accounts.models import OperatorProfile, ShopAssignment

    def _profile_feishu_match_name(profile: Any, user: Any) -> str:
        stored = str(getattr(profile, "feishu_notify_name", "") or "").strip()
        display = str(getattr(profile, "display_name", "") or "").strip()
        username = str(getattr(user, "username", "") or "").strip()
        if stored and stored.casefold() != username.casefold():
            return stored
        if display:
            return display
        return stored or username

    User = get_user_model()
    targets: list[dict[str, Any]] = []
    seen_open_id: set[str] = set()
    unmatched: list[str] = []

    def _add_by_names(
        names: list[str],
        *,
        reason: str,
        system_user_id: int | None = None,
        username: str = "",
        display_name: str = "",
        role: str = "",
    ) -> None:
        hit = match_feishu_user_by_names(*names)
        if not hit:
            label = " / ".join([n for n in names if n]) or "(empty)"
            unmatched.append(f"{reason}:{label}")
            return
        open_id = str(hit.get("open_id") or "")
        if not open_id or open_id in seen_open_id:
            return
        seen_open_id.add(open_id)
        targets.append(
            {
                "receive_id": open_id,
                "receive_id_type": "open_id",
                "feishu_name": hit.get("name") or "",
                "user_id": system_user_id,
                "username": username,
                "display_name": display_name,
                "role": role,
                "reason": reason,
            }
        )

    shop_list = [str(s).strip() for s in (shop_ids or []) if str(s).strip()]
    if shop_list:
        assign_qs = (
            ShopAssignment.objects.filter(shop_id__in=shop_list)
            .select_related("user", "user__operator_profile")
        )
        for a in assign_qs:
            u = a.user
            profile = getattr(u, "operator_profile", None)
            if profile is None or profile.status != OperatorProfile.ST_APPROVED:
                continue
            notify_name = _profile_feishu_match_name(profile, u)
            _add_by_names(
                [
                    notify_name,
                    profile.display_name or "",
                    u.username or "",
                ],
                reason=f"shop:{a.shop_id}",
                system_user_id=u.id,
                username=u.username or "",
                display_name=profile.display_name or "",
                role=profile.role,
            )

    admin_names = parse_name_list(getattr(cfg, "FEISHU_NOTIFY_USERNAMES", "") or "")
    for uname in admin_names:
        user = (
            User.objects.filter(username=uname)
            .select_related("operator_profile")
            .first()
        )
        if user is not None:
            profile = getattr(user, "operator_profile", None)
            notify_name = ""
            if profile is not None:
                notify_name = _profile_feishu_match_name(profile, user)
            _add_by_names(
                [
                    notify_name,
                    (profile.display_name if profile else "") or "",
                    user.username or "",
                    uname,
                ],
                reason="admin_list",
                system_user_id=user.id,
                username=user.username or "",
                display_name=(profile.display_name if profile else "") or "",
                role=(profile.role if profile else "") or "",
            )
        else:
            _add_by_names([uname], reason="admin_list", username=uname)

    _DIR_CACHE["last_unmatched"] = unmatched
    return targets


def send_feishu_text_to_targets(
    text: str,
    targets: list[dict[str, Any]],
) -> dict[str, Any]:
    if not targets:
        return {
            "ok": True,
            "sent": 0,
            "failed": 0,
            "errors": [],
            "skipped": "no_receivers",
            "unmatched": list(_DIR_CACHE.get("last_unmatched") or []),
        }
    if not str(getattr(cfg, "FEISHU_APP_ID", "") or "").strip():
        return {
            "ok": True,
            "sent": 0,
            "failed": 0,
            "errors": [],
            "skipped": "no_app",
        }

    token = get_tenant_access_token()
    if not token:
        return {
            "ok": False,
            "sent": 0,
            "failed": len(targets),
            "errors": ["empty_token"],
        }

    content = json.dumps({"text": str(text or "")}, ensure_ascii=False)
    headers = _auth_headers(token)
    sent = 0
    failed = 0
    errors: list[str] = []
    for t in targets:
        rid = str(t.get("receive_id") or "")
        id_type = str(t.get("receive_id_type") or "open_id")
        url = (
            "https://open.feishu.cn/open-apis/im/v1/messages"
            f"?receive_id_type={id_type}"
        )
        try:
            resp = requests.post(
                url,
                headers=headers,
                json={
                    "receive_id": rid,
                    "msg_type": "text",
                    "content": content,
                },
                timeout=15,
            )
            data = resp.json() if resp.content else {}
            if int(data.get("code") or 0) != 0:
                failed += 1
                label = t.get("username") or t.get("feishu_name") or rid
                errors.append(f"{label}: {data.get('msg') or data}")
            else:
                sent += 1
        except Exception as exc:
            failed += 1
            errors.append(f"{rid}: {exc}")

    return {
        "ok": failed == 0,
        "sent": sent,
        "failed": failed,
        "errors": errors[:20],
        "unmatched": list(_DIR_CACHE.get("last_unmatched") or []),
        "directory_users": int(_DIR_CACHE.get("user_count") or 0),
        "targets": [
            {
                "receive_id": t.get("receive_id"),
                "feishu_name": t.get("feishu_name"),
                "username": t.get("username"),
                "reason": t.get("reason"),
            }
            for t in targets
        ],
    }


def _fmt_listing_lines(
    rows: list[Any] | None,
    *,
    limit: int = 8,
    with_qty: bool = False,
) -> list[str]:
    lines: list[str] = []
    items = [r for r in (rows or []) if isinstance(r, dict)]
    for i, r in enumerate(items[:limit]):
        shop = str(r.get("shop_id") or "?")
        seller = str(r.get("seller_sku") or r.get("sellerSku") or "-")
        v = r.get("v")
        try:
            v_txt = f"{float(v):.2f}" if v is not None else "-"
        except (TypeError, ValueError):
            v_txt = "-"
        qty = r.get("allocate_qty")
        if qty is None:
            qty = r.get("qty")
        extra = f" 分配={qty}" if with_qty and qty is not None else ""
        lines.append(f"  {i + 1}. [{shop}] {seller} 日销={v_txt}{extra}")
    rest = len(items) - limit
    if rest > 0:
        lines.append(f"  …另有 {rest} 条")
    if not lines:
        lines.append("  （无）")
    return lines


FEISHU_TEXT_CHUNK_SIZE = 12000


def _split_feishu_text(text: str, *, max_len: int = FEISHU_TEXT_CHUNK_SIZE) -> list[str]:
    body = str(text or "").strip()
    if not body:
        return [""]
    if len(body) <= max_len:
        return [body]
    chunks: list[str] = []
    buf: list[str] = []
    size = 0
    for line in body.split("\n"):
        add = len(line) + (1 if buf else 0)
        if buf and size + add > max_len:
            chunks.append("\n".join(buf))
            buf = [line]
            size = len(line)
            continue
        buf.append(line)
        size += add
    if buf:
        chunks.append("\n".join(buf))
    return chunks or [body[:max_len]]


def _normalize_manual_link_row(row: dict[str, Any]) -> dict[str, Any] | None:
    shop = str(row.get("shop_id") or "").strip()
    if not shop:
        return None
    seller = str(row.get("seller_sku") or row.get("sellerSku") or "-").strip() or "-"
    pid = str(row.get("product_id") or "").strip()
    sid = str(row.get("sku_id") or "").strip()
    to_qty = row.get("to")
    if to_qty is None:
        to_qty = row.get("inventory")
    if to_qty is None:
        to_qty = row.get("allocate_qty")
    if to_qty is None and row.get("quantities"):
        qs = row.get("quantities")
        if isinstance(qs, list) and qs:
            to_qty = qs[0]
    from_qty = row.get("from")
    ok = row.get("ok")
    skipped = row.get("skipped")
    return {
        "shop_id": shop,
        "seller_sku": seller,
        "product_id": pid,
        "sku_id": sid,
        "from": from_qty,
        "to": to_qty,
        "ok": ok,
        "skipped": skipped,
        "local_sku": str(row.get("local_sku") or "").strip(),
    }


def _collect_manual_action_links(result: dict[str, Any] | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str]] = set()
    blob = dict(result or {})

    def _add(raw: Any, *, local_sku: str = "") -> None:
        if not isinstance(raw, dict):
            return
        row = dict(raw)
        if local_sku and not row.get("local_sku"):
            row["local_sku"] = local_sku
        norm = _normalize_manual_link_row(row)
        if norm is None:
            return
        key = (
            norm["shop_id"],
            norm["seller_sku"],
            norm["product_id"],
            norm["sku_id"],
        )
        if key in seen:
            return
        seen.add(key)
        out.append(norm)

    for r in blob.get("api_results") or []:
        _add(r)
    for item in blob.get("items") or []:
        if not isinstance(item, dict):
            continue
        sku = str(item.get("local_sku") or "").strip()
        for d in item.get("details") or []:
            _add(d, local_sku=sku)
        for r in item.get("api_results") or []:
            _add(r, local_sku=sku)
    return out


def _format_manual_link_lines(links: list[dict[str, Any]], *, action: str) -> list[str]:
    if not links:
        return ["  （无链接明细）"]
    is_replenish = action == "replenish"
    lines: list[str] = []
    for i, lk in enumerate(links, start=1):
        shop = lk.get("shop_id") or "?"
        seller = lk.get("seller_sku") or "-"
        local = lk.get("local_sku") or ""
        local_part = f" local={local}" if local else ""
        if is_replenish:
            fr = lk.get("from")
            to = lk.get("to")
            qty_part = f"{fr}→{to}"
            if fr is not None and to is not None:
                try:
                    delta = int(to) - int(fr)
                    if delta > 0:
                        qty_part += f" (+{delta})"
                except (TypeError, ValueError):
                    pass
        else:
            to = lk.get("to")
            qty_part = f"→{to}" if to is not None else "→0"
        flag = ""
        if lk.get("skipped"):
            flag = " [跳过]"
        elif lk.get("ok") is False:
            flag = " [失败]"
        lines.append(f"  {i}. [{shop}] {seller}{local_part} {qty_part}{flag}")
    return lines


def build_manual_inventory_notify_text(
    *,
    action: str,
    ok: bool,
    cancelled: bool = False,
    dry_run: bool = False,
    created_by: str = "",
    result: dict[str, Any] | None = None,
    job_id: int | None = None,
    mode: str = "",
    local_sku: str = "",
) -> str:
    """人工一键调零 / 待补货推送 飞书文案（含全部店铺与链接文本清单）。"""
    r = dict(result or {})
    links = _collect_manual_action_links(r)
    shops = collect_shop_ids_from_payload(None, r)
    for lk in links:
        sid = str(lk.get("shop_id") or "").strip()
        if sid and sid not in shops:
            shops.append(sid)

    if action == "replenish":
        title = "人工补货"
        sku_n = int(r.get("sku_count") or 0)
        ok_sku = int(r.get("success_skus") or 0)
        link_n = int(r.get("link_updates") or 0)
        summary_line = (
            f"SKU {ok_sku}/{sku_n} 成功 · 链接 {link_n} · "
            f"清除待补 {int(r.get('pending_cleared') or 0)}"
        )
        if int(r.get("delta_capped") or 0) > 0:
            summary_line += f" · delta重算 {int(r['delta_capped'])}"
        if r.get("live_fetch_error"):
            summary_line += f" · 实时库存异常"
    else:
        title = "人工调零"
        if mode == "one" or local_sku:
            summary_line = (
                f"SKU {local_sku or r.get('local_sku') or '—'} · "
                f"链接 {int(r.get('link_update_count') or len(links))} · "
                f"成功 {int(r.get('success_count') or 0)} · "
                f"已是0跳过 {int(r.get('skipped_already_zero_count') or 0)}"
            )
        else:
            summary_line = (
                f"零库存共同体 {int(r.get('sku_count') or 0)} · "
                f"链接 {int(r.get('link_update_count') or len(links))} · "
                f"成功 {int(r.get('success_count') or 0)} · "
                f"已是0跳过 {int(r.get('skipped_already_zero_count') or 0)}"
            )
            if r.get("truncated"):
                summary_line += f" · 已截断 limit={r.get('limit_skus')}"

    if cancelled:
        status = "已取消"
    elif ok:
        status = "成功"
    else:
        status = "失败"

    mode_tag = "演练 DRY_RUN" if dry_run else "实改 LIVE"
    lines = [
        f"【防超卖·{title}·{status}】[{mode_tag}]",
    ]
    if created_by:
        lines.append(f"操作人: {created_by}")
    if job_id is not None:
        lines.append(f"任务ID: {job_id}")
    lines.append(summary_line)
    if shops:
        shop_txt = "、".join(shops)
        lines.append(f"【涉及店铺 {len(shops)} 个】")
        lines.append(shop_txt)
    else:
        lines.append("【涉及店铺】（未识别）")

    lines.append(f"【链接明细 共 {len(links)} 条】")
    lines.extend(_format_manual_link_lines(links, action=action))

    err = str(r.get("error") or "").strip()
    if err and not ok:
        lines.append(f"失败原因: {err[:500]}")
    warn = str(r.get("warning") or "").strip()
    if warn:
        lines.append(f"提示: {warn[:500]}")
    skipped_pre = r.get("skipped_precheck") or []
    if skipped_pre:
        lines.append(f"【预检跳过 {len(skipped_pre)} 个 SKU】")
        for i, row in enumerate(skipped_pre[:30], start=1):
            if not isinstance(row, dict):
                continue
            lines.append(
                f"  {i}. {row.get('local_sku') or '?'}: "
                f"{str(row.get('reason') or '')[:120]}"
            )
        rest = len(skipped_pre) - 30
        if rest > 0:
            lines.append(f"  …另有 {rest} 个")

    lines.append("请到门户防超卖页核对任务进度与 ActionLog。")
    return "\n".join(lines)


def send_feishu_text_chunked(
    text: str,
    targets: list[dict[str, Any]],
) -> dict[str, Any]:
    chunks = _split_feishu_text(text)
    merged: dict[str, Any] = {
        "ok": True,
        "sent": 0,
        "failed": 0,
        "errors": [],
        "chunks": len(chunks),
        "targets": [],
    }
    for i, chunk in enumerate(chunks):
        prefix = f"({i + 1}/{len(chunks)})\n" if len(chunks) > 1 else ""
        part = send_feishu_text_to_targets(prefix + chunk, targets)
        merged["sent"] += int(part.get("sent") or 0)
        merged["failed"] += int(part.get("failed") or 0)
        merged["errors"].extend(list(part.get("errors") or [])[:10])
        if part.get("targets"):
            merged["targets"] = part["targets"]
        if not part.get("ok", True):
            merged["ok"] = False
    merged["errors"] = merged["errors"][:20]
    return merged


def notify_manual_inventory_action(
    *,
    action: str,
    ok: bool,
    cancelled: bool = False,
    dry_run: bool = False,
    created_by: str = "",
    result: dict[str, Any] | None = None,
    job_id: int | None = None,
    mode: str = "",
    local_sku: str = "",
) -> dict[str, Any]:
    """人工调零 / 待补货推送完成后通知绑定运营与管理员。"""
    if cancelled:
        return {"ok": True, "skipped": "cancelled", "sent": 0}

    r = dict(result or {})
    shops = collect_shop_ids_from_payload(None, r)
    for lk in _collect_manual_action_links(r):
        sid = str(lk.get("shop_id") or "").strip()
        if sid and sid not in shops:
            shops.append(sid)

    if not (_DIR_CACHE.get("by_name") or {}):
        load_directory_from_db()

    text = build_manual_inventory_notify_text(
        action=action,
        ok=ok,
        cancelled=cancelled,
        dry_run=dry_run,
        created_by=created_by,
        result=r,
        job_id=job_id,
        mode=mode,
        local_sku=local_sku,
    )
    try:
        targets = resolve_feishu_targets(shops)
        out = send_feishu_text_chunked(text, targets)
        out["shop_ids"] = shops
        out["action"] = action
        return out
    except Exception as exc:
        print(f"[oversell] 人工库存飞书推送异常: {exc}")
        return {"ok": False, "sent": 0, "failed": 1, "errors": [str(exc)]}


def build_inventory_notify_text(
    *,
    local_sku: str,
    title: str,
    body: str,
    dry_run: bool,
    ok: bool,
    auto: bool = False,
    detail: str = "",
    shop_ids: list[str] | None = None,
    payload: dict[str, Any] | None = None,
    result: dict[str, Any] | None = None,
    message_id: int | None = None,
) -> str:
    """组装更详细的飞书文本。"""
    p = dict(payload or {})
    r = dict(result or {})
    shops = list(shop_ids or [])
    if not shops:
        shops = collect_shop_ids_from_payload(p, r)

    mode = "演练 DRY_RUN" if dry_run else "实改 LIVE"
    status = "成功" if ok else "失败"
    trigger = "自动执行" if auto or p.get("auto_executed") or r.get("auto_executed") else "人工确认"

    avail = p.get("avail", r.get("community_avail", r.get("avail")))
    v = p.get("v")
    days_left = p.get("days_left")
    keep_top_n = p.get("keep_top_n")
    sales_tag = p.get("sales_tag") or ""
    life_tag = p.get("life_tag") or ""

    kept = r.get("kept") or p.get("kept") or []
    zeroed = r.get("zeroed") or r.get("to_zero") or p.get("to_zero") or p.get("zeroed") or []
    api_results = r.get("api_results") if isinstance(r.get("api_results"), list) else []
    # 紧急全关（预算击穿/空仓出单）走 zero_links，无 TopN kept/zeroed
    is_emergency_zero = bool(api_results) or (
        r.get("success_count") is not None and r.get("link_update_count") is not None
    )
    if is_emergency_zero and not zeroed and api_results:
        zeroed = [
            {
                "shop_id": row.get("shop_id"),
                "seller_sku": row.get("seller_sku") or "",
                "product_id": row.get("product_id"),
                "sku_id": row.get("sku_id"),
            }
            for row in api_results
            if isinstance(row, dict) and row.get("ok")
        ]
        if not shops:
            shops = collect_shop_ids_from_payload(p, r)

    def _num(x: Any, digits: int = 1) -> str:
        if x is None or x == "":
            return "—"
        try:
            return f"{float(x):.{digits}f}"
        except (TypeError, ValueError):
            return str(x)

    shop_txt = "、".join(shops[:10]) if shops else "（未识别）"
    if len(shops) > 10:
        shop_txt += f" 等{len(shops)}店"

    if is_emergency_zero:
        success_n = int(r.get("success_count") or len(zeroed) or 0)
        link_n = int(r.get("link_update_count") or len(api_results) or success_n)
        result_line = f"结果: 紧急全关 · 成功调零 {success_n}/{link_n} 条链接"
        top_n_line = "保留 TopN: 紧急全关(不保留)"
    else:
        result_line = (
            f"结果: 保留 {len(kept) if isinstance(kept, list) else 0} 条 · "
            f"调零 {len(zeroed) if isinstance(zeroed, list) else 0} 条"
        )
        top_n_line = f"保留 TopN: {keep_top_n if keep_top_n is not None else '—'}"

    lines = [
        f"【防超卖·调库存·{status}】[{mode}][{trigger}]",
        f"SKU: {local_sku}",
    ]
    if message_id is not None:
        lines.append(f"消息ID: {message_id}")
    if title:
        lines.append(f"标题: {title}")
    tag_bits = [x for x in (sales_tag, life_tag) if x]
    if tag_bits:
        lines.append(f"标签: {' / '.join(tag_bits)}")
    lines.extend(
        [
            f"真库存 avail: {avail if avail is not None else '—'}",
            f"加权日销 V: {_num(v, 2)}",
            f"可卖天数: {_num(days_left, 1)}",
            top_n_line,
            f"受影响店铺({len(shops)}): {shop_txt}",
            result_line,
        ]
    )
    if body:
        lines.append(f"说明: {str(body).strip()[:300]}")
    if detail and str(detail).strip() != str(body or "").strip():
        lines.append(str(detail).strip()[:300])
    if not ok:
        err = r.get("error") or p.get("error") or "未知错误"
        lines.append(f"失败原因: {err}")

    if not is_emergency_zero:
        lines.append("【保留链接】")
        lines.extend(_fmt_listing_lines(kept if isinstance(kept, list) else [], with_qty=True))
    lines.append("【调零链接】")
    lines.extend(_fmt_listing_lines(zeroed if isinstance(zeroed, list) else [], limit=10))
    lines.append("请到门户消息中心核对详情（通知类看「未读」，勿只看「待执行」）。")
    return "\n".join(lines)


def notify_inventory_result(
    *,
    local_sku: str,
    title: str,
    body: str,
    dry_run: bool,
    ok: bool,
    detail: str = "",
    shop_ids: list[str] | None = None,
    payload: dict[str, Any] | None = None,
    result: dict[str, Any] | None = None,
    message_id: int | None = None,
    auto: bool = False,
) -> dict[str, Any]:
    shops = list(shop_ids or [])
    if not shops:
        shops = collect_shop_ids_from_payload(payload, result)

    # 发送前只确保内存/DB 有索引，不强制全量拉部门
    if not (_DIR_CACHE.get("by_name") or {}):
        load_directory_from_db()

    text = build_inventory_notify_text(
        local_sku=local_sku,
        title=title,
        body=body,
        dry_run=dry_run,
        ok=ok,
        auto=auto,
        detail=detail,
        shop_ids=shops,
        payload=payload,
        result=result,
        message_id=message_id,
    )

    try:
        targets = resolve_feishu_targets(shops)
        out = send_feishu_text_to_targets(text, targets)
        out["shop_ids"] = shops
        return out
    except Exception as exc:
        print(f"[oversell] 飞书推送异常: {exc}")
        return {"ok": False, "sent": 0, "failed": 1, "errors": [str(exc)]}


def _sku_links_notify_excel_threshold() -> int:
    return max(
        5,
        int(getattr(cfg, "FEISHU_SKU_LINKS_NOTIFY_EXCEL_MIN_LINKS", 20) or 20),
    )


def _sku_links_notify_text_link_limit() -> int:
    return max(
        5,
        int(getattr(cfg, "FEISHU_SKU_LINKS_NOTIFY_TEXT_LINK_LIMIT", 30) or 30),
    )


def _build_sku_links_detail_rows(
    updates: list[dict[str, Any]] | None,
    api_results: list[dict[str, Any]] | None,
    *,
    default_local_sku: str = "",
) -> list[dict[str, Any]]:
    """合并 updates + api_results → 逐链接明细（含 local/seller SKU）。"""
    from .adjust_log import _lookup_listing_meta, _shop_name_map

    api_by_key: dict[tuple[str, str, str], dict[str, Any]] = {}

    def _ingest_api(ar: dict[str, Any]) -> None:
        sh = str(ar.get("shop_id") or "").strip()
        pid = str(ar.get("product_id") or "").strip()
        if not sh or not pid:
            return
        skus = [str(x) for x in (ar.get("skus") or []) if str(x or "").strip()]
        qtys = list(ar.get("quantities") or [])
        sid_one = str(ar.get("sku_id") or "").strip()
        if sid_one:
            skus = [sid_one]
            if ar.get("quantity") is not None:
                qtys = [ar.get("quantity")]
        if not skus and sid_one:
            skus = [sid_one]
        for i, sid in enumerate(skus):
            key = (sh, pid, sid)
            qty_after = qtys[i] if i < len(qtys) else ar.get("quantity")
            api_by_key[key] = {
                "ok": ar.get("ok"),
                "skipped": ar.get("skipped"),
                "error": str(ar.get("error") or ""),
                "qty_after": qty_after,
            }

    for ar in api_results or []:
        if isinstance(ar, dict):
            _ingest_api(ar)

    rows: list[dict[str, Any]] = []
    keys: set[tuple[str, str, str]] = set()
    for u in updates or []:
        if not isinstance(u, dict):
            continue
        sh = str(u.get("shop_id") or "").strip()
        pid = str(u.get("product_id") or "").strip()
        sid = str(u.get("sku_id") or "").strip()
        if not sh or not pid or not sid:
            continue
        key = (sh, pid, sid)
        keys.add(key)
        api = api_by_key.get(key) or {}
        qty_after = u.get("quantity")
        if qty_after is None:
            qty_after = api.get("qty_after")
        rows.append(
            {
                "shop_id": sh,
                "product_id": pid,
                "sku_id": sid,
                "local_sku": str(u.get("local_sku") or default_local_sku or "").strip(),
                "seller_sku": str(u.get("seller_sku") or "").strip(),
                "qty_before": u.get("qty_before")
                if u.get("qty_before") is not None
                else u.get("from"),
                "qty_after": qty_after,
                "ok": api.get("ok"),
                "skipped": api.get("skipped"),
                "error": api.get("error") or "",
            }
        )

    if not rows and api_by_key:
        for key, api in api_by_key.items():
            sh, pid, sid = key
            keys.add(key)
            rows.append(
                {
                    "shop_id": sh,
                    "product_id": pid,
                    "sku_id": sid,
                    "local_sku": default_local_sku,
                    "seller_sku": "",
                    "qty_before": None,
                    "qty_after": api.get("qty_after"),
                    "ok": api.get("ok"),
                    "skipped": api.get("skipped"),
                    "error": api.get("error") or "",
                }
            )

    if keys:
        meta = _lookup_listing_meta(keys)
        shops = _shop_name_map({k[0] for k in keys})
        for r in rows:
            k = (r["shop_id"], r["product_id"], r["sku_id"])
            hit = meta.get(k) or {}
            if not r["local_sku"]:
                r["local_sku"] = str(hit.get("local_sku") or default_local_sku or "")
            if not r["seller_sku"]:
                r["seller_sku"] = str(hit.get("seller_sku") or "")
            r["shop_name"] = shops.get(r["shop_id"], r["shop_id"])

    return rows


def _write_sku_links_inventory_excel(
    path: Path,
    *,
    action_code: str,
    local_sku: str,
    quantity: int | None,
    created_by: str,
    rows: list[dict[str, Any]],
    summary: dict[str, Any],
) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws_sum = wb.active
    ws_sum.title = "摘要"
    header_font = Font(bold=True)
    action_label = "批量设库存" if action_code == "bulk_set" else "手动改库存"
    ws_sum.append(["项目", "值"])
    for c in ws_sum[1]:
        c.font = header_font
    for k, v in [
        ("操作类型", action_label),
        ("本地SKU", local_sku or "—"),
        ("目标库存", quantity if quantity is not None else "—"),
        ("操作人", created_by or "—"),
        ("执行时间", datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        ("链接总数", summary.get("link_total")),
        ("成功", summary.get("success_count")),
        ("失败", summary.get("fail_count")),
        ("跳过", summary.get("skipped_count")),
        ("涉及店铺数", summary.get("shop_count")),
        ("本地SKU数", summary.get("local_sku_count")),
        ("卖家SKU数", summary.get("seller_sku_count")),
    ]:
        ws_sum.append([k, v])

    ws = wb.create_sheet("链接明细")
    headers = [
        "本地SKU",
        "卖家SKU",
        "店铺ID",
        "店铺名",
        "商品ID",
        "SKU ID",
        "改前库存",
        "改后库存",
        "结果",
        "备注",
    ]
    ws.append(headers)
    for c in ws[1]:
        c.font = header_font
    for r in rows:
        ok = r.get("ok")
        skipped = r.get("skipped")
        if skipped:
            status = "跳过"
        elif ok is False:
            status = "失败"
        elif ok is True:
            status = "成功"
        else:
            status = "—"
        ws.append(
            [
                r.get("local_sku"),
                r.get("seller_sku"),
                r.get("shop_id"),
                r.get("shop_name"),
                r.get("product_id"),
                r.get("sku_id"),
                r.get("qty_before"),
                r.get("qty_after"),
                status,
                r.get("error") or "",
            ]
        )

    for sheet in (ws_sum, ws):
        for col in range(1, sheet.max_column + 1):
            letter = get_column_letter(col)
            max_len = 10
            for row_idx in range(1, min(sheet.max_row, 300) + 1):
                val = sheet.cell(row_idx, col).value
                if val is not None:
                    max_len = max(max_len, min(len(str(val)), 48))
            sheet.column_dimensions[letter].width = min(max_len + 2, 42)

    wb.save(path)


def upload_feishu_im_file(path: Path, *, file_name: str) -> str:
    """上传文件到飞书 IM，返回 file_key。"""
    token = get_tenant_access_token()
    if not token:
        raise RuntimeError("empty_feishu_token")
    headers = {"Authorization": f"Bearer {token}"}
    with path.open("rb") as fh:
        resp = requests.post(
            "https://open.feishu.cn/open-apis/im/v1/files",
            headers=headers,
            data={"file_type": "stream", "file_name": file_name},
            files={"file": (file_name, fh)},
            timeout=120,
        )
    data = resp.json() if resp.content else {}
    if int(data.get("code") or 0) != 0:
        raise RuntimeError(data.get("msg") or data)
    file_key = str((data.get("data") or {}).get("file_key") or "").strip()
    if not file_key:
        raise RuntimeError("empty_file_key")
    return file_key


def send_feishu_file_to_targets(
    file_key: str,
    targets: list[dict[str, Any]],
) -> dict[str, Any]:
    if not targets or not file_key:
        return {"ok": True, "sent": 0, "failed": 0, "errors": [], "skipped": "no_targets"}
    token = get_tenant_access_token()
    if not token:
        return {"ok": True, "sent": 0, "failed": 0, "errors": [], "skipped": "no_app"}

    content = json.dumps({"file_key": file_key}, ensure_ascii=False)
    headers = _auth_headers(token)
    sent = 0
    failed = 0
    errors: list[str] = []
    for t in targets:
        rid = str(t.get("receive_id") or "")
        id_type = str(t.get("receive_id_type") or "open_id")
        url = (
            "https://open.feishu.cn/open-apis/im/v1/messages"
            f"?receive_id_type={id_type}"
        )
        try:
            resp = requests.post(
                url,
                headers=headers,
                json={
                    "receive_id": rid,
                    "msg_type": "file",
                    "content": content,
                },
                timeout=30,
            )
            data = resp.json() if resp.content else {}
            if int(data.get("code") or 0) != 0:
                failed += 1
                label = t.get("username") or t.get("feishu_name") or rid
                errors.append(f"{label}: {data.get('msg') or data}")
            else:
                sent += 1
        except Exception as exc:
            failed += 1
            errors.append(f"{rid}: {exc}")
    return {
        "ok": failed == 0,
        "sent": sent,
        "failed": failed,
        "errors": errors[:20],
    }


def build_sku_links_inventory_notify_text(
    *,
    action_code: str,
    local_sku: str,
    quantity: int | None,
    dry_run: bool,
    ok: bool,
    created_by: str,
    rows: list[dict[str, Any]],
    note: str = "",
    error: str = "",
    extra: dict[str, Any] | None = None,
    include_link_lines: bool = True,
    text_link_limit: int | None = None,
) -> str:
    action_label = "批量设库存" if action_code == "bulk_set" else "手动改库存"
    status = "成功" if ok else "失败"
    mode_tag = "演练 DRY_RUN" if dry_run else "实改 LIVE"

    local_skus = sorted({str(r.get("local_sku") or "").strip() for r in rows if r.get("local_sku")})
    seller_skus = sorted({str(r.get("seller_sku") or "").strip() for r in rows if r.get("seller_sku")})
    shops = sorted({str(r.get("shop_id") or "").strip() for r in rows if r.get("shop_id")})

    success_n = sum(1 for r in rows if r.get("ok") is True and not r.get("skipped"))
    fail_n = sum(1 for r in rows if r.get("ok") is False and not r.get("skipped"))
    skip_n = sum(1 for r in rows if r.get("skipped"))

    lines = [
        f"【SKU链接·{action_label}·{status}】[{mode_tag}]",
        f"执行时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
    ]
    if created_by:
        lines.append(f"操作人: {created_by}")
    if local_sku:
        lines.append(f"主本地SKU: {local_sku}")
    if quantity is not None:
        lines.append(f"目标库存: {quantity}")
    lines.append(
        f"汇总: 链接 {len(rows)} 条 · 成功 {success_n} · 失败 {fail_n} · 跳过 {skip_n}"
    )
    if shops:
        shop_txt = "、".join(shops[:15])
        if len(shops) > 15:
            shop_txt += f" 等{len(shops)}店"
        lines.append(f"涉及店铺({len(shops)}): {shop_txt}")

    lines.append(f"【本地SKU 共 {len(local_skus)} 个】")
    if local_skus:
        for i, s in enumerate(local_skus[:50], start=1):
            lines.append(f"  {i}. {s}")
        if len(local_skus) > 50:
            lines.append(f"  …另有 {len(local_skus) - 50} 个")
    else:
        lines.append("  （无）")

    lines.append(f"【卖家SKU 共 {len(seller_skus)} 个】")
    if seller_skus:
        for i, s in enumerate(seller_skus[:50], start=1):
            lines.append(f"  {i}. {s}")
        if len(seller_skus) > 50:
            lines.append(f"  …另有 {len(seller_skus) - 50} 个")
    else:
        lines.append("  （无）")

    limit = text_link_limit if text_link_limit is not None else _sku_links_notify_text_link_limit()
    if include_link_lines and rows:
        lines.append(f"【链接明细 共 {len(rows)} 条】")
        for i, r in enumerate(rows[:limit], start=1):
            shop = r.get("shop_name") or r.get("shop_id") or "?"
            local = r.get("local_sku") or "—"
            seller = r.get("seller_sku") or "—"
            pid = r.get("product_id") or ""
            sid = r.get("sku_id") or ""
            qb = r.get("qty_before")
            qa = r.get("qty_after")
            qty_part = f"{qb}→{qa}" if qb is not None else f"→{qa}"
            flag = ""
            if r.get("skipped"):
                flag = " [跳过]"
            elif r.get("ok") is False:
                flag = " [失败]"
            lines.append(
                f"  {i}. [{shop}] local={local} seller={seller} "
                f"pid={pid} skuid={sid} {qty_part}{flag}"
            )
        rest = len(rows) - limit
        if rest > 0:
            lines.append(f"  …另有 {rest} 条（见 Excel 附件）")
    elif rows and not include_link_lines:
        lines.append(f"【链接明细】共 {len(rows)} 条，详见 Excel 附件")

    x = dict(extra or {})
    if x.get("rejected_cross_community_count"):
        lines.append(f"跨共同体剔除: {x['rejected_cross_community_count']} 条")
    if x.get("combo_forced_zero_count"):
        lines.append(f"组合缺货强制设0: {x['combo_forced_zero_count']} 条")
    if x.get("incomplete_count"):
        lines.append(f"缺 ID 跳过: {x['incomplete_count']} 条")
    if note:
        lines.append(f"说明: {str(note).strip()[:400]}")
    if error and not ok:
        lines.append(f"失败原因: {str(error).strip()[:400]}")
    lines.append("请到门户 SKU 链接页 / 库存调整日志核对详情。")
    return "\n".join(lines)


def notify_sku_links_inventory_action(
    *,
    action_code: str,
    local_sku: str = "",
    quantity: int | None = None,
    dry_run: bool = False,
    ok: bool = True,
    created_by: str = "",
    updates: list[dict[str, Any]] | None = None,
    api_results: list[dict[str, Any]] | None = None,
    note: str = "",
    error: str = "",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """SKU 链接页：手动改库存 / 批量设库存完成后飞书通知（链接多时用 Excel）。"""
    if dry_run:
        return {"ok": True, "skipped": "dry_run", "sent": 0}
    if action_code not in ("manual_one", "bulk_set"):
        return {"ok": True, "skipped": "action", "sent": 0}

    rows = _build_sku_links_detail_rows(
        updates,
        api_results,
        default_local_sku=local_sku,
    )
    shops = sorted({str(r.get("shop_id") or "").strip() for r in rows if r.get("shop_id")})
    if not (_DIR_CACHE.get("by_name") or {}):
        load_directory_from_db()

    excel_threshold = _sku_links_notify_excel_threshold()
    use_excel = len(rows) >= excel_threshold

    summary = {
        "link_total": len(rows),
        "success_count": sum(1 for r in rows if r.get("ok") is True and not r.get("skipped")),
        "fail_count": sum(1 for r in rows if r.get("ok") is False and not r.get("skipped")),
        "skipped_count": sum(1 for r in rows if r.get("skipped")),
        "shop_count": len(shops),
        "local_sku_count": len({r.get("local_sku") for r in rows if r.get("local_sku")}),
        "seller_sku_count": len({r.get("seller_sku") for r in rows if r.get("seller_sku")}),
    }

    text = build_sku_links_inventory_notify_text(
        action_code=action_code,
        local_sku=local_sku,
        quantity=quantity,
        dry_run=dry_run,
        ok=ok,
        created_by=created_by,
        rows=rows,
        note=note,
        error=error,
        extra=extra,
        include_link_lines=not use_excel,
    )

    out: dict[str, Any] = {
        "action_code": action_code,
        "link_count": len(rows),
        "excel": use_excel,
    }
    try:
        targets = resolve_feishu_targets(shops)
        text_out = send_feishu_text_chunked(text, targets)
        out.update(text_out)

        if use_excel and rows and str(getattr(cfg, "FEISHU_APP_ID", "") or "").strip():
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            sku_part = (local_sku or "multi")[:32].replace("/", "_")
            file_name = f"库存调整_{action_code}_{sku_part}_{ts}.xlsx"
            tmp_path = Path(tempfile.gettempdir()) / file_name
            try:
                _write_sku_links_inventory_excel(
                    tmp_path,
                    action_code=action_code,
                    local_sku=local_sku,
                    quantity=quantity,
                    created_by=created_by,
                    rows=rows,
                    summary=summary,
                )
                file_key = upload_feishu_im_file(tmp_path, file_name=file_name)
                file_out = send_feishu_file_to_targets(file_key, targets)
                out["file"] = file_out
                out["file_name"] = file_name
                if not file_out.get("ok", True):
                    out["ok"] = False
            finally:
                try:
                    tmp_path.unlink(missing_ok=True)
                except Exception:
                    pass
        out["shop_ids"] = shops
        return out
    except Exception as exc:
        print(f"[oversell] SKU链接库存飞书推送异常: {exc}")
        return {"ok": False, "sent": 0, "failed": 1, "errors": [str(exc)]}
