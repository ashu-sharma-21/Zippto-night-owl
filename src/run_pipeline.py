"""Raw CSVs -> SQLite -> cleaned tables, data-quality log and the 12 answers.
Usage: python src/run_pipeline.py [raw_dir]   (default data/raw)"""
import csv, json, re, sqlite3, sys
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RAW = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "data" / "raw"
OUT = ROOT / "outputs"; CLEAN = ROOT / "data" / "clean"; DB = ROOT / "data" / "zippto.db"

def load(con, name, path):
    pd.read_csv(path, dtype=str, keep_default_na=False).to_sql(name, con, index=False, if_exists="replace")

def one(con, q):
    return con.execute(q).fetchone()[0]

def main():
    OUT.mkdir(exist_ok=True); CLEAN.mkdir(parents=True, exist_ok=True)
    DB.unlink(missing_ok=True)
    con = sqlite3.connect(DB)
    load(con, "raw_orders", RAW / "orders.csv")
    load(con, "stores", RAW / "stores.csv")
    load(con, "experiment", RAW / "experiment_assignment.csv")
    cost = json.loads((RAW / "cost_sheet.json").read_text())
    con.execute("CREATE TABLE params(margin_rate REAL, packaging REAL, night_store_cost REAL)")
    con.execute("INSERT INTO params VALUES (?,?,?)", (cost["gross_margin_on_goods"],
                cost["packaging_cost_per_order"], cost["night_store_cost_per_store_per_night_inr"]))
    pd.read_csv(RAW / "cost_rider_by_hour.csv").to_sql("rider_cost", con, index=False)
    con.execute("CREATE UNIQUE INDEX ix_exp ON experiment(customer_id)")

    con.executescript((ROOT / "sql/01_clean.sql").read_text())
    sql2 = (ROOT / "sql/02_model.sql").read_text()
    # indexes make the correlated store-night lookups fast
    sql2 = sql2.replace("-- Night store cost:", "CREATE INDEX ix_ob ON orders_base(store_id, order_date, is_night);\n-- Night store cost:")
    sql2 = sql2.replace("DROP TABLE IF EXISTS orders_clean;", "CREATE INDEX ix_sn ON store_nights(store_id);\nDROP TABLE IF EXISTS orders_clean;")
    con.executescript(sql2)
    con.commit()

    # ---- data-quality waterfall ----
    n_raw = one(con, "SELECT COUNT(*) FROM raw_orders")
    n_dd = one(con, "SELECT COUNT(*) FROM stg_dedup")
    n_nt = one(con, "SELECT COUNT(*) FROM stg_notest")
    n_ref = one(con, "SELECT COUNT(*) FROM stg_notest WHERE status='REFUNDED'")
    n_can = one(con, "SELECT COUNT(*) FROM stg_notest WHERE status='CANCELLED'")
    n_fin = one(con, "SELECT COUNT(*) FROM orders_clean")
    water = [("Raw rows", n_raw, n_raw), ("Remove duplicate rows", n_raw, n_dd),
             ("Remove test orders", n_dd, n_nt), ("Move refund rows onto parent order", n_nt, n_nt - n_ref),
             ("Exclude cancelled orders", n_nt - n_ref, n_nt - n_ref - n_can)]
    assert water[-1][2] == n_fin, "waterfall does not reconcile"
    pd.DataFrame(water, columns=["step", "rows_before", "rows_after"]).assign(
        rows_affected=lambda d: d.rows_before - d.rows_after).to_csv(OUT / "dq_waterfall.csv", index=False)

    checks = {
      "rows_utc_stamped_raw": "SELECT COUNT(*) FROM stg_orders WHERE created_at_raw LIKE '%Z'",
      "rows_utc_date_or_night_flag_would_be_wrong": "SELECT COUNT(*) FROM stg_orders WHERE created_at_raw LIKE '%Z' AND (CAST(substr(created_at_raw,12,2) AS INT)<4) <> (CAST(strftime('%H',created_ist) AS INT)<4)",
      "rows_non_canonical_city": "SELECT COUNT(*) FROM stg_orders WHERE city_raw <> city",
      "distinct_city_spellings": "SELECT COUNT(DISTINCT city_raw) FROM stg_orders",
      "rows_unmapped_city": "SELECT COUNT(*) FROM stg_orders WHERE city IS NULL",
      "duplicate_rows": "SELECT (SELECT COUNT(*) FROM stg_orders)-(SELECT COUNT(*) FROM stg_dedup)",
      "duplicate_groups_with_conflicting_values": "SELECT COUNT(*) FROM (SELECT order_id,status FROM stg_orders GROUP BY 1,2 HAVING COUNT(DISTINCT customer_id||store_id||city||created_ist||gmv||discount||delivery_fee)>1)",
      "exact_duplicate_surplus_rows": "SELECT COALESCE(SUM(c-1),0) FROM (SELECT COUNT(*) c FROM raw_orders GROUP BY order_id,customer_id,store_id,rider_id,city,created_at,source_system,status,gmv,discount,delivery_fee,promo_code,promised_minutes,delivered_minutes,is_test HAVING c>1)",
      "test_rows_raw": "SELECT COUNT(*) FROM stg_orders WHERE is_test=1",
      "test_rows_after_dedup": "SELECT COUNT(*) FROM stg_dedup WHERE is_test=1",
      "refund_rows": "SELECT COUNT(*) FROM stg_notest WHERE status='REFUNDED'",
      "refunds_without_delivered_parent": "SELECT COUNT(*) FROM refunds r LEFT JOIN orders_clean o USING(order_id) WHERE o.order_id IS NULL",
      "refunds_larger_than_order": "SELECT COUNT(*) FROM orders_clean WHERE refund_amt > gmv+0.01",
      "refunds_stamped_in_other_day_night_bucket": "SELECT COUNT(*) FROM refunds r JOIN orders_clean o USING(order_id) WHERE (CAST(strftime('%H',r.refunded_ist) AS INT)<4) <> o.is_night",
      "cancelled_rows": "SELECT COUNT(*) FROM stg_notest WHERE status='CANCELLED'",
      "delivered_rows_missing_minutes": "SELECT COUNT(*) FROM orders_clean WHERE delivered_minutes IS NULL",
      "orders_without_experiment_group": "SELECT COUNT(*) FROM orders_clean WHERE experiment_group IS NULL",
      "night_orders_from_non_night_store": "SELECT COUNT(*) FROM orders_clean o JOIN stores s USING(store_id) WHERE o.is_night=1 AND lower(s.night_enabled)='false'",
      "night_orders_before_launch": "SELECT COUNT(*) FROM orders_clean WHERE is_night=1 AND post_launch=0",
    }
    dq = {k: one(con, q) for k, q in checks.items()}
    (OUT / "dq_checks.json").write_text(json.dumps(dq, indent=2))
    spell = pd.read_sql("SELECT city, '['||city_raw||']' AS raw_spelling, COUNT(*) AS rows FROM stg_orders GROUP BY 1,2 ORDER BY 1,3 DESC", con)
    spell.to_csv(OUT / "dq_city_spellings.csv", index=False)

    # ---- the 12 answers ----
    text = (ROOT / "sql/03_questions.sql").read_text()
    answers = {}
    for block in re.split(r"(?m)^-- (?=Q\d+ )", text)[1:]:
        head, q = block.split("\n", 1)
        qn = head.split()[0]
        answers[qn] = {"title": head[len(qn)+1:], "sql": q.strip(), "rows": pd.read_sql(q, con).to_dict("records")}
    (OUT / "answers.json").write_text(json.dumps(answers, indent=2))

    cols = ["order_id","customer_id","store_id","city","created_ist","order_date","week","hour","hour_band",
            "is_night","post_launch","experiment_group","gmv","discount","delivery_fee","promo_code",
            "on_time","delivered_minutes","refund_amt","net_revenue","rider_cost","packaging_cost",
            "store_cost_alloc","contribution"]
    o = pd.read_sql(f"SELECT {','.join(cols)} FROM orders_clean", con)
    o.to_csv(CLEAN / "orders_clean.csv.gz", index=False, compression={"method": "gzip", "mtime": 0}, float_format="%.4f")
    pd.read_sql("SELECT * FROM store_nights", con).to_csv(CLEAN / "store_nights.csv", index=False)
    pd.read_sql("SELECT * FROM experiment", con).to_csv(CLEAN / "experiment.csv.gz", index=False, compression={"method": "gzip", "mtime": 0})
    con.close()
    print(json.dumps(dq, indent=2))
    for k, v in answers.items():
        print(k, v["rows"])

if __name__ == "__main__":
    main()
