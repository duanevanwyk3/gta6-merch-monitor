# GTA VI Drop Monitor

Unofficial stock monitor for the **Grand Theft Auto VI Collection** on the official Rockstar Store. It runs free on GitHub Actions, around the clock.

- Checks every product page every **10 minutes** (change with the `CHECK_INTERVAL_MIN` variable).
- Saves results to `docs/status.json`, which the status website (`docs/`) and the **VI Drops** Android app read.
- Sends ntfy phone push and/or Discord alerts for **new products** and **restocks**, including single sizes.

## Settings
**Settings → Secrets and variables → Actions**

| Name | Type | What it does |
|---|---|---|
| `NTFY_TOPIC` | Secret | Your ntfy topic, for instant phone alerts |
| `DISCORD_WEBHOOK` | Secret | Discord channel webhook, optional |
| `CHECK_INTERVAL_MIN` | Variable | Minutes between checks, default 10, minimum 2 |
| `SITE_URL` | Variable | Status page link added to alerts |

Status website: **Settings → Pages → Deploy from a branch → main → /docs**.

## Good to know
- The job starts hourly and keeps checking for ~55 minutes. GitHub sometimes starts it late, so there can be short gaps.
- GitHub pauses scheduled workflows after 60 days without repo activity; re-enable from the Actions tab.
- Run locally: `pip install playwright`, `python -m playwright install chromium`, `python checker.py`.

Fan tool, not affiliated with Rockstar Games. It only reads public store pages, at a polite pace.
