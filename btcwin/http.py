import json
import time
import urllib.error
import urllib.request

from . import config


class ApiError(Exception):
    pass


def get_json(url, timeout=10, retries=4):
    """GET JSON with retry + exponential backoff (handles 429 / 5xx)."""
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": config.USER_AGENT, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (429, 500, 502, 503, 504):
                time.sleep(0.4 * (2 ** i))
                continue
            raise ApiError(f"HTTP {e.code} for {url}") from e
        except (urllib.error.URLError, TimeoutError, ConnectionError, json.JSONDecodeError, OSError) as e:
            last = e
            time.sleep(0.3 * (2 ** i))
    raise ApiError(f"failed after {retries} tries: {url}: {last}")
