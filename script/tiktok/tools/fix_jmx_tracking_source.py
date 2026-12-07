"""一次性修正 JMX 运单 MapTracking 为蓝舸（本地运维脚本）。"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

_ORDER_DIR = Path(__file__).resolve().parent.parent
if str(_ORDER_DIR) not in sys.path:
    sys.path.insert(0, str(_ORDER_DIR))

from langex_open_api import fetch_langex_outbound_entries_by_waybills, login, load_langex_credentials

IDS = [
    "JMX500994267172",
    "JMX500979989225",
    "JMX500992780915",
    "JMX500994062928",
    "JMX500975452421",
    "JMX500993675055",
    "JMX500994188878",
    "JMX500993572661",
    "JMX500994203470",
    "JMX500989020492",
    "JMX500980571730",
]


def main() -> None:
    login(*load_langex_credentials())
    entries = fetch_langex_outbound_entries_by_waybills(IDS)
    stmts: list[str] = []
    for e in entries:
        tid = str(e["tracking_id"]).replace("'", "''")
        sku = str(e["local_sku"]).replace("'", "''")
        st = str(e.get("pack_state") or "已出库").strip()[:32].replace("'", "''")
        stmts.append(
            f"UPDATE oversell_map_tracking SET source='langex', local_sku='{sku}', "
            f"pack_state='{st}' WHERE tracking_id='{tid}';"
        )
        stmts.append(
            f"UPDATE oversell_profit_order SET warehouse='蓝舸仓', local_sku='{sku}', "
            f"langex_pack_state='{st}' WHERE tracking_id='{tid}';"
        )
    sql = "\n".join(stmts)
    mysql = r"C:\Program Files\MySQL\MySQL Server 8.0\bin\mysql.exe"
    proc = subprocess.run(
        [
            mysql,
            "--user=root",
            "--password=201314",
            "--host=127.0.0.1",
            "--default-character-set=utf8mb4",
            "multi_platform",
        ],
        input=sql.encode("utf-8"),
        capture_output=True,
    )
    if proc.returncode != 0:
        raise SystemExit(proc.stderr.decode("utf-8", errors="replace"))
    print(f"fixed {len(entries)} trackings")


if __name__ == "__main__":
    main()
