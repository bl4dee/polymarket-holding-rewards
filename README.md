# polymarket-holding-rewards

Lists every Polymarket market that pays the 5% holding reward.

Site: https://polymarket-holding-rewards.bl4dee.workers.dev

Polymarket pays 5% a year on positions in some long-term markets, but its site has no page that shows only those markets. This repo builds one.

## How it works

A GitHub Actions workflow runs `build.py` once a day at 12:00 UTC.

1. It downloads every open market from Polymarket's public API (about 1,000 requests of 100 markets each).
2. It keeps markets where `holdingRewardsEnabled` is true.
3. For each event those markets belong to, it fetches the full event and keeps it only if every open market in it has the flag. That matches when polymarket.com shows the "Earn 5%" badge.
4. It writes `public/index.html` and `public/data/markets.json`.
5. If anything changed, it commits and pushes. Cloudflare deploys `public/` on every push to `main` (see `wrangler.jsonc`).

If the API response changes shape or no markets match, the script exits with an error and the site keeps its last good data.

## Run it locally

```
python3 build.py
python3 -m http.server -d public 8000
```

No dependencies besides Python 3. A full run takes about 10 minutes.
