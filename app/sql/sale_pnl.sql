-- P&L по каждой продаже за период: выручка, себестоимость FIFO, расходы площадки, прибыль.
-- Используется приложением для всех показателей дашборда (reports.py).
-- FIFO и расходы агрегируются по sale_id ОТДЕЛЬНО и только потом присоединяются,
-- иначе продажа с 2 партиями и 3 расходами дала бы 6 строк и завышенные суммы.
-- Фильтры применяются к готовому FIFO (он посчитан по всей истории всех площадок).
WITH cogs AS (
    SELECT sale_id,
           SUM(qty)                 AS allocated_qty,
           SUM(qty * unit_cost_kop) AS cogs_kop
    FROM fifo_allocations
    GROUP BY sale_id
),
exp AS (
    SELECT sale_id,
           SUM(CASE WHEN expense_type = 'commission'  THEN amount_kop ELSE 0 END) AS commission_kop,
           SUM(CASE WHEN expense_type = 'logistics'   THEN amount_kop ELSE 0 END) AS logistics_kop,
           SUM(CASE WHEN expense_type = 'advertising' THEN amount_kop ELSE 0 END) AS advertising_kop,
           SUM(CASE WHEN expense_type NOT IN ('commission', 'logistics', 'advertising')
                    THEN amount_kop ELSE 0 END)                                  AS other_kop
    FROM expenses
    WHERE sale_id IS NOT NULL
    GROUP BY sale_id
)
SELECT s.id                                  AS sale_id,
       s.sale_date,
       s.marketplace,
       m.name                                AS marketplace_name,
       s.product_id,
       p.name                                AS product_name,
       s.qty,
       s.unit_price_kop,
       s.source,
       s.qty * s.unit_price_kop              AS revenue_kop,
       COALESCE(c.allocated_qty, 0)          AS allocated_qty,
       s.qty - COALESCE(c.allocated_qty, 0)  AS shortage_qty,
       COALESCE(c.cogs_kop, 0)               AS cogs_kop,
       COALESCE(e.commission_kop, 0)         AS commission_kop,
       COALESCE(e.logistics_kop, 0)          AS logistics_kop,
       COALESCE(e.advertising_kop, 0)        AS advertising_kop,
       COALESCE(e.other_kop, 0)              AS other_kop
FROM sales s
JOIN products p     ON p.id = s.product_id
JOIN marketplaces m ON m.code = s.marketplace
LEFT JOIN cogs c    ON c.sale_id = s.id
LEFT JOIN exp e     ON e.sale_id = s.id
WHERE s.sale_date BETWEEN :date_from AND :date_to
  AND (:marketplace IS NULL OR s.marketplace = :marketplace)
  AND (:product_id  IS NULL OR s.product_id  = :product_id)
ORDER BY s.sale_date, s.id;
