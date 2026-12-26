-- Current state of each product: the single input row used by the pricing engine.
-- price_realization = invoiced revenue / list revenue over 13 weeks, excluding promo weeks,
-- so a temporary promotion does not look like permanent customer discounting.
CREATE VIEW v_product_snapshot AS
WITH recent AS (
    SELECT product_id,
           SUM(units) AS units_13w,
           SUM(revenue) AS revenue_13w,
           SUM(gross_profit) AS gross_profit_13w,
           SUM(contribution) AS contribution_13w,
           SUM(revenue) FILTER (WHERE promo_discount_pct = 0)
               / NULLIF(SUM(list_revenue) FILTER (WHERE promo_discount_pct = 0), 0)
               AS price_realization,
           AVG(is_stockout::int) AS stockout_rate_13w
    FROM mv_product_week, v_business_date b
    WHERE week_start > b.last_week - 91
    GROUP BY product_id
),
stock AS (
    SELECT product_id,
           SUM(on_hand_end) AS on_hand,
           SUM(on_order) AS on_order
    FROM inventory_snapshots, v_business_date b
    WHERE week_start = b.last_week
    GROUP BY product_id
),
competition AS (
    SELECT product_id,
           AVG(price) AS competitor_avg_price,
           MIN(price) AS competitor_min_price,
           COUNT(*) AS competitor_count,
           MAX(observed_date) AS competitor_last_seen
    FROM v_competitor_latest
    GROUP BY product_id
)
SELECT p.product_id, p.sku, p.product_name, p.brand_tier, p.launch_date,
       c.category_id, c.category_name, p.supplier_id, s.lead_time_weeks,
       pp.list_price, pp.promo_discount_pct, pp.unit_cost, p.variable_cost,
       COALESCE(r.price_realization, 1) AS price_realization,
       r.units_13w, r.revenue_13w, r.gross_profit_13w, r.contribution_13w, r.stockout_rate_13w,
       COALESCE(k.on_hand, 0) AS on_hand, COALESCE(k.on_order, 0) AS on_order,
       k.on_hand / NULLIF(r.units_13w / 13.0, 0) AS weeks_of_supply,
       m.competitor_avg_price::numeric(12, 2) AS competitor_avg_price,
       m.competitor_min_price, COALESCE(m.competitor_count, 0) AS competitor_count,
       m.competitor_last_seen,
       100 * pp.list_price / m.competitor_avg_price AS price_index
FROM products p
JOIN categories c USING (category_id)
JOIN suppliers s USING (supplier_id)
CROSS JOIN v_business_date b
JOIN product_prices pp ON pp.product_id = p.product_id AND pp.week_start = b.last_week
LEFT JOIN recent r ON r.product_id = p.product_id
LEFT JOIN stock k ON k.product_id = p.product_id
LEFT JOIN competition m ON m.product_id = p.product_id;
