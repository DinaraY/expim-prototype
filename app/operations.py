"""Ручной ввод операций с автоматическим пересчётом FIFO.

Правило нехватки: изменение применяется в транзакции, FIFO пересчитывается,
затем дефицит сравнивается по каждой продаже. Если у какой-то продажи дефицит вырос
или у новой продажи он не нулевой — откат всего изменения с понятной ошибкой.
"""
from __future__ import annotations

import sqlite3

from .db import rebuild_fifo, shortage_by_sale, transaction
from .validation import ValidationError, parse_date, parse_id, parse_money, parse_qty

EXPENSE_FIELDS = (("commission", "Комиссия"), ("logistics", "Логистика"), ("advertising", "Реклама"))


def _product_id(conn, value) -> int:
    if value in (None, ""):
        raise ValidationError("Выберите товар")
    product_id = parse_id(value, "Товар")
    if not conn.execute("SELECT 1 FROM products WHERE id = ?", (product_id,)).fetchone():
        raise ValidationError("Такого товара нет в справочнике")
    return product_id


def _marketplace(conn, value) -> str:
    if not isinstance(value, str) or not conn.execute(
            "SELECT 1 FROM marketplaces WHERE code = ?", (value,)).fetchone():
        raise ValidationError("Выберите площадку")
    return value


def _describe_sale(conn, sale_id: int) -> str:
    r = conn.execute("""SELECT s.sale_date, m.name AS mp, p.name AS product FROM sales s
                        JOIN marketplaces m ON m.code = s.marketplace JOIN products p ON p.id = s.product_id
                        WHERE s.id = ?""", (sale_id,)).fetchone()
    d = r["sale_date"]
    return f"продажа {d[8:10]}.{d[5:7]}.{d[:4]} {r['mp']} «{r['product']}»"


def _check_shortage(conn, before: dict[int, int], new_sale_id: int | None = None) -> None:
    after = shortage_by_sale(conn)
    for sale_id, missing in after.items():
        if sale_id == new_sale_id:
            raise ValidationError(f"Недостаточно товара на складе на дату продажи: не хватает {missing} шт.")
        if missing > before.get(sale_id, 0):
            raise ValidationError(
                f"Операция отклонена: для более поздней операции ({_describe_sale(conn, sale_id)}) "
                f"не хватит {missing} шт. товара.")


def add_receipt(conn: sqlite3.Connection, payload: dict) -> int:
    doc_date = parse_date(payload.get("date"))
    qty = parse_qty(payload.get("qty"))
    unit_cost = parse_money(payload.get("unit_cost"), "Цена закупки")
    with transaction(conn):
        product_id = _product_id(conn, payload.get("product_id"))
        before = shortage_by_sale(conn)
        cur = conn.execute(
            "INSERT INTO receipts(doc_date, product_id, qty, unit_cost_kop, source) VALUES (?, ?, ?, ?, 'manual')",
            (doc_date, product_id, qty, unit_cost))
        rebuild_fifo(conn)
        _check_shortage(conn, before)
        return cur.lastrowid


def add_sale(conn: sqlite3.Connection, payload: dict) -> int:
    sale_date = parse_date(payload.get("date"))
    qty = parse_qty(payload.get("qty"))
    unit_price = parse_money(payload.get("unit_price"), "Цена за единицу")
    expenses = {code: parse_money(payload.get(code), title) for code, title in EXPENSE_FIELDS}
    with transaction(conn):
        product_id = _product_id(conn, payload.get("product_id"))
        marketplace = _marketplace(conn, payload.get("marketplace"))
        before = shortage_by_sale(conn)
        cur = conn.execute(
            "INSERT INTO sales(sale_date, marketplace, product_id, qty, unit_price_kop, source) "
            "VALUES (?, ?, ?, ?, ?, 'manual')", (sale_date, marketplace, product_id, qty, unit_price))
        sale_id = cur.lastrowid
        # Товар, площадка и дата расхода берутся из продажи, а не из ввода
        conn.executemany(
            "INSERT INTO expenses(expense_date, marketplace, product_id, sale_id, expense_type, amount_kop, source) "
            "VALUES (?, ?, ?, ?, ?, ?, 'manual')",
            [(sale_date, marketplace, product_id, sale_id, code, amount)
             for code, amount in expenses.items() if amount > 0])
        rebuild_fifo(conn)
        _check_shortage(conn, before, new_sale_id=sale_id)
        return sale_id
