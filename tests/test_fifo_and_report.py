"""Группа 1. FIFO и главный отчётный SQL на данных из задания."""
import unittest

from app import operations, reports
from app.fifo import compute_fifo
from tests.helpers import demo_db


class FifoAndReportTest(unittest.TestCase):
    def setUp(self):
        self.conn = demo_db()

    def test_fifo_pure_function_on_task_data(self):
        receipts = [dict(id=1, date="2026-12-01", product_id="A", qty=1, unit_cost_kop=80000),
                    dict(id=2, date="2026-12-03", product_id="A", qty=3, unit_cost_kop=100000),
                    dict(id=3, date="2026-12-04", product_id="B", qty=5, unit_cost_kop=60000)]
        sales = [dict(id=10, date="2026-12-05", product_id="A", qty=2),   # Ozon
                 dict(id=11, date="2026-12-06", product_id="A", qty=1),   # WB — общая очередь с Ozon
                 dict(id=12, date="2026-12-07", product_id="B", qty=2)]
        res = compute_fifo(receipts, sales)
        cost = {}
        for a in res.allocations:
            cost[a.sale_id] = cost.get(a.sale_id, 0) + a.qty * a.unit_cost_kop
        self.assertEqual(cost, {10: 180000, 11: 100000, 12: 120000})   # 800+1000, 1000, 2×600
        self.assertEqual(res.remaining, {1: 0, 2: 1, 3: 3})
        self.assertEqual(res.shortages, {})

    def test_demo_totals_match_manual_calculation(self):
        d = reports.dashboard(self.conn, {})
        t = d["totals"]
        self.assertEqual((t["revenue_kop"], t["cogs_kop"], t["expenses_kop"], t["profit_kop"]),
                         (690000, 400000, 129000, 161000))
        self.assertEqual(t["gross_profit_kop"], 290000)
        self.assertEqual(t["margin_pct"], 23.33)
        self.assertEqual(d["stock"]["value_kop"], 280000)
        # закуплено 6800 = списано в себестоимость 4000 + остаток 2800
        self.assertEqual(d["stock"]["reconciliation"],
                         dict(purchased_kop=680000, written_off_kop=400000, stock_kop=280000, ok=True))
        by_product = {g["name"]: (g["profit_kop"], g["margin_pct"]) for g in d["by_product"]}
        self.assertEqual(by_product, {"Товар А": (85000, 18.89), "Товар Б": (76000, 31.67)})
        by_mp = {g["key"]: (g["profit_kop"], g["expenses_share_pct"]) for g in d["by_marketplace"]}
        self.assertEqual(by_mp, {"ozon": (141000, 18.33), "wb": (20000, 20.0)})
        # Товар А выгоднее на Ozon (21,67 %), чем на WB (13,33 %)
        cross = {(g["product_name"], g["marketplace"]): g["margin_pct"] for g in d["by_product_marketplace"]}
        self.assertEqual(cross, {("Товар А", "ozon"): 21.67, ("Товар А", "wb"): 13.33, ("Товар Б", "ozon"): 31.67})

    def test_sale_with_two_batches_and_three_expenses_is_not_multiplied(self):
        lines = reports.dashboard(self.conn, {})["sales"]
        self.assertEqual(len(lines), 3)
        first = lines[0]
        self.assertEqual(len(first["allocations"]), 2)
        self.assertEqual((first["revenue_kop"], first["cogs_kop"], first["commission_kop"],
                          first["logistics_kop"], first["advertising_kop"], first["profit_kop"]),
                         (300000, 180000, 30000, 10000, 15000, 65000))

    def test_sale_without_expenses_stays_in_report(self):
        operations.add_sale(self.conn, dict(date="2026-12-08", marketplace="wb", product_id=2, qty=1,
                                            unit_price="1000", commission="0", logistics="0", advertising="0"))
        lines = reports.dashboard(self.conn, {"from": "2026-12-08"})["sales"]
        self.assertEqual(len(lines), 1)
        self.assertEqual((lines[0]["expenses_kop"], lines[0]["cogs_kop"], lines[0]["profit_kop"]), (0, 60000, 40000))


if __name__ == "__main__":
    unittest.main()
