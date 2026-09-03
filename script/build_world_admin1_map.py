"""构建订单分布地图 GeoJSON：仅美国/墨西哥/中国显示省级，其余国家仅国界。

输出：frontend/public/geo/world-admin1.geojson
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GEO_DIR = ROOT / "frontend" / "public" / "geo"
OUT_PATH = GEO_DIR / "world-admin1.geojson"

# Natural Earth admin 字段 → world.json 国家名
NE_ADMIN1_ONLY = frozenset({"United States of America", "China"})
NE_TO_WORLD = {"United States of America": "United States"}
WORLD_SKIP = frozenset({"Mexico", "United States", "China"})


def simplify_geometry(obj, step: int = 3):
    if not obj:
        return obj
    if isinstance(obj[0], (int, float)):
        return obj
    if isinstance(obj[0][0], (int, float)):
        if len(obj) <= 6:
            return [[round(x, 1), round(y, 1)] for x, y in obj]
        slim = obj[::step]
        if slim[-1] != obj[-1]:
            slim.append(obj[-1])
        return [[round(x, 1), round(y, 1)] for x, y in slim]
    return [simplify_geometry(x, step) for x in obj]


def slim_feature(
    geometry: dict,
    *,
    name: str,
    admin0: str,
    level: str,
    step: int = 3,
) -> dict:
    return {
        "type": "Feature",
        "properties": {"name": name, "admin0": admin0, "level": level},
        "geometry": {
            "type": geometry["type"],
            "coordinates": simplify_geometry(geometry["coordinates"], step),
        },
    }


def main() -> None:
    world = json.loads((GEO_DIR / "world.json").read_text(encoding="utf-8"))
    mx = json.loads((GEO_DIR / "mexico-states-wgs84.json").read_text(encoding="utf-8"))
    ne_path = GEO_DIR / "ne_50m_admin1.json"
    if not ne_path.exists():
        raise SystemExit(f"缺少 {ne_path}，请先下载 Natural Earth 50m admin-1")
    ne = json.loads(ne_path.read_text(encoding="utf-8"))

    features: list[dict] = []

    ne_count = 0
    for f in ne["features"]:
        p = f["properties"]
        admin0 = str(p.get("admin") or "").strip()
        if admin0 not in NE_ADMIN1_ONLY:
            continue
        name = str(p.get("name") or p.get("name_en") or admin0).strip()
        if not name:
            continue
        features.append(
            slim_feature(f["geometry"], name=name, admin0=admin0, level="admin1")
        )
        ne_count += 1
    print(f"US + China admin1: {ne_count} features")

    for f in mx["features"]:
        name = f["properties"]["name"]
        features.append(
            slim_feature(
                f["geometry"], name=name, admin0="Mexico", level="admin1", step=2
            )
        )
    print(f"Mexico states: {len(mx['features'])} features")

    world_count = 0
    for f in world["features"]:
        name = str(f["properties"].get("name") or "").strip()
        if not name or name in WORLD_SKIP:
            continue
        features.append(
            slim_feature(
                f["geometry"], name=name, admin0=name, level="country", step=4
            )
        )
        world_count += 1
    print(f"Other countries: {world_count} features")

    out = {"type": "FeatureCollection", "features": features}
    OUT_PATH.write_text(
        json.dumps(out, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    size_mb = OUT_PATH.stat().st_size / 1024 / 1024
    print(f"Wrote {OUT_PATH} — {len(features)} features, {size_mb:.2f} MB")


if __name__ == "__main__":
    main()
