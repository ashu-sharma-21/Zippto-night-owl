"""Independent check: recompute the 12 answers from the RAW files with pandas only (no SQL, no pipeline
output) and compare with outputs/answers.json.  Run: python tests/test_numbers.py"""
import json, sys
from pathlib import Path
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]; RAW = ROOT / "data/raw"
sys.path.insert(0, str(ROOT / "src"))
A = {k: v["rows"] for k, v in json.loads((ROOT / "outputs/answers.json").read_text()).items()}

raw = pd.read_csv(RAW / "orders.csv", dtype={"created_at": str})
utc = raw.created_at.str.contains("Z")
o = raw.copy()
o["ts"] = pd.to_datetime(o.created_at, utc=True, format="mixed").dt.tz_localize(None)
o.loc[utc, "ts"] += pd.Timedelta("5h30min")
o["city"] = o.city.str.strip().str.lower().replace({"bombay": "mumbai", "bangalore": "bengaluru", "blr": "bengaluru",
                                                    "gurgaon": "gurugram", "hyd": "hyderabad"}).str.title()
clean = o.drop_duplicates(["order_id", "customer_id", "store_id", "city", "ts", "status", "gmv"])
dups = len(o) - len(clean)
clean = clean[clean.customer_id != "C_TEST_QA"]
d = clean[clean.status == "DELIVERED"].copy()
ref = clean[clean.status == "REFUNDED"]
d["refund"] = d.order_id.map(pd.Series(-ref.gmv.values, index=ref.order_id.str[:-2])).fillna(0)
d["night"] = d.ts.dt.hour < 4
post = d[d.ts >= "2026-09-28"].copy()
n, dy = post[post.night], post[~post.night]
rider = pd.read_csv(RAW / "cost_rider_by_hour.csv").set_index("hour").rider_cost_per_order
cm = lambda x: 0.22 * (x.gmv - x.discount) + x.delivery_fee - x.ts.dt.hour.map(rider) - 7
nights = len(pd.date_range("2026-09-28", post.ts.max().normalize()))
stores = pd.read_csv(RAW / "stores.csv")
night_stores = stores[stores.night_enabled]
city_cm = {c: (cm(g).sum() - (night_stores.city == c).sum() * nights * 2300) / len(g) for c, g in n.groupby("city")}
ex = pd.read_csv(RAW / "experiment_assignment.csv")
per = ex.assign(n=ex.customer_id.map(n.customer_id.value_counts()).fillna(0)).groupby("experiment_group").n.mean()
rep = n.customer_id.value_counts()

checks = [
    ("Q1", len(d), A["Q1"][0]["delivered_orders"]),
    *[("Q2 " + r["city"], (post[post.city == r["city"]].gmv - post[post.city == r["city"]].refund).sum(), r["net_gmv"]) for r in A["Q2"]],
    ("Q3", 100 * len(n) / len(post), A["Q3"][0]["night_share_pct"]),
    ("Q4 night", n.gmv.mean(), A["Q4"][0]["aov"]), ("Q4 day", dy.gmv.mean(), A["Q4"][1]["aov"]),
    ("Q5 night", 100 * (n.delivered_minutes <= n.promised_minutes).mean(), A["Q5"][0]["on_time_pct"]),
    ("Q5 day", 100 * (dy.delivered_minutes <= dy.promised_minutes).mean(), A["Q5"][1]["on_time_pct"]),
    ("Q6 night", (cm(n).sum() - len(night_stores) * nights * 2300) / len(n), A["Q6"][0]["cm_per_order"]),
    ("Q6 day", cm(dy).mean(), A["Q6"][1]["cm_per_order"]),
    ("Q7", min(city_cm.values()), A["Q7"][0]["cm_per_night_order"]),
    ("Q8", 100 * (rep >= 2).mean(), A["Q8"][0]["night_repeat_pct"]),
    ("Q9 night", 100 * n.refund.sum() / n.gmv.sum(), A["Q9"][0]["refund_rate_pct"]),
    ("Q9 day", 100 * dy.refund.sum() / dy.gmv.sum(), A["Q9"][1]["refund_rate_pct"]),
    ("Q10", dups, A["Q10"][0]["duplicate_rows_removed"]),
    ("Q11", int(utc.sum()), A["Q11"][0]["utc_rows"]),
    ("Q12 control", per["control"], A["Q12"][0]["night_orders_per_user"]),
    ("Q12 free", per["free_delivery"], A["Q12"][1]["night_orders_per_user"]),
]
bad = 0
for name, a, b in checks:
    ok = abs(a - b) <= 0.0051 + 1e-9 * abs(b); bad += not ok
    print(f"{'ok  ' if ok else 'FAIL'} {name:14s} pandas={a:,.4f}  sql={b:,.4f}")
assert min(city_cm, key=city_cm.get) == A["Q7"][0]["city"]

import ask, metrics as M
m = M.load_orders()
for q, col, want in [("margin per order at night", None, A["Q6"][0]["cm_per_order"]),
                     ("AOV during the day", None, A["Q4"][1]["aov"]),
                     ("repeat rate at night", None, A["Q8"][0]["night_repeat_pct"])]:
    got = ask.answer(m, q)[1]; ok = abs(got - want) < 0.01; bad += not ok
    print(f"{'ok  ' if ok else 'FAIL'} dashboard: {q} = {got:,.2f}")
print("ALL CHECKS PASSED" if not bad else f"{bad} FAILED"); sys.exit(bad > 0)
