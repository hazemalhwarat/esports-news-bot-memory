# Outbox delivery pipeline

This repo's `outbox/` folder is a delivery queue for messages headed to Discord.

## Why this exists

The cloud environment that runs the news-research routine blocks outbound
requests to `discord.com` at the egress-proxy level, so it cannot POST to a
Discord webhook directly. Instead, it drops a payload file in `outbox/` and
lets a GitHub Actions workflow — running on GitHub's own infrastructure, not
behind that proxy — do the actual delivery.

## How to use it

Any cloud routine that wants to send a Discord message should:

1. Write a Discord webhook-compatible JSON payload file into `outbox/`, named
   like `outbox/2026-08-30T230000Z-news.json`.
2. Commit and push the file.

Payload files must be valid Discord webhook JSON (e.g.
`{"content": "...", "embeds": [...]}` per Discord's webhook API), UTF-8
encoded.

## What happens next

`.github/workflows/deliver.yml` picks up new files:

- **Push-triggered** — runs within seconds of a push that touches `outbox/**`.
- **Polling fallback** — also runs every 15 minutes on a schedule, in case a
  push-triggered run is missed.

For each `outbox/*.json` file it finds, the workflow POSTs the file's content
directly to the Discord webhook, deletes the file once delivery succeeds, and
commits the cleanup back to the repo. If a delivery fails (non-2xx response),
the workflow fails loudly and leaves the file in place for the next run.
