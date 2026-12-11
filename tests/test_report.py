import unittest
from datetime import datetime

from kintai.db import connect
from kintai.report import (
    build_monthly_summary,
    format_hm,
    night_minutes,
    render_csv,
    render_text,
    required_break_minutes,
    summarize_record,
)
from kintai.service import AttendanceService


def dt(day, hour, minute=0):
    return datetime(2026, 12, day, hour, minute)


class ReportTest(unittest.TestCase):
    def setUp(self):
        self.conn = connect(":memory:")
        self.svc = AttendanceService(self.conn)
        self.emp = self.svc.add_employee("E001", "田中 太郎")

    def tearDown(self):
        self.conn.close()

    def day(self, start, end, breaks=()):
        rec = self.svc.add_record("E001", start, end, list(breaks))
        return summarize_record(rec)

    def test_regular_day(self):
        r = self.day(dt(7, 9), dt(7, 18), [(dt(7, 12), dt(7, 13))])
        self.assertEqual((r.work_minutes, r.break_minutes, r.overtime_minutes), (480, 60, 0))
        self.assertEqual(r.warnings, [])

    def test_overtime(self):
        r = self.day(dt(8, 9), dt(8, 20), [(dt(8, 12), dt(8, 13))])
        self.assertEqual(r.work_minutes, 600)
        self.assertEqual(r.overtime_minutes, 120)

    def test_night_work_excludes_night_breaks(self):
        r = self.day(dt(9, 17), dt(9, 23, 30), [(dt(9, 22, 30), dt(9, 23))])
        self.assertEqual(r.night_minutes, 90 - 30)

    def test_overnight_shift(self):
        r = self.day(dt(10, 22), dt(11, 6), [(dt(11, 1), dt(11, 2))])
        self.assertEqual(r.work_minutes, 420)
        self.assertEqual(r.night_minutes, 420 - 60)  # 22:00-05:00 の7時間から休憩1時間
        self.assertEqual(r.warnings, [])

    def test_insufficient_break_warning(self):
        r = self.day(dt(14, 9), dt(14, 18))
        self.assertEqual(r.work_minutes, 540)
        self.assertEqual(len(r.warnings), 1)
        self.assertIn("休憩が不足", r.warnings[0])

    def test_short_day_needs_no_break(self):
        r = self.day(dt(15, 9), dt(15, 14))
        self.assertEqual(r.warnings, [])

    def test_missing_clock_out_warning(self):
        rec = self.svc.clock_in("E001", dt(16, 9))
        r = summarize_record(rec)
        self.assertEqual(r.work_minutes, 0)
        self.assertIn("退勤", r.warnings[0])

    def test_monthly_totals(self):
        self.svc.add_record("E001", dt(7, 9), dt(7, 18), [(dt(7, 12), dt(7, 13))])
        self.svc.add_record("E001", dt(8, 9), dt(8, 20), [(dt(8, 12), dt(8, 13))])
        summary = build_monthly_summary(self.emp, 2026, 12, self.svc.get_records("E001", 2026, 12))
        self.assertEqual(summary.work_days, 2)
        self.assertEqual(summary.total_work, 480 + 600)
        self.assertEqual(summary.total_overtime, 120)
        self.assertEqual(summary.total_break, 120)
        self.assertEqual(summary.warning_count, 0)

    def test_render_text_and_csv(self):
        self.svc.add_record("E001", dt(7, 9), dt(7, 18))  # 休憩なし→警告
        summary = build_monthly_summary(self.emp, 2026, 12, self.svc.get_records("E001", 2026, 12))
        text = render_text(summary)
        self.assertIn("2026年12月", text)
        self.assertIn("田中 太郎", text)
        self.assertIn("警告 1件", text)
        csv_text = render_csv(summary)
        self.assertTrue(csv_text.startswith("記録ID,日付,曜日"))
        self.assertIn("2026-12-07,月,09:00,18:00", csv_text)
        self.assertIn("合計", csv_text)

    def test_render_empty_month(self):
        summary = build_monthly_summary(self.emp, 2026, 12, [])
        self.assertIn("記録はありません", render_text(summary))

    def test_helpers(self):
        self.assertEqual(night_minutes(dt(1, 4), dt(1, 6)), 60)
        self.assertEqual(night_minutes(dt(1, 21), dt(1, 22)), 0)
        self.assertEqual(required_break_minutes(360), 0)
        self.assertEqual(required_break_minutes(361), 45)
        self.assertEqual(required_break_minutes(481), 60)
        self.assertEqual(format_hm(605), "10:05")


if __name__ == "__main__":
    unittest.main()
