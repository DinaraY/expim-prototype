"""Расчёт себестоимости методом FIFO. Чистая функция, без БД.

Правила:
- FIFO ведётся по товару через все площадки (склад общий): площадка не влияет на очередь партий;
- партии упорядочены по (дата, id), продажи — по (дата, id);
- продажа списывает только партии с датой не позже своей
  (поступление и продажа в один день: поступление считается раньше);
- отрицательных остатков нет: непокрытое количество возвращается как дефицит продажи.
"""
from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Allocation:
    sale_id: int
    receipt_id: int
    qty: int
    unit_cost_kop: int


@dataclass
class FifoResult:
    allocations: list[Allocation] = field(default_factory=list)
    shortages: dict[int, int] = field(default_factory=dict)   # sale_id -> не хватило штук
    remaining: dict[int, int] = field(default_factory=dict)   # receipt_id -> осталось штук


def compute_fifo(receipts, sales) -> FifoResult:
    """receipts: dict(id, date, product_id, qty, unit_cost_kop); sales: dict(id, date, product_id, qty)."""
    result = FifoResult(remaining={r["id"]: r["qty"] for r in receipts})

    receipts_by_product = defaultdict(list)
    for r in receipts:
        receipts_by_product[r["product_id"]].append(r)
    sales_by_product = defaultdict(list)
    for s in sales:
        sales_by_product[s["product_id"]].append(s)

    for product_id, product_sales in sales_by_product.items():
        layers = sorted(receipts_by_product.get(product_id, []), key=lambda r: (r["date"], r["id"]))
        available: deque = deque()
        next_layer = 0
        for sale in sorted(product_sales, key=lambda s: (s["date"], s["id"])):
            while next_layer < len(layers) and layers[next_layer]["date"] <= sale["date"]:
                available.append(layers[next_layer])
                next_layer += 1
            need = sale["qty"]
            while need > 0 and available:
                layer = available[0]
                take = min(need, result.remaining[layer["id"]])
                result.allocations.append(
                    Allocation(sale["id"], layer["id"], take, layer["unit_cost_kop"]))
                result.remaining[layer["id"]] -= take
                need -= take
                if result.remaining[layer["id"]] == 0:
                    available.popleft()
            if need > 0:
                result.shortages[sale["id"]] = need
    return result
