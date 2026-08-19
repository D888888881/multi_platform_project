import copy
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


RUNTIME_CONFIG_PATH = Path(__file__).with_name("shop_config_runtime.json")


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def load_runtime_config(path: Path | None = None) -> dict[str, Any]:
    cfg_path = path or RUNTIME_CONFIG_PATH
    if not cfg_path.exists():
        return {}
    with cfg_path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        return {}
    return data


def save_runtime_config(data: dict[str, Any], path: Path | None = None) -> None:
    cfg_path = path or RUNTIME_CONFIG_PATH
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    with cfg_path.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def merge_shop_config(base_cfg: dict[str, Any], shop_key: str) -> dict[str, Any]:
    runtime_cfg = load_runtime_config().get(shop_key, {})
    if not isinstance(runtime_cfg, dict):
        return copy.deepcopy(base_cfg)
    return _deep_merge(base_cfg, runtime_cfg)


def upsert_shop_runtime(shop_key: str, updates: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(updates, dict):
        raise ValueError("updates must be dict")

    all_cfg = load_runtime_config()
    current = all_cfg.get(shop_key, {})
    if not isinstance(current, dict):
        current = {}

    payload = _deep_merge(current, updates)
    payload["updated_at"] = datetime.now(timezone.utc).isoformat()
    all_cfg[shop_key] = payload
    save_runtime_config(all_cfg)
    return payload

