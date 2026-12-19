"""Единый формат записи, в который адаптеры переводят ответы API площадок.

Новая площадка = новый адаптер с методами raw_id / normalize / source_revenue_kop.
Ядро (импорт, FIFO, отчёты) при этом не меняется.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class NormalizedSale:
    external_id: str          # ключ идемпотентности в рамках площадки
    date: str                 # YYYY-MM-DD
    external_sku: str         # артикул площадки (Ozon SKU / WB nmID)
    qty: int
    unit_price_kop: int
    expenses: dict[str, int] = field(default_factory=dict)   # тип -> копейки (только > 0)
