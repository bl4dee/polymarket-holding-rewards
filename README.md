# polymarket-holding-rewards

[![update-data](https://github.com/bl4dee/polymarket-holding-rewards/actions/workflows/update.yml/badge.svg)](https://github.com/bl4dee/polymarket-holding-rewards/actions/workflows/update.yml)

Live tracker of every Polymarket market eligible for holding rewards (currently 5% APY), sorted by highest annualized return, refreshed once a day.

Live site: https://polymarket-holding-rewards.bl4dee.workers.dev

![screenshot placeholder](docs/screenshot.png)

## Architecture

```
Gamma API (public, no auth)
      |
      |  GitHub Actions cron, daily
      v
 build.py (Python stdlib only)
      |  keyset pagination -> filter holdingRewardsEnabled
      |  -> event-level cross-check (all active markets flagged)
      |  canary: non-zero exit on schema change or zero matches
      v
 public/data/markets.json + rate-history.json
      |
      |  git commit only if data changed
      v
 public/index.html (fully rendered at build time)
      |
      v
 Cloudflare Workers static assets (wrangler.jsonc; deploys `public/` on push)
```

Design decisions, and why:

- **Zero runtime dependencies.** No npm, no pip, no framework, no build tooling. The entire supply-chain surface is the Python standard library and one SHA-pinned GitHub Action. There is nothing to audit on `npm install` because there is no `npm install`.
- **Git history as a free time-series database.** Every data change is a commit with a meaningful message (`data: update markets (N eligible)`). `git log -p public/data/markets.json` reconstructs the entire history of eligibility, prices, and liquidity with no database to run or pay for.
- **Fail-loud canary.** The script exits non-zero if the API response shape changes, if `outcomes`/`outcomePrices` stop parsing, or if zero markets match the filter. A red workflow badge is the alerting system. Errors are never swallowed to keep the site green while serving stale or wrong data.
- **Designed for the rate to change.** The current APY lives in one constant. When it changes, `rate-history.json` gets a new appended entry; old rates never leave the page. The `<title>` deliberately never contains the rate so search results do not go stale.

Notes from probing the real API (do not "simplify" these away):

- Offset pagination on `/markets` is hard-capped at 2000; the API error itself directs you to `/markets/keyset`. The cursor parameter is `after_cursor`, fed from `next_cursor` in each response.
- The default `Python-urllib` User-Agent is rejected with HTTP 403; the script sends its own.
- `outcomes` and `outcomePrices` are JSON-encoded strings inside the JSON, not arrays.
- The API intermittently returns 422 under rapid paging; the script retries with exponential backoff and only fails after 5 attempts.
- The market-level `holdingRewardsEnabled` flag over-selects: some events carry it on only part of their markets, and polymarket.com shows no badge there. The frontend's "Earn 5%" badge appears only on events where every active market is flagged. (A non-sports condition was dropped on 2026-12-13 after a sports event was seen showing the badge.) That rule was reverse-engineered by diffing server-rendered pages against API payloads and validated on 19/19 event pages; `build.py` applies it as a second-stage filter, entirely from Gamma data (no HTML scraping at runtime).

## Security model

- No backend, no database, no user data, no cookies, no localStorage, no analytics, no third-party requests at runtime. The page makes zero network requests beyond same-origin assets.
- Strict Content-Security-Policy delivered as a real HTTP header via Cloudflare's `_headers` file: `default-src 'none'; img-src https://polymarket-upload.s3.us-east-2.amazonaws.com; script-src 'self'; style-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'`.
- All API-derived strings (market titles, slugs) are treated as untrusted input and escaped with `html.escape` / `urllib.parse.quote` at build time. The client-side JS never uses `innerHTML`.
- The single GitHub Action is pinned by full commit SHA, not a tag. Workflow permissions are `contents: write` and nothing else. No secrets exist anywhere in the pipeline.
- The repository is private; Cloudflare deploys only the `public/` directory (see `wrangler.jsonc`), so repo internals are never served.

## Performance

- Total page weight target under 30 KB compressed; the page is one HTML file, one small stylesheet, and ~1 KB of JS.
- Renders completely with JavaScript disabled. The table is generated into the HTML at build time; JS only adds column sorting.
- No webfonts, no icons, no images, no render-blocking third-party anything. Target: Lighthouse 100s across the board.

## Limitations

- The 5% APY figure (since 2026-12-09; 3.25% before) is a constant in `build.py`, taken from polymarket.com's frontend code, which hardcodes the rate. The [help-center article](https://help.polymarket.com/en/articles/13364459-holding-rewards) still says 3.25%. The Gamma API does not expose the rate, so a rate change requires a one-line edit. The eligibility list itself is fully automatic.
- The daily schedule is best-effort: GitHub scheduled workflows can be delayed or skipped under load, and GitHub disables cron on repos with no activity for 60 days (a commit re-enables it).
- Eligibility is inferred, not published. The Gamma API's market flag over-selects, the help-center event list is stale, and the site badge is the only user-visible ground truth. This tracker reproduces the badge rule (all active markets in the event flagged); if Polymarket changes that frontend logic, the list can drift until the rule is re-derived.
- Prices and liquidity are snapshots at fetch time, up to a day stale. This is a directory, not a trading terminal.
- With ~220 eligible markets the uncompressed HTML runs ~60 KB; compressed transfer stays under the 30 KB target thanks to Cloudflare's brotli/gzip.

## Local development

```
python3 build.py        # fetches live data, writes public/
python3 -m http.server -d public 8000
```

## License

MIT. Unofficial; not affiliated with Polymarket. Not financial advice.
