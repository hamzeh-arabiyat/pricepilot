SELECT last_week, as_of_date, (SELECT MAX(observed_date) FROM competitor_prices) AS last_feed_date
FROM v_business_date;
