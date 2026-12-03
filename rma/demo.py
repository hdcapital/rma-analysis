"""Synthetic two-month fixture: no real agent data, never writes to data/."""
import argparse
import gzip
import json
from pathlib import Path

from .analyse import run


def record(code, month, plan=None, **extra):
    root = {"agentCode": code, "name": "SYNTHETIC " + code,
            "address": {"addressRegion": "NSW"}, "agency": {"name": "Ray White EXAMPLE"},
            "reviewCount": 24, "lastReviewDate": "2026-10-01",
            "awards": [{"name": "SYNTHETIC Award", "year": 2026}],
            "statistics": {"soldLast12Months": 20, "averageSalePrice": 850000, "medianDaysOnMarket": 24},
            **extra}
    if plan is not None:
        root["planName"] = plan
    return {"url": f"https://www.ratemyagent.com.au/real-estate-agent/example-{code}/sales/overview",
            "entity_type": "agent", "code": code, "vertical": "sales", "page": "overview",
            "fetched_at": f"2026-{month:02d}-03T00:00:00+00:00", "status": 200,
            "ng_state": {"subject": root}, "ld_json": [], "meta": {}}


def generate(output):
    output = Path(output)
    for month in (11, 12):
        rows = [record("upgrade", month, "build" if month == 11 else "attract"),
                record("possible-churn", month, "amplify" if month == 11 else "free"),
                record("lost-feature", month, None, isPremium=month == 11),
                record("stable-paid", month, "attract", reviewCount=20 + month),
                record("unknown", month, None)]
        if month == 11:
            rows.append(record("not-fetched-next-month", month, "build"))
        raw = output / f"raw-{month}"
        raw.mkdir(parents=True, exist_ok=True)
        with gzip.open(raw / "fixture.jsonl.gz", "wt", encoding="utf-8") as f:
            for row in rows:
                f.write(json.dumps(row) + "\n")
        directory, _ = run(raw, output / "analysis", "config/analysis.json",
                           "config/licensed_agents.csv", "config/reported_revenue.csv", f"demo-2026-{month}")
        page = directory / "report.html"
        page.write_text(page.read_text().replace("RateMyAgent monitor", "ILLUSTRATIVE DEMO — NOT LIVE DATA"))
    print(directory / "report.html")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output", default="demo-output")
    generate(ap.parse_args().output)
