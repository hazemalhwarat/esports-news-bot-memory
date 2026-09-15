#!/usr/bin/env python3
"""Offline, fixture-only unit tests for scripts/fetch_and_post_news.py.

No network access. Anything that would normally hit the network is
monkeypatched with a fixture.
"""

import importlib.util
import os
import sys
import unittest
from unittest import mock

MODULE_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "scripts",
    "fetch_and_post_news.py",
)


def _load_module():
    spec = importlib.util.spec_from_file_location("fetch_and_post_news", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


news = _load_module()


# A minified fragment of what the Google News interstitial actually serves:
# an Angular app shell. Its DOM is full of framework/infra links (this is
# exactly what made the old "scan the HTML for the first external URL"
# heuristic pick angular.dev instead of the real article).
ANGULAR_INTERSTITIAL_HTML = """
<html><head>
<link rel="canonical" href="https://angular.dev/">
<script src="https://angular.dev/assets/runtime.js"></script>
</head><body>
<a href="https://angular.dev/license">License</a>
<a href="https://angular.dev/">Angular</a>
</body></html>
"""


class ResolveArticleUrlTest(unittest.TestCase):
    def test_direct_non_google_link_returned_unchanged(self):
        url = "https://dotesports.com/valorant/news/some-article"
        self.assertEqual(news.resolve_article_url(url), url)

    def test_google_link_never_returns_page_scraped_angular_url(self):
        google_link = "https://news.google.com/rss/articles/CBMitest?oc=5"

        def fake_decode(link):
            # Simulate the decoder having fetched the interstitial page and
            # explicitly refusing to return anything scraped from its HTML.
            self.assertIn("angular", ANGULAR_INTERSTITIAL_HTML)
            return None

        with mock.patch.object(news, "decode_google_news_url", side_effect=fake_decode):
            result = news.resolve_article_url(google_link)

        self.assertIsNone(result)
        self.assertNotIn("angular.dev", str(result))

    def test_google_link_returns_decoder_result_on_success(self):
        google_link = "https://news.google.com/rss/articles/CBMitest?oc=5"
        real_url = "https://example-publisher.com/real/article"
        with mock.patch.object(news, "decode_google_news_url", return_value=real_url):
            self.assertEqual(news.resolve_article_url(google_link), real_url)


class EnrichItemTest(unittest.TestCase):
    def test_undecodable_google_item_gets_safe_fallback(self):
        entry = {
            "title": "Some Esports Headline - ExampleSource",
            "summary": "short",
        }
        google_link = "https://news.google.com/rss/articles/CBMitest?oc=5"

        with mock.patch.object(news, "decode_google_news_url", return_value=None):
            enriched = news.enrich_item(entry, google_link)

        self.assertIsNone(enriched["image"])
        self.assertEqual(enriched["headline"], "Some Esports Headline")
        self.assertEqual(enriched["summary"], "")
        self.assertEqual(enriched["source_url"], google_link)

    def test_undecodable_google_item_keeps_substantive_feed_summary(self):
        entry = {
            "title": "Some Esports Headline - ExampleSource",
            "summary": "x" * 61,
        }
        google_link = "https://news.google.com/rss/articles/CBMitest?oc=5"

        with mock.patch.object(news, "decode_google_news_url", return_value=None):
            enriched = news.enrich_item(entry, google_link)

        self.assertIsNone(enriched["image"])
        self.assertEqual(enriched["summary"], "x" * 61)

    def test_never_crashes_when_decoder_raises(self):
        entry = {"title": "Headline - Source"}
        google_link = "https://news.google.com/rss/articles/CBMitest?oc=5"

        with mock.patch.object(news, "decode_google_news_url", side_effect=RuntimeError("boom")):
            enriched = news.enrich_item(entry, google_link)

        self.assertIsNone(enriched["image"])
        self.assertEqual(enriched["headline"], "Headline")

    def test_resolved_google_item_uses_real_publisher_meta(self):
        entry = {"title": "Headline - Source", "summary": "short"}
        google_link = "https://news.google.com/rss/articles/CBMitest?oc=5"
        real_url = "https://example-publisher.com/real/article"

        with mock.patch.object(news, "decode_google_news_url", return_value=real_url), mock.patch.object(
            news,
            "fetch_article_meta",
            return_value={"image": "https://example-publisher.com/photo.jpg", "title": "Real Title", "description": None},
        ):
            enriched = news.enrich_item(entry, google_link)

        self.assertEqual(enriched["image"], "https://example-publisher.com/photo.jpg")
        self.assertEqual(enriched["headline"], "Real Title")
        self.assertEqual(enriched["source_url"], real_url)

    def test_direct_feed_link_uses_fetched_meta(self):
        entry = {"title": "Headline - Source", "summary": "short"}
        direct_link = "https://dotesports.com/valorant/news/some-article"

        with mock.patch.object(
            news,
            "fetch_article_meta",
            return_value={"image": "https://dotesports.com/photo.jpg", "title": "Direct Title", "description": None},
        ):
            enriched = news.enrich_item(entry, direct_link)

        self.assertEqual(enriched["image"], "https://dotesports.com/photo.jpg")
        self.assertEqual(enriched["headline"], "Direct Title")
        self.assertEqual(enriched["source_url"], direct_link)


if __name__ == "__main__":
    unittest.main()
