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
- 2026-10-19: Added PUBG Mobile + Arab/MENA-focused Google News queries
  (teams, players, tournaments, roster announcements) to both the English
  and Arabic query lists, and modestly widened the freshness windows
  (`MAX_AGE_HOURS` 12→16, `MAX_AGE_HOURS_AR` 6→10, with the Google News
  `when:` search window now tracking those constants) to raise overall
  news volume without weakening the existing relevance/exclude/dedup
  filters.
- 2026-11-20: Added a precise game-as-product/update exclusion gate
  (`GAME_UPDATE_EXCLUDE_TERMS` / `is_game_update`) so patch notes, new
  maps/weapons/skins/modes, APK/download, redeem codes, royale pass,
  maintenance and leak/datamine items are dropped (`SKIP_GAME_UPDATE`),
  while competitive/esports news (teams, players, tournaments, rosters,
  transfers, results) — including "roster update" / "تحديث التشكيلة"
  phrasing — is still posted.
- 2026-11-28: Fixed too many old items getting posted. Reverted the
  2026-10-19 freshness widening back to strict values (`MAX_AGE_HOURS`
  16→12, `MAX_AGE_HOURS_AR` 10→6; the Google News `when:` window still
  tracks these constants), keeping all the added queries so volume stays
  high. Also added a real-publish-date guard (`_published_time_from_html`
  / `_is_stale`) that reads the publisher page's own `article:published_time`
  / `datePublished` / `<time datetime>` markup (already fetched during
  enrichment, no extra request) and drops (`SKIP_STALE`) any to-be-posted
  item whose real date is more than `MAX_AGE_HOURS` + 2h old, since Google
  News sometimes attaches a fake-recent pubDate to old re-indexed articles.
- 2026-12-02: News now posts one item per Discord message (single embed
  per POST) instead of batching up to 10 embeds per message, so each item
  arrives on its own; an item is only marked sent in `state.json` after its
  own POST returns 2xx, with a short sleep between posts to respect
  Discord's webhook rate limit. The fetch workflow now runs every 30
  minutes (was every 3 hours) so items arrive sooner after publishing,
  while staying within the private repo's free Actions-minutes budget.
- 2026-12-02: Fetch workflow schedule changed to every 60 minutes (was
  every 30 minutes) to further reduce Actions-minutes usage.
- 2026-12-02: Added a broader result/score/standings exclusion gate
  (`is_result`, `SKIP_RESULT`) covering battle-royale standings, "Team A
  beats Team B", "Day 2 results", and Arabic الترتيب/نتائج/تغلّب phrasing,
  with a keep-override so signings, transfers, sponsorships, announcements,
  qualifications and championship titles are never dropped. Also added
  cross-source story dedup (`story_signature` + Jaccard overlap >= 0.8,
  `SKIP_DUP_STORY`) so the same story reported by multiple outlets only
  posts once, both within a single run and against a persisted
  `recent_signatures` list in `state.json` (capped to the last ~800).
- 2026-12-02: Reduced per-run noise with a per-run posting cap
  (`MAX_POSTS_PER_RUN = 12`) and importance ranking (`importance_score`):
  regional/Arab items, major-tournament items (Worlds, PMGC, Esports World
  Cup, IEM, etc.), transfer/roster/business items, and championship/title
  items score higher (additively) and are the ones that post when a run has
  more fresh items than the cap. Surplus items below the cap are still
  marked seen (`SKIP_CAP`) so they don't repeat on later runs, they just
  never post. Also removed the redundant 15-minute `schedule:` trigger from
  `deliver.yml` (its `push`/`outbox` and `workflow_dispatch` triggers already
  cover delivery), saving Actions minutes.
- 2026-12-02: Added three precision filters to drop remaining low-quality
  cards. `is_stats_or_profile` (`SKIP_STATS`) drops player/team stats and
  profile pages (e.g. "Trymbi - Pro Stats - Sheep Esports") without
  touching legitimate mid-sentence "stats" mentions. `is_game_release`
  (`SKIP_RELEASE`) drops game-as-product release/launch news (Steam
  launches, early access, release dates) with a keep-override for genuine
  esports signals (roster, signs, qualifies, champion, tournament, etc.) so
  real esports news is never dropped. `is_low_quality_card`
  (`SKIP_NOCONTENT`) drops empty "no-content" cards whose summary is under
  ~25 characters and whose link never resolved past the Google News
  redirect to a real publisher URL; such items are left unmarked in
  `state.json` so a later run can still post them if enrichment succeeds.
