import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from rma.browser import BrowserFetcher, classify
from rma.http import Blocked
from rma.profiles import extract
from rma.normalise import normalise

URL = "https://www.ratemyagent.com.au/real-estate-agent/fixture-aa111/sales/overview"


class BrowserTests(unittest.TestCase):
    def setup_browser(self, tmp, status=200):
        factory = MagicMock()
        runtime = factory.return_value.start.return_value
        page = runtime.chromium.launch.return_value.new_context.return_value.new_page.return_value
        page.url = URL
        page.is_closed.return_value = False
        page.title.return_value = "Example - Verified Reviews & Properties For Sale"
        page.locator.return_value.inner_text.return_value = "Example public profile"
        page.content.return_value = "<title>Example reviews</title><h1>Example</h1>"
        response = page.goto.return_value
        response.status = status
        response.text.return_value = "<h1>Server example</h1>"
        return BrowserFetcher(diagnostics=tmp, playwright_factory=factory), page, runtime

    @patch("rma.browser.robots_delay", return_value=0)
    def test_returns_rendered_html_and_reuses_session(self, _):
        with tempfile.TemporaryDirectory() as tmp:
            browser, page, runtime = self.setup_browser(tmp)
            with browser, patch("rma.browser.time.monotonic", return_value=10), patch("rma.browser.time.sleep") as sleep:
                status, body = browser.get(URL)
                browser.get(URL)
                self.assertEqual(status, 200)
                self.assertIn("Example", body)
                self.assertEqual(browser.server_html, "<h1>Server example</h1>")
                self.assertEqual(browser.last_metadata["readiness"], "heading_rendered")
                self.assertEqual(runtime.chromium.launch.call_count, 1)
                sleep.assert_called_once_with(3)
            runtime.stop.assert_called_once()

    @patch("rma.browser.robots_delay", return_value=0)
    def test_403_stops_and_saves_diagnostics(self, _):
        with tempfile.TemporaryDirectory() as tmp:
            browser, page, _runtime = self.setup_browser(tmp, 403)
            with browser:
                with self.assertRaises(Blocked) as exc:
                    browser.get(URL)
                self.assertEqual(exc.exception.status, 403)
                self.assertEqual(page.goto.call_count, 1)
                self.assertEqual(browser.last_metadata["readiness"], "blocked")
            self.assertTrue(list(Path(tmp).glob("*.html")))
            self.assertTrue(list(Path(tmp).glob("*.json")))

    @patch("rma.browser.robots_delay", return_value=0)
    def test_200_challenge_is_not_success(self, _):
        with tempfile.TemporaryDirectory() as tmp:
            browser, page, _runtime = self.setup_browser(tmp)
            page.title.return_value = "Just a moment..."
            with browser:
                with self.assertRaises(Blocked):
                    browser.get(URL)

    @patch("rma.browser.robots_delay", return_value=0)
    def test_heading_timeout_is_not_success(self, _):
        with tempfile.TemporaryDirectory() as tmp:
            browser, page, _runtime = self.setup_browser(tmp)
            page.locator.return_value.first.wait_for.side_effect = TimeoutError("fixture")
            with browser:
                with self.assertRaises(RuntimeError):
                    browser.get(URL)
                self.assertEqual(browser.last_metadata["readiness"], "failed")

    def test_challenge_classifier_does_not_scan_long_reviews(self):
        self.assertIsNone(classify(200, "Example reviews", "a" * 3500 + "unusual traffic"))
        self.assertEqual(classify(200, "Verify you are human", ""), "verification_required")
        self.assertEqual(classify(429, "", ""), "access_refused")

    def test_original_json_survives_client_hydration(self):
        initial = '<script id="ng-state" type="application/json">{"agentCode":"aa111"}</script>'
        r = extract("<h1>Example</h1>", initial)
        self.assertEqual(r["ng_state"]["agentCode"], "aa111")
        self.assertEqual(r["embedded_sources"]["ng_state"], "server_html")
        self.assertIn("<h1>", r["raw_html"])

    def test_blocks_cross_host_main_frame_navigation(self):
        with tempfile.TemporaryDirectory() as tmp:
            browser, page, _runtime = self.setup_browser(tmp)
            with browser:
                route = MagicMock()
                route.request.is_navigation_request.return_value = True
                route.request.frame = page.main_frame
                route.request.url = "https://evil.test/"
                browser._route(route)
                route.abort.assert_called_once()
                route.continue_.assert_not_called()

    def test_browser_startup_failure_cleans_runtime(self):
        with tempfile.TemporaryDirectory() as tmp:
            browser, _page, runtime = self.setup_browser(tmp)
            runtime.chromium.launch.side_effect = RuntimeError("missing browser")
            with self.assertRaises(RuntimeError):
                with browser:
                    pass
            runtime.stop.assert_called_once()



    @patch("rma.browser.robots_delay", return_value=0)
    def test_manual_verification_resumes_only_after_success(self, _):
        with tempfile.TemporaryDirectory() as tmp:
            browser, page, runtime = self.setup_browser(tmp, 403)
            browser.headed, browser.verification_wait = True, 2
            def resolve(_ms):
                browser.responses.append({"url": URL, "status": 200})
                browser.document_response = MagicMock()
                browser.document_response.text.return_value = '<h1>After manual verification</h1>'
            page.wait_for_timeout.side_effect = resolve
            with browser:
                status, body = browser.get(URL)
                self.assertEqual(status, 200)
                self.assertEqual(browser.last_metadata['manual_verification'], 'access_established')
                self.assertIn('After manual verification', browser.server_html)
                page.goto.assert_called_once()

    def test_manual_verification_timeout_stays_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            browser, page, runtime = self.setup_browser(tmp, 403)
            browser.headed, browser.verification_wait = True, 1
            with browser, patch('rma.browser.time.monotonic', side_effect=[0, 0, 2]):
                with self.assertRaises(Blocked):
                    browser._check_access(URL, 403, 'Forbidden', '')
                self.assertEqual(browser.last_metadata['manual_verification'], 'timed_out')
                page.goto.assert_not_called()

    def test_manual_verification_does_not_accept_another_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            browser, page, runtime = self.setup_browser(tmp)
            browser.headed, browser.verification_wait = True, 1
            browser.responses = [{'status': 200}]
            page.url = URL.replace('fixture-aa111', 'other-bb222')
            with browser, patch('rma.browser.time.monotonic', side_effect=[0, 0, 2]):
                with self.assertRaises(Blocked):
                    browser._check_access(URL, 403, 'Forbidden', '')


@unittest.skipUnless(os.environ.get("RMA_BROWSER_TESTS") == "1", "requires installed Chromium; runs in browser CI")
class ChromiumIntegrationTests(unittest.TestCase):
    @patch("rma.browser.robots_delay", return_value=0)
    def test_real_javascript_hydration_and_parser(self, _):
        fixture = '''<!doctype html><title>Example - Verified Reviews &amp; Properties For Sale</title>
        <script id="ng-state" type="application/json">{"subject":{"agentCode":"aa111","name":"Example","planName":"build","reviewCount":12}}</script>
        <body><div id="loading">Loading...</div><script>setTimeout(()=>{
          document.getElementById('loading').innerHTML='<h1>Example</h1><p>(12 reviews)</p>';
          document.getElementById('ng-state').remove();
        },100);</script></body>'''
        with tempfile.TemporaryDirectory() as tmp, BrowserFetcher(diagnostics=tmp) as browser:
            # Network interception here is test-only; no live requests leave CI.
            browser.page.route(URL, lambda route: route.fulfill(status=200, content_type="text/html", body=fixture))
            status, body = browser.get(URL)
            self.assertEqual(status, 200)
            self.assertIn("<h1>Example</h1>", body)
            rec = {"entity_type": "agent", "code": "aa111", "url": URL, "page": "overview", "vertical": "sales",
                   "status": status, "fetched_at": "2026-12-04T00:00:00+00:00", **extract(body, browser.server_html)}
            agent = normalise(rec, json.loads(Path("config/analysis.json").read_text()))
            self.assertEqual(agent["tier"], "build")
            self.assertEqual(agent["review_count"], 12)

    @patch("rma.browser.robots_delay", return_value=0)
    def test_real_refusal_screenshot(self, _):
        with tempfile.TemporaryDirectory() as tmp, BrowserFetcher(diagnostics=tmp) as browser:
            browser.page.route(URL, lambda route: route.fulfill(status=403, content_type="text/html", body="<title>Forbidden</title><h1>Access denied</h1>"))
            with self.assertRaises(Blocked):
                browser.get(URL)
            image = next(Path(tmp).glob("*.png"))
            self.assertTrue(image.read_bytes().startswith(b"\x89PNG"))


    def test_dedicated_profile_retains_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp) / 'session'
            with BrowserFetcher(profile_dir=profile) as browser:
                browser.context.add_cookies([{'name':'fixture_session','value':'abc','domain':'www.ratemyagent.com.au','path':'/','expires':2000000000}])
            with BrowserFetcher(profile_dir=profile) as browser:
                self.assertTrue(any(c['name']=='fixture_session' and c['value']=='abc' for c in browser.context.cookies()))

    @unittest.skipUnless(os.name == 'nt', 'visible browser exercise runs on Windows')
    @patch('rma.browser.robots_delay', return_value=0)
    def test_visible_browser_manual_fixture(self, _):
        with tempfile.TemporaryDirectory() as tmp, BrowserFetcher(headed=True, verification_wait=5, diagnostics=tmp) as browser:
            calls = []
            def serve(route):
                calls.append(1)
                if len(calls) == 1:
                    route.fulfill(status=403, content_type='text/html', body='<title>Test gate</title><button id="continue" onclick="location.reload()">Continue fixture</button>')
                else:
                    route.fulfill(status=200, content_type='text/html', body='<title>Example profile</title><h1>Example</h1>')
            browser.page.route(URL, serve)
            wait = browser.page.wait_for_timeout
            clicked = []
            def user_action(ms):
                if not clicked:
                    clicked.append(1)
                    # Simulated user interaction with our fixture only, never a live CAPTCHA.
                    browser.page.locator('#continue').click()
                wait(ms)
            with patch.object(browser.page, 'wait_for_timeout', side_effect=user_action):
                status, body = browser.get(URL)
            self.assertEqual(status, 200)
            self.assertIn('<h1>Example</h1>', body)
            self.assertEqual(browser.last_metadata['manual_verification'], 'access_established')
            self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
