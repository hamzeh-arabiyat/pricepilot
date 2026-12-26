-- question: Where are we priced above or below each competitor?
-- definition: our price after promotions / rival's latest price x 100
-- demonstrates: heatmap-ready aggregation; geometric mean so ratios average symmetrically
SELECT c.category_name, k.competitor_name,
       COUNT(*) AS products_compared,
       100 * EXP(AVG(LN(s.list_price * (1 - s.promo_discount_pct) / cl.price))) AS net_price_index
FROM v_competitor_latest cl
JOIN v_product_snapshot s USING (product_id)
JOIN categories c USING (category_id)
JOIN competitors k USING (competitor_id)
GROUP BY c.category_name, k.competitor_name
ORDER BY c.category_name, k.competitor_name;
