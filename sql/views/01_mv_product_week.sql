-- One row per product, region and week the product was on sale, INCLUDING weeks with zero sales.
-- The grid comes from product_prices, so "no row in transactions" becomes an explicit zero.
-- is_stockout separates "nobody wanted it" (zero demand) from "we had none" (censored demand).
CREATE MATERIALIZED VIEW mv_product_week AS
WITH sales AS (
    SELECT ti.product_id,
           c.region_id,
           date_trunc('week', t.transaction_date)::date AS week_start,
           SUM(ti.quantity) AS units,
           COUNT(*) AS order_lines,
           SUM(ti.quantity * ti.list_price) AS list_revenue,
           SUM(ti.quantity * ti.list_price * (1 - ti.promo_discount_pct)) AS promo_revenue,
           SUM(ti.quantity * ti.unit_price) AS revenue,
           SUM(ti.quantity * ti.unit_cost) AS cogs,
           SUM(ti.quantity * p.variable_cost) AS variable_costs
    FROM transaction_items ti
    JOIN transactions t USING (transaction_id)
    JOIN customers c USING (customer_id)
    JOIN products p USING (product_id)
    GROUP BY 1, 2, 3
)
SELECT pp.product_id,
       r.region_id,
       pp.week_start,
       COALESCE(s.units, 0)::int AS units,
       COALESCE(s.order_lines, 0)::int AS order_lines,
       COALESCE(s.list_revenue, 0)::numeric(14, 2) AS list_revenue,
       COALESCE(s.promo_revenue, 0)::numeric(14, 2) AS promo_revenue,
       COALESCE(s.revenue, 0)::numeric(14, 2) AS revenue,
       COALESCE(s.cogs, 0)::numeric(14, 2) AS cogs,
       COALESCE(s.variable_costs, 0)::numeric(14, 2) AS variable_costs,
       (COALESCE(s.revenue, 0) - COALESCE(s.cogs, 0))::numeric(14, 2) AS gross_profit,
       (COALESCE(s.revenue, 0) - COALESCE(s.cogs, 0) - COALESCE(s.variable_costs, 0))
           ::numeric(14, 2) AS contribution,
       pp.list_price,
       pp.promo_discount_pct,
       pp.unit_cost,
       COALESCE(i.on_hand_start, 0) AS on_hand_start,
       COALESCE(i.on_hand_end, 0) AS on_hand_end,
       COALESCE(i.on_hand_end, 0) = 0 AS is_stockout
FROM product_prices pp
CROSS JOIN regions r
LEFT JOIN sales s USING (product_id, region_id, week_start)
LEFT JOIN inventory_snapshots i USING (product_id, region_id, week_start);

CREATE UNIQUE INDEX ux_mv_product_week ON mv_product_week (product_id, region_id, week_start);
CREATE INDEX ix_mv_product_week_week ON mv_product_week (week_start);
