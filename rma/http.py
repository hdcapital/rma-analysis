"""Polite HTTP fetching with retries. Stops (raises Blocked) on 401/403."""
import gzip
import time
import urllib.error
import urllib.request

from . import config


class Blocked(Exception):
    """The site refused the crawler (not allowlisted, or rate limited hard)."""


_last = [0.0]


def get(url, delay=0.0, tries=5):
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
            with urllib.request.urlopen(req, timeout=90) as r:
                body = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
                return r.status, body.decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise Blocked(f"HTTP {e.code} for {url}")
            if e.code in (404, 410):
                return e.code, None
            if e.code in (429, 500, 502, 503, 504) and attempt < tries - 1:
                time.sleep(min(300, 10 * 2 ** attempt))
                continue
            return e.code, None
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError):
            if attempt < tries - 1:
                time.sleep(min(120, 5 * 2 ** attempt))
                continue
            raise
    return None, None
