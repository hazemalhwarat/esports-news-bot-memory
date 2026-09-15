#!/usr/bin/env python3
"""Standalone diagnostic: prove whether enrich_item() pulls real images/summaries
from live Google News + direct-feed items. Read-only: does NOT post to Discord
and does NOT touch state.json.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import feedparser

from fetch_and_post_news import (
    QUERIES,
    DIRECT_FEEDS,
    build_google_news_url,
    fetch_raw,
    resolve_article_url,
    enrich_item,
    _url_domain,
)

MAX_PER_FEED = 2


def build_feed_list():
    feeds = [build_google_news_url(q) for q in QUERIES[:3]]
    if DIRECT_FEEDS:
        feeds.append(DIRECT_FEEDS[0])
    return feeds


def main():
    total = 0
    with_real_img = 0
    with_summary = 0
    with_nongoogle_src = 0

    for feed_url in build_feed_list():
        try:
            raw = fetch_raw(feed_url)
            parsed = feedparser.parse(raw)
        except Exception as exc:  # noqa: BLE001
            print(f"DIAG_ERR {feed_url} {exc}")
            continue

        entries = parsed.entries[:MAX_PER_FEED]
        for entry in entries:
            link = getattr(entry, "link", None)
            if not link:
                continue
            try:
                resolved = resolve_article_url(link)
                enriched = enrich_item(entry, link)

                source_url = enriched.get("source_url") or resolved or link
                src_domain = _url_domain(source_url) or "orig"
                image = enriched.get("image")
                img_domain = _url_domain(image) or "NONE"
                summary = enriched.get("summary") or ""
                headline = enriched.get("headline") or getattr(entry, "title", "") or ""

                total += 1
                if img_domain != "NONE":
                    with_real_img += 1
                if len(summary) > 0:
                    with_summary += 1
                if src_domain not in ("NONE", None) and "google" not in src_domain:
                    with_nongoogle_src += 1

                print(
                    f"DIAG src={src_domain} img={img_domain} sumlen={len(summary)} "
                    f":: {headline[:80]}"
                )
                print(f"  IMGURL={image or 'NONE'}")
                print(f"  SUM={summary[:200]}")
            except Exception as exc:  # noqa: BLE001
                print(f"DIAG_ERR {link} {exc}")

    print(
        f"DIAG_DONE items={total} with_real_img={with_real_img} "
        f"with_summary={with_summary} with_nongoogle_src={with_nongoogle_src}"
    )


if __name__ == "__main__":
    main()
