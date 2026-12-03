"""Collect everything on each agent / agency / broker profile page.

Needs Renowned to allowlist the crawler's User-Agent (see config.USER_AGENT).
Until then the site answers 403 and this script stops with exit code 3.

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
import html
import json
import os
import re
import sys
import zlib

from . import config
from .http import Blocked, get

NG_STATE = re.compile(r'<script id="ng-state" type="application/json">(.*?)</script>', re.S)
LD_JSON = re.compile(r'<script[^>]+type="application/ld\+json"[^>]*>(.*?)</script>', re.S)
TITLE = re.compile(r"<title>(.*?)</title>", re.S)
META = re.compile(r'<meta\s+(?:name|property)="([^"]+)"\s+content="([^"]*)"', re.S)
CANON = re.compile(r'<link\s+rel="canonical"\s+href="([^"]+)"')

PATH_PREFIX = {"agent": "real-estate-agent", "agency": "real-estate-agency",
               "broker": "mortgage-broker"}


def extract(page_html):
    """Pull all embedded data out of a page. Drops translation strings only."""
    rec = {"ng_state": None, "ld_json": [], "meta": {}}
    m = NG_STATE.search(page_html)
    if m:
        try:
            state = json.loads(m.group(1))
            rec["ng_state"] = {k: v for k, v in state.items()
                               if not k.startswith("transloco:") and not k.startswith("__ngh")}
        except json.JSONDecodeError:
            rec["ng_state_raw"] = m.group(1)
    for block in LD_JSON.findall(page_html):
        try:
            rec["ld_json"].append(json.loads(block))
        except json.JSONDecodeError:
            rec["ld_json"].append({"_raw": block})
    t = TITLE.search(page_html)
    rec["meta"]["title"] = html.unescape(t.group(1).strip()) if t else ""
    for k, v in META.findall(page_html):
        rec["meta"][k] = html.unescape(v)
    c = CANON.search(page_html)
    rec["meta"]["canonical"] = c.group(1) if c else ""
    return rec


def latest_entities():
    snaps = sorted(glob.glob(os.path.join(config.DATA_DIR, "sitemaps", "*-*-*", "entities.csv.gz")))
    if not snaps:
        sys.exit("No sitemap snapshot found - run `python -m rma.sitemaps` first.")
    with gzip.open(snaps[-1], "rt", encoding="utf-8") as f:
        return snaps[-1], list(csv.DictReader(f))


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
    args = ap.parse_args()

    snap, entities = latest_entities()
    types = set(args.types.split(","))
    pages = [p.strip() for p in args.pages.split(",") if p.strip()]
    todo = [e for e in entities
            if e["entity_type"] in types and e["entity_type"] in PATH_PREFIX
            and "overview" in e["pages"]  # skip listing-only stubs
            and in_shard(e["code"] + e["slug"], args.shard, args.shards)]

    today = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    out_dir = os.path.join(config.DATA_DIR, "_bulk", f"profiles-{today}")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, f"shard-{args.shard:02d}.jsonl.gz")

    done = set()
    if os.path.exists(out_path):
        try:
            with gzip.open(out_path, "rt", encoding="utf-8") as f:
                for line in f:
                    done.add(json.loads(line)["url"])
        except (EOFError, OSError, json.JSONDecodeError):
            pass  # truncated tail from an interrupted run; keep what parsed
    print(f"snapshot {snap}: {len(todo):,} profiles in shard {args.shard}/{args.shards}, "
          f"{len(done):,} pages already done")

    fetched = errors = 0
    first_ok = False
    with gzip.open(out_path, "at", encoding="utf-8") as out:
        for e in todo:
            for vertical, page, url in page_urls(e, pages):
                if url in done:
                    continue
                if args.limit and fetched >= args.limit:
                    break
                try:
                    status, body = get(url, delay=args.delay)
                except Blocked as b:
                    if not first_ok:
                        print(
                            "\nBLOCKED: RateMyAgent refused the crawler (" + str(b) + ").\n"
                            "Renowned needs to allowlist this User-Agent in their bot protection:\n"
                            f"    {config.USER_AGENT}\n", file=sys.stderr)
                    else:
                        print(f"\nBlocked part-way ({b}); progress saved, re-run to resume.",
                              file=sys.stderr)
                    sys.exit(3)
                rec = {"url": url, "entity_type": e["entity_type"], "code": e["code"],
                       "slug": e["slug"], "vertical": vertical, "page": page,
                       "fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                       "status": status, "sitemap_snapshot": os.path.basename(os.path.dirname(snap))}
                if body:
                    first_ok = True
                    rec.update(extract(body))
                else:
                    errors += 1
                out.write(json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n")
                fetched += 1
                if fetched % 250 == 0:
                    out.flush()
                    print(f"  {fetched:,} pages ({errors} errors)")
            if args.limit and fetched >= args.limit:
                break
    print(f"done: {fetched:,} pages fetched, {errors} errors -> {out_path}")


if __name__ == "__main__":
    main()
