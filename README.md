# RateMyAgent investment monitor

A Python program that runs in **GitHub Actions** and builds an outside-in dataset on Australian RateMyAgent / Renowned (ASX: RMY). No paid scraping service or database server is needed. Python 3.12+. Browser collection uses Playwright and Chromium; sitemaps, HTTP collection and analysis use the standard library.

**Current status:** the sitemap collector has been tested against the live site. A complete entity inventory is included in `data/sitemaps/2026-12-03/` (snapshot date is UTC): **38,500 agents, 9,561 agencies and 993 mortgage brokers**. These are distinct sitemap profile codes, not verified active or paying accounts. Direct HTTP profile requests returned **403 Forbidden** during live testing. Real Chromium browser mode is now the default. The [live GitHub browser check](https://github.com/hdcapital/rma-analysis/actions/runs/47229175892) on 4 December 2026 (Australia/Sydney) also returned **403**, with a DataDome CAPTCHA page. The rendered HTML and screenshot are saved in that run’s diagnostics artifact. Switching to Chromium alone did not resolve access from GitHub. A visible local-browser helper is included, but local access has not been verified. The profile extraction and investment reporting pipeline passes synthetic tests, but its field mappings still need validation on accessible real profiles. It is not currently producing live subscriber, tier or churn figures.

## One-click Windows version

Extract the ZIP, then double-click **RUN_RMA.bat**. It installs Python through Windows App Installer if needed, creates a local environment, installs Chromium, refreshes the inventory, collects up to 100 profile pages in a visible browser, and opens the report. Internet is required. First setup takes several minutes. Keep the extracted folder to retain snapshots; each run makes a new snapshot. Edit `local-settings.json` to change the page limit (0 means all) and delay. `logs/` contains setup and run output. If the site requests verification, the local browser now waits up to three minutes for you to complete the site's own check. It resumes only once the requested profile returns HTTP 200. A dedicated `.browser-profile/` folder keeps this program's session between runs; your personal Chrome profile is not used. Close the browser if it only shows a block. Access failures open a status page with diagnostics, and a wholly blocked run skips analysis cleanly. This does not remove the live access limitation described above. See `START_HERE.txt`.

## Start here — GitHub only

1. Open [Actions](https://github.com/hdcapital/rma-analysis/actions).
2. Choose **RMA sitemap snapshot → Run workflow**. Leave “skip properties” ticked for a quicker run. The inventory and history are saved under `data/sitemaps/`. A weekly GitHub schedule is already included (Sunday 18:43 UTC).
3. First choose **RMA browser access check → Run workflow**. It tries one public profile and saves `result.json`, rendered HTML and failure screenshots in the **browser-access-diagnostics** artifact. A green result means that profile loaded and parsed, not that its tier mappings are verified. Then choose **RMA profile collection → Run workflow**, with `transport=browser`, `types=agent`, `pages=overview`, `shards=1`, `delay=3`, `limit=5`. A refusal fails the run and preserves diagnostics; it never generates a zero-subscriber result.
4. When profile access works, inspect the `field_inventory.csv` artifact and check the extracted fields against a few real profiles. Configure mappings as described below. Then use `limit=1000` for a repeatable sample, or `limit=0` for the entire eligible inventory.
5. Enable the monthly schedule by setting **Settings → Secrets and variables → Actions → Variables → New repository variable**: `RMA_PROFILE_ACCESS = enabled`. The monthly run is on the 2nd at 18:17 UTC (the 3rd in eastern Australia), using one job, a three-second delay and a 1,000-page sample. It remains disabled until this variable is set. Edit the workflow defaults if you want a different recurring sample size.
6. After a successful profile run, read the **Actions run summary** and download **investor-reports-…**. Unzip it and open **report.html**. Tables are searchable and sortable, and can be downloaded as CSVs. Normalised snapshots and reports are also committed under `data/analysis/`, so subsequent runs can compare them.

If Actions says repository writes are restricted, allow **Read and write permissions** under Settings → Actions → General → Workflow permissions. Branch protection may require the bot to use a dedicated writable branch. Schedules run from the default branch; GitHub can delay schedules or disable them after inactivity in public repositories.

## What it produces

| Your research question | Output | Interpretation |
|---|---|---|
| Branded/premium profiles, gallery, video testimonials | `agents.csv`, `tiers.csv`, field evidence and confidence | Subject-scoped explicit plan labels or positive premium/branded flags; gallery/video alone do not establish payment. Unknown stays unknown. |
| New paying agents, churn, upgrades/downgrades | `changes.csv`, `cohorts.csv`, `trend.csv` | First observed paid is separate from conversion. Explicit paid → free is **possible** churn. Missing profiles and disappearing features are not churn. |
| Review dates and early warning | `review_dates.csv`, `review_watchlist.csv` | Latest visible review, exact/approximate date, review-count change per 30 days, paid profiles with no count growth, and old reviews before possible churn. |
| Active versus dormant | `agents.csv`, `states.csv` | Recent review observed / only old reviews observed / no reviews / unknown. Old visible reviews alone do not prove dormancy. |
| Agency / franchise concentration | `franchises.csv`, agency and agency code in `agents.csv` | Counts and share of observed paid proxies by configured franchise name patterns. Unmatched agencies are “Other / unclassified”, not assumed independent. |
| State penetration | `states.csv` and `config/licensed_agents.csv` | State comes from the agent's own profile, not a sold property's address. Supply dated, sourced, comparable licence counts to calculate observed profiles per licence. |
| Leaderboards / awards versus paying | `award_entries.csv`, `awards_comparison.csv` | Store subject-scoped award and leaderboard entries and compare paid-proxy incidence. Unknown awards are separate from an explicitly empty list. |
| Sales, prices and days on market | `sales.csv`, headline metrics in `agents.csv` | Public structured metrics and visible sold cards. Asking/guide prices are not treated as sold prices. Unavailable prices/DOM stay blank. |
| Bottom-up ARR and reported revenue | State/tier/franchise list-price scenario columns; `revenue_comparison.csv` | Observed paid proxies × annual prices. **Not actual ARR or a national revenue estimate.** Optional comparable revenue input is explicitly labelled as a sample ratio. |
| Data quality / audit trail | `field_coverage.csv`, `fetch_failures.csv`, `summary.json`, `snapshot.json.gz` | Source URL, observation time, per-field extraction source, conflicts, record hash, config version, attempted/planned pages, inventory denominator and received/expected shards. |

The HTML report includes all these tables. Empty tables have a `no_rows` header rather than fabricated records. No profile data means **no analytical snapshot**.

## Browser mode

Browser collection is now the default in both the CLI and GitHub profile workflow. It launches **real Chromium**, executes JavaScript, waits for the visible heading, and retains the same browser context (including normal cookies) between profile visits within a shard. It saves the rendered DOM and preserves original server-embedded JSON if hydration removes it. Each page records its transport, final URL, browser readiness and main-document status.

On GitHub, browser installation is automatic. Select `transport=http` to use the original HTTP collector. A scheduled run also uses the browser once `RMA_PROFILE_ACCESS=enabled` is set; it remains gated until access is established.

For a visible browser on your computer:

```bash
python -m pip install -r requirements-browser.txt
python -m playwright install chromium
python -m rma.browser https://www.ratemyagent.com.au/real-estate-agent/jacob-hosking-dc601/sales/overview --headed
```

On Windows, double-click **install_browser.bat**, then **test_access.bat**. The access check does not need a sitemap inventory. For collection, add `--headed` to the usual `python -m rma.profiles` command. Headed mode needs a desktop; GitHub uses headless Chromium.

The browser uses Chromium's actual user agent and normal session cookies. It does not modify automation fingerprints, use rotating proxies, import login sessions or solve CAPTCHAs. Unattended runs stop on 401/403/429 or a verification page. Local headed runs may wait for manual verification (`--verification-wait 180`); 401/429 still stop immediately. Persistent refusals save diagnostics and stop. The program never clicks or solves a live CAPTCHA. A heading timeout is a rendering failure, not an empty profile. Failed attempts never count as subscriber churn. Browser tests exercise real JavaScript rendering against intercepted local fixtures; the separate live probe tests access from GitHub without a bulk crawl.

## Access and collection behaviour

The HTTP collector and robots checks identify the research crawler as:

```text
hdcp-research-bot/1.0 (+https://hdcp.com.au)
```

If normal browser access is also refused, profile access needs Renowned to permit collection, for example by allowlisting the requests and agreeing a rate, or by providing an authorised HTML/data export. It may need to allow the runner's source IP as well as the User-Agent. The program does not bypass access restrictions or replay private API calls. Browser mode lets the site's own scripts make the requests needed to display a public page. Both transports check `robots.txt` and restrict main-document navigation to the public Australian HTTPS host. The HTTP transport retries transient failures with backoff/Retry-After; browser navigation is bounded and records failures without retrying them. Both stop on access refusals.

Manual profile jobs can use 1–10 shards; at most **two** run concurrently. A shard number is a partition, not necessarily a simultaneous worker. Overall concurrent request rate is at most `2 / delay`, and initially `1 / delay` with the default one-job setting. Keep it within the agreed rate. Full collections may exceed GitHub's six-hour per-job limit: use more shards, or smaller runs. There is no automatic crawl through every historical review or property page: the collector saves the requested overview/reviews/properties page and the server-embedded data visible there, without inventing pagination/API endpoints. Review and property histories are always marked incomplete.

Raw compressed HTML/JSON, browser failure diagnostics and field inventories are saved as Actions artifacts (90-day retention for collections; 14 days for the one-page browser check, subject to repository settings). Download raw artifacts if you need a permanent archive. Normalised snapshots remain in Git history. The existing sitemap workflow additionally preserves large listing/property URL lists in GitHub Releases. Repository contents and Releases have this repository's visibility.

The limit is **pages per shard**, not agents. An overview-only one-shard 1,000-page run provides up to 1,000 agent observations. The deterministic hash ordering avoids an alphabetical sample and usually revisits the same panel. Additions/removals can move the sample boundary; coverage and matched counts are reported and no national extrapolation is performed. Sales and leasing versions of the same agent are deduplicated by stable profile code; investment analysis currently uses sales-agent overviews only. Agencies and brokers remain available in the raw collector and sitemap inventory.

## Tier and ARR assumptions

`config/analysis.json` contains the assumptions, date and source. The initial **illustrative annual list-price scenarios in AUD** are:

| Observed plan | Annual billing / monthly billing for a year |
|---|---:|
| Build | $648–$720 |
| Amplify | $1,296–$1,440 |
| Attract | $1,458–$1,620 |
| Positive paid feature, exact plan unknown | $648–$1,620 |

Source: [Renowned Australian pricing](https://renowned.com/au/pricing), checked 4 December 2026. These endpoints are pricing scenarios, not statistical confidence bounds. The tax basis is unverified; no GST adjustment is made. Refresh the numbers before relying on them. `realisation_factor` lets you model discounts, but cannot resolve trial accounts, agency/network bundles, legacy pricing or separate products. Multiple paid-looking agents might share one agency contract. Unknown tiers are excluded, so a displayed dollar figure is neither a verified lower nor upper bound on company revenue. Premium is not assumed to distinguish Amplify from Attract.

Populate `config/reported_revenue.csv` only with a sourced annualised revenue figure and clearly stated scope. Comparing an Australian agent sample with whole-group/global or advertising revenue would not be a reconciliation. The program does not scrape or invent a reported-revenue figure.

`config/licensed_agents.csv` deliberately starts blank: each state must have a positive count, date, definition and source. Agent licences, certificates, representatives, corporate licences and actively trading agents are different populations. Use a consistent denominator; otherwise the ratio is not market penetration. A sampled numerator is not national/state-wide penetration even with a good denominator.

## Validate and adapt profile extraction

The live profile schema is **not yet validated**. A successful browser load still needs the field checks below before the metrics can be trusted. Do this before interpreting the results:

1. Obtain a small successful collection with known free and paid profiles. Download a raw `shard-XX.jsonl.gz` and inspect `field_inventory.csv`.
2. Inspect the agent's own object in `ng_state` or JSON-LD. Automatic selection requires the object's `agentCode`, `agentId`, `code`, `id`, `profileCode` or canonical URL to match the current profile. Competitor objects cannot supply the subject's plan. JSON objects keyed only by a parent code, or using an unrecognised identity field, require a small adapter change in `rma/normalise.py` after inspecting the real schema.
3. If necessary, configure `profile_object_paths` (absolute JSON pointers into the collected record, with `*` matching one dict/list level). Set `field_paths` to pointers **relative to each matched profile object**. Identity checks still apply to configured roots.

Illustrative configuration only — replace with the actual observed schema:

```json
{
  "profile_object_paths": ["/ng_state/response/body/agent"],
  "field_paths": {
    "explicit_tier": ["/subscription/planName"],
    "state": ["/address/state"],
    "review_count": ["/stats/reviewsTotal"]
  }
}
```

4. Check `field_coverage.csv` and individual evidence paths. Conflicting values become unknown. Unknown state is retained. A page that cannot be identified as a profile is rejected, even if its HTTP status is 200.
5. Add a de-identified real fixture to `tests/` once access permits it. Current fixtures are synthetic, and the HTML fallback is based on publicly indexed profile structure, not an accessible live HTML validation.

Changing analysis configuration changes its hash and suppresses cross-version tier transitions. Reprocess old raw snapshots with the same configuration if you want a comparable series. Comparisons over gaps longer than 62 days are suppressed. Cohorts are **first-observed-paid cohorts**, with latest snapshot per calendar month and explicit coverage; they are not acquisition cohorts. Dates describe observation endpoints, not exact dates of subscription changes.

## Run on a computer

From this repository's folder:

```bash
python -m pip install -r requirements-browser.txt
python -m playwright install chromium
python -m rma.sitemaps --entities-only
python -m rma.profiles --types agent --pages overview --limit 5 --delay 3 --snapshot-id check-001
python -m rma.inventory data/_bulk/profiles-check-001
python -m rma.analyse data/_bulk/profiles-check-001 --snapshot-id check-001
```

For visible review/property pages as well, use `--pages overview,reviews,properties` and increase the page limit. Analyse the combined collection with overviews; a reviews-only run cannot independently create an agent snapshot.

Reusing the same `--snapshot-id`, shard settings and local raw directory skips previously successful URLs. Failed URLs can be retried. A corrupt gzip checkpoint fails loudly instead of silently discarding data. GitHub re-runs do **not** automatically restore an earlier run's raw artifacts: download those first if resuming locally. Each new workflow run has a unique snapshot identifier, including runs on the same day. Limited sitemap tests use a separate `sitemaps_partial/` directory and cannot replace the complete baseline. Failed sitemap fetches never produce a completed inventory. Same-day sitemap history is updated rather than appended twice.

Windows helpers `run_sitemaps.bat`, `install_browser.bat` and `test_access.bat` are available.

## Tests and example report

```bash
python -m unittest discover -s tests -v
python -m rma.demo --output demo-output
```

Open `demo-output/analysis/demo-2026-12/report.html`. It is prominently marked **ILLUSTRATIVE DEMO — NOT LIVE DATA**. The Tests workflow also provides this report as an artifact. Fixtures exercise extraction, subject isolation, date precision, observed-versus-missing status, pricing, cohorts, CSV safety, source validation and the complete two-month reporting flow. They do not establish that the currently blocked production profile schema matches the candidate field aliases.

## Source references

- [Public sitemap](https://www.ratemyagent.com.au/sitemap.xml) and [robots.txt](https://www.ratemyagent.com.au/robots.txt): tested directly.
- [RateMyAgent FAQ](https://www.ratemyagent.com.au/faq): reviews and award eligibility are not evidence of payment.
- [Renowned pricing](https://renowned.com/au/pricing): current plan names and illustrative prices.
- [RateMyAgent premium profile explanation](https://www.ratemyagent.com.au/blog/post/premium-profile): historical product description; not used as current pricing.
- [GitHub workflow triggers](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow).

Browser implementation reference: [Playwright Python CI](https://playwright.dev/python/docs/ci), [browser installation](https://playwright.dev/python/docs/browsers), and [page navigation](https://playwright.dev/python/docs/api/class-page).
