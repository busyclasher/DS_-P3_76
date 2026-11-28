"""OneMap place search, for destinations that are not presets, car park numbers or addresses.

Implements the lookup contract agreed on 10 November 2026 (docs/PLAN.md):

- No credentials: lookup is unavailable and the existing destination rules apply unchanged.
- No matches: "No places found", keeping the typed text.
- Expired or rejected token: refresh once on the server, then stop.
- Rate limited: "temporarily busy", with no automatic retry loop.
- Timeout or provider failure: a retry message; nothing is guessed.
- Invalid provider response: rejected; coordinates are never substituted or guessed.

Credentials (`ONEMAP_EMAIL`, `ONEMAP_PASSWORD`) and tokens stay on the server and are
never logged. Results are cached in memory for ten minutes per query to stay well inside
OneMap's request limits.
"""
import json
import logging
import os
import ssl
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import certifi

log = logging.getLogger(__name__)

TOKEN_URL = "https://www.onemap.gov.sg/api/auth/post/getToken"
SEARCH_URL = "https://www.onemap.gov.sg/api/common/elastic/search"
TIMEOUT_SECONDS = 8
CACHE_SECONDS, CACHE_SIZE = 600, 256
TOKEN_MARGIN_SECONDS = 300
SINGAPORE = (1.15, 1.5, 103.55, 104.15)   # the same bounds as typed coordinates


class PlaceLookupError(Exception):
    """A place lookup failure with the HTTP status and message to show."""
    def __init__(self, status, detail):
        """Keep the status code and the message shown to the user."""
        super().__init__(detail)
        self.status, self.detail = status, detail


def not_found(query):
    """The error for a query with no matching places."""
    return PlaceLookupError(404, f'No places found for "{query}". Check the spelling, choose a suggestion '
                                 'or enter latitude, longitude.')


BUSY = (503, "Place lookup is temporarily busy. Try again in a minute, or enter latitude, longitude.")
FAILED = (503, "Place lookup failed. Try again, or enter latitude, longitude.")


class OneMap:
    """OneMap client that keeps its access token on the server and caches results in memory."""
    def __init__(self, email=None, password=None, opener=None, clock=time.time):
        """Read the credentials from the environment unless given; tests pass a fake opener and clock."""
        self.email = os.environ.get("ONEMAP_EMAIL", "") if email is None else email
        self.password = os.environ.get("ONEMAP_PASSWORD", "") if password is None else password
        context = ssl.create_default_context(cafile=certifi.where())
        self.opener = opener or (lambda request, timeout: urlopen(request, timeout=timeout, context=context))
        self.clock = clock
        self.lock = threading.Lock()
        self.token, self.token_expires = None, 0.0
        self.scheme = None          # "Bearer <token>" or the bare token, whichever OneMap accepts
        self.cache = {}

    @property
    def configured(self):
        """Whether credentials are set, so place lookup can be offered."""
        return bool(self.email and self.password)

    def _call(self, request):
        """Return (status, decoded JSON or None). Network failures become FAILED."""
        try:
            with self.opener(request, TIMEOUT_SECONDS) as response:
                body = response.read()
                status = response.status
        except HTTPError as exc:
            body, status = exc.read(), exc.code
        except (URLError, TimeoutError, OSError):
            raise PlaceLookupError(*FAILED) from None
        try:
            return status, json.loads(body or b"null")
        except ValueError:
            return status, None

    def _new_token(self):
        """Request a fresh access token; a refusal or rate limit becomes a PlaceLookupError."""
        request = Request(TOKEN_URL, data=json.dumps({"email": self.email, "password": self.password}).encode(),
                          headers={"Content-Type": "application/json"}, method="POST")
        status, data = self._call(request)
        token = data.get("access_token") if isinstance(data, dict) else None
        if status == 429:
            raise PlaceLookupError(*BUSY)
        if status != 200 or not isinstance(token, str) or not token:
            log.warning("OneMap token request was refused (HTTP %s)", status)
            raise PlaceLookupError(*FAILED)
        try:
            expires = float(data.get("expiry_timestamp"))
        except (TypeError, ValueError):
            expires = self.clock() + 3600
        self.token, self.token_expires = token, expires - TOKEN_MARGIN_SECONDS

    def _search_once(self, query, scheme):
        """One search request with the token in the given Authorization header form."""
        url = SEARCH_URL + "?" + urlencode({"searchVal": query, "returnGeom": "Y", "getAddrDetails": "Y", "pageNum": 1})
        header = f"Bearer {self.token}" if scheme == "bearer" else self.token
        return self._call(Request(url, headers={"Authorization": header}))

    @staticmethod
    def _rejected(status, data):
        """Authentication failures, whether signalled by status or only in the body."""
        if status in (401, 403):
            return True
        text = json.dumps(data).casefold() if isinstance(data, dict) and ("error" in data or "message" in data) else ""
        return any(word in text for word in ("unauthori", "token", "expired"))

    def _authorised_search(self, query):
        """Search with the current token, learning which header form OneMap accepts.

        If the token is rejected it is refreshed once; a second rejection stops with an error.
        """
        if self.token is None or self.clock() >= self.token_expires:
            self._new_token()
        refreshed = False
        while True:
            for scheme in ([self.scheme] if self.scheme else ["bearer", "bare"]):
                status, data = self._search_once(query, scheme)
                if status == 429:
                    raise PlaceLookupError(*BUSY)
                if not self._rejected(status, data):
                    if status != 200:
                        raise PlaceLookupError(*FAILED)
                    self.scheme = scheme
                    return data
            if refreshed:
                log.warning("OneMap rejected a freshly issued token")
                raise PlaceLookupError(*FAILED)
            self.scheme = None
            self._new_token()
            refreshed = True

    @staticmethod
    def _places(data):
        """Valid places inside Singapore from a search response; anything malformed is skipped."""
        if not isinstance(data, dict) or not isinstance(data.get("results"), list):
            raise PlaceLookupError(*FAILED)
        places = []
        for item in data["results"]:
            if not isinstance(item, dict):
                continue
            try:
                lat, lon = float(item["LATITUDE"]), float(item["LONGITUDE"])
            except (KeyError, TypeError, ValueError):
                continue
            if not (SINGAPORE[0] <= lat <= SINGAPORE[1] and SINGAPORE[2] <= lon <= SINGAPORE[3]):
                continue
            name = str(item.get("SEARCHVAL") or item.get("BUILDING") or item.get("ADDRESS") or "").strip()
            if not name:
                continue
            address = str(item.get("ADDRESS") or "").strip()
            places.append({"name": name, "address": address, "postal": str(item.get("POSTAL") or ""),
                           "lat": lat, "lon": lon})
        return places

    def search(self, query):
        """Places matching the query, best first. Raises PlaceLookupError; never guesses."""
        query = " ".join(query.split())
        if not self.configured:
            raise PlaceLookupError(503, "Place lookup is not configured on this server.")
        key = query.casefold()
        with self.lock:
            cached = self.cache.get(key)
            if cached and cached[0] > self.clock():
                return cached[1]
            places = self._places(self._authorised_search(query))
            if len(self.cache) >= CACHE_SIZE:
                self.cache.pop(next(iter(self.cache)))
            self.cache[key] = (self.clock() + CACHE_SECONDS, places)
            return places


def ranked(places, query):
    """An exact name match first, then names starting with the query, then OneMap's order.

    OneMap's first result is not always the place typed: "National Library" returns a
    university library before "NATIONAL LIBRARY".
    """
    wanted = " ".join(query.split()).casefold()

    def rank(place):
        """0 for an exact name, 1 for a name starting with the query, otherwise 2."""
        name = place["name"].casefold()
        return 0 if name == wanted else 1 if name.startswith(wanted) else 2
    return sorted(places, key=rank)   # stable: ties keep OneMap's order


_client = None


def client():
    """The shared OneMap client, created on first use."""
    global _client
    if _client is None:
        _client = OneMap()
    return _client
