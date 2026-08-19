"""将 script/tiktok 下的 oversell / profit / pricing 暴露给 Django。

运行时与 IDE：把 script/tiktok 加入 sys.path；统一从本模块再导出，
避免 portal_api.views 等处直接写 `from oversell...` 导致分析器报未解析引用。
"""

from __future__ import annotations

import sys
from pathlib import Path

_TIKTOK_DIR = Path(__file__).resolve().parents[1] / "script" / "tiktok"
_tiktok = str(_TIKTOK_DIR)
if _tiktok not in sys.path:
    sys.path.insert(0, _tiktok)

# 以下导入依赖 script/tiktok 在 path 上（本文件顶部已注入）
from oversell import config as oversell_config  # noqa: E402
from oversell import job_manager as oversell_job_manager  # noqa: E402
from oversell.execute_message import execute_oversell_message  # noqa: E402
from oversell.inventory_zero import (  # noqa: E402
    execute_allocate_and_zero,
    execute_zero_others,
)
from oversell.job_manager import start_loop as oversell_start_loop  # noqa: E402
from oversell.job_manager import stop_loop as oversell_stop_loop  # noqa: E402
from oversell.runner import run_once as oversell_run_once  # noqa: E402
from pricing.executor import execute_from_portal_message  # noqa: E402
from profit.sync import (  # noqa: E402
    recompute_after_oversell,
    recompute_many_shops,
    recompute_shop_profit,
)

__all__ = [
    "oversell_config",
    "oversell_job_manager",
    "execute_allocate_and_zero",
    "execute_oversell_message",
    "execute_zero_others",
    "oversell_start_loop",
    "oversell_stop_loop",
    "oversell_run_once",
    "execute_from_portal_message",
    "recompute_after_oversell",
    "recompute_many_shops",
    "recompute_shop_profit",
]
