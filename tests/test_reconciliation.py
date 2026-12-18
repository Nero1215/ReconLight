import concurrent.futures
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from reconlight.core import InputError, connect, read_csv, reconcile, report
from reconlight.__main__ import render


class ReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.a, self.b, self.db = (self.root / name for name in ("a.csv", "b.csv", "test.db"))
        self.write(self.a, "A,2026-10-01,0.10,CAD\nB,2026-10-02,0.20,CAD\n")
        self.write(self.b, "A,2026-10-01,0.10,CAD\nB,2026-10-02,0.20,CAD\n")

    def write(self, path, body):
        path.write_text("reference,date,amount,currency\n" + body, encoding="utf-8")

    def test_decimal_totals_are_exact_and_restart_reuses_run(self):
        first, created = reconcile(self.db, self.a, self.b)
        self.assertTrue(created)
        self.assertEqual(first["totals"], {"source": 30, "settlement": 30})
        second, created = reconcile(self.db, self.a, self.b)
        self.assertFalse(created)
        self.assertEqual(first, second)

    def test_all_six_classifications_and_control_totals(self):
        root = Path(__file__).resolve().parents[1]
        result, _ = reconcile(self.db, root / "samples/source.csv", root / "samples/settlement.csv")
        self.assertEqual(result["counts"], dict(matched=2, amount_mismatch=1, missing_settlement=1,
                                               date_mismatch=1, duplicate=1, unexpected_settlement=1))
        self.assertEqual(result["totals"], {"source": 22909, "settlement": 20759})
        self.assertEqual(result["difference_cents"], -2150)

    def test_duplicate_does_not_get_silently_aggregated(self):
        self.write(self.a, "A,2026-10-01,10,CAD\nA,2026-10-01,10,CAD\n")
        self.write(self.b, "A,2026-10-01,20,CAD\n")
        result, _ = reconcile(self.db, self.a, self.b)
        self.assertEqual(result["difference_cents"], 0)
        self.assertEqual(result["counts"], {"duplicate": 1})
        self.assertEqual(len(result["results"][0]["source"]), 2)

    def test_invalid_values_do_not_commit_any_run(self):
        reconcile(self.db, self.a, self.b)
        for bad in ("1.001", "NaN", "-1", "1e2", "01.20", "10000000", "+1", "inf"):
            with self.subTest(amount=bad):
                self.write(self.b, f"C,2026-10-01,{bad},CAD\n")
                with self.assertRaises(InputError):
                    reconcile(self.db, self.a, self.b)
        db = connect(self.db)
        self.addCleanup(db.close)
        self.assertEqual(db.execute("SELECT count(*) FROM runs").fetchone()[0], 1)
        self.assertEqual(db.execute("SELECT count(*) FROM entries").fetchone()[0], 4)

    def test_invalid_date_currency_reference_and_columns(self):
        for body in ("A,2026-02-30,1,CAD\n", "A,2026-1-01,1,CAD\n", "A,2026-10-01,1,USD\n",
                     "<script>,2026-10-01,1,CAD\n", "A,2026-10-01,1\n", "A,2026-10-01,1,CAD,extra\n"):
            with self.subTest(body=body):
                self.write(self.b, body)
                with self.assertRaises(InputError):
                    read_csv(self.b)

    def test_bad_header_and_encoding(self):
        for raw in (b"reference,reference,date,amount,currency\n", b"\xff", b"date,amount,currency,reference\n"):
            self.b.write_bytes(raw)
            with self.assertRaises(InputError):
                read_csv(self.b)

    def test_size_and_row_limits(self):
        self.b.write_bytes(b"x" * 2_000_001)
        with self.assertRaises(InputError):
            read_csv(self.b)
        self.write(self.b, "A,2026-10-01,1,CAD\n" * 10001)
        with self.assertRaises(InputError):
            read_csv(self.b)

    def test_empty_csv_is_valid(self):
        self.write(self.a, "")
        self.write(self.b, "")
        result, _ = reconcile(self.db, self.a, self.b)
        self.assertEqual(result["results"], [])
        self.assertEqual(result["difference_cents"], 0)

    def test_concurrent_exact_retries_create_one_run(self):
        # Initialize schema first: concurrent fresh migrations are outside this test.
        connect(self.db).close()
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: reconcile(self.db, self.a, self.b), range(8)))
        self.assertEqual(sum(created for _, created in results), 1)
        self.assertEqual({r["run"]["id"] for r, _ in results}, {1})

    def test_changed_bytes_create_new_run_and_order_matters(self):
        reconcile(self.db, self.a, self.b)
        self.b.write_text(self.b.read_text() + "\n", encoding="utf-8")
        changed, created = reconcile(self.db, self.a, self.b)
        self.assertTrue(created)
        swapped, created = reconcile(self.db, self.b, self.a)
        self.assertTrue(created)
        self.assertNotEqual(changed["run"]["id"], swapped["run"]["id"])

    def test_unsupported_schema_and_missing_run(self):
        db = connect(self.db)
        with self.assertRaises(InputError):
            report(db, 999)
        db.execute("PRAGMA user_version=2")
        db.close()
        with self.assertRaises(InputError):
            connect(self.db)

    def test_report_escapes_values(self):
        result, _ = reconcile(self.db, self.a, self.b)
        result["results"][0]["reference"] = '<img src=x onerror="alert(1)">'
        text = render(result)
        self.assertNotIn("<img", text)
        self.assertIn("&lt;img", text)

    def test_cli_exports_and_rejects_input_overwrite(self):
        args = [sys.executable, "-m", "reconlight", str(self.a), str(self.b), "--database", str(self.db)]
        output = self.root / "out.html"
        done = subprocess.run(args + ["--output", str(output)], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(json.loads(done.stdout)["created"])
        self.assertIn("ReconLight", output.read_text(encoding="utf-8"))
        before = self.a.read_bytes()
        bad = subprocess.run(args + ["--output", str(self.a)], capture_output=True)
        self.assertEqual(bad.returncode, 2)
        self.assertEqual(self.a.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
