import unittest
from datetime import datetime

from kintai.db import connect
from kintai.service import AttendanceError, AttendanceService


def dt(day, hour, minute=0, month=12, year=2026):
    return datetime(year, month, day, hour, minute)


class ServiceTest(unittest.TestCase):
    def setUp(self):
        self.conn = connect(":memory:")
        self.svc = AttendanceService(self.conn)
        self.svc.add_employee("E001", "田中 太郎")

    def tearDown(self):
        self.conn.close()

    def test_basic_flow(self):
        self.svc.clock_in("E001", dt(7, 9))
        self.assertEqual(self.svc.status("E001")[0], "working")
        self.svc.start_break("E001", dt(7, 12))
        self.assertEqual(self.svc.status("E001")[0], "on_break")
        self.svc.end_break("E001", dt(7, 13))
        rec = self.svc.clock_out("E001", dt(7, 18))
        self.assertEqual(rec.clock_in, dt(7, 9))
        self.assertEqual(rec.clock_out, dt(7, 18))
        self.assertEqual(len(rec.breaks), 1)
        self.assertEqual(self.svc.status("E001")[0], "off")

    def test_seconds_are_truncated(self):
        rec = self.svc.clock_in("E001", datetime(2026, 12, 7, 9, 0, 45))
        self.assertEqual(rec.clock_in, dt(7, 9))

    def test_duplicate_employee(self):
        with self.assertRaises(AttendanceError):
            self.svc.add_employee("E001", "別人")

    def test_blank_employee_fields(self):
        with self.assertRaises(AttendanceError):
            self.svc.add_employee(" ", "x")

    def test_unknown_employee(self):
        with self.assertRaises(AttendanceError):
            self.svc.clock_in("NOPE", dt(7, 9))

    def test_double_clock_in(self):
        self.svc.clock_in("E001", dt(7, 9))
        with self.assertRaises(AttendanceError):
            self.svc.clock_in("E001", dt(7, 10))

    def test_clock_out_without_clock_in(self):
        with self.assertRaises(AttendanceError):
            self.svc.clock_out("E001", dt(7, 18))

    def test_clock_out_before_clock_in(self):
        self.svc.clock_in("E001", dt(7, 9))
        with self.assertRaises(AttendanceError):
            self.svc.clock_out("E001", dt(7, 8))

    def test_break_requires_working(self):
        with self.assertRaises(AttendanceError):
            self.svc.start_break("E001", dt(7, 12))

    def test_end_break_requires_break(self):
        self.svc.clock_in("E001", dt(7, 9))
        with self.assertRaises(AttendanceError):
            self.svc.end_break("E001", dt(7, 13))

    def test_double_break_start(self):
        self.svc.clock_in("E001", dt(7, 9))
        self.svc.start_break("E001", dt(7, 12))
        with self.assertRaises(AttendanceError):
            self.svc.start_break("E001", dt(7, 12, 30))

    def test_clock_out_closes_open_break(self):
        self.svc.clock_in("E001", dt(7, 9))
        self.svc.start_break("E001", dt(7, 17))
        rec = self.svc.clock_out("E001", dt(7, 18))
        self.assertEqual(rec.breaks[0].end, dt(7, 18))

    def test_clock_in_inside_existing_record(self):
        self.svc.add_record("E001", dt(7, 9), dt(7, 18))
        with self.assertRaises(AttendanceError):
            self.svc.clock_in("E001", dt(7, 12))

    def test_add_record_with_breaks(self):
        rec = self.svc.add_record(
            "E001", dt(7, 9), dt(7, 18), [(dt(7, 12), dt(7, 13))], note="打刻漏れ"
        )
        self.assertEqual(rec.note, "打刻漏れ")
        self.assertEqual(len(rec.breaks), 1)

    def test_add_record_overlap(self):
        self.svc.add_record("E001", dt(7, 9), dt(7, 18))
        with self.assertRaises(AttendanceError):
            self.svc.add_record("E001", dt(7, 17), dt(7, 20))

    def test_add_record_adjacent_is_ok(self):
        self.svc.add_record("E001", dt(7, 9), dt(7, 12))
        self.svc.add_record("E001", dt(7, 12), dt(7, 18))

    def test_add_record_break_outside_work(self):
        with self.assertRaises(AttendanceError):
            self.svc.add_record("E001", dt(7, 9), dt(7, 18), [(dt(7, 8), dt(7, 10))])

    def test_add_record_invalid_order(self):
        with self.assertRaises(AttendanceError):
            self.svc.add_record("E001", dt(7, 18), dt(7, 9))

    def test_edit_record(self):
        rec = self.svc.add_record("E001", dt(7, 9), dt(7, 18))
        edited = self.svc.edit_record(rec.id, clock_out=dt(7, 19), note="残業")
        self.assertEqual(edited.clock_out, dt(7, 19))
        self.assertEqual(edited.note, "残業")
        self.assertEqual(edited.clock_in, dt(7, 9))

    def test_edit_cannot_exclude_existing_break(self):
        rec = self.svc.add_record("E001", dt(7, 9), dt(7, 18), [(dt(7, 12), dt(7, 13))])
        with self.assertRaises(AttendanceError):
            self.svc.edit_record(rec.id, clock_out=dt(7, 11))

    def test_edit_overlap_with_other_record(self):
        self.svc.add_record("E001", dt(7, 9), dt(7, 12))
        rec = self.svc.add_record("E001", dt(7, 13), dt(7, 18))
        with self.assertRaises(AttendanceError):
            self.svc.edit_record(rec.id, clock_in=dt(7, 11))

    def test_delete_record_cascades_breaks(self):
        rec = self.svc.add_record("E001", dt(7, 9), dt(7, 18), [(dt(7, 12), dt(7, 13))])
        self.svc.delete_record(rec.id)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM breaks").fetchone()[0], 0)
        with self.assertRaises(AttendanceError):
            self.svc.get_record(rec.id)

    def test_get_records_month_boundaries(self):
        self.svc.add_record("E001", dt(30, 9, month=11), dt(30, 18, month=11))
        self.svc.add_record("E001", dt(1, 9), dt(1, 18))
        self.svc.add_record("E001", dt(31, 22), dt(1, 6, month=1, year=2027))
        self.svc.add_record("E001", dt(1, 9, month=1, year=2027), dt(1, 18, month=1, year=2027))
        dec = self.svc.get_records("E001", 2026, 12)
        self.assertEqual([r.clock_in.day for r in dec], [1, 31])  # 夜勤は出勤日の月
        jan = self.svc.get_records("E001", 2027, 1)
        self.assertEqual(len(jan), 1)


if __name__ == "__main__":
    unittest.main()
