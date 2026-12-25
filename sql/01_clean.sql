-- 01_clean.sql  (SQLite)  raw_orders -> orders_clean
-- Every step is a separate, countable transformation. Row counts are logged by src/run_pipeline.py.

-- Step A: standardise city spellings and put every timestamp on one clock (IST).
--   app rows        : 'YYYY-MM-DD HH:MM:SS'   already IST
--   legacy_pos rows : 'YYYY-MM-DDTHH:MM:SSZ'  UTC, so add 5h30m
DROP TABLE IF EXISTS stg_orders;
CREATE TABLE stg_orders AS
SELECT
    r.rowid AS raw_row,
    order_id, customer_id, store_id, rider_id,
    city AS city_raw,
    CASE lower(trim(city))
        WHEN 'bengaluru' THEN 'Bengaluru' WHEN 'bangalore' THEN 'Bengaluru' WHEN 'blr' THEN 'Bengaluru'
        WHEN 'mumbai'    THEN 'Mumbai'    WHEN 'bombay'    THEN 'Mumbai'
        WHEN 'gurugram'  THEN 'Gurugram'  WHEN 'gurgaon'   THEN 'Gurugram'
        WHEN 'hyderabad' THEN 'Hyderabad' WHEN 'hyd'       THEN 'Hyderabad'
    END AS city,
    created_at AS created_at_raw,
    CASE WHEN created_at LIKE '%Z'
         THEN datetime(replace(replace(created_at,'T',' '),'Z',''), '+330 minutes')
         ELSE datetime(created_at) END AS created_ist,
    source_system, status,
    CAST(gmv AS REAL) AS gmv, CAST(discount AS REAL) AS discount, CAST(delivery_fee AS REAL) AS delivery_fee,
    NULLIF(promo_code,'') AS promo_code,
    CAST(promised_minutes AS INTEGER) AS promised_minutes,
    CAST(NULLIF(delivered_minutes,'') AS REAL) AS delivered_minutes,
    CASE WHEN lower(is_test)='true' THEN 1 ELSE 0 END AS is_test
FROM raw_orders r;

-- Step B: remove duplicates. The same order was re-sent by the second system, often with a
-- different city spelling and a UTC stamp, so duplicates only become visible AFTER step A.
-- Key = (order_id, status): a refund carries its own '-R' id and status REFUNDED.
DROP TABLE IF EXISTS stg_dedup;
CREATE TABLE stg_dedup AS
SELECT * FROM (
    SELECT s.*, ROW_NUMBER() OVER (
        PARTITION BY order_id, status
        ORDER BY CASE source_system WHEN 'app' THEN 0 ELSE 1 END, raw_row) AS rn
    FROM stg_orders s)
WHERE rn = 1;

-- Step C: remove test orders (flag, customer C_TEST_QA and 'T' id prefix agree 1:1).
DROP TABLE IF EXISTS stg_notest;
CREATE TABLE stg_notest AS SELECT * FROM stg_dedup WHERE is_test = 0;

-- Step D: fold refund rows onto their parent order. A refund is stamped 6 hours AFTER the order,
-- so bucketing it by its own timestamp moves night refunds into the day. Use the parent's time.
DROP TABLE IF EXISTS refunds;
CREATE TABLE refunds AS
SELECT substr(order_id, 1, length(order_id)-2) AS order_id, -SUM(gmv) AS refund_amt,
       MIN(created_ist) AS refunded_ist
FROM stg_notest WHERE status = 'REFUNDED'
GROUP BY 1;
CREATE UNIQUE INDEX ix_ref ON refunds(order_id);
