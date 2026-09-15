# esports-news-bot-memory

State and automation for the GG Esports News Discord bot: RSS ingestion,
filtering, dedup/state tracking, and Discord delivery.

See `OUTBOX.md` for how the outbox delivery pipeline works.

## Fix log

- 2026-09-15: Discord embeds now include the article's image when one can be
  found (og:image / twitter:image on the article page, or feed media), with
  a graceful no-image fallback when none is available.
