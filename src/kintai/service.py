"""勤怠の打刻・修正などのビジネスロジック。"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from typing import List, Optional, Sequence, Tuple

from .models import Break, Employee, Record


class AttendanceError(Exception):
    """ユーザーに見せられる業務エラー。"""


def _floor(dt: Optional[datetime]) -> datetime:
    """分単位に丸める(秒以下は切り捨て)。None は現在時刻。"""
    return (dt or datetime.now()).replace(second=0, microsecond=0)


def _iso(dt: datetime) -> str:
    return _floor(dt).isoformat(timespec="minutes")


def _parse(value: Optional[str]) -> Optional[datetime]:
    return datetime.fromisoformat(value) if value else None


class AttendanceService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    # ------------------------------------------------------------------ 社員
    def add_employee(self, emp_id: str, name: str) -> Employee:
        emp_id, name = emp_id.strip(), name.strip()
        if not emp_id or not name:
            raise AttendanceError("社員IDと氏名は必須です。")
        try:
            with self.conn:
                self.conn.execute(
                    "INSERT INTO employees(id, name, created_at) VALUES (?, ?, ?)",
                    (emp_id, name, _iso(datetime.now())),
                )
        except sqlite3.IntegrityError:
            raise AttendanceError(f"社員ID '{emp_id}' は既に登録されています。") from None
        return Employee(emp_id, name)

    def get_employee(self, emp_id: str) -> Employee:
        row = self.conn.execute(
            "SELECT id, name FROM employees WHERE id = ?", (emp_id,)
        ).fetchone()
        if row is None:
            raise AttendanceError(f"社員ID '{emp_id}' は登録されていません。")
        return Employee(row["id"], row["name"])

    def list_employees(self) -> List[Employee]:
        rows = self.conn.execute("SELECT id, name FROM employees ORDER BY id").fetchall()
        return [Employee(r["id"], r["name"]) for r in rows]

    # ------------------------------------------------------------- 内部ヘルパ
    def _build_record(self, row: sqlite3.Row) -> Record:
        breaks = [
            Break(b["id"], datetime.fromisoformat(b["break_start"]), _parse(b["break_end"]))
            for b in self.conn.execute(
                "SELECT id, break_start, break_end FROM breaks "
                "WHERE record_id = ? ORDER BY break_start",
                (row["id"],),
            )
        ]
        return Record(
            id=row["id"],
            employee_id=row["employee_id"],
            clock_in=datetime.fromisoformat(row["clock_in"]),
            clock_out=_parse(row["clock_out"]),
            note=row["note"],
            breaks=breaks,
        )

    def get_record(self, record_id: int) -> Record:
        row = self.conn.execute("SELECT * FROM records WHERE id = ?", (record_id,)).fetchone()
        if row is None:
            raise AttendanceError(f"記録ID {record_id} は存在しません。")
        return self._build_record(row)

    def _open_record(self, emp_id: str) -> Optional[Record]:
        row = self.conn.execute(
            "SELECT * FROM records WHERE employee_id = ? AND clock_out IS NULL "
            "ORDER BY clock_in DESC LIMIT 1",
            (emp_id,),
        ).fetchone()
        return self._build_record(row) if row else None

    def _assert_free(
        self, emp_id: str, start: datetime, end: datetime, exclude_id: Optional[int] = None
    ) -> None:
        """[start, end) が同じ社員の他の勤務と重ならないことを確認する。"""
        rows = self.conn.execute(
            "SELECT id, clock_in, clock_out FROM records WHERE employee_id = ?", (emp_id,)
        ).fetchall()
        for r in rows:
            if exclude_id is not None and r["id"] == exclude_id:
                continue
            r_in = datetime.fromisoformat(r["clock_in"])
            r_out = _parse(r["clock_out"])
            if r_in < end and (r_out is None or r_out > start):
                raise AttendanceError(
                    f"既存の勤務(記録ID {r['id']}: {r['clock_in']} 〜 "
                    f"{r['clock_out'] or '勤務中'})と時間が重なっています。"
                )

    @staticmethod
    def _validate_breaks(
        clock_in: datetime, clock_out: datetime, breaks: Sequence[Tuple[datetime, datetime]]
    ) -> None:
        ordered = sorted(breaks)
        prev_end: Optional[datetime] = None
        for start, end in ordered:
            if end <= start:
                raise AttendanceError("休憩の終了は開始より後にしてください。")
            if start < clock_in or end > clock_out:
                raise AttendanceError("休憩は勤務時間内に収めてください。")
            if prev_end is not None and start < prev_end:
                raise AttendanceError("休憩時間が互いに重なっています。")
            prev_end = end

    # ------------------------------------------------------------------ 打刻
    def clock_in(self, emp_id: str, now: Optional[datetime] = None) -> Record:
        self.get_employee(emp_id)
        now = _floor(now)
        if self._open_record(emp_id):
            raise AttendanceError("既に出勤中です。先に退勤してください。")
        self._assert_free(emp_id, now, now + timedelta(minutes=1))
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO records(employee_id, clock_in) VALUES (?, ?)", (emp_id, _iso(now))
            )
        return self.get_record(cur.lastrowid)

    def clock_out(self, emp_id: str, now: Optional[datetime] = None) -> Record:
        self.get_employee(emp_id)
        now = _floor(now)
        rec = self._open_record(emp_id)
        if rec is None:
            raise AttendanceError("出勤していません。先に出勤してください。")
        if now <= rec.clock_in:
            raise AttendanceError("退勤時刻は出勤時刻より後にしてください。")
        with self.conn:
            # 休憩中のまま退勤した場合は、休憩を退勤時刻で閉じる
            self.conn.execute(
                "UPDATE breaks SET break_end = ? WHERE record_id = ? AND break_end IS NULL",
                (_iso(now), rec.id),
            )
            self.conn.execute("UPDATE records SET clock_out = ? WHERE id = ?", (_iso(now), rec.id))
        return self.get_record(rec.id)

    def start_break(self, emp_id: str, now: Optional[datetime] = None) -> Record:
        self.get_employee(emp_id)
        now = _floor(now)
        rec = self._open_record(emp_id)
        if rec is None:
            raise AttendanceError("出勤していません。")
        if any(b.end is None for b in rec.breaks):
            raise AttendanceError("既に休憩中です。")
        if now < rec.clock_in:
            raise AttendanceError("休憩開始は出勤時刻以降にしてください。")
        if rec.breaks and now < max(b.end for b in rec.breaks if b.end):
            raise AttendanceError("前回の休憩終了より前の時刻は指定できません。")
        with self.conn:
            self.conn.execute(
                "INSERT INTO breaks(record_id, break_start) VALUES (?, ?)", (rec.id, _iso(now))
            )
        return self.get_record(rec.id)

    def end_break(self, emp_id: str, now: Optional[datetime] = None) -> Record:
        self.get_employee(emp_id)
        now = _floor(now)
        rec = self._open_record(emp_id)
        if rec is None:
            raise AttendanceError("出勤していません。")
        open_break = next((b for b in rec.breaks if b.end is None), None)
        if open_break is None:
            raise AttendanceError("休憩中ではありません。")
        if now <= open_break.start:
            raise AttendanceError("休憩終了は休憩開始より後にしてください。")
        with self.conn:
            self.conn.execute(
                "UPDATE breaks SET break_end = ? WHERE id = ?", (_iso(now), open_break.id)
            )
        return self.get_record(rec.id)

    def status(self, emp_id: str) -> Tuple[str, Optional[Record]]:
        """('off' | 'working' | 'on_break', 勤務中の記録 or None) を返す。"""
        self.get_employee(emp_id)
        rec = self._open_record(emp_id)
        if rec is None:
            return "off", None
        if any(b.end is None for b in rec.breaks):
            return "on_break", rec
        return "working", rec

    # ------------------------------------------------------------- 手動・修正
    def add_record(
        self,
        emp_id: str,
        clock_in: datetime,
        clock_out: datetime,
        breaks: Sequence[Tuple[datetime, datetime]] = (),
        note: str = "",
    ) -> Record:
        """打刻漏れなどの手動登録。"""
        self.get_employee(emp_id)
        clock_in, clock_out = _floor(clock_in), _floor(clock_out)
        if clock_out <= clock_in:
            raise AttendanceError("退勤は出勤より後にしてください。")
        breaks = [(_floor(s), _floor(e)) for s, e in breaks]
        self._validate_breaks(clock_in, clock_out, breaks)
        self._assert_free(emp_id, clock_in, clock_out)
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO records(employee_id, clock_in, clock_out, note) VALUES (?, ?, ?, ?)",
                (emp_id, _iso(clock_in), _iso(clock_out), note),
            )
            self.conn.executemany(
                "INSERT INTO breaks(record_id, break_start, break_end) VALUES (?, ?, ?)",
                [(cur.lastrowid, _iso(s), _iso(e)) for s, e in breaks],
            )
        return self.get_record(cur.lastrowid)

    def edit_record(
        self,
        record_id: int,
        clock_in: Optional[datetime] = None,
        clock_out: Optional[datetime] = None,
        note: Optional[str] = None,
    ) -> Record:
        """出退勤時刻・備考の修正。"""
        rec = self.get_record(record_id)
        new_in = _floor(clock_in) if clock_in else rec.clock_in
        new_out = _floor(clock_out) if clock_out else rec.clock_out
        if new_out is not None:
            if new_out <= new_in:
                raise AttendanceError("退勤は出勤より後にしてください。")
            closed = [(b.start, b.end) for b in rec.breaks if b.end is not None]
            self._validate_breaks(new_in, new_out, closed)
        self._assert_free(
            rec.employee_id, new_in, new_out or new_in + timedelta(minutes=1), exclude_id=rec.id
        )
        with self.conn:
            self.conn.execute(
                "UPDATE records SET clock_in = ?, clock_out = ?, note = ? WHERE id = ?",
                (
                    _iso(new_in),
                    _iso(new_out) if new_out else None,
                    rec.note if note is None else note,
                    rec.id,
                ),
            )
        return self.get_record(rec.id)

    def delete_record(self, record_id: int) -> None:
        self.get_record(record_id)
        with self.conn:
            self.conn.execute("DELETE FROM records WHERE id = ?", (record_id,))

    # ------------------------------------------------------------------ 参照
    def get_records(self, emp_id: str, year: int, month: int) -> List[Record]:
        """出勤日が指定月の記録を、出勤時刻順に返す。"""
        self.get_employee(emp_id)
        first = datetime(year, month, 1)
        nxt = datetime(year + (month == 12), month % 12 + 1, 1)
        rows = self.conn.execute(
            "SELECT * FROM records WHERE employee_id = ? AND clock_in >= ? AND clock_in < ? "
            "ORDER BY clock_in",
            (emp_id, _iso(first), _iso(nxt)),
        ).fetchall()
        return [self._build_record(r) for r in rows]
