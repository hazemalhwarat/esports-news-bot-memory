#!/usr/bin/env python3
"""TEMPORARY diagnostic: verify live Arabic translation end-to-end.

Fetches the first 2 English QUERIES feeds via the real Google News
url-builder, enriches + translates the first 2 entries of each, and prints
the results. No Discord post, no state.json write -- read-only smoke test.
"""

import os
import sys

import feedparser

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fetch_and_post_news as news  # noqa: E402


def main():
    total_items = 0
    title_ok = 0
    sum_ok = 0

    for query in news.QUERIES[:2]:
        url = news.build_google_news_url(query)
        try:
            raw = news.fetch_raw(url)
            parsed = feedparser.parse(raw)
        except Exception as exc:  # noqa: BLE001
            print(f"TRDIAG FEED_FAIL {url} {exc}")
            continue

        for entry in parsed.entries[:2]:
            link = getattr(entry, "link", None)
            title = getattr(entry, "title", None)
            if not link or not title:
                continue

            enriched = news.enrich_item(entry, link)
            headline_ar = news.translate_to_arabic(enriched.get("headline"))
            summary_ar = news.translate_to_arabic(enriched.get("summary"))

            total_items += 1
            if news._is_probably_arabic(headline_ar):
                title_ok += 1
            if summary_ar and news._is_probably_arabic(summary_ar):
                sum_ok += 1

            print(f"TRDIAG title_ar={(headline_ar or '')[:80]} || sum_ar={(summary_ar or '')[:120]}")

    print(f"TRDIAG_DONE items={total_items} title_ar_ok={title_ok} sum_ar_ok={sum_ok}")


if __name__ == "__main__":
    main()
