import contextlib
import io
import os
import tempfile
import unittest

from kintai.cli import main


class CliTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.db = os.path.join(tmp.name, "sub", "test.db")  # 親ディレクトリも自動作成される

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["--db", self.db, *args])
        return code, out.getvalue(), err.getvalue()

    def test_full_flow(self):
        self.assertEqual(self.run_cli("employee", "add", "E001", "田中 太郎")[0], 0)
        code, out, _ = self.run_cli("employee", "list")
        self.assertIn("田中 太郎", out)
        self.assertEqual(self.run_cli("in", "E001", "--at", "2026-12-07 09:00")[0], 0)
        self.assertEqual(self.run_cli("break-start", "E001", "--at", "2026-12-07 12:00")[0], 0)
        self.assertEqual(self.run_cli("break-end", "E001", "--at", "2026-12-07 13:00")[0], 0)
        code, out, _ = self.run_cli("out", "E001", "--at", "2026-12-07 18:00")
        self.assertEqual(code, 0)
        code, out, _ = self.run_cli("report", "E001", "--month", "2026-12")
        self.assertEqual(code, 0)
        self.assertIn("12/07(月)", out)
        self.assertIn("出勤日数: 1日", out)

    def test_error_returns_1(self):
        self.run_cli("employee", "add", "E001", "田中")
        code, _, err = self.run_cli("out", "E001", "--at", "2026-12-07 18:00")
        self.assertEqual(code, 1)
        self.assertIn("エラー", err)

    def test_invalid_datetime(self):
        self.run_cli("employee", "add", "E001", "田中")
        code, _, err = self.run_cli("in", "E001", "--at", "あした")
        self.assertEqual(code, 1)
        self.assertIn("形式", err)

    def test_add_edit_delete_and_csv(self):
        self.run_cli("employee", "add", "E001", "田中")
        code, out, _ = self.run_cli(
            "add", "E001", "--in", "2026-12-08 09:00", "--out", "18:00",
            "--break", "12:00-13:00", "--note", "テスト",
        )
        self.assertEqual(code, 0, out)
        code, out, _ = self.run_cli("edit", "1", "--out", "19:00")
        self.assertEqual(code, 0)
        self.assertIn("19:00", out)
        csv_path = os.path.join(self.dir, "out.csv")
        self.run_cli("report", "E001", "--month", "2026-12", "--csv", csv_path)
        with open(csv_path, "rb") as f:
            self.assertTrue(f.read().startswith(b"\xef\xbb\xbf"))  # Excel 用 BOM
        self.assertEqual(self.run_cli("delete", "1")[0], 0)
        self.assertEqual(self.run_cli("delete", "1")[0], 1)

    def test_overnight_add(self):
        self.run_cli("employee", "add", "E001", "田中")
        code, out, _ = self.run_cli("add", "E001", "--in", "2026-12-10 22:00", "--out", "06:00")
        self.assertEqual(code, 0)
        self.assertIn("2026-12-11 06:00", out)

    def test_status(self):
        self.run_cli("employee", "add", "E001", "田中")
        self.assertIn("勤務外", self.run_cli("status", "E001")[1])


if __name__ == "__main__":
    unittest.main()
