"""Experiment readout, habit test, scenarios, sensitivity and forecast.
Run after run_pipeline.py. Writes CSV/JSON into outputs/."""
import json
from pathlib import Path
import numpy as np
import pandas as pd
import statsmodels.api as sm
import statsmodels.formula.api as smf
from scipy import stats

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "outputs"; CLEAN = ROOT / "data/clean"; RAW = ROOT / "data/raw"
TRT, CTL = "free_delivery", "control"
NIGHTS_PER_WEEK = 7


def load():
    o = pd.read_csv(CLEAN / "orders_clean.csv.gz")
    o["var_cm"] = o.net_revenue - o.rider_cost - o.packaging_cost  # excludes fixed store cost
    ex = pd.read_csv(CLEAN / "experiment.csv.gz")
    sn = pd.read_csv(CLEAN / "store_nights.csv")
    return o, ex, sn


def user_table(o, ex):
    cust = pd.read_csv(RAW / "customers.csv")
    u = ex.merge(cust, on="customer_id").set_index("customer_id")
    pre, post = o[o.post_launch == 0], o[o.post_launch == 1]
    night, day = post[post.is_night == 1], post[post.is_night == 0]
    for name, d in [("pre", pre), ("night", night), ("day", day), ("all", post)]:
        g = d.groupby("customer_id")
        for col, s in [("orders", g.size()), ("gmv", g.gmv.sum()), ("cm", g.var_cm.sum())]:
            u[f"{name}_{col}"] = s.reindex(u.index).fillna(0)
    u["converted"] = (u.night_orders > 0).astype(float)
    early = night[night.week.isin([9, 10])].groupby("customer_id").size()
    late = night[night.week.isin([15, 16])].groupby("customer_id").size()
    u["early_minus_late"] = early.reindex(u.index).fillna(0) - late.reindex(u.index).fillna(0)
    u["tenure_days"] = (pd.Timestamp("2026-09-28") - pd.to_datetime(u.signup_date)).dt.days
    return u


def diff_means(a, b):
    """treatment a minus control b: diff, 95% CI, Welch p."""
    d = a.mean() - b.mean()
    se = np.sqrt(a.var(ddof=1) / len(a) + b.var(ddof=1) / len(b))
    return d, d - 1.96 * se, d + 1.96 * se, stats.ttest_ind(a, b, equal_var=False).pvalue


def rel_lift_ci(a, b):
    """CI for mean(a)/mean(b)-1 by the delta method on the log ratio."""
    ma, mb = a.mean(), b.mean()
    se = np.sqrt(a.var(ddof=1) / (len(a) * ma**2) + b.var(ddof=1) / (len(b) * mb**2))
    r = np.log(ma / mb)
    return ma / mb - 1, np.exp(r - 1.96 * se) - 1, np.exp(r + 1.96 * se) - 1


def ratio_stats(num, den):
    """user-clustered ratio metric sum(num)/sum(den) and its variance (delta method)."""
    n = len(num); r = num.sum() / den.sum()
    resid = num - r * den
    return r, resid.var(ddof=1) / (n * den.mean() ** 2)


def experiment(u):
    t, c = u[u.experiment_group == TRT], u[u.experiment_group == CTL]
    rows = []
    def add(metric, col, family="primary"):
        d, lo, hi, p = diff_means(t[col], c[col])
        lift, llo, lhi = rel_lift_ci(t[col], c[col]) if c[col].mean() > 0 and t[col].mean() > 0 else (np.nan,) * 3
        rows.append(dict(metric=metric, family=family, control=c[col].mean(), free_delivery=t[col].mean(),
                         diff=d, ci_low=lo, ci_high=hi, lift=lift, lift_low=llo, lift_high=lhi, p_value=p))
    def add_ratio(metric, num, den, family="primary"):
        rt, vt = ratio_stats(t[num], t[den]); rc, vc = ratio_stats(c[num], c[den])
        d, se = rt - rc, np.sqrt(vt + vc)
        rows.append(dict(metric=metric, family=family, control=rc, free_delivery=rt, diff=d,
                         ci_low=d - 1.96 * se, ci_high=d + 1.96 * se, lift=d / rc,
                         lift_low=(d - 1.96 * se) / rc, lift_high=(d + 1.96 * se) / rc,
                         p_value=2 * stats.norm.sf(abs(d / se))))
    add("Night conversion (share of users with 1+ night order)", "converted")
    add("Night orders per assigned user", "night_orders")
    add_ratio("Night AOV (Rs)", "night_gmv", "night_orders")
    add_ratio("Night margin per order before store cost (Rs)", "night_cm", "night_orders")
    add("Night margin per assigned user before store cost (Rs)", "night_cm")
    add("Day orders per assigned user", "day_orders", "secondary")
    add("All orders per assigned user", "all_orders", "secondary")
    add("All-day margin per assigned user before store cost (Rs)", "all_cm", "secondary")
    res = pd.DataFrame(rows)
    # Holm correction across the five primary metrics
    pr = res[res.family == "primary"].sort_values("p_value")
    adj = np.maximum.accumulate(np.minimum(1, pr.p_value.values * np.arange(len(pr), 0, -1)))
    res.loc[pr.index, "p_holm"] = adj
    res.to_csv(OUT / "experiment_effects.csv", index=False)

    # CUPED: remove variance explained by pre-launch behaviour
    cu = []
    for y, x, label in [("night_orders", "pre_orders", "Night orders per user"),
                        ("day_orders", "pre_orders", "Day orders per user"),
                        ("all_cm", "pre_cm", "All-day margin per user")]:
        theta = np.cov(u[x], u[y])[0, 1] / u[x].var()
        adj_y = u[y] - theta * (u[x] - u[x].mean())
        d, lo, hi, p = diff_means(adj_y[u.experiment_group == TRT], adj_y[u.experiment_group == CTL])
        cu.append(dict(metric=label, theta=theta, diff=d, ci_low=lo, ci_high=hi, p_value=p,
                       variance_reduction=1 - adj_y.var() / u[y].var()))
    # Robustness: regression adjustment for every pre-launch covariate, incl. the small tenure imbalance
    X = u.assign(treated=(u.experiment_group == TRT).astype(int))
    for y, label in [("night_orders", "Night orders per user, fully adjusted"),
                     ("night_cm", "Night margin per user, fully adjusted")]:
        m = smf.ols(f"{y} ~ treated + tenure_days + pre_orders + pre_cm + C(city)", X).fit(cov_type="HC1")
        lo, hi = m.conf_int().loc["treated"]
        cu.append(dict(metric=label, theta=np.nan, diff=m.params["treated"], ci_low=lo, ci_high=hi,
                       p_value=m.pvalues["treated"], variance_reduction=np.nan))
    pd.DataFrame(cu).to_csv(OUT / "experiment_cuped.csv", index=False)

    # Randomisation checks
    bal = [dict(check="Sample ratio mismatch (50/50 expected)", control=len(c), free_delivery=len(t), smd=np.nan,
                p_value=stats.chisquare([len(t), len(c)]).pvalue)]
    bal.append(dict(check="City mix (chi-square)", control=np.nan, free_delivery=np.nan, smd=np.nan,
                    p_value=stats.chi2_contingency(pd.crosstab(u.experiment_group, u.city))[1]))
    for label, col in [("Signup tenure (days)", "tenure_days"), ("Pre-launch orders per user", "pre_orders"),
                       ("Pre-launch GMV per user (Rs)", "pre_gmv"), ("Pre-launch margin per user (Rs)", "pre_cm")]:
        sd = np.sqrt((t[col].var() + c[col].var()) / 2)
        bal.append(dict(check=label, control=c[col].mean(), free_delivery=t[col].mean(),
                        smd=(t[col].mean() - c[col].mean()) / sd,
                        p_value=stats.ttest_ind(t[col], c[col], equal_var=False).pvalue))
    pd.DataFrame(bal).to_csv(OUT / "experiment_balance.csv", index=False)

    # Novelty: weekly lift
    return res


def novelty(o, u):
    night = o[(o.post_launch == 1) & (o.is_night == 1)]
    rows = []
    for w in range(9, 17):
        per = night[night.week == w].groupby("customer_id").size().reindex(u.index).fillna(0)
        a, b = per[u.experiment_group == TRT], per[u.experiment_group == CTL]
        d, lo, hi, p = diff_means(a, b); lift, llo, lhi = rel_lift_ci(a, b)
        rows.append(dict(week=w, weeks_since_launch=w - 8, control=b.mean(), free_delivery=a.mean(),
                         lift=lift, lift_low=llo, lift_high=lhi, p_value=p))
    wk = pd.DataFrame(rows)
    wk.to_csv(OUT / "experiment_weekly.csv", index=False)
    slope = smf.wls("lift ~ weeks_since_launch", wk,
                    weights=1 / ((wk.lift_high - wk.lift_low) / 3.92) ** 2).fit()
    t, c = u[u.experiment_group == TRT], u[u.experiment_group == CTL]
    d, lo, hi, p = diff_means(t.early_minus_late, c.early_minus_late)
    late = night[night.week >= 13].groupby("customer_id").size().reindex(u.index).fillna(0)
    lf = rel_lift_ci(late[u.experiment_group == TRT], late[u.experiment_group == CTL])
    l2 = night[night.week >= 15].groupby("customer_id").size().reindex(u.index).fillna(0)
    lf2 = rel_lift_ci(l2[u.experiment_group == TRT], l2[u.experiment_group == CTL])
    return dict(slope_lift_per_week=slope.params.iloc[1], slope_p=slope.pvalues.iloc[1],
                early_minus_late_did=d, did_low=lo, did_high=hi, did_p=p,
                lift_weeks_5_to_8=lf, lift_weeks_7_to_8=lf2)


def segments(o, u):
    rows = []
    u = u.copy()
    u["pre_segment"] = pd.cut(u.pre_orders, [-1, 2, 4, 999], labels=["0-2 pre orders", "3-4 pre orders", "5+ pre orders"])
    for dim in ["city", "pre_segment"]:
        for val, g in u.groupby(dim, observed=True):
            a, b = g[g.experiment_group == TRT], g[g.experiment_group == CTL]
            lift, lo, hi = rel_lift_ci(a.night_orders, b.night_orders)
            d, dlo, dhi, p = diff_means(a.night_cm, b.night_cm)
            rows.append(dict(dimension=dim, segment=val, users=len(g), order_lift=lift, lift_low=lo, lift_high=hi,
                             night_margin_diff_per_user=d, margin_diff_low=dlo, margin_diff_high=dhi))
    pd.DataFrame(rows).to_csv(OUT / "experiment_segments.csv", index=False)
    # formal interaction test so we don't over-read segment noise
    full = smf.ols("night_orders ~ C(experiment_group) * C(city)", u).fit()
    red = smf.ols("night_orders ~ C(experiment_group) + C(city)", u).fit()
    return float(full.compare_f_test(red)[1])


def habit(u):
    """Do night users also order more in the day? Observational (night use is self-selected),
    so compare each user's CHANGE (8 weeks after minus 8 weeks before)."""
    rows = []
    for label, g in [("All users", u), ("Control only (no fee subsidy)", u[u.experiment_group == CTL])]:
        a, b = g[g.converted == 1], g[g.converted == 0]
        d, lo, hi, p = diff_means(a.day_orders - a.pre_orders, b.day_orders - b.pre_orders)
        rows.append(dict(sample=label, night_users=len(a), other_users=len(b),
                         night_users_day_pre=a.pre_orders.mean(), night_users_day_post=a.day_orders.mean(),
                         others_day_pre=b.pre_orders.mean(), others_day_post=b.day_orders.mean(),
                         did=d, ci_low=lo, ci_high=hi, p_value=p))
    pd.DataFrame(rows).to_csv(OUT / "habit_did.csv", index=False)


def retention(o):
    night = o[(o.post_launch == 1) & (o.is_night == 1)]
    first = night.groupby("customer_id").week.min()
    rows = []
    for grp in [CTL, TRT]:
        x = night[night.experiment_group == grp]
        cohort = first[first.index.isin(x.customer_id) & (first <= 10)]  # first night order in weeks 1-2
        for k in range(1, 6):
            act = x[x.customer_id.isin(cohort.index)]
            active = act[act.week - act.customer_id.map(cohort) == k].customer_id.nunique()
            rows.append(dict(group=grp, weeks_after_first=k, cohort=len(cohort), active_share=active / len(cohort)))
    pd.DataFrame(rows).to_csv(OUT / "night_retention.csv", index=False)


def store_pnl(o, sn):
    night = o[(o.post_launch == 1) & (o.is_night == 1)]
    s = sn.groupby(["store_id", "city"]).agg(nights=("night_date", "size"), store_cost=("store_cost", "sum")).reset_index()
    g = night.groupby("store_id").agg(night_orders=("order_id", "size"), var_margin=("var_cm", "sum"))
    s = s.merge(g, on="store_id", how="left").fillna(0)
    s["orders_per_night"] = s.night_orders / s.nights
    s["contribution"] = s.var_margin - s.store_cost
    s["breakeven_orders_per_night"] = 2300 / (s.var_margin / s.night_orders)
    s.to_csv(OUT / "store_night_pnl.csv", index=False)


def scenarios(o, u, sn):
    """Weekly night contribution in steady state: weeks 13-16, after novelty has worn off."""
    late = o[(o.post_launch == 1) & (o.is_night == 1) & (o.week >= 13)]
    users = u.groupby("city").size()
    grp_users = u.groupby(["city", "experiment_group"]).size()
    agg = late.groupby(["city", "experiment_group"]).agg(n=("order_id", "size"), vm=("var_cm", "sum"))
    weeks = 4
    def all_users(city, grp):  # scale one arm to the whole city
        k = users[city] / grp_users[(city, grp)]
        return agg.n[(city, grp)] * k / weeks, agg.vm[(city, grp)] * k / weeks
    stores = sn[["store_id", "city"]].drop_duplicates().groupby("city").size()
    cities = list(users.index)
    def run(name, spec):  # spec: city -> (orders/week, variable margin/week, night stores)
        n = sum(v[0] for v in spec.values()); vm = sum(v[1] for v in spec.values())
        sc = sum(v[2] * 2300 * NIGHTS_PER_WEEK for v in spec.values())
        return dict(scenario=name, night_orders_per_week=n, variable_margin_per_week=vm,
                    store_cost_per_week=sc, contribution_per_week=vm - sc, annualised=(vm - sc) * 52)
    actual = late.var_cm.sum() / weeks
    rows = [dict(scenario="A. As run today (half free)", night_orders_per_week=len(late) / weeks,
                 variable_margin_per_week=actual, store_cost_per_week=16 * 2300 * 7,
                 contribution_per_week=actual - 16 * 2300 * 7, annualised=(actual - 16 * 2300 * 7) * 52)]
    rows.append(run("B. Free delivery for everyone", {c: (*all_users(c, TRT), stores[c]) for c in cities}))
    fee = {c: all_users(c, CTL) for c in cities}
    rows.append(run("C. Rs 25 fee for everyone", {c: (*fee[c], stores[c]) for c in cities}))
    rows.append(run("D. Rs 25 fee, Bengaluru + Mumbai only", {c: (*fee[c], stores[c]) for c in ["Bengaluru", "Mumbai"]}))
    for keep in [1.0, 0.8, 0.6]:
        spec = {c: (*fee[c], stores[c]) for c in ["Bengaluru", "Mumbai"]}
        for c in ["Gurugram", "Hyderabad"]:
            spec[c] = (fee[c][0] * keep, fee[c][1] * keep, 2)
        rows.append(run(f"E. Fee + 2 night stores in Gurugram/Hyderabad ({int(keep*100)}% demand kept)", spec))
    rows.append(dict(scenario="F. Shut night delivery", night_orders_per_week=0, variable_margin_per_week=0,
                     store_cost_per_week=0, contribution_per_week=0, annualised=0))
    pd.DataFrame(rows).to_csv(OUT / "scenarios.csv", index=False)
    city = []
    for c in cities:
        n, vm = fee[c]; per = vm / n
        two = 2 * 2300 * 7
        city.append(dict(city=c, fee_orders_per_store_night=n / 7 / stores[c], margin_per_order=per,
                         breakeven_orders_per_store_night=2300 / per,
                         contribution_per_week_4_stores=vm - stores[c] * 2300 * 7,
                         contribution_per_week_2_stores=vm - two,
                         retention_needed_2_stores=two / vm))
    pd.DataFrame(city).to_csv(OUT / "city_breakeven.csv", index=False)


def decision_robustness(o, u):
    """Does the recommended option still beat shutting down if refunds are charged to margin?"""
    late = o[(o.post_launch == 1) & (o.is_night == 1) & (o.week >= 13) & (o.experiment_group == CTL)]
    rows = []
    for label, share in [("Cost-sheet formula (refunds not in margin)", 0.0),
                         ("Refunds reverse the 22% goods margin", 0.22), ("Refunds are a full cash loss", 1.0)]:
        total = {}
        for c in ["Bengaluru", "Mumbai"]:
            x = late[late.city == c]
            scale = (u.city == c).sum() / ((u.city == c) & (u.experiment_group == CTL)).sum()
            total[c] = (x.var_cm - share * x.refund_amt).sum() * scale / 4 - 4 * 2300 * 7
        rows.append(dict(assumption=label, bengaluru_per_week=total["Bengaluru"], mumbai_per_week=total["Mumbai"],
                         both_per_week=sum(total.values()), both_annualised=sum(total.values()) * 52))
    pd.DataFrame(rows).to_csv(OUT / "decision_robustness.csv", index=False)
    # Sampling uncertainty of the recommended option: user-level normal interval (users are the random unit)
    ci = []
    for name, cities in [("Bengaluru", ["Bengaluru"]), ("Mumbai", ["Mumbai"]), ("Both", ["Bengaluru", "Mumbai"])]:
        est, var = -len(cities) * 4 * 2300 * 7, 0.0
        for c in cities:
            ids = u.index[(u.city == c) & (u.experiment_group == CTL)]
            per = late[late.city == c].groupby("customer_id").var_cm.sum().reindex(ids).fillna(0) / 4
            n_city = (u.city == c).sum()
            est += per.mean() * n_city; var += n_city**2 * per.var(ddof=1) / len(ids)
        ci.append(dict(city=name, per_week=est, low=est - 1.96 * var**0.5, high=est + 1.96 * var**0.5))
    pd.DataFrame(ci).to_csv(OUT / "recommendation_ci.csv", index=False)


def sensitivity(o):
    p = o[o.post_launch == 1]
    out = []
    for label, adj in [
        ("Base: cost-sheet definition", 0 * p.gmv),
        ("Refunds reverse the 22% goods margin", -0.22 * p.refund_amt),
        ("Refunds are a full cash loss", -p.refund_amt),
        ("Goods margin 20% instead of 22%", -0.02 * (p.gmv - p.discount)),
        ("Goods margin 25% instead of 22%", 0.03 * (p.gmv - p.discount)),
        ("Night rider cost -10% (Rs 52.2)", 5.8 * p.is_night),
        ("Night store cost -25%", 0.25 * p.store_cost_alloc),
    ]:
        x = p.contribution + adj
        out.append(dict(assumption=label, night_cm_per_order=x[p.is_night == 1].mean(),
                        day_cm_per_order=x[p.is_night == 0].mean()))
    pd.DataFrame(out).to_csv(OUT / "sensitivity.csv", index=False)


def service(o):
    p = o[o.post_launch == 1]
    p = p.assign(within10=(p.delivered_minutes <= 10).astype(int), within15=(p.delivered_minutes <= 15).astype(int))
    p.groupby("is_night")[["on_time", "within10", "within15", "delivered_minutes"]].mean().reset_index().to_csv(
        OUT / "service_levels.csv", index=False)


def forecast(o, u):
    night = o[(o.post_launch == 1) & (o.is_night == 1)]
    d = night.groupby(["order_date", "city"]).size().rename("orders").reset_index()
    d["date"] = pd.to_datetime(d.order_date)
    d["dow"] = d.date.dt.dayofweek
    d["t"] = (d.date - pd.Timestamp("2026-09-28")).dt.days
    d["log_week"] = np.log1p(d.t // 7)
    cut = d.t.max() - 13
    train, test = d[d.t < cut], d[d.t >= cut]
    fit = lambda f, data: smf.glm(f, data, family=sm.families.Poisson()).fit(scale="X2")
    models = {"Poisson: city + weekday": "orders ~ C(city) + C(dow)",
              "Poisson: city + weekday + log-week decay": "orders ~ C(city) + C(dow) + log_week",
              "Poisson: city + weekday, last 4 weeks only": "orders ~ C(city) + C(dow)"}
    bt = []
    for name, f in models.items():
        tr = train[train.t >= cut - 28] if "last 4" in name else train
        pred = fit(f, tr).predict(test)
        bt.append(dict(model=name, mape=np.mean(np.abs(pred - test.orders) / test.orders),
                       bias=pred.sum() / test.orders.sum() - 1))
    naive = d[["city", "t", "orders"]].assign(t=lambda x: x.t + 14).rename(columns={"orders": "pred"})
    m = test.merge(naive, on=["city", "t"])
    bt.append(dict(model="Benchmark: same weekday two weeks earlier", mape=np.mean(np.abs(m.pred - m.orders) / m.orders),
                   bias=m.pred.sum() / m.orders.sum() - 1))
    bt = pd.DataFrame(bt); bt.to_csv(OUT / "forecast_backtest.csv", index=False)
    best = bt[bt.model.isin(models)].sort_values("mape").model.iloc[0]
    data = d[d.t > d.t.max() - 28] if "last 4" in best else d
    res = fit(models[best], data)
    dates = pd.date_range(d.date.max() + pd.Timedelta(days=1), periods=28)
    fut = pd.DataFrame([(x, c) for x in dates for c in sorted(d.city.unique())], columns=["date", "city"])
    fut["dow"] = fut.date.dt.dayofweek; fut["t"] = (fut.date - pd.Timestamp("2026-09-28")).dt.days
    fut["log_week"] = np.log1p(fut.t // 7)
    fut["forecast"] = res.predict(fut)
    sd = np.sqrt(res.scale * fut.forecast)
    fut["low_80"] = fut.forecast - 1.2816 * sd; fut["high_80"] = fut.forecast + 1.2816 * sd
    # second policy: everyone pays the fee (control-arm rate scaled to all users)
    share = {}
    for c, g in night[night.week >= 13].groupby("city"):
        ctrl_rate = (g.experiment_group == CTL).sum() / ((u.city == c) & (u.experiment_group == CTL)).sum()
        share[c] = ctrl_rate * (u.city == c).sum() / len(g)
    fut["forecast_fee_for_all"] = fut.forecast * fut.city.map(share)
    fut.assign(date=fut.date.dt.date)[["date", "city", "forecast", "low_80", "high_80", "forecast_fee_for_all"]].to_csv(
        OUT / "forecast_4w.csv", index=False)
    hs = night[night.week >= 13].hour.value_counts(normalize=True).sort_index()
    hs.rename("share").rename_axis("hour").to_csv(OUT / "forecast_hour_shares.csv")
    return best


def main():
    o, ex, sn = load()
    u = user_table(o, ex)
    experiment(u)
    summary = {"novelty": novelty(o, u), "city_interaction_p": segments(o, u)}
    habit(u); retention(o); store_pnl(o, sn); scenarios(o, u, sn); sensitivity(o); decision_robustness(o, u); service(o)
    summary["forecast_model"] = forecast(o, u)
    t, c = u[u.experiment_group == TRT], u[u.experiment_group == CTL]
    se = np.sqrt(c.night_orders.var() * (1 / len(c) + 1 / len(t)))
    summary["mde_night_orders_relative_80pct_power"] = 2.8 * se / c.night_orders.mean()
    fr = o[(o.post_launch == 1) & (o.is_night == 1)]
    summary["night_orders_losing_money_before_store"] = fr.assign(l=fr.var_cm < 0).groupby("experiment_group").l.mean().to_dict()
    (OUT / "analysis_summary.json").write_text(json.dumps(summary, indent=2, default=float))
    u.drop(columns=["assigned_at"]).to_csv(CLEAN / "users.csv.gz", compression={"method": "gzip", "mtime": 0}, float_format="%.4f")


if __name__ == "__main__":
    main()
