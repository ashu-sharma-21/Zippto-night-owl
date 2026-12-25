-- 02_model.sql  one row per DELIVERED order with every economic component.
-- :params come from data/raw/cost_sheet.json and cost_rider_by_hour.csv (loaded into tables).

DROP TABLE IF EXISTS orders_base;
CREATE TABLE orders_base AS
SELECT
    o.order_id, o.customer_id, o.store_id, o.rider_id, o.city, o.created_ist,
    date(o.created_ist)                              AS order_date,
    CAST(strftime('%H', o.created_ist) AS INTEGER)   AS hour,
    CASE WHEN CAST(strftime('%H', o.created_ist) AS INTEGER) < 4 THEN 1 ELSE 0 END AS is_night,
    CASE WHEN o.created_ist >= '2026-09-28 00:00:00' THEN 1 ELSE 0 END AS post_launch,
    CAST((julianday(date(o.created_ist)) - julianday('2026-08-03'))/7 AS INTEGER) + 1 AS week,
    e.experiment_group,
    o.gmv, o.discount, o.delivery_fee, o.promo_code, o.promised_minutes, o.delivered_minutes,
    CASE WHEN o.delivered_minutes <= o.promised_minutes THEN 1 ELSE 0 END AS on_time,
    COALESCE(r.refund_amt, 0)                        AS refund_amt
FROM stg_notest o
LEFT JOIN refunds r      ON r.order_id = o.order_id
LEFT JOIN experiment e   ON e.customer_id = o.customer_id
WHERE o.status = 'DELIVERED';

-- Night store cost: every night-enabled store, every night since launch, orders or not.
DROP TABLE IF EXISTS store_nights;
CREATE TABLE store_nights AS
WITH RECURSIVE d(n) AS (
    SELECT date('2026-09-28')
    UNION ALL SELECT date(n,'+1 day') FROM d WHERE n < (SELECT MAX(order_date) FROM orders_base))
SELECT s.store_id, s.city, d.n AS night_date, p.night_store_cost AS store_cost,
       (SELECT COUNT(*) FROM orders_base o
         WHERE o.store_id=s.store_id AND o.order_date=d.n AND o.is_night=1) AS n_orders
FROM stores s CROSS JOIN d CROSS JOIN params p
WHERE lower(s.night_enabled)='true';

DROP TABLE IF EXISTS orders_clean;
CREATE TABLE orders_clean AS
SELECT b.*,
    CASE WHEN b.hour<2 THEN '00-02 Late night' WHEN b.hour<4 THEN '02-04 Deep night'
         WHEN b.hour<12 THEN '06-12 Morning'   WHEN b.hour<17 THEN '12-17 Afternoon'
         WHEN b.hour<22 THEN '17-22 Evening'   ELSE '22-24 Pre-midnight' END AS hour_band,
    p.margin_rate * (b.gmv - b.discount)        AS goods_margin,
    p.margin_rate * (b.gmv - b.discount) + b.delivery_fee AS net_revenue,
    rc.rider_cost_per_order                     AS rider_cost,
    p.packaging                                 AS packaging_cost,
    CASE WHEN b.is_night=1 AND b.post_launch=1
         THEN (SELECT SUM(store_cost) FROM store_nights s WHERE s.store_id=b.store_id)
              / (SELECT SUM(n_orders) FROM store_nights s WHERE s.store_id=b.store_id)
         ELSE 0 END                             AS store_cost_alloc
FROM orders_base b
CROSS JOIN params p
JOIN rider_cost rc ON rc.hour = b.hour;

-- Note on allocation: each night store's full cost (idle nights included) is spread over that
-- store's night orders, so store, city and company totals all reconcile to store_nights.
ALTER TABLE orders_clean ADD COLUMN contribution REAL;
UPDATE orders_clean SET contribution = net_revenue - rider_cost - packaging_cost - store_cost_alloc;
