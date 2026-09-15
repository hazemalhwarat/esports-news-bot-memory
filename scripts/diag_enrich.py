#!/usr/bin/env python3
"""Temporary live diagnostic for enrich_item()/resolve_article_url().

Fetches a small slice of real feeds (no Discord, no state.json writes) and
prints what enrichment actually resolves for each item, so the decoder's
real-world hit rate can be checked against live Google News data.
"""

import sys
import urllib.parse
import urllib.request

import feedparser

from fetch_and_post_news import (
    QUERIES,
    DIRECT_FEEDS,
    USER_AGENT,
    FETCH_TIMEOUT,
    build_google_news_url,
    enrich_item,
)

ENTRIES_PER_FEED = 2


def fetch_raw(url):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT) as resp:
        return resp.read()


def _domain(url):
    if not url:
        return "NONE"
    try:
        return urllib.parse.urlsplit(url).netloc.lower() or "NONE"
    except Exception:  # noqa: BLE001
        return "NONE"


def main():
    feed_urls = [build_google_news_url(q) for q in QUERIES[:3]]
    feed_urls += [DIRECT_FEEDS[0]]

    items = 0
    real_img = 0
    real_summary = 0
    real_src = 0

    for url in feed_urls:
        print(f"DIAG_FEED {url}")
        try:
            raw = fetch_raw(url)
            parsed = feedparser.parse(raw)
        except Exception as exc:  # noqa: BLE001
            print(f"DIAG_FEED_FAIL {url} {exc}")
            continue

        for entry in parsed.entries[:ENTRIES_PER_FEED]:
            title = getattr(entry, "title", None)
            link = getattr(entry, "link", None)
            if not title or not link:
                continue
            enriched = enrich_item(entry, link.strip())
            source_url = enriched.get("source_url") or link
            src_domain = _domain(source_url)
            img_url = enriched.get("image")
            img_domain = _domain(img_url)
            summary = enriched.get("summary") or ""
            headline = enriched.get("headline") or title

            print(f"DIAG src={src_domain} img={img_domain} sumlen={len(summary)} :: {headline[:80]}")
            print(f"  IMGURL={img_url}")
            print(f"  SUM={summary[:160]}")

            items += 1
            if src_domain != "NONE" and "google" not in src_domain and "gstatic" not in src_domain:
                real_src += 1
            if img_url:
                real_img += 1
            if len(summary) > 60:
                real_summary += 1

    print(f"DIAG_DONE items={items} real_img={real_img} summary={real_summary} real_src={real_src}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
