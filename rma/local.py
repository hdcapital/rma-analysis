"""One-click desktop orchestration; output and history remain in this folder."""
import datetime as dt
import html
import gzip
import json
from pathlib import Path
import subprocess
import sys
import uuid
import webbrowser

ROOT = Path(__file__).resolve().parent.parent


def settings(path):
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    limit, delay = value.get("page_limit", 100), value.get("delay_seconds", 3)
    if type(limit) is not int or limit < 0:
        raise ValueError("page_limit must be a whole number >= 0 (0 means all pages).")
    if type(delay) not in (float, int) or not 1 <= delay <= 3600:
        raise ValueError("delay_seconds must be between 1 and 3600.")
    if type(value.get("refresh_inventory", True)) is not bool:
        raise ValueError("refresh_inventory must be true or false.")
    wait = value.get("verification_wait_seconds", 180)
    if type(wait) not in (float, int) or not 0 <= wait <= 600:
        raise ValueError("verification_wait_seconds must be between 0 and 600.")
    return limit, delay, value.get("refresh_inventory", True), wait


def has_successful_overview(raw):
    for path in raw.glob("*.jsonl.gz"):
        with gzip.open(path, "rt", encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                if (r.get("status") == 200 and not r.get("error") and r.get("entity_type") == "agent"
                        and r.get("vertical") == "sales" and r.get("page") == "overview"):
                    return True
    return False


def command(module, *args):
    return subprocess.run([sys.executable, "-u", "-m", module, *map(str, args)], cwd=ROOT).returncode


def status_page(message, raw=None, report=None):
    links = []
    if report:
        links.append(f'<p><a href="{report.resolve().as_uri()}">Open the collected-data report</a></p>')
    if raw and raw.exists():
        for path in sorted(raw.rglob("*.png")) + sorted(raw.rglob("*.html")):
            links.append(f'<p><a href="{path.resolve().as_uri()}">{html.escape(path.name)}</a></p>')
    target = ROOT / "LAST_RUN.html"
    target.write_text('<!doctype html><meta charset="utf-8"><title>RateMyAgent run</title>'
                      '<style>body{font:18px system-ui;max-width:850px;margin:60px auto;padding:20px;line-height:1.6}a{color:#075ac5}</style>'
                      '<h1>RateMyAgent local run</h1><p>' + html.escape(message) + '</p>' + ''.join(links) +
                      '<p>Run RUN_RMA.bat again for a new snapshot. Keep this folder to retain your history.</p>', encoding="utf-8")
    webbrowser.open(target.resolve().as_uri())


def main():
    try:
        limit, delay, refresh, wait = settings(ROOT / "local-settings.json")
        print(f"Collecting up to {limit or 'all'} profile pages in a visible browser.", flush=True)
        if refresh:
            print("Refreshing the agent inventory...", flush=True)
            if command("rma.sitemaps", "--entities-only"):
                status_page("Inventory refresh failed. No profile collection was started. See the logs folder.")
                return 2
        snapshot = "local-" + dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6]
        raw = ROOT / "data" / "_bulk" / ("profiles-" + snapshot)
        result = command("rma.profiles", "--transport", "browser", "--headed", "--types", "agent",
                         "--verification-wait", wait, "--browser-profile", ROOT / ".browser-profile",
                         "--pages", "overview", "--limit", limit, "--delay", delay, "--snapshot-id", snapshot)
        report = ROOT / "data" / "analysis" / snapshot / "report.html"
        # Analyse genuine successes even if collection was interrupted; never invent an empty successful snapshot.
        if has_successful_overview(raw):
            command("rma.inventory", raw)
            analysed = command("rma.analyse", raw, "--snapshot-id", snapshot)
        else:
            analysed = 2
        if result == 0 and analysed == 0 and report.exists():
            print(f"Report saved: {report}", flush=True)
            webbrowser.open(report.resolve().as_uri())
            return 0
        if result == 3:
            message = "RateMyAgent refused this connection or verification did not finish. Collection stopped. No report is generated from blocked pages. If the browser only showed a block with no verification option, please share the saved screenshot below so the failure can be diagnosed."
        elif result:
            message = "Collection stopped because a page or the browser failed. Check the logs and any diagnostics below."
        else:
            message = "Pages were collected, but a usable analytical report could not be produced. Check the logs; the live profile field mappings may need updating."
        if report.exists():
            message += " A partial report is available for the profiles successfully collected."
        status_page(message, raw, report if report.exists() else None)
        return result or 2
    except Exception as exc:
        print(f"Local run failed: {exc}", flush=True)
        status_page(f"The run could not finish: {exc}. See the logs folder.")
        return 2


if __name__ == "__main__":
    sys.exit(main())
