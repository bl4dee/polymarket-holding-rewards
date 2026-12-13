<p align="center">
  <img src="docs/earn.png" alt="Earn 5%" width="220">
</p>

<h1 align="center">polymarket-holding-rewards</h1>

<p align="center">
  Lists every Polymarket market that pays the 5% holding reward.
</p>

<p align="center">
  <a href="https://polymarket-holding-rewards.bl4dee.workers.dev"><b>Open the site</b></a>
  &nbsp;·&nbsp;
  <a href="https://github.com/bl4dee/polymarket-holding-rewards/actions/workflows/update.yml"><img src="https://github.com/bl4dee/polymarket-holding-rewards/actions/workflows/update.yml/badge.svg" alt="update-data" align="center"></a>
</p>

![Screenshot of the site](docs/screenshot.png)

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
