"""Render public profiles in a real Chromium session, with bounded diagnostics.

Uses the browser's normal network stack, JavaScript, cookies and user agent.
Does not solve CAPTCHAs, conceal automation or circumvent an access denial.
"""
import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path
import re
import sys
import time

from .http import Blocked, robots_delay, validate_url


CHALLENGE = re.compile(
    r"verify (?:that )?you (?:are|'re) human|checking your browser|"
    r"just a moment|access denied|you have been blocked|"
    r"unusual traffic|complete the (?:security check|captcha)|"
    r"please enable javascript and cookies to continue", re.I)


def classify(status, title, text):
    if status in (401, 403, 429):
        return "access_refused"
    # Restrict text matching to short interstitials, not long review content.
    if CHALLENGE.search(title or "") or (len(text) < 3000 and CHALLENGE.search(text)):
        return "verification_required"
    return None


class BrowserFetcher:
    def __init__(self, *, headed=False, timeout_ms=30000, ready_ms=15000,
                 diagnostics="data/_bulk/browser-diagnostics", playwright_factory=None):
        self.headed, self.timeout_ms, self.ready_ms = headed, timeout_ms, ready_ms
        self.diagnostics = Path(diagnostics)
        self.factory = playwright_factory
        self.runtime = self.browser = self.context = self.page = None
        self.last_metadata = {}
        self.server_html = None
        self.last_request_at = None
        self.responses = []
        self.blocked_redirect = None

    def __enter__(self):
        if self.factory is None:
            try:
                from playwright.sync_api import sync_playwright
            except ImportError as exc:
                raise RuntimeError("Install browser mode: pip install -r requirements-browser.txt; python -m playwright install chromium") from exc
            self.factory = sync_playwright
        try:
            self.runtime = self.factory().start()
            self.browser = self.runtime.chromium.launch(headless=not self.headed)
            self.context = self.browser.new_context(viewport={"width": 1440, "height": 1000},
                                                    locale="en-AU", accept_downloads=False)
            self.page = self.context.new_page()
            self.page.on("response", self._response)
            self.page.route("**/*", self._route)
        except Exception:
            self.close()
            raise
        return self

    def close(self):
        for obj in (self.context, self.browser, self.runtime):
            if obj is not None:
                try:
                    obj.stop() if obj is self.runtime else obj.close()
                except Exception:
                    pass
        self.page = self.context = self.browser = self.runtime = None

    def __exit__(self, *args):
        self.close()

    def _route(self, route):
        request = route.request
        if request.is_navigation_request() and request.frame == self.page.main_frame:
            try:
                validate_url(request.url)
            except ValueError:
                self.blocked_redirect = "Main-frame navigation left the allowed Australian public host"
                route.abort()
                return
        # Let the site's own normal scripts, images and API calls render it.
        # No direct replay of API calls or collection from private endpoints.
        route.continue_()

    def _response(self, response):
        request = response.request
        if request.is_navigation_request() and request.frame == self.page.main_frame:
            self.responses.append({"url": response.url, "status": response.status})

    def _capture(self, url, reason):
        key = hashlib.sha256(url.encode()).hexdigest()[:16]
        self.diagnostics.mkdir(parents=True, exist_ok=True)
        base = self.diagnostics / key
        paths = {}
        for suffix, capture in (("html", lambda: base.with_suffix(".html").write_text(self.page.content(), encoding="utf-8")),
                                ("png", lambda: self.page.screenshot(path=str(base.with_suffix(".png")), timeout=5000))):
            try:
                capture()
                paths[suffix] = str(base.with_suffix("." + suffix))
            except Exception:
                pass
        self.last_metadata.update({"failure_reason": reason, "diagnostics": paths})
        base.with_suffix(".json").write_text(json.dumps(self.last_metadata, indent=2), encoding="utf-8")

    def get(self, url, delay=3):
        self.responses, self.blocked_redirect = [], None
        self.server_html = None
        self.last_metadata = {"transport": "browser", "engine": "chromium", "headed": self.headed,
                              "requested_url": url, "observed_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                              "readiness": "pending"}
        validate_url(url)
        delay = max(delay, robots_delay(url))
        if self.last_request_at is not None:
            time.sleep(max(0, delay - (time.monotonic() - self.last_request_at)))
        self.last_request_at = time.monotonic()
        try:
            response = self.page.goto(url, wait_until="domcontentloaded", timeout=self.timeout_ms)
            status = response.status if response else None
            if response is not None:
                self.server_html = response.text()
            title = self.page.title()
            text = self.page.locator("body").inner_text(timeout=5000)
            self.last_metadata.update({"http_status": status, "title": title, "final_url": self.page.url})
            refusal = classify(status, title, text)
            if refusal:
                raise Blocked(refusal, status=status)
            if status in (404, 410):
                self.last_metadata["readiness"] = "not_found"
                return status, None
            if status != 200:
                raise RuntimeError(f"Unexpected browser response: HTTP {status}")
            # Wait for the visible profile heading. Avoid networkidle: tracking
            # requests can run indefinitely after a usable page has rendered.
            self.page.locator("h1").first.wait_for(state="visible", timeout=self.ready_ms)
            # Capture normal asynchronous hydration after the heading appears.
            self.page.wait_for_timeout(1500)
            validate_url(self.page.url)
            if self.blocked_redirect:
                raise RuntimeError(self.blocked_redirect)
            status = self.responses[-1]["status"] if self.responses else status
            title = self.page.title()
            text = self.page.locator("body").inner_text(timeout=5000)
            self.last_metadata.update({"http_status": status, "title": title, "final_url": self.page.url,
                                       "document_responses": self.responses})
            refusal = classify(status, title, text)
            if refusal:
                raise Blocked(refusal, status=status)
            if status != 200:
                raise RuntimeError(f"Document changed to HTTP {status}")
            self.last_metadata["readiness"] = "heading_rendered"
            return status, self.page.content()
        except Blocked:
            self.last_metadata["readiness"] = "blocked"
            self._capture(url, "access_refused_or_verification_required")
            raise
        except Exception as exc:
            self.last_metadata["readiness"] = "failed"
            self.last_metadata["error_type"] = type(exc).__name__
            self._capture(url, "navigation_or_rendering_failed")
            raise RuntimeError(f"Browser navigation/rendering failed ({type(exc).__name__}); see diagnostics") from exc


def main():
    """One public-profile probe; no inventory crawl and no subscription claims."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("url")
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--output", default="data/_bulk/browser-probe")
    args = ap.parse_args()
    validate_url(args.url)
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    result = {"url": args.url, "outcome": "failed"}
    code = 2
    try:
        with BrowserFetcher(headed=args.headed, diagnostics=out) as browser:
            try:
                status, body = browser.get(args.url)
                if status == 200 and body:
                    (out / "rendered.html").write_text(body, encoding="utf-8")
                    (out / "server.html").write_text(browser.server_html or "", encoding="utf-8")
                    # Validate actual subject extraction, not just successful loading.
                    from .profiles import extract
                    from .normalise import normalise
                    from urllib.parse import urlsplit
                    parts = urlsplit(args.url).path.strip("/").split("/")
                    record = {"entity_type": "agent", "code": parts[1].rsplit("-", 1)[-1],
                              "url": args.url, "page": parts[-1], "vertical": parts[-2], "status": status,
                              "fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(), **extract(body, browser.server_html)}
                    config = json.loads(Path("config/analysis.json").read_text())
                    agent = normalise(record, config)
                    result["profile_parsed"] = agent is not None
                    result["outcome"] = "profile_accessible" if agent is not None else "page_loaded_but_profile_unparsed"
                    if agent is not None:
                        (out / "agent.json").write_text(json.dumps(agent, indent=2), encoding="utf-8")
                        code = 0
                else:
                    result["outcome"] = "not_found"
            except Blocked as exc:
                result.update({"outcome": "blocked", "error": str(exc), "http_status": exc.status})
                code = 3
            finally:
                result["browser"] = browser.last_metadata
    except Exception as exc:
        result["error"] = str(exc)
    (out / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    message = f"Browser probe: {result['outcome']}. This is a single-profile access check, not a national crawl."
    (out / "summary.md").write_text(message + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
