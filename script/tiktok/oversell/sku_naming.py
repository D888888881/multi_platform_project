"""商家 SKU 命名规则解析：还原原 SKU / 件数 / 组合拆分。"""

from __future__ import annotations

import re
from dataclasses import dataclass

# 公共店运营前缀：YY + 姓名缩写 + -
_OP_PREFIX_RE = re.compile(r"^YY[A-Z]{2,}-", re.IGNORECASE)

# 卖家侧字母标记前缀（非蓝舸本地 SKU）：半角/全角 (A)/(G)/(F)…
_SELLER_MARK_PREFIX_RE = re.compile(r"^[\(（]([A-Za-z])[\)）]")

# 组合：ZH-(A+B+C) 可选 --kN（无 pcs 后缀的严格形态）
_COMBO_RE = re.compile(
    r"^ZH-\(([^)]+)\)(?:--k\d+)?$",
    re.IGNORECASE,
)

# 组合头：ZH-(...) 后还可跟 -2pcs / --2pcs / --kN 等卖家后缀
_COMBO_HEAD_RE = re.compile(
    r"^ZH-\(([^)]+)\)(?P<rest>.*)$",
    re.IGNORECASE,
)

# 件数单位：pcs / pieza(s)（西语店常用）
_PCS = r"(?:pcs|piezas?)"

# 美妆 MX 系列：MX-FHM03 末尾 03 = 发 3 件（02=2 件…），前缀 MX-FHM 映射同一本地 SKU
_MX_FHM_SHIP_RE = re.compile(r"^MX-FHM(?P<n>\d{2})$", re.IGNORECASE)

# 后缀：多件 / 重复上架（先匹配长模式）
_SUFFIX_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # AAX010-2PCS--k1 / AAX010-2pcs--k1（双横杠 k 序号）
    (re.compile(rf"^(?P<base>.+)-(?P<n>\d+){_PCS}--k\d+$", re.IGNORECASE), "pcs"),
    # AAX010-2PCS-k2 / AAX010-2pcs-k1（单横杠 k 序号，常见）
    (re.compile(rf"^(?P<base>.+)-(?P<n>\d+){_PCS}-k\d+$", re.IGNORECASE), "pcs"),
    # AAX010--2pcsk1 / AAX010--4pcsk2
    (re.compile(rf"^(?P<base>.+)--(?P<n>\d+){_PCS}k\d+$", re.IGNORECASE), "pcs"),
    # AAX010--2pcs1 / AAX010--4pcs2（规则②）
    (re.compile(rf"^(?P<base>.+)--(?P<n>\d+){_PCS}\d+$", re.IGNORECASE), "pcs"),
    # AAX010--2pcs
    (re.compile(rf"^(?P<base>.+)--(?P<n>\d+){_PCS}$", re.IGNORECASE), "pcs"),
    # AAX010-1PCS / AAX010-2pcs / ...-1pieza（无 k 序号）
    (re.compile(rf"^(?P<base>.+)-(?P<n>\d+){_PCS}$", re.IGNORECASE), "pcs"),
    # AAX010--k1
    (re.compile(r"^(?P<base>.+)--k\d+$", re.IGNORECASE), "k"),
]


@dataclass(frozen=True)
class ParsedSellerSku:
    raw: str
    """去掉运营前缀后的主体。"""
    body: str
    """是否组合（ZH-(A+B) 或 A+B+C 平铺加号）。"""
    is_combo: bool
    """组成本地原 SKU 列表（已 strip）。"""
    parts: list[str]
    """单 SKU 多件时的件数；ZH 组合无 part_qtys 时每件按 pcs * line_qty。"""
    pcs: int
    """平铺加号组合时，各 part 独立件数（与 parts 等长）。"""
    part_qtys: tuple[int, ...] | None = None

    @property
    def primary(self) -> str:
        return self.parts[0] if self.parts else ""


def strip_operator_prefix(seller_sku: str) -> str:
    s = str(seller_sku or "").strip()
    if not s:
        return ""
    return _OP_PREFIX_RE.sub("", s, count=1)


def strip_seller_mark_prefix(sku: str) -> str:
    """去掉卖家侧 (A)/(G)/（F）等字母标记（可叠多层）；蓝舸本地 SKU 不会带此前缀。"""
    s = str(sku or "").strip()
    if not s:
        return ""
    while True:
        nxt = _SELLER_MARK_PREFIX_RE.sub("", s, count=1).strip()
        if nxt == s:
            return s
        s = nxt


def extract_seller_mark_letter(sku: str) -> str:
    """取首个卖家字母标，如 （A）AFS-… → A；无则空串。"""
    m = _SELLER_MARK_PREFIX_RE.match(str(sku or "").strip())
    return (m.group(1) or "").upper() if m else ""


def has_seller_mark_prefix(sku: str) -> bool:
    return bool(_SELLER_MARK_PREFIX_RE.match(str(sku or "").strip()))


def naming_base_candidates(base: str) -> list[str]:
    """
    命名还原后的候选「原 SKU」：优先去字母标后的干净编码，再回退原文。
    注意：候选仍可能只是卖家自编码，必须再用库存/映射表校验，不能直接当本地 SKU。
    """
    raw = str(base or "").strip()
    if not raw:
        return []
    out: list[str] = []
    stripped = strip_seller_mark_prefix(raw)
    if stripped:
        out.append(stripped)
    if raw and raw not in out:
        out.append(raw)
    return out


def _combo_parts(inner: str) -> list[str]:
    return [p.strip() for p in str(inner or "").split("+") if p.strip()]


def _is_embedded_pcs_product_name(sku: str) -> bool:
    """
    TK-ZS-2pcs：末尾小写 pcs 属于品名，不是卖家 -2PCS 件数后缀。
    卖家件数后缀常见大写 -2PCS / -2PCS-k1。
    """
    s = str(sku or "").strip()
    if not re.match(r"^TK-", s, re.I):
        return False
    m = re.match(r"^(?P<body>.+)-(?P<n>\d+)(?P<u>pcs|piezas?)$", s, re.I)
    if not m:
        return False
    unit = m.group("u") or ""
    return unit == unit.lower()


def _is_whole_local_sku(sku: str) -> bool:
    """
    整串是否即为本地仓 SKU（如 TK-ZS-2pcs 中 2pcs 是品名而非件数后缀）。
    命中则不再剥离 -Npcs。
    含加号的多件组合（A+B+C）永不当整串本地 SKU。
    """
    s = str(sku or "").strip()
    if not s:
        return False
    if "+" in s and len(_combo_parts(s)) > 1:
        return False
    if _is_embedded_pcs_product_name(s):
        return True
    try:
        from oversell.sku_alias import is_known_warehouse_sku

        if is_known_warehouse_sku(s):
            return True
    except Exception:
        pass
    try:
        from profit.cost_catalog import load_price_maps

        purchase, _head = load_price_maps()
        for cand in naming_base_candidates(s):
            if cand in purchase:
                return True
    except Exception:
        pass
    try:
        from profit.product_catalog import load_weight_map

        weights = load_weight_map()
        for cand in naming_base_candidates(s):
            if cand in weights:
                return True
    except Exception:
        pass
    return False


def _pcs_from_suffix_rest(rest: str) -> tuple[int | None, bool]:
    """
    解析 ZH-(...) 后面的卖家后缀。
    返回 (pcs, ok)：ok=False 表示有无法识别的尾巴，不应按组合吞掉。
    """
    rest = str(rest or "")
    if not rest:
        return 1, True
    synthetic = f"X{rest}"
    for pat, kind in _SUFFIX_PATTERNS:
        m = pat.match(synthetic)
        if not m:
            continue
        base = (m.group("base") or "").strip()
        if base != "X":
            continue
        if kind == "pcs":
            try:
                pcs = max(1, int(m.group("n")))
            except (TypeError, ValueError):
                pcs = 1
            return pcs, True
        return 1, True
    return None, False


def _apply_suffix_patterns(body: str) -> ParsedSellerSku | None:
    """单段 SKU 后缀解析（不含 + 平铺组合）。"""
    for pat, kind in _SUFFIX_PATTERNS:
        m = pat.match(body)
        if not m:
            continue
        base = (m.group("base") or "").strip()
        if not base:
            continue
        if kind == "pcs":
            if _is_embedded_pcs_product_name(body):
                return None
            try:
                pcs = max(1, int(m.group("n")))
            except (TypeError, ValueError):
                pcs = 1
        else:
            pcs = 1
        m_base_zh = _COMBO_RE.match(base) or re.match(
            r"^ZH-\(([^)]+)\)$", base, re.IGNORECASE
        )
        if m_base_zh:
            parts = _combo_parts(m_base_zh.group(1))
            if parts:
                return ParsedSellerSku(
                    raw=body,
                    body=body,
                    is_combo=True,
                    parts=parts,
                    pcs=pcs,
                )
        return ParsedSellerSku(
            raw=body,
            body=body,
            is_combo=False,
            parts=[base],
            pcs=pcs,
        )
    return None


def mx_fhm_ship_qty(seller_sku: str) -> int | None:
    """MX-FHM03 → 3 件；未命中返回 None。"""
    body = strip_operator_prefix(str(seller_sku or "").strip())
    m = _MX_FHM_SHIP_RE.match(body)
    if not m:
        return None
    try:
        return max(1, int(m.group("n")))
    except (TypeError, ValueError):
        return None


def _parse_body_segment(body: str) -> ParsedSellerSku:
    """解析单段（无运营前缀、不再按 + 拆分）。"""
    seg = str(body or "").strip()
    if not seg:
        return ParsedSellerSku(raw="", body="", is_combo=False, parts=[], pcs=1)

    m_fhm = _MX_FHM_SHIP_RE.match(seg)
    if m_fhm:
        try:
            pcs = max(1, int(m_fhm.group("n")))
        except (TypeError, ValueError):
            pcs = 1
        return ParsedSellerSku(
            raw=seg,
            body=seg,
            is_combo=False,
            parts=["MX-FHM"],
            pcs=pcs,
        )

    if _is_whole_local_sku(seg):
        return ParsedSellerSku(
            raw=seg, body=seg, is_combo=False, parts=[seg], pcs=1
        )

    m_combo = _COMBO_RE.match(seg)
    if m_combo:
        parts = _combo_parts(m_combo.group(1))
        return ParsedSellerSku(
            raw=seg, body=seg, is_combo=True, parts=parts, pcs=1
        )

    m_zh = _COMBO_HEAD_RE.match(seg)
    if m_zh:
        parts = _combo_parts(m_zh.group(1))
        pcs, ok = _pcs_from_suffix_rest(m_zh.group("rest") or "")
        if parts and ok and pcs is not None:
            return ParsedSellerSku(
                raw=seg, body=seg, is_combo=True, parts=parts, pcs=pcs
            )

    suffixed = _apply_suffix_patterns(seg)
    if suffixed:
        return suffixed

    return ParsedSellerSku(
        raw=seg, body=seg, is_combo=False, parts=[seg], pcs=1
    )


def _try_plain_plus_combo(body: str) -> ParsedSellerSku | None:
    """
    平铺加号组合：A+B+C（非 ZH-(...) 包装）。
    各段独立解析件数，如 SYIF59635-1pcs+BBA006-1pcs。
    """
    if "+" not in body or _COMBO_HEAD_RE.match(body):
        return None
    if _is_whole_local_sku(body):
        return None

    segments = _combo_parts(body)
    if len(segments) <= 1:
        return None

    parts: list[str] = []
    part_qtys: list[int] = []
    for seg in segments:
        sub = _parse_body_segment(seg)
        if sub.is_combo and not sub.part_qtys:
            mult = max(1, int(sub.pcs or 1))
            for p in sub.parts:
                parts.append(p)
                part_qtys.append(mult)
        elif sub.is_combo and sub.part_qtys:
            for p, pq in zip(sub.parts, sub.part_qtys):
                parts.append(p)
                part_qtys.append(max(1, int(pq)))
        elif sub.parts:
            parts.append(sub.parts[0])
            part_qtys.append(max(1, int(sub.pcs or 1)))

    if len(parts) <= 1:
        return None

    return ParsedSellerSku(
        raw=body,
        body=body,
        is_combo=True,
        parts=parts,
        pcs=1,
        part_qtys=tuple(part_qtys),
    )


def is_combo_wrapper_sku(sku: str) -> bool:
    """是否卖家侧 ZH-(...) 包装码（本身不是蓝舸仓 SKU）。"""
    return bool(_COMBO_HEAD_RE.match(str(sku or "").strip()))


def parse_seller_sku(seller_sku: str) -> ParsedSellerSku:
    """
    将卖家 SKU 还原为原 SKU（可多个）与件数。
    无法识别后缀时：整串视为原 SKU，pcs=1。

    注意：ZH-(A)-2pcs / ZH-(A+B)--2pcs 必须先拆组合再计件数；
    A+B+C 平铺加号按段拆开；TK-ZS-2pcs 等整串本地 SKU 不按件数后缀处理。
    """
    raw = str(seller_sku or "").strip()
    body = strip_operator_prefix(raw)
    if not body:
        return ParsedSellerSku(raw=raw, body="", is_combo=False, parts=[], pcs=1)

    if _is_whole_local_sku(body):
        return ParsedSellerSku(
            raw=raw, body=body, is_combo=False, parts=[body], pcs=1
        )

    plus_combo = _try_plain_plus_combo(body)
    if plus_combo:
        return ParsedSellerSku(
            raw=raw,
            body=body,
            is_combo=plus_combo.is_combo,
            parts=plus_combo.parts,
            pcs=plus_combo.pcs,
            part_qtys=plus_combo.part_qtys,
        )

    parsed = _parse_body_segment(body)
    return ParsedSellerSku(
        raw=raw,
        body=body,
        is_combo=parsed.is_combo,
        parts=parsed.parts,
        pcs=parsed.pcs,
        part_qtys=parsed.part_qtys,
    )


def expand_deduct_targets(
    seller_sku: str, *, line_qty: int = 1
) -> list[tuple[str, int]]:
    """
    扣库存目标列表：[(原SKU, 扣减件数), ...]。
    组合 ZH-(A+B)：A、B 各扣 line_qty * pcs。
    平铺 A+B+C：各段按自身 pcs 扣减。
    多件 --2pcs / -2PCS-k1：原 SKU 扣 2 * line_qty。
    """
    parsed = parse_seller_sku(seller_sku)
    q = max(1, int(line_qty or 1))
    mult = max(1, int(parsed.pcs or 1))
    if not parsed.parts:
        return []
    if parsed.is_combo:
        if parsed.part_qtys and len(parsed.part_qtys) == len(parsed.parts):
            return [(p, q * max(1, int(pq))) for p, pq in zip(parsed.parts, parsed.part_qtys)]
        return [(p, q * mult) for p in parsed.parts]
    return [(parsed.parts[0], q * mult)]
