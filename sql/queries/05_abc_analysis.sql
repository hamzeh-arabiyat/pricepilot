-- question: Which few products drive 80% of revenue and deserve the closest inventory control?
-- demonstrates: cumulative window sums, segmentation with CASE
-- note: a product's class uses the cumulative share BEFORE it, so the item crossing 80% is an A.
WITH annual AS (
    SELECT product_id, SUM(revenue) AS revenue, SUM(contribution) AS contribution,
           SUM(units) AS units
    FROM mv_product_week, v_business_date b
    WHERE week_start > b.last_week - 364
    GROUP BY product_id
),
cumulative AS (
    SELECT *,
           revenue / SUM(revenue) OVER () AS revenue_share,
           SUM(revenue) OVER (ORDER BY revenue DESC, product_id) / SUM(revenue) OVER ()
               AS cumulative_share
    FROM annual
)
SELECT p.product_id, p.sku, p.product_name, c.category_name, revenue, contribution, units,
       revenue_share, cumulative_share,
       CASE WHEN cumulative_share - revenue_share < 0.80 THEN 'A'
            WHEN cumulative_share - revenue_share < 0.95 THEN 'B'
            ELSE 'C' END AS abc_class
FROM cumulative
JOIN products p USING (product_id)
JOIN categories c USING (category_id)
ORDER BY revenue DESC, p.product_id;
