#!/usr/bin/env python3
"""Rebuild the site from the Gamma API. Stdlib only.

Exits non-zero on schema changes or zero matches -- a red CI run is the alarm.
Skips all writes when nothing changed so the cron doesn't spam commits.
"""

import html
import json
import math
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

SITE_URL = "https://polymarket-holding-rewards.bl4dee.workers.dev"
REPO_URL = "https://github.com/bl4dee/polymarket-holding-rewards"

# rate isn't in the API. polymarket.com's frontend hardcodes it: 3.25% before
# 2026-12-09 UTC, 5% from then on (help-center article still says 3.25%).
# Checked 2026-12-13. Change by hand when Polymarket changes the rate.
CURRENT_RATE = 5
RATE_SOURCE = "https://help.polymarket.com/en/articles/13364459-holding-rewards"
RATE_SINCE = "2026-12-09"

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


# top-level categories, same names as polymarket.com's nav, matched on event tag labels
CATEGORIES = (
    "Politics", "Elections", "Geopolitics", "World", "Crypto", "Finance",
    "Economy", "Earnings", "Tech", "AI", "Science", "Culture", "Sports",
)


def event_info(event, fallback_title):
    labels = {t.get("label") for t in (event.get("tags") or [])}
    return {
        "title": event.get("title") or fallback_title,
        "image": event.get("icon") or event.get("image"),
        "categories": [c for c in CATEGORIES if c in labels],
        "volume24hr": float(event.get("volume24hr") or 0),
        "liquidity": float(event.get("liquidity") or 0),
        "created": event.get("startDate") or event.get("createdAt") or "",
        "endDate": event.get("endDate") or "",
        "competitive": float(event.get("competitive") or 0),
    }


def qualifying_events(flagged):
    """Events that actually pay, as {slug: title}.

    The market flag over-selects. The site only shows the badge when every
    active market in the event is flagged. Rule checked against 19 event pages
    on 2026-07-06. The old non-sports exclusion was dropped 2026-12-13: the
    Man City relegation event (Sports) shows "Earn 5%" on polymarket.com.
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
        active = [
            m for m in event["markets"]
            if m.get("active") and not m.get("closed")
        ]
        n_flagged = sum(1 for m in active if m.get("holdingRewardsEnabled") is True)
        if active and n_flagged == len(active):
            qualified[slug] = event_info(event, candidates[slug])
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
    fees = m.get("feeSchedule") or {}
    return {
        "question": m["question"],
        "slug": m["slug"],
        "event": {"slug": event, **qualified[event]},
        "label": m.get("groupItemTitle") or m["question"],
        "image": m.get("icon") or m.get("image"),
        "outcomes": [{"name": n, "price": p} for n, p in zip(names, prices)],
        "bestBid": m.get("bestBid"),
        "bestAsk": m.get("bestAsk"),
        "feeRate": float(fees.get("rate") or 0) if m.get("feesEnabled") else 0,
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


def carry_and_days(m, now):
    """Annualized taker return of buying the favorite at the ask and holding
    to resolution, net of the taker fee, plus the holding reward.

    Assumptions, stated on the page: the favorite pays out $1 exactly at
    endDate; simple (non-compounded) annualization; the +rate reward term is
    exact under martingale pricing (expected mark = current price).
    Fee formula per the official docs: fee = shares * feeRate * p * (1-p).
    """
    if not m["endDate"]:
        return None, None
    try:
        end = datetime.fromisoformat(m["endDate"].replace("Z", "+00:00"))
    except ValueError:
        return None, None
    days = (end - now).total_seconds() / 86400
    if days < 1:
        return None, max(int(days), 0)

    prices = [o["price"] for o in m["outcomes"]]
    if not prices:
        return None, int(days)
    fav_is_yes = prices.index(max(prices)) == 0
    m["side"] = "Yes" if fav_is_yes else "No"
    bid, ask = m["bestBid"], m["bestAsk"]
    if bid is not None and ask is not None and 0 < bid <= ask < 1:
        cost = ask if fav_is_yes else 1 - bid  # No ask = 1 - Yes bid
    else:
        cost = max(prices)
    if not 0 < cost < 1:
        return None, int(days)
    cost += m["feeRate"] * cost * (1 - cost)  # taker fee, paid at entry

    convergence = (1 - cost) / cost * 365 / days * 100
    return round(convergence + CURRENT_RATE, 1), int(days)


def price_for(outcomes, name, fallback_index):
    for o in outcomes:
        if o["name"].lower() == name:
            return o["price"]
    if fallback_index < len(outcomes):
        return outcomes[fallback_index]["price"]
    return None


def fmt_num(n):
    return f"{n:,.0f}"


def pct(p):
    if p is None:
        return DASH
    if p < 0.005:
        return "&lt;1%"
    if p > 0.995:
        return "&gt;99%"
    return f"{p * 100:.0f}%"


def fmt_vol(v):
    for div, suf in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if v >= div:
            return f"${v / div:.0f}{suf}"
    return f"${v:.0f}"


def market_href(m):
    return html.escape(
        "https://polymarket.com/market/" + urllib.parse.quote(m["slug"], safe="-_.~")
    )


def gauge(p):
    """Half-circle chance gauge, SVG attributes only (CSP forbids inline style)."""
    p = max(0.0, min(1.0, p or 0.0))
    arc = 3.14159 * 40
    cls = "hi" if p >= 0.5 else "lo"
    return (
        f'<div class=gauge><svg viewBox="0 0 100 56" aria-hidden="true">'
        f'<path d="M10 50 A40 40 0 0 1 90 50" class=track />'
        f'<path d="M10 50 A40 40 0 0 1 90 50" class="fill {cls}" '
        f'stroke-dasharray="{arc * p:.1f} {arc:.1f}" /></svg>'
        f"<b>{pct(p)}</b><span>chance</span></div>"
    )


SPROUT = (
    '<svg viewBox="0 0 24 24" width=14 height=14 aria-hidden="true"><path d="M12 21v-9m0 0C12 7 9 4 4 4c0 5 3 8 8 8Zm0 0c0-4 2.5-7 8-7 0 4.5-3 7-8 7Z" '
    'fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>'
)


def render_nav(markets):
    present = set()
    for m in markets:
        present.update(m["event"].get("categories", []))
    tabs = ['<button class=on data-cat="">All</button>']
    tabs += [f'<button data-cat="{c.lower()}">{c}</button>' for c in CATEGORIES if c in present]
    return "\n".join(tabs)


def render_cards(markets, rate):
    events = {}
    for m in markets:
        events.setdefault(m["event"]["slug"], []).append(m)
    cards = []
    for slug, ms in events.items():
        ev = ms[0]["event"]
        ms.sort(key=lambda m: -(price_for(m["outcomes"], "yes", 0) or 0))
        vol = sum(m["volume"] for m in ms)
        img = ""
        if ev.get("image"):
            img = f'<img src="{html.escape(ev["image"])}" alt="" width=40 height=40 loading=lazy>'
        href = html.escape(
            "https://polymarket.com/event/" + urllib.parse.quote(slug, safe="-_.~")
        )
        title = f'<a class=title href="{href}" rel="noopener">{html.escape(ev["title"])}</a>'
        if len(ms) == 1:
            m = ms[0]
            yes = price_for(m["outcomes"], "yes", 0)
            body = (
                f"<header>{img}{title}{gauge(yes)}</header>"
                f'<div class=big><a class=yes href="{market_href(m)}" rel="noopener">Yes</a>'
                f'<a class=no href="{market_href(m)}" rel="noopener">No</a></div>'
            )
        else:
            rows = "\n".join(
                f'<li><a class=label href="{market_href(m)}" rel="noopener">{html.escape(m["label"])}</a>'
                f'<b>{pct(price_for(m["outcomes"], "yes", 0))}</b>'
                f'<a class=yes href="{market_href(m)}" rel="noopener">Yes</a>'
                f'<a class=no href="{market_href(m)}" rel="noopener">No</a></li>'
                for m in ms
            )
            body = f"<header>{img}{title}</header><ul>{rows}</ul>"
        cats = " ".join(c.lower() for c in ev.get("categories", []))
        attrs = (
            f'data-cats="{cats}" data-vol="{vol:.0f}" data-v24="{ev.get("volume24hr", 0):.0f}" '
            f'data-liq="{ev.get("liquidity", 0):.0f}" data-comp="{ev.get("competitive", 0):.4f}" '
            f'data-new="{html.escape(ev.get("created", "")[:19])}" data-end="{html.escape(ev.get("endDate", "")[:19])}"'
        )
        cards.append((ev.get("volume24hr", 0), f"""<article class=card {attrs}>
{body}
<footer><span>{fmt_vol(vol)} Vol.</span><span class=badge>{SPROUT}Earn {rate}%</span></footer>
</article>"""))
    cards.sort(key=lambda c: -c[0])
    return len(events), "\n".join(c[1] for c in cards)


TEMPLATE = string.Template("""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="google-site-verification" content="Jt94EwZKHS9Rj7gwRB7PPzaLacGfX9eEH4d3dtwL_RM">
<title>Polymarket holding rewards markets</title>
<meta name="description" content="$meta_description">
<link rel="canonical" href="$site_url/">
<link rel="stylesheet" href="styles.css">
<meta property="og:title" content="Polymarket holding rewards markets">
<meta property="og:description" content="$meta_description">
<meta property="og:type" content="website">
<meta property="og:url" content="$site_url/">
<script type="application/ld+json">$json_ld</script>
</head>
<body>
<main>
<div class=top>
<div class=head>
<div class=brand><span class=tile>$sprout_big</span><div><h1>Earn $rate% markets</h1>
<p class=sub>Polymarket pays $rate% a year on some long-term markets but doesn't have a category for them, so this is a simple website that shows them all.</p></div></div>
<div class=meta><a class=gh href="$repo_url" rel="noopener" aria-label="Source code on GitHub"><svg viewBox="0 0 16 16" width=18 height=18 aria-hidden="true"><path fill="currentColor" d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58-8-8-8z"/></svg>View on GitHub</a>
<p>$count markets · Updated $updated_human</p></div>
</div>
<details class=explain>
<summary>What is the $rate% holding reward?</summary>
<div>
<p>Polymarket pays you <b>$rate% a year on the value of your position</b> in these markets, on top of whatever you win or lose on the bet itself. Polymarket says it does this to keep long-term prices accurate.</p>
<ul>
<li><b>Yes and No both count.</b> Your whole position in the market earns it, valued at the current midpoint price.</li>
<li><b>Sampled hourly, paid daily.</b> Your position value is checked once an hour at a random time and the reward lands in your account every day. You don't have to claim it.</li>
<li><b>Example:</b> $$1,000 of shares held for a year earns about $$$rate_dollars (about $$$rate_daily a day), as long as the price stays the same. If the price moves, the reward moves with your position's value.</li>
<li><b>You can still lose the bet.</b> The reward doesn't protect you if your side resolves to $$0. Positions priced near 99¢ are the closest thing to a savings account.</li>
<li><b>Only some markets qualify.</b> Polymarket picks them. The rate is set by Polymarket and can change: it was 3.25% until Dec 9, 2026.</li>
</ul>
<p class=src>Source: <a href="$rate_source" rel="noopener">Polymarket's holding rewards help article</a> (it still lists the old 3.25% rate; polymarket.com shows $rate%).</p>
</div>
</details>
</div>
<div class=bar>
<nav id=cats>
$nav
</nav>
<label class=sort>Sort by <select id=sort>
<option value=v24 selected>Trending</option>
<option value=vol>Total volume</option>
<option value=liq>Liquidity</option>
<option value=new>Newest</option>
<option value=end>Ending soon</option>
<option value=comp>Competitive</option>
</select></label>
</div>
<div class=grid id=cards>
$cards
</div>
<p id=empty hidden>No markets in this category.</p>
<footer class=site>
<p>Unofficial. Not affiliated with Polymarket. Not financial advice. Data from the public Gamma API, refreshed daily. <a href="$repo_url" rel="noopener">Source on GitHub</a>.</p>
</footer>
</main>
<script src="app.js"></script>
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
        "Live list of holding-rewards markets, updated daily. Unofficial tracker."
    )
    json_ld = json.dumps([
        {
            "@context": "https://schema.org",
            "@type": "Dataset",
            "name": "Polymarket holding-rewards eligible markets",
            "description": f"Markets on Polymarket eligible for {CURRENT_RATE}% APY holding rewards, refreshed once a day from the public Gamma API.",
            "dateModified": fetched_at,
            "creator": {"@type": "Person", "name": "bl4dee", "url": "https://github.com/bl4dee"},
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

    n_events, cards = render_cards(markets, f"{CURRENT_RATE:g}")
    page = TEMPLATE.substitute(
        meta_description=meta_description,
        site_url=SITE_URL,
        repo_url=REPO_URL,
        json_ld=json_ld,
        rate=f"{CURRENT_RATE:g}",
        count=count,
        updated_human=fetched_at[:16].replace("T", " ") + " UTC",
        cards=cards,
        nav=render_nav(markets),
        sprout=SPROUT,
        sprout_big=SPROUT.replace('width=14 height=14', 'width=24 height=24'),
        rate_source=RATE_SOURCE,
        rate_dollars=f"{10 * CURRENT_RATE:g}",
        rate_daily=f"{10 * CURRENT_RATE / 365:.2f}",
        n_events=n_events,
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
    print(f"{len(qualified)} events qualify (all active markets flagged)")

    eligible = [
        simplify(m, qualified) for m in flagged
        if any(e.get("slug") in qualified for e in (m.get("events") or []))
    ]
    if not eligible:
        die("canary tripped: zero eligible markets after event filter")
    now = datetime.now(timezone.utc)
    for m in eligible:
        m["carry"], m["days"] = carry_and_days(m, now)
    # highest annualized return first; markets with no computable carry go last
    eligible.sort(key=lambda m: (m["carry"] is None, -(m["carry"] or 0), -m["liquidity"]))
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
