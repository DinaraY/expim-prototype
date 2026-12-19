"""Адаптер Ozon (имитация).

Формат mock-файла упрощённо повторяет список финансовых операций Ozon:
operation_id, operation_type, operation_date, posting, items[], accruals_for_sale,
sale_commission, services[]. Это НЕ точная копия реального API.
Упрощения mock: в items есть quantity и price; реклама лежит прямо в services
(в реальности она приходит из отдельного рекламного API по кампаниям).

Контракт: одна операция = одна товарная строка. Операция с несколькими items отклоняется.
"""
from __future__ import annotations

from decimal import Decimal

from ..validation import ValidationError, parse_date, parse_money, parse_qty
from .base import NormalizedSale

MARKETPLACE = "ozon"
SALE_TYPE = "OperationAgentDeliveredToCustomer"
SERVICE_TYPES = {
    "MarketplaceServiceItemDirectFlowLogistic": "logistics",
    "MarketplaceServiceItemDelivToCustomer": "logistics",
    "MarketplaceMarketingActionCostItem": "advertising",
}


def rows(raw) -> list:
    result = raw.get("result") if isinstance(raw, dict) else None
    operations = result.get("operations") if isinstance(result, dict) else None
    if not isinstance(operations, list):
        raise ValidationError("Ozon: в ответе нет списка result.operations")
    return operations


def raw_id(op) -> str:
    return str(op.get("operation_id", "?")) if isinstance(op, dict) else "?"


def _obj(value, what: str) -> dict:
    if not isinstance(value, dict):
        raise ValidationError(f"{what}: ожидается объект")
    return value


def _charge(value, field: str) -> int:
    """Ozon отдаёт удержания отрицательными числами: -300 -> расход 300."""
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)) or value > 0:
        raise ValidationError(f"{field}: ожидается удержание (число ≤ 0)")
    return parse_money(-value, field)


def normalize(op) -> NormalizedSale:
    _obj(op, "операция")
    if op.get("operation_type") != SALE_TYPE:
        raise ValidationError(f"тип операции «{op.get('operation_type')}» прототип не обрабатывает")
    if op.get("operation_id") in (None, ""):
        raise ValidationError("нет operation_id")
    items = op.get("items")
    if not isinstance(items, list) or len(items) != 1:
        raise ValidationError("ожидается ровно одна товарная строка (items)")
    item = _obj(items[0], "items[0]")
    qty = parse_qty(item.get("quantity"))
    price = parse_money(item.get("price"), "price")
    accrued = parse_money(op.get("accruals_for_sale"), "accruals_for_sale")
    if accrued != price * qty:
        raise ValidationError("accruals_for_sale не равно price × quantity")

    expenses = {"commission": _charge(op.get("sale_commission"), "sale_commission")}
    services = op.get("services", [])
    if not isinstance(services, list):
        raise ValidationError("services: ожидается список")
    for service in services:
        name = _obj(service, "services[]").get("name")
        if not isinstance(name, str) or name not in SERVICE_TYPES:
            raise ValidationError(f"неизвестная услуга «{name}» — сумма не может быть потеряна молча")
        kind = SERVICE_TYPES[name]
        expenses[kind] = expenses.get(kind, 0) + _charge(service.get("price"), name)

    return NormalizedSale(
        external_id=str(op["operation_id"]),
        date=parse_date(str(op.get("operation_date", ""))[:10], "operation_date"),
        external_sku=str(item.get("sku")),
        qty=qty,
        unit_price_kop=price,
        expenses={k: v for k, v in expenses.items() if v > 0},
    )


def source_revenue_kop(op):
    """Сумма выручки, как её показывает источник (для сверки полноты). None — не читается."""
    try:
        return parse_money(_obj(op, "операция").get("accruals_for_sale"))
    except ValidationError:
        return None
