-- Share of sold units that come back. Products with fewer than 50 units sold use their
-- category's rate. Without any returns data the rate in business_settings applies.
CREATE VIEW v_return_rate AS
WITH volume AS (
    SELECT p.product_id, p.category_id,
           COALESCE((SELECT SUM(quantity) FROM transaction_items ti
                     WHERE ti.product_id = p.product_id), 0) AS sold,
           COALESCE((SELECT SUM(quantity) FROM returns r
                     WHERE r.product_id = p.product_id), 0) AS returned
    FROM products p
)
SELECT product_id,
       LEAST(CASE
           WHEN SUM(returned) OVER () = 0 THEN s.default_return_rate
           WHEN sold >= 50 THEN returned::numeric / sold  -- both are integers
           ELSE SUM(returned) OVER same_category / NULLIF(SUM(sold) OVER same_category, 0)
       END, 0.5)::numeric(6, 4) AS return_rate
FROM volume CROSS JOIN business_settings s
WINDOW same_category AS (PARTITION BY category_id);
