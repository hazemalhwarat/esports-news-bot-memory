# esports-news-bot-memory

State and automation for the GG Esports News Discord bot: RSS ingestion,
filtering, dedup/state tracking, and Discord delivery.

See `OUTBOX.md` for how the outbox delivery pipeline works.

## Fix log

- 2026-09-15: Discord embeds now include the article's image when one can be
  found (og:image / twitter:image on the article page, or feed media), with
  a graceful no-image fallback when none is available.
- 2026-09-15: Embeds now show a real headline and a short summary (resolved
  from the actual publisher page behind Google News redirect links) so the
  news can be understood without opening the link, and the article's real
  photo is attached instead of Google's generic News placeholder.
- 2026-09-17: Embed headlines and summaries are now translated to Arabic
  (free Google Translate gtx endpoint, MyMemory fallback) so the news can
  be read at a glance without opening the link; already-Arabic items are
  left untouched, and any translation failure falls back to English.
- 2026-10-13: General newspapers (e.g. الشرق الأوسط, اليوم السابع) are no
  longer hard-blocked by source. Their items now pass through the same
  esports-relevance and freshness gates as any other source, so a general
  paper's esports article is posted if and only if it clears those gates.
