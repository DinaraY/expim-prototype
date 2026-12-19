-- EXPIM: структура БД прототипа (SQLite).
-- Деньги храним в копейках (INTEGER), чтобы не было ошибок округления float.
-- Даты — ISO-строки 'YYYY-MM-DD' (корректно сравниваются и сортируются).

PRAGMA foreign_keys = ON;

-- Справочник товаров (единый для всей системы, «мастер-данные»)
CREATE TABLE IF NOT EXISTS products (
    id          INTEGER PRIMARY KEY,
    sku         TEXT NOT NULL UNIQUE,      -- внутренний артикул компании
    name        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS marketplaces (
    code        TEXT PRIMARY KEY,          -- 'ozon', 'wb'
    name        TEXT NOT NULL
);

-- Один товар — разные идентификаторы на разных площадках
CREATE TABLE IF NOT EXISTS marketplace_products (
    id           INTEGER PRIMARY KEY,
    product_id   INTEGER NOT NULL REFERENCES products(id),
    marketplace  TEXT    NOT NULL REFERENCES marketplaces(code),
    external_sku TEXT    NOT NULL,         -- Ozon SKU / WB nmID
    UNIQUE (marketplace, external_sku)
);

-- Поступления (партии). Каждая строка — слой FIFO со своей ценой закупки.
CREATE TABLE IF NOT EXISTS receipts (
    id            INTEGER PRIMARY KEY,
    doc_date      TEXT    NOT NULL,
    product_id    INTEGER NOT NULL REFERENCES products(id),
    qty           INTEGER NOT NULL CHECK (qty > 0),
    unit_cost_kop INTEGER NOT NULL CHECK (unit_cost_kop >= 0),
    source        TEXT    NOT NULL DEFAULT 'manual',   -- manual | erp | ...
    external_id   TEXT,
    created_at    TEXT    NOT NULL DEFAULT (datetime('now')),
    UNIQUE (source, external_id)
);

-- Продажи. (marketplace, external_id) — ключ идемпотентной загрузки из API.
CREATE TABLE IF NOT EXISTS sales (
    id             INTEGER PRIMARY KEY,
    sale_date      TEXT    NOT NULL,
    marketplace    TEXT    NOT NULL REFERENCES marketplaces(code),
    product_id     INTEGER NOT NULL REFERENCES products(id),
    qty            INTEGER NOT NULL CHECK (qty > 0),
    unit_price_kop INTEGER NOT NULL CHECK (unit_price_kop >= 0),
    source         TEXT    NOT NULL DEFAULT 'manual',  -- manual | api
    external_id    TEXT,
    updated_at     TEXT    NOT NULL DEFAULT (datetime('now')),
    UNIQUE (marketplace, external_id)
);

-- Возвраты. Заложены в схему; в прототипе UI для них нет (см. README, «Ограничения»).
CREATE TABLE IF NOT EXISTS sale_returns (
    id           INTEGER PRIMARY KEY,
    sale_id      INTEGER NOT NULL REFERENCES sales(id) ON DELETE CASCADE,
    return_date  TEXT    NOT NULL,
    qty          INTEGER NOT NULL CHECK (qty > 0),
    restock      INTEGER NOT NULL DEFAULT 1,  -- 1 = товар вернулся на склад
    external_id  TEXT,
    UNIQUE (sale_id, external_id)
);

-- Расходы площадки. sale_id заполнен, если расход относится к конкретной продаже.
CREATE TABLE IF NOT EXISTS expenses (
    id           INTEGER PRIMARY KEY,
    expense_date TEXT    NOT NULL,
    marketplace  TEXT    NOT NULL REFERENCES marketplaces(code),
    product_id   INTEGER REFERENCES products(id),
    sale_id      INTEGER REFERENCES sales(id) ON DELETE CASCADE,
    expense_type TEXT    NOT NULL CHECK (expense_type IN
                    ('commission', 'logistics', 'advertising', 'storage', 'other')),
    amount_kop   INTEGER NOT NULL CHECK (amount_kop >= 0),
    source       TEXT    NOT NULL DEFAULT 'manual'   -- manual | api
);

-- Результат расчёта FIFO: какая партия списана в какую продажу.
-- Производная таблица: полностью пересчитывается при любом изменении данных,
-- поэтому правки «задним числом» автоматически дают верную себестоимость.
CREATE TABLE IF NOT EXISTS fifo_allocations (
    id            INTEGER PRIMARY KEY,
    sale_id       INTEGER NOT NULL REFERENCES sales(id) ON DELETE CASCADE,
    receipt_id    INTEGER NOT NULL REFERENCES receipts(id) ON DELETE CASCADE,
    qty           INTEGER NOT NULL CHECK (qty > 0),
    unit_cost_kop INTEGER NOT NULL CHECK (unit_cost_kop >= 0),
    UNIQUE (sale_id, receipt_id)
);

-- Журнал загрузок из API (контроль полноты и ошибок сопоставления)
CREATE TABLE IF NOT EXISTS import_runs (
    id          INTEGER PRIMARY KEY,
    marketplace TEXT NOT NULL,
    started_at  TEXT NOT NULL DEFAULT (datetime('now')),
    received    INTEGER NOT NULL DEFAULT 0,
    inserted    INTEGER NOT NULL DEFAULT 0,
    updated     INTEGER NOT NULL DEFAULT 0,
    unchanged   INTEGER NOT NULL DEFAULT 0,
    rejected    INTEGER NOT NULL DEFAULT 0,
    source_revenue_kop   INTEGER,              -- сумма выручки в источнике (NULL = определена не полностью)
    accepted_revenue_kop INTEGER NOT NULL DEFAULT 0,
    status      TEXT    NOT NULL DEFAULT 'ok', -- ok | partial | failed
    errors      TEXT    NOT NULL DEFAULT '[]'  -- JSON-массив строк
);

CREATE INDEX IF NOT EXISTS ix_sales_date        ON sales(sale_date);
CREATE INDEX IF NOT EXISTS ix_sales_product     ON sales(product_id);
CREATE INDEX IF NOT EXISTS ix_receipts_product  ON receipts(product_id, doc_date);
CREATE INDEX IF NOT EXISTS ix_expenses_sale     ON expenses(sale_id);
CREATE INDEX IF NOT EXISTS ix_expenses_date     ON expenses(expense_date);
CREATE INDEX IF NOT EXISTS ix_alloc_sale        ON fifo_allocations(sale_id);
CREATE INDEX IF NOT EXISTS ix_alloc_receipt     ON fifo_allocations(receipt_id);
