"""OneMap place lookup: free text (place, postal code, street) to coordinates.

Credentials and tokens stay on the server. Only the Search API and token
generation are used; results are returned to the caller and never stored. The
outcome follows the lookup failure contract in docs/PLAN.md:

    ok           matches found
    no_matches   provider answered with no usable matches
    unavailable  no credentials, or authentication failed after one refresh
    busy         provider rate limit, or this server's request budget is spent
    error        timeout, provider failure or an unusable response
"""
import base64
import json
import logging
import os
import ssl
import threading
import time
from collections import deque
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import certifi

log = logging.getLogger(__name__)

SEARCH_URL = "https://www.onemap.gov.sg/api/common/elastic/search"
TOKEN_URL = "https://www.onemap.gov.sg/api/auth/post/getToken"
TIMEOUT_S = 5
MIN_QUERY = 3
MAX_RESULTS = 10
# Server-side budget well below OneMap's published per-minute limit, so a burst
# of typing cannot exhaust the shared quota. Not a measured provider value.
BUDGET_PER_MINUTE = 120
EXPIRY_MARGIN_S = 300
SG_BOUNDS = (1.15, 1.5, 103.55, 104.15)


class AuthFailed(Exception):
    pass


def _http(url, data=None, headers=None):
    """Return (status, parsed JSON). Raises HTTPError/URLError/ValueError."""
    body = json.dumps(data).encode() if data is not None else None
    request = Request(url, data=body, method="POST" if body else "GET",
                      headers={"Accept": "application/json", "User-Agent": "parksmart-sg",
                               **({"Content-Type": "application/json"} if body else {}),
                               **(headers or {})})
    with urlopen(request, timeout=TIMEOUT_S, context=ssl.create_default_context(cafile=certifi.where())) as response:
        return response.status, json.loads(response.read().decode())


def token_expiry(token):
    """Unverified JWT `exp` claim (epoch seconds), or None if unreadable."""
    try:
        payload = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return float(claims["exp"])
    except (IndexError, KeyError, TypeError, ValueError):
        return None


class OneMap:
    def __init__(self, token=None, email=None, password=None, http=_http, clock=time.time):
        self.token = (token or "").strip() or None
        self.email, self.password = (email or "").strip() or None, password or None
        self.http, self.clock = http, clock
        self.expires = token_expiry(self.token) if self.token else None
        self.calls = deque()
        self.lock = threading.Lock()

    @classmethod
    def from_env(cls):
        return cls(os.environ.get("ONEMAP_TOKEN") or os.environ.get("ONEMAP_ACCESS_TOKEN"),
                   os.environ.get("ONEMAP_EMAIL"), os.environ.get("ONEMAP_PASSWORD"))

    @property
    def configured(self):
        return bool(self.token or (self.email and self.password))

    def _can_refresh(self):
        return bool(self.email and self.password)

    def _refresh(self):
        status, body = self.http(TOKEN_URL, {"email": self.email, "password": self.password})
        token = body.get("access_token") if isinstance(body, dict) else None
        if status != 200 or not isinstance(token, str) or not token:
            raise AuthFailed()
        self.token = token
        try:
            self.expires = float(body.get("expiry_timestamp"))
        except (TypeError, ValueError):
            self.expires = token_expiry(token)

    def _usable_token(self):
        expired = self.expires is not None and self.clock() >= self.expires - EXPIRY_MARGIN_S
        if self.token and not expired:
            return self.token
        if self._can_refresh():
            self._refresh()
            return self.token
        raise AuthFailed()

    def _within_budget(self):
        now = self.clock()
        while self.calls and now - self.calls[0] >= 60:
            self.calls.popleft()
        if len(self.calls) >= BUDGET_PER_MINUTE:
            return False
        self.calls.append(now)
        return True

    def _search_once(self, query, token):
        url = SEARCH_URL + "?" + urlencode({"searchVal": query, "returnGeom": "Y",
                                            "getAddrDetails": "Y", "pageNum": 1})
        status, body = self.http(url, headers={"Authorization": token})
        # OneMap reports bad tokens in the JSON body, sometimes with HTTP 200.
        if status in (401, 403) or (isinstance(body, dict) and body.get("error")):
            raise AuthFailed()
        if not isinstance(body, dict) or not isinstance(body.get("results"), list):
            raise ValueError("unusable response")
        return body["results"]

    def search(self, query):
        query = " ".join(str(query or "").split())
        if len(query) < MIN_QUERY:
            return {"status": "too_short", "results": []}
        if not self.configured:
            return {"status": "unavailable", "results": []}
        with self.lock:
            if not self._within_budget():
                return {"status": "busy", "results": []}
        try:
            with self.lock:
                token = self._usable_token()
            try:
                rows = self._search_once(query, token)
            except AuthFailed:
                if not self._can_refresh():
                    raise
                with self.lock:
                    if self.token == token:
                        self._refresh()  # refresh once, then stop if still rejected
                    token = self.token
                rows = self._search_once(query, token)
        except AuthFailed:
            log.warning("OneMap lookup unavailable: authentication failed")
            return {"status": "unavailable", "results": []}
        except HTTPError as error:
            if error.code == 429:
                return {"status": "busy", "results": []}
            if error.code in (401, 403):
                return {"status": "unavailable", "results": []}
            log.warning("OneMap lookup failed: HTTP %s", error.code)
            return {"status": "error", "results": []}
        except (URLError, TimeoutError, OSError, ValueError) as error:
            log.warning("OneMap lookup failed: %s", type(error).__name__)
            return {"status": "error", "results": []}
        results = places(rows)
        return {"status": "ok" if results else "no_matches", "results": results}


def places(rows):
    """Keep only well-formed Singapore matches; never guess coordinates."""
    south, north, west, east = SG_BOUNDS
    seen, results = set(), []
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            lat, lon = float(row["LATITUDE"]), float(row["LONGITUDE"])
        except (KeyError, TypeError, ValueError):
            continue
        if not (south <= lat <= north and west <= lon <= east):
            continue
        name = " ".join(str(row.get("SEARCHVAL") or row.get("BUILDING") or "").split())
        address = " ".join(str(row.get("ADDRESS") or "").split())
        postal = str(row.get("POSTAL") or "").strip()
        if not name:
            continue
        postal = postal if postal.isdigit() and len(postal) == 6 else ""
        value = f"{name}, Singapore {postal}" if postal else name
        if value.casefold() in seen:
            continue
        seen.add(value.casefold())
        label = address if address and address.casefold() != name.casefold() else name
        results.append({"name": value, "value": value, "label": f"{label} · OneMap",
                        "lat": round(lat, 6), "lon": round(lon, 6), "postal": postal or None,
                        "kind": "place"})
        if len(results) >= MAX_RESULTS:
            break
    return results
