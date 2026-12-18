"""TikTok 订单毛利核算：关联联盟、海外仓、进货数据并导出 Excel。"""

from __future__ import annotations

import re
import sys
import warnings
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from openpyxl import Workbook
from openpyxl.utils import get_column_letter

warnings.filterwarnings(
    "ignore",
    message="Workbook contains no default style",
    category=UserWarning,
    module="openpyxl.styles.stylesheet",
)

# 允许从 tiktok/order 与 tiktok/alliance 导入
ORDER_DIR = Path(__file__).resolve().parent
ALLIANCE_DIR = ORDER_DIR.parent / "alliance"
if str(ALLIANCE_DIR) not in sys.path:
    sys.path.insert(0, str(ALLIANCE_DIR))

from tk_open_api_alliance import get_alliance_order_index_open_api  # noqa: E402
from tk_open_api_orders import flatten_open_api_order, get_all_orders_open_api  # noqa: E402
from transfer_time import generate_tiktok_time_range  # noqa: E402
from outbound_tracking import build_tracking_index, lookup_outbound_match  # noqa: E402
from langex_pack_state import resolve_langex_pack_state  # noqa: E402
from oversell.sku_naming import (  # noqa: E402
    expand_deduct_targets,
    naming_base_candidates,
    parse_seller_sku,
)

PROJECT_ROOT = ORDER_DIR.parents[1]
# 成本/重量等表放在 script/file/（兼容旧路径 project/file / ziniao 原仓）
_FILE_CANDIDATES = (
    ORDER_DIR / "file",  # script/tiktok/file
    ORDER_DIR.parent / "file",  # script/file
    PROJECT_ROOT / "script" / "file",
    PROJECT_ROOT / "file",
    Path(r"E:\py_projiect\auto_amazon_projiect\ziniao_multi_platform\file"),
)
FILE_DIR = next((p for p in _FILE_CANDIDATES if p.is_dir()), _FILE_CANDIDATES[0])


def _resolve_data_file(name: str) -> Path:
    """在多个候选目录中找数据文件（优先已存在的路径）。"""
    for base in _FILE_CANDIDATES:
        candidate = base / name
        if candidate.is_file():
            return candidate
    return FILE_DIR / name


RENT_BILL_FILE = _resolve_data_file("cangzuzhangdan.xlsx")
INVENTORY_FLOW_FILE = _resolve_data_file("kucunmingxi.xlsx")
PURCHASE_FILE = _resolve_data_file("Inventory_SalesConsumption_Statistics_Table.xlsx")
WEIGHT_FILE = _resolve_data_file("Weight_product.xlsx")

DEFAULT_WAREHOUSE_LABEL = "蓝舸仓"

# 成本/重量 Excel：按文件 mtime 进程内缓存
_purchase_cache: tuple[float, dict[str, float], dict[str, float]] | None = None
_weight_cache: tuple[float, dict[str, float]] | None = None
_storage_cache: tuple[float, float, dict[str, float]] | None = None


def _file_mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime if path.exists() else -1.0
    except OSError:
        return -1.0


EXCHANGE_RATE = 0.392126107756254
REFUND_RATE = 0.02
AD_SHOP_RATE = 0.08
PLATFORM_COMMISSION_RATE = 0.06
LAST_MILE_RATE = 0.08
IVA_RATE = 0.08
ISR_RATE = 0.025

WH2_STORAGE_RATE = 0.02
WH3_STORAGE_RATE = 0.02
# 全仓统一仓储费率（销售额 CNY × 费率）；wh2/wh3 配置项同步此默认
STORAGE_RATE = 0.02
LIULIN_OP_FEE_MXN = 10.0
SUNZONG_OP_FEE_MXN = 15.0

# 美妆2号仓 · 领星平台物流面单代发出库（CNY/单）
WH2_OUTBOUND_FEE_TIERS: list[tuple[float, float, float]] = [
    (0, 0.5, 5.0),
    (0.5, 1, 6.0),
]
WH2_WEIGHT_SURCHARGE_PER_KG_CNY = 1.0
WH2_ADDITIONAL_ITEM_FEE_CNY = 2.0
WH2_DEFAULT_WEIGHT_KG = 0.3
WH2_MAX_PACKAGE_KG = 60.0


def _active_rates() -> dict:
    """优先读门户可调公式；失败则用本模块默认常量。"""
    try:
        from profit.formula_settings import load_rates

        return load_rates()
    except Exception:
        return {
            "exchange_rate": EXCHANGE_RATE,
            "last_mile_extra_mxn": 8.0,
            "sample_last_mile_mxn": 49.0,
            "refund_rate": REFUND_RATE,
            "platform_commission_rate": PLATFORM_COMMISSION_RATE,
            "last_mile_rate": LAST_MILE_RATE,
            "ad_shop_rate": AD_SHOP_RATE,
            "iva_rate": IVA_RATE,
            "isr_rate": ISR_RATE,
            "tax_divisor": 1.16,
            "wh2_storage_rate": STORAGE_RATE,
            "wh3_storage_rate": STORAGE_RATE,
            "version_label": "v1",
        }

# 蓝舸仓等：墨西哥一件代发操作费（MXN），区间 lower < weight ≤ upper
INBOUND_OP_FEE_TIERS = [
    (0, 0.5, 5),
    (0.5, 1, 7),
    (1, 5, 9),
    (5, 10, 12),
    (10, 30, 15),
    (30, 10_000, 20),
]
# 出库：订单处理费（首件）+ 续件费/PCS（第 2 件起）
OUTBOUND_ORDER_FEE_TIERS = [
    (0, 0.5, 5),
    (0.5, 1, 5),
    (1, 2, 7),
    (2, 3, 10),
    (3, 5, 15),
    (5, 10, 20),
    (10, 20, 30),
    (20, 10_000, 40),
]
OUTBOUND_ADDITIONAL_FEE_TIERS = [
    (0, 0.5, 5),
    (0.5, 1, 5),
    (1, 2, 6),
    (2, 3, 6),
    (3, 5, 6),
    (5, 10, 6),
    (10, 20, 10),
    (20, 10_000, 20),
]
# 兼容旧引用
OUTBOUND_OP_FEE_TIERS = OUTBOUND_ORDER_FEE_TIERS
DEFAULT_WAREHOUSE_OP_FEE_MXN = 10.0

# 芯宏 · 美妆3号仓：一件代发出库打包操作费（CNY/包裹，价目表原生人民币）
XINHONG_WH3_ADDITIONAL_FEE_CNY = 2.0
# (lower, upper, 操作费, 包材费)
XINHONG_WH3_OP_FEE_TIERS: list[tuple[float, float, float, float]] = [
    (0, 0.5, 4.0, 1.0),
    (0.5, 1, 4.5, 1.0),
    (1, 2, 5.0, 1.0),
    (2, 5, 5.5, 2.0),
    (5, 10, 8.0, 5.0),
    (10, 20, 12.0, 5.0),
    (20, 30, 17.0, 5.0),
    (30, 35, 25.0, 5.0),
    (35, 40, 30.0, 5.0),
    (40, 45, 35.0, 5.0),
    (45, 50, 40.0, 5.0),
    (50, 55, 45.0, 5.0),
    (55, 10_000, 50.0, 5.0),
]
XINHONG_WH3_DEFAULT_WEIGHT_KG = 0.3


def _safe_float(value) -> float:
    try:
        if value is None or value == "":
            return 0.0
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _norm_sku(value) -> str:
    """Excel 数字 SKU → 无小数点字符串；空白剔除。"""
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value).strip()
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value == int(value):
            return str(int(value))
        return str(value).strip()
    text = str(value).strip()
    if text.endswith(".0") and text[:-2].isdigit():
        return text[:-2]
    return text


def _tier_fee(weight: float, tiers: list[tuple[float, float, float]]) -> float:
    """按重量区间返回费用，区间规则：lower < weight ≤ upper。"""
    if weight <= 0:
        return 0.0
    for lower, upper, fee in tiers:
        if lower < weight <= upper:
            return float(fee)
    return 0.0


def _tier_fee_mxn(weight_kg: float, tiers: list[tuple[float, float, float]]) -> float:
    return _tier_fee(weight_kg, tiers)


def calc_inbound_op_fee_mxn(weight_kg: float) -> float:
    return _tier_fee_mxn(weight_kg, INBOUND_OP_FEE_TIERS)


def calc_outbound_order_fee_mxn(weight_kg: float) -> float:
    """出库订单处理费（首件）。"""
    return _tier_fee_mxn(weight_kg, OUTBOUND_ORDER_FEE_TIERS)


def calc_outbound_additional_fee_mxn(weight_kg: float) -> float:
    """出库续件费 / 件（第 2 件起）。"""
    return _tier_fee_mxn(weight_kg, OUTBOUND_ADDITIONAL_FEE_TIERS)


def calc_outbound_op_fee_mxn(weight_kg: float) -> float:
    return calc_outbound_order_fee_mxn(weight_kg)


def _xinhong_wh3_tier_fees(weight_kg: float) -> tuple[float, float]:
    """芯宏3号仓：操作费 + 包材费（CNY）。"""
    w = weight_kg if weight_kg > 0 else XINHONG_WH3_DEFAULT_WEIGHT_KG
    for lower, upper, op_fee, pack_fee in XINHONG_WH3_OP_FEE_TIERS:
        if lower < w <= upper:
            return float(op_fee), float(pack_fee)
    return 0.0, 0.0


def calc_xinhong_warehouse3_op_fee(weight_kg: float, qty: int) -> dict[str, float]:
    """
    芯宏 · 美妆3号仓操作费（CNY）：
    操作费 + 续件费×(件数−1) + 包材费（每单一次）。
    例：20kg×3 件 → 12 + 2×2 + 5 = 21 CNY
    """
    q = max(1, int(qty or 1))
    op_fee, pack_fee = _xinhong_wh3_tier_fees(weight_kg)
    additional = XINHONG_WH3_ADDITIONAL_FEE_CNY * max(0, q - 1)
    total_cny = op_fee + additional + pack_fee
    fx = float(_active_rates()["exchange_rate"])
    mxn = total_cny / fx if fx > 0 else 0.0
    outbound_cny = op_fee + additional
    return {
        "weight_kg": weight_kg if weight_kg > 0 else 0.0,
        "xinhong_op_fee_cny": op_fee,
        "xinhong_packaging_fee_cny": pack_fee,
        "xinhong_additional_fee_cny": additional,
        "warehouse_op_fee_cny": total_cny,
        "warehouse_op_fee_mxn": mxn,
        "inbound_op_fee_mxn": (pack_fee / fx) if fx > 0 else 0.0,
        "outbound_op_fee_mxn": (outbound_cny / fx) if fx > 0 else 0.0,
        "unit_warehouse_op_fee_mxn": (total_cny / q / fx) if fx > 0 and q else 0.0,
    }


def calc_dropship_op_fee_mxn(weight_kg: float, qty: int) -> dict[str, float]:
    """
    蓝舸等 · 墨西哥一件代发操作费（MXN）：
    - 首件：入库 1 次 + 出库订单处理费
    - 第 2 件起：仅出库续件费（不再计入库）
    例 0.3kg×1 → 5+5=10；×3 → 10+5+5=20
    """
    q = max(1, int(qty or 1))
    if weight_kg <= 0:
        add_pc = DEFAULT_WAREHOUSE_OP_FEE_MXN / 2
        total = DEFAULT_WAREHOUSE_OP_FEE_MXN + add_pc * max(0, q - 1)
        return {
            "weight_kg": 0.0,
            "inbound_op_fee_mxn": 0.0,
            "outbound_op_fee_mxn": total,
            "unit_warehouse_op_fee_mxn": DEFAULT_WAREHOUSE_OP_FEE_MXN,
            "warehouse_op_fee_mxn": total,
        }
    inbound_once = calc_inbound_op_fee_mxn(weight_kg)
    order_fee = calc_outbound_order_fee_mxn(weight_kg)
    add_pc = calc_outbound_additional_fee_mxn(weight_kg)
    inbound_total = inbound_once
    outbound_total = order_fee + add_pc * max(0, q - 1)
    total_mxn = inbound_total + outbound_total
    unit_first = inbound_once + order_fee
    return {
        "weight_kg": weight_kg,
        "inbound_op_fee_mxn": inbound_total,
        "outbound_op_fee_mxn": outbound_total,
        "unit_warehouse_op_fee_mxn": unit_first,
        "warehouse_op_fee_mxn": total_mxn,
    }


def is_sample_order(order: dict) -> bool:
    """
    样品单：净销售≈0（达人/ affiliate 免费样品等）。
    Open API 若带 is_sample_order 字段也认。
    """
    if order.get("is_sample_order") in (True, 1, "1", "true", "True"):
        return True
    origin = _safe_float(order.get("main_order_origin_sale_price"))
    discount = _safe_float(order.get("seller_discount_total"))
    return (origin - discount) <= 0.01


def _seller_sku_mapped_local(order: dict) -> str:
    """MapSellerSku / 订单 enrichment 里已有的 seller→local 映射。"""
    seller = _norm_sku(order.get("sku") or order.get("seller_sku"))
    if not seller:
        return ""
    mapped = _norm_sku(order.get("seller_sku_map_local"))
    if mapped and mapped != seller:
        return mapped
    try:
        from oversell.db import get_seller_local_sku

        shop_id = str(order.get("shop_id") or "").strip() or None
        hit = get_seller_local_sku(seller, shop_id=shop_id)
        if hit:
            return _norm_sku(hit)
    except Exception:
        pass
    return ""


def _coerce_or_keep_local_sku(sku: str, *, purchase_keys: set[str] | None = None) -> str:
    s = _norm_sku(sku)
    if not s:
        return ""
    try:
        from oversell.sku_alias import coerce_known_local_sku

        hit = coerce_known_local_sku(s)
        if hit:
            return hit
    except ImportError:
        pass
    keys = purchase_keys or set()
    if keys and s in keys:
        return s
    return s


def _local_sku_after_tracking_match(
    order: dict,
    match: dict,
    *,
    purchase_keys: set[str] | None = None,
) -> str:
    """
    tracking 命中后的 local_sku：
    1) 卖家 SKU 已有映射 → 用映射
    2) 否则 → 出库详情 customerSku（索引里的 local_sku）
    """
    mapped = _seller_sku_mapped_local(order)
    if mapped:
        return _coerce_or_keep_local_sku(mapped, purchase_keys=purchase_keys) or mapped
    raw = _norm_sku(match.get("local_sku"))
    return _coerce_or_keep_local_sku(raw, purchase_keys=purchase_keys) or raw


def _physical_qty_from_seller_naming(seller_sku: str, *, order_qty: int = 1) -> int | None:
    """卖家 SKU 命名件数（如 MX-FHM03→3）；无规则返回 None。"""
    q = max(1, int(order_qty or 1))
    try:
        from oversell.sku_naming import mx_fhm_ship_qty

        n = mx_fhm_ship_qty(seller_sku)
        if n:
            return n * q
    except ImportError:
        pass
    parsed = parse_seller_sku(seller_sku)
    mult = max(1, int(parsed.pcs or 1))
    if mult > 1 or (parsed.parts and parsed.parts[0] == "MX-FHM"):
        return mult * q
    return None


def resolve_order_outbound(
    order: dict,
    tracking_index: dict[str, dict],
    *,
    purchase_keys: set[str] | None = None,
) -> tuple[str, str]:
    """
    解析 (local_sku, 海外仓)，优先级：
    1) tracking 出库匹配 → 有卖家映射用映射，否则用出库详情 local_sku
    2) seller_sku → local_sku 字典
    3) DB local_sku_hint（且不得等于卖家 SKU，避免把 TK-xxx-2PCS 当仓 SKU）
    4) 用采购表校验：seller / 去包装后缀 / 去 TK- 前缀
    禁止：无依据时把 seller_sku 直接当 local_sku；禁止采纳非货盘 SKU
    """
    import re

    try:
        from oversell.sku_alias import coerce_known_local_sku
    except ImportError:
        coerce_known_local_sku = None  # type: ignore[assignment,misc]

    def _known(sku: str) -> str:
        if not sku:
            return ""
        if coerce_known_local_sku is not None:
            return coerce_known_local_sku(sku) or ""
        return sku if purchase_keys and sku in (purchase_keys or set()) else ""

    match = lookup_outbound_match(order.get("tracking_id"), tracking_index)
    if not match and isinstance(order, dict):
        try:
            from outbound_tracking import lookup_outbound_match_for_order

            match = lookup_outbound_match_for_order(order, tracking_index)
        except ImportError:
            pass
    if match and match.get("local_sku"):
        ls = _local_sku_after_tracking_match(
            order, match, purchase_keys=purchase_keys
        )
        if ls:
            return (
                ls,
                match.get("warehouse", DEFAULT_WAREHOUSE_LABEL) or DEFAULT_WAREHOUSE_LABEL,
            )

    seller = _norm_sku(order.get("sku") or order.get("seller_sku"))
    mapped = _known(_norm_sku(order.get("seller_sku_map_local")))
    if mapped and mapped != seller:
        return mapped, DEFAULT_WAREHOUSE_LABEL

    hint = _known(_norm_sku(order.get("local_sku_hint") or order.get("local_sku")))
    if hint and hint != seller:
        return hint, DEFAULT_WAREHOUSE_LABEL

    keys = purchase_keys or set()
    if seller and keys:
        parsed = parse_seller_sku(seller)
        if parsed.is_combo and len(parsed.parts) > 1:
            try:
                from oversell.sku_alias import combo_local_display

                resolved = [_known(_norm_sku(p)) for p in parsed.parts]
                if all(resolved):
                    display = combo_local_display(resolved)
                    if display:
                        return display, DEFAULT_WAREHOUSE_LABEL
            except Exception:
                pass
        else:
            candidates: list[str] = []
            no_pack = re.sub(r"-\d+PCS$", "", seller, flags=re.I).strip()
            for raw in (seller, no_pack):
                if not raw:
                    continue
                if raw not in candidates:
                    candidates.append(raw)
                no_tk = re.sub(r"^TK-", "", raw, flags=re.I).strip()
                if no_tk and no_tk not in candidates:
                    candidates.append(no_tk)
            matched = [_known(c) for c in candidates]
            matched = [c for c in matched if c]
            if matched:
                matched.sort(key=lambda x: (x.upper().startswith("TK-"), len(x), x))
                return matched[0], DEFAULT_WAREHOUSE_LABEL

    return "", DEFAULT_WAREHOUSE_LABEL


@dataclass(frozen=True)
class ProfitCostLine:
    """单条成本行：命名部件 → 本地 SKU + 物理件数。"""

    part_sku: str
    local_sku: str
    physical_qty: int


def _part_local_candidates(part_sku: str) -> list[str]:
    """命名部件 → 采购表匹配候选（顺序有意义）。"""
    part = _norm_sku(part_sku)
    if not part:
        return []
    out: list[str] = []
    for raw in naming_base_candidates(part):
        for cand in (raw, re.sub(r"-\d+PCS$", "", raw, flags=re.I).strip(), re.sub(r"^TK-", "", raw, flags=re.I).strip()):
            c = str(cand or "").strip()
            if c and c not in out:
                out.append(c)
    return out


def _lookup_weight_kg(local_sku: str, sku_weight_map: dict[str, float]) -> float:
    """按本地 SKU 及 TK- 变体从蓝舸产品库查重量。"""
    sku = _norm_sku(local_sku)
    if not sku:
        return 0.0
    candidates: list[str] = [sku]
    no_tk = re.sub(r"^TK-", "", sku, flags=re.I).strip()
    if no_tk and no_tk not in candidates:
        candidates.append(no_tk)
    if not sku.upper().startswith("TK-"):
        with_tk = f"TK-{sku}"
        if with_tk not in candidates:
            candidates.append(with_tk)
    for cand in candidates:
        w = _safe_float(sku_weight_map.get(cand))
        if w > 0:
            return w
    return 0.0


def _resolve_part_local_sku(part_sku: str, purchase_keys: set[str]) -> str:
    """将命名部件解析为本地 SKU（采购表 / 别名 / 仓 SKU）。"""
    keys = purchase_keys or set()
    matched = [c for c in _part_local_candidates(part_sku) if c in keys]

    weight_map: dict[str, float] = {}
    try:
        from profit.product_catalog import load_weight_map

        weight_map = load_weight_map()
    except Exception:
        pass

    if matched:
        part_norm = _norm_sku(part_sku).upper()

        def _rank(x: str) -> tuple:
            return (
                0 if x.upper() == part_norm else 1,
                0 if weight_map.get(x, 0) > 0 else 1,
                1 if x.upper().startswith("TK-") else 0,
                len(x),
                x,
            )

        matched.sort(key=_rank)
        try:
            from oversell.sku_alias import coerce_known_local_sku

            return coerce_known_local_sku(matched[0]) or ""
        except Exception:
            return matched[0] if matched[0] in keys else ""

    try:
        from oversell.sku_alias import coerce_known_local_sku, is_known_warehouse_sku, resolve_alias_local_sku

        for cand in naming_base_candidates(part_sku):
            alias = resolve_alias_local_sku(cand)
            if alias:
                return alias
            if is_known_warehouse_sku(cand):
                return cand
    except Exception:
        pass

    part = _norm_sku(part_sku)
    try:
        from oversell.sku_alias import coerce_known_local_sku

        if part:
            return coerce_known_local_sku(part) or ""
    except Exception:
        pass
    return ""


def _community_canonical_local(local_sku: str) -> str:
    """映射共同体 canonical；不在表内则原样返回。"""
    sku = _norm_sku(local_sku)
    if not sku:
        return ""
    try:
        from oversell.sku_alias import community_canonical

        return _norm_sku(community_canonical(sku)) or sku
    except Exception:
        return sku


def _locals_same_community(local_skus: list[str]) -> bool:
    """多个本地 SKU 是否同属一个映射共同体。"""
    skus = [_norm_sku(s) for s in local_skus if _norm_sku(s)]
    if not skus:
        return False
    if len(skus) == 1:
        return True
    try:
        from oversell.sku_alias import same_community

        first = skus[0]
        return all(same_community(first, s) for s in skus[1:])
    except Exception:
        return len(set(s.lower() for s in skus)) == 1


def _sum_target_physical_qty(targets: list[tuple[str, int]], *, fallback: int) -> int:
    if not targets:
        return max(1, fallback)
    return max(1, sum(max(1, int(q)) for _, q in targets))


def _outbound_physical_qty_from_match(match: dict | None) -> int | None:
    """已出库且索引带 outbound_qty 时，用于成本件数。"""
    if not match:
        return None
    try:
        from langex_pack_state import is_langex_pack_counted, normalize_langex_pack_state

        state = normalize_langex_pack_state(
            match.get("pack_state") or match.get("state")
        )
        if not is_langex_pack_counted(state):
            return None
    except Exception:
        pass
    raw = match.get("outbound_qty")
    if raw in (None, ""):
        raw = match.get("qty")
    if raw in (None, ""):
        return None
    try:
        q = int(float(raw))
        return q if q > 0 else None
    except (TypeError, ValueError):
        return None


def _finalize_combo_cost_lines(
    lines: list[ProfitCostLine],
    *,
    seller_sku: str,
    tracked_local: str = "",
) -> tuple[list[ProfitCostLine], str]:
    """
    组合成本行收尾：
    - 同映射共同体（如 RO145 左+右）：合并为一条 canonical，件数累加，展示单一 local_sku
    - 跨 SKU 真组合（如 SYIF59635+BBA006）：保留多行分别计费，展示用 + 连接
    """
    if not lines:
        return lines, _community_canonical_local(tracked_local)

    locals_ordered = [_norm_sku(ln.local_sku) for ln in lines if ln.local_sku]
    if not locals_ordered:
        return lines, _community_canonical_local(tracked_local)

    if len(locals_ordered) == 1:
        return lines, locals_ordered[0]

    if _locals_same_community(locals_ordered):
        canon = _community_canonical_local(tracked_local or locals_ordered[0])
        phys = sum(max(1, int(ln.physical_qty)) for ln in lines)
        merged = [
            ProfitCostLine(
                part_sku=seller_sku or lines[0].part_sku,
                local_sku=canon,
                physical_qty=max(1, phys),
            )
        ]
        return merged, canon

    display = "+".join(ln.local_sku for ln in lines if ln.local_sku)
    try:
        from oversell.sku_alias import is_valid_persisted_local_sku

        if display and not is_valid_persisted_local_sku(display):
            display = ""
    except Exception:
        pass
    return lines, display


def build_profit_cost_lines(
    order: dict,
    tracking_index: dict[str, dict],
    *,
    purchase_keys: set[str] | None = None,
) -> tuple[list[ProfitCostLine], str, str, int, int]:
    """
    按卖家命名展开成本行（PCS 多件 / ZH 组合）。
    返回 (cost_lines, display_local_sku, warehouse, order_qty, physical_qty)。

    组合规则：
    - 同映射共同体（AFS-RO145L-2+AFS-RO145R-2）：算多件，但 local_sku 合并为 canonical 一条
    - 真多品组合（SYIF59635-1pcs+BBA006-1pcs）：多行分别计费，local_sku 用 + 展示多个
    - 有出库 tracking 且同共同体：以 tracking 为准合并；跨 SKU 真组合仍拆开计费
    """
    keys = purchase_keys or set()
    seller_sku = _norm_sku(order.get("sku") or order.get("seller_sku"))
    order_qty = max(1, int(order.get("quantity") or 1))

    targets = expand_deduct_targets(seller_sku, line_qty=order_qty)
    if not targets:
        targets = [(seller_sku, order_qty)] if seller_sku else []

    warehouse = DEFAULT_WAREHOUSE_LABEL
    try:
        from outbound_tracking import lookup_outbound_match_for_order

        match = lookup_outbound_match_for_order(order, tracking_index)
    except ImportError:
        match = lookup_outbound_match(order.get("tracking_id"), tracking_index)
    tracked = ""
    if match and match.get("local_sku"):
        tracked = _local_sku_after_tracking_match(
            order, match, purchase_keys=keys
        )
    outbound_qty = _outbound_physical_qty_from_match(match)
    if match and tracked:
        warehouse = match.get("warehouse", DEFAULT_WAREHOUSE_LABEL) or DEFAULT_WAREHOUSE_LABEL

    lines: list[ProfitCostLine] = []
    outbound_lines = match.get("outbound_lines") if match else None
    if isinstance(outbound_lines, list) and len(outbound_lines) > 1:
        state_ok = True
        try:
            from langex_pack_state import (
                is_langex_pack_counted,
                normalize_langex_pack_state,
            )

            state_ok = is_langex_pack_counted(
                normalize_langex_pack_state(
                    (match or {}).get("pack_state") or (match or {}).get("state")
                )
            )
        except ImportError:
            state_ok = True
        if state_ok:
            for item in outbound_lines:
                if not isinstance(item, dict):
                    continue
                sku = str(item.get("local_sku") or "").strip()
                if not sku:
                    continue
                try:
                    pq = max(1, int(float(item.get("qty") or 1)))
                except (TypeError, ValueError):
                    pq = 1
                lines.append(
                    ProfitCostLine(
                        part_sku=seller_sku or sku,
                        local_sku=sku,
                        physical_qty=pq,
                    )
                )
            if lines:
                display = "+".join(ln.local_sku for ln in lines if ln.local_sku)
                physical_qty = sum(ln.physical_qty for ln in lines)
                return lines, display, warehouse, order_qty, physical_qty

    if len(targets) == 1:
        part, phys_qty = targets[0]
        if tracked:
            local = tracked
            if outbound_qty:
                phys_qty = outbound_qty
            else:
                named = _physical_qty_from_seller_naming(seller_sku, order_qty=order_qty)
                if named:
                    phys_qty = named
        else:
            local, wh = resolve_order_outbound(order, tracking_index, purchase_keys=keys)
            if not local:
                local = _resolve_part_local_sku(part, keys)
            warehouse = wh or warehouse
        lines.append(
            ProfitCostLine(
                part_sku=part,
                local_sku=local,
                physical_qty=max(1, int(phys_qty)),
            )
        )
    else:
        for part, phys_qty in targets:
            local = _resolve_part_local_sku(part, keys)
            lines.append(
                ProfitCostLine(
                    part_sku=part,
                    local_sku=local,
                    physical_qty=max(1, int(phys_qty)),
                )
            )

    lines, display_local = _finalize_combo_cost_lines(
        lines,
        seller_sku=seller_sku,
        tracked_local=tracked,
    )
    if not display_local:
        display_local, warehouse = resolve_order_outbound(
            order, tracking_index, purchase_keys=keys
        )

    physical_qty = sum(ln.physical_qty for ln in lines) or _sum_target_physical_qty(
        targets, fallback=order_qty
    )
    return lines, display_local, warehouse, order_qty, physical_qty


def _aggregate_warehouse_costs(
    cost_lines: list[ProfitCostLine],
    *,
    warehouse: str,
    order_weight_kg: float,
    sales_cny: float,
    sku_weight_map: dict[str, float],
    storage_coeff: dict[str, float],
    display_local_sku: str,
    purchase_price: dict[str, float],
    headway_price: dict[str, float],
) -> dict:
    """按物理件数汇总各部件采购/头程/操作费；仓储费仍按订单销售额计一次。"""
    purchase_cost_total = 0.0
    headway_cost_total = 0.0
    warehouse_op_fee_cny = 0.0
    inbound_op_fee_mxn = 0.0
    outbound_op_fee_mxn = 0.0
    unit_warehouse_op_fee_mxn = 0.0
    warehouse_op_fee_mxn = 0.0
    effective_weight_kg = order_weight_kg

    for ln in cost_lines:
        loc = ln.local_sku
        pq = ln.physical_qty
        purchase_cost_total += float(purchase_price.get(loc, 0.0) if loc else 0.0) * pq
        headway_cost_total += float(headway_price.get(loc, 0.0) if loc else 0.0) * pq

        weight_kg = order_weight_kg if order_weight_kg > 0 else _lookup_weight_kg(loc, sku_weight_map)
        if weight_kg > 0 and effective_weight_kg <= 0:
            effective_weight_kg = weight_kg
        wh_fee = calc_oms_warehouse_fees(
            warehouse,
            loc,
            weight_kg,
            pq,
            0.0,
            sku_weight_map,
            storage_coeff,
        )
        warehouse_op_fee_cny += float(wh_fee["warehouse_op_fee_cny"])
        inbound_op_fee_mxn += float(wh_fee["inbound_op_fee_mxn"])
        outbound_op_fee_mxn += float(wh_fee["outbound_op_fee_mxn"])
        unit_warehouse_op_fee_mxn += float(wh_fee["unit_warehouse_op_fee_mxn"])
        warehouse_op_fee_mxn += float(wh_fee["warehouse_op_fee_mxn"])

    storage_fee = calc_oms_warehouse_fees(
        warehouse,
        display_local_sku,
        effective_weight_kg,
        1,
        sales_cny,
        sku_weight_map,
        storage_coeff,
    )
    return {
        "purchase_cost_total": purchase_cost_total,
        "headway_cost_total": headway_cost_total,
        "warehouse_op_fee_cny": warehouse_op_fee_cny,
        "inbound_op_fee_mxn": inbound_op_fee_mxn,
        "outbound_op_fee_mxn": outbound_op_fee_mxn,
        "unit_warehouse_op_fee_mxn": unit_warehouse_op_fee_mxn,
        "warehouse_op_fee_mxn": warehouse_op_fee_mxn,
        "warehouse_storage_rate": storage_fee["warehouse_storage_rate"],
        "warehouse_storage_fee": storage_fee["warehouse_storage_fee"],
        "warehouse_storage_mxn": storage_fee["warehouse_storage_mxn"],
        "storage_fee_coefficient": storage_fee["storage_fee_coefficient"],
        "weight_kg": storage_fee["weight_kg"],
        "海外仓": warehouse,
    }


def load_sku_weight() -> dict[str, float]:
    """蓝舸 SKU 重量：优先读门户 LangexProduct（蓝舸 API 同步）。"""
    global _weight_cache
    if _weight_cache is not None:
        return dict(_weight_cache[1])

    weights: dict[str, float] = {}
    try:
        from profit.product_catalog import load_weight_map

        weights = load_weight_map(use_cache=False)
    except Exception:
        pass

    _weight_cache = (0.0, weights)
    return dict(weights)


def calc_warehouse2_op_fee(weight_kg: float, qty: int) -> dict[str, float]:
    """
    美妆2号仓 · 平台物流面单代发出库（CNY）：
    操作费(按重量档) + 续重(总重>1kg 时 1元/kg) + 续件 2×(件数−1)
    """
    q = max(1, int(qty or 1))
    raw_w = weight_kg if weight_kg > 0 else WH2_DEFAULT_WEIGHT_KG
    w = min(float(raw_w), WH2_MAX_PACKAGE_KG)

    if w <= 0.5:
        base_cny = 5.0
    elif w <= 1.0:
        base_cny = 6.0
    else:
        base_cny = 6.0 + (w - 1.0) * WH2_WEIGHT_SURCHARGE_PER_KG_CNY

    additional_cny = WH2_ADDITIONAL_ITEM_FEE_CNY * max(0, q - 1)
    total_cny = base_cny + additional_cny
    fx = float(_active_rates()["exchange_rate"])
    mxn = total_cny / fx if fx > 0 else 0.0
    return {
        "weight_kg": weight_kg if weight_kg > 0 else 0.0,
        "wh2_base_fee_cny": base_cny,
        "wh2_additional_item_fee_cny": additional_cny,
        "warehouse_op_fee_cny": total_cny,
        "warehouse_op_fee_mxn": mxn,
        "inbound_op_fee_mxn": 0.0,
        "outbound_op_fee_mxn": mxn,
        "unit_warehouse_op_fee_mxn": (mxn / q) if q else 0.0,
    }


def calc_warehouse2_op_fee_cny(weight_kg: float, qty: int) -> float:
    """美妆2号仓操作费（CNY）。"""
    return calc_warehouse2_op_fee(weight_kg, qty)["warehouse_op_fee_cny"]


def calc_warehouse3_op_fee_cny(weight_kg: float, qty: int) -> float:
    """美妆3号仓（芯宏）操作费（CNY）。"""
    return calc_xinhong_warehouse3_op_fee(weight_kg, qty)["warehouse_op_fee_cny"]


def calc_lange_warehouse_op_fee(weight_kg: float, qty: int) -> dict:
    """蓝舸仓 · 墨西哥一件代发（MXN → CNY）。"""
    fx = float(_active_rates()["exchange_rate"])
    fee = calc_dropship_op_fee_mxn(weight_kg, qty)
    fee["warehouse_op_fee_cny"] = fee["warehouse_op_fee_mxn"] * fx
    return fee


def calc_oms_warehouse_fees(
    warehouse: str,
    local_sku: str,
    weight_kg: float,
    qty: int,
    sales_cny: float,
    sku_weight_map: dict[str, float],
    storage_coeff: dict[str, float],
) -> dict:
    """根据出库平台匹配的海外仓计算操作费；仓储费全仓统一 = 销售额 × 费率。"""
    rates = _active_rates()
    fx = float(rates["exchange_rate"])
    # 全店统一：优先 wh2 配置项（门户「仓储费率」），默认 2%
    storage_rate = float(
        rates.get("wh2_storage_rate")
        if rates.get("wh2_storage_rate") is not None
        else STORAGE_RATE
    )

    if warehouse == DEFAULT_WAREHOUSE_LABEL:
        effective_weight = weight_kg if weight_kg > 0 else _lookup_weight_kg(local_sku, sku_weight_map)
    else:
        effective_weight = weight_kg

    result = {
        "海外仓": warehouse,
        "weight_kg": effective_weight,
        "warehouse_storage_rate": 0.0,
        "warehouse_storage_fee": 0.0,
        "warehouse_storage_mxn": 0.0,
        "storage_fee_coefficient": 0.0,
        "inbound_op_fee_mxn": 0.0,
        "outbound_op_fee_mxn": 0.0,
        "unit_warehouse_op_fee_mxn": 0.0,
        "warehouse_op_fee_mxn": 0.0,
        "warehouse_op_fee_cny": 0.0,
    }

    if warehouse in ("刘林", "刘林二号仓"):
        result["warehouse_op_fee_mxn"] = LIULIN_OP_FEE_MXN
        result["warehouse_op_fee_cny"] = LIULIN_OP_FEE_MXN * fx
    elif warehouse == "孙总":
        result["warehouse_op_fee_mxn"] = SUNZONG_OP_FEE_MXN
        result["warehouse_op_fee_cny"] = SUNZONG_OP_FEE_MXN * fx
    elif warehouse == "美妆2号仓":
        wh2 = calc_warehouse2_op_fee(effective_weight, qty)
        result["warehouse_op_fee_cny"] = wh2["warehouse_op_fee_cny"]
        result["warehouse_op_fee_mxn"] = wh2["warehouse_op_fee_mxn"]
        result["outbound_op_fee_mxn"] = wh2["outbound_op_fee_mxn"]
        result["unit_warehouse_op_fee_mxn"] = wh2["unit_warehouse_op_fee_mxn"]
    elif warehouse == "美妆3号仓":
        xh = calc_xinhong_warehouse3_op_fee(effective_weight, qty)
        result["warehouse_op_fee_cny"] = xh["warehouse_op_fee_cny"]
        result["warehouse_op_fee_mxn"] = xh["warehouse_op_fee_mxn"]
        result["inbound_op_fee_mxn"] = xh["inbound_op_fee_mxn"]
        result["outbound_op_fee_mxn"] = xh["outbound_op_fee_mxn"]
        result["unit_warehouse_op_fee_mxn"] = xh["unit_warehouse_op_fee_mxn"]
    else:
        # 蓝舸仓：墨西哥 MXN 一件代发价目表
        lange_fee = calc_lange_warehouse_op_fee(effective_weight, qty)
        result.update(lange_fee)

    # 全仓统一：仓储费 = 销售额(CNY) × 费率（与仓别无关）
    _ = storage_coeff  # 保留入参兼容旧调用，不再参与计费
    result["warehouse_storage_rate"] = storage_rate
    result["warehouse_storage_fee"] = float(sales_cny or 0.0) * storage_rate
    result["warehouse_storage_mxn"] = 0.0
    result["storage_fee_coefficient"] = 0.0
    return result


def load_storage_fee_coefficient() -> dict[str, float]:
    """
    仓储费系数 = 仓租账单按 SKU 金额合计 / 库存明细按 SKU 变化量合计。
    仓租账单使用「条码」列，库存明细使用「SKU」列。按双文件 mtime 缓存。
    """
    global _storage_cache
    from openpyxl import load_workbook

    m1 = _file_mtime(RENT_BILL_FILE)
    m2 = _file_mtime(INVENTORY_FLOW_FILE)
    if (
        _storage_cache is not None
        and _storage_cache[0] == m1
        and _storage_cache[1] == m2
    ):
        return dict(_storage_cache[2])

    rent_by_sku: dict[str, float] = defaultdict(float)
    if RENT_BILL_FILE.exists():
        wb = load_workbook(RENT_BILL_FILE, read_only=True, data_only=True)
        ws = wb.active
        headers = [str(c.value).strip() if c.value is not None else "" for c in next(ws.iter_rows(min_row=1, max_row=1))]
        sku_col = headers.index("条码") if "条码" in headers else 3
        amount_col = headers.index("金额") if "金额" in headers else 7
        for row in ws.iter_rows(min_row=2, values_only=True):
            if not row or row[sku_col] is None:
                continue
            sku = str(row[sku_col]).strip()
            rent_by_sku[sku] += _safe_float(row[amount_col])
        wb.close()

    flow_by_sku: dict[str, float] = defaultdict(float)
    if INVENTORY_FLOW_FILE.exists():
        wb = load_workbook(INVENTORY_FLOW_FILE, read_only=True, data_only=True)
        ws = wb.active
        headers = [str(c.value).strip() if c.value is not None else "" for c in next(ws.iter_rows(min_row=1, max_row=1))]
        sku_col = headers.index("SKU")
        change_col = headers.index("变化量")
        for row in ws.iter_rows(min_row=2, values_only=True):
            if not row or row[sku_col] is None:
                continue
            sku = str(row[sku_col]).strip()
            flow_by_sku[sku] += abs(_safe_float(row[change_col]))
        wb.close()

    coeff: dict[str, float] = {}
    for sku in set(rent_by_sku) | set(flow_by_sku):
        flow_total = flow_by_sku.get(sku, 0.0)
        coeff[sku] = rent_by_sku.get(sku, 0.0) / flow_total if flow_total else 0.0
    _storage_cache = (m1, m2, coeff)
    return dict(coeff)


def load_purchase_and_headway_price() -> tuple[dict[str, float], dict[str, float]]:
    """采购/头程单价：优先读门户配置库；失败再回落 Excel（按 mtime 缓存）。"""
    global _purchase_cache

    # 1) 门户配置（DB）
    try:
        from profit.cost_catalog import load_price_maps

        purchase, headway = load_price_maps()
        if purchase or headway:
            return purchase, headway
    except Exception:
        pass

    # 2) Excel 回落
    from openpyxl import load_workbook

    mtime = _file_mtime(PURCHASE_FILE)
    if _purchase_cache is not None and _purchase_cache[0] == mtime and mtime >= 0:
        return dict(_purchase_cache[1]), dict(_purchase_cache[2])

    purchase: dict[str, float] = {}
    headway: dict[str, float] = {}
    if not PURCHASE_FILE.exists():
        print(f"[profit] 未找到采购/头程表: {PURCHASE_FILE}")
        _purchase_cache = (mtime, purchase, headway)
        return purchase, headway

    wb = load_workbook(PURCHASE_FILE, read_only=True, data_only=True)
    ws = wb.active
    headers = [str(c.value).strip() if c.value is not None else "" for c in next(ws.iter_rows(min_row=1, max_row=1))]
    sku_col = headers.index("SKU")
    purchase_col = headers.index("采购单价￥")
    headway_col = headers.index("头程单价￥")
    for row in ws.iter_rows(min_row=2, values_only=True):
        if not row or row[sku_col] is None:
            continue
        sku = _norm_sku(row[sku_col])
        if not sku:
            continue
        purchase[sku] = _safe_float(row[purchase_col])
        headway[sku] = _safe_float(row[headway_col])
    wb.close()
    _purchase_cache = (mtime, purchase, headway)
    return dict(purchase), dict(headway)


def calc_profit_row(
    order: dict,
    alliance: dict[str, dict],
    storage_coeff: dict[str, float],
    purchase_price: dict[str, float],
    headway_price: dict[str, float],
    sku_weight_map: dict[str, float],
    tracking_index: dict[str, dict],
    *,
    platform_commission_rate: float | None = None,
    refund_rate_ctx: dict | None = None,
) -> dict:
    rates = _active_rates()
    fx = float(rates["exchange_rate"])
    default_refund_rate = float(rates["refund_rate"])
    platform_rate = (
        float(platform_commission_rate)
        if platform_commission_rate is not None
        else float(rates["platform_commission_rate"])
    )
    last_mile_rate = float(rates["last_mile_rate"])
    last_mile_extra_mxn = float(rates.get("last_mile_extra_mxn") or 0)
    sample_last_mile_mxn = float(rates.get("sample_last_mile_mxn") or 49.0)
    ad_rate = float(rates["ad_shop_rate"])
    iva_rate = float(rates["iva_rate"])
    isr_rate = float(rates["isr_rate"])
    tax_div = float(rates["tax_divisor"]) or 1.16

    seller_sku = order["sku"]
    parsed = parse_seller_sku(seller_sku)
    cost_lines, local_sku, warehouse, order_qty, physical_qty = build_profit_cost_lines(
        order,
        tracking_index,
        purchase_keys=set(purchase_price.keys()),
    )
    langex_pack_state = resolve_langex_pack_state(
        order.get("tracking_id"),
        tracking_index,
        order_id=order.get("main_order_id"),
    )
    outbound_order_number = ""
    try:
        from langex_pack_state import resolve_outbound_order_no
        from outbound_tracking import lookup_outbound_match_for_order

        match = lookup_outbound_match_for_order(order, tracking_index or {})
        outbound_order_number = resolve_outbound_order_no(match)
    except Exception:
        outbound_order_number = ""
    refund_rate = default_refund_rate
    refund_project_group = ""
    if refund_rate_ctx is not None:
        try:
            from profit.refund_rate_catalog import resolve_refund_rate_for_local_sku

            refund_rate, refund_project_group = resolve_refund_rate_for_local_sku(
                local_sku,
                refund_rate_ctx,
                default=default_refund_rate,
            )
        except Exception:
            refund_rate = default_refund_rate
    qty = order_qty
    origin = order["main_order_origin_sale_price"]
    discount = order["seller_discount_total"]

    net_sales_mxn = origin - discount
    sample = is_sample_order(order)
    sales = net_sales_mxn * fx

    refund_mxn = net_sales_mxn * refund_rate
    refund = refund_mxn * fx

    platform_commission_mxn = net_sales_mxn * platform_rate
    platform_commission = platform_commission_mxn * fx

    alliance_row = alliance.get(order["main_order_id"], {})
    influencer_commission_mxn = _safe_float(alliance_row.get("influencer_commission_mxn"))
    influencer_commission = influencer_commission_mxn * fx
    influencer_ad_commission_mxn = _safe_float(alliance_row.get("influencer_ad_commission_mxn"))
    influencer_ad_commission = influencer_ad_commission_mxn * fx

    if sample:
        last_mile_fee = sample_last_mile_mxn * fx
        last_mile_extra_fee = 0.0
    else:
        last_mile_fee = sales * last_mile_rate
        # 订单维度固定尾程额外（与件数无关）
        last_mile_extra_fee = max(0.0, last_mile_extra_mxn) * fx

    tax_base_mxn = net_sales_mxn - refund_mxn
    iva_tax_mxn = tax_base_mxn / tax_div * iva_rate
    iva_tax = iva_tax_mxn * fx
    isr_tax_mxn = tax_base_mxn / tax_div * isr_rate
    isr_tax = isr_tax_mxn * fx

    platform_net_receipt = (
        sales
        - refund
        - platform_commission
        - influencer_commission
        - influencer_ad_commission
        - last_mile_fee
        - last_mile_extra_fee
        - iva_tax
        - isr_tax
    )

    ad_fee = ad_rate * sales

    weight_kg = _safe_float(order.get("weight_kg"))
    wh_fee = _aggregate_warehouse_costs(
        cost_lines,
        warehouse=warehouse,
        order_weight_kg=weight_kg,
        sales_cny=sales,
        sku_weight_map=sku_weight_map,
        storage_coeff=storage_coeff,
        display_local_sku=local_sku,
        purchase_price=purchase_price,
        headway_price=headway_price,
    )
    warehouse_op_fee = wh_fee["warehouse_op_fee_cny"]
    warehouse_storage_fee = wh_fee["warehouse_storage_fee"]
    inbound_op_fee_mxn = wh_fee["inbound_op_fee_mxn"]
    outbound_op_fee_mxn = wh_fee["outbound_op_fee_mxn"]
    unit_warehouse_op_fee_mxn = wh_fee["unit_warehouse_op_fee_mxn"]
    warehouse_op_fee_mxn = wh_fee["warehouse_op_fee_mxn"]
    storage_unit_mxn = wh_fee["storage_fee_coefficient"]
    warehouse_storage_mxn = wh_fee["warehouse_storage_mxn"]
    effective_weight_kg = wh_fee["weight_kg"]
    purchase_cost_total = wh_fee["purchase_cost_total"]
    headway_cost_total = wh_fee["headway_cost_total"]

    unit_purchase = (
        purchase_cost_total / physical_qty if physical_qty > 0 else 0.0
    )
    unit_headway = headway_cost_total / physical_qty if physical_qty > 0 else 0.0

    gross_profit = (
        platform_net_receipt
        - ad_fee
        - warehouse_op_fee
        - warehouse_storage_fee
        - purchase_cost_total
        - headway_cost_total
    )

    return {
        **order,
        "local_sku": local_sku,
        "seller_sku": seller_sku,
        "physical_qty": physical_qty,
        "seller_pcs": int(parsed.pcs or 1),
        "langex_pack_state": langex_pack_state,
        "outbound_order_number": outbound_order_number,
        "cost_parts": "+".join(
            f"{ln.local_sku or ln.part_sku}×{ln.physical_qty}" for ln in cost_lines
        ),
        "exchange_rate": fx,
        "refund_rate": refund_rate,
        "refund_project_group": refund_project_group,
        "ad_shop_rate": ad_rate,
        "net_sales_mxn": round(net_sales_mxn, 4),
        "sales": round(sales, 4),
        "refund_mxn": round(refund_mxn, 4),
        "refund": round(refund, 4),
        "platform_commission_mxn": round(platform_commission_mxn, 4),
        "platform_commission": round(platform_commission, 4),
        "influencer_commission_mxn": round(influencer_commission_mxn, 4),
        "influencer_commission": round(influencer_commission, 4),
        "influencer_ad_commission_mxn": round(influencer_ad_commission_mxn, 4),
        "influencer_ad_commission": round(influencer_ad_commission, 4),
        "last_mile_fee": round(last_mile_fee, 4),
        "last_mile_extra_mxn": round(last_mile_extra_mxn, 4),
        "last_mile_extra_fee": round(last_mile_extra_fee, 4),
        "iva_tax_mxn": round(iva_tax_mxn, 4),
        "iva_tax": round(iva_tax, 4),
        "isr_tax_mxn": round(isr_tax_mxn, 4),
        "isr_tax": round(isr_tax, 4),
        "platform_net_receipt": round(platform_net_receipt, 4),
        "ad_fee": round(ad_fee, 4),
        "海外仓": wh_fee["海外仓"],
        "weight_kg": round(effective_weight_kg, 4),
        "inbound_op_fee_mxn": round(inbound_op_fee_mxn, 4),
        "outbound_op_fee_mxn": round(outbound_op_fee_mxn, 4),
        "unit_warehouse_op_fee_mxn": round(unit_warehouse_op_fee_mxn, 4),
        "warehouse_op_fee_mxn": round(warehouse_op_fee_mxn, 4),
        "warehouse_op_fee_cny": round(warehouse_op_fee, 4),
        "warehouse_op_fee": round(warehouse_op_fee, 4),
        "warehouse_storage_rate": round(wh_fee["warehouse_storage_rate"], 4),
        "storage_fee_coefficient": round(storage_unit_mxn, 6),
        "warehouse_storage_mxn": round(warehouse_storage_mxn, 4),
        "warehouse_storage_fee": round(warehouse_storage_fee, 4),
        "unit_purchase_price": round(unit_purchase, 4),
        "unit_headway_price": round(unit_headway, 4),
        "purchase_cost_total": round(purchase_cost_total, 4),
        "headway_cost_total": round(headway_cost_total, 4),
        "gross_profit": round(gross_profit, 4),
    }


def build_cancelled_profit_row(order: dict, tracking_index: dict[str, dict]) -> dict:
    """已取消订单：保留基本信息，不参与毛利计算，指标字段置 0。"""
    rates = _active_rates()
    seller_sku = order.get("sku", "")
    parsed = parse_seller_sku(seller_sku)
    order_qty = max(1, int(order.get("quantity") or 1))
    targets = expand_deduct_targets(seller_sku, line_qty=order_qty)
    physical_qty = sum(q for _, q in targets) if targets else order_qty
    _, local_sku, warehouse, _, _ = build_profit_cost_lines(
        order,
        tracking_index,
        purchase_keys=None,
    )
    langex_pack_state = resolve_langex_pack_state(
        order.get("tracking_id"),
        tracking_index,
        order_id=order.get("main_order_id"),
    )
    outbound_order_number = ""
    try:
        from langex_pack_state import resolve_outbound_order_no
        from outbound_tracking import lookup_outbound_match_for_order

        outbound_order_number = resolve_outbound_order_no(
            lookup_outbound_match_for_order(order, tracking_index or {})
        )
    except Exception:
        outbound_order_number = ""
    return {
        **order,
        "local_sku": local_sku,
        "seller_sku": seller_sku,
        "physical_qty": physical_qty,
        "seller_pcs": int(parsed.pcs or 1),
        "langex_pack_state": langex_pack_state,
        "outbound_order_number": outbound_order_number,
        "cost_parts": "",
        "exchange_rate": float(rates["exchange_rate"]),
        "refund_rate": float(rates["refund_rate"]),
        "ad_shop_rate": float(rates["ad_shop_rate"]),
        "net_sales_mxn": 0,
        "sales": 0,
        "refund_mxn": 0,
        "refund": 0,
        "platform_commission_mxn": 0,
        "platform_commission": 0,
        "influencer_commission_mxn": 0,
        "influencer_commission": 0,
        "influencer_ad_commission_mxn": 0,
        "influencer_ad_commission": 0,
        "last_mile_fee": 0,
        "last_mile_extra_mxn": 0,
        "last_mile_extra_fee": 0,
        "iva_tax_mxn": 0,
        "iva_tax": 0,
        "isr_tax_mxn": 0,
        "isr_tax": 0,
        "platform_net_receipt": 0,
        "ad_fee": 0,
        "海外仓": warehouse,
        "inbound_op_fee_mxn": 0,
        "outbound_op_fee_mxn": 0,
        "unit_warehouse_op_fee_mxn": 0,
        "warehouse_op_fee_mxn": 0,
        "warehouse_op_fee_cny": 0,
        "warehouse_op_fee": 0,
        "warehouse_storage_rate": 0,
        "storage_fee_coefficient": 0,
        "warehouse_storage_mxn": 0,
        "warehouse_storage_fee": 0,
        "unit_purchase_price": 0,
        "unit_headway_price": 0,
        "purchase_cost_total": 0,
        "headway_cost_total": 0,
        "gross_profit": 0,
    }


def build_unmapped_profit_row(order: dict, tracking_index: dict[str, dict]) -> dict:
    """OrderLine 未映射 local_sku：保留订单信息，销售额/毛利不参与统计。"""
    row = build_cancelled_profit_row(order, tracking_index)
    row["order_line_mapped"] = False
    row["calc_version"] = "v1-unmapped"
    return row


def build_no_outbound_profit_row(order: dict, tracking_index: dict[str, dict]) -> dict:
    """Tracking 无出库匹配（出库状态「未匹配」）：保留订单信息，销售额/毛利不参与统计。"""
    row = build_cancelled_profit_row(order, tracking_index)
    row["order_line_mapped"] = order.get("order_line_mapped", True)
    row["calc_version"] = "v1-no-outbound"
    return row


PROFIT_HEADERS = [
    "shop_name",
    "main_order_id",
    "sku",
    "local_sku",
    "seller_sku",
    "physical_qty",
    "seller_pcs",
    "cost_parts",
    "海外仓",
    "quantity",
    "main_order_origin_sale_price",
    "seller_discount_total",
    "create_time",
    "product_name",
    "tracking_id",
    "order_status",
    "image_url",
    "exchange_rate",
    "refund_rate",
    "ad_shop_rate",
    "net_sales_mxn",
    "sales",
    "refund_mxn",
    "refund",
    "platform_commission_mxn",
    "platform_commission",
    "influencer_commission_mxn",
    "influencer_commission",
    "influencer_ad_commission_mxn",
    "influencer_ad_commission",
    "last_mile_fee",
    "last_mile_extra_mxn",
    "last_mile_extra_fee",
    "iva_tax_mxn",
    "iva_tax",
    "isr_tax_mxn",
    "isr_tax",
    "platform_net_receipt",
    "ad_fee",
    "weight_kg",
    "inbound_op_fee_mxn",
    "outbound_op_fee_mxn",
    "unit_warehouse_op_fee_mxn",
    "warehouse_op_fee_mxn",
    "warehouse_op_fee_cny",
    "warehouse_op_fee",
    "warehouse_storage_rate",
    "storage_fee_coefficient",
    "warehouse_storage_mxn",
    "warehouse_storage_fee",
    "unit_purchase_price",
    "unit_headway_price",
    "purchase_cost_total",
    "headway_cost_total",
    "gross_profit",
]


def save_profit_to_excel(rows: list[dict], filename: str | Path) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Profit"
    ws.append(PROFIT_HEADERS)
    for row in rows:
        ws.append([row.get(col, 0) for col in PROFIT_HEADERS])

    for col_idx, _ in enumerate(PROFIT_HEADERS, start=1):
        max_length = len(PROFIT_HEADERS[col_idx - 1])
        for cell in ws.iter_cols(min_col=col_idx, max_col=col_idx, min_row=2, values_only=True):
            for value in cell:
                if value is not None:
                    max_length = max(max_length, len(str(value)))
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max_length + 2, 40)

    wb.save(filename)
    print(f"✅ 已保存 {len(rows)} 条毛利记录到 {filename}")


def _load_alliance_index_safe(
    order_ids: list[str],
    *,
    shop_id: str | None = None,
) -> dict[str, dict]:
    """通过 Finance Open API 按订单拉取联盟佣金（须用对应店铺凭证）。"""
    if not order_ids:
        return {}
    try:
        return get_alliance_order_index_open_api(order_ids, shop_id=shop_id)
    except Exception as exc:
        print(f"⚠️ Open API 联盟佣金拉取失败，达人佣金按 0 计算: {exc}")
        return {}


def calc_profit_report(
    time_range: list[str],
    shop: str,
    output_excel: str | Path,
    outbound_start: str = "2026-06-01 00:00:00",
    outbound_end: str = "2026-06-07 23:59:59",
    count: int = 50,
    print_result: bool = True,
) -> list[dict]:
    """拉取时间范围内全部订单并计算毛利，导出 Excel。"""
    shop_label = str(output_excel).replace(".xlsx", "")

    print("并行拉取: TikTok 订单（Open API） + 三平台出库（直连）...")
    with ThreadPoolExecutor(max_workers=2) as executor:
        tiktok_future = executor.submit(
            get_all_orders_open_api,
            time_range,
            shop_label,
            page_size=count,
            print_result=False,
        )
        outbound_future = executor.submit(
            build_tracking_index,
            outbound_start,
            outbound_end,
        )
        raw_orders = tiktok_future.result()
        tracking_index = outbound_future.result()

    flat_orders = [flatten_open_api_order(item, shop_label) for item in raw_orders]
    cancelled_count = sum(1 for o in flat_orders if o.get("order_status") == "已取消")
    active_count = len(flat_orders) - cancelled_count

    # 仅对未取消订单拉财务流水中的联盟佣金（已取消不参与毛利）
    active_order_ids = [
        o["main_order_id"]
        for o in flat_orders
        if o.get("order_status") != "已取消" and o.get("main_order_id")
    ]
    alliance = _load_alliance_index_safe(active_order_ids, shop_id=shop)
    storage_coeff = load_storage_fee_coefficient()
    purchase_price, headway_price = load_purchase_and_headway_price()
    sku_weight_map = load_sku_weight()
    refund_rate_ctx = None
    try:
        from profit.refund_rate_catalog import build_refund_rate_context

        refund_rate_ctx = build_refund_rate_context()
    except Exception:
        refund_rate_ctx = None

    shop_commission_rate: float | None = None
    account_fee_total = 0.0
    try:
        from datetime import date as _date

        from oversell_app.models import Shop

        shop_obj = Shop.objects.filter(pk=shop).first()
        if shop_obj is not None:
            as_of = None
            if time_range and len(time_range) >= 2:
                as_of = _date.fromisoformat(str(time_range[1])[:10])
            shop_commission_rate = shop_obj.effective_shop_commission_rate(as_of=as_of)
            if shop_obj.need_account_fee and float(shop_obj.account_fee_cny or 0) > 0:
                account_fee_total = float(shop_obj.account_fee_cny)
    except Exception:
        pass

    matched_count = sum(
        1 for o in flat_orders if lookup_outbound_match(o.get("tracking_id"), tracking_index)
    )
    print(f"订单 tracking 匹配出库: {matched_count}/{len(flat_orders)}")

    profit_rows = []
    for order in flat_orders:
        if order.get("order_status") == "已取消":
            profit_rows.append(build_cancelled_profit_row(order, tracking_index))
        else:
            profit_rows.append(
                calc_profit_row(
                    order,
                    alliance,
                    storage_coeff,
                    purchase_price,
                    headway_price,
                    sku_weight_map,
                    tracking_index,
                    platform_commission_rate=shop_commission_rate,
                    refund_rate_ctx=refund_rate_ctx,
                )
            )

    if account_fee_total > 0:
        active_rows = [r for r in profit_rows if r.get("order_status") != "已取消"]
        n = max(1, len(active_rows))
        share = account_fee_total / n
        for r in active_rows:
            r["account_fee"] = round(share, 4)
            r["gross_profit"] = round(float(r.get("gross_profit") or 0) - share, 4)

    if cancelled_count:
        print(
            f"已取消订单 {cancelled_count} 条：不请求详情、不参与毛利计算，"
            "但保留 main_order_id / sku / 状态 / 数量 / 创建时间 等基本信息"
        )

    if print_result:
        print(
            f"=== 毛利核算 {shop_label} === 共 {len(profit_rows)} 条"
            f"（有效核算 {active_count}，已取消保留 {cancelled_count}）"
        )
        for row in profit_rows[:5]:
            print(
                row["main_order_id"],
                "tk_sku:", row["sku"],
                "local_sku:", row.get("local_sku"),
                "海外仓:", row["海外仓"],
                "毛利:", row["gross_profit"],
            )
        if len(profit_rows) > 5:
            print(f"... 其余 {len(profit_rows) - 5} 条已写入 Excel")

    save_profit_to_excel(profit_rows, output_excel)
    return profit_rows


if __name__ == "__main__":
    start_date = "2026-06-01"
    end_date = "2026-06-07"
    time_range = generate_tiktok_time_range(start_date, end_date)
    calc_profit_report(
        time_range,
        shop="TK-13",
        output_excel="TK-13-profit.xlsx",
        outbound_start=f"{start_date} 00:00:00",
        outbound_end=f"{end_date} 23:59:59",
    )
