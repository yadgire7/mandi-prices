"""Cloud-reachable fallback for the data.gov.in AGMARKNET dataset.

data.gov.in refuses connections from outside India (GitHub runners, this
project's cloud), so the Mac in India used to fetch. The Mandi Price API
(mandi-api.onrender.com) re-syncs the same government dataset daily and
answers from cloud IPs with no key. It is a third-party mirror, not an
official source, so it is only a fallback: data.gov.in direct stays
primary, every record keeps its arrival_date, and the pipeline's existing
freshness window (today/yesterday only) and row checks still apply.

Mirror limits found by testing on 11 Dec 2026 (docs/api-first.md):
- one response is capped at 200 records and offset/page are ignored, so
  queries must be narrow: one commodity + one date stays under the cap
  for Maharashtra (full state, 10 Dec 2026: 1,205 rows over 105
  commodities, no commodity hit the cap);
- about 100 requests per 15 minutes per IP (HTTP 429 beyond that), so we
  ask only for the configured crops: ~14 commodities x 2 days = 28 calls.
"""
from __future__ import annotations

import datetime as dt
import json
import time
import urllib.error
import urllib.parse
import urllib.request

from mandi.api import ApiError

DEFAULT_BASE = "https://mandi-api.onrender.com"
USER_AGENT = "mandi-prices/0.2 (+https://github.com/yadgire7/mandi-prices)"
TIMEOUT_S = 60          # free-tier cold starts can be slow
RETRIES = 2
PAUSE_S = 0.5           # stay well under the mirror's rate limit
CAP = 200               # records per response; hitting it means truncation


def urllib_fetch(url: str) -> tuple[int, bytes]:
    if not url.startswith("https://"):
        raise ValueError("only https URLs are fetched")
    req = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as err:
        return err.code, err.read()


class MirrorClient:
    """One commodity + one date per request, normalized to pipeline rows."""

    def __init__(self, base_url: str = DEFAULT_BASE, fetch=urllib_fetch,
                 sleep=time.sleep, pause: float = PAUSE_S):
        self.base = base_url.rstrip("/")
        self.fetch = fetch
        self.sleep = sleep
        self.pause = pause
        self.requests = 0
        self.truncated: list[str] = []

    def _get(self, params: dict) -> list[dict]:
        url = self.base + "/v1/prices?" + urllib.parse.urlencode(params)
        problem = "no attempt made"
        for attempt in range(RETRIES + 1):
            if attempt:
                self.sleep(2 ** attempt)
            self.requests += 1
            try:
                status, body = self.fetch(url)
            except OSError as err:
                problem = f"network error: {err.__class__.__name__}: {str(err)[:200]}"
                continue
            if status == 200:
                try:
                    data = json.loads(body)
                except ValueError:
                    problem = "HTTP 200 but the body was not JSON"
                    continue
                rows = data.get("data") if isinstance(data, dict) else None
                if isinstance(rows, list):
                    return [r for r in rows if isinstance(r, dict)]
                problem = "HTTP 200 but 'data' was not a list"
                continue
            problem = f"HTTP {status}: {body[:200].decode('utf-8', 'replace').strip()}"
            if status == 429 and attempt < RETRIES:
                self.sleep(30 * (attempt + 1))  # rate limit window is 15 minutes
                continue
            if 400 <= status < 500 and status != 429:
                break
        raise ApiError(f"mirror API failed ({problem}) [{url}]", None)

    def records(self, state: str, commodities: list[str],
                days: list[dt.date]) -> list[dict]:
        """All rows for the commodities on the given days, pipeline-shaped."""
        out: list[dict] = []
        for day in days:
            for commodity in commodities:
                rows = self._get({"state": state, "commodity": commodity,
                                  "date": day.isoformat()})
                if len(rows) >= CAP:
                    # No pagination exists, so a capped answer is a silent
                    # subset. Record it; the caller decides if that is fatal.
                    self.truncated.append(f"{commodity} {day.isoformat()}")
                out.extend(normalize(r) for r in rows)
                self.sleep(self.pause)
        return out


def normalize(row: dict) -> dict:
    """Mirror row -> the canonical field names/shapes the pipeline checks."""
    day = str(row.get("arrival_date") or "")
    try:
        parsed = dt.date.fromisoformat(day)
        arrival = parsed.strftime("%d/%m/%Y")
    except ValueError:
        arrival = day  # row validation will reject it with a clear reason
    return {
        "state": row.get("state"),
        "district": row.get("district"),
        "market": row.get("market"),
        "commodity": row.get("commodity"),
        "variety": row.get("variety"),
        "grade": row.get("grade"),
        "arrival_date": arrival,
        "min_price": _price(row.get("min_price")),
        "max_price": _price(row.get("max_price")),
        "modal_price": _price(row.get("modal_price")),
    }


def _price(value):
    return "" if value is None else str(value)
