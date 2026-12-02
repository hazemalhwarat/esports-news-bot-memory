#!/usr/bin/env python3
"""Offline, fixture-only unit tests for scripts/fetch_and_post_news.py.

No network access. Anything that would normally hit the network is
monkeypatched with a fixture.
"""

import base64
import importlib.util
import json
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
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


class DecodeGoogleNewsUrlTest(unittest.TestCase):
    def test_batchexecute_response_parser_returns_embedded_url(self):
        real_url = "https://example-publisher.com/real/article"
        inner_json = json.dumps(["garturlres", real_url, 1])
        wrb_entry = ["wrb.fr", "Fbv4je", inner_json, None, None, None, "generic"]
        line = json.dumps([wrb_entry])
        raw_response = ")]}'\n\n238\n" + line + "\n26\n" + json.dumps([["di", 1]])

        parsed = news._parse_batchexecute_response(raw_response)
        self.assertEqual(parsed, real_url)

    def test_batchexecute_response_parser_returns_none_on_garbage(self):
        self.assertIsNone(news._parse_batchexecute_response(")]}'\nnot json at all"))
        self.assertIsNone(news._parse_batchexecute_response(""))

    def test_base64_token_decode_returns_embedded_url(self):
        real_url = "https://example-publisher.com/real/article"
        token_bytes = f'\x08\x13"{real_url}\x00trailer'.encode("utf-8", errors="ignore")
        token = base64.urlsafe_b64encode(token_bytes).decode("ascii").rstrip("=")

        decoded = news._decode_token_base64(token)
        self.assertEqual(decoded, real_url)

    def test_base64_token_decode_returns_none_for_non_url_payload(self):
        token = base64.urlsafe_b64encode(b"no url in here").decode("ascii").rstrip("=")
        self.assertIsNone(news._decode_token_base64(token))

    def test_validation_rejects_angular_dev(self):
        self.assertFalse(news._is_valid_publisher_url("https://angular.dev/license"))

    def test_validation_rejects_google_hosts(self):
        self.assertFalse(news._is_valid_publisher_url("https://news.google.com/articles/xyz"))
        self.assertFalse(news._is_valid_publisher_url("https://www.google.com/something"))
        self.assertFalse(news._is_valid_publisher_url("https://lh3.googleusercontent.com/abc"))
        self.assertFalse(news._is_valid_publisher_url("https://fonts.gstatic.com/font.woff"))

    def test_validation_accepts_real_publisher_url(self):
        self.assertTrue(news._is_valid_publisher_url("https://dotesports.com/valorant/news/some-article"))

    def test_validation_rejects_bare_domain_with_no_path(self):
        self.assertFalse(news._is_valid_publisher_url("https://example.com"))
        self.assertFalse(news._is_valid_publisher_url("https://example.com/"))

    def test_extract_token_handles_all_three_markers(self):
        self.assertEqual(
            news._extract_google_news_token("https://news.google.com/articles/CBMitest?oc=5"),
            "CBMitest",
        )
        self.assertEqual(
            news._extract_google_news_token("https://news.google.com/rss/articles/CBMitest2?oc=5"),
            "CBMitest2",
        )
        self.assertEqual(
            news._extract_google_news_token("https://news.google.com/read/CBMitest3"),
            "CBMitest3",
        )

    def test_decode_google_news_url_never_returns_angular_dev(self):
        google_link = "https://news.google.com/rss/articles/CBMitest?oc=5"

        with mock.patch.object(news, "_decode_token_base64", return_value="https://angular.dev/license"), \
             mock.patch.object(news, "_decode_via_batchexecute", return_value="https://angular.dev/license"):
            result = news.decode_google_news_url(google_link)

        self.assertIsNone(result)

    def test_decode_google_news_url_returns_valid_batchexecute_result(self):
        google_link = "https://news.google.com/rss/articles/CBMitest?oc=5"
        real_url = "https://example-publisher.com/real/article"

        with mock.patch.object(news, "_decode_token_base64", return_value=None), \
             mock.patch.object(news, "_decode_via_batchexecute", return_value=real_url):
            result = news.decode_google_news_url(google_link)

        self.assertEqual(result, real_url)


class GeneralNewspaperSourceTest(unittest.TestCase):
    """General newspapers (e.g. الشرق الأوسط) are no longer source-blocked;
    the esports-relevance filter is the only gatekeeper for their items."""

    def test_source_blocklist_removed(self):
        self.assertFalse(hasattr(news, "SOURCE_BLOCKLIST"))
        self.assertFalse(hasattr(news, "is_blocked_source"))

    def test_general_paper_esports_item_passes_relevance_filter(self):
        text = "الشرق الأوسط: فريق فالورانت يتأهل إلى بطولة العالم للرياضات الإلكترونية"
        self.assertTrue(news.is_relevant(text))

    def test_general_paper_non_esports_item_still_fails_relevance_filter(self):
        text = "الشرق الأوسط: الحكومة تعلن عن ميزانية جديدة للعام المقبل"
        self.assertFalse(news.is_relevant(text))

    def test_general_paper_betting_item_still_excluded(self):
        text = "aawsat: esports betting odds and predictions for the grand final"
        self.assertFalse(news.is_relevant(text))


class IsGameUpdateTest(unittest.TestCase):
    """Game-as-product/update/monetization content must be dropped, while
    competitive/esports news (including roster "update" phrasing) must pass
    through untouched."""

    KEEP_SAMPLES = [
        "PUBG Mobile PMGC 2026: Twisted Minds qualifies for the finals",
        "Team Falcons update their VALORANT roster ahead of Champions",
        "PUBG Mobile PMPL Arabia: فالكونز يتصدر الترتيب",
        "تحديث التشكيلة: نيجما جالاكسي تضم لاعبًا",
    ]

    DROP_SAMPLES = [
        "PUBG Mobile 3.5 update brings a new map and weapon",
        "PUBG Mobile redeem codes for free UC today",
        "تحديث ببجي موبايل الجديد يضيف خريطة جديدة",
        "VALORANT patch notes 9.0: agent changes",
    ]

    def test_keep_samples_are_not_flagged_as_game_update(self):
        for text in self.KEEP_SAMPLES:
            with self.subTest(text=text):
                self.assertFalse(news.is_game_update(text))

    def test_drop_samples_are_flagged_as_game_update(self):
        for text in self.DROP_SAMPLES:
            with self.subTest(text=text):
                self.assertTrue(news.is_game_update(text))

    def test_bare_update_and_season_terms_are_not_in_exclude_list(self):
        for bare_term in ("update", "تحديث", "season", "موسم", "new roster", "new lineup"):
            self.assertNotIn(bare_term, news.GAME_UPDATE_EXCLUDE_TERMS)


class IsStatsOrProfileTest(unittest.TestCase):
    TRUE_SAMPLES = [
        "Trymbi - Pro Stats - Sheep Esports",
        "VAEII - Pro Stats",
        "Faker - Player Stats",
    ]

    FALSE_SAMPLES = [
        "Team Falcons sign new IGL",
        "G2 breaks viewership stats record",
    ]

    def test_true_samples_are_flagged(self):
        for title in self.TRUE_SAMPLES:
            with self.subTest(title=title):
                self.assertTrue(news.is_stats_or_profile(title))

    def test_false_samples_are_not_flagged(self):
        for title in self.FALSE_SAMPLES:
            with self.subTest(title=title):
                self.assertFalse(news.is_stats_or_profile(title))


class IsGameReleaseTest(unittest.TestCase):
    TRUE_SAMPLES = [
        "Food Devils Launches on Steam After Review Delay",
        "New shooter now available on Steam",
        "Roguelike enters early access",
        "RPG release date revealed",
    ]

    FALSE_SAMPLES = [
        "Team Vitality signs roster for new season",
        "Navi qualifies for the grand final",
    ]

    def test_true_samples_are_flagged(self):
        for title in self.TRUE_SAMPLES:
            with self.subTest(title=title):
                self.assertTrue(news.is_game_release(title, ""))

    def test_false_samples_are_not_flagged(self):
        for title in self.FALSE_SAMPLES:
            with self.subTest(title=title):
                self.assertFalse(news.is_game_release(title, ""))

    def test_keep_override_protects_esports_news_mentioning_release(self):
        title = "Team Falcons signs roster ahead of game's early access launch"
        self.assertFalse(news.is_game_release(title, ""))


class IsLowQualityCardTest(unittest.TestCase):
    def test_empty_summary_and_google_redirect_url_is_low_quality(self):
        self.assertTrue(
            news.is_low_quality_card(
                "Xzz", "", "https://news.google.com/rss/articles/CBMabc", "https://news.google.com/rss/articles/CBMabc"
            )
        )

    def test_real_summary_is_not_low_quality(self):
        self.assertFalse(
            news.is_low_quality_card(
                "Xzz",
                "This is a real, substantive summary sentence about the story.",
                "https://news.google.com/rss/articles/CBMabc",
                "https://news.google.com/rss/articles/CBMabc",
            )
        )

    def test_resolved_publisher_url_is_not_low_quality_even_with_short_summary(self):
        self.assertFalse(
            news.is_low_quality_card(
                "Headline", "short", "https://example-publisher.com/real/article", "https://news.google.com/rss/articles/CBMabc"
            )
        )


class ParseGtxTest(unittest.TestCase):
    def test_parses_single_segment(self):
        self.assertEqual(
            news._parse_gtx('[[["مرحبا","hello",null,null,10]],null,"en"]'),
            "مرحبا",
        )

    def test_joins_multiple_segments(self):
        self.assertEqual(
            news._parse_gtx('[[["مرحبا","hello",null,null,10],[" يا صديقي","friend",null,null,10]],null,"en"]'),
            "مرحبا يا صديقي",
        )

    def test_returns_empty_on_garbage(self):
        self.assertEqual(news._parse_gtx("not json"), "")
        self.assertEqual(news._parse_gtx("[]"), "")


class ParseMymemoryTest(unittest.TestCase):
    def test_parses_translated_text(self):
        self.assertEqual(
            news._parse_mymemory('{"responseData":{"translatedText":"مرحبا"}}'),
            "مرحبا",
        )

    def test_returns_empty_on_garbage(self):
        self.assertEqual(news._parse_mymemory("not json"), "")
        self.assertEqual(news._parse_mymemory("{}"), "")


class IsProbablyArabicTest(unittest.TestCase):
    def test_arabic_text_is_detected(self):
        self.assertTrue(news._is_probably_arabic("الرياض تستضيف"))

    def test_english_text_is_not_detected(self):
        self.assertFalse(news._is_probably_arabic("Team wins final"))

    def test_empty_text_is_not_detected(self):
        self.assertFalse(news._is_probably_arabic(""))
        self.assertFalse(news._is_probably_arabic(None))


class TranslateToArabicTest(unittest.TestCase):
    def setUp(self):
        news._network_fetch_count = 0

    def test_empty_text_returned_unchanged(self):
        self.assertEqual(news.translate_to_arabic(""), "")
        self.assertEqual(news.translate_to_arabic("   "), "   ")

    def test_already_arabic_text_skips_network_entirely(self):
        arabic_text = "الرياض تستضيف بطولة إلكترونية"
        with mock.patch.object(news, "_fetch_gtx_translation", side_effect=RuntimeError("boom")), \
             mock.patch.object(news, "_fetch_mymemory_translation", side_effect=RuntimeError("boom")):
            result = news.translate_to_arabic(arabic_text)
        self.assertEqual(result, arabic_text)

    def test_falls_back_to_original_when_both_endpoints_fail(self):
        with mock.patch.object(news, "_fetch_gtx_translation", side_effect=RuntimeError("boom")), \
             mock.patch.object(news, "_fetch_mymemory_translation", side_effect=RuntimeError("boom")):
            result = news.translate_to_arabic("Team wins final")
        self.assertEqual(result, "Team wins final")

    def test_uses_gtx_result_when_available(self):
        with mock.patch.object(
            news, "_fetch_gtx_translation", return_value='[[["فريق يفوز","Team wins",null,null,10]],null,"en"]'
        ), mock.patch.object(news, "_fetch_mymemory_translation", side_effect=RuntimeError("should not be called")):
            result = news.translate_to_arabic("Team wins")
        self.assertEqual(result, "فريق يفوز")

    def test_falls_back_to_mymemory_when_gtx_fails(self):
        with mock.patch.object(news, "_fetch_gtx_translation", side_effect=RuntimeError("boom")), \
             mock.patch.object(
                 news, "_fetch_mymemory_translation", return_value='{"responseData":{"translatedText":"فريق يفوز"}}'
             ):
            result = news.translate_to_arabic("Team wins")
        self.assertEqual(result, "فريق يفوز")


class PublishedTimeFromHtmlTest(unittest.TestCase):
    def test_article_published_time_meta(self):
        html_text = (
            "<html><head>"
            '<meta property="article:published_time" content="2026-11-27T10:00:00Z">'
            "</head><body>Article body</body></html>"
        )
        result = news._published_time_from_html(html_text)
        self.assertEqual(result, datetime(2026, 11, 27, 10, 0, 0, tzinfo=timezone.utc))

    def test_json_ld_date_published(self):
        html_text = (
            "<html><head>"
            '<script type="application/ld+json">'
            '{"@context":"https://schema.org","@type":"NewsArticle",'
            '"datePublished":"2026-11-26T08:30:00+00:00"}'
            "</script></head><body>Article body</body></html>"
        )
        result = news._published_time_from_html(html_text)
        self.assertEqual(result, datetime(2026, 11, 26, 8, 30, 0, tzinfo=timezone.utc))

    def test_returns_none_when_absent(self):
        html_text = "<html><head><title>No dates here</title></head><body>Nothing</body></html>"
        self.assertIsNone(news._published_time_from_html(html_text))

    def test_returns_none_on_empty_or_garbage(self):
        self.assertIsNone(news._published_time_from_html(""))
        self.assertIsNone(news._published_time_from_html(None))


class IsStaleTest(unittest.TestCase):
    def test_48h_old_real_date_is_stale(self):
        now = datetime(2026, 11, 28, 12, 0, 0, tzinfo=timezone.utc)
        published_dt = now - timedelta(hours=48)
        self.assertTrue(news._is_stale(published_dt, now, news.MAX_AGE_HOURS))

    def test_2h_old_real_date_is_fresh(self):
        now = datetime(2026, 11, 28, 12, 0, 0, tzinfo=timezone.utc)
        published_dt = now - timedelta(hours=2)
        self.assertFalse(news._is_stale(published_dt, now, news.MAX_AGE_HOURS))

    def test_none_is_never_stale(self):
        now = datetime(2026, 11, 28, 12, 0, 0, tzinfo=timezone.utc)
        self.assertFalse(news._is_stale(None, now, news.MAX_AGE_HOURS))


class IsResultTest(unittest.TestCase):
    """Broadened result/score/standings exclusion, with a keep-override for
    major-announcement signals (signings, transfers, sponsorships,
    announcements, qualifications, championship titles)."""

    DROP_SAMPLES = [
        "Team A beats Team B 2-1",
        "PMGC Day 2 results and standings",
        "Gen.G defeated T1 in the final",
        "ببجي موبايل: نتائج اليوم الثاني والترتيب",
        "فالكونز يتغلّب على الخصم",
    ]

    KEEP_SAMPLES = [
        "Team Falcons sign a new VALORANT player",
        "Twisted Minds announce their PUBG Mobile roster",
        "Nigma Galaxy qualifies for Worlds",
        "T1 crowned champions of Worlds 2026",
        "فالكونز يضم لاعبًا جديدًا",
        "تتويج نيجما جالاكسي بطلاً",
    ]

    def test_drop_samples_are_flagged_as_result(self):
        for text in self.DROP_SAMPLES:
            with self.subTest(text=text):
                self.assertTrue(news.is_result(text))

    def test_keep_samples_are_not_flagged_as_result(self):
        for text in self.KEEP_SAMPLES:
            with self.subTest(text=text):
                self.assertFalse(news.is_result(text))

    def test_bare_win_terms_are_not_in_exclude_lists(self):
        for bare_term in ("win", "won", "فاز"):
            self.assertNotIn(bare_term, news.RESULT_EXCLUDE_TERMS_EN)
            self.assertNotIn(bare_term, news.RESULT_EXCLUDE_TERMS_AR)


class StorySignatureTest(unittest.TestCase):
    def test_same_event_different_wording_shares_signature_or_high_overlap(self):
        title_a = "Team Falcons defeat Nigma Galaxy to win PUBG Mobile PMGC 2026 crown - Dot Esports"
        title_b = "Team Falcons defeat Nigma Galaxy to win PUBG Mobile PMGC 2026 title | Esports Insider"

        sig_a = news.story_signature(title_a)
        sig_b = news.story_signature(title_b)

        self.assertGreaterEqual(news.signature_jaccard(sig_a, sig_b), 0.8)
        self.assertTrue(news.is_duplicate_story(sig_a, [sig_b]))

    def test_unrelated_titles_are_not_duplicates(self):
        title_a = "Team Falcons sign a new VALORANT player ahead of Champions"
        title_b = "Nigma Galaxy qualifies for the PUBG Mobile World Championship"

        sig_a = news.story_signature(title_a)
        sig_b = news.story_signature(title_b)

        self.assertLess(news.signature_jaccard(sig_a, sig_b), 0.8)
        self.assertFalse(news.is_duplicate_story(sig_a, [sig_b]))

    def test_strips_trailing_source_suffix(self):
        sig_with_source = news.story_signature("Some Headline About A Team - ExampleSource")
        sig_without_source = news.story_signature("Some Headline About A Team")
        self.assertEqual(sig_with_source, sig_without_source)

    def test_drops_stopwords_and_short_tokens(self):
        sig = news.story_signature("The a an of in on it as is to")
        self.assertEqual(sig, tuple())

    def test_empty_title_returns_empty_tuple(self):
        self.assertEqual(news.story_signature(""), tuple())
        self.assertEqual(news.story_signature(None), tuple())


class SignatureJaccardTest(unittest.TestCase):
    def test_identical_sets_are_1(self):
        sig = ("falcons", "pubg", "title")
        self.assertEqual(news.signature_jaccard(sig, sig), 1.0)

    def test_disjoint_sets_are_0(self):
        self.assertEqual(
            news.signature_jaccard(("falcons", "pubg"), ("nigma", "valorant")),
            0.0,
        )

    def test_both_empty_is_0(self):
        self.assertEqual(news.signature_jaccard(tuple(), tuple()), 0.0)


class ImportanceScoreTest(unittest.TestCase):
    def _candidate(self, title, summary_raw="", is_regional=False, published_dt=None):
        return {
            "title": title,
            "summary_raw": summary_raw,
            "is_regional": is_regional,
            "published_dt": published_dt or datetime(2026, 11, 28, 12, 0, 0, tzinfo=timezone.utc),
        }

    def test_regional_item_scores_higher_than_generic(self):
        regional = self._candidate("Jordanian team announces new jersey", is_regional=True)
        generic = self._candidate("Some team announces new jersey", is_regional=False)
        self.assertGreater(news.importance_score(regional), news.importance_score(generic))

    def test_worlds_item_scores_higher_than_base(self):
        worlds = self._candidate("Team X advances to Worlds 2026")
        base = self._candidate("A random esports blog post")
        self.assertGreater(news.importance_score(worlds), news.importance_score(base))

    def test_transfer_item_scores_higher_than_base(self):
        transfer = self._candidate("Team Falcons sign a new VALORANT player")
        base = self._candidate("A random esports blog post")
        self.assertGreater(news.importance_score(transfer), news.importance_score(base))

    def test_championship_item_scores_higher_than_base(self):
        champ = self._candidate("T1 crowned champions of Worlds 2026")
        base = self._candidate("A random esports blog post")
        self.assertGreater(news.importance_score(champ), news.importance_score(base))

    def test_scores_stack_additively(self):
        base = self._candidate("A random esports blog post")
        transfer = self._candidate("Team Falcons sign a new VALORANT player")
        regional_transfer = self._candidate(
            "Jordanian team Falcons sign a new VALORANT player", is_regional=True
        )
        worlds_regional_transfer = self._candidate(
            "Jordanian team Falcons sign a new VALORANT player ahead of Worlds 2026",
            is_regional=True,
        )

        base_score = news.importance_score(base)
        transfer_score = news.importance_score(transfer)
        regional_transfer_score = news.importance_score(regional_transfer)
        stacked_score = news.importance_score(worlds_regional_transfer)

        self.assertGreater(transfer_score, base_score)
        self.assertGreater(regional_transfer_score, transfer_score)
        self.assertGreater(stacked_score, regional_transfer_score)
        # Exact additive check: base(10) + regional(100) + major(40) + transfer(30)
        self.assertEqual(stacked_score, 10 + 100 + 40 + 30)

    def test_summary_text_is_also_scored(self):
        with_summary = self._candidate("Team update", summary_raw="They sign a new player today")
        without_summary = self._candidate("Team update", summary_raw="Nothing special happened")
        self.assertGreater(news.importance_score(with_summary), news.importance_score(without_summary))


class SelectToPostTest(unittest.TestCase):
    def _candidate(self, title, is_regional=False, minutes_ago=0):
        return {
            "title": title,
            "summary_raw": "",
            "is_regional": is_regional,
            "published_dt": datetime(2026, 11, 28, 12, 0, 0, tzinfo=timezone.utc)
            - timedelta(minutes=minutes_ago),
        }

    def test_keeps_highest_scored_and_sheds_the_rest(self):
        high_1 = self._candidate("Jordanian team signs for Worlds 2026", is_regional=True)
        high_2 = self._candidate("T1 crowned champions of Worlds 2026", is_regional=True)
        low_items = [self._candidate(f"Generic esports story {i}") for i in range(5)]
        items = [high_1, high_2] + low_items

        to_post, shed = news.select_to_post(items, 2)

        self.assertEqual(len(to_post), 2)
        self.assertEqual(len(shed), 5)
        self.assertEqual({id(x) for x in to_post}, {id(high_1), id(high_2)})
        for item in shed:
            self.assertIn(item, low_items)

    def test_max_n_greater_than_item_count_sheds_nothing(self):
        items = [self._candidate(f"Story {i}") for i in range(3)]
        to_post, shed = news.select_to_post(items, 12)
        self.assertEqual(len(to_post), 3)
        self.assertEqual(shed, [])

    def test_ties_broken_by_published_dt_desc(self):
        older = self._candidate("Story A", minutes_ago=30)
        newer = self._candidate("Story B", minutes_ago=0)
        to_post, shed = news.select_to_post([older, newer], 1)
        self.assertEqual(to_post, [newer])
        self.assertEqual(shed, [older])


if __name__ == "__main__":
    unittest.main()
