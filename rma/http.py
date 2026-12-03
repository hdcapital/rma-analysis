"""Polite HTTP fetching with retries. Stops (raises Blocked) on 401/403."""
import gzip
import time
import urllib.error
import urllib.request
import urllib.parse
import urllib.robotparser
import email.utils
import datetime as dt

from . import config


class Blocked(Exception):
    """The site refused the crawler (not allowlisted, or rate limited hard)."""
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


_last = [0.0]
_robots = {}


def validate_url(url):
    p = urllib.parse.urlsplit(url)
    if p.scheme != "https" or p.hostname != "www.ratemyagent.com.au" or p.port not in (None, 443) or p.username or p.password:
        raise ValueError("Only the public Australian RateMyAgent HTTPS host is allowed")


class SameHostRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(SameHostRedirect())


def robots_delay(url):
    origin = config.BASE
    if origin not in _robots:
        status, body = get(origin + "/robots.txt", delay=0, check_robots=False)
        if status == 404:
            body = "User-agent: *\nAllow: /"
        elif status != 200 or body is None or "<html" in body.lower():
            raise Blocked("robots.txt unavailable; stopping rather than assuming permission")
        parser = urllib.robotparser.RobotFileParser()
        parser.parse(body.splitlines())
        _robots[origin] = parser
    parser = _robots[origin]
    if not parser.can_fetch(config.USER_AGENT, url):
        raise Blocked(f"robots.txt disallows {url}")
    return parser.crawl_delay(config.USER_AGENT) or 0


def get(url, delay=0.0, tries=5, check_robots=True):
    validate_url(url)
    if check_robots:
        delay = max(delay, robots_delay(url))
    wait = delay - (time.time() - _last[0])
    if wait > 0:
        time.sleep(wait)
    for attempt in range(tries):
        _last[0] = time.time()
        req = urllib.request.Request(
            url,
            headers={"User-Agent": config.USER_AGENT, "Accept-Encoding": "gzip"},
        )
        try:
            with _opener.open(req, timeout=45) as r:
                body = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
                return r.status, body.decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise Blocked(f"HTTP {e.code} for {url}", status=e.code)
            if e.code in (404, 410):
                return e.code, None
            if e.code in (429, 500, 502, 503, 504) and attempt < tries - 1:
                retry_after = e.headers.get("Retry-After", "")
                try:
                    seconds = float(retry_after)
                except ValueError:
                    try:
                        seconds = (email.utils.parsedate_to_datetime(retry_after) - dt.datetime.now(dt.timezone.utc)).total_seconds()
                    except (ValueError, TypeError):
                        seconds = 0
                if seconds > 300:
                    raise Blocked(f"Server asks for a long pause ({seconds}s); retry in a later run", status=e.code)
                time.sleep(max(delay, seconds, min(300, 10 * 2 ** attempt)))
                continue
            if e.code == 429:
                raise Blocked(f"Persistent HTTP 429 for {url}; retry in a later run", status=429)
            return e.code, None
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError):
            if attempt < tries - 1:
                time.sleep(max(delay, min(120, 5 * 2 ** attempt)))
                continue
            raise
    return None, None
