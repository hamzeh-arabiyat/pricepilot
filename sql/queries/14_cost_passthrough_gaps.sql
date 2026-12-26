-- question: Where did supplier cost rise over six months without a matching price increase?
-- demonstrates: self-comparison across dates and margin-squeeze detection
WITH change AS (
    SELECT now_p.product_id,
           now_p.unit_cost / old_p.unit_cost - 1 AS cost_change_pct,
           now_p.list_price / old_p.list_price - 1 AS price_change_pct,
           1 - old_p.unit_cost / old_p.list_price AS margin_before,
           1 - now_p.unit_cost / now_p.list_price AS margin_now
    FROM v_business_date b
    JOIN product_prices now_p ON now_p.week_start = b.last_week
    JOIN product_prices old_p
      ON old_p.product_id = now_p.product_id AND old_p.week_start = b.last_week - 182
)
SELECT s.product_id, s.sku, s.product_name, s.category_name, cost_change_pct, price_change_pct,
       margin_before, margin_now,
       s.units_13w * 4 * (s.unit_cost - s.unit_cost / (1 + cost_change_pct))
           AS annualized_cost_increase,
       -- a price cut over the same months widens the gap further
       s.units_13w * 4 * GREATEST(s.list_price / (1 + price_change_pct) - s.list_price, 0)
           * s.price_realization AS annualized_price_cut
FROM change JOIN v_product_snapshot s USING (product_id)
WHERE cost_change_pct > 0.03 AND price_change_pct < cost_change_pct / 2
ORDER BY annualized_cost_increase DESC;
