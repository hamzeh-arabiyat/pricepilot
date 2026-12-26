-- question: How has our price position moved over time in each category?
-- demonstrates: rolling average over a grouped window
WITH weekly AS (
    SELECT p.category_id, w.week_start, 100 * EXP(AVG(LN(w.net_price_index / 100))) AS net_price_index,
           AVG(w.competitor_avg_price) AS competitor_avg_price, AVG(w.our_net_price) AS our_price
    FROM v_competitor_week w JOIN products p USING (product_id)
    GROUP BY p.category_id, w.week_start
)
SELECT c.category_name, week_start, net_price_index, competitor_avg_price, our_price,
       AVG(net_price_index) OVER (
           PARTITION BY category_id ORDER BY week_start ROWS BETWEEN 3 PRECEDING AND CURRENT ROW
       ) AS net_price_index_4w
FROM weekly JOIN categories c USING (category_id)
ORDER BY c.category_name, week_start;
