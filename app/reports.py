"""Отчёты дашборда. Основа — SQL из app/sql/*.sql; здесь только группировка и формулы.

Все суммы — в копейках (целые). Проценты — с точностью 0,01.
Если у какой-то продажи в выборке не хватило товара (импорт), себестоимость неполная:
прибыль и маржинальность = None («не рассчитано полностью»), верхняя оценка — отдельным полем.
"""
from __future__ import annotations

import json
import sqlite3
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from .validation import ValidationError, parse_id, parse_optional_date

_SQL_DIR = Path(__file__).resolve().parent / "sql"
SALE_PNL_SQL = (_SQL_DIR / "sale_pnl.sql").read_text(encoding="utf-8")
STOCK_AT_SQL = (_SQL_DIR / "stock_at.sql").read_text(encoding="utf-8")

MIN_DATE, MAX_DATE = "0001-01-01", "9999-12-31"
_MONEY_KEYS = ("revenue_kop", "cogs_kop", "commission_kop", "logistics_kop", "advertising_kop", "other_kop")


def pct(numerator: int, denominator: int):
    if numerator is None or not denominator:
        return None
    value = Decimal(numerator) * 100 / Decimal(denominator)
    return float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def summarize(lines: list[dict]) -> dict:
    """Итоги по набору строк продаж. Маржинальность — отношение сумм, а не среднее процентов."""
    t = {k: sum(line[k] for line in lines) for k in _MONEY_KEYS}
    t["expenses_kop"] = t["commission_kop"] + t["logistics_kop"] + t["advertising_kop"] + t["other_kop"]
    t["units"] = sum(line["qty"] for line in lines)
    t["sales_count"] = len(lines)
    t["shortage_qty"] = sum(line["shortage_qty"] for line in lines)
    t["cost_complete"] = t["shortage_qty"] == 0
    upper = t["revenue_kop"] - t["cogs_kop"] - t["expenses_kop"]
    t["profit_upper_bound_kop"] = upper
    t["gross_profit_kop"] = t["revenue_kop"] - t["cogs_kop"] if t["cost_complete"] else None
    t["profit_kop"] = upper if t["cost_complete"] else None
    t["margin_pct"] = pct(t["profit_kop"], t["revenue_kop"])
    t["gross_margin_pct"] = pct(t["gross_profit_kop"], t["revenue_kop"])
    t["expenses_share_pct"] = pct(t["expenses_kop"], t["revenue_kop"])
    return t


def _group(lines, key, name_key):
    groups: dict = {}
    for line in lines:
        groups.setdefault(line[key], []).append(line)
    result = [{"key": k, "name": ls[0][name_key], **summarize(ls)} for k, ls in groups.items()]
    return sorted(result, key=lambda g: g["name"])


def _group_product_marketplace(lines):
    """Срез «товар × площадка»: один товар может быть выгоднее на одной площадке, чем на другой."""
    groups: dict = {}
    for line in lines:
        groups.setdefault((line["product_id"], line["marketplace"]), []).append(line)
    result = [{"product_id": pid, "marketplace": mp, "product_name": ls[0]["product_name"],
               "marketplace_name": ls[0]["marketplace_name"], **summarize(ls)} for (pid, mp), ls in groups.items()]
    return sorted(result, key=lambda g: (g["product_name"], g["marketplace_name"]))


def _parse_filters(conn, params: dict) -> dict:
    date_from = parse_optional_date(params.get("from"), "Период «с»")
    date_to = parse_optional_date(params.get("to"), "Период «по»")
    if date_from and date_to and date_from > date_to:
        raise ValidationError("Начало периода позже его конца")
    marketplace = params.get("marketplace") or None
    if marketplace and not conn.execute("SELECT 1 FROM marketplaces WHERE code = ?", (marketplace,)).fetchone():
        raise ValidationError("Неизвестная площадка")
    product_id = params.get("product_id") or None
    if product_id is not None:
        product_id = parse_id(product_id, "Товар")
    return dict(date_from=date_from or MIN_DATE, date_to=date_to or MAX_DATE,
                marketplace=marketplace, product_id=product_id)


def sale_lines(conn: sqlite3.Connection, f: dict) -> list[dict]:
    lines = [dict(r) for r in conn.execute(SALE_PNL_SQL, f)]
    by_id = {line["sale_id"]: line for line in lines}
    for line in lines:
        line["allocations"] = []
    if by_id:
        marks = ",".join("?" * len(by_id))
        for a in conn.execute(
                f"SELECT a.sale_id, a.receipt_id, r.doc_date, a.qty, a.unit_cost_kop "
                f"FROM fifo_allocations a JOIN receipts r ON r.id = a.receipt_id "
                f"WHERE a.sale_id IN ({marks}) ORDER BY r.doc_date, r.id", list(by_id)):
            by_id[a["sale_id"]]["allocations"].append(dict(
                receipt_id=a["receipt_id"], receipt_date=a["doc_date"], qty=a["qty"],
                unit_cost_kop=a["unit_cost_kop"], cost_kop=a["qty"] * a["unit_cost_kop"]))
    for line in lines:
        line.update({k: v for k, v in summarize([line]).items() if k not in line})
    return lines


def stock(conn: sqlite3.Connection, as_of: str, product_id) -> dict:
    layers = [dict(r) for r in conn.execute(STOCK_AT_SQL, dict(as_of=as_of, product_id=product_id))]
    products: dict = {}
    for layer in layers:
        layer["value_kop"] = layer["remaining_qty"] * layer["unit_cost_kop"]
        p = products.setdefault(layer["product_id"], dict(product_id=layer["product_id"],
                                                          name=layer["product_name"], qty=0, value_kop=0, layers=[]))
        p["qty"] += layer["remaining_qty"]
        p["value_kop"] += layer["value_kop"]
        p["layers"].append(layer)
    product_filter = "AND r.product_id = :product_id" if product_id else ""
    purchased = conn.execute(
        f"SELECT COALESCE(SUM(r.qty * r.unit_cost_kop), 0) FROM receipts r "
        f"WHERE r.doc_date <= :as_of {product_filter}", dict(as_of=as_of, product_id=product_id)).fetchone()[0]
    written_off = conn.execute(
        f"SELECT COALESCE(SUM(a.qty * a.unit_cost_kop), 0) FROM fifo_allocations a "
        f"JOIN sales s ON s.id = a.sale_id JOIN receipts r ON r.id = a.receipt_id "
        f"WHERE s.sale_date <= :as_of {product_filter}", dict(as_of=as_of, product_id=product_id)).fetchone()[0]
    total_value = sum(p["value_kop"] for p in products.values())
    return dict(
        as_of=None if as_of == MAX_DATE else as_of,
        products=sorted(products.values(), key=lambda p: p["name"]),
        qty=sum(p["qty"] for p in products.values()),
        value_kop=total_value,
        # Сверка: всё закупленное до даты = списано в себестоимость + лежит на складе
        reconciliation=dict(purchased_kop=purchased, written_off_kop=written_off, stock_kop=total_value,
                            ok=purchased == written_off + total_value),
    )


def dashboard(conn: sqlite3.Connection, params: dict) -> dict:
    f = _parse_filters(conn, params)
    lines = sale_lines(conn, f)
    product_filter = "AND r.product_id = :product_id" if f["product_id"] else ""
    receipts = [dict(r) for r in conn.execute(
        f"SELECT r.id, r.doc_date, r.product_id, p.name AS product_name, r.qty, r.unit_cost_kop, "
        f"r.qty * r.unit_cost_kop AS amount_kop, r.source "
        f"FROM receipts r JOIN products p ON p.id = r.product_id "
        f"WHERE r.doc_date BETWEEN :date_from AND :date_to {product_filter} ORDER BY r.doc_date, r.id", f)]

    warnings = []
    for line in lines:
        if line["shortage_qty"]:
            warnings.append(
                f"Продажа {line['sale_date']} {line['marketplace_name']} «{line['product_name']}»: "
                f"на складе не хватило {line['shortage_qty']} шт. Себестоимость неполная, "
                f"прибыль не рассчитана полностью.")
    unlinked = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(amount_kop), 0) FROM expenses WHERE sale_id IS NULL "
        "AND expense_date BETWEEN :date_from AND :date_to", f).fetchone()
    if unlinked[0]:
        warnings.append(f"Есть расходы без привязки к продаже ({unlinked[0]} шт., {unlinked[1] / 100:.2f} ₽): "
                        f"в прибыль прототипа они не включены.")

    return dict(
        filters=dict(date_from=None if f["date_from"] == MIN_DATE else f["date_from"],
                     date_to=None if f["date_to"] == MAX_DATE else f["date_to"],
                     marketplace=f["marketplace"], product_id=f["product_id"]),
        totals=summarize(lines),
        by_product=_group(lines, "product_id", "product_name"),
        by_marketplace=_group(lines, "marketplace", "marketplace_name"),
        by_product_marketplace=_group_product_marketplace(lines),
        sales=lines,
        receipts=receipts,
        stock=stock(conn, f["date_to"], f["product_id"]),
        warnings=warnings,
    )


def meta(conn: sqlite3.Connection) -> dict:
    dates = conn.execute(
        "SELECT MIN(d), MAX(d) FROM (SELECT doc_date AS d FROM receipts UNION ALL SELECT sale_date FROM sales)"
    ).fetchone()
    runs = []
    for r in conn.execute("SELECT * FROM import_runs ORDER BY id DESC LIMIT 20"):
        run = dict(r)
        run["errors"] = json.loads(run["errors"])
        runs.append(run)
    return dict(
        products=[dict(r) for r in conn.execute("SELECT id, sku, name FROM products ORDER BY name")],
        marketplaces=[dict(r) for r in conn.execute("SELECT code, name FROM marketplaces ORDER BY name")],
        date_min=dates[0], date_max=dates[1],
        import_runs=runs,
    )
