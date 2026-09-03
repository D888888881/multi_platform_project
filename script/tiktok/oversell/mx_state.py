"""墨西哥州名 → ECharts GeoJSON properties.name 归一化。"""

from __future__ import annotations

import re
import unicodedata


# 与 frontend/public/geo/mexico-states-wgs84.json 的 properties.name 对齐
_GEO_NAMES = frozenset(
    {
        "Aguascalientes",
        "Baja California",
        "Baja California Sur",
        "Campeche",
        "Chiapas",
        "Chihuahua",
        "Ciudad de México",
        "Colima",
        "Coahuila",
        "Durango",
        "Guanajuato",
        "Guerrero",
        "Hidalgo",
        "Jalisco",
        "México",
        "Michoacán",
        "Morelos",
        "Nayarit",
        "Nuevo León",
        "Oaxaca",
        "Puebla",
        "Querétaro",
        "Quintana Roo",
        "San Luis Potosí",
        "Sinaloa",
        "Sonora",
        "Tabasco",
        "Tamaulipas",
        "Tlaxcala",
        "Veracruz",
        "Yucatán",
        "Zacatecas",
    }
)

_ALIASES: dict[str, str] = {
    "cdmx": "Ciudad de México",
    "ciudad de mexico": "Ciudad de México",
    "ciudad de méxico": "Ciudad de México",
    "mexico city": "Ciudad de México",
    "distrito federal": "Ciudad de México",
    "df": "Ciudad de México",
    "edo mex": "México",
    "edo. mex": "México",
    "estado de mexico": "México",
    "estado de méxico": "México",
    "mexico": "México",
    "state of mexico": "México",
    "michoacan": "Michoacán",
    "michoacan de ocampo": "Michoacán",
    "nuevo leon": "Nuevo León",
    "queretaro": "Querétaro",
    "queretaro de arteaga": "Querétaro",
    "san luis potosi": "San Luis Potosí",
    "yucatan": "Yucatán",
    "veracruz de ignacio de la llave": "Veracruz",
    "veracruz-llave": "Veracruz",
    "coahuila de zaragoza": "Coahuila",
    "bc": "Baja California",
    "bcs": "Baja California Sur",
    "q roo": "Quintana Roo",
    "q. roo": "Quintana Roo",
    "gro": "Guerrero",
    "jal": "Jalisco",
    "gto": "Guanajuato",
    "slp": "San Luis Potosí",
    "nl": "Nuevo León",
    "tam": "Tamaulipas",
    "son": "Sonora",
    "sin": "Sinaloa",
    "chih": "Chihuahua",
    "chis": "Chiapas",
    "camp": "Campeche",
    "yuc": "Yucatán",
    "zac": "Zacatecas",
    "hgo": "Hidalgo",
    "mich": "Michoacán",
    "oax": "Oaxaca",
    "pue": "Puebla",
    "qro": "Querétaro",
    "tab": "Tabasco",
    "tamps": "Tamaulipas",
    "ags": "Aguascalientes",
    "col": "Colima",
    "dgo": "Durango",
    "mor": "Morelos",
    "nay": "Nayarit",
    "tlax": "Tlaxcala",
}


def _strip_accents(text: str) -> str:
    nf = unicodedata.normalize("NFD", text)
    return "".join(c for c in nf if unicodedata.category(c) != "Mn")


def _norm_key(text: str) -> str:
    s = _strip_accents(str(text or "").strip().lower())
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"[^a-z0-9\s.]", "", s)
    return s.strip()


def normalize_mx_state(raw: str | None) -> str:
    """TikTok / 人工录入 → GeoJSON 州名；无法识别返回空串。"""
    text = str(raw or "").strip()
    if not text:
        return ""
    if text in _GEO_NAMES:
        return text
    key = _norm_key(text)
    if not key:
        return ""
    if key in _ALIASES:
        return _ALIASES[key]
    # 去前缀 Estado de / Edo.
    for prefix in ("estado de ", "edo de ", "edo. ", "state of "):
        if key.startswith(prefix):
            sub = normalize_mx_state(key[len(prefix) :])
            if sub:
                return sub
    # 无重音精确匹配 canonical
    for name in _GEO_NAMES:
        if _norm_key(name) == key:
            return name
    # 包含关系（如 "Jalisco, Mexico"）
    for name in sorted(_GEO_NAMES, key=len, reverse=True):
        nk = _norm_key(name)
        if nk and (nk in key or key in nk):
            return name
    return ""


def to_map_geo_name(state: str | None) -> str:
    """聚合州名 → ECharts GeoJSON properties.name（与 normalize 一致，兼容旧库）。"""
    return normalize_mx_state(state)


def parse_recipient_geo(order: dict) -> tuple[str, str]:
    """从 Open API 订单 dict 解析 (state, city)。"""
    addr = order.get("recipient_address") or {}
    if not isinstance(addr, dict):
        return "", ""

    def _pick(*keys: str) -> str:
        for k in keys:
            v = addr.get(k)
            if v is not None and str(v).strip():
                return str(v).strip()
        return ""

    # district_info: [{"address_level": "L1", "address_name": "..."}, ...]
    district_info = addr.get("district_info") or addr.get("districts") or []
    by_level: dict[str, str] = {}
    if isinstance(district_info, list):
        for item in district_info:
            if not isinstance(item, dict):
                continue
            level = str(item.get("address_level") or item.get("level") or "").upper()
            name = str(item.get("address_name") or item.get("name") or "").strip()
            if level and name:
                by_level[level] = name

    state_raw = (
        _pick("state", "province", "province_code", "region")
        or by_level.get("L1")
        or by_level.get("L2")
        or _pick("district")
    )
    city_raw = _pick("city", "town") or by_level.get("L3") or by_level.get("L2")

    # MX 店铺：region 常为 Mexico，不作为州
    if _norm_key(state_raw) in {"mx", "mex", "mexico", "méxico"}:
        state_raw = by_level.get("L1") or _pick("district") or ""

    state = normalize_mx_state(state_raw)
    if not state and city_raw:
        state = normalize_mx_state(city_raw)
    return state, str(city_raw or "").strip()[:128]
