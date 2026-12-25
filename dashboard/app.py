"""Zippto Night Owl dashboard.  Run: streamlit run dashboard/app.py"""
import sys
from pathlib import Path
import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import ask
import metrics as M

OUT = ROOT / "outputs"
BLUE, ORANGE, AQUA = "#257de0", "#f47230", "#00b894"
st.set_page_config(page_title="Zippto Night Owl", page_icon="🦉", layout="wide")


@st.cache_resource  # one shared read-only copy; avoids duplicating 300k rows on every interaction
def orders():
    return M.load_orders()


@st.cache_data
def csv(name):
    return pd.read_csv(OUT / name)


o = orders()

# ---------------- filters ----------------
st.sidebar.title("🦉 Filters")
cities = st.sidebar.multiselect("City", sorted(o.city.unique()), default=sorted(o.city.unique()))
bands = sorted(o.hour_band.unique())
band = st.sidebar.multiselect("Hour band", bands, default=bands)
weeks = st.sidebar.slider("Week (launch = week 9)", 1, 16, (9, 16))
groups = st.sidebar.multiselect("Experiment group", ["control", "free_delivery"], default=["control", "free_delivery"])
st.sidebar.caption("Night = 00:00-04:00 IST. Delivered orders only, cleaned. Margin includes night store cost "
                   "spread over each store's night orders.")
f = o[o.city.isin(cities) & o.hour_band.isin(band) & o.week.between(*weeks) & o.experiment_group.isin(groups)]

st.title("Zippto Night Owl: are late-night orders making money?")
st.info("**Decision:** stop free night delivery; keep nights in Bengaluru and Mumbai with the Rs 25 fee; "
        "Mumbai is on probation; close nights in Gurugram and Hyderabad unless a 2-store test keeps about 83-89% of demand.")

if f.empty:
    st.warning("No orders match these filters. Widen a filter in the sidebar.")
    st.stop()

tabs = st.tabs(["Overview", "Drill-down", "Unit economics", "Experiment", "What-if", "Forecast", "Ask the data", "Data quality"])

# ---------------- overview ----------------
with tabs[0]:
    head = ["Delivered orders", "GMV (Rs)", "AOV (Rs)", "Margin per order (Rs)", "Repeat rate (%)", "On-time (%)"]
    for col, m in zip(st.columns(6), head):
        col.metric(m, M.fmt(m, M.value(f, m)))
    st.caption("Repeat rate = share of customers in the current selection with 2+ orders in it. "
               "Night is promised in 15 minutes and day in 10, so on-time % is not like-for-like.")
    a, b = st.columns(2)
    metric = a.selectbox("Metric", list(M.METRICS), index=3)
    split = b.selectbox("Split by", ["Night vs day", "City", "Experiment group"])
    col = M.DIMENSIONS[split]
    trend = pd.DataFrame([{"Week": w, split: str(k), metric: M.value(g, metric)} for (w, k), g in f.groupby(["week", col])])
    st.subheader(f"{metric} by week")
    st.line_chart(trend, x="Week", y=metric, color=split)
    dim = st.selectbox("Breakdown table", ["City", "Hour band", "Week", "Experiment group", "Night vs day"])
    table = M.by(f, dim, head)
    st.dataframe(table, hide_index=True, width="stretch")
    st.download_button("Download this table (CSV)", table.to_csv(index=False), "breakdown.csv")

# ---------------- drill-down ----------------
with tabs[1]:
    st.caption("City → store → day → individual orders. Sidebar filters apply at every level.")
    cols = ["Delivered orders", "GMV (Rs)", "AOV (Rs)", "Margin per order (Rs)", "Total contribution (Rs)", "On-time (%)"]
    st.subheader("1. Cities")
    st.dataframe(M.by(f, "City", cols), hide_index=True, width="stretch")
    city = st.selectbox("Open city", sorted(f.city.unique()))
    fc = f[f.city == city]
    st.subheader(f"2. Stores in {city}")
    st.dataframe(M.by(fc, "Store", cols), hide_index=True, width="stretch")
    store = st.selectbox("Open store", sorted(fc.store_id.unique()))
    fs = fc[fc.store_id == store]
    st.subheader(f"3. {store} day by day")
    daily = M.by(fs, "Date", cols)
    st.bar_chart(daily, x="Date", y="Total contribution (Rs)", color=BLUE)
    day = st.selectbox("Open date", sorted(fs.order_date.unique(), reverse=True))
    st.subheader(f"4. Orders at {store} on {day}")
    st.dataframe(fs[fs.order_date == day].sort_values("created_ist")[
        ["order_id", "created_ist", "customer_id", "experiment_group", "gmv", "discount", "delivery_fee",
         "refund_amt", "delivered_minutes", "on_time", "rider_cost", "store_cost_alloc", "contribution"]],
        hide_index=True, width="stretch")

# ---------------- unit economics ----------------
with tabs[2]:
    a, b = st.columns(2)
    for col, (label, flag) in zip([a, b], [("Night", 1), ("Day", 0)]):
        col.subheader(f"{label}: margin build-up per order")
        w = M.waterfall(f[f.is_night == flag])
        if w.empty:
            col.info(f"No {label.lower()} orders in this selection.")
        else:
            col.dataframe(w.round(2), hide_index=True, width="stretch")
    st.subheader("Contribution per order by city and hour band (Rs)")
    pivot = f.pivot_table(index="hour_band", columns="city", values="contribution", aggfunc="mean").round(1)
    st.dataframe(pivot, width="stretch")
    st.subheader("Night store P&L since launch (actual)")
    st.dataframe(csv("store_night_pnl.csv").query("city in @cities").round(1), hide_index=True, width="stretch")

# ---------------- experiment ----------------
with tabs[3]:
    st.caption("Intention-to-treat on all 42,000 assigned users over the 8 weeks since launch. "
               "These results are fixed and do not follow the sidebar filters.")
    e = csv("experiment_effects.csv")
    st.dataframe(e[["metric", "control", "free_delivery", "diff", "ci_low", "ci_high", "lift", "p_value"]].round(4),
                 hide_index=True, width="stretch")
    wk = csv("experiment_weekly.csv")
    st.subheader("Novelty check: lift in night orders per user (%), with 95% interval")
    lift = wk[["week", "lift", "lift_low", "lift_high"]].copy()
    lift.columns = ["Week", "Lift", "95% low", "95% high"]
    lift[["Lift", "95% low", "95% high"]] *= 100
    st.line_chart(lift, x="Week", y=["95% low", "Lift", "95% high"], color=["#9dc8f7", BLUE, "#9dc8f7"])
    st.subheader("Randomisation checks")
    st.dataframe(csv("experiment_balance.csv").round(4), hide_index=True, width="stretch")
    st.subheader("Do night users order more in the day? (difference-in-differences)")
    st.dataframe(csv("habit_did.csv").round(3), hide_index=True, width="stretch")

# ---------------- what-if ----------------
with tabs[4]:
    st.caption("Weekly night P&L from steady-state demand (weeks 13-16, Rs 25 fee for everyone). With the default "
               "settings and 4 stores in Bengaluru and Mumbai only, it reproduces memo scenario D. Moving margin, "
               "rider or store cost is assumed not to change demand.")
    cb = csv("city_breakeven.csv").set_index("city")
    base = o[(o.post_launch == 1) & (o.is_night == 1) & (o.week >= 13)]
    a, b, c = st.columns(3)
    fee = a.slider("Night delivery fee (Rs)", 0, 50, 25, 5)
    margin = b.slider("Goods margin (%)", 18, 30, 22)
    rider = c.slider("Night rider cost per order (Rs)", 34, 70, 58)
    rent = a.slider("Store cost per night (Rs)", 1200, 3000, 2300, 100)
    keep = b.slider("Demand kept after cutting to 2 stores (%)", 40, 100, 90, 5)
    fee_effect = c.slider("Order change if fee differs from Rs 25 (% per Rs 25 cheaper)", 0, 30, 0)
    st.caption("The experiment measured only Rs 0 vs Rs 25, and the Rs 0 lift faded to zero by week 8, "
               "so the default demand response is 0%. Fees above Rs 25 are untested.")
    basket = (base.gmv - base.discount).mean()
    rows = []
    for city in ["Bengaluru", "Mumbai", "Gurugram", "Hyderabad"]:
        n = st.radio(f"Night stores in {city}", [0, 2, 4], index=2 if city in ("Bengaluru", "Mumbai") else 0,
                     horizontal=True)
        per = cb.margin_per_order[city] + (margin - 22) / 100 * basket + (fee - 25) - (rider - 58)
        demand = cb.fee_orders_per_store_night[city] * 7 * 4 * (1 + fee_effect / 100 * (25 - fee) / 25)
        demand *= {0: 0, 2: keep / 100, 4: 1}[n]
        rows.append({"City": city, "Night stores": n, "Orders/week": demand, "Margin per order before store": per,
                     "Variable margin": demand * per, "Store cost": n * 7 * rent,
                     "Contribution/week": demand * per - n * 7 * rent})
    r = pd.DataFrame(rows)
    orders_wk = r["Orders/week"].sum()
    per = r["Variable margin"].sum() / orders_wk if orders_wk else 0
    x, y, z = st.columns(3)
    x.metric("Margin per order before store cost", f"Rs {per:,.1f}")
    y.metric("Night contribution per week", f"Rs {r['Contribution/week'].sum():,.0f}")
    z.metric("Annualised", f"Rs {r['Contribution/week'].sum() * 52 / 1e5:,.1f} lakh")
    st.dataframe(r.round(0), hide_index=True, width="stretch")
    st.subheader("Scenarios used in the memo")
    st.dataframe(csv("scenarios.csv").round(0), hide_index=True, width="stretch")

# ---------------- forecast ----------------
with tabs[5]:
    st.caption("4-week night demand forecast (23 Nov - 20 Dec 2026). Poisson regression on city, weekday and a "
               "decaying week term; chosen on a 14-day holdout.")
    fc = csv("forecast_4w.csv")
    pick = st.selectbox("Forecast city", ["All selected"] + sorted(o.city.unique()))
    fc = fc[fc.city.isin(cities)] if pick == "All selected" else fc[fc.city == pick]
    day = fc.groupby("date", as_index=False)[["forecast", "forecast_fee_for_all"]].sum()
    day.columns = ["Date", "As run today", "Rs 25 fee for all"]
    st.line_chart(day, x="Date", y=["As run today", "Rs 25 fee for all"], color=[BLUE, ORANGE])
    st.dataframe(fc.round(1), hide_index=True, width="stretch")
    st.subheader("Hour split for rostering")
    st.bar_chart(csv("forecast_hour_shares.csv"), x="hour", y="share", color=AQUA)
    st.subheader("Holdout accuracy")
    st.dataframe(csv("forecast_backtest.csv").round(3), hide_index=True, width="stretch")

# ---------------- ask ----------------
with tabs[6]:
    st.caption("Rule-based, not an LLM: it can only filter and aggregate the cleaned orders, and it shows how it "
               "read your question. It ignores the sidebar filters.")
    st.markdown("Try: " + " · ".join(f"*{x}*" for x in ask.EXAMPLES))
    q = st.text_input("Your question", ask.EXAMPLES[0])
    if q:
        spec, res, n = ask.answer(o, q)
        if spec is None:
            st.warning("I could not find a metric in that question. Try orders, GMV, AOV, margin, on-time, refund or repeat.")
        else:
            st.markdown("Read as: " + ask.describe(spec))
            if spec["dimension"]:
                st.dataframe(res, hide_index=True, width="stretch")
                if len(res):
                    st.bar_chart(res, x=spec["dimension"], y=spec["metric"], color=BLUE)
            else:
                st.metric(spec["metric"], M.fmt(spec["metric"], res))
                if n == 0:
                    st.info("No orders match. Night delivery only started in week 9.")
            st.caption(f"Based on {n:,} delivered orders.")

# ---------------- data quality ----------------
with tabs[7]:
    st.subheader("Row waterfall: raw file to analysis table")
    st.dataframe(csv("dq_waterfall.csv"), hide_index=True, width="stretch")
    st.subheader("City spellings mapped")
    st.dataframe(csv("dq_city_spellings.csv"), hide_index=True, width="stretch")
