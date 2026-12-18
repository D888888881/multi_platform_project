"""多产品映射：每日从飞书表覆盖同步（表格为准），并记录变更（保留 30 天）。

飞书表：多平台SKU / TK平台SKU / 新供应商SKU 三列，一行一个共同体。
同一 SKU 出现在多行时，这些行并成一个共同体（库存池本就相连）。
"""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from typing import Any

CHANGE_LOG_KEEP_DAYS = 30
# 飞书读取异常（空表/只读到零星几行）时拒绝覆盖，避免误清空映射
MIN_GROUPS_ABS = 200
MIN_RATIO_VS_EXISTING = 0.4

_ROLE_ORDER = ("multi", "tk", "supplier")
_BACKUP_DIR = Path(__file__).resolve().parent / "data"


def _setup_django() -> None:
    import os
    import sys

    root = Path(__file__).resolve().parents[3]
    tiktok_dir = root / "script" / "tiktok"
    for p in (str(root), str(tiktok_dir)):
        if p not in sys.path:
            sys.path.insert(0, p)
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "multi_platform_project.settings")
    import django

    django.setup()


def _key(sku: str) -> str:
    return str(sku or "").strip().casefold()


def parse_sheet_groups(values: list[list[Any]]) -> list[dict[str, Any]]:
    """飞书二维表 → 共同体列表 [{canonical, members:[(sku, role)]}]。"""
    from oversell.selling_price import config as sp_cfg
    from oversell.selling_price.util import cell, map_headers

    if not values:
        return []
    col = map_headers(values[0], sp_cfg.PRICE_HEADER_ALIASES)
    data_rows = values[1:]
    if "multi_sku" not in col and "tk_sku" not in col and len(values) > 1:
        col = map_headers(values[1], sp_cfg.PRICE_HEADER_ALIASES)
        data_rows = values[2:]
    if "multi_sku" not in col and "tk_sku" not in col:
        return []

    rows: list[list[tuple[str, str]]] = []
    for raw in data_rows:
        if not raw or not any(str(x or "").strip() for x in raw):
            continue
        items: list[tuple[str, str]] = []
        seen: set[str] = set()
        for role, name in (("multi", "multi_sku"), ("tk", "tk_sku"), ("supplier", "supplier_sku")):
            sku = str(cell(raw, col.get(name)) or "").strip()
            if sku and _key(sku) not in seen:
                seen.add(_key(sku))
                items.append((sku, role))
        if items:
            rows.append(items)

    # 并查集：共享 SKU 的行合并
    parent = list(range(len(rows)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    owner: dict[str, int] = {}
    for i, items in enumerate(rows):
        for sku, _role in items:
            k = _key(sku)
            if k in owner:
                ra, rb = find(owner[k]), find(i)
                if ra != rb:
                    parent[rb] = ra
            else:
                owner[k] = i

    merged: dict[int, list[list[tuple[str, str]]]] = {}
    for i, items in enumerate(rows):
        merged.setdefault(find(i), []).append(items)

    groups: list[dict[str, Any]] = []
    for root_i in sorted(merged):
        members: list[tuple[str, str]] = []
        seen: set[str] = set()
        for items in merged[root_i]:
            for sku, role in items:
                if _key(sku) not in seen:
                    seen.add(_key(sku))
                    members.append((sku, role))
        multi = [s for s, r in members if r == "multi"]
        canonical = multi[0] if multi else members[0][0]
        groups.append({"canonical": canonical, "members": members})
    return groups


def _sig(canonical: str, members: list[tuple[str, str]]) -> tuple:
    return (_key(canonical), tuple(sorted((_key(s), r) for s, r in members)))


def _describe(canonical: str, members: list[tuple[str, str]]) -> dict[str, Any]:
    out: dict[str, Any] = {"canonical": canonical, "multi": "", "tk": "", "supplier": "", "extra": []}
    for sku, role in members:
        if role in _ROLE_ORDER:
            out[role] = (out[role] + "、" + sku) if out[role] else sku
        else:
            out["extra"].append(sku)
    return out


def _load_existing() -> dict[int, dict[str, Any]]:
    from oversell_app.models import SkuAliasGroup

    out: dict[int, dict[str, Any]] = {}
    for g in SkuAliasGroup.objects.prefetch_related("members"):
        members = [(m.local_sku, m.role) for m in g.members.all()]
        out[g.id] = {"canonical": g.canonical_sku, "members": members}
    return out


def _backup_existing(existing: dict[int, dict[str, Any]]) -> str:
    _BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    from django.utils import timezone

    path = _BACKUP_DIR / f"backup_sku_alias_{timezone.localtime().strftime('%Y%m%d_%H%M%S')}.json"
    payload = [
        {"id": gid, "canonical": g["canonical"], "members": g["members"]}
        for gid, g in existing.items()
    ]
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return str(path)


def diff_groups(
    desired: list[dict[str, Any]], existing: dict[int, dict[str, Any]]
) -> dict[str, Any]:
    sku_to_gid: dict[str, int] = {}
    for gid, g in existing.items():
        for sku, _r in g["members"]:
            sku_to_gid[_key(sku)] = gid

    keep_gids: set[int] = set()
    touched_all: set[int] = set()
    adds: list[dict[str, Any]] = []
    modifies: list[tuple[dict[str, Any], list[int]]] = []
    unchanged_idx: set[int] = set()
    for idx, d in enumerate(desired):
        touched = {sku_to_gid[_key(s)] for s, _r in d["members"] if _key(s) in sku_to_gid}
        touched_all |= touched
        if not touched:
            adds.append(d)
            continue
        if len(touched) == 1:
            gid = next(iter(touched))
            e = existing[gid]
            if _sig(e["canonical"], e["members"]) == _sig(d["canonical"], d["members"]):
                keep_gids.add(gid)
                unchanged_idx.add(idx)
                continue
        modifies.append((d, sorted(touched)))
    removes = [gid for gid in existing if gid not in touched_all]
    return {
        "adds": adds,
        "modifies": modifies,
        "removes": removes,
        "keep_gids": keep_gids,
        "unchanged_idx": unchanged_idx,
    }


def sync_alias_from_feishu(*, updated_by: str = "feishu-sync") -> dict[str, Any]:
    """拉飞书表 → 覆盖多产品映射 → 记录变更。返回统计。"""
    _setup_django()
    from django.db import transaction
    from django.utils import timezone
    from oversell.selling_price import config as sp_cfg
    from oversell.selling_price.feishu_sheets import fetch_sheet_values
    from oversell.sku_alias import CommunityIndex
    from oversell_app.models import (
        SkuAliasChangeLog,
        SkuAliasGroup,
        SkuAliasMember,
        SkuAliasSyncState,
    )

    state = SkuAliasSyncState.get_solo()
    state.last_started_at = timezone.now()
    state.last_error = ""
    state.save(update_fields=["last_started_at", "last_error"])

    try:
        values = fetch_sheet_values(sp_cfg.PRICE_SPREADSHEET_TOKEN, sp_cfg.PRICE_SHEET_ID)
        desired = parse_sheet_groups(values)
        existing = _load_existing()
        if len(desired) < MIN_GROUPS_ABS or (
            existing and len(desired) < len(existing) * MIN_RATIO_VS_EXISTING
        ):
            raise RuntimeError(
                f"飞书表只解析出 {len(desired)} 组（库内 {len(existing)} 组），疑似读取异常，已拒绝覆盖"
            )

        plan = diff_groups(desired, existing)
        keep = plan["keep_gids"]
        stats = {
            "sheet_groups": len(desired),
            "sheet_skus": sum(len(d["members"]) for d in desired),
            "old_groups": len(existing),
            "added": len(plan["adds"]),
            "modified": len(plan["modifies"]),
            "removed": len(plan["removes"]),
            "unchanged": len(plan["unchanged_idx"]),
        }
        is_baseline = not state.baseline_done
        backup_path = _backup_existing(existing) if (is_baseline and existing) else ""
        now = timezone.now()

        with transaction.atomic():
            drop = [gid for gid in existing if gid not in keep]
            if drop:
                SkuAliasMember.objects.filter(group_id__in=drop).delete()
                SkuAliasGroup.objects.filter(id__in=drop).delete()
            for idx, d in enumerate(desired):
                if idx in plan["unchanged_idx"]:
                    continue
                g = SkuAliasGroup.objects.create(
                    canonical_sku=d["canonical"],
                    note="",
                    updated_by=updated_by,
                    updated_at=now,
                    created_at=now,
                )
                SkuAliasMember.objects.bulk_create(
                    [
                        SkuAliasMember(group=g, local_sku=s, role=r)
                        for s, r in d["members"]
                    ]
                )

            logs: list[SkuAliasChangeLog] = []
            if is_baseline:
                logs.append(
                    SkuAliasChangeLog(
                        change_type=SkuAliasChangeLog.TYPE_BASELINE,
                        canonical_sku="",
                        before=[],
                        after=[],
                        summary=(
                            f"首次同步：以飞书表覆盖映射。原 {stats['old_groups']} 组 → "
                            f"现 {stats['sheet_groups']} 组（{stats['sheet_skus']} 个 SKU）；"
                            f"新增 {stats['added']} / 修改 {stats['modified']} / "
                            f"删除 {stats['removed']} / 不变 {stats['unchanged']}"
                        ),
                        created_at=now,
                    )
                )
            else:
                for d in plan["adds"]:
                    logs.append(
                        SkuAliasChangeLog(
                            change_type=SkuAliasChangeLog.TYPE_ADD,
                            canonical_sku=d["canonical"],
                            after=[_describe(d["canonical"], d["members"])],
                            summary="飞书表新增",
                            created_at=now,
                        )
                    )
                for d, gids in plan["modifies"]:
                    logs.append(
                        SkuAliasChangeLog(
                            change_type=SkuAliasChangeLog.TYPE_MODIFY,
                            canonical_sku=d["canonical"],
                            before=[
                                _describe(existing[g]["canonical"], existing[g]["members"])
                                for g in gids
                            ],
                            after=[_describe(d["canonical"], d["members"])],
                            summary="飞书表修改",
                            created_at=now,
                        )
                    )
                for gid in plan["removes"]:
                    e = existing[gid]
                    logs.append(
                        SkuAliasChangeLog(
                            change_type=SkuAliasChangeLog.TYPE_REMOVE,
                            canonical_sku=e["canonical"],
                            before=[_describe(e["canonical"], e["members"])],
                            summary="飞书表已移除",
                            created_at=now,
                        )
                    )
            if logs:
                SkuAliasChangeLog.objects.bulk_create(logs, batch_size=500)
            purged, _ = SkuAliasChangeLog.objects.filter(
                created_at__lt=now - timedelta(days=CHANGE_LOG_KEEP_DAYS)
            ).delete()

            state.baseline_done = True
            state.last_ok = True
            state.last_finished_at = timezone.now()
            state.last_stats = {**stats, "baseline": is_baseline, "backup": backup_path, "purged_logs": purged}
            state.updated_at = timezone.now()
            state.save()

        CommunityIndex.clear_cache()
        try:
            from profit.cost_catalog import invalidate_cost_cache

            invalidate_cost_cache()
        except Exception:
            pass
        return {"ok": True, "baseline": is_baseline, "backup": backup_path, **stats}
    except Exception as exc:
        state.last_ok = False
        state.last_finished_at = timezone.now()
        state.last_error = str(exc)[:1000]
        state.updated_at = timezone.now()
        state.save()
        return {"ok": False, "error": str(exc)}


def unread_count() -> int:
    _setup_django()
    from django.utils import timezone
    from oversell_app.models import SkuAliasChangeLog, SkuAliasSyncState

    state = SkuAliasSyncState.get_solo()
    since = timezone.now() - timedelta(days=CHANGE_LOG_KEEP_DAYS)
    return SkuAliasChangeLog.objects.filter(
        id__gt=state.last_seen_log_id, created_at__gte=since
    ).count()
