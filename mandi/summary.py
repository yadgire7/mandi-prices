"""Concise, shareable price summary, separate from the full data site.

The full run email/post can carry 1,000+ prices. This builds the short
version a farmer can read and forward: headline crops only, tracked
mandis only, one modal price per crop/mandi/variety, every line dated.
Format research (medium, exact wording) lives outside this module; the
contract here is only: short, dated, modal price, no stale-as-today.
"""
from __future__ import annotations

import datetime as dt

from mandi.api import norm, parse_date

MAX_LINES = 30


def concise_summary(records: list[dict], cfg: dict, today: dt.date) -> str:
    """Short dated summary from canonical records (see mandi.api.canonical)."""
    headline = {norm(name) for key in cfg.get("headline_crops", [])
                for name in cfg["crops"].get(key, [])}
    tracked = {norm(market): mandi.get("mr") or mandi["key"]
               for mandi in cfg.get("mandis", [])
               for market in mandi.get("market", [])}
    window = {today - dt.timedelta(days=i) for i in range(int(cfg["fetch"]["days"]))}

    rows = []
    seen = set()
    for r in records:
        day = parse_date(r.get("arrival_date"))
        if day not in window:
            continue
        if norm(r.get("commodity")) not in headline:
            continue
        mandi_mr = tracked.get(norm(r.get("market")))
        if not mandi_mr:
            continue
        key = (mandi_mr, norm(r.get("commodity")), norm(r.get("variety")), day)
        if key in seen:
            continue
        seen.add(key)
        rows.append((day, mandi_mr, r))

    if not rows:
        return ""
    latest = max(day for day, _, _ in rows)
    rows = [row for row in rows if row[0] == latest]
    rows.sort(key=lambda row: (row[1], norm(row[2].get("commodity"))))

    lines = [f"बाजारभाव {latest:%d/%m/%Y} (सर्वसाधारण दर, ₹/क्विंटल)"]
    for _, mandi_mr, r in rows[:MAX_LINES]:
        variety = str(r.get("variety") or "").strip()
        label = r.get("commodity") + (f" ({variety})" if variety and variety != "Other" else "")
        lines.append(f"{mandi_mr} {label}: ₹{r.get('modal_price')}")
    if len(rows) > MAX_LINES:
        lines.append(f"… आणखी {len(rows) - MAX_LINES} दर संपूर्ण यादीत")
    lines.append("स्रोत: AGMARKNET (data.gov.in). विक्रीपूर्वी बाजार समितीत खात्री करा.")
    return "\n".join(lines)
