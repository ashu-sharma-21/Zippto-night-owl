-- 03_questions.sql  the 12 business questions. Blocks are split on '-- Q<n>'.
-- Q1 delivered orders after cleaning (all 16 weeks)
SELECT COUNT(*) AS delivered_orders FROM orders_clean;

-- Q2 net GMV by city since launch (GMV minus refunds of those orders)
SELECT city, ROUND(SUM(gmv),2) AS gmv, ROUND(SUM(refund_amt),2) AS refunds,
       ROUND(SUM(gmv - refund_amt),2) AS net_gmv,
       RANK() OVER (ORDER BY SUM(gmv - refund_amt) DESC) AS rnk
FROM orders_clean WHERE post_launch=1 GROUP BY city ORDER BY rnk;

-- Q3 night share of orders since launch
SELECT SUM(is_night) AS night_orders, COUNT(*) AS all_orders,
       ROUND(100.0*SUM(is_night)/COUNT(*),2) AS night_share_pct
FROM orders_clean WHERE post_launch=1;

-- Q4 average order value, night vs day, since launch
SELECT CASE is_night WHEN 1 THEN 'night' ELSE 'day' END AS period, ROUND(AVG(gmv),2) AS aov
FROM orders_clean WHERE post_launch=1 GROUP BY is_night ORDER BY is_night DESC;

-- Q5 on-time %, night vs day, since launch
SELECT CASE is_night WHEN 1 THEN 'night' ELSE 'day' END AS period,
       ROUND(100.0*AVG(on_time),2) AS on_time_pct
FROM orders_clean WHERE post_launch=1 GROUP BY is_night ORDER BY is_night DESC;

-- Q6 contribution margin per order, night vs day, since launch
SELECT CASE is_night WHEN 1 THEN 'night' ELSE 'day' END AS period, COUNT(*) AS orders,
       ROUND(AVG(net_revenue),2) AS net_revenue, ROUND(AVG(rider_cost),2) AS rider,
       ROUND(AVG(packaging_cost),2) AS packaging, ROUND(AVG(store_cost_alloc),2) AS night_store,
       ROUND(AVG(contribution),2) AS cm_per_order
FROM orders_clean WHERE post_launch=1 GROUP BY is_night ORDER BY is_night DESC;

-- Q7 city with the most negative contribution per night order
SELECT city, COUNT(*) AS night_orders, ROUND(AVG(contribution),2) AS cm_per_night_order
FROM orders_clean WHERE post_launch=1 AND is_night=1 GROUP BY city ORDER BY cm_per_night_order;

-- Q8 night repeat rate
WITH c AS (SELECT customer_id, COUNT(*) AS n FROM orders_clean
           WHERE post_launch=1 AND is_night=1 GROUP BY customer_id)
SELECT COUNT(*) AS night_customers, SUM(n>=2) AS repeaters,
       ROUND(100.0*SUM(n>=2)/COUNT(*),2) AS night_repeat_pct FROM c;

-- Q9 refund rate (refunded GMV as % of GMV), bucketed by the PARENT order's time
SELECT CASE is_night WHEN 1 THEN 'night' ELSE 'day' END AS period,
       ROUND(100.0*SUM(refund_amt)/SUM(gmv),3) AS refund_rate_pct
FROM orders_clean WHERE post_launch=1 GROUP BY is_night ORDER BY is_night DESC;

-- Q10 duplicate rows removed
SELECT (SELECT COUNT(*) FROM stg_orders) - (SELECT COUNT(*) FROM stg_dedup) AS duplicate_rows_removed;

-- Q11 raw rows stamped in UTC
SELECT COUNT(*) AS utc_rows FROM raw_orders WHERE created_at LIKE '%Z';

-- Q12 night orders per assigned user since launch
WITH n AS (SELECT customer_id, COUNT(*) AS n FROM orders_clean
           WHERE post_launch=1 AND is_night=1 GROUP BY customer_id),
g AS (SELECT e.experiment_group, COUNT(*) AS users, COALESCE(SUM(n.n),0) AS night_orders,
             1.0*COALESCE(SUM(n.n),0)/COUNT(*) AS per_user
      FROM experiment e LEFT JOIN n USING(customer_id) GROUP BY e.experiment_group)
SELECT experiment_group, users, night_orders, ROUND(per_user,4) AS night_orders_per_user,
       ROUND(100.0*(per_user/(SELECT per_user FROM g WHERE experiment_group='control')-1),2) AS lift_pct
FROM g ORDER BY experiment_group;
