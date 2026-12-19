"""Идемпотентная загрузка продаж и расходов из API площадок.

- Ключ: (marketplace, external_id). Повтор операции не создаёт дубль; изменённая
  операция обновляется с сохранением id продажи (данные «задним числом»).
- Обновление заменяет только расходы, пришедшие из API (source='api'); ручные сохраняются.
- Частичный импорт: запись с бизнес-ошибкой (незнакомый артикул, несколько товаров,
  невалидные поля, дубль ключа в файле) пропускается и попадает в журнал с причиной.
  Каждая запись пишется в своём SAVEPOINT. Техническая ошибка откатывает весь запуск,
  а журнал неудачного запуска сохраняется уже после отката.
- Отсутствие операции в новом файле её не удаляет (upsert без удаления).
- Дефицит товара импорт не блокирует: данные площадки — факт; продажа помечается
  в отчёте как «себестоимость неполная».
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from ..db import read_json, rebuild_fifo, transaction
from ..validation import ValidationError
from . import ADAPTERS


def import_from_file(conn: sqlite3.Connection, marketplace: str, path: Path) -> dict:
    try:
        raw = read_json(path)
    except (OSError, ValueError) as exc:
        raise ValidationError(f"Файл ответа API {path.name} недоступен или не является JSON: {exc}") from None
    return run_import(conn, marketplace, raw)


def run_import(conn: sqlite3.Connection, marketplace: str, raw) -> dict:
    adapter = ADAPTERS[marketplace]
    stats = dict(marketplace=marketplace, received=0, inserted=0, updated=0, unchanged=0, rejected=0,
                 source_revenue_kop=0, accepted_revenue_kop=0, errors=[])
    source_complete = True
    try:
        with transaction(conn):
            seen: set[str] = set()
            for row in adapter.rows(raw):
                stats["received"] += 1
                revenue = adapter.source_revenue_kop(row)
                if revenue is None:
                    source_complete = False
                else:
                    stats["source_revenue_kop"] += revenue
                try:
                    rec = adapter.normalize(row)
                    if rec.external_id in seen:
                        raise ValidationError("повтор ключа операции в одном файле — запись отклонена как дубль")
                    seen.add(rec.external_id)
                    product = conn.execute(
                        "SELECT product_id FROM marketplace_products WHERE marketplace = ? AND external_sku = ?",
                        (marketplace, rec.external_sku)).fetchone()
                    if product is None:
                        raise ValidationError(f"артикул площадки {rec.external_sku} не сопоставлен с товаром")
                    conn.execute("SAVEPOINT rec")
                    try:
                        outcome = _upsert(conn, marketplace, rec, product[0])
                    except BaseException:
                        conn.execute("ROLLBACK TO rec")
                        conn.execute("RELEASE rec")
                        raise
                    conn.execute("RELEASE rec")
                except ValidationError as exc:
                    stats["rejected"] += 1
                    stats["errors"].append(f"{adapter.raw_id(row)}: {exc}")
                    continue
                stats[outcome] += 1
                stats["accepted_revenue_kop"] += rec.qty * rec.unit_price_kop
            rebuild_fifo(conn)
            stats["status"] = "ok" if stats["rejected"] == 0 else "partial"
            if not source_complete:
                stats["source_revenue_kop"] = None
            _log(conn, stats)
    except ValidationError as exc:      # неверная структура файла целиком
        stats.update(status="failed", errors=[str(exc)], **_NOTHING_SAVED)
        _log(conn, stats)
        return stats
    except Exception as exc:            # техническая ошибка: всё уже откачено
        stats.update(status="failed", errors=[f"техническая ошибка: {exc.__class__.__name__}: {exc}"],
                     **_NOTHING_SAVED)
        _log(conn, stats)
        raise
    return stats


_NOTHING_SAVED = dict(inserted=0, updated=0, unchanged=0, accepted_revenue_kop=0)


def _log(conn, stats: dict) -> None:
    conn.execute(
        "INSERT INTO import_runs(marketplace, received, inserted, updated, unchanged, rejected, "
        "source_revenue_kop, accepted_revenue_kop, status, errors) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (stats["marketplace"], stats["received"], stats["inserted"], stats["updated"], stats["unchanged"],
         stats["rejected"], stats["source_revenue_kop"], stats["accepted_revenue_kop"], stats["status"],
         json.dumps(stats["errors"], ensure_ascii=False)))


def _upsert(conn, marketplace: str, rec, product_id: int) -> str:
    existing = conn.execute(
        "SELECT id, sale_date, product_id, qty, unit_price_kop FROM sales WHERE marketplace = ? AND external_id = ?",
        (marketplace, rec.external_id)).fetchone()
    if existing is None:
        sale_id = conn.execute(
            "INSERT INTO sales(sale_date, marketplace, product_id, qty, unit_price_kop, source, external_id) "
            "VALUES (?, ?, ?, ?, ?, 'api', ?)",
            (rec.date, marketplace, product_id, rec.qty, rec.unit_price_kop, rec.external_id)).lastrowid
        _insert_api_expenses(conn, sale_id, marketplace, product_id, rec)
        return "inserted"

    sale_id = existing["id"]
    current_expenses = {r[0]: r[1] for r in conn.execute(
        "SELECT expense_type, SUM(amount_kop) FROM expenses WHERE sale_id = ? AND source = 'api' "
        "GROUP BY expense_type", (sale_id,))}
    same = (existing["sale_date"], existing["product_id"], existing["qty"], existing["unit_price_kop"]) == \
        (rec.date, product_id, rec.qty, rec.unit_price_kop) and current_expenses == rec.expenses
    if same:
        return "unchanged"
    conn.execute(
        "UPDATE sales SET sale_date = ?, product_id = ?, qty = ?, unit_price_kop = ?, updated_at = datetime('now') "
        "WHERE id = ?", (rec.date, product_id, rec.qty, rec.unit_price_kop, sale_id))
    conn.execute("DELETE FROM expenses WHERE sale_id = ? AND source = 'api'", (sale_id,))
    _insert_api_expenses(conn, sale_id, marketplace, product_id, rec)
    # ручные расходы продажи следуют за её датой и товаром
    conn.execute("UPDATE expenses SET expense_date = ?, product_id = ? WHERE sale_id = ?",
                 (rec.date, product_id, sale_id))
    return "updated"


def _insert_api_expenses(conn, sale_id, marketplace, product_id, rec) -> None:
    conn.executemany(
        "INSERT INTO expenses(expense_date, marketplace, product_id, sale_id, expense_type, amount_kop, source) "
        "VALUES (?, ?, ?, ?, ?, ?, 'api')",
        [(rec.date, marketplace, product_id, sale_id, kind, amount) for kind, amount in rec.expenses.items()])
