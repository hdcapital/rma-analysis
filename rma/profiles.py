"""Collect everything on each agent / agency / broker profile page.

Browser mode renders JavaScript in Chromium; HTTP mode remains available.
Both stop with exit code 3 if access is refused or verification is required.

For each page it keeps, untouched:
  - ng_state:  the JSON the site embeds for its app (all API data used to draw the page)
  - ld_json:   structured data blocks (ratings, review counts, organisation details)
  - meta:      title, description, canonical URL, Open Graph tags
Everything is kept so we can decide later which fields matter (see rma.inventory).

Output: data/_bulk/profiles-DATE/shard-XX.jsonl.gz  (one JSON record per page)
Re-running the same day resumes where it left off.

Usage:
  python -m rma.profiles --limit 10                 quick access test
  python -m rma.profiles --shard 0 --shards 10      one slice of the full run
  python -m rma.profiles --pages overview,reviews,properties --types agent
"""
import argparse
import csv
import datetime as dt
import glob
import gzip
import json
import os
import re
import sys
import zlib
from contextlib import ExitStack

from . import config
from .http import Blocked, get
from .document import embedded

PATH_PREFIX = {"agent": "real-estate-agent", "agency": "real-estate-agency",
               "broker": "mortgage-broker"}


def extract(page_html, server_html=None):
    """Retain raw HTML and embedded data for reproducible extraction."""
    rec = embedded(page_html)
    if server_html:
        original = embedded(server_html)
        rec["server_html"] = server_html
        rec["embedded_sources"] = {}
        for key in ("ng_state", "ld_json"):
            if not rec.get(key) and original.get(key):
                rec[key] = original[key]
                rec["embedded_sources"][key] = "server_html"
    return rec


def latest_entities():
    snaps = sorted(glob.glob(os.path.join(config.DATA_DIR, "sitemaps", "*-*-*", "entities.csv.gz")))
    snaps = [s for s in snaps if os.path.exists(os.path.join(os.path.dirname(s), "manifest.json"))
             and json.load(open(os.path.join(os.path.dirname(s), "manifest.json")))["entity_scope_complete"]]
    if not snaps:
        sys.exit("No sitemap snapshot found - run `python -m rma.sitemaps` first.")
    with gzip.open(snaps[-1], "rt", encoding="utf-8") as f:
        # Stable profile identity across renames and duplicate sales/leasing URLs.
        rows = {(r["entity_type"], r["code"]): r for r in csv.DictReader(f)}
        return snaps[-1], list(rows.values())


def page_urls(e, pages):
    prefix = PATH_PREFIX[e["entity_type"]]
    verticals = [v for v in e["verticals"].split(";") if v] or ["sales"]
    for v in verticals:
        for p in pages:
            yield v, p, f"{config.BASE}/{prefix}/{e['slug']}/{v}/{p}"


def in_shard(key, shard, shards):
    return zlib.crc32(key.encode()) % shards == shard


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shard", type=int, default=0)
    ap.add_argument("--shards", type=int, default=1)
    ap.add_argument("--types", default="agent,agency,broker")
    ap.add_argument("--pages", default="overview",
                    help="comma list: overview,reviews,properties")
    ap.add_argument("--limit", type=int, default=0, help="stop after N pages (testing)")
    ap.add_argument("--delay", type=float, default=config.PROFILE_DELAY)
    ap.add_argument("--transport", choices=("browser", "http"), default="browser")
    ap.add_argument("--headed", action="store_true", help="Show Chromium locally (browser mode only)")
    ap.add_argument("--verification-wait", type=float, default=0, help="Seconds for manual verification in a visible browser (0-600)")
    ap.add_argument("--browser-profile", default=None, help="Dedicated browser session directory; do not use your personal Chrome profile")
    ap.add_argument("--snapshot-id", default=dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H%M%SZ"))
    args = ap.parse_args()
    if not 1 <= args.shards <= 10 or not 0 <= args.shard < args.shards or args.limit < 0 or args.delay < 1:
        ap.error("Require 1–10 shards, 0 <= shard < shards, limit >= 0 and delay >= 1 second")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", args.snapshot_id):
        ap.error("Invalid snapshot-id")
    if args.headed and args.transport != "browser":
        ap.error("--headed requires --transport browser")
    if not 0 <= args.verification_wait <= 600 or (args.verification_wait and not args.headed):
        ap.error("--verification-wait requires --headed and must be 0-600 seconds")
    if args.browser_profile and (args.transport != "browser" or args.shards != 1):
        ap.error("--browser-profile requires browser transport and a single shard")

    snap, entities = latest_entities()
    types = set(args.types.split(","))
    pages = [p.strip() for p in args.pages.split(",") if p.strip()]
    if not types or not types <= set(PATH_PREFIX) or not pages or not set(pages) <= {"overview", "reviews", "properties"}:
        ap.error("Invalid types or pages")
    todo = [e for e in entities
            if e["entity_type"] in types and e["entity_type"] in PATH_PREFIX
            and "overview" in e["pages"]  # skip listing-only stubs
            and in_shard(e["entity_type"] + e["code"], args.shard, args.shards)]
    # A deterministic hash sample avoids alphabetic bias and keeps the same
    # panel on later runs. New discoveries can still shift the sample boundary.
    todo.sort(key=lambda e: (zlib.crc32((e["entity_type"] + e["code"]).encode()), e["code"]))

    today = args.snapshot_id
    out_dir = os.path.join(config.DATA_DIR, "_bulk", f"profiles-{today}")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, f"shard-{args.shard:02d}.jsonl.gz")
    planned = sum(1 for e in todo for _ in page_urls(e, pages))
    manifest = {"snapshot_id": today, "shard": args.shard, "shards": args.shards,
                "inventory_entities": len(entities),
                "inventory_sales_agents": sum(e["entity_type"] == "agent" and "sales" in e["verticals"] for e in entities),
                "planned_pages": min(planned, args.limit) if args.limit else planned,
                "limit": args.limit, "types": sorted(types), "pages": pages,
                "transport": args.transport,
                "sitemap_snapshot": os.path.basename(os.path.dirname(snap)),
                "sampling": "Deterministic hash panel; limited runs are not a census"}
    with open(os.path.join(out_dir, f"shard-{args.shard:02d}.manifest.json"), "w") as f:
        json.dump(manifest, f, indent=2)

    done = set()
    if os.path.exists(out_path):
        try:
            with gzip.open(out_path, "rt", encoding="utf-8") as f:
                for line in f:
                    rec = json.loads(line)
                    if rec.get("status") == 200 and not rec.get("error"):
                        done.add(rec["url"])
        except (EOFError, OSError, json.JSONDecodeError) as exc:
            sys.exit(f"Corrupt checkpoint {out_path}: {exc}. Preserve it and start a new snapshot-id.")
    print(f"snapshot {snap}: {len(todo):,} profiles in shard {args.shard}/{args.shards}, "
          f"{len(done):,} pages already done")

    fetched = errors = considered = 0
    first_ok = False
    with ExitStack() as stack:
        browser = None
        if args.transport == "browser":
            from .browser import BrowserFetcher
            browser = stack.enter_context(BrowserFetcher(headed=args.headed,
                verification_wait=args.verification_wait, profile_dir=args.browser_profile,
                diagnostics=os.path.join(out_dir, f"diagnostics-{args.shard:02d}")))
        fetch = browser.get if browser else get
        out = stack.enter_context(gzip.open(out_path, "at", encoding="utf-8"))
        for e in todo:
            for vertical, page, url in page_urls(e, pages):
                if args.limit and considered >= args.limit:
                    break
                considered += 1
                if url in done:
                    continue
                blocked, stop_code = None, 0
                try:
                    status, body = fetch(url, delay=args.delay)
                except Blocked as b:
                    blocked = str(b)
                    stop_code = 3
                    status, body = b.status, None
                    if not first_ok:
                        print(
                            f"\nBLOCKED ({args.transport}): {b}.\n"
                            "Access must be resolved before collection can continue. See saved diagnostics.\n", file=sys.stderr)
                    else:
                        print(f"\nBlocked part-way ({b}); progress saved, re-run to resume.",
                              file=sys.stderr)
                except RuntimeError as exc:
                    blocked, stop_code = str(exc), 2
                    status, body = None, None
                    print(blocked, file=sys.stderr)
                rec = {"url": url, "entity_type": e["entity_type"], "code": e["code"],
                       "slug": e["slug"], "vertical": vertical, "page": page,
                       "fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                       "status": status, "transport": args.transport,
                       "sitemap_snapshot": os.path.basename(os.path.dirname(snap))}
                if browser:
                    rec["browser"] = dict(browser.last_metadata)
                if blocked:
                    rec["error"] = blocked
                if body:
                    first_ok = True
                    rec.update(extract(body, browser.server_html if browser else None))
                else:
                    errors += 1
                out.write(json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n")
                fetched += 1
                if blocked:
                    out.flush()
                    sys.exit(stop_code)
                if fetched % 250 == 0:
                    out.flush()
                    print(f"  {fetched:,} pages ({errors} errors)")
            if args.limit and considered >= args.limit:
                break
    print(f"done: {fetched:,} pages fetched, {errors} errors -> {out_path}")


if __name__ == "__main__":
    main()
