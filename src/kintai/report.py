"""勤務時間の集計とレポート出力(DB に依存しない純粋な計算)。"""
from __future__ import annotations

import csv
import io
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import List, Optional, Sequence

from .models import Employee, Record

STATUTORY_DAILY_MINUTES = 8 * 60  # 法定労働時間(1日)
WEEKDAYS = "月火水木金土日"


def minutes_between(start: datetime, end: datetime) -> int:
    return int((end - start).total_seconds() // 60)


def overlap_minutes(s1: datetime, e1: datetime, s2: datetime, e2: datetime) -> int:
    start, end = max(s1, s2), min(e1, e2)
    return minutes_between(start, end) if end > start else 0


def night_minutes(start: datetime, end: datetime) -> int:
    """[start, end) のうち深夜(22:00〜翌5:00)に当たる分数。"""
    total = 0
    day = start.date() - timedelta(days=1)
    while day <= end.date():
        window_start = datetime.combine(day, time(22, 0))
        window_end = datetime.combine(day + timedelta(days=1), time(5, 0))
        total += overlap_minutes(start, end, window_start, window_end)
        day += timedelta(days=1)
    return total


def required_break_minutes(work_minutes: int) -> int:
    """労基法34条: 6時間超で45分、8時間超で60分以上の休憩が必要。"""
    if work_minutes > 8 * 60:
        return 60
    if work_minutes > 6 * 60:
        return 45
    return 0


def format_hm(minutes: int) -> str:
    return f"{minutes // 60}:{minutes % 60:02d}"


@dataclass
class DayResult:
    record_id: int
    day: date
    clock_in: datetime
    clock_out: Optional[datetime]
    break_minutes: int = 0
    work_minutes: int = 0
    overtime_minutes: int = 0
    night_minutes: int = 0
    note: str = ""
    warnings: List[str] = field(default_factory=list)


def summarize_record(rec: Record) -> DayResult:
    result = DayResult(
        record_id=rec.id,
        day=rec.clock_in.date(),
        clock_in=rec.clock_in,
        clock_out=rec.clock_out,
        note=rec.note,
    )
    if rec.clock_out is None:
        result.warnings.append("退勤が打刻されていません")
        return result

    closed = []
    for b in rec.breaks:
        if b.end is None:
            result.warnings.append("休憩終了が打刻されていません(休憩として計上していません)")
            continue
        s, e = max(b.start, rec.clock_in), min(b.end, rec.clock_out)
        if e > s:
            closed.append((s, e))

    result.break_minutes = sum(minutes_between(s, e) for s, e in closed)
    result.work_minutes = minutes_between(rec.clock_in, rec.clock_out) - result.break_minutes
    result.overtime_minutes = max(0, result.work_minutes - STATUTORY_DAILY_MINUTES)
    result.night_minutes = night_minutes(rec.clock_in, rec.clock_out) - sum(
        night_minutes(s, e) for s, e in closed
    )

    need = required_break_minutes(result.work_minutes)
    if result.break_minutes < need:
        result.warnings.append(
            f"休憩が不足しています(必要 {need}分 / 実績 {result.break_minutes}分)"
        )
    return result


@dataclass
class MonthlySummary:
    employee: Employee
    year: int
    month: int
    days: List[DayResult]

    @property
    def work_days(self) -> int:
        return len({d.day for d in self.days if d.clock_out is not None})

    @property
    def total_work(self) -> int:
        return sum(d.work_minutes for d in self.days)

    @property
    def total_break(self) -> int:
        return sum(d.break_minutes for d in self.days)

    @property
    def total_overtime(self) -> int:
        return sum(d.overtime_minutes for d in self.days)

    @property
    def total_night(self) -> int:
        return sum(d.night_minutes for d in self.days)

    @property
    def warning_count(self) -> int:
        return sum(len(d.warnings) for d in self.days)


def build_monthly_summary(
    employee: Employee, year: int, month: int, records: Sequence[Record]
) -> MonthlySummary:
    return MonthlySummary(employee, year, month, [summarize_record(r) for r in records])


# ---------------------------------------------------------------- 出力
def _width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)


def _pad(text: str, width: int, right: bool = False) -> str:
    gap = " " * max(0, width - _width(text))
    return gap + text if right else text + gap


def _hm_or_dash(dt: Optional[datetime]) -> str:
    return dt.strftime("%H:%M") if dt else "--:--"


def render_text(summary: MonthlySummary) -> str:
    headers = ["ID", "日付", "出勤", "退勤", "休憩", "実働", "時間外", "深夜", "備考"]
    rows = []
    for d in summary.days:
        rows.append(
            [
                str(d.record_id),
                f"{d.day.month:02d}/{d.day.day:02d}({WEEKDAYS[d.day.weekday()]})",
                _hm_or_dash(d.clock_in),
                _hm_or_dash(d.clock_out),
                format_hm(d.break_minutes),
                format_hm(d.work_minutes),
                format_hm(d.overtime_minutes),
                format_hm(d.night_minutes),
                d.note,
            ]
        )
    widths = [max(_width(h), *(_width(r[i]) for r in rows)) if rows else _width(h)
              for i, h in enumerate(headers)]
    right_cols = {0, 4, 5, 6, 7}

    def line(cells: Sequence[str]) -> str:
        return "  ".join(_pad(c, widths[i], i in right_cols) for i, c in enumerate(cells)).rstrip()

    out = [
        f"{summary.year}年{summary.month}月 勤怠レポート: "
        f"{summary.employee.name} ({summary.employee.id})",
        "",
        line(headers),
        "-" * (sum(widths) + 2 * (len(widths) - 1)),
    ]
    out.extend(line(r) for r in rows)
    if not rows:
        out.append("(この月の記録はありません)")
    out += [
        "",
        f"出勤日数: {summary.work_days}日   総実働: {format_hm(summary.total_work)}   "
        f"休憩: {format_hm(summary.total_break)}   "
        f"時間外: {format_hm(summary.total_overtime)}   深夜: {format_hm(summary.total_night)}",
    ]
    warnings = [(d, w) for d in summary.days for w in d.warnings]
    if warnings:
        out += ["", f"警告 {len(warnings)}件:"]
        out += [f"  ! {d.day.month:02d}/{d.day.day:02d} (ID {d.record_id}): {w}" for d, w in warnings]
    return "\n".join(out)


def render_csv(summary: MonthlySummary) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["記録ID", "日付", "曜日", "出勤", "退勤", "休憩(分)", "実働(分)",
                "時間外(分)", "深夜(分)", "備考", "警告"])
    for d in summary.days:
        w.writerow([
            d.record_id, d.day.isoformat(), WEEKDAYS[d.day.weekday()],
            _hm_or_dash(d.clock_in), _hm_or_dash(d.clock_out),
            d.break_minutes, d.work_minutes, d.overtime_minutes, d.night_minutes,
            d.note, " / ".join(d.warnings),
        ])
    w.writerow([])
    w.writerow(["合計", "", "", "", "", summary.total_break, summary.total_work,
                summary.total_overtime, summary.total_night, "", ""])
    return buf.getvalue()
