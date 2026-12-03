"""Create auditable profile snapshots and investor reports from collector output."""
import argparse
import collections
import csv
import datetime as dt
import gzip
import hashlib
import html
import json
import sys
from pathlib import Path

from .normalise import normalise


class NoValidProfiles(ValueError):
    """Expected no-data outcome, including a collection blocked on its first page."""


def write_csv(path, rows, columns):
    with Path(path).open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            safe = {}
            for k in columns:
                value = row.get(k)
                if isinstance(value, (list, dict)):
                    value = json.dumps(value, ensure_ascii=False)
                # Prevent spreadsheet formula evaluation of scraped strings.
                if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
                    value = "'" + value
                safe[k] = value
            writer.writerow(safe)


def load_raw(directory):
    records = {}
    for path in sorted(Path(directory).glob("*.jsonl.gz")):
        with gzip.open(path, "rt", encoding="utf-8") as f:
            for line in f:
                rec = json.loads(line)  # Corruption must fail, not silently drop observations.
                key = rec["url"]
                if key not in records or rec["fetched_at"] >= records[key]["fetched_at"]:
                    records[key] = rec
    return list(records.values())


def load_snapshot(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


def transitions(previous, current, config):
    old = {r["agent_id"]: r for r in previous.get("agents", [])}
    new = {r["agent_id"]: r for r in current["agents"]}
    events = []
    comparable_schema = previous.get("config_hash") == current["config_hash"]
    levels = {"free": 0, "build": 1, "amplify": 2, "attract": 3}
    for key in sorted(old.keys() | new.keys()):
        a, b = old.get(key), new.get(key)
        gap = ((dt.datetime.fromisoformat(b["observed_at"]) - dt.datetime.fromisoformat(a["observed_at"])).total_seconds() / 86400) if a and b else None
        comparable = bool(a and b and comparable_schema and 0 < gap <= config["max_comparison_gap_days"])
        event = "not_observed" if b is None else "first_observed_paid" if a is None and b["paid_proxy"] else "first_observed" if a is None else "not_comparable"
        if comparable:
            x, y = a["tier"], b["tier"]
            if a["paid_proxy"] is True and y == "free":
                event = "possible_churn"
            elif x == "free" and b["paid_proxy"] is True:
                event = "possible_conversion"
            elif x in levels and y in levels and x != y:
                event = "upgrade" if levels[y] > levels[x] else "downgrade"
            elif a["paid_proxy"] is True and b["paid_proxy"] is None:
                event = "paid_signal_unobservable"
            elif x == y:
                event = "unchanged" if y != "unknown" else "unknown"
            else:
                event = "tier_evidence_changed"
        review_delta = None
        if comparable and a["review_count"] is not None and b["review_count"] is not None:
            review_delta = b["review_count"] - a["review_count"]
        events.append({"agent_id": key, "name": (b or a)["name"], "event": event,
                       "previous_tier": a["tier"] if a else None, "current_tier": b["tier"] if b else None,
                       "previous_snapshot": previous.get("snapshot_id"), "current_snapshot": current["snapshot_id"],
                       "gap_days": round(gap, 2) if gap is not None else None,
                       "review_count_change": review_delta,
                       "reviews_added_per_30d_proxy": round(review_delta * 30 / gap, 2) if review_delta is not None and review_delta >= 0 else None,
                       "review_count_correction": review_delta is not None and review_delta < 0,
                       "watchlist_no_review_growth": bool(comparable and a["paid_proxy"] is True and b["paid_proxy"] is True and gap >= 20 and review_delta == 0),
                       "old_reviews_before_possible_churn": bool(event == "possible_churn" and a["days_since_observed_review"] is not None and a["days_since_observed_review"] >= 60)})
    return events


def aggregate(agents, key, config):
    groups = collections.defaultdict(list)
    for r in agents:
        groups[str(r.get(key) or "UNKNOWN")].append(r)
    rows = []
    total_paid = sum(r["paid_proxy"] is True for r in agents)
    for group, values in sorted(groups.items()):
        paid = sum(r["paid_proxy"] is True for r in values)
        unknown = sum(r["paid_proxy"] is None for r in values)
        lo = hi = 0
        for r in values:
            prices = config["annual_price_scenarios_aud"].get(r["tier"], [0, 0])
            lo += prices[0] * config["realisation_factor"]
            hi += prices[1] * config["realisation_factor"]
        rows.append({key: group, "observed_agents": len(values), "paid_proxy_agents": paid,
                     "explicit_free_agents": sum(r["tier"] == "free" for r in values), "unknown_tier_agents": unknown,
                     "paid_share_of_observed": round(paid / len(values), 4),
                     "share_of_all_observed_paid": round(paid / total_paid, 4) if total_paid else None,
                     "recent_review_agents": sum(r["activity"] == "recent_review_observed" for r in values),
                     "only_old_reviews_observed": sum(r["activity"] == "only_old_reviews_observed" for r in values),
                     "list_price_annual_value_low_aud": round(lo, 2), "list_price_annual_value_high_aud": round(hi, 2)})
    return rows


def cohort_table(snapshots):
    """First observed paid cohorts, not claimed customer acquisition cohorts."""
    months = {}
    for snap in sorted(snapshots, key=lambda s: (s["as_of"], s["snapshot_id"])):
        months[snap["as_of"][:7]] = snap  # Latest observation run per calendar month.
    cohorts, first_paid = collections.defaultdict(set), {}
    rows = []
    for month, snap in sorted(months.items()):
        agents = {r["agent_id"]: r for r in snap["agents"]}
        for key, r in agents.items():
            if r["paid_proxy"] is True and key not in first_paid:
                first_paid[key] = month
                cohorts[month].add(key)
        for cohort, members in sorted(cohorts.items()):
            observed = [agents[k] for k in members if k in agents]
            known = [r for r in observed if r["paid_proxy"] is not None]
            paid = sum(r["paid_proxy"] is True for r in known)
            rows.append({"first_observed_paid_month": cohort, "observation_month": month,
                         "cohort_size": len(members), "members_observed": len(observed),
                         "members_with_known_paid_status": len(known), "paid_proxy_members": paid,
                         "observable_retention_proxy": round(paid / len(known), 4) if known else None,
                         "cohort_status_coverage": round(len(known) / len(members), 4)})
    return rows


def report_html(summary, tables):
    payload = json.dumps(tables, ensure_ascii=False).replace("<", "\\u003c").replace("&", "\\u0026")
    cards = [("Observed agents", summary["observed_agents"]), ("Paid proxies", summary["paid_proxy_agents"]),
             ("Unknown tier", summary["unknown_tier_agents"]), ("Failed/unparsed pages", summary["failed_or_unparsed_pages"])]
    tiles = "".join(f'<div class="card"><b>{html.escape(str(value))}</b><span>{label}</span></div>' for label, value in cards)
    return '''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>RMA | Outside-in monitor</title><style>
body{margin:0;background:#101922;color:#e8edf1;font:15px system-ui,sans-serif}main{max-width:1440px;margin:auto;padding:40px}
h1{font-size:32px;margin:12px 0}p{max-width:1050px;line-height:1.65;color:#bac8d2}.eyebrow{color:#d7b46a;letter-spacing:.15em;font-size:12px}
.cards{display:grid;grid-template-columns:repeat(4,1fr);gap:16px;margin:28px 0}.card{background:#1a2733;padding:24px;border-radius:10px}.card b{display:block;font-size:32px;color:#e4c17a}.card span{display:block;margin-top:8px}
select,input,button{background:#223440;color:white;border:1px solid #4b606d;padding:10px;border-radius:5px;margin:4px}input{min-width:260px}
.scroll{overflow:auto;max-height:650px;margin-top:16px}table{border-collapse:collapse;min-width:100%;font-size:13px}th{position:sticky;top:0;background:#293e4a;cursor:pointer;text-align:left}th,td{padding:12px;white-space:nowrap;border-bottom:1px solid #344650}tr:hover{background:#223440}.note{border-left:3px solid #d7b46a;padding-left:20px}a{color:#e4c17a}@media(max-width:700px){main{padding:18px}.cards{grid-template-columns:1fr 1fr}}
</style><main><div class="eyebrow">HD CAPITAL PARTNERS · RESEARCH DATA</div><h1>RateMyAgent monitor</h1>
<p>Snapshot ''' + html.escape(summary["snapshot_id"]) + ''' · Public profile evidence. Counts refer to the observed sample, not the Australian market.</p><div class="cards">''' + tiles + '''</div>
<p class="note">Paid status and tier changes are proxies, not verified billing. No visible premium feature does not mean free. ARR columns are list-price scenarios for observed agents only; they exclude unknown profiles, agency bundling and other revenue. Awards do not imply payment. Old visible reviews do not prove dormancy. Missing/blocked pages never count as churn.</p>
<label>View <select id="view"></select></label><label>Filter <input id="query" placeholder="Search any column"></label><button id="download">Download displayed CSV</button><p id="count"></p><div class="scroll"><table><thead></thead><tbody></tbody></table></div>
<p>Use the CSV files for full analysis. Sources, extraction conflicts and field coverage are included. Review dates and properties are the visible subset; no complete history is implied.</p>
<script type="application/json" id="data">''' + payload + '''</script><script>
const data=JSON.parse(document.getElementById('data').textContent),view=document.getElementById('view'),query=document.getElementById('query');
let sortKey='',direction=1,filtered=[],cols=[];
for(const name of Object.keys(data)){const o=document.createElement('option');o.value=name;o.textContent=name;view.append(o)}
function render(){filtered=(data[view.value]||[]).filter(r=>Object.values(r).some(v=>String(typeof v==='object'?JSON.stringify(v):v??'').toLowerCase().includes(query.value.toLowerCase())));cols=Object.keys((data[view.value]||[])[0]||{});
if(sortKey)filtered.sort((a,b)=>{const x=a[sortKey],y=b[sortKey];return direction*(typeof x==='number'&&typeof y==='number'?x-y:String(x??'').localeCompare(String(y??'')))});
const head=document.querySelector('thead');head.replaceChildren();const tr=document.createElement('tr');for(const k of cols){const th=document.createElement('th');th.textContent=k;th.onclick=()=>{direction=k===sortKey?-direction:1;sortKey=k;render()};tr.append(th)}head.append(tr);
const body=document.querySelector('tbody');body.replaceChildren();for(const r of filtered.slice(0,1000)){const tr=document.createElement('tr');for(const k of cols){const td=document.createElement('td');td.textContent=typeof r[k]==='object'&&r[k]!==null?JSON.stringify(r[k]):r[k]??'';tr.append(td)}body.append(tr)}document.getElementById('count').textContent=filtered.length+' rows (showing first 1,000). Click a column to sort.'}
view.onchange=()=>{sortKey='';render()};query.oninput=render;
document.getElementById('download').onclick=()=>{function cell(v){let s=typeof v==='object'&&v!==null?JSON.stringify(v):String(v??'');if(/^[\\s]*[=+@-]/.test(s))s="'"+s;return '"'+s.replaceAll('"','""')+'"'}const csv=[cols,...filtered.map(r=>cols.map(k=>r[k]))].map(r=>r.map(cell).join(',')).join('\\r\\n');const url=URL.createObjectURL(new Blob(['\\ufeff'+csv],{type:'text/csv'}));const a=document.createElement('a');a.href=url;a.download=view.value+'.csv';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)};render();</script></main></html>'''


def run(raw_dir, output, config_path, licenses_path, revenue_path, snapshot_id):
    if not snapshot_id or any(c not in "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz-_" for c in snapshot_id):
        raise ValueError("snapshot-id must contain letters, digits, hyphens or underscores")
    config = json.loads(Path(config_path).read_text())
    config_hash = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()
    records = load_raw(raw_dir)
    manifests = [json.loads(p.read_text()) for p in Path(raw_dir).glob("*.manifest.json")]
    valid, rejected = [], []
    for rec in records:
        row = normalise(rec, config)
        if row:
            valid.append(row)
        elif rec.get("entity_type") == "agent" and rec.get("vertical") == "sales":
            rejected.append({"url": rec.get("url"), "status": rec.get("status"), "reason": "fetch_failed" if rec.get("status") != 200 else "subject_not_parsed"})
    agents = {}
    for row in sorted(valid, key=lambda r: r["observed_at"]):
        if row["page"] == "overview":
            agents[row["agent_id"]] = row
    for row in valid:
        if row["page"] != "overview" and row["agent_id"] in agents:
            base = agents[row["agent_id"]]
            base["review_dates"].extend(row["review_dates"])
            base["properties"].extend(row["properties"])
            if row["latest_observed_review"] and (not base["latest_observed_review"] or row["latest_observed_review"] > base["latest_observed_review"]):
                for key in ("latest_observed_review", "review_date_precision", "days_since_observed_review", "activity"):
                    base[key] = row[key]
    if not agents:
        raise NoValidProfiles("No valid sales-agent overview pages: no analytical snapshot written. Check access / field inventory.")
    agents = sorted(agents.values(), key=lambda r: r["agent_id"])
    as_of = max(r["observed_at"] for r in agents)[:10]
    snap = {"snapshot_id": snapshot_id, "as_of": as_of, "config_hash": config_hash, "config": config, "agents": agents}
    root = Path(output)
    existing = [load_snapshot(p) for p in sorted(root.glob("*/snapshot.json.gz")) if p.parent.name != snapshot_id]
    history = sorted([s for s in existing if (s["as_of"], s["snapshot_id"]) < (as_of, snapshot_id)], key=lambda s: (s["as_of"], s["snapshot_id"]))
    previous = history[-1] if history else {}
    events = transitions(previous, snap, config)
    state = aggregate(agents, "state", config)
    with Path(licenses_path).open(newline="", encoding="utf-8-sig") as f:
        licenses = {r["state"]: r for r in csv.DictReader(f)}
    by_state = {r["state"]: r for r in state}
    for key, license_row in licenses.items():
        if key not in by_state:
            by_state[key] = {"state": key, "observed_agents": 0, "paid_proxy_agents": 0, "unknown_tier_agents": 0}
        row = by_state[key]
        denominator = int(license_row["licensed_agents"]) if license_row.get("licensed_agents") else None
        if denominator is not None and (denominator <= 0 or not all(license_row.get(k) for k in ("as_of", "definition", "source_url"))):
            raise ValueError("Licensed-agent denominators need positive counts, dates, definitions and sources")
        row.update({"licensed_agents": denominator, "denominator_as_of": license_row.get("as_of"),
                    "denominator_definition": license_row.get("definition"), "denominator_source": license_row.get("source_url"),
                    "observed_agents_per_license": round(row["observed_agents"] / denominator, 4) if denominator else None,
                    "observed_paid_proxies_per_license": round(row["paid_proxy_agents"] / denominator, 4) if denominator else None})
    state = list(by_state.values())
    franchise = aggregate(agents, "franchise", config)
    tier = aggregate(agents, "tier", config)
    award_rows = []
    for r in agents:
        copy = dict(r)
        copy["award_group"] = "award_observed" if r["awards"] else "no_award_in_observed_list" if r["awards"] == [] else "unknown"
        award_rows.append(copy)
    awards = aggregate(award_rows, "award_group", config)
    award_entries = [{"agent_id": r["agent_id"], "kind": key, "entry": entry} for r in agents for key in ("awards", "leaderboards") for entry in r[key] or []]
    coverage = [{"field": k, "populated_agents": sum(r.get(k) is not None and r.get(k) not in ("", "UNKNOWN", "unknown") for r in agents), "observed_agents": len(agents)}
                for k in ("state", "agency", "tier", "review_count", "latest_observed_review", "awards", "leaderboards", "sold_12m", "average_sale_price", "median_days_on_market")]
    properties = list({(r["agent_id"], p["property_id"] or json.dumps(p, sort_keys=True)): {"agent_id": r["agent_id"], **p} for r in agents for p in r["properties"]}.values())
    reviews = [{"agent_id": r["agent_id"], **d} for r in agents for d in r["review_dates"]]
    total = aggregate([dict(r, all="sample") for r in agents], "all", config)[0]
    summary = {"snapshot_id": snapshot_id, "as_of": as_of, **total,
               "attempted_pages": len(records), "failed_or_unparsed_pages": len(rejected),
               "planned_pages_in_received_shards": sum(m["planned_pages"] for m in manifests) if manifests else None,
               "inventory_sales_agents": max((m["inventory_sales_agents"] for m in manifests), default=None),
               "shards_received": len(manifests) if manifests else None,
               "shards_expected": max((m["shards"] for m in manifests), default=None),
               "prior_observed_agents": len(previous.get("agents", [])),
               "matched_agents": sum(e["previous_tier"] is not None and e["current_tier"] is not None for e in events),
               "event_counts": dict(collections.Counter(e["event"] for e in events)),
               "analysis_scope": "Observed Australian sales-agent profiles only; not a census or verified billing data",
               "pricing_note": config["pricing_note"], "config_hash": config_hash}
    comparisons = []
    with Path(revenue_path).open(newline="", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if r.get("annualised_comparable_revenue_aud"):
                revenue = float(r["annualised_comparable_revenue_aud"])
                if revenue <= 0 or not r.get("scope") or not r.get("source_url"):
                    raise ValueError("Revenue comparators require positive revenue, scope and source")
                comparisons.append({**r, "observed_list_value_low_to_reported": total["list_price_annual_value_low_aud"] / revenue,
                                    "observed_list_value_high_to_reported": total["list_price_annual_value_high_aud"] / revenue,
                                    "note": "Sample scenario / supplied annualised revenue; not a revenue reconciliation"})
    trend = []
    for s in history + [snap]:
        t = aggregate([dict(r, all="sample") for r in s["agents"]], "all", s["config"])[0]
        trend.append({"snapshot_id": s["snapshot_id"], "as_of": s["as_of"], "config_hash": s["config_hash"], **t})
    tables = {"Agents": agents, "States": state, "Franchises": franchise, "Tiers": tier,
              "Changes": events, "Cohorts": cohort_table([s for s in history if s["config_hash"] == config_hash] + [snap]),
              "Review_watchlist": [e for e in events if e["watchlist_no_review_growth"] or e["old_reviews_before_possible_churn"]],
              "Review_dates": reviews, "Awards_comparison": awards, "Award_entries": award_entries,
              "Sales": properties, "Field_coverage": coverage, "Fetch_failures": rejected,
              "Trend": trend, "Revenue_comparison": comparisons}
    out = root / snapshot_id
    out.mkdir(parents=True, exist_ok=True)
    with gzip.open(out / "snapshot.json.gz", "wt", encoding="utf-8") as f:
        json.dump(snap, f, ensure_ascii=False)
    (out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    for name, rows in tables.items():
        columns = list(dict.fromkeys(k for row in rows for k in row)) if rows else ["no_rows"]
        write_csv(out / (name.lower() + ".csv"), rows, columns)
    (out / "report.html").write_text(report_html(summary, tables), encoding="utf-8")
    report = (f"# RateMyAgent research snapshot — {snapshot_id}\n\n"
              f"- Successfully observed sales agents: **{len(agents):,}**\n"
              f"- Paid proxies: **{total['paid_proxy_agents']:,}**; unknown tier: **{total['unknown_tier_agents']:,}**\n"
              f"- Failed/unparsed agent pages: **{len(rejected):,}**\n"
              f"- Matched agents against previous snapshot: **{summary['matched_agents']:,}**\n"
              f"- Inventory sales agents: **{summary['inventory_sales_agents']}**; planned pages in received shards: **{summary['planned_pages_in_received_shards']}**; shards received/expected: **{summary['shards_received']}/{summary['shards_expected']}**\n"
              f"- Observed list-price annual value scenario: **A${total['list_price_annual_value_low_aud']:,.0f}–A${total['list_price_annual_value_high_aud']:,.0f}**\n\n"
              "These are sample metrics, not Australian subscriber totals or actual ARR. Missing profiles are not churn. "
              "Only explicit paid-to-free evidence produces a possible-churn event. Award eligibility does not imply payment. "
              "Visible review dates and sales are incomplete; old reviews alone do not establish inactivity.\n\n"
              f"Pricing: {config['pricing_source']} (checked {config['pricing_checked_on']}). {config['pricing_note']}\n\n"
              "Download this run's report artifact and open report.html for searchable tables, or use the CSVs. "
              "Blank licensed-agent denominators and comparable revenue must be supplied in config/.\n")
    (out / "report.md").write_text(report, encoding="utf-8")
    return out, summary


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("raw_dir")
    ap.add_argument("--snapshot-id", required=True)
    ap.add_argument("--output", default="data/analysis")
    ap.add_argument("--config", default="config/analysis.json")
    ap.add_argument("--licenses", default="config/licensed_agents.csv")
    ap.add_argument("--revenue", default="config/reported_revenue.csv")
    args = ap.parse_args()
    try:
        out, summary = run(args.raw_dir, args.output, args.config, args.licenses, args.revenue, args.snapshot_id)
    except NoValidProfiles as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps(summary, indent=2))
    print(f"Report: {out / 'report.html'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
