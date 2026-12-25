"""'Ask the data': a small, deterministic question parser. No LLM, so it cannot invent a number:
every answer is a pandas filter + metric, and the interpretation is shown to the user."""
import re
from metrics import METRICS, DIMENSIONS, value, by

METRIC_WORDS = [  # order matters: most specific first
    (r"net gmv|gmv after refund", "Net GMV after refunds (Rs)"),
    (r"net revenue", "Net revenue (Rs)"),
    (r"refund", "Refund rate (%)"),
    (r"repeat|retention|come back", "Repeat rate (%)"),
    (r"on[- ]?time|late deliver|punctual", "On-time (%)"),
    (r"total (contribution|margin|profit|loss)|how much .*(lose|lost|make|burn)", "Total contribution (Rs)"),
    (r"margin|contribution|profit|loss|lose|losing|money", "Margin per order (Rs)"),
    (r"aov|average order|basket|order value", "AOV (Rs)"),
    (r"gmv|sales|revenue", "GMV (Rs)"),
    (r"order|volume|how many|demand", "Delivered orders"),
]
CITY_WORDS = {"bengaluru": "Bengaluru", "bangalore": "Bengaluru", "blr": "Bengaluru", "mumbai": "Mumbai",
              "bombay": "Mumbai", "gurugram": "Gurugram", "gurgaon": "Gurugram", "hyderabad": "Hyderabad", "hyd": "Hyderabad"}
DIM_WORDS = [(r"by city|per city|each city|which city|across cities", "City"),
             (r"by hour band|hour band", "Hour band"), (r"by hour|per hour|hourly", "Hour"),
             (r"by week|weekly|per week|over time|trend", "Week"),
             (r"by day\b|per day|daily|by date", "Date"),
             (r"by group|by experiment|free.*(vs|versus).*control|control.*(vs|versus).*free", "Experiment group"),
             (r"by store|per store|which store", "Store"),
             (r"night (vs|versus|and) day|day (vs|versus|and) night", "Night vs day")]

EXAMPLES = ["What is the margin per order at night by city?", "On-time % night vs day",
            "Weekly night orders for free delivery", "AOV in Bombay at night", "Total loss on night orders by store"]


def parse(q):
    s = q.lower().strip()
    metric = next((m for p, m in METRIC_WORDS if re.search(p, s)), None)
    if metric is None:
        return None
    dim = next((d for p, d in DIM_WORDS if re.search(p, s)), None)
    f = {}
    cities = sorted({v for k, v in CITY_WORDS.items() if re.search(rf"\b{k}\b", s)})
    if cities:
        f["city"] = cities
        if len(cities) > 1 and dim is None:
            dim = "City"
    if dim != "Night vs day":
        if re.search(r"\b(night|midnight|late[- ]night)\b", s):
            f["is_night"] = [1]
        elif re.search(r"daytime|\bday (orders?|time)\b|\b(during|in) the day\b|\bat day(time)?\b|^day\b", s) and dim != "Date":
            f["is_night"] = [0]
    if dim != "Experiment group":
        if re.search(r"free[- ]?(delivery|group|arm)|treatment", s):
            f["experiment_group"] = ["free_delivery"]
        elif re.search(r"\bcontrol\b|paid fee|with fee", s):
            f["experiment_group"] = ["control"]
    m = re.search(r"week (\d{1,2})", s)
    if m:
        f["week"] = [int(m.group(1))]
    pre = bool(re.search(r"before launch|pre[- ]?launch", s))
    if "week" not in f:
        if not re.search(r"all (16 )?weeks|all time|overall since august", s):
            f["post_launch"] = [0 if pre else 1]
    return {"metric": metric, "dimension": dim, "filters": f}


def describe(spec):
    f = spec["filters"]; bits = []
    if "city" in f: bits.append("city = " + " or ".join(f["city"]))
    if "is_night" in f: bits.append("night orders (00:00-04:00 IST)" if f["is_night"] == [1] else "day orders")
    if "experiment_group" in f: bits.append(f"group = {f['experiment_group'][0]}")
    if "week" in f: bits.append(f"week {f['week'][0]}")
    if "post_launch" in f: bits.append("since launch (28 Sep)" if f["post_launch"] == [1] else "before launch")
    out = f"**{spec['metric']}**"
    if spec["dimension"]: out += f" by **{spec['dimension']}**"
    return out + " · " + (", ".join(bits) if bits else "all 16 weeks")


def answer(orders, q):
    spec = parse(q)
    if spec is None:
        return None, None, None
    d = orders
    for col, vals in spec["filters"].items():
        d = d[d[col].isin(vals)]
    res = by(d, spec["dimension"], [spec["metric"]]) if spec["dimension"] else value(d, spec["metric"])
    return spec, res, len(d)
