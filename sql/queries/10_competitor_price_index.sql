-- question: Where are we priced above or below each competitor?
-- demonstrates: heatmap-ready aggregation; geometric mean so ratios average symmetrically
SELECT c.category_name, k.competitor_name,
       COUNT(*) AS products_compared,
       100 * EXP(AVG(LN(s.list_price / cl.price))) AS price_index
FROM v_competitor_latest cl
JOIN v_product_snapshot s USING (product_id)
JOIN categories c USING (category_id)
JOIN competitors k USING (competitor_id)
GROUP BY c.category_name, k.competitor_name
ORDER BY c.category_name, k.competitor_name;
