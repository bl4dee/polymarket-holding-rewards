#!/usr/bin/env python3
"""Rebuild the site from the Gamma API. Stdlib only.

Exits non-zero on schema changes or zero matches -- a red CI run is the alarm.
Skips all writes when nothing changed so the cron doesn't spam commits.
"""

import html
import json
import string
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PUBLIC = ROOT / "public"
DATA = PUBLIC / "data"

# /markets offset paging caps at 2000, keyset is the only way to get everything
API_BASE = "https://gamma-api.polymarket.com/markets/keyset?active=true&closed=false&limit=100"
# default urllib UA gets 403
USER_AGENT = "polymarket-holding-rewards/1.0 (+https://github.com/bl4dee/polymarket-holding-rewards)"

SITE_URL = "https://polymarket-holding-rewards.pages.dev"
REPO_URL = "https://github.com/bl4dee/polymarket-holding-rewards"

# rate isn't in the API; checked against the docs page 2026-07-05
CURRENT_RATE = 3.25
RATE_SOURCE = "https://docs.polymarket.com/polymarket-learn/trading/holding-rewards"
RATE_SINCE = "2026-07-05"

# gamma drops optional fields (endDate, liquidityNum) instead of sending null,
# so only always-present keys go in the schema check
REQUIRED_KEYS = {"question", "slug", "holdingRewardsEnabled"}
ELIGIBLE_KEYS = ("question", "slug", "outcomes", "outcomePrices")

DASH = "&#8212;"


def die(msg):
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def fetch_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    last_err = None
    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.load(resp)
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError) as e:
            last_err = e
            time.sleep(2 ** attempt)
    die(f"request failed after 5 attempts: {url[:120]} ({last_err})")


def fetch_all_markets():
    markets = []
    cursor = None
    pages = 0
    while True:
        url = API_BASE
        if cursor:
            url += "&after_cursor=" + urllib.parse.quote(cursor, safe="")
        payload = fetch_json(url)
        if not isinstance(payload, dict) or "markets" not in payload:
            die(f"schema change: keyset response keys = {list(payload)[:10] if isinstance(payload, dict) else type(payload)}")
        page = payload["markets"]
        if not page:
            break
        missing = REQUIRED_KEYS - set(page[0])
        if missing:
            die(f"schema change: market object missing keys {sorted(missing)}")
        markets.extend(page)
        pages += 1
        cursor = payload.get("next_cursor")
        if not cursor:
            break
        time.sleep(0.2)
    print(f"fetched {len(markets)} active markets across {pages} pages")
    return markets


def qualifying_events(flagged):
    """Events that actually pay, as {slug: title}.

    The market flag over-selects (eliminated World Cup longshots carry it).
    The site only shows the badge when every active market in the event is
    flagged and the event isn't sports. Rule checked against 19 event pages
    on 2026-07-06.
    """
    candidates = {}
    for m in flagged:
        for e in (m.get("events") or []):
            candidates.setdefault(e["slug"], e.get("title") or e["slug"])
    if not candidates:
        die("canary tripped: flagged markets carry no event objects")
    qualified = {}
    for slug in sorted(candidates):
        d = fetch_json(
            "https://gamma-api.polymarket.com/events?slug=" + urllib.parse.quote(slug)
        )
        if not isinstance(d, list) or not d or "markets" not in d[0]:
            die(f"schema change: /events?slug={slug} response malformed")
        event = d[0]
        tags = [t.get("label", "") for t in (event.get("tags") or [])]
        if "Sports" in tags:
            print(f"  skip (sports): {candidates[slug]}")
            continue
        active = [
            m for m in event["markets"]
            if m.get("active") and not m.get("closed")
        ]
        n_flagged = sum(1 for m in active if m.get("holdingRewardsEnabled") is True)
        if active and n_flagged == len(active):
            qualified[slug] = candidates[slug]
        else:
            print(f"  skip (partial {n_flagged}/{len(active)}): {candidates[slug]}")
        time.sleep(0.2)
    return qualified


def simplify(m, qualified):
    missing = [k for k in ELIGIBLE_KEYS if k not in m]
    if missing:
        die(f"schema change: eligible market {m.get('slug', '?')} missing {missing}")
    # these are JSON strings inside the JSON; a parse error should crash
    names = json.loads(m["outcomes"])
    prices = [float(p) for p in json.loads(m["outcomePrices"])]
    if len(names) != len(prices):
        die(f"schema change: outcomes/prices length mismatch on {m['slug']}")
    event = next(
        e["slug"] for e in m["events"] if e["slug"] in qualified
    )
    return {
        "question": m["question"],
        "slug": m["slug"],
        "event": {"slug": event, "title": qualified[event]},
        "outcomes": [{"name": n, "price": p} for n, p in zip(names, prices)],
        "liquidity": float(m.get("liquidityNum") or 0),
        "volume": float(m.get("volumeNum") or 0),
        "endDate": m.get("endDate"),
    }


def load_json(path, fallback):
    if path.exists():
        return json.loads(path.read_text())
    return fallback


def update_rate_history():
    path = DATA / "rate-history.json"
    hist = load_json(path, {"rates": []})
    rates = hist["rates"]
    if not rates or rates[-1]["apy"] != CURRENT_RATE:
        rates.append({
            "apy": CURRENT_RATE,
            "since": RATE_SINCE,
            "source": RATE_SOURCE,
        })
        path.write_text(json.dumps(hist, indent=2) + "\n")
    return hist


def price_for(outcomes, name, fallback_index):
    for o in outcomes:
        if o["name"].lower() == name:
            return o["price"]
    if fallback_index < len(outcomes):
        return outcomes[fallback_index]["price"]
    return None


def fmt_num(n):
    return f"{n:,.0f}"


def render_rows(markets):
    rows = []
    for m in markets:
        q = html.escape(m["question"])
        href = html.escape(
            "https://polymarket.com/market/" + urllib.parse.quote(m["slug"], safe="-_.~")
        )
        yes = price_for(m["outcomes"], "yes", 0)
        no = price_for(m["outcomes"], "no", 1)
        yes_cell = f"{yes:.2f}" if yes is not None else DASH
        no_cell = f"{no:.2f}" if no is not None else DASH
        end = html.escape(m["endDate"][:10]) if m["endDate"] else DASH
        rows.append(
            f'<tr><td><a href="{href}" rel="noopener">{q}</a>'
            f"<td class=n>{yes_cell}<td class=n>{no_cell}"
            f"<td class=n>{fmt_num(m['liquidity'])}<td class=n>{fmt_num(m['volume'])}<td class=n>{end}"
        )
    return "\n".join(rows)


def render_rate_rows(hist):
    rows = []
    for r in reversed(hist["rates"]):
        src = html.escape(r["source"])
        rows.append(
            f"<tr><td class=n>{r['apy']:.2f}%<td class=n>{html.escape(r['since'])}"
            f"<td><a href=\"{src}\" rel=\"noopener\">source</a>"
        )
    return "\n".join(rows)


TEMPLATE = string.Template("""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Polymarket Holding Rewards — Live APY Tracker</title>
<meta name="description" content="$meta_description">
<link rel="canonical" href="$site_url/">
<link rel="stylesheet" href="/styles.css">
<meta property="og:title" content="Polymarket Holding Rewards — Live APY Tracker">
<meta property="og:description" content="$meta_description">
<meta property="og:type" content="website">
<meta property="og:url" content="$site_url/">
<script type="application/ld+json">$json_ld</script>
</head>
<body>
<main>
<h1>Polymarket Holding Rewards Tracker</h1>
<p>Polymarket currently pays <strong>$rate% APY</strong> in holding rewards on <strong>$count</strong> eligible markets. Updated $updated_human. Holding rewards accrue daily to positions held in eligible markets — no staking or lockup, just holding shares. Unofficial tracker.</p>

<h2 id="markets">Eligible Markets</h2>
<table id="mkts">
<thead><tr><th>Market<th class=n>Yes<th class=n>No<th class=n>Liquidity<th class=n>Volume<th class=n>Ends</thead>
<tbody>
$market_rows
</tbody>
</table>

<h2 id="rate">Current Rate</h2>
<p>The current holding rewards rate is <strong>$rate% APY</strong>, last verified on $rate_since against the official Polymarket documentation. The rate is set by Polymarket and can change at any time.</p>

<h2 id="history">Rate History</h2>
<table>
<thead><tr><th class=n>APY<th class=n>Since<th>Source</thead>
<tbody>
$rate_rows
</tbody>
</table>

<h2 id="how">How Holding Rewards Work</h2>
<p>Polymarket pays a yield, currently $rate% APY, on the value of shares held in eligible markets. Rewards accrue daily and are paid automatically — there is nothing to stake, lock, or claim. Eligibility is decided per event: this page lists a market only when its event shows the &quot;Earn $rate%&quot; badge on polymarket.com, refreshed every 30 minutes from the public Gamma API. See the official <a href="$rate_source" rel="noopener">Polymarket holding rewards documentation</a> for full details.</p>

<footer>
<p>Unofficial. Not affiliated with Polymarket. Not financial advice. Data from the public Gamma API. <a href="$repo_url" rel="noopener">Source on GitHub</a>. Last updated $updated_iso.</p>
</footer>
</main>
<script src="/app.js"></script>
</body>
</html>
""")

SITEMAP = string.Template("""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<url><loc>$site_url/</loc><lastmod>$lastmod</lastmod><changefreq>hourly</changefreq></url>
</urlset>
""")


def render_site(markets, hist, fetched_at):
    count = len(markets)
    meta_description = html.escape(
        f"Polymarket currently pays {CURRENT_RATE}% APY on {count} eligible markets. "
        "Live list of holding-rewards markets, updated every 30 minutes. Unofficial tracker."
    )
    json_ld = json.dumps([
        {
            "@context": "https://schema.org",
            "@type": "Dataset",
            "name": "Polymarket holding-rewards eligible markets",
            "description": f"Markets on Polymarket eligible for {CURRENT_RATE}% APY holding rewards, refreshed every 30 minutes from the public Gamma API.",
            "dateModified": fetched_at,
            "license": "https://opensource.org/license/mit",
            "distribution": {
                "@type": "DataDownload",
                "encodingFormat": "application/json",
                "contentUrl": f"{SITE_URL}/data/markets.json",
            },
        },
        {
            "@context": "https://schema.org",
            "@type": "WebSite",
            "name": "Polymarket Holding Rewards Tracker",
            "url": f"{SITE_URL}/",
        },
    ], separators=(",", ":"))

    page = TEMPLATE.substitute(
        meta_description=meta_description,
        site_url=SITE_URL,
        repo_url=REPO_URL,
        json_ld=json_ld,
        rate=f"{CURRENT_RATE:g}",
        rate_since=RATE_SINCE,
        rate_source=RATE_SOURCE,
        count=count,
        updated_human=fetched_at[:16].replace("T", " ") + " UTC",
        updated_iso=fetched_at,
        market_rows=render_rows(markets),
        rate_rows=render_rate_rows(hist),
    )
    (PUBLIC / "index.html").write_text(page)
    (PUBLIC / "sitemap.xml").write_text(
        SITEMAP.substitute(site_url=SITE_URL, lastmod=fetched_at)
    )


def main():
    DATA.mkdir(parents=True, exist_ok=True)

    raw = fetch_all_markets()
    flagged = [m for m in raw if m.get("holdingRewardsEnabled") is True]
    if not flagged:
        die("canary tripped: zero markets have holdingRewardsEnabled=true")
    print(f"{len(flagged)} markets carry the holdingRewardsEnabled flag")

    qualified = qualifying_events(flagged)
    if not qualified:
        die("canary tripped: no event passes the eligibility rule")
    print(f"{len(qualified)} events qualify (all active markets flagged, non-sports)")

    eligible = [
        simplify(m, qualified) for m in flagged
        if any(e.get("slug") in qualified for e in (m.get("events") or []))
    ]
    if not eligible:
        die("canary tripped: zero eligible markets after event filter")
    eligible.sort(key=lambda m: m["liquidity"], reverse=True)
    print(f"{len(eligible)} markets eligible for holding rewards")

    hist = update_rate_history()

    markets_path = DATA / "markets.json"
    previous = load_json(markets_path, {})
    if previous.get("markets") == eligible and previous.get("rate") == CURRENT_RATE:
        print("no change since last run; leaving files untouched")
        return

    fetched_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    markets_path.write_text(json.dumps({
        "fetchedAt": fetched_at,
        "count": len(eligible),
        "rate": CURRENT_RATE,
        "markets": eligible,
    }, separators=(",", ":")) + "\n")
    render_site(eligible, hist, fetched_at)
    print(f"wrote markets.json, index.html, sitemap.xml ({len(eligible)} eligible)")


if __name__ == "__main__":
    main()
