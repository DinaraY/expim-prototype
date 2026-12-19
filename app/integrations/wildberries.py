"""Адаптер Wildberries (имитация).

Формат mock-файла упрощённо повторяет строки отчёта о реализации WB:
rrd_id, srid, doc_type_name, sale_dt, nm_id, sa_name, quantity,
retail_price_withdisc_rub, ppvz_sales_commission, delivery_rub.
Поле advert_rub — упрощение mock (в реальности реклама приходит из рекламного API).

Ключ идемпотентности — srid. Это ключ именно нашего упрощённого mock,
а не подтверждённый ключ всех финансовых операций реального WB.
"""
from __future__ import annotations

from ..validation import ValidationError, parse_date, parse_money, parse_qty
from .base import NormalizedSale

MARKETPLACE = "wb"


def rows(raw) -> list:
    if not isinstance(raw, list):
        raise ValidationError("WB: ожидается массив строк отчёта")
    return raw


def raw_id(row) -> str:
    return str(row.get("srid", "?")) if isinstance(row, dict) else "?"


def normalize(row) -> NormalizedSale:
    if not isinstance(row, dict):
        raise ValidationError("запись не является объектом")
    if row.get("doc_type_name") != "Продажа":
        raise ValidationError(f"тип документа «{row.get('doc_type_name')}» прототип не обрабатывает")
    if not row.get("srid"):
        raise ValidationError("нет srid")
    expenses = {
        "commission": parse_money(row.get("ppvz_sales_commission"), "ppvz_sales_commission"),
        "logistics": parse_money(row.get("delivery_rub"), "delivery_rub"),
        "advertising": parse_money(row.get("advert_rub", 0), "advert_rub"),
    }
    return NormalizedSale(
        external_id=str(row["srid"]),
        date=parse_date(str(row.get("sale_dt", ""))[:10], "sale_dt"),
        external_sku=str(row.get("nm_id")),
        qty=parse_qty(row.get("quantity")),
        unit_price_kop=parse_money(row.get("retail_price_withdisc_rub"), "retail_price_withdisc_rub"),
        expenses={k: v for k, v in expenses.items() if v > 0},
    )


def source_revenue_kop(row):
    try:
        if not isinstance(row, dict):
            return None
        return parse_money(row.get("retail_price_withdisc_rub")) * parse_qty(row.get("quantity"))
    except ValidationError:
        return None
