"""Snapshot RateMyAgent's public sitemaps.

Outputs (DATE = today, UTC):
  data/sitemaps/DATE/entities.csv.gz        every agent, agency and mortgage broker profile
  data/sitemaps/DATE/entity_changes.csv     profiles added / removed since the last snapshot
  data/sitemaps/DATE/agency_listings.csv    listing URLs per agency (sales active, sold, leasing)
  data/sitemaps/DATE/localities.csv         suburb pages (state, postcode, has agents/agencies pages)
  data/sitemaps/DATE/properties_by_postcode.csv  property pages per state/postcode
  data/sitemaps/DATE/group_counts.csv       URLs per sitemap group
  data/sitemaps/history.csv                 one row per snapshot - the time series
  data/_bulk/sitemaps-DATE/*.csv.gz         full listing / property URL lists (not committed;
                                            the GitHub workflow attaches them to a Release)

Usage:  python -m rma.sitemaps [--max-children N] [--skip-properties]
"""
import argparse
import collections
import csv
import datetime as dt
import glob
import gzip
import os
import re
import sys
import json
import xml.etree.ElementTree as ET
from urllib.parse import urlsplit

from . import config
from .http import Blocked, get

URL_BLOCK = re.compile(r"<url>(.*?)</url>", re.S)
SITEMAP_LOC = re.compile(r"<sitemap>\s*<loc>([^<]+)</loc>", re.S)
LOC = re.compile(r"<loc>([^<]+)</loc>")
LASTMOD = re.compile(r"<lastmod>([^<]+)</lastmod>")
STATES = "nsw|vic|qld|wa|sa|tas|act|nt"
ADDR_TAIL = re.compile(rf"-({STATES})-(\d{{4}})(?:-[a-z0-9]+)?$")

ENTITY_PATHS = {
    "real-estate-agent": "agent",
    "real-estate-agency": "agency",
    "mortgage-broker": "broker",
}


def group_name(url):
    m = re.search(r"sitemap-(.+?)\.xml", url)
    return m.group(1) if m else url


def fetch(url):
    status, body = get(url, delay=config.SITEMAP_DELAY)
    if status != 200 or not body:
        raise RuntimeError(f"Incomplete sitemap fetch: {status} {url}; no completed snapshot will be written")
    root = ET.fromstring(body)
    if root.tag.rsplit("}", 1)[-1] not in {"urlset", "sitemapindex"}:
        raise ValueError(f"Not a sitemap: {url}")
    return body


def child_sitemaps(xml):
    root = ET.fromstring(xml)
    if root.tag.rsplit("}", 1)[-1] != "sitemapindex":
        return []
    return [n.text.strip() for item in root for n in item
            if n.tag.rsplit("}", 1)[-1] == "loc" and n.text]


def iter_urls(xml):
    root = ET.fromstring(xml)
    if root.tag.rsplit("}", 1)[-1] != "urlset":
        raise ValueError("Expected a URL sitemap, got a nested index")
    for item in root:
        values = {n.tag.rsplit("}", 1)[-1]: (n.text or "").strip() for n in item}
        if values.get("loc"):
            yield values["loc"], values.get("lastmod", "")


def code_of(slug):
    return slug.rsplit("-", 1)[-1] if "-" in slug else slug


def name_of(slug):
    parts = slug.split("-")
    return " ".join(parts[:-1]).title() if len(parts) > 1 else slug


def state_postcode(slug):
    m = ADDR_TAIL.search(slug)
    return (m.group(1).upper(), m.group(2)) if m else ("", "")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-children", type=int, default=0,
                    help="testing: only read the first N child sitemaps per group")
    ap.add_argument("--skip-properties", action="store_true")
    ap.add_argument("--entities-only", action="store_true", help="Collect complete agent/agency/broker inventory; skip listings and geography")
    args = ap.parse_args()
    if args.max_children < 0:
        ap.error("max-children must be nonnegative")
    skip_props = args.skip_properties or config.SKIP_PROPERTIES

    today = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    namespace = "sitemaps_partial" if args.max_children else "sitemaps"
    out = os.path.join(config.DATA_DIR, namespace, today)
    bulk = os.path.join(config.DATA_DIR, "_bulk", f"sitemaps-{today}")
    old_manifest = os.path.join(out, "manifest.json")
    if args.entities_only and not args.max_children and os.path.exists(old_manifest):
        with open(old_manifest, encoding="utf-8") as f:
            previous_manifest = json.load(f)
        if previous_manifest.get("entity_scope_complete") and not previous_manifest.get("entities_only", True):
            print(f"Reusing today's broader complete snapshot: {out} (preserving listing/property data)")
            return
    os.makedirs(out, exist_ok=True)
    os.makedirs(bulk, exist_ok=True)

    root = fetch(f"{config.BASE}/sitemap.xml")
    groups = child_sitemaps(root)
    if not groups:
        raise ValueError("Root sitemap has no groups")
    entity_groups = {"sales-agents", "agencies-sales", "agencies-leasing", "finance-agents"}
    if not entity_groups <= {group_name(g) for g in groups}:
        raise ValueError("Expected profile sitemap groups missing: review changed sitemap structure")
    if args.entities_only:
        groups = [g for g in groups if group_name(g) in entity_groups]
    print(f"{len(groups)} sitemap groups")

    entities = {}  # (type, slug) -> dict
    agency_listings = collections.defaultdict(collections.Counter)
    localities = {}
    props = collections.Counter()
    group_counts = []
    bulk_files = {}

    def bulk_writer(group):
        if group not in bulk_files:
            f = gzip.open(os.path.join(bulk, f"{group}.csv.gz"), "wt", newline="", encoding="utf-8")
            w = csv.writer(f)
            w.writerow(["url", "lastmod"])
            bulk_files[group] = (f, w)
        return bulk_files[group][1]

    for gurl in groups:
        group = group_name(gurl)
        if group == "properties" and skip_props:
            print(f"- {group}: skipped")
            continue
        idx = fetch(gurl)
        children = child_sitemaps(idx) or [gurl]
        if args.max_children:
            children = children[: args.max_children]
        n_urls = 0
        is_bulk = group.startswith(config.BULK_GROUPS_PREFIXES)
        for i, child in enumerate(children, 1):
            xml = idx if child == gurl else fetch(child)
            for url, lastmod in iter_urls(xml):
                n_urls += 1
                path = urlsplit(url).path.strip("/").split("/")
                if is_bulk:
                    bulk_writer(group).writerow([url, lastmod])
                head = path[0] if path else ""
                if head in ENTITY_PATHS and "property-listings" in path[2:4]:
                    agency_listings[path[1]][group] += 1
                elif head in ENTITY_PATHS and len(path) >= 2:
                    etype = ENTITY_PATHS[head]
                    slug = path[1]
                    e = entities.setdefault((etype, code_of(slug)), {
                        "entity_type": etype, "code": code_of(slug), "slug": slug,
                        "name_from_slug": name_of(slug), "verticals": set(),
                        "pages": set(), "groups": set(), "lastmod_max": ""})
                    if len(slug) > len(e["slug"]):
                        e["slug"], e["name_from_slug"] = slug, name_of(slug)
                    if len(path) >= 3:
                        e["verticals"].add(path[2])
                    if len(path) >= 4:
                        e["pages"].add(f"{path[2]}/{path[3]}")
                    e["groups"].add(group)
                    e["lastmod_max"] = max(e["lastmod_max"], lastmod)
                elif head == "property" and len(path) >= 2:
                    props[state_postcode(path[1])] += 1
                elif head == "real-estate-profile" and len(path) >= 3:
                    vertical, slug = path[1], path[2]
                    loc = localities.setdefault((vertical, slug), {
                        "vertical": vertical, "slug": slug, "subpages": set()})
                    if len(path) >= 4:
                        loc["subpages"].add(path[3])
            if len(children) > 5 and i % 25 == 0:
                print(f"  {group}: {i}/{len(children)} files, {n_urls:,} urls")
        group_counts.append((group, len(children), n_urls))
        print(f"- {group}: {len(children)} files, {n_urls:,} urls")

    for f, _ in bulk_files.values():
        f.close()

    # ---- write outputs -------------------------------------------------
    ent_path = os.path.join(out, "entities.csv.gz")
    cols = ["entity_type", "code", "slug", "name_from_slug", "verticals", "pages",
            "has_reviews_page", "has_properties_page", "groups", "lastmod_max"]
    with gzip.open(ent_path, "wt", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for e in sorted(entities.values(), key=lambda e: (e["entity_type"], e["slug"])):
            pages = e["pages"]
            w.writerow([e["entity_type"], e["code"], e["slug"], e["name_from_slug"],
                        ";".join(sorted(e["verticals"])), ";".join(sorted(pages)),
                        int(any(p.endswith("/reviews") for p in pages)),
                        int(any(p.endswith("/properties") for p in pages)),
                        ";".join(sorted(e["groups"])), e["lastmod_max"]])

    listing_groups = sorted({g for c in agency_listings.values() for g in c})
    with open(os.path.join(out, "agency_listings.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["agency_slug"] + listing_groups + ["total"])
        for slug, c in sorted(agency_listings.items(), key=lambda kv: -sum(kv[1].values())):
            w.writerow([slug] + [c.get(g, 0) for g in listing_groups] + [sum(c.values())])

    with open(os.path.join(out, "localities.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["vertical", "slug", "state", "postcode", "subpages"])
        for loc in sorted(localities.values(), key=lambda l: (l["vertical"], l["slug"])):
            st, pc = state_postcode(loc["slug"])
            w.writerow([loc["vertical"], loc["slug"], st, pc, ";".join(sorted(loc["subpages"]))])

    with open(os.path.join(out, "properties_by_postcode.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["state", "postcode", "property_pages"])
        for (st, pc), n in sorted(props.items()):
            w.writerow([st, pc, n])

    with open(os.path.join(out, "group_counts.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["group", "child_sitemaps", "urls"])
        w.writerows(group_counts)

    # ---- compare with previous snapshot --------------------------------
    current = {(e["entity_type"], e["code"]): e["slug"] for e in entities.values()}
    prev_dirs = sorted(d for d in glob.glob(os.path.join(config.DATA_DIR, "sitemaps", "*-*-*"))
                       if os.path.basename(d) < today
                       and os.path.exists(os.path.join(d, "entities.csv.gz"))
                       and os.path.exists(os.path.join(d, "manifest.json"))
                       and json.load(open(os.path.join(d, "manifest.json"))).get("entity_scope_complete"))
    added = removed = []
    if prev_dirs and not args.max_children:
        with gzip.open(os.path.join(prev_dirs[-1], "entities.csv.gz"), "rt", encoding="utf-8") as f:
            prev = {(r["entity_type"], r["code"]): r["slug"] for r in csv.DictReader(f)}
        added = sorted(set(current) - set(prev))
        removed = sorted(set(prev) - set(current))
        with open(os.path.join(out, "entity_changes.csv"), "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["change", "entity_type", "code", "slug", "since_snapshot"])
            base = os.path.basename(prev_dirs[-1])
            for k in added:
                w.writerow(["added", k[0], k[1], current[k], base])
            for k in removed:
                w.writerow(["removed", k[0], k[1], prev[k], base])

    by_type = collections.Counter(e["entity_type"] for e in entities.values())
    with_reviews = collections.Counter(
        e["entity_type"] for e in entities.values()
        if any(p.endswith("/reviews") for p in e["pages"]))
    gc = {g: n for g, _, n in group_counts}
    row = {
        "date": today,
        "agents": by_type["agent"], "agencies": by_type["agency"], "brokers": by_type["broker"],
        "agents_with_reviews_page": with_reviews["agent"],
        "agencies_with_reviews_page": with_reviews["agency"],
        "entities_added": len(added), "entities_removed": len(removed),
        "listing_urls_sales_active": sum(n for g, n in gc.items() if g.startswith("sales-listings-active")) if not args.entities_only else "",
        "listing_urls_sales_sold": sum(n for g, n in gc.items() if g.startswith("sales-listings-sold")) if not args.entities_only else "",
        "listing_urls_leasing": sum(n for g, n in gc.items() if g.startswith("leasing-listings")) if not args.entities_only else "",
        "property_urls": gc.get("properties", ""),
        "partial_run": int(bool(args.max_children) or skip_props or args.entities_only),
    }
    hist = os.path.join(config.DATA_DIR, namespace, "history.csv")
    history = []
    if os.path.exists(hist):
        with open(hist, newline="", encoding="utf-8") as f:
            history = [r for r in csv.DictReader(f) if r["date"] != today]
    with open(hist, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(row))
        w.writeheader()
        w.writerows(history)
        w.writerow(row)
    with open(os.path.join(out, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump({"snapshot_date": today, "entity_scope_complete": not bool(args.max_children),
                   "groups_collected": [g for g, _, _ in group_counts], "entities_only": args.entities_only,
                   "properties_skipped": skip_props or args.entities_only,
                   "notes": "Sitemap membership is not subscription status, activity, or verified churn."}, f, indent=2)
    print("done:", row)


if __name__ == "__main__":
    try:
        main()
    except Blocked as e:
        print(f"Blocked by the site: {e}", file=sys.stderr)
        sys.exit(3)
