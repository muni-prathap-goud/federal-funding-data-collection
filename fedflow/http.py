"""One polite HTTP helper: fresh retries with backoff, content checks left to callers."""
import time

import requests

_UA = {"User-Agent": "fedflow-pipeline (public data, no key)"}


def request_json(method, url, *, params=None, json=None, tries=5, timeout=60, pause=1.0):
    """Return parsed JSON or raise after `tries` attempts. Sleeps `pause` after each call."""
    last = None
    for attempt in range(tries):
        try:
            r = requests.request(method, url, params=params, json=json, headers=_UA, timeout=timeout)
            if r.status_code == 200:
                time.sleep(pause)
                return r.json()
            last = RuntimeError(f"HTTP {r.status_code} from {url}: {r.text[:200]}")
            if r.status_code in (400, 404, 422):   # a malformed or not-yet-open request; retrying will not help
                raise last
        except (requests.ConnectionError, requests.Timeout, ValueError) as exc:
            last = exc
        time.sleep(min(60, 2 ** attempt * 2))
    raise last
