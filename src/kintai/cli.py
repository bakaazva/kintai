"""コマンドラインインターフェース。"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import date, datetime, timedelta
from typing import List, Optional, Tuple

from . import __version__
from .db import connect
from .report import build_monthly_summary, format_hm, render_csv, render_text
from .service import AttendanceError, AttendanceService

DEFAULT_DB = "~/.kintai/kintai.db"
DT_FORMAT_HINT = "例: 2026-12-11 09:00 または 09:00"


# ------------------------------------------------------------ 入力のパース
def _is_time_only(text: str) -> bool:
    return " " not in text.strip() and "T" not in text.strip()


def parse_dt(text: str, base: Optional[date] = None) -> datetime:
    """'YYYY-MM-DD HH:MM' または 'HH:MM'(base の日付、省略時は今日)をパースする。"""
    cleaned = text.strip().replace("T", " ")
    try:
        return datetime.strptime(cleaned, "%Y-%m-%d %H:%M")
    except ValueError:
        pass
    try:
        t = datetime.strptime(cleaned, "%H:%M").time()
    except ValueError:
        raise AttendanceError(f"日時の形式が正しくありません: '{text}' ({DT_FORMAT_HINT})") from None
    return datetime.combine(base or date.today(), t)


def parse_out(text: str, clock_in: datetime) -> datetime:
    """退勤時刻。時刻のみで出勤より前になる場合は翌日(夜勤)とみなす。"""
    dt = parse_dt(text, clock_in.date())
    if _is_time_only(text) and dt <= clock_in:
        dt += timedelta(days=1)
    return dt


def parse_break(spec: str, clock_in: datetime) -> Tuple[datetime, datetime]:
    """'12:00-13:00' 形式の休憩。出勤日基準で、日をまたぐ場合は翌日とみなす。"""
    parts = spec.split("-")
    if len(parts) != 2:
        raise AttendanceError(f"休憩は '12:00-13:00' の形式で指定してください: '{spec}'")
    start = parse_dt(parts[0], clock_in.date())
    end = parse_dt(parts[1], clock_in.date())
    if start < clock_in:
        start += timedelta(days=1)
        end += timedelta(days=1)
    if end <= start:
        end += timedelta(days=1)
    return start, end


def parse_month(text: Optional[str]) -> Tuple[int, int]:
    if text is None:
        today = date.today()
        return today.year, today.month
    try:
        d = datetime.strptime(text, "%Y-%m")
    except ValueError:
        raise AttendanceError(f"月の形式が正しくありません: '{text}' (例: 2026-12)") from None
    return d.year, d.month


def _fmt(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M")


# ------------------------------------------------------------ コマンド実装
def cmd_employee_add(svc: AttendanceService, args) -> None:
    emp = svc.add_employee(args.id, args.name)
    print(f"登録しました: {emp.id} {emp.name}")


def cmd_employee_list(svc: AttendanceService, args) -> None:
    employees = svc.list_employees()
    if not employees:
        print("社員が登録されていません。`kintai employee add ID 氏名` で登録してください。")
    for e in employees:
        print(f"{e.id}\t{e.name}")


def _punch(action: str, label: str):
    def run(svc: AttendanceService, args) -> None:
        now = parse_dt(args.at) if args.at else None
        rec = getattr(svc, action)(args.employee_id, now)
        name = svc.get_employee(args.employee_id).name
        when = {
            "clock_in": rec.clock_in,
            "clock_out": rec.clock_out,
            "start_break": rec.breaks[-1].start if rec.breaks else None,
            "end_break": rec.breaks[-1].end if rec.breaks else None,
        }[action]
        print(f"{name} さん {label}: {_fmt(when)} (記録ID {rec.id})")

    return run


def cmd_status(svc: AttendanceService, args) -> None:
    name = svc.get_employee(args.employee_id).name
    state, rec = svc.status(args.employee_id)
    if state == "off":
        print(f"{name} さん: 勤務外")
        return
    elapsed = format_hm(int((datetime.now() - rec.clock_in).total_seconds() // 60))
    if state == "on_break":
        since = next(b.start for b in rec.breaks if b.end is None)
        print(f"{name} さん: 休憩中 ({since:%H:%M} から) / 出勤 {_fmt(rec.clock_in)}")
    else:
        print(f"{name} さん: 勤務中 / 出勤 {_fmt(rec.clock_in)} (経過 {elapsed})")


def cmd_report(svc: AttendanceService, args) -> None:
    year, month = parse_month(args.month)
    emp = svc.get_employee(args.employee_id)
    summary = build_monthly_summary(emp, year, month, svc.get_records(emp.id, year, month))
    print(render_text(summary))
    if args.csv:
        with open(args.csv, "w", encoding="utf-8-sig", newline="") as f:
            f.write(render_csv(summary))
        print(f"\nCSV を出力しました: {args.csv}")


def cmd_add(svc: AttendanceService, args) -> None:
    clock_in = parse_dt(args.clock_in)
    clock_out = parse_out(args.clock_out, clock_in)
    breaks = [parse_break(b, clock_in) for b in args.breaks]
    rec = svc.add_record(args.employee_id, clock_in, clock_out, breaks, args.note or "")
    print(f"記録を追加しました (記録ID {rec.id}): {_fmt(rec.clock_in)} 〜 {_fmt(rec.clock_out)}")


def cmd_edit(svc: AttendanceService, args) -> None:
    rec = svc.get_record(args.record_id)
    new_in = parse_dt(args.clock_in, rec.clock_in.date()) if args.clock_in else None
    new_out = (
        parse_out(args.clock_out, new_in or rec.clock_in) if args.clock_out else None
    )
    rec = svc.edit_record(args.record_id, new_in, new_out, args.note)
    out = _fmt(rec.clock_out) if rec.clock_out else "勤務中"
    print(f"記録 {rec.id} を修正しました: {_fmt(rec.clock_in)} 〜 {out}")


def cmd_delete(svc: AttendanceService, args) -> None:
    svc.delete_record(args.record_id)
    print(f"記録 {args.record_id} を削除しました。")


HANDLERS = {
    "employee-add": cmd_employee_add,
    "employee-list": cmd_employee_list,
    "in": _punch("clock_in", "出勤"),
    "out": _punch("clock_out", "退勤"),
    "break-start": _punch("start_break", "休憩開始"),
    "break-end": _punch("end_break", "休憩終了"),
    "status": cmd_status,
    "report": cmd_report,
    "add": cmd_add,
    "edit": cmd_edit,
    "delete": cmd_delete,
}


# ------------------------------------------------------------ パーサ
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="kintai", description="シンプルな勤怠管理システム")
    p.add_argument(
        "--db",
        default=os.environ.get("KINTAI_DB", DEFAULT_DB),
        help=f"データベースのパス (環境変数 KINTAI_DB / 既定: {DEFAULT_DB})",
    )
    p.add_argument("--version", action="version", version=f"kintai {__version__}")
    sub = p.add_subparsers(dest="command", required=True, metavar="コマンド")

    emp = sub.add_parser("employee", help="社員の登録・一覧")
    esub = emp.add_subparsers(dest="action", required=True)
    e_add = esub.add_parser("add", help="社員を登録する")
    e_add.add_argument("id", help="社員ID")
    e_add.add_argument("name", help="氏名")
    esub.add_parser("list", help="社員の一覧")

    for name, help_ in [
        ("in", "出勤する"),
        ("out", "退勤する"),
        ("break-start", "休憩を開始する"),
        ("break-end", "休憩を終了する"),
    ]:
        sp = sub.add_parser(name, help=help_)
        sp.add_argument("employee_id", help="社員ID")
        sp.add_argument("--at", help=f"打刻時刻を指定 ({DT_FORMAT_HINT})。省略時は現在時刻")

    st = sub.add_parser("status", help="現在の勤務状態を表示する")
    st.add_argument("employee_id")

    rp = sub.add_parser("report", help="月次レポートを表示する")
    rp.add_argument("employee_id")
    rp.add_argument("--month", help="対象月 YYYY-MM (省略時は今月)")
    rp.add_argument("--csv", metavar="FILE", help="CSV にも出力する (Excel 向け UTF-8 BOM 付き)")

    ad = sub.add_parser("add", help="打刻漏れの勤務を手動で追加する")
    ad.add_argument("employee_id")
    ad.add_argument("--in", dest="clock_in", required=True, help="出勤 (YYYY-MM-DD HH:MM)")
    ad.add_argument("--out", dest="clock_out", required=True, help="退勤 (HH:MM または日時)")
    ad.add_argument("--break", dest="breaks", action="append", default=[],
                    metavar="HH:MM-HH:MM", help="休憩 (複数指定可)")
    ad.add_argument("--note", help="備考")

    ed = sub.add_parser("edit", help="記録の出退勤時刻・備考を修正する")
    ed.add_argument("record_id", type=int, help="記録ID (report の ID 列)")
    ed.add_argument("--in", dest="clock_in", help="出勤 (HH:MM または日時)")
    ed.add_argument("--out", dest="clock_out", help="退勤 (HH:MM または日時)")
    ed.add_argument("--note", help="備考")

    de = sub.add_parser("delete", help="記録を削除する")
    de.add_argument("record_id", type=int)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    key = f"employee-{args.action}" if args.command == "employee" else args.command
    try:
        conn = connect(args.db)
    except Exception as exc:  # DB を開けない(権限・パス不正など)
        print(f"エラー: データベースを開けません: {exc}", file=sys.stderr)
        return 1
    try:
        HANDLERS[key](AttendanceService(conn), args)
        return 0
    except AttendanceError as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        return 1
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
