"""Группа 3. Транзакции, валидация, идемпотентный импорт, дефицит, защита записи по HTTP."""
import copy
import http.client
import json
import shutil
import tempfile
import threading
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

from app import db, operations, reports
from app.integrations import importer
from app.server import serve
from app.validation import ValidationError
from tests.helpers import count, demo_db

OZON_FILE = db.DATA_DIR / "mock_api" / "ozon_operations.json"


def snapshot(conn):
    return [count(conn, t) for t in ("sales", "receipts", "expenses", "fifo_allocations")] + \
        [conn.execute("SELECT COALESCE(SUM(qty * unit_cost_kop), 0) FROM fifo_allocations").fetchone()[0]]


class TransactionsAndImportTest(unittest.TestCase):
    def setUp(self):
        self.conn = demo_db()
        self.ozon = db.read_json(OZON_FILE)

    def test_repeated_import_creates_no_duplicates(self):
        before = snapshot(self.conn)
        stats = importer.run_import(self.conn, "ozon", self.ozon)
        self.assertEqual((stats["received"], stats["inserted"], stats["unchanged"]), (2, 0, 2))
        self.assertEqual(snapshot(self.conn), before)

    def test_changed_price_updates_sale_keeps_id_manual_expense_and_stock(self):
        sale_id = self.conn.execute("SELECT id FROM sales WHERE external_id = '90000001'").fetchone()[0]
        self.conn.execute("INSERT INTO expenses(expense_date, marketplace, product_id, sale_id, expense_type, "
                          "amount_kop, source) VALUES ('2026-12-05', 'ozon', 1, ?, 'other', 5000, 'manual')", (sale_id,))
        stock_before = reports.dashboard(self.conn, {})["stock"]["value_kop"]
        changed = copy.deepcopy(self.ozon)
        op = changed["result"]["operations"][0]
        op["items"][0]["price"] = Decimal("1600")
        op["accruals_for_sale"] = Decimal("3200")
        stats = importer.run_import(self.conn, "ozon", changed)
        self.assertEqual((stats["updated"], stats["unchanged"]), (1, 1))
        line = next(s for s in reports.dashboard(self.conn, {})["sales"] if s["sale_id"] == sale_id)
        self.assertEqual(line["revenue_kop"], 320000)
        self.assertEqual(line["cogs_kop"], 180000)                  # количество то же — списание то же
        self.assertEqual(line["other_kop"], 5000)                   # ручной расход сохранён
        self.assertEqual(line["commission_kop"], 30000)             # комиссия — из своего поля источника
        self.assertEqual(reports.dashboard(self.conn, {})["stock"]["value_kop"], stock_before)

    def test_oversell_and_invalid_input_leave_no_changes(self):
        before = snapshot(self.conn)
        sale = dict(date="2026-12-06", marketplace="ozon", product_id=1, qty=5, unit_price="1500",
                    commission="0", logistics="0", advertising="0")
        with self.assertRaisesRegex(ValidationError, "Недостаточно товара"):
            operations.add_sale(self.conn, sale)
        # продажа задним числом «съела» бы товар более поздней продажи Ozon 07.12
        with self.assertRaisesRegex(ValidationError, "более поздней"):
            operations.add_sale(self.conn, dict(sale, date="2026-12-05", product_id=2, qty=4))
        for bad in (dict(sale, qty="1.5"), dict(sale, qty=1, unit_price="10.999"),
                    dict(sale, qty=1, date="2026-02-30"), dict(sale, qty=1, commission="")):
            with self.assertRaises(ValidationError):
                operations.add_sale(self.conn, bad)
        self.assertEqual(snapshot(self.conn), before)

    def test_imported_shortage_makes_profit_incomplete(self):
        wb = [{"srid": "wb-srid-big", "doc_type_name": "Продажа", "sale_dt": "2026-12-08T10:00:00",
               "nm_id": 250000202, "quantity": 10, "retail_price_withdisc_rub": Decimal("1200"),
               "ppvz_sales_commission": Decimal("0"), "delivery_rub": Decimal("0")}]
        stats = importer.run_import(self.conn, "wb", wb)
        self.assertEqual(stats["inserted"], 1)
        d = reports.dashboard(self.conn, {})
        self.assertFalse(d["totals"]["cost_complete"])
        self.assertIsNone(d["totals"]["profit_kop"])
        self.assertIsNone(d["totals"]["margin_pct"])
        self.assertIsNotNone(d["totals"]["profit_upper_bound_kop"])
        self.assertTrue(any("не хватило 7 шт." in w for w in d["warnings"]))   # было 3 шт. Б

    def test_business_error_skips_record_technical_error_rolls_back_run(self):
        good = copy.deepcopy(self.ozon["result"]["operations"][1])
        good["operation_id"] = 90000099
        unknown = copy.deepcopy(good)
        unknown["operation_id"] = 90000098
        unknown["items"][0]["sku"] = 999
        duplicate = copy.deepcopy(good)
        raw = {"result": {"operations": [unknown, good, duplicate]}}
        before = count(self.conn, "sales")

        with mock.patch.object(importer, "_upsert", side_effect=RuntimeError("диск недоступен")):
            with self.assertRaises(RuntimeError):
                importer.run_import(self.conn, "ozon", raw)
        self.assertEqual(count(self.conn, "sales"), before)          # техническая ошибка — откат всего
        failed = self.conn.execute("SELECT status FROM import_runs ORDER BY id DESC").fetchone()[0]
        self.assertEqual(failed, "failed")                            # журнал сохранён после отката

        stats = importer.run_import(self.conn, "ozon", raw)
        self.assertEqual((stats["inserted"], stats["rejected"], stats["status"]), (1, 2, "partial"))
        self.assertEqual(count(self.conn, "sales"), before + 1)
        self.assertTrue(any("не сопоставлен" in e for e in stats["errors"]))
        self.assertTrue(any("дубль" in e for e in stats["errors"]))



class AuditRegressionTest(unittest.TestCase):
    """Регрессионные случаи: сбои при сбросе, импорте, вводе и запуске."""

    def setUp(self):
        self.conn = demo_db()
        self.tmp = Path(tempfile.mkdtemp(prefix="expim-test-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def broken_data_dir(self):
        data = self.tmp / "data"
        shutil.copytree(db.DATA_DIR / "demo", data / "demo")
        (data / "demo" / "catalog.json").write_text("{ broken", encoding="utf-8")
        return data

    def test_failed_reset_keeps_previous_database(self):
        operations.add_receipt(self.conn, dict(date="2026-12-08", product_id=1, qty=1, unit_cost="10"))
        before = snapshot(self.conn)
        with self.assertRaises(ValidationError):
            db.reset_demo(self.conn, self.broken_data_dir())
        self.assertEqual(snapshot(self.conn), before)

    def test_interrupted_first_init_is_not_treated_as_ready(self):
        path = self.tmp / "first.db"
        with self.assertRaises(ValidationError):
            db.open_database(path, self.broken_data_dir())
        conn = db.open_database(path)                 # следующий запуск загружает демо заново
        self.assertEqual(reports.dashboard(conn, {})["totals"]["profit_kop"], 161000)
        conn.close()

    def test_cli_reset_with_broken_demo_keeps_operations(self):
        path = self.tmp / "cli.db"
        db.prepare_database(path)
        conn = db.connect(path)
        operations.add_receipt(conn, dict(date="2026-12-08", product_id=1, qty=1, unit_cost="10"))
        before = snapshot(conn)
        conn.close()
        with self.assertRaises(ValidationError):
            db.prepare_database(path, reset=True, data_dir=self.broken_data_dir())   # как run.py --reset
        conn = db.connect(path)
        self.assertEqual(snapshot(conn), before)
        conn.close()

    def test_database_of_previous_version_is_kept(self):
        path = self.tmp / "old.db"
        conn = db.open_database(path)
        operations.add_receipt(conn, dict(date="2026-12-08", product_id=1, qty=1, unit_cost="10"))
        conn.execute("PRAGMA user_version = 0")          # у прошлой версии признака не было
        conn.close()
        conn = db.open_database(path)
        self.assertEqual(reports.dashboard(conn, {})["stock"]["value_kop"], 281000)   # ручное поступление на месте
        self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], db.SCHEMA_READY)
        conn.close()

    def test_reset_restores_task_data_not_edited_api_files(self):
        changed = db.read_json(OZON_FILE)
        changed["result"]["operations"][0]["items"][0]["price"] = Decimal("1600")
        changed["result"]["operations"][0]["accruals_for_sale"] = Decimal("3200")
        importer.run_import(self.conn, "ozon", changed)
        self.assertEqual(reports.dashboard(self.conn, {})["totals"]["profit_kop"], 181000)
        db.reset_demo(self.conn)
        self.assertEqual(reports.dashboard(self.conn, {})["totals"]["profit_kop"], 161000)

    def test_malformed_record_does_not_cancel_good_record(self):
        raw = db.read_json(OZON_FILE)
        ops = raw["result"]["operations"]
        ops[0]["items"][0]["price"] = Decimal("1600")
        ops[0]["accruals_for_sale"] = Decimal("3200")
        ops[1]["items"] = [None]
        ops.append({"operation_id": 5, "operation_type": "OperationAgentDeliveredToCustomer", "services": "x",
                    "items": [{"sku": 1, "quantity": 1, "price": 1}], "accruals_for_sale": 1,
                    "sale_commission": 0, "operation_date": "2026-12-01"})
        ops.append("not an object")
        stats = importer.run_import(self.conn, "ozon", raw)
        self.assertEqual((stats["updated"], stats["rejected"], stats["status"]), (1, 3, "partial"))
        revenue = self.conn.execute("SELECT qty * unit_price_kop FROM sales WHERE external_id = '90000001'").fetchone()[0]
        self.assertEqual(revenue, 320000)

    def test_huge_amount_and_fractional_id_are_rejected(self):
        before = snapshot(self.conn)
        for payload in (dict(date="2026-12-08", product_id=1, qty=1, unit_cost="1e100"),
                        dict(date="2026-12-08", product_id=1, qty=1, unit_cost="9" * 40),
                        dict(date="2026-12-08", product_id=Decimal("1.9"), qty=1, unit_cost="10"),
                        dict(date="2026-12-08", product_id=1, qty="²", unit_cost="10")):
            with self.assertRaises(ValidationError):
                operations.add_receipt(self.conn, payload)
        self.assertEqual(snapshot(self.conn), before)


class HttpWriteProtectionTest(unittest.TestCase):
    """Настоящий HTTP-сервер на свободном порту и отдельной БД."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="expim-http-"))
        cls.server = serve(cls.tmp / "http.db", port=0)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        data = json.loads(resp.read() or b"{}")
        conn.close()
        return resp.status, data

    def receipt(self, **overrides):
        payload = dict(date="2026-12-08", product_id=2, qty=1, unit_cost="10")
        payload.update(overrides)
        return json.dumps(payload)

    def test_write_requires_own_origin_and_json(self):
        ok_headers = {"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{self.port}"}
        status, _ = self.request("POST", "/api/receipts", self.receipt(),
                                 {"Content-Type": "application/json", "Origin": "https://example.invalid"})
        self.assertEqual(status, 403)
        status, _ = self.request("POST", "/api/receipts", self.receipt(), {"Content-Type": "text/plain"})
        self.assertEqual(status, 415)
        status, _ = self.request("POST", "/api/import", "{}", {"Content-Type": "text/plain"})
        self.assertEqual(status, 415)
        status, _ = self.request("GET", "/api/dashboard", headers={"Host": "attacker.example:80"})
        self.assertEqual(status, 403)
        status, body = self.request("POST", "/api/receipts", self.receipt(unit_cost="1e100"), ok_headers)
        self.assertEqual(status, 400, body)
        status, body = self.request("POST", "/api/receipts", self.receipt(), ok_headers)
        self.assertEqual(status, 200, body)


if __name__ == "__main__":
    unittest.main()
