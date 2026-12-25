"""One definition per metric, shared by the dashboard and the ask-the-data box.
Pure pandas so it can be tested against the SQL answers (tests/test_numbers.py)."""
from pathlib import Path
import numpy as np
import pandas as pd

CLEAN = Path(__file__).resolve().parents[1] / "data" / "clean"


def load_orders():
    o = pd.read_csv(CLEAN / "orders_clean.csv.gz")
    o["period"] = np.where(o.is_night == 1, "Night", "Day")
    return o


METRICS = {  # label -> (function of an order frame, format)
    "Delivered orders": (lambda d: len(d), "{:,.0f}"),
    "GMV (Rs)": (lambda d: d.gmv.sum(), "{:,.0f}"),
    "Net GMV after refunds (Rs)": (lambda d: d.gmv.sum() - d.refund_amt.sum(), "{:,.0f}"),
    "Net revenue (Rs)": (lambda d: d.net_revenue.sum(), "{:,.0f}"),
    "AOV (Rs)": (lambda d: d.gmv.mean(), "{:,.1f}"),
    "Margin per order (Rs)": (lambda d: d.contribution.mean(), "{:,.2f}"),
    "Total contribution (Rs)": (lambda d: d.contribution.sum(), "{:,.0f}"),
    "Repeat rate (%)": (lambda d: 100 * (d.customer_id.value_counts() >= 2).mean(), "{:.1f}"),
    "On-time (%)": (lambda d: 100 * d.on_time.mean(), "{:.1f}"),
    "Refund rate (%)": (lambda d: 100 * d.refund_amt.sum() / d.gmv.sum(), "{:.2f}"),
}

DIMENSIONS = {"City": "city", "Hour band": "hour_band", "Week": "week", "Experiment group": "experiment_group",
              "Store": "store_id", "Hour": "hour", "Night vs day": "period", "Date": "order_date"}


def value(d, metric):
    if len(d) == 0:
        return np.nan
    return METRICS[metric][0](d)


def fmt(metric, v):
    return "n/a" if pd.isna(v) else METRICS[metric][1].format(v)


def by(d, dim, metrics):
    col = DIMENSIONS[dim]
    rows = [{dim: k, **{m: value(g, m) for m in metrics}} for k, g in d.groupby(col, sort=True)]
    return pd.DataFrame(rows, columns=[dim] + list(metrics))


def waterfall(d):
    """Per-order margin build-up: GMV -> discount -> goods margin -> fee -> costs."""
    if len(d) == 0:
        return pd.DataFrame(columns=["Step", "Rs per order"])
    steps = [("1. GMV", d.gmv.mean()), ("2. Discount", -d.discount.mean()),
             ("3. Cost of goods (78%)", -(d.gmv - d.discount - (d.net_revenue - d.delivery_fee)).mean()),
             ("4. Delivery fee", d.delivery_fee.mean()), ("= Net revenue", d.net_revenue.mean()),
             ("5. Rider", -d.rider_cost.mean()), ("6. Packaging", -d.packaging_cost.mean()),
             ("7. Night store", -d.store_cost_alloc.mean()), ("= Contribution", d.contribution.mean())]
    return pd.DataFrame(steps, columns=["Step", "Rs per order"])
