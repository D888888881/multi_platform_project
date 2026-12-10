"""多产品 SKU 共同体：查询、择优扣库、Excel 导入。"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

_ORDER_DIR = Path(__file__).resolve().parent.parent
_PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(_ORDER_DIR) not in sys.path:
    sys.path.insert(0, str(_ORDER_DIR))
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "multi_platform_project.settings")

DEFAULT_EXCEL = (
    Path(__file__).resolve().parents[2] / "file" / "多产品映射+商家SKU命名规则.xlsx"
)


def _setup_django() -> None:
    import django

    django.setup()


def community_members(local_sku: str) -> list[str]:
    """含自身；若在映射表则返回同组成员（去重保序，canonical 优先）。"""
    return CommunityIndex().members(local_sku)


def community_canonical(local_sku: str) -> str:
    return CommunityIndex().canonical(local_sku)


class CommunityIndex:
    """一次加载全部别名映射，供列表/摘要批量去重（避免 N+1）。"""

    _cached: "CommunityIndex | None" = None
    _cached_at: float = 0.0
    _TTL_SEC = 60.0

    def __init__(self, *, use_cache: bool = True) -> None:
        import time

        if use_cache and CommunityIndex._cached is not None:
            if time.monotonic() - CommunityIndex._cached_at < CommunityIndex._TTL_SEC:
                other = CommunityIndex._cached
                self.sku_to_gid = other.sku_to_gid
                self.gid_to_members = other.gid_to_members
                self.gid_to_canon = other.gid_to_canon
                return

        _setup_django()
        from collections import defaultdict

        from oversell_app.models import SkuAliasMember

        self.sku_to_gid: dict[str, int] = {}
        self.gid_to_members: dict[int, list[str]] = defaultdict(list)
        self.gid_to_canon: dict[int, str] = {}
        for m in SkuAliasMember.objects.select_related("group").only(
            "local_sku", "group_id", "group__canonical_sku"
        ):
            sku = str(m.local_sku or "").strip()
            if not sku:
                continue
            gid = int(m.group_id)
            self.sku_to_gid[sku] = gid
            self.sku_to_gid[sku.lower()] = gid
            if sku not in self.gid_to_members[gid]:
                self.gid_to_members[gid].append(sku)
            if gid not in self.gid_to_canon:
                self.gid_to_canon[gid] = str(m.group.canonical_sku or sku).strip() or sku

        if use_cache:
            CommunityIndex._cached = self
            CommunityIndex._cached_at = time.monotonic()

    @classmethod
    def clear_cache(cls) -> None:
        cls._cached = None
        cls._cached_at = 0.0

    def members(self, local_sku: str) -> list[str]:
        sku = str(local_sku or "").strip()
        if not sku:
            return []
        gid = self.sku_to_gid.get(sku) or self.sku_to_gid.get(sku.lower())
        if gid is None:
            return [sku]
        canon = self.gid_to_canon.get(gid) or sku
        out: list[str] = []
        if canon:
            out.append(canon)
        for s in self.gid_to_members.get(gid, []):
            if s and s not in out:
                out.append(s)
        return out or [sku]

    def canonical(self, local_sku: str) -> str:
        members = self.members(local_sku)
        return members[0] if members else str(local_sku or "").strip()


def community_id_of(local_sku: str) -> int | None:
    _setup_django()
    from oversell_app.models import SkuAliasMember

    sku = str(local_sku or "").strip()
    if not sku:
        return None
    return (
        SkuAliasMember.objects.filter(local_sku=sku)
        .values_list("group_id", flat=True)
        .first()
    )


def expand_skus_to_communities(skus: set[str] | list[str]) -> set[str]:
    """脏 SKU 扩展为整共同体，便于重算指标。"""
    out: set[str] = set()
    for s in skus:
        out.update(community_members(str(s)))
    return out


def resolve_alias_local_sku(raw_or_base: str) -> str | None:
    """
    若字符串是映射表中任一列别名，返回该别名本身（作为订单 local_sku 身份）。
    不在表中则返回 None。
    """
    _setup_django()
    from oversell_app.models import SkuAliasMember

    s = str(raw_or_base or "").strip()
    if not s:
        return None
    if SkuAliasMember.objects.filter(local_sku=s).exists():
        return s
    return None


def is_known_warehouse_sku(local_sku: str) -> bool:
    """
    候选是否可作为本地仓 SKU：
    毛利配置「产品信息」或「产品管理」任一侧白名单内即认可；
    多产品映射表成员若其共同体 canonical 在白名单内亦认可。
    """
    from .sku_naming import has_seller_mark_prefix, is_combo_wrapper_sku

    s = str(local_sku or "").strip()
    if not s or has_seller_mark_prefix(s) or is_combo_wrapper_sku(s):
        return False
    try:
        from profit.cost_catalog import is_known_local_sku

        return is_known_local_sku(s)
    except Exception:
        return False


def coerce_known_local_sku(local_sku: str) -> str | None:
    """
    映射写入网关：仅当 SKU 在产品信息或产品管理白名单内才返回规范化编码。
    """
    s = str(local_sku or "").strip()
    if not s:
        return None
    if not is_known_warehouse_sku(s):
        return None
    try:
        from profit.cost_catalog import known_local_sku_key

        return known_local_sku_key(s) or s
    except Exception:
        return s


def is_valid_persisted_local_sku(local_sku: str) -> bool:
    """
    OrderLine / 毛利映射可写入的 local_sku：
    - 单品须在货盘白名单
    - A+B+C 组合须每一段均为已知仓 SKU，禁止捏造整串组合码
    """
    from .sku_naming import _combo_parts

    s = str(local_sku or "").strip()
    if not s:
        return False
    if "+" not in s:
        return bool(coerce_known_local_sku(s))
    parts = _combo_parts(s)
    if len(parts) <= 1:
        return bool(coerce_known_local_sku(s))
    for part in parts:
        if not coerce_known_local_sku(part):
            return False
    return True


def combo_local_display(parts: list[str]) -> str:
    """组合单展示用 local_sku：各段均校验通过后以 + 连接。"""
    validated: list[str] = []
    for part in parts:
        hit = coerce_known_local_sku(str(part or "").strip())
        if not hit:
            return ""
        validated.append(hit)
    if not validated:
        return ""
    if len(validated) == 1:
        return validated[0]
    return "+".join(validated)


def resolve_naming_to_local_sku(seller_sku: str) -> tuple[str | None, str]:
    """
    按命名规则还原候选，仅当候选是已知仓 SKU / 映射成员时才采纳。
    返回 (local_sku|None, status)。
    status: naming_alias | naming_base | combo_zh | ''（未采纳，应交 tracking）
    """
    from .sku_naming import naming_base_candidates, parse_seller_sku

    parsed = parse_seller_sku(seller_sku)
    if not parsed.parts:
        return None, ""

    if parsed.is_combo:
        resolved: list[str] = []
        for part in parsed.parts:
            hit: str | None = None
            for cand in naming_base_candidates(part):
                alias = resolve_alias_local_sku(cand)
                if alias:
                    hit = alias
                    break
                if is_known_warehouse_sku(cand):
                    hit = cand
                    break
            if not hit:
                return None, ""
            resolved.append(hit)
        display = combo_local_display(resolved)
        return (display or None), "combo_zh"

    base = parsed.parts[0]
    for cand in naming_base_candidates(base):
        alias = resolve_alias_local_sku(cand)
        if alias:
            return alias, "naming_alias"
        if is_known_warehouse_sku(cand):
            return cand, "naming_base"
    return None, ""


def resolve_seller_expected_local(
    seller_sku: str,
    *,
    shop_id: str = "",
) -> str | None:
    """
    卖家 SKU 应归属的本地 SKU：
    1) 命名规则还原且候选为已知仓 SKU / 映射别名
    2) 本店 MapSellerSku（排除带 (G) 的假本地编码）；与命名跨共同体冲突时以命名为准
    组合单取第一部件。
    """
    _setup_django()
    from oversell_app.models import MapSellerSku

    from .sku_naming import has_seller_mark_prefix

    seller = str(seller_sku or "").strip()
    shop = str(shop_id or "").strip()
    if not seller:
        return None

    named, _status = resolve_naming_to_local_sku(seller)

    dict_sku: str | None = None
    if shop:
        hit = (
            MapSellerSku.objects.filter(shop_id=shop, seller_sku=seller)
            .values_list("local_sku", flat=True)
            .first()
        )
        if hit and not has_seller_mark_prefix(str(hit)):
            known = coerce_known_local_sku(str(hit))
            if known:
                dict_sku = known

    if named and dict_sku:
        if same_community(named, dict_sku):
            return dict_sku
        return named
    return named or dict_sku


def same_community(a: str, b: str) -> bool:
    sa, sb = str(a or "").strip(), str(b or "").strip()
    if not sa or not sb:
        return False
    if sa == sb:
        return True
    ia, ib = community_id_of(sa), community_id_of(sb)
    return bool(ia and ib and ia == ib)


def seller_belongs_to_community(
    seller_sku: str,
    community_skus: list[str] | set[str],
    *,
    shop_id: str = "",
) -> bool:
    """
    卖家 SKU 是否应挂在该共同体下。
    能解析出期望本地 SKU 且与共同体无交集 → False（串链过滤）。
    无法解析 → True（保留订单侧证据）。
    """
    members = {str(x).strip() for x in community_skus if str(x).strip()}
    if not members:
        return False
    expected = resolve_seller_expected_local(seller_sku, shop_id=shop_id)
    if not expected:
        return True
    if expected in members:
        return True
    # 组合命名常还原成 A+B+C：任一部件落入共同体即算归属
    if "+" in expected:
        for part in expected.split("+"):
            p = str(part or "").strip()
            if not p:
                continue
            if p in members:
                return True
            if set(community_members(p)) & members:
                return True
    try:
        from .combo_bundle import resolve_combo_local_parts

        for part in resolve_combo_local_parts(seller_sku):
            p = str(part or "").strip()
            if p in members or (set(community_members(p)) & members):
                return True
    except Exception:
        pass
    # 期望 SKU 的共同体与当前页共同体有交集也算归属正确
    exp_members = set(community_members(expected))
    return bool(exp_members & members)


def pick_deduct_sku(
    ordered_local_sku: str,
    *,
    need_qty: int,
    avail_map: dict[str, int] | None = None,
) -> str:
    """
    共同体扣库择优：
    1) 订单对应 SKU 若 avail>=need 则用它
    2) 否则同组 avail 最大
    3) avail 相同按列优先级：新供应商 > 多平台 > TK
    若全无货仍返回订单 SKU（允许扣成负数，与旧逻辑一致）。
    """
    _setup_django()
    from oversell_app.models import SkuAliasMember, StockSnapshot

    ordered = str(ordered_local_sku or "").strip()
    need = max(1, int(need_qty or 1))
    members = community_members(ordered)
    if not members:
        return ordered

    if avail_map is None:
        snaps = {
            s.local_sku: int(s.avail or 0)
            for s in StockSnapshot.objects.filter(local_sku__in=members)
        }
        avail_map = {m: int(snaps.get(m, 0)) for m in members}
    else:
        avail_map = {m: int(avail_map.get(m, 0)) for m in members}

    if ordered in avail_map and avail_map[ordered] >= need:
        return ordered

    role_of: dict[str, str] = {}
    for row in SkuAliasMember.objects.filter(local_sku__in=members):
        role_of[row.local_sku] = row.role

    def sort_key(sku: str) -> tuple:
        av = avail_map.get(sku, 0)
        role = role_of.get(sku, SkuAliasMember.ROLE_MULTI)
        pri = SkuAliasMember.ROLE_DEDUCT_PRIORITY.get(role, 9)
        # avail 降序，再 priority 升序，订单 SKU 略优先
        return (-av, pri, 0 if sku == ordered else 1, sku)

    ranked = sorted(members, key=sort_key)
    for sku in ranked:
        if avail_map.get(sku, 0) >= need:
            return sku
    # 都不够：仍尽量选 avail 最大者
    return ranked[0] if ranked else ordered


def community_avail_sum(local_sku: str, stock_map: dict[str, int] | None = None) -> int:
    members = community_members(local_sku)
    if stock_map is None:
        _setup_django()
        from oversell_app.models import StockSnapshot

        snaps = {
            s.local_sku: int(s.avail or 0)
            for s in StockSnapshot.objects.filter(local_sku__in=members)
        }
        return sum(int(snaps.get(m, 0)) for m in members)
    return sum(int(stock_map.get(m, 0)) for m in members)


def import_alias_excel(
    path: str | Path | None = None,
    *,
    updated_by: str = "",
    replace: bool = True,
) -> dict[str, Any]:
    """从 Excel Sheet1 导入共同体映射。"""
    _setup_django()
    from django.db import transaction
    from django.utils import timezone
    from openpyxl import load_workbook
    from oversell_app.models import SkuAliasGroup, SkuAliasMember

    excel = Path(path) if path else DEFAULT_EXCEL
    if not excel.exists():
        return {"ok": False, "error": f"file not found: {excel}"}

    wb = load_workbook(excel, data_only=True)
    ws = wb[wb.sheetnames[0]]
    rows_in: list[list[str]] = []
    for i, row in enumerate(ws.iter_rows(values_only=True), 1):
        if i == 1:
            continue

        def cell(v: Any) -> str:
            if v is None:
                return ""
            return str(v).strip()

        cells = [cell(v) for v in (row or [])]
        cells = [c for c in cells if c]
        if not cells:
            continue
        rows_in.append(cells)

    role_for_col = (
        SkuAliasMember.ROLE_MULTI,
        SkuAliasMember.ROLE_TK,
        SkuAliasMember.ROLE_SUPPLIER,
    )
    now = timezone.now()
    created_groups = 0
    created_members = 0
    with transaction.atomic():
        if replace:
            SkuAliasMember.objects.all().delete()
            SkuAliasGroup.objects.all().delete()

        # 单 SKU 也建组，便于统一查询；同名冲突以后出现的行为准（跳过重复 local_sku）
        seen_sku: set[str] = set()
        for cells in rows_in:
            members: list[tuple[str, str]] = []
            local_seen: set[str] = set()
            for idx, sku in enumerate(cells):
                if sku in local_seen:
                    continue
                local_seen.add(sku)
                if idx < len(role_for_col):
                    role = role_for_col[idx]
                else:
                    role = SkuAliasMember.ROLE_EXTRA
                members.append((sku, role))
            if not members:
                continue
            usable = [(s, r) for s, r in members if s not in seen_sku]
            if not usable:
                continue
            canon = usable[0][0]
            for s, r in usable:
                if r == SkuAliasMember.ROLE_MULTI:
                    canon = s
                    break
            g = SkuAliasGroup.objects.create(
                canonical_sku=canon,
                note="",
                updated_by=updated_by or "",
                updated_at=now,
                created_at=now,
            )
            created_groups += 1
            for s, r in usable:
                SkuAliasMember.objects.create(group=g, local_sku=s, role=r)
                seen_sku.add(s)
                created_members += 1

    CommunityIndex.clear_cache()
    return {
        "ok": True,
        "file": str(excel),
        "rows": len(rows_in),
        "groups": created_groups,
        "members": created_members,
        "replaced": bool(replace),
    }


def import_naming_rule_docs(
    path: str | Path | None = None,
    *,
    updated_by: str = "",
    replace: bool = True,
) -> dict[str, Any]:
    """从 Excel「多平台商家SKU命名规则」导入说明文档。"""
    _setup_django()
    from django.db import transaction
    from django.utils import timezone
    from openpyxl import load_workbook
    from oversell_app.models import SkuNamingRuleDoc

    excel = Path(path) if path else DEFAULT_EXCEL
    if not excel.exists():
        return {"ok": False, "error": f"file not found: {excel}"}

    wb = load_workbook(excel, data_only=True)
    sheet_name = None
    for n in wb.sheetnames:
        if "命名" in n or "规则" in n:
            sheet_name = n
            break
    if not sheet_name:
        return {"ok": False, "error": "naming rules sheet not found"}

    ws = wb[sheet_name]
    docs: list[dict[str, str]] = []
    sort_i = 0
    for i, row in enumerate(ws.iter_rows(values_only=True), 1):
        if i <= 2:
            continue

        def cell(v: Any) -> str:
            if v is None:
                return ""
            return str(v).strip()

        # 列：B=件数/类别 C=规则 D=举例 E=备注
        category = cell(row[1] if row and len(row) > 1 else None)
        rule = cell(row[2] if row and len(row) > 2 else None)
        example = cell(row[3] if row and len(row) > 3 else None)
        note = cell(row[4] if row and len(row) > 4 else None)
        if not category and not rule:
            continue
        sort_i += 1
        docs.append(
            {
                "sort_order": str(sort_i),
                "category": category,
                "title": category.split("\n")[0][:120],
                "rule_text": rule,
                "example_text": example,
                "note": note,
            }
        )

    now = timezone.now()
    with transaction.atomic():
        if replace:
            SkuNamingRuleDoc.objects.all().delete()
        for d in docs:
            SkuNamingRuleDoc.objects.create(
                sort_order=int(d["sort_order"]),
                category=d["category"],
                title=d["title"],
                rule_text=d["rule_text"],
                example_text=d["example_text"],
                note=d["note"],
                updated_by=updated_by or "",
                updated_at=now,
            )

    return {"ok": True, "file": str(excel), "count": len(docs), "replaced": bool(replace)}


def ensure_alias_seeded(*, updated_by: str = "system") -> dict[str, Any]:
    """库为空时从默认 Excel 灌入。"""
    _setup_django()
    from oversell_app.models import SkuAliasGroup, SkuNamingRuleDoc

    out: dict[str, Any] = {"alias": None, "naming": None}
    if SkuAliasGroup.objects.count() == 0:
        out["alias"] = import_alias_excel(updated_by=updated_by, replace=True)
    if SkuNamingRuleDoc.objects.count() == 0:
        out["naming"] = import_naming_rule_docs(updated_by=updated_by, replace=True)
    return out
