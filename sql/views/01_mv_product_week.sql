-- One row per product, region and week the product was on sale, INCLUDING weeks with zero sales.
-- The grid comes from product_prices, so "no row in transactions" becomes an explicit zero.
-- is_stockout separates "nobody wanted it" (zero demand) from "we had none" (censored demand).
-- Stock is NULL where the company keeps no count; that is unknown, not a stockout.
-- contribution = revenue - cogs - variable_costs - payment_fees - returns_cost. A returned unit
-- refunds its price, goes back into stock at cost, and its freight is paid twice.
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
),
costed AS (
    SELECT s.*,
           (s.revenue * b.payment_fee_rate)::numeric(14, 2) AS payment_fees,
           ((s.revenue - s.cogs + s.variable_costs) * r.return_rate)::numeric(14, 2)
               AS returns_cost
    FROM sales s JOIN v_return_rate r USING (product_id) CROSS JOIN business_settings b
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
       COALESCE(s.payment_fees, 0) AS payment_fees,
       COALESCE(s.returns_cost, 0) AS returns_cost,
       (COALESCE(s.revenue, 0) - COALESCE(s.cogs, 0))::numeric(14, 2) AS gross_profit,
       COALESCE(s.revenue - s.cogs - s.variable_costs - s.payment_fees - s.returns_cost, 0)
           ::numeric(14, 2) AS contribution,
       pp.list_price,
       pp.promo_discount_pct,
       pp.unit_cost,
       i.on_hand_start,
       i.on_hand_end,
       COALESCE(i.on_hand_end = 0, FALSE) AS is_stockout
FROM product_prices pp
CROSS JOIN regions r
LEFT JOIN costed s USING (product_id, region_id, week_start)
LEFT JOIN inventory_snapshots i USING (product_id, region_id, week_start);

CREATE UNIQUE INDEX ux_mv_product_week ON mv_product_week (product_id, region_id, week_start);
CREATE INDEX ix_mv_product_week_week ON mv_product_week (week_start);
