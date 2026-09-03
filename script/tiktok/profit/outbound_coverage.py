"""蓝舸出库「已覆盖日期」区间：毛利计算按缺口增量拉取（默认无 overlap）。"""

from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any

COVERAGE_CURSOR_KEY = "profit_langex_outbound_coverage"


def _parse_day(text: str) -> date | None:
    raw = (text or "").strip()[:10]
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None


def merge_intervals(intervals: list[tuple[date, date]]) -> list[tuple[date, date]]:
    if not intervals:
        return []
    ordered = sorted((a, b) if a <= b else (b, a) for a, b in intervals)
    merged: list[list[date]] = [[ordered[0][0], ordered[0][1]]]
    for start, end in ordered[1:]:
        last = merged[-1]
        # 相邻也合并：6/1-7 与 6/8-8 → 6/1-8
        if start <= last[1] + timedelta(days=1):
            if end > last[1]:
                last[1] = end
        else:
            merged.append([start, end])
    return [(a, b) for a, b in merged]


def coverage_gaps(
    need_start: date,
    need_end: date,
    covered: list[tuple[date, date]],
) -> list[tuple[date, date]]:
    """求 need 相对 covered 的缺口区间（闭区间）。"""
    if need_start > need_end:
        return []
    gaps: list[tuple[date, date]] = []
    cursor = need_start
    for c_start, c_end in merge_intervals(covered):
        if c_end < need_start or c_start > need_end:
            continue
        if cursor < c_start:
            gap_end = min(need_end, c_start - timedelta(days=1))
            if cursor <= gap_end:
                gaps.append((cursor, gap_end))
        cursor = max(cursor, c_end + timedelta(days=1))
        if cursor > need_end:
            break
    if cursor <= need_end:
        gaps.append((cursor, need_end))
    return gaps


def load_coverage() -> list[tuple[date, date]]:
    from oversell.db import get_cursor

    raw = get_cursor(COVERAGE_CURSOR_KEY, "") or ""
    if not raw.strip():
        return []
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return []
    out: list[tuple[date, date]] = []
    if not isinstance(data, list):
        return []
    for item in data:
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            continue
        a = _parse_day(str(item[0]))
        b = _parse_day(str(item[1]))
        if a and b:
            out.append((a, b) if a <= b else (b, a))
    return merge_intervals(out)


def save_coverage(intervals: list[tuple[date, date]]) -> None:
    from oversell.db import set_cursor

    merged = merge_intervals(intervals)
    payload = [[a.isoformat(), b.isoformat()] for a, b in merged]
    set_cursor(COVERAGE_CURSOR_KEY, json.dumps(payload, ensure_ascii=False))


def expand_coverage(extra: list[tuple[date, date]]) -> list[tuple[date, date]]:
    merged = merge_intervals(load_coverage() + list(extra))
    save_coverage(merged)
    return merged


def plan_outbound_fetches(
    start_date: str,
    end_date: str,
    *,
    overlap_days: int = 0,
    force_full: bool = False,
) -> dict[str, Any]:
    """
    规划本次需要拉蓝舸的日期缺口。
    毛利算上月已完成单时 overlap_days=0；返回 gaps 为空则只读 MapTracking（不再重复拉 API）。
    """
    start = _parse_day(start_date)
    end = _parse_day(end_date)
    if not start or not end:
        return {
            "need_start": None,
            "need_end": None,
            "covered": [],
            "gaps": [],
            "skip_fetch": True,
        }
    if start > end:
        start, end = end, start

    ov = max(0, int(overlap_days))
    need_start = start - timedelta(days=ov)
    need_end = end + timedelta(days=ov)
    covered = [] if force_full else load_coverage()
    gaps = [(need_start, need_end)] if force_full else coverage_gaps(need_start, need_end, covered)
    return {
        "need_start": need_start,
        "need_end": need_end,
        "covered": covered,
        "gaps": gaps,
        "skip_fetch": len(gaps) == 0,
    }
