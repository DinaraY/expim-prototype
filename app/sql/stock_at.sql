-- Остатки по партиям на дату :as_of = поступило до даты минус списано продажами до даты.
-- Площадка не фильтруется: склад общий для Ozon и WB.
SELECT * FROM (
    SELECT r.id            AS receipt_id,
           r.doc_date,
           r.product_id,
           p.name          AS product_name,
           r.qty           AS received_qty,
           r.unit_cost_kop,
           r.qty - COALESCE((
               SELECT SUM(a.qty)
               FROM fifo_allocations a
               JOIN sales s ON s.id = a.sale_id
               WHERE a.receipt_id = r.id AND s.sale_date <= :as_of), 0) AS remaining_qty
    FROM receipts r
    JOIN products p ON p.id = r.product_id
    WHERE r.doc_date <= :as_of
      AND (:product_id IS NULL OR r.product_id = :product_id)
)
WHERE remaining_qty > 0
ORDER BY product_name, doc_date, receipt_id;
