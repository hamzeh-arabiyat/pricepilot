-- question: Which three products contribute most in each category?
-- demonstrates: ranking within a partition
WITH ranked AS (
    SELECT category_name, sku, product_name, revenue_13w, contribution_13w,
           contribution_13w / NULLIF(revenue_13w, 0) AS contribution_margin_pct,
           RANK() OVER (PARTITION BY category_id ORDER BY contribution_13w DESC) AS category_rank
    FROM v_product_snapshot
)
SELECT * FROM ranked WHERE category_rank <= 3 ORDER BY category_name, category_rank;
