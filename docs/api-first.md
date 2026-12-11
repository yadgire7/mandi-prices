# API-first fetching: no machine in India required

Researched and tested 11 Dec 2026. Goal: the pipeline fetches prices from
the cloud (GitHub Actions), so it keeps running when the admin is in the
US and no always-on machine stays in India. No portal scraping, no
CAPTCHA bypass.

## What we already had

The pipeline was already API-first: data.gov.in variety-wise resource
`35985678-0d79-46b4-9ed6-6f13308a1d24`, key in `DATA_GOV_IN_API_KEY`,
`filters[State]=Maharashtra`, `filters[Arrival_Date]=dd/mm/yyyy`,
1000-record pages. The blocker was never the API shape; it is geography:
data.gov.in refuses connections from outside India. Verified again
11 Dec 2026 from a non-India cloud VM: `api.data.gov.in` returned an
empty reply (curl 52, HTTP 000) before any key was sent. GitHub runners
hit the same wall, which is why the Mac fetched.

## Options checked

| Source | Verdict |
| --- | --- |
| data.gov.in direct | Official, primary. Works only from Indian IPs. |
| AGMARKNET portal report | CAPTCHA. Not automated, by policy (phase0-findings.md). |
| eNAM | Trading platform; no public daily-price API found. Its trades already flow into AGMARKNET. |
| MSAMB | No public price API found. |
| Mandi Price API mirror (`mandi-api.onrender.com`) | Keyless REST mirror of the same data.gov.in dataset, re-synced daily ~20:30 IST, answers from cloud IPs. Third-party, so fallback only. |

## Mirror behaviour, measured 11 Dec 2026

- `GET /v1/prices?state=Maharashtra&commodity=Onion` returned rows dated
  2026-12-10 (yesterday) with the same fields as data.gov.in:
  state, district, market, commodity, variety, grade, arrival_date,
  min/max/modal price. Example: APMC Akola cotton, Desi/Local,
  modal ₹9,425/quintal on 2026-12-10.
- One response is capped at 200 records; `offset`/`page`/`limit` are
  ignored, so broad queries silently truncate. Narrow queries do not:
  one commodity + one date for Maharashtra on 2026-12-10 returned
  1,205 rows across 105 commodities and no commodity hit the cap.
- Rate limit: 100 requests / 15 minutes / IP (HTTP 429, verified).
  The configured crops are ~14 commodities x 2 days = 28 requests,
  well inside it. A full-state pull (125 commodities) is not.
- `date=YYYY-MM-DD` filters by arrival date; without it, `LATEST`
  mixes the newest sync only.

Trade-off: the mirror fallback covers the configured crops at every
market, which is everything the WhatsApp post uses. District pages get
those crops only on mirror days; the snapshot merge keeps the previous
full data inside its normal keep window. When the Mac (or any Indian IP)
fetches, the full official dataset still wins.

## Implementation

- `mandi/mirror.py`: mirror client, one commodity+date per request,
  retries with backoff, truncation detection, normalization to the
  pipeline's canonical rows.
- `pipeline.mirror_source`: thin-data guard (`mirror.min_records`,
  default 50) and truncation guard; both fail the run instead of
  posting a partial post.
- `pipeline.chained_source`: data.gov.in first, mirror fallback once,
  fallback announced in the run email, both errors reported if both fail.
- CLI: `--source auto|datagovin|mirror` (default auto) for both real
  runs and `--fetch-only`. Auto with no API key uses the mirror alone
  and says so.
- Workflow: `prices.yml` fetches in the cloud first (`--source auto`
  with the existing secret), and only falls back to the Mac's
  `data` branch file if the cloud fetch fails.
- Freshness is unchanged: only today/yesterday rows are kept, every
  price keeps its arrival date in the post, and no usable prices means
  FAIL email and nothing posted. Stale is never labelled today.

## Concise summary

The full post can carry 1,000+ prices, too verbose to forward.
`mandi/summary.py` builds a separate short version from the same records:
headline crops, tracked mandis, one modal price per line, latest date
only, capped lines, source line. `--fetch-only` writes it next to the
data file as `*.summary.txt`. Exact medium/wording is a separate format
decision; the contract is short, dated, modal, never stale-as-today.

## Rollout

1. Merge, then run the workflow once by hand (Actions tab) and read the
   email: it should say prices came from the mirror, with dated prices.
2. Keep `scripts/fetcher.sh` on the Mac during the trial; the data
   branch is now only a backup. Uninstall it once cloud runs are boring.
3. If the mirror dies or goes stale, runs FAIL loudly and the Mac path
   still works. Longer term, ask AGMARKNET/DMI for official API access
   or evaluate a paid mandi data API; the source chain makes swapping
   the fallback a one-module change.

Sources: data.gov.in resource pages and phase0-findings.md (this repo);
mirror docs and live calls 11 Dec 2026
(https://mandi-api.onrender.com/v1/prices, /v1/commodities, /v1/states);
eNAM/MSAMB public sites checked for a price API, none found.
