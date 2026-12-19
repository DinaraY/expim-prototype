"""Группа 2. FIFO по всей истории, фильтры периода и площадки, изменения задним числом."""
import unittest

from app import operations, reports
from tests.helpers import demo_db


class HistoryAndFiltersTest(unittest.TestCase):
    def setUp(self):
        self.conn = demo_db()

    def test_marketplace_filter_does_not_change_fifo(self):
        t = reports.dashboard(self.conn, {"marketplace": "wb"})["totals"]
        self.assertEqual(t["cogs_kop"], 100000)          # не 800: партию 800 уже забрал Ozon 05.12

    def test_period_is_turnover_stock_is_state_at_end(self):
        d = reports.dashboard(self.conn, {"from": "2026-12-06", "to": "2026-12-07"})
        t = d["totals"]
        self.assertEqual((t["revenue_kop"], t["cogs_kop"], t["expenses_kop"], t["profit_kop"], t["margin_pct"]),
                         (390000, 220000, 74000, 96000, 24.62))
        self.assertEqual(d["stock"]["value_kop"], 280000)

        empty = reports.dashboard(self.conn, {"from": "2026-12-01", "to": "2026-12-04"})
        self.assertEqual(empty["totals"]["revenue_kop"], 0)
        self.assertIsNone(empty["totals"]["margin_pct"])  # при нулевой выручке — не определена
        self.assertEqual(empty["stock"]["value_kop"], 680000)

    def test_stock_at_intermediate_date_ignores_future_sales(self):
        stock = reports.dashboard(self.conn, {"to": "2026-12-05"})["stock"]
        self.assertEqual({p["name"]: (p["qty"], p["value_kop"]) for p in stock["products"]},
                         {"Товар А": (2, 200000), "Товар Б": (5, 300000)})

    def test_backdated_receipt_recalculates_later_sales(self):
        operations.add_receipt(self.conn, dict(date="2026-11-30", product_id=1, qty=1, unit_cost="500"))
        lines = reports.dashboard(self.conn, {})["sales"]
        self.assertEqual([line["cogs_kop"] for line in lines], [130000, 100000, 120000])   # 500+800, 1000, 1200


if __name__ == "__main__":
    unittest.main()
