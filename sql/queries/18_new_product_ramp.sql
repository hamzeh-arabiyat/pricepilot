-- question: Are recent product launches gaining traction?
-- demonstrates: cohort alignment on weeks since launch
WITH launches AS (
    SELECT product_id, sku, product_name, launch_date
    FROM products
    WHERE launch_date > (SELECT MIN(launch_date) FROM products)
)
SELECT l.sku, l.product_name, l.launch_date,
       SUM(units) FILTER (WHERE week_start < launch_date + 28) / 4.0 AS units_per_week_1_4,
       SUM(units) FILTER (WHERE week_start >= launch_date + 28 AND week_start < launch_date + 91)
           / 9.0 AS units_per_week_5_13,
       SUM(contribution) AS contribution_to_date
FROM launches l JOIN mv_product_week w USING (product_id)
GROUP BY l.product_id, l.sku, l.product_name, l.launch_date
ORDER BY contribution_to_date DESC;
