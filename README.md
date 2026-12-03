# rma-analysis

Outside-in data on RateMyAgent (Renowned, ASX: RMY): how many agents, agencies and brokers are on the platform, how that changes week to week, and (once access is granted) everything on each profile.

No packages to install; it only uses standard Python.

## 1. Sitemap tracker (works now)

RateMyAgent publishes sitemaps listing every public profile, listing and suburb page. Each run saves:

| File (in `data/sitemaps/DATE/`) | What it tells you |
|---|---|
| `entities.csv.gz` | Every agent, agency and mortgage broker profile: code, name, sales/leasing, whether it has a reviews page and a properties page |
| `entity_changes.csv` | Profiles added or removed since the previous snapshot |
| `agency_listings.csv` | Number of active sales, sold and leasing listing pages per agency |
| `localities.csv` | Suburb pages by state and postcode |
| `properties_by_postcode.csv` | Property pages per postcode |
| `group_counts.csv` | URL count for every sitemap |
| `data/sitemaps/history.csv` | **The time series**: one row per run with totals, adds and removals |

The full listing and property URL lists are too large for the repo, so they're attached to a GitHub Release named `sitemaps-DATE`.

**Automated:** point the Cloudflare scheduler at the workflow **"RMA sitemap snapshot"** (`sitemaps.yml`). Weekly is plenty. A full run with properties takes roughly 30–60 minutes.

**On your PC:** double-click `run_sitemaps.bat` (skips the big property sitemap).

## 2. Profile collector (needs Renowned to allowlist us)

Profile pages are behind bot protection and refuse our crawler with **403 Forbidden**. The crawler always identifies itself honestly as:

```
hdcp-research-bot/1.0 (+https://hdcp.com.au)
```

Ask Renowned to allowlist that User-Agent and agree a request rate. To check whether it's working, double-click `test_access.bat`. It tries 5 pages and tells you **ACCESS OK** or **NOT ALLOWLISTED YET**.

Once allowed, run the workflow **"RMA profile collection"** (`profiles.yml`). It keeps everything each page carries: all the embedded app data (ratings, review counts, sales, awards, profile features and anything else the page loads), structured data and page tags. Raw data goes to a Release named `profiles-DATE`. `data/profiles/DATE/field_inventory.csv` lists every field found, how often it appears and example values, so we can choose what to analyse.

Defaults: 10 parallel jobs, 2 seconds between requests each (about 5 pages per second overall). An overview-only run of ~80k pages takes about 4.5 hours. Reviews and properties pages are better collected as separate runs (`pages` input) so no job exceeds GitHub's 6-hour limit.

Settings (crawler name, delays) live in `rma/config.py`.
