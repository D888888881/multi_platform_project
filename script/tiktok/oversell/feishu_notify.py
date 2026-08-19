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
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import timedelta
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
