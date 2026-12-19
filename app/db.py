"""Подключение к SQLite, создание схемы, демо-данные, пересчёт FIFO.

Файлы данных:
- data/demo/      — исходные данные задания (не меняются): справочник, поступления, ответы API на момент старта;
- data/mock_api/  — «текущие ответы API» площадок; их можно править, чтобы имитировать изменения задним числом.
Первичная загрузка и «Сбросить демо» берут данные из data/demo, кнопка «Загрузить из API» — из data/mock_api.
"""
from __future__ import annotations

import itertools
import json
import sqlite3
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path

from .fifo import compute_fifo
from .validation import ValidationError, parse_date, parse_money, parse_qty

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_PATH = ROOT / "app" / "schema.sql"
DATA_DIR = ROOT / "data"
DEFAULT_DB_PATH = DATA_DIR / "expim.db"
MOCK_FILES = {"ozon": "ozon_operations.json", "wb": "wb_report.json"}
SCHEMA_READY = 1                      # PRAGMA user_version после успешной первичной загрузки
_savepoints = itertools.count(1)


def connect(path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")      # включаем на каждом соединении
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection):
    """Транзакция «всё или ничего». Вложенный вызов становится SAVEPOINT внутри внешней транзакции."""
    if conn.in_transaction:
        name = f"sp_{next(_savepoints)}"
        conn.execute(f"SAVEPOINT {name}")
        try:
            yield conn
        except BaseException:
            conn.execute(f"ROLLBACK TO {name}")
            conn.execute(f"RELEASE {name}")
            raise
        conn.execute(f"RELEASE {name}")
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def read_json(path: Path):
    # parse_float=Decimal: деньги из JSON не проходят через float
    return json.loads(path.read_text(encoding="utf-8"), parse_float=Decimal)


def read_demo_sources(data_dir: Path = DATA_DIR) -> dict:
    """Прочитать все исходные файлы демо ДО изменения БД: битый файл не должен оставить пустую базу."""
    demo = data_dir / "demo"
    try:
        sources = {name: read_json(demo / f"{name}.json") for name in ("catalog", "receipts")}
        sources["api"] = {mp: read_json(demo / filename) for mp, filename in MOCK_FILES.items()}
    except (OSError, ValueError) as exc:
        raise ValidationError(f"Файлы демо-данных в {demo} недоступны или повреждены: {exc}") from None
    return sources


def open_database(path=DEFAULT_DB_PATH, data_dir: Path = DATA_DIR) -> sqlite3.Connection:
    """Открыть БД. Демо загружается только в пустую БД; существующие данные никогда не заменяются молча.

    Признак готовности (user_version) ставится в той же транзакции, что и загрузка демо,
    поэтому прерванная первичная загрузка (её транзакция откатывается целиком) оставляет пустую БД
    и будет повторена. БД предыдущей версии прототипа (без признака, но с данными) сохраняется:
    ей только проставляется признак — схема у версий одинаковая.
    """
    conn = connect(path)
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    conn.execute("PRAGMA foreign_keys = ON")
    if conn.execute("PRAGMA user_version").fetchone()[0] < SCHEMA_READY:
        has_data = any(conn.execute(f"SELECT EXISTS (SELECT 1 FROM {t})").fetchone()[0] for t in _ALL_TABLES)
        if has_data:
            conn.execute(f"PRAGMA user_version = {SCHEMA_READY}")      # миграция признака, данные не трогаем
        else:
            sources = read_demo_sources(data_dir)
            with transaction(conn):
                _replace_with_demo(conn, sources)
                conn.execute(f"PRAGMA user_version = {SCHEMA_READY}")
    return conn


def prepare_database(path=DEFAULT_DB_PATH, reset: bool = False, data_dir: Path = DATA_DIR) -> None:
    """Подготовка БД при запуске (run.py). --reset идёт через тот же атомарный сброс, что и кнопка:
    файл БД не удаляется, при ошибке демо-данных прежние операции сохраняются."""
    conn = open_database(path, data_dir)
    try:
        if reset:
            reset_demo(conn, data_dir)
    finally:
        conn.close()


_ALL_TABLES = ["fifo_allocations", "expenses", "sale_returns", "sales", "receipts",
               "marketplace_products", "products", "marketplaces", "import_runs"]


def reset_demo(conn: sqlite3.Connection, data_dir: Path = DATA_DIR) -> None:
    """Вернуть данные задания. Атомарно: при любой ошибке остаётся прежняя БД."""
    sources = read_demo_sources(data_dir)
    with transaction(conn):
        _replace_with_demo(conn, sources)


def _replace_with_demo(conn, sources: dict) -> None:
    from .integrations.importer import run_import   # локальный импорт: избегаем цикла

    for table in _ALL_TABLES:
        conn.execute(f"DELETE FROM {table}")         # имена таблиц — константы, не ввод пользователя
    catalog, receipts = sources["catalog"], sources["receipts"]
    try:
        for m in catalog["marketplaces"]:
            conn.execute("INSERT INTO marketplaces(code, name) VALUES (?, ?)", (m["code"], m["name"]))
        for p in catalog["products"]:
            cur = conn.execute("INSERT INTO products(sku, name) VALUES (?, ?)", (p["sku"], p["name"]))
            for marketplace, external_sku in p["external_ids"].items():
                conn.execute(
                    "INSERT INTO marketplace_products(product_id, marketplace, external_sku) VALUES (?, ?, ?)",
                    (cur.lastrowid, marketplace, str(external_sku)))
        for r in receipts:
            product = conn.execute("SELECT id FROM products WHERE sku = ?", (r["sku"],)).fetchone()
            if product is None:
                raise ValidationError(f"поступление {r.get('external_id')}: неизвестный артикул {r['sku']}")
            conn.execute(
                "INSERT INTO receipts(doc_date, product_id, qty, unit_cost_kop, source, external_id) "
                "VALUES (?, ?, ?, ?, 'erp', ?)",
                (parse_date(r["date"]), product[0], parse_qty(r["qty"]),
                 parse_money(r["unit_cost"], "Цена закупки"), r["external_id"]))
    except (KeyError, TypeError, AttributeError, sqlite3.IntegrityError) as exc:
        raise ValidationError(f"Демо-данные повреждены: {exc.__class__.__name__}: {exc}") from None
    rebuild_fifo(conn)
    for marketplace, raw in sources["api"].items():
        stats = run_import(conn, marketplace, raw)
        if stats["status"] != "ok":
            raise ValidationError(f"Демо-ответ API {marketplace} загружен с ошибками: {stats['errors']}")


def rebuild_fifo(conn: sqlite3.Connection):
    """Полный пересчёт FIFO по всей истории. Вызывать внутри транзакции."""
    receipts = [dict(id=r["id"], date=r["doc_date"], product_id=r["product_id"], qty=r["qty"],
                     unit_cost_kop=r["unit_cost_kop"])
                for r in conn.execute("SELECT id, doc_date, product_id, qty, unit_cost_kop FROM receipts")]
    sales = [dict(id=s["id"], date=s["sale_date"], product_id=s["product_id"], qty=s["qty"])
             for s in conn.execute("SELECT id, sale_date, product_id, qty FROM sales")]
    result = compute_fifo(receipts, sales)
    conn.execute("DELETE FROM fifo_allocations")
    conn.executemany(
        "INSERT INTO fifo_allocations(sale_id, receipt_id, qty, unit_cost_kop) VALUES (?, ?, ?, ?)",
        [(a.sale_id, a.receipt_id, a.qty, a.unit_cost_kop) for a in result.allocations])
    return result


def shortage_by_sale(conn: sqlite3.Connection) -> dict[int, int]:
    """Сколько штук каждой продажи не покрыто партиями (по сохранённому расчёту FIFO)."""
    rows = conn.execute("""
        SELECT s.id, s.qty - COALESCE(SUM(a.qty), 0) AS shortage
        FROM sales s LEFT JOIN fifo_allocations a ON a.sale_id = s.id
        GROUP BY s.id HAVING shortage > 0""")
    return {r[0]: r[1] for r in rows}
