"""SKU 链接页一键调零白名单：列入后不受共同体库存上限约束。"""

from __future__ import annotations

import json
import time
from typing import Any

CURSOR_KEY = "manual_zero_whitelist"

_cache_skus: list[str] | None = None
_cache_at: float = 0.0
_TTL_SEC = 30.0


def _setup_django() -> None:
    import django

    django.setup()


def normalize_whitelist_sku(raw: str) -> str:
    return str(raw or "").strip()


def parse_whitelist_text(text: str) -> list[str]:
    """解析文本/粘贴：每行一个 SKU，逗号分隔亦可。"""
    out: list[str] = []
    seen: set[str] = set()
    for line in str(text or "").replace(",", "\n").splitlines():
        sku = normalize_whitelist_sku(line)
        if not sku:
            continue
        key = sku.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(sku)
    return out


def parse_whitelist_input(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, list):
        return parse_whitelist_text("\n".join(str(x) for x in raw))
    return parse_whitelist_text(str(raw))


def invalidate_whitelist_cache() -> None:
    global _cache_skus, _cache_at
    _cache_skus = None
    _cache_at = 0.0


def load_whitelist_skus(*, use_cache: bool = True) -> list[str]:
    global _cache_skus, _cache_at
    if (
        use_cache
        and _cache_skus is not None
        and time.monotonic() - _cache_at < _TTL_SEC
    ):
        return list(_cache_skus)

    _setup_django()
    from oversell_app.models import RunCursor

    row = RunCursor.objects.filter(key=CURSOR_KEY).first()
    skus: list[str] = []
    if row and str(row.value or "").strip():
        try:
            data = json.loads(row.value)
            if isinstance(data, dict):
                skus = parse_whitelist_input(data.get("skus"))
            elif isinstance(data, list):
                skus = parse_whitelist_input(data)
        except json.JSONDecodeError:
            skus = parse_whitelist_text(str(row.value))

    if use_cache:
        _cache_skus = list(skus)
        _cache_at = time.monotonic()
    return list(skus)


def load_whitelist_lower_set(*, use_cache: bool = True) -> set[str]:
    return {s.lower() for s in load_whitelist_skus(use_cache=use_cache)}


def is_manual_zero_whitelisted(local_sku: str, alias: Any | None = None) -> bool:
    wl = load_whitelist_lower_set()
    if not wl:
        return False
    sku = normalize_whitelist_sku(local_sku)
    if not sku:
        return False
    if alias is None:
        from .sku_links import _AliasIndex

        alias = _AliasIndex()
    for member in alias.members(sku):
        if str(member or "").strip().lower() in wl:
            return True
    return False


def save_whitelist_skus(
    skus: list[str],
    *,
    updated_by: str = "",
    note: str = "",
) -> dict[str, Any]:
    _setup_django()
    from django.utils import timezone
    from oversell_app.models import RunCursor

    cleaned = parse_whitelist_input(skus)
    payload = {
        "skus": cleaned,
        "updated_by": str(updated_by or "").strip()[:64],
        "updated_at": timezone.now().isoformat(),
        "note": str(note or "").strip()[:255],
    }
    RunCursor.objects.update_or_create(
        key=CURSOR_KEY,
        defaults={"value": json.dumps(payload, ensure_ascii=False)},
    )
    invalidate_whitelist_cache()
    return public_payload()


def public_payload() -> dict[str, Any]:
    _setup_django()
    from oversell_app.models import RunCursor

    skus = load_whitelist_skus(use_cache=False)
    meta: dict[str, Any] = {}
    row = RunCursor.objects.filter(key=CURSOR_KEY).first()
    if row and str(row.value or "").strip():
        try:
            data = json.loads(row.value)
            if isinstance(data, dict):
                meta = data
        except json.JSONDecodeError:
            pass
    return {
        "skus": skus,
        "count": len(skus),
        "text": "\n".join(skus),
        "updated_by": str(meta.get("updated_by") or "").strip(),
        "updated_at": meta.get("updated_at"),
        "note": str(meta.get("note") or "").strip(),
    }
