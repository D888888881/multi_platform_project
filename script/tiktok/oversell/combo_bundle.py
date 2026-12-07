"""ZH 组合 SKU：仅组合卖家链接须多成员同时有货；单卖链接不受捆绑约束。"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any


def _setup_django() -> None:
    import django

    django.setup()


_combo_alias_cache: Any = None


def _combo_alias_index():
    """组合库存判定用别名索引（懒加载，与 ComboBundleIndex 缓存同 TTL 失效）。"""
    global _combo_alias_cache
    if _combo_alias_cache is None:
        from .sku_links import _AliasIndex

        _combo_alias_cache = _AliasIndex()
    return _combo_alias_cache


def clear_combo_alias_cache() -> None:
    global _combo_alias_cache
    _combo_alias_cache = None


def _combo_part_avail(part: str, avail_map: dict[str, int]) -> int:
    """
    组合成员有效库存：同共同体成员库存合并，不单看该 local_sku 行快照。
    例：R001-1-1RZ 自身为 0，但 AFS-R001-1-1RZ 有货 → 仍视为有货。
    """
    p = str(part or "").strip()
    if not p:
        return 0
    return int(_combo_alias_index().community_avail(p, avail_map) or 0)


def _combo_parts_avails(parts: list[str], avail_map: dict[str, int]) -> dict[str, int]:
    alias = _combo_alias_index()
    return {p: int(alias.community_avail(p, avail_map) or 0) for p in parts}


class KnownLocalSkuIndex:
    """别名成员 ∪ 库存快照 SKU，避免组合解析逐条 exists()。"""

    _alias: set[str] | None = None
    _stock: set[str] | None = None
    _cached_at: float = 0.0
    _TTL_SEC = 120.0

    def __init__(self, *, use_cache: bool = True) -> None:
        if (
            use_cache
            and KnownLocalSkuIndex._alias is not None
            and KnownLocalSkuIndex._stock is not None
            and time.monotonic() - KnownLocalSkuIndex._cached_at < KnownLocalSkuIndex._TTL_SEC
        ):
            self.alias = KnownLocalSkuIndex._alias
            self.stock = KnownLocalSkuIndex._stock
            return
        _setup_django()
        from oversell_app.models import SkuAliasMember, StockSnapshot

        alias = {
            str(s).strip()
            for s in SkuAliasMember.objects.values_list("local_sku", flat=True)
            if str(s or "").strip()
        }
        stock = {
            str(s).strip()
            for s in StockSnapshot.objects.values_list("local_sku", flat=True)
            if str(s or "").strip()
        }
        self.alias = alias
        self.stock = stock
        if use_cache:
            KnownLocalSkuIndex._alias = alias
            KnownLocalSkuIndex._stock = stock
            KnownLocalSkuIndex._cached_at = time.monotonic()

    @classmethod
    def clear_cache(cls) -> None:
        cls._alias = None
        cls._stock = None
        cls._cached_at = 0.0

    def resolve_part_candidate(self, cand: str) -> str | None:
        from .sku_naming import has_seller_mark_prefix, is_combo_wrapper_sku

        s = str(cand or "").strip()
        if not s:
            return None
        if s in self.alias:
            return s
        if has_seller_mark_prefix(s) or is_combo_wrapper_sku(s):
            return None
        if s in self.stock:
            return s
        return None


def resolve_combo_local_parts(
    seller_sku: str,
    *,
    known: KnownLocalSkuIndex | None = None,
) -> list[str]:
    """
    解析 ZH-(A+B+...) 为蓝舸本地 SKU 列表；非组合或任一部件无法解析则 []。
    """
    from .sku_naming import naming_base_candidates, parse_seller_sku

    parsed = parse_seller_sku(seller_sku)
    if not parsed.is_combo or len(parsed.parts) < 2:
        return []
    lookup = known or KnownLocalSkuIndex()
    resolved: list[str] = []
    for part in parsed.parts:
        hit: str | None = None
        for cand in naming_base_candidates(part):
            hit = lookup.resolve_part_candidate(cand)
            if hit:
                break
        if not hit:
            return []
        if hit not in resolved:
            resolved.append(hit)
    return resolved if len(resolved) >= 2 else []


def combo_link_status(
    seller_sku: str,
    stock_map: dict[str, int],
) -> dict[str, Any]:
    """
    单条链接的组合约束（仅 ZH 组合卖家 SKU 有效）。
    combo_blocked=True 表示任一成员 avail≤0，该组合链接应停售/调零。
    """
    seller = str(seller_sku or "").strip()
    parts = resolve_combo_local_parts(seller)
    if len(parts) < 2:
        return {"is_combo_seller": False}
    avails = _combo_parts_avails(parts, stock_map)
    bundle_avail = min(avails.values()) if avails else 0
    bottleneck = (
        min(avails, key=lambda m: (avails[m], m.lower())) if avails else ""
    )
    alias = _combo_alias_index()
    return {
        "is_combo_seller": True,
        "combo_local_parts": parts,
        "combo_member_avails": avails,
        "combo_member_communities": {p: alias.members(p) for p in parts},
        "combo_bundle_avail": bundle_avail,
        "combo_bottleneck": bottleneck,
        "combo_blocked": bundle_avail <= 0,
    }


def enrich_link_with_combo_meta(
    link: dict[str, Any],
    stock_map: dict[str, int],
) -> dict[str, Any]:
    """为链接行附加组合字段（非组合链接仅原样返回）。"""
    st = combo_link_status(str(link.get("seller_sku") or ""), stock_map)
    if not st.get("is_combo_seller"):
        return link
    return {**link, **st}


def apply_combo_rules_to_plan(
    kept: list[dict[str, Any]],
    to_zero: list[dict[str, Any]],
    stock_map: dict[str, int],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    """
    防超卖方案：组合链接若成员缺货，从保留列表移到调零（不影响单卖链接）。
    返回 (kept, to_zero, combo_moved_count)。
    """
    kept_ok: list[dict[str, Any]] = []
    moved = 0
    for row in kept:
        enriched = enrich_link_with_combo_meta(row, stock_map)
        if enriched.get("combo_blocked"):
            enriched = {
                **enriched,
                "target_qty": 0,
                "share_pct": 0.0,
                "combo_zero_reason": "combo_member_oos",
            }
            to_zero.append(enriched)
            moved += 1
        else:
            kept_ok.append(enriched)
    enriched_zero = [enrich_link_with_combo_meta(r, stock_map) for r in to_zero]
    return kept_ok, enriched_zero, moved


def combo_member_replenish_ok(
    seller_sku: str,
    avail_map: dict[str, int],
    *,
    min_stock_exclusive: int = 0,
) -> dict[str, Any]:
    """
    组合卖家 SKU（含 A+B 平铺）：全部成员库存须 > min_stock_exclusive 才允许补货。
    非组合链接恒为 combo_replenish_ok=True。
    min_stock_exclusive=0 → 成员 avail>0；=5 → 成员蓝舸库存>5。
    """
    parts = resolve_combo_local_parts(seller_sku)
    if len(parts) < 2:
        return {"is_combo_seller": False, "combo_replenish_ok": True}
    avails = _combo_parts_avails(parts, avail_map)
    bundle_avail = min(avails.values()) if avails else 0
    bottleneck = (
        min(avails, key=lambda m: (avails[m], m.lower())) if avails else ""
    )
    ok = bundle_avail > int(min_stock_exclusive or 0)
    alias = _combo_alias_index()
    return {
        "is_combo_seller": True,
        "combo_local_parts": parts,
        "combo_member_avails": avails,
        "combo_member_communities": {p: alias.members(p) for p in parts},
        "combo_bundle_avail": bundle_avail,
        "combo_bottleneck": bottleneck,
        "combo_replenish_ok": ok,
        "combo_blocked": not ok,
    }


def combo_quantity_for_link(
    seller_sku: str,
    stock_map: dict[str, int],
    *,
    desired_qty: int,
) -> tuple[int, dict[str, Any]]:
    """写库存：组合链接缺货时强制 0，单卖链接用 desired_qty。"""
    st = combo_link_status(seller_sku, stock_map)
    if st.get("is_combo_seller") and st.get("combo_blocked"):
        return 0, st
    return int(desired_qty), st


@dataclass
class ComboBundle:
    members: list[str]
    seller_examples: list[str] = field(default_factory=list)

    @property
    def key(self) -> tuple[str, ...]:
        return tuple(sorted(self.members, key=lambda s: s.lower()))


class ComboBundleIndex:
    """从订单/目录/映射扫描 ZH 组合卖家 SKU，供 SKU 页展示关联（信息用途）。"""

    _cached: "ComboBundleIndex | None" = None
    _cached_at: float = 0.0
    _TTL_SEC = 120.0

    def __init__(self, *, use_cache: bool = True) -> None:
        if use_cache and ComboBundleIndex._cached is not None:
            if time.monotonic() - ComboBundleIndex._cached_at < ComboBundleIndex._TTL_SEC:
                other = ComboBundleIndex._cached
                self.bundles = other.bundles
                self.sku_to_keys = other.sku_to_keys
                return

        self.bundles: dict[tuple[str, ...], ComboBundle] = {}
        self.sku_to_keys: dict[str, list[tuple[str, ...]]] = {}
        self._build()
        if use_cache:
            ComboBundleIndex._cached = self
            ComboBundleIndex._cached_at = time.monotonic()

    @classmethod
    def clear_cache(cls) -> None:
        cls._cached = None
        cls._cached_at = 0.0
        KnownLocalSkuIndex.clear_cache()
        clear_combo_alias_cache()

    def _ingest_seller(
        self, seller: str, *, known: KnownLocalSkuIndex | None = None
    ) -> None:
        seller = str(seller or "").strip()
        if not seller:
            return
        parts = resolve_combo_local_parts(seller, known=known)
        if len(parts) < 2:
            return
        key = tuple(sorted(parts, key=lambda s: s.lower()))
        b = self.bundles.get(key)
        if b is None:
            b = ComboBundle(members=list(parts))
            self.bundles[key] = b
        if seller not in b.seller_examples and len(b.seller_examples) < 8:
            b.seller_examples.append(seller)
        for p in parts:
            keys = self.sku_to_keys.setdefault(p, [])
            if key not in keys:
                keys.append(key)

    def _build(self) -> None:
        _setup_django()
        from oversell_app.models import MapSellerSku, OrderLine, ShopListingSku

        sellers: set[str] = set()
        for raw in (
            ShopListingSku.objects.filter(seller_sku__icontains="ZH-(")
            .values_list("seller_sku", flat=True)
            .distinct()
        ):
            s = str(raw or "").strip()
            if s:
                sellers.add(s)
        for raw in (
            MapSellerSku.objects.filter(seller_sku__icontains="ZH-(")
            .values_list("seller_sku", flat=True)
            .distinct()
        ):
            s = str(raw or "").strip()
            if s:
                sellers.add(s)
        for raw in (
            OrderLine.objects.filter(seller_sku__icontains="ZH-(")
            .exclude(seller_sku="")
            .values_list("seller_sku", flat=True)
            .distinct()[:5000]
        ):
            s = str(raw or "").strip()
            if s:
                sellers.add(s)
        known = KnownLocalSkuIndex()
        for seller in sellers:
            self._ingest_seller(seller, known=known)

    def bundle_keys_for(self, local_sku: str) -> list[tuple[str, ...]]:
        sku = str(local_sku or "").strip()
        if not sku:
            return []
        return list(self.sku_to_keys.get(sku) or [])

    def bundles_for_display(
        self, local_sku: str, stock_map: dict[str, int]
    ) -> list[dict[str, Any]]:
        """SKU 页展示：该本地 SKU 参与的组合及成员库存（不压单卖 avail）。"""
        out: list[dict[str, Any]] = []
        for key in self.bundle_keys_for(local_sku):
            b = self.bundles.get(key)
            if not b:
                continue
            avails = _combo_parts_avails(list(b.members), stock_map)
            bundle_avail = min(avails.values()) if avails else 0
            bottleneck = min(avails, key=lambda m: (avails[m], m.lower()))
            alias = _combo_alias_index()
            out.append(
                {
                    "members": list(b.members),
                    "member_avails": avails,
                    "member_communities": {m: alias.members(m) for m in b.members},
                    "bundle_avail": bundle_avail,
                    "bottleneck": bottleneck,
                    "seller_examples": list(b.seller_examples),
                    "applies_to": "combo_links_only",
                }
            )
        return out
