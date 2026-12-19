"""Проверка входных данных: количество, деньги, даты.

Деньги разбираются через Decimal из исходного текста (без промежуточного float)
и хранятся в копейках. Пределы ограничивают одну строку: количество × цена ≤ 10^13 коп.
Итоги отчёта точны в JSON/JavaScript, пока не превышают 2^53 коп. (≈ 90 трлн ₽);
для рабочей системы большие итоги нужно передавать строками.
"""
from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal, InvalidOperation

MAX_QTY = 100_000
MAX_MONEY_KOP = 100_000_000          # 1 000 000 ₽ — цена или сумма одной строки
_DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
_DIGITS_RE = re.compile(r"^[0-9]{1,18}$")      # только ASCII-цифры: isdigit() пропускает «²»
_CENT = Decimal("0.01")


class ValidationError(ValueError):
    """Ошибка входных данных или бизнес-правила. Текст показывается пользователю."""


def parse_qty(value, field: str = "Количество") -> int:
    if isinstance(value, bool) or value is None:
        raise ValidationError(f"{field}: нужно целое положительное число")
    if isinstance(value, int):
        qty = value
    elif (isinstance(value, Decimal) and value.is_finite() and value == value.to_integral_value()
          and value <= MAX_QTY):
        qty = int(value)
    elif isinstance(value, str) and _DIGITS_RE.match(value.strip()):
        qty = int(value.strip())
    else:
        raise ValidationError(f"{field}: нужно целое положительное число")
    if not 0 < qty <= MAX_QTY:
        raise ValidationError(f"{field}: допустимо от 1 до {MAX_QTY}")
    return qty


def parse_money(value, field: str = "Сумма") -> int:
    """Рубли (число или строка, до 2 знаков после запятой) -> копейки."""
    if isinstance(value, bool) or value is None:
        raise ValidationError(f"{field}: нужно число")
    if isinstance(value, (int, Decimal)):
        amount = Decimal(value)
    elif isinstance(value, str):
        text = value.strip().replace(" ", "").replace(" ", "").replace(",", ".")
        if not text:
            raise ValidationError(f"{field}: обязательно (если расхода нет, укажите 0)")
        try:
            amount = Decimal(text)
        except InvalidOperation:
            raise ValidationError(f"{field}: «{value}» — не число") from None
    else:
        raise ValidationError(f"{field}: нужно число")
    if not amount.is_finite():
        raise ValidationError(f"{field}: нужно конечное число")
    if amount < 0:
        raise ValidationError(f"{field}: не может быть отрицательной")
    # предел проверяем ДО quantize: иначе 1e100 даёт decimal.InvalidOperation (HTTP 500)
    if amount > Decimal(MAX_MONEY_KOP) / 100:
        raise ValidationError(f"{field}: не больше {MAX_MONEY_KOP // 100:,} ₽".replace(",", " "))
    if amount != amount.quantize(_CENT):
        raise ValidationError(f"{field}: не больше 2 знаков после запятой")
    return int(amount * 100)


def parse_date(value, field: str = "Дата") -> str:
    if not isinstance(value, str) or not _DATE_RE.match(value.strip()):
        raise ValidationError(f"{field}: нужен формат ГГГГ-ММ-ДД")
    try:
        return dt.date.fromisoformat(value.strip()).isoformat()
    except ValueError:
        raise ValidationError(f"{field}: такой даты нет") from None


def parse_id(value, field: str) -> int:
    """Целый положительный ID: 1.9 не должен превратиться в товар 1."""
    if isinstance(value, bool):
        raise ValidationError(f"{field}: неверный идентификатор")
    if isinstance(value, int):
        result = value
    elif isinstance(value, str) and _DIGITS_RE.match(value.strip()):
        result = int(value.strip())
    else:
        raise ValidationError(f"{field}: неверный идентификатор")
    if not 0 < result < 2 ** 63:
        raise ValidationError(f"{field}: неверный идентификатор")
    return result


def parse_optional_date(value, field: str):
    if value in (None, ""):
        return None
    return parse_date(value, field)
