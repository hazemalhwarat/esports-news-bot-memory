#!/usr/bin/env python3
"""Fetch fresh esports news from RSS feeds and post new items to Discord.

Deterministic pipeline:
  1. Fetch a fixed set of RSS feeds (Google News searches + direct site feeds).
  2. Keep only entries with a title, link and a publish timestamp that fall
     between 1 hour in the future and 12 hours in the past.
  3. Dedup within this run by normalized title.
  4. Drop anything already recorded as sent in state.json (by normalized
     title or canonical URL).
  5. Post the remaining items to Discord one at a time, newest first, each
     as its own single-embed message, only recording an item as sent once
     its own POST succeeds.
"""

import base64
import binascii
import calendar
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

import feedparser

STATE_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "state.json")

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
FETCH_TIMEOUT = 25
POST_TIMEOUT = 25
POST_SLEEP_SECONDS = 1.2
SENT_ITEMS_MAX_AGE_DAYS = 10
MIN_AGE_HOURS = -1
MAX_AGE_HOURS = 12
MAX_AGE_HOURS_AR = 6
FOOTER_TEXT = "GG Esports Watch"
IMAGE_FETCH_TIMEOUT = 6
NETWORK_FETCH_MAX_PER_RUN = 50
MAX_POSTS_PER_RUN = 12

COMPETITIVE_TERMS = [
    "esports", "valorant", "vct", "vcl", "counter-strike", "counter strike", "cs2", "csgo", "cs:go",
    "blast", "iem", "esl", "pgl", "league of legends", "lol esports", "worlds", "msi", "lck", "lpl",
    "lec", "lcs", "lta", "dota", "the international", "esl one", "overwatch", "owcs", "rocket league",
    "rlcs", "mobile legends", "mlbb", "mpl", "pubg", "pmsl", "pmgc", "free fire", "ffwc", "call of duty",
    "cdl", "rainbow six", "r6", "siege", "apex legends", "algs", "fortnite", "fncs", "ea fc", "eafc",
    "fc pro", "fifa esports", "street fighter", "tekken", "mortal kombat", "super smash", "evo", "fgc",
    "starcraft", "wild rift", "honor of kings", "kpl", "king of glory", "teamfight tactics", "tft",
    "brawl stars", "clash royale", "crossfire", "hearthstone", "arena of valor", "marvel rivals",
    "deadlock", "roster", "lineup", "igl", "benched", "grand final", "playoff", "group stage",
    "quarterfinal", "semifinal", "prize pool", "tournament", "championship", "qualifier", "franchise",
    "pro team", "pro player", "bootcamp", "major",
    "رياضات إلكترونية", "الرياضات الإلكترونية", "رياضات الكترونية", "إسبورتس", "اسبورتس",
    "قيمرز8", "كأس العالم للرياضات الإلكترونية",
    "فالورانت", "كاونتر سترايك", "كاونتر سترايك 2", "ليج أوف ليجندز", "ليق أوف ليجندز", "دوتا",
    "ببجي", "بابجي", "فري فاير", "كول أوف ديوتي", "أوفرواتش", "روكيت ليق", "فورتنايت",
    "الرياضات الالكترونية", "بطولة إلكترونية", "دوري إلكتروني",
]

EXCLUDE_TERMS = [
    "minecraft", "roblox", "stardew", "animal crossing", "the sims", "genshin", "honkai", "zelda",
    "elden ring", "baldur", "gta", "grand theft auto", "terraria", "fall guys", "among us", "palworld",
    "pokemon go", "hogwarts", "sea of thieves", "cozy game", "speedrun", "nintendo direct", "game pass",
    "wordle", "gpu", "headset review", "best settings", "walkthrough", "giveaway", "coupon",
    "discount code",
    "prediction market", "prediction markets", "betting", "betting odds", "betting preview",
    "betting tips", "sports betting", "how to bet", "where to bet", "sportsbook", "draftkings",
    "fanduel", "robinhood", "bet365", "oddspedia", "moneyline", "parlay", "wager", "gambling",
    "odds", "who will win", "match prediction",
]


def is_relevant(text):
    t = text.lower()
    if any(term in t for term in EXCLUDE_TERMS):
        return False
    return any(term in t for term in COMPETITIVE_TERMS)


# Game-as-product / patch / monetization phrases. These are deliberately
# specific multi-word phrases, never bare words like "update" or "تحديث" or
# "season"/"موسم", because those bare words also appear in wanted competitive
# phrases such as "roster update" / "تحديث التشكيلة".
GAME_UPDATE_EXCLUDE_TERMS = [
    "patch notes", "patch note", "new update", "game update", "latest update",
    "update is now", "update brings", "update adds", "update introduces",
    "update rolls out", "update available", "version update", "new patch",
    "maintenance", "apk", "download link", "how to download", "free download",
    "redeem code", "redemption code", "redeem codes", "free uc", "free skins",
    "free skin", "free rewards", "free crates", "free outfit", "new weapon",
    "new vehicle", "new map added", "new game mode", "new character",
    "new skin", "new outfit", "royale pass", "royal pass", "lucky spin",
    "crate opening", "datamine", "data mine", "test server", "beta version",
    "beta update",
    "تحديث اللعبة", "التحديث الجديد", "تحديث جديد للعبة", "باتش", "تنزيل",
    "تحميل اللعبة", "رابط التحميل", "أكواد", "رموز استبدال", "شدات مجانية",
    "سكنات", "سكن جديد", "سلاح جديد", "مركبة جديدة", "خريطة جديدة", "وضع جديد",
    "صيانة", "تسريبات", "الرويال باس", "باس ملكي", "عجلة الحظ",
]


def is_game_update(text):
    t = text.lower()
    return any(term in t for term in GAME_UPDATE_EXCLUDE_TERMS)


# Player/team stats and profile pages (e.g. "Trymbi - Pro Stats - Sheep
# Esports"), not news. Matched on a trailing " - <suffix>" so a bare mid-
# sentence "stats" (e.g. "G2 breaks viewership stats record") is never
# dropped, plus a few unambiguous multi-word phrases.
STATS_PROFILE_SUFFIXES = (
    " - pro stats", " - player stats", " - stats", " - profile", " - player profile",
)
STATS_PROFILE_CONTAINS_TERMS = ("pro stats", "player stats", "player profile")


def is_stats_or_profile(title):
    t = (title or "").lower().strip()
    if any(t.endswith(suffix) for suffix in STATS_PROFILE_SUFFIXES):
        return True
    return any(term in t for term in STATS_PROFILE_CONTAINS_TERMS)


# Game release/launch (product news), not esports news. Deliberately
# specific multi-word phrases. A keep-override protects genuine esports
# news that happens to mention a release in passing (e.g. "signs ahead of
# the game's early access launch").
GAME_RELEASE_TERMS = [
    "launches on steam", "launches on pc", "launches on console", "launches on ios",
    "launches on android", "out now on steam", "now available on steam",
    "available now on steam", "released on steam", "steam release", "coming to steam",
    "early access", "release date", "demo available", "playtest", "open beta",
    "closed beta", "out now on",
]

GAME_RELEASE_KEEP_OVERRIDE_TERMS = [
    "roster", "signs", "signing", "signed", "transfer", "qualifies", "qualified",
    "champion", "champions", "tournament", "league", "playoffs", "grand final",
    "grand finals", "acquires", "acquisition", "franchise",
]


def is_game_release(title, summary):
    t = f"{title or ''} {summary or ''}".lower()
    if not any(term in t for term in GAME_RELEASE_TERMS):
        return False
    title_lower = (title or "").lower()
    if any(term in title_lower for term in GAME_RELEASE_KEEP_OVERRIDE_TERMS):
        return False
    if is_regional(title or ""):
        return False
    return True


REGION_TERMS_EN = [
    "jordan", "jordanian", "amman", "saudi", "arabia", "ksa", "riyadh", "jeddah", "gamers8", "uae",
    "emirati", "dubai", "abu dhabi", "qatar", "qatari", "doha", "kuwait", "kuwaiti", "iraq", "iraqi",
    "baghdad", "syria", "syrian", "palestine", "palestinian", "gaza", "egypt", "egyptian", "cairo",
    "lebanon", "lebanese", "beirut", "yemen", "yemeni", "bahrain", "oman", "omani", "morocco",
    "moroccan", "algeria", "algerian", "tunisia", "tunisian", "libya", "libyan", "mena", "arab",
    "arabic", "maghreb", "middle east", "north africa", "esports world cup", "gulf esports",
]

REGION_TERMS_AR = [
    "الأردن", "اردني", "أردني", "عمّان", "السعودية", "سعودي", "الرياض", "جدة", "الإمارات", "دبي",
    "أبوظبي", "قطر", "الدوحة", "الكويت", "العراق", "بغداد", "سوريا", "فلسطين", "غزة", "مصر", "القاهرة",
    "لبنان", "بيروت", "اليمن", "البحرين", "عُمان", "المغرب", "الجزائر", "تونس", "ليبيا", "الخليج",
    "العربية", "عربي", "مينا",
]

_REGION_EN_PATTERN = re.compile(
    r"\b(" + "|".join(re.escape(term) for term in REGION_TERMS_EN) + r")\b",
    re.IGNORECASE,
)


def is_regional(text):
    if any(term in text for term in REGION_TERMS_AR):
        return True
    return bool(_REGION_EN_PATTERN.search(text))


LIVE_RECAP_TERMS = [
    "live score", "live scores", "live updates", "live blog", "live coverage", "live stream",
    "livestream", "as it happened", "watch live", "how to watch", "where to watch", "live now",
    "liveblog", "play-by-play", "play by play", "recap", "highlights", "highlight reel",
    "full match", "full game", "in review", "day 1 recap", "day 2 recap",
]

LIVE_RECAP_PATTERNS = [
    re.compile(r"\bvod\b"),
    re.compile(r"\bmap\s*[1-5]\b"),
]


def is_live_or_recap(text):
    t = text.lower()
    if any(term in t for term in LIVE_RECAP_TERMS):
        return True
    if "watch:" in t:
        return True
    return any(pattern.search(t) for pattern in LIVE_RECAP_PATTERNS)


MATCH_VS_PATTERN = re.compile(r"\bvs\.?\b", re.IGNORECASE)
MATCH_SCORELINE_PATTERN = re.compile(r"(?<!\d)\d{1,2}\s*[-–—:]\s*\d{1,2}(?!\d)")


def is_match_result(text):
    t = text.lower()
    if MATCH_VS_PATTERN.search(t):
        return True
    if MATCH_SCORELINE_PATTERN.search(text):
        return True
    return False


# Broader result/score/standings exclusion. These are specific multi-word
# (or clearly-delimited) phrases, never bare words like "win"/"won"/"فاز",
# since those also appear in wanted non-result news (e.g. "winner of a new
# sponsorship deal").
RESULT_EXCLUDE_TERMS_EN = [
    "final score", "full results", "match results", "results and standings",
    "day 1 results", "day 2 results", "day 3 results", "day 4 results",
    "overall standings", "final standings", "group standings", "standings after",
    "points table", "leaderboard", " beats ", " beat ", "defeated", "defeats",
    " def. ", "edges out", "edge out", "takes down", "knocked out",
    "eliminated from", "win over", "victory over", "sweeps", "swept",
    "grand final recap", "overall ranking", "placement points", "wtt results",
]

RESULT_EXCLUDE_TERMS_AR = [
    "الترتيب", "جدول الترتيب", "نتائج اليوم", "نتائج مباراة", "تغلّب", "يتغلّب",
    "هزم", "يهزم", "فاز على", "يفوز على", "اكتسح", "يكتسح", "أقصى", "إقصاء",
    "الوصيف", "نقاط الترتيب",
]

# Major-announcement / non-repetitive signals that must always keep an item
# even if a result phrase is also present (championship titles, signings,
# transfers, sponsorships, announcements, qualifications).
RESULT_KEEP_OVERRIDE_TERMS = [
    "sign", "signs", "signing", "signed", "acquire", "acquires", "acquisition",
    "transfer", "joins", "roster", "partnership", "sponsor", "sponsorship",
    "invests", "investment", "champion", "champions", "crowned",
    "lifts the trophy", "wins the title", "world champion", "qualifies",
    "qualified", "announces", "announcement", "preview",
    "يضم", "تضم", "صفقة", "انتقال", "رعاية", "شراكة", "بطل", "تتويج", "يتوّج",
    "يعلن", "إعلان", "تأهّل",
]


def is_result(text):
    """True for a clearly result/score/standings item (SKIP_RESULT), unless a
    major-announcement keep-override signal is present. Pure substring match
    on the lowercased text; Arabic has no case so lowering doesn't affect it.
    """
    t = text.lower()
    if any(term in t for term in RESULT_KEEP_OVERRIDE_TERMS):
        return False
    if any(term in t for term in RESULT_EXCLUDE_TERMS_EN):
        return True
    if any(term in t for term in RESULT_EXCLUDE_TERMS_AR):
        return True
    return False


QUERIES = [
    "esports roster OR transfer OR signing",
    "esports tournament OR championship results",
    "esports sponsorship OR partnership OR investment OR acquisition",
    "Valorant esports",
    "Counter-Strike CS2 esports",
    "League of Legends esports",
    "Dota 2 esports",
    "Mobile Legends OR PUBG Mobile OR Free Fire esports",
    "Call of Duty OR Rainbow Six OR Overwatch esports",
    "Rocket League OR Apex Legends OR Fortnite esports",
    "Saudi Arabia esports OR Gamers8 OR MENA esports",
    "Jordan esports",
    "Jordanian esports player OR team",
    "Saudi Arabia esports OR Gamers8 OR Esports World Cup",
    "UAE esports OR Dubai esports",
    "Qatar esports",
    "Kuwait esports",
    "Iraq esports",
    "Egypt esports",
    "Lebanon esports",
    "Palestine esports",
    "Syria esports",
    "Yemen esports",
    "Bahrain OR Oman esports",
    "Morocco OR Algeria OR Tunisia esports",
    "MENA esports OR Arab esports OR Middle East esports",
    "site:strafe.com",
    "site:strafe.com/news",
    "VCT OR Valorant Champions OR Valorant Masters",
    "League of Legends Worlds OR MSI OR LCK OR LPL OR LEC OR LTA",
    "CS2 Major OR IEM OR ESL Pro League OR BLAST Premier",
    "Dota 2 The International OR ESL One OR DreamLeague",
    "Rocket League RLCS",
    "Overwatch Champions Series OR OWCS",
    "Call of Duty League OR CDL",
    "Apex Legends ALGS",
    "Rainbow Six Siege Major OR Six Invitational",
    "Mobile Legends MPL OR M6 World Championship",
    "PUBG Mobile PMGC OR PMSL",
    "Free Fire World Series OR FFWC",
    "Honor of Kings KPL OR King of Glory championship",
    "Fortnite FNCS",
    "EA FC Pro esports OR FC Pro Open",
    "EVO OR Street Fighter Capcom Cup OR Tekken World Tour",
    "esports player transfer OR signing OR retires",
    "esports team new roster OR lineup OR benches OR signs",
    "esports team qualifies for OR advances to OR eliminated from tournament",
    # PUBG Mobile + Arab/MENA focus
    "PUBG Mobile esports",
    "PUBG Mobile PMGC",
    "PUBG Mobile PMSL EMEA",
    "PUBG Mobile PMPL MEA",
    "PUBG Mobile PMPL Arabia",
    "PUBG Mobile PMWC",
    "PUBG Mobile roster OR signing OR transfer",
    "PUBG Mobile Arab team",
    "PUBG Mobile MENA",
    "PUBG Mobile Saudi OR Jordan OR UAE OR Egypt OR Kuwait OR Iraq",
    "Twisted Minds PUBG Mobile",
    "Nigma Galaxy PUBG Mobile",
    "Geekay Esports PUBG Mobile",
    "S2G Esports PUBG Mobile",
    "Team Falcons PUBG Mobile",
    "Alpha7 Esports PUBG Mobile",
    "Yalla Esports PUBG Mobile",
    "PUBG Mobile Arab player",
    # General volume-boost queries
    "esports tournament results",
    "esports roster move OR signing",
    "esports Arab team",
    "esports MENA tournament",
    # Social-announcement-adjacent (via news sites, no direct scraping)
    "PUBG Mobile roster announcement",
    "esports team announcement MENA",
]

ARABIC_QUERIES = [
    "الأردن رياضات إلكترونية",
    "لاعب أردني رياضات إلكترونية",
    "السعودية رياضات إلكترونية",
    "الإمارات رياضات إلكترونية",
    "مصر رياضات إلكترونية",
    "قطر الكويت العراق رياضات إلكترونية",
    "المغرب الجزائر تونس رياضات إلكترونية",
    "رياضات إلكترونية عربي بطولة",
    "كأس العالم للرياضات الإلكترونية",
    "قيمرز8",
    "ببجي موبايل بطولة",
    "ببجي موبايل فريق",
    "ببجي موبايل لاعب",
    "ببجي موبايل PMPL",
    "ببجي موبايل PMSL",
    "بطولة ببجي موبايل العربية",
    "تويستد مايندز ببجي",
    "فالكونز ببجي موبايل",
    "نيجما جالاكسي ببجي",
]

DIRECT_FEEDS = [
    "https://dotesports.com/feed",
    "https://www.dexerto.com/feed/",
    "https://esportsinsider.com/feed/",
    "https://www.oneesports.gg/feed/",
    "https://esports-news.co.uk/feed/",
    "https://www.invenglobal.com/rss/news.xml",
]


def build_google_news_url(query, locale="en"):
    window_hours = MAX_AGE_HOURS_AR if locale == "ar" else MAX_AGE_HOURS
    q = f"{query} when:{window_hours}h"
    enc = urllib.parse.quote(q, safe="")
    if locale == "ar":
        return f"https://news.google.com/rss/search?q={enc}&hl=ar&gl=JO&ceid=JO:ar"
    return f"https://news.google.com/rss/search?q={enc}&hl=en-US&gl=US&ceid=US:en"


def all_feed_urls():
    urls = [build_google_news_url(q) for q in QUERIES]
    urls += [build_google_news_url(q, locale="ar") for q in ARABIC_QUERIES]
    urls += list(DIRECT_FEEDS)
    return urls


# ---------------------------------------------------------------------------
# Fetching
# ---------------------------------------------------------------------------

def fetch_raw(url):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT) as resp:
        return resp.read()


def entry_published_dt(entry):
    struct = getattr(entry, "published_parsed", None) or getattr(entry, "updated_parsed", None)
    if not struct:
        return None
    try:
        ts = calendar.timegm(struct)
    except (TypeError, ValueError):
        return None
    return datetime.fromtimestamp(ts, tz=timezone.utc)


def entry_source(entry, feed_title):
    src = getattr(entry, "source", None)
    if isinstance(src, dict):
        title = src.get("title")
        if title:
            return title.strip()
    if feed_title:
        return feed_title.strip()
    return None


def strip_html(raw):
    if not raw:
        return ""
    text = re.sub(r"<[^>]+>", " ", raw)
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def normalize_title(title):
    t = title.lower()
    t = re.sub(r"[^a-z0-9؀-ۿ\s]", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


# Cross-source story dedup: a lightweight normalized "fingerprint" of a
# headline's significant words, used to catch the same story worded
# differently by different outlets.
STORY_SIGNATURE_STOPWORDS = {
    "the", "a", "an", "to", "of", "in", "on", "for", "and", "or", "with",
    "at", "by", "as", "is", "are", "new", "this", "that", "it", "its", "be",
    "was", "were", "will", "has", "have", "had", "after", "before", "vs",
    "their", "his", "her", "our", "your", "my", "not", "no", "but", "so",
    "if", "than", "then", "into", "out", "up", "down", "from", "over",
    "في", "من", "على", "إلى", "عن", "مع", "و", "أو", "ال", "بعد", "قبل",
    "هذا", "هذه", "ذلك", "تلك", "هو", "هي", "كان", "كانت", "قد", "لم", "لن",
    "ما", "حتى", "منذ", "ضد", "مثل",
}

STORY_SIGNATURE_JACCARD_THRESHOLD = 0.8

_SIGNATURE_URL_PATTERN = re.compile(r"https?://\S+")
_SIGNATURE_PUNCT_PATTERN = re.compile(r"[^\w\s]", re.UNICODE)


def story_signature(title):
    """Pure, testable fingerprint of a headline's significant tokens.

    Lowercases, strips a trailing ' - <source>'/' | <source>' suffix and any
    URLs, removes punctuation, tokenizes on whitespace, and drops stopwords
    and tokens shorter than 3 chars. Returns a sorted tuple (hashable, so it
    doubles as a frozenset-equivalent for equality/membership checks).
    """
    if not title:
        return tuple()
    stripped = strip_title_suffix(title)
    t = stripped.lower()
    t = _SIGNATURE_URL_PATTERN.sub(" ", t)
    t = _SIGNATURE_PUNCT_PATTERN.sub(" ", t)
    tokens = [
        tok for tok in t.split()
        if tok not in STORY_SIGNATURE_STOPWORDS and len(tok) >= 3
    ]
    return tuple(sorted(set(tokens)))


def signature_jaccard(sig_a, sig_b):
    """Pure Jaccard overlap of two token signatures (sets, tuples or lists)."""
    a, b = set(sig_a), set(sig_b)
    union = a | b
    if not union:
        return 0.0
    return len(a & b) / len(union)


def is_duplicate_story(signature, other_signatures):
    """True if `signature` equals, or has >=0.8 Jaccard overlap with, any
    signature in `other_signatures`."""
    sig_set = set(signature)
    for other in other_signatures:
        other_set = set(other)
        if sig_set == other_set:
            return True
        if signature_jaccard(sig_set, other_set) >= STORY_SIGNATURE_JACCARD_THRESHOLD:
            return True
    return False


def canonical_url(url):
    parts = urllib.parse.urlsplit(url)
    path = parts.path.rstrip("/")
    return f"{parts.netloc}{path}".lower()


def _url_domain(url):
    if not url:
        return None
    try:
        return urllib.parse.urlsplit(url).netloc.lower() or None
    except Exception:  # noqa: BLE001
        return None


def collect_candidates(url, now_utc):
    """Fetch one feed, return list of candidate dicts. Logs FEED OK/FAIL."""
    try:
        raw = fetch_raw(url)
        parsed = feedparser.parse(raw)
    except Exception as exc:  # noqa: BLE001 - log and continue with other feeds
        print(f"FEED FAIL {url} {exc}")
        return []

    feed_title = None
    try:
        feed_title = parsed.feed.get("title")
    except Exception:  # noqa: BLE001
        feed_title = None

    max_age_hours = MAX_AGE_HOURS_AR if "hl=ar" in url else MAX_AGE_HOURS

    kept = []
    for entry in parsed.entries:
        title = getattr(entry, "title", None)
        link = getattr(entry, "link", None)
        if not title or not link:
            continue
        published_dt = entry_published_dt(entry)
        if published_dt is None:
            continue
        age_hours = (now_utc - published_dt).total_seconds() / 3600.0
        if not (MIN_AGE_HOURS <= age_hours <= max_age_hours):
            continue

        title = title.strip()
        summary_raw = getattr(entry, "summary", None) or getattr(entry, "description", None)
        summary_text = strip_html(summary_raw)
        source = entry_source(entry, feed_title)
        text = f"{title} {summary_text}"
        if is_live_or_recap(text):
            print(f"SKIP_LIVE_RECAP {title}")
            continue
        if is_match_result(text):
            print(f"SKIP_MATCH {title}")
            continue
        if is_result(text):
            print(f"SKIP_RESULT {title}")
            continue
        if any(term in text.lower() for term in EXCLUDE_TERMS):
            print(f"SKIP_IRRELEVANT {title}")
            continue
        regional = is_regional(text)
        if not is_relevant(text):
            print(f"SKIP_IRRELEVANT {title}")
            continue
        if is_game_update(text):
            print(f"SKIP_GAME_UPDATE {title}")
            continue
        if is_stats_or_profile(title):
            print(f"SKIP_STATS {title}")
            continue
        if is_game_release(title, summary_text):
            print(f"SKIP_RELEASE {title}")
            continue
        kept.append(
            {
                "title": title,
                "normalized_title": normalize_title(title),
                "link": link.strip(),
                "canonical_url": canonical_url(link.strip()),
                "published_dt": published_dt,
                "source": source,
                "summary_raw": summary_raw,
                "is_regional": regional,
                "entry": entry,
            }
        )

    print(f"FEED OK {url} kept {len(kept)}")
    return kept


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------

RECENT_SIGNATURES_MAX = 800


def load_state():
    if not os.path.exists(STATE_PATH):
        return {"sent_items": [], "recent_signatures": []}
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (json.JSONDecodeError, OSError):
        return {"sent_items": [], "recent_signatures": []}
    if "sent_items" not in data or not isinstance(data["sent_items"], list):
        data["sent_items"] = []
    if "recent_signatures" not in data or not isinstance(data["recent_signatures"], list):
        data["recent_signatures"] = []
    return data


def save_state(state):
    with open(STATE_PATH, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False, indent=2)


def prune_sent_items(sent_items, now_utc):
    cutoff = now_utc - timedelta(days=SENT_ITEMS_MAX_AGE_DAYS)
    pruned = []
    for item in sent_items:
        sent_at = item.get("sent_at")
        try:
            dt = datetime.fromisoformat(str(sent_at).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            pruned.append(item)
            continue
        if dt >= cutoff:
            pruned.append(item)
    return pruned


# ---------------------------------------------------------------------------
# Image extraction
# ---------------------------------------------------------------------------

_META_TAG_PATTERN = re.compile(r"<meta\b[^>]*>", re.IGNORECASE)
_META_PROP_PATTERN = re.compile(
    r"""(?:property|name)\s*=\s*["']([^"']+)["']""", re.IGNORECASE
)
_META_CONTENT_PATTERN = re.compile(
    r"""content\s*=\s*["']([^"']*)["']""", re.IGNORECASE
)
_OG_IMAGE_PROPS = ("og:image", "og:image:url", "twitter:image")

_TRACKING_PIXEL_MARKERS = ("1x1", "pixel", "doubleclick", "googlesyndication")

_IMG_SRC_PATTERN = re.compile(r"""<img\b[^>]*?\bsrc\s*=\s*["']([^"']+)["']""", re.IGNORECASE)

_META_REFRESH_PATTERN = re.compile(
    r"""<meta\b[^>]*http-equiv\s*=\s*["']refresh["'][^>]*content\s*=\s*["'][^"']*url\s*=\s*([^"'>]+)["']""",
    re.IGNORECASE,
)
_ANCHOR_HREF_PATTERN = re.compile(r"""<a\b[^>]*?\bhref\s*=\s*["'](https?://[^"']+)["']""", re.IGNORECASE)
_SKIP_REDIRECT_DOMAINS = ("google.com", "news.google.com", "gstatic.com")

# Google's own News-app placeholder image: news.google.com redirect/interstitial
# pages serve this as their og:image regardless of the underlying article, so it
# must never be mistaken for the article's real photo.
_GENERIC_PLACEHOLDER_HOSTS = ("googleusercontent.com", "gstatic.com", "ggpht.com")


def _valid_image_url(url):
    if not url:
        return None
    url = url.strip()
    if not (url.startswith("http://") or url.startswith("https://")):
        return None
    if len(url) >= 2000:
        return None
    return url


def _is_tracking_pixel(url):
    u = url.lower()
    if any(marker in u for marker in _TRACKING_PIXEL_MARKERS):
        return True
    if u.endswith("spacer.gif"):
        return True
    return False


def _is_generic_placeholder(url):
    try:
        host = urllib.parse.urlsplit(url).netloc.lower()
    except Exception:  # noqa: BLE001
        return False
    return any(host == h or host.endswith("." + h) for h in _GENERIC_PLACEHOLDER_HOSTS)


def _og_image_from_html(html_text):
    if not html_text:
        return None
    for target_prop in _OG_IMAGE_PROPS:
        for tag in _META_TAG_PATTERN.findall(html_text):
            prop_match = _META_PROP_PATTERN.search(tag)
            if not prop_match or prop_match.group(1).strip().lower() != target_prop:
                continue
            content_match = _META_CONTENT_PATTERN.search(tag)
            if not content_match:
                continue
            url = _valid_image_url(html.unescape(content_match.group(1)))
            if url and not _is_generic_placeholder(url):
                return url
    return None


def _first_dict_url(items):
    if not isinstance(items, list):
        return None
    for item in items:
        if isinstance(item, dict) and item.get("url"):
            url = _valid_image_url(item["url"])
            if url and not _is_tracking_pixel(url) and not _is_generic_placeholder(url):
                return url
    return None


def _first_image_link(items):
    if not isinstance(items, list):
        return None
    for item in items:
        if not isinstance(item, dict):
            continue
        item_type = item.get("type") or ""
        if not item_type.startswith("image/"):
            continue
        url = item.get("href") or item.get("url")
        url = _valid_image_url(url)
        if url and not _is_tracking_pixel(url) and not _is_generic_placeholder(url):
            return url
    return None


def _first_img_in_html(html_text):
    if not html_text:
        return None
    for match in _IMG_SRC_PATTERN.findall(html_text):
        url = _valid_image_url(html.unescape(match))
        if url and not _is_tracking_pixel(url) and not _is_generic_placeholder(url):
            return url
    return None


def _entry_content_html(entry):
    content = entry.get("content") if hasattr(entry, "get") else None
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and item.get("value"):
                return item["value"]
    return None


def _image_from_entry(entry):
    if entry is None:
        return None
    url = _first_dict_url(entry.get("media_content"))
    if url:
        return url
    url = _first_dict_url(entry.get("media_thumbnail"))
    if url:
        return url
    url = _first_image_link(entry.get("links"))
    if url:
        return url
    url = _first_image_link(entry.get("enclosures"))
    if url:
        return url
    url = _first_img_in_html(entry.get("summary", ""))
    if url:
        return url
    url = _first_img_in_html(_entry_content_html(entry))
    if url:
        return url
    return None


_network_fetch_count = 0


def _reserve_network_fetch():
    """Gate every outbound article/redirect fetch behind one shared per-run cap."""
    global _network_fetch_count
    if _network_fetch_count >= NETWORK_FETCH_MAX_PER_RUN:
        return False
    _network_fetch_count += 1
    return True


def _fetch_html_for_image(url):
    if not _reserve_network_fetch():
        return None
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=IMAGE_FETCH_TIMEOUT) as resp:
        raw = resp.read()
    try:
        return raw.decode("utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        return raw.decode("latin-1", errors="replace")


def _find_redirect_target(html_text, base_url):
    match = _META_REFRESH_PATTERN.search(html_text)
    if match:
        target = _valid_image_url(html.unescape(match.group(1).strip().strip("'\"")))
        if target:
            return target
    for href in _ANCHOR_HREF_PATTERN.findall(html_text):
        try:
            domain = urllib.parse.urlsplit(href).netloc.lower()
        except Exception:  # noqa: BLE001
            continue
        if any(skip in domain for skip in _SKIP_REDIRECT_DOMAINS):
            continue
        return href
    return None


def extract_image(entry, link):
    img = _image_from_entry(entry)
    if img:
        return img
    try:
        html_text = _fetch_html_for_image(link)
        if not html_text:
            return None
        img = _og_image_from_html(html_text)
        if img:
            return img
        target = _find_redirect_target(html_text, link)
        if target:
            html_text2 = _fetch_html_for_image(target)
            if html_text2:
                img = _og_image_from_html(html_text2)
                if img:
                    return img
    except Exception:  # noqa: BLE001
        return None
    return None


# ---------------------------------------------------------------------------
# Real publisher URL resolution + article summary/title extraction
#
# Most items come from Google News RSS search feeds. Their <link> is an
# encoded news.google.com redirect (not the publisher), their <description>
# is just the title (no summary), and the interstitial page's og:image is a
# fixed Google placeholder. To get a real image AND a real summary we must
# resolve the real publisher URL, then fetch that page once.
# ---------------------------------------------------------------------------

_GOOGLE_NEWS_ARTICLE_HOSTS = ("google.com", "news.google.com")
_GOOGLE_REDIRECT_SKIP_HOSTS = (
    "google.com",
    "news.google.com",
    "gstatic.com",
    "googleusercontent.com",
    "accounts.google.com",
    "policies.google.com",
    "support.google.com",
    "youtube.com",
    "googleapis.com",
    "googletagmanager.com",
    "googlesyndication.com",
    "googleadservices.com",
    "google-analytics.com",
    "doubleclick.net",
    "gvt1.com",
    "gvt2.com",
    "gvt3.com",
    "ytimg.com",
    "ggpht.com",
    "schema.org",
    "w3.org",
)
# Belt-and-braces: any host that merely *contains* one of these substrings is
# Google/ad-tech infrastructure embedded in the interstitial page's markup
# (tracking pixels, script tags, etc.), never the real publisher article.
_GOOGLE_INFRA_SUBSTRINGS = ("google", "gstatic", "doubleclick", "ggpht", "gvt1", "gvt2", "gvt3")
_TITLE_TAG_PATTERN = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_TITLE_SUFFIX_PATTERN = re.compile(r"\s+[-|]\s+([^-|]{1,40})$")


def _host_matches(host, candidates):
    host = (host or "").lower()
    if any(host == h or host.endswith("." + h) for h in candidates):
        return True
    return any(s in host for s in _GOOGLE_INFRA_SUBSTRINGS)


# Hosts a decoded URL must never resolve to: Google/ad-tech infrastructure,
# CDN/asset hosts, and the Angular framework docs the old page-scrape
# heuristic used to mistake for the real article.
_DECODED_URL_REJECT_HOSTS = (
    "google.com",
    "news.google.com",
    "gstatic.com",
    "googleusercontent.com",
    "angular.dev",
    "angular.io",
    "schema.org",
    "w3.org",
    "google-analytics.com",
    "googletagmanager.com",
    "doubleclick.net",
    "jsdelivr.net",
    "cloudflare.com",
    "fonts.googleapis.com",
)

_GN_SIGNATURE_PATTERN = re.compile(r'data-n-a-sg="([^"]+)"')
_GN_TIMESTAMP_PATTERN = re.compile(r'data-n-a-ts="([^"]+)"')
_URL_IN_TEXT_PATTERN = re.compile(r"""https?://[^\s"'<>\\\x00-\x1f]+""")


def _is_valid_publisher_url(url):
    """True only for a real-looking, non-Google/ad-tech article URL."""
    url = _valid_image_url(url)
    if not url:
        return False
    try:
        split = urllib.parse.urlsplit(url)
    except Exception:  # noqa: BLE001
        return False
    host = (split.netloc or "").lower()
    if not host:
        return False
    if any(host == h or host.endswith("." + h) for h in _DECODED_URL_REJECT_HOSTS):
        return False
    if "google" in host or "gstatic" in host:
        return False
    if len(split.path.strip("/")) < 1:
        return False
    return True


def _extract_google_news_token(link):
    """The opaque id after /articles/, /rss/articles/ or /read/ in the path."""
    try:
        path = urllib.parse.urlsplit(link).path
    except Exception:  # noqa: BLE001
        return None
    for marker in ("/rss/articles/", "/articles/", "/read/"):
        idx = path.find(marker)
        if idx == -1:
            continue
        token = path[idx + len(marker):].split("?")[0].strip("/")
        if token:
            return token
    return None


def _decode_token_base64(token):
    """Try decoding the token directly; some tokens embed the plain URL."""
    try:
        padded = token + "=" * (-len(token) % 4)
        decoded = base64.urlsafe_b64decode(padded)
    except (binascii.Error, ValueError):
        return None
    text = decoded.decode("utf-8", errors="ignore")
    match = _URL_IN_TEXT_PATTERN.search(text)
    if not match:
        return None
    return match.group(0).rstrip(").,;\"'")


def _batchexecute_payload(token, ts, sig):
    """Build the f.req body for Google News' internal garturlreq RPC."""
    inner = [
        "garturlreq",
        [
            ["X", "X", ["X", "X"], None, None, 1, 1, "US:en", None, 1,
             None, None, None, None, None, 0, 1],
            "X", "X", 1, [1, 1, 1], 1, 1, None, 0, 0, None, 0,
        ],
        token,
        ts,
        sig,
    ]
    f_req = [[["Fbv4je", json.dumps(inner, separators=(",", ":")), None, "generic"]]]
    return json.dumps(f_req, separators=(",", ":"))


def _parse_batchexecute_response(raw_text):
    """Pull the decoded publisher URL out of a batchexecute response body."""
    text = raw_text
    if text.startswith(")]}'"):
        text = text[4:]
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("["):
            continue
        try:
            outer = json.loads(line)
        except (json.JSONDecodeError, ValueError):
            continue
        if not isinstance(outer, list):
            continue
        for entry in outer:
            if not isinstance(entry, list) or len(entry) < 3:
                continue
            if entry[0] != "wrb.fr" or entry[1] != "Fbv4je":
                continue
            payload = entry[2]
            if not isinstance(payload, str):
                continue
            try:
                inner = json.loads(payload)
            except (json.JSONDecodeError, ValueError):
                continue
            if not isinstance(inner, list):
                continue
            for item in inner:
                if isinstance(item, str) and item.startswith("http"):
                    return item
    return None


def _fetch_signature_and_timestamp(token):
    if not _reserve_network_fetch():
        return None, None
    url = f"https://news.google.com/rss/articles/{token}"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=IMAGE_FETCH_TIMEOUT) as resp:
        raw = resp.read()
    try:
        html_text = raw.decode("utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        html_text = raw.decode("latin-1", errors="replace")
    sig_match = _GN_SIGNATURE_PATTERN.search(html_text)
    ts_match = _GN_TIMESTAMP_PATTERN.search(html_text)
    sig = html.unescape(sig_match.group(1)) if sig_match else None
    ts = ts_match.group(1) if ts_match else None
    return sig, ts


def _decode_via_batchexecute(token):
    if not _reserve_network_fetch():
        return None
    sig, ts = _fetch_signature_and_timestamp(token)
    if not sig or not ts:
        return None
    f_req = _batchexecute_payload(token, ts, sig)
    body = urllib.parse.urlencode({"f.req": f_req}).encode("utf-8")
    req = urllib.request.Request(
        "https://news.google.com/_/DotsSplashUi/data/batchexecute?rpcids=Fbv4je",
        data=body,
        headers={
            "User-Agent": USER_AGENT,
            "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=IMAGE_FETCH_TIMEOUT) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    return _parse_batchexecute_response(raw)


def decode_google_news_url(link):
    """Derive the real publisher URL from a Google News link's own encoded
    token -- never by scraping the interstitial page's rendered HTML/DOM
    (that page is a client-rendered Angular app; its links are framework
    and infra links like angular.dev, not the article).

    Returns a validated real-publisher URL, or None if it can't be
    determined safely. Every network call is wrapped and gated behind the
    shared per-run fetch cap; any failure falls through to None.
    """
    token = _extract_google_news_token(link)
    if not token:
        return None

    try:
        candidate = _decode_token_base64(token)
        if candidate and _is_valid_publisher_url(candidate):
            return candidate
    except Exception:  # noqa: BLE001
        pass

    try:
        candidate = _decode_via_batchexecute(token)
        if candidate and _is_valid_publisher_url(candidate):
            return candidate
    except Exception:  # noqa: BLE001
        pass

    return None


def resolve_article_url(link):
    """Return the real publisher URL for `link`, or None if it can't be found.

    Google News links are decoded from their own encoded token via
    decode_google_news_url() -- never by scraping the interstitial page's
    rendered HTML, since that page is a client-rendered app whose DOM is
    full of framework/infra links (e.g. angular.dev), not the article.
    """
    try:
        split = urllib.parse.urlsplit(link)
    except Exception:  # noqa: BLE001
        return None
    if _host_matches(split.netloc, _GOOGLE_NEWS_ARTICLE_HOSTS):
        try:
            return decode_google_news_url(link)
        except Exception:  # noqa: BLE001
            return None
    return link


def _first_meta_content(html_text, prop_names):
    """First non-empty content= value for any of prop_names, checked in priority order."""
    if not html_text:
        return None
    tags = _META_TAG_PATTERN.findall(html_text)
    for target_prop in prop_names:
        for tag in tags:
            prop_match = _META_PROP_PATTERN.search(tag)
            if not prop_match or prop_match.group(1).strip().lower() != target_prop.lower():
                continue
            content_match = _META_CONTENT_PATTERN.search(tag)
            if not content_match:
                continue
            content = html.unescape(content_match.group(1)).strip()
            if content:
                return content
    return None


def _title_tag_from_html(html_text):
    if not html_text:
        return None
    match = _TITLE_TAG_PATTERN.search(html_text)
    if not match:
        return None
    return html.unescape(match.group(1)).strip()


def strip_title_suffix(title):
    """Strip a trailing ' - Source' or ' | Source' suffix from a feed title."""
    if not title:
        return title
    stripped = _TITLE_SUFFIX_PATTERN.sub("", title).strip()
    return stripped if stripped else title


def _truncate_at_word(text, limit):
    if not text or len(text) <= limit:
        return text
    truncated = text[:limit]
    last_space = truncated.rfind(" ")
    if last_space > 0:
        truncated = truncated[:last_space]
    return truncated.rstrip()


_ITEMPROP_DATE_PUBLISHED_TAG_PATTERN = re.compile(
    r"""<[^>]*\bitemprop\s*=\s*["']datePublished["'][^>]*>""", re.IGNORECASE
)
_JSON_LD_DATE_PUBLISHED_PATTERN = re.compile(r'"datePublished"\s*:\s*"([^"]+)"')
_TIME_DATETIME_PATTERN = re.compile(
    r"""<time\b[^>]*\bdatetime\s*=\s*["']([^"']+)["']""", re.IGNORECASE
)


def _parse_iso8601_utc(value):
    """Parse an ISO-8601 string (optionally with a trailing Z) into a UTC datetime."""
    if not value:
        return None
    try:
        text = value.strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _published_time_from_html(html_text):
    """Best-effort real publish datetime straight from fetched article HTML.

    Google News sometimes attaches a fake-recent pubDate to old re-indexed
    articles, so the feed's own timestamp can't be trusted; this reads the
    publisher page's own markup instead. Returns a UTC datetime or None,
    never raises.
    """
    try:
        if not html_text:
            return None

        content = _first_meta_content(
            html_text, ["article:published_time", "og:article:published_time"]
        )
        if content:
            dt = _parse_iso8601_utc(content)
            if dt:
                return dt

        for tag in _ITEMPROP_DATE_PUBLISHED_TAG_PATTERN.findall(html_text):
            content_match = _META_CONTENT_PATTERN.search(tag)
            if content_match:
                dt = _parse_iso8601_utc(html.unescape(content_match.group(1)))
                if dt:
                    return dt

        match = _JSON_LD_DATE_PUBLISHED_PATTERN.search(html_text)
        if match:
            dt = _parse_iso8601_utc(html.unescape(match.group(1)))
            if dt:
                return dt

        match = _TIME_DATETIME_PATTERN.search(html_text)
        if match:
            dt = _parse_iso8601_utc(html.unescape(match.group(1)))
            if dt:
                return dt
    except Exception:  # noqa: BLE001
        return None
    return None


def _is_stale(published_dt, now, max_age_hours, grace_hours=2):
    """True only when a confidently-parsed real publish date is clearly old."""
    if published_dt is None:
        return False
    try:
        age_hours = (now - published_dt).total_seconds() / 3600.0
    except (TypeError, OverflowError):
        return False
    return age_hours > (max_age_hours + grace_hours)


def fetch_article_meta(url):
    """Fetch a publisher page once and pull og:image/og:title/og:description/published_dt."""
    try:
        if not _reserve_network_fetch():
            return {}
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=IMAGE_FETCH_TIMEOUT) as resp:
            raw = resp.read()
        try:
            html_text = raw.decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            html_text = raw.decode("latin-1", errors="replace")

        image = _og_image_from_html(html_text)

        title = _first_meta_content(html_text, ["og:title"]) or _title_tag_from_html(html_text)
        title = strip_html(title) if title else None

        description = _first_meta_content(
            html_text, ["og:description", "twitter:description", "description"]
        )
        description = strip_html(description) if description else None
        if description:
            description = _truncate_at_word(description, 300)

        published_dt = _published_time_from_html(html_text)

        return {"image": image, "title": title, "description": description, "published_dt": published_dt}
    except Exception:  # noqa: BLE001
        return {}


_LOW_QUALITY_MIN_SUMMARY_CHARS = 25


def is_low_quality_card(headline, summary, source_url, link):
    """True for an empty 'no-content' card: no real summary, and the
    resolved source_url (or, failing that, the raw link) never got past the
    Google News redirect to a real publisher page. Pure, no network calls.
    """
    non_space_summary_len = len(re.sub(r"\s+", "", summary or ""))
    if non_space_summary_len >= _LOW_QUALITY_MIN_SUMMARY_CHARS:
        return False
    check_url = source_url or link or ""
    host = _url_domain(check_url) or ""
    if "news.google.com" in host:
        return True
    if "/rss/articles/" in check_url or "/articles/CB" in check_url:
        return True
    return False


def _entry_get(entry, key):
    if entry is None:
        return None
    if hasattr(entry, "get"):
        return entry.get(key)
    return getattr(entry, key, None)


def enrich_item(entry, link):
    """Resolve the real publisher URL and pull a real image + headline + summary.

    Headline always falls back to the cleaned RSS title, never to a fetched
    <title> from an unresolved page. og:title/og:description/og:image are
    only used when they came from a properly resolved real publisher URL
    (a decoded Google News link, or an already-direct feed link) -- if a
    Google News item can't be decoded, it posts with a clean title, no
    image, and only a summary the feed itself actually provided.

    At most 2 network GETs (resolve_article_url + fetch_article_meta), and only
    ever called for items that already passed dedup and are about to be posted.
    """
    try:
        feed_image = _image_from_entry(entry)
    except Exception:  # noqa: BLE001
        feed_image = None
    if feed_image and _is_generic_placeholder(feed_image):
        feed_image = None

    entry_title = _entry_get(entry, "title")
    cleaned_title = strip_title_suffix(entry_title) if entry_title else entry_title

    summary_raw = _entry_get(entry, "summary") or _entry_get(entry, "description")
    feed_summary = strip_html(summary_raw) if summary_raw else ""
    feed_summary = feed_summary if len(feed_summary) > 60 else ""

    try:
        resolved = resolve_article_url(link)
    except Exception:  # noqa: BLE001
        resolved = None

    if not resolved:
        # Google News item we could not resolve to a real publisher URL:
        # never guess -- clean title, no image, only a substantive feed summary.
        return {
            "image": None,
            "headline": cleaned_title,
            "summary": _truncate_at_word(feed_summary, 300) if feed_summary else "",
            "source_url": link,
            "published_dt": None,
        }

    try:
        meta = fetch_article_meta(resolved) or {}
    except Exception:  # noqa: BLE001
        meta = {}

    image = feed_image or meta.get("image")
    if image and _is_generic_placeholder(image):
        image = None

    headline = meta.get("title") or cleaned_title
    summary = _truncate_at_word(feed_summary, 300) if feed_summary else (meta.get("description") or "")

    return {
        "image": image,
        "headline": headline,
        "summary": summary,
        "source_url": resolved,
        "published_dt": meta.get("published_dt"),
    }


# ---------------------------------------------------------------------------
# Arabic translation
#
# The bot's audience reads Arabic, not English, so each posted embed's
# headline and summary are translated to Arabic before posting. Two free,
# no-API-key endpoints are tried in order (Google Translate's public "gtx"
# endpoint, then MyMemory); any failure of either -- or of both -- falls
# back to the original English text, since posting in English is always
# safer than blocking a post. Translation calls share the same per-run
# network budget as image/article fetches (_reserve_network_fetch) so a
# run can never make an unbounded number of outbound requests.
# ---------------------------------------------------------------------------

_ARABIC_CHAR_PATTERN = re.compile(r"[؀-ۿ]")
_ALPHABETIC_CHAR_PATTERN = re.compile(r"[^\W\d_]", re.UNICODE)


def _is_probably_arabic(text):
    if not text:
        return False
    alphabetic_chars = _ALPHABETIC_CHAR_PATTERN.findall(text)
    if not alphabetic_chars:
        return False
    arabic_chars = _ARABIC_CHAR_PATTERN.findall(text)
    return (len(arabic_chars) / len(alphabetic_chars)) > 0.35


def _parse_gtx(json_text):
    """Pure parser for a translate.googleapis.com gtx response body."""
    try:
        data = json.loads(json_text)
        segments = data[0]
        return "".join(seg[0] for seg in segments if seg and seg[0])
    except (ValueError, TypeError, IndexError, KeyError):
        return ""


def _parse_mymemory(json_text):
    """Pure parser for an api.mymemory.translated.net response body."""
    try:
        data = json.loads(json_text)
        return data.get("responseData", {}).get("translatedText") or ""
    except (ValueError, TypeError, AttributeError):
        return ""


def _fetch_gtx_translation(text):
    url = (
        "https://translate.googleapis.com/translate_a/single"
        "?client=gtx&sl=auto&tl=ar&dt=t&q=" + urllib.parse.quote(text, safe="")
    )
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=IMAGE_FETCH_TIMEOUT) as resp:
        raw = resp.read()
    return raw.decode("utf-8", errors="replace")


def _fetch_mymemory_translation(text):
    url = (
        "https://api.mymemory.translated.net/get?q="
        + urllib.parse.quote(text, safe="") + "&langpair=en|ar"
    )
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=IMAGE_FETCH_TIMEOUT) as resp:
        raw = resp.read()
    return raw.decode("utf-8", errors="replace")


def translate_to_arabic(text):
    """Translate `text` to Arabic using free endpoints, English on failure.

    Empty/whitespace text and text that is already mostly Arabic are
    returned unchanged without ever touching the network (regional
    Arabic-source items must not be re-translated).
    """
    if not text or not text.strip():
        return text
    if _is_probably_arabic(text):
        return text

    if _reserve_network_fetch():
        try:
            translated = _parse_gtx(_fetch_gtx_translation(text))
            if translated:
                return translated
        except Exception:  # noqa: BLE001
            pass

    if _reserve_network_fetch():
        try:
            translated = _parse_mymemory(_fetch_mymemory_translation(text))
            if translated:
                return translated
        except Exception:  # noqa: BLE001
            pass

    return text


# ---------------------------------------------------------------------------
# Embed building
# ---------------------------------------------------------------------------

CATEGORY_RULES = [
    (["business", "sponsor", "invest", "acquisition", "funding", "revenue", "million", "billion"], "\U0001F4B0", 0xFFD700),
    (["retire", "streamer", "creator", "ban", "suspended"], "\U0001F3AE", 0x9B59B6),
    (["sign", "roster", "bench", "join", "transfer", "coach", "loan", "departs", "leaves", "releases"], "\U0001F465", 0x3498DB),
    (["beat", "win", "won", "champion", "final", "playoff", "qualifier", "grand", "title", "trophy", "advance", "eliminated", "standings"], "\U0001F3C6", 0x2ECC71),
    (["organization", "franchise", "league", "expands", "launch"], "\U0001F3E2", 0xE67E22),
]
DEFAULT_EMOJI = "\U0001F4E2"
DEFAULT_COLOR = 0x95A5A6


def classify_title(title):
    t = title.lower()
    for keywords, emoji, color in CATEGORY_RULES:
        if any(k in t for k in keywords):
            return emoji, color
    return DEFAULT_EMOJI, DEFAULT_COLOR


def build_description(candidate):
    summary = strip_html(candidate.get("summary_raw"))
    parts = []
    if summary and "http" not in summary.lower() and len(summary) > 45:
        if len(summary.split()) >= 5:
            parts.append(summary[:200])
    source = candidate.get("source")
    link = candidate["link"]
    if source:
        parts.append(f"via {source} - {link}")
    else:
        parts.append(link)
    description = "\n".join(parts)
    return description[:600]


def build_embed(candidate, headline=None, summary=None):
    emoji, color = classify_title(candidate["title"])
    title_text = f"{emoji} {headline or candidate['title']}"
    if candidate.get("is_regional"):
        title_text = f"\U0001F30D {title_text}"
    title_text = title_text[:250]
    description = summary if summary else build_description(candidate)
    embed = {
        "title": title_text,
        "description": description[:600],
        "url": candidate["link"],
        "color": color,
        "footer": {"text": FOOTER_TEXT},
        "timestamp": candidate["published_dt"].isoformat(),
    }
    return embed


# ---------------------------------------------------------------------------
# Importance ranking / per-run cap
#
# With dozens of feeds and queries a single run can produce far more fresh
# items than are worth posting. importance_score() ranks candidates so that
# only the most important ones (regional/Arab news, major tournaments,
# transfers/business moves, championship titles) survive the per-run cap;
# select_to_post() applies that cap. Both are pure and operate on the
# ORIGINAL (pre-translation) title/summary so keyword matching is reliable.
# ---------------------------------------------------------------------------

MAJOR_EVENT_TERMS = [
    "worlds", "world championship", "major", "pmgc", "pmsl", "pmwc",
    "vct champions", "the international", "esports world cup", "ewc",
    "gamers8", "blast", " iem ", "masters", "champions tour",
    "league of legends worlds", "valorant champions",
] + [f" ti{i}" for i in range(1, 21)] + ["ti 2026"]

TRANSFER_BUSINESS_TERMS = [
    "sign", "signs", "signing", "signed", "transfer", "joins", "roster",
    "acquire", "acquisition", "partnership", "sponsor", "sponsorship",
    "invest", "investment",
    "يضم", "تضم", "صفقة", "انتقال", "رعاية", "شراكة", "استثمار",
]

CHAMPIONSHIP_TITLE_TERMS = [
    "champion", "champions", "crowned", "title", "trophy",
    "بطل", "تتويج", "لقب",
]


def importance_score(candidate):
    """Pure importance score for ranking which candidates post this run.

    Additive: a regional item about a major tournament AND a transfer can
    stack all four tiers. Always uses the candidate's original (English or
    Arabic) title/summary, never translated text.
    """
    title = candidate.get("title") or ""
    summary = strip_html(candidate.get("summary_raw")) if candidate.get("summary_raw") else ""
    text = f"{title} {summary}".lower()

    score = 10
    if candidate.get("is_regional"):
        score += 100
    if any(term in text for term in MAJOR_EVENT_TERMS):
        score += 40
    if any(term in text for term in TRANSFER_BUSINESS_TERMS):
        score += 30
    if any(term in text for term in CHAMPIONSHIP_TITLE_TERMS):
        score += 25
    return score


def select_to_post(items, max_n):
    """Rank `items` by (importance_score desc, published_dt desc) and split
    into (to_post, shed): the top `max_n` to post, and the lower-priority
    surplus to shed (but still mark as seen by the caller)."""
    ranked = sorted(
        items,
        key=lambda c: (-importance_score(c), -c["published_dt"].timestamp()),
    )
    return ranked[:max_n], ranked[max_n:]


# ---------------------------------------------------------------------------
# Posting
# ---------------------------------------------------------------------------

def post_chunk(webhook, embeds):
    payload = json.dumps({"embeds": embeds}).encode("utf-8")
    req = urllib.request.Request(
        webhook,
        data=payload,
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=POST_TIMEOUT) as resp:
            status = resp.getcode()
            print(f"DISCORD status {status}")
            return 200 <= status < 300
    except urllib.error.HTTPError as exc:
        print(f"DISCORD status {exc.code}")
        print(f"DISCORD FAIL {exc}")
        return False
    except Exception as exc:  # noqa: BLE001
        print(f"DISCORD FAIL {exc}")
        return False


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    webhook = os.environ.get("DISCORD_WEBHOOK", "").strip()
    if not webhook:
        print("ERROR: DISCORD_WEBHOOK is empty", file=sys.stderr)
        return 1

    now_utc = datetime.now(timezone.utc)

    all_candidates = []
    for url in all_feed_urls():
        all_candidates.extend(collect_candidates(url, now_utc))

    # Dedup within run by normalized title, keep first occurrence.
    seen_titles = set()
    fresh = []
    for cand in all_candidates:
        if cand["normalized_title"] in seen_titles:
            continue
        seen_titles.add(cand["normalized_title"])
        fresh.append(cand)

    # Additional cross-source story dedup within this run: the same story
    # worded differently by different outlets. Keep the first occurrence.
    seen_signatures = []
    story_deduped = []
    for cand in fresh:
        sig = story_signature(cand["title"])
        cand["story_signature"] = sig
        if is_duplicate_story(sig, seen_signatures):
            print(f"SKIP_DUP_STORY {cand['title']}")
            continue
        seen_signatures.append(sig)
        story_deduped.append(cand)
    fresh = story_deduped

    state = load_state()
    sent_items = state.get("sent_items", [])
    recent_signatures = [tuple(sig) for sig in state.get("recent_signatures", []) if isinstance(sig, list)]
    sent_titles = {item.get("normalized_title") for item in sent_items if item.get("normalized_title")}
    sent_urls = {canonical_url(item.get("url", "")) for item in sent_items if item.get("url")}

    new_items = []
    for cand in fresh:
        if cand["normalized_title"] in sent_titles or cand["canonical_url"] in sent_urls:
            continue
        if is_duplicate_story(cand["story_signature"], recent_signatures):
            print(f"SKIP_DUP_STORY {cand['title']}")
            continue
        new_items.append(cand)

    print(f"TOTAL_FRESH={len(fresh)} NEW={len(new_items)}")

    to_post, shed = select_to_post(new_items, MAX_POSTS_PER_RUN)
    for cand in shed:
        print(f"SKIP_CAP {cand['title']}")
    print(f"CAPPED={len(shed)}")

    posted_items = []
    for idx, c in enumerate(to_post):
        enriched = enrich_item(c.get("entry"), c["link"])
        published_dt = enriched.get("published_dt")
        if _is_stale(published_dt, datetime.now(timezone.utc), MAX_AGE_HOURS):
            print(f"SKIP_STALE {c['title']} real={published_dt.isoformat()}")
            continue
        headline = enriched.get("headline")
        summary = enriched.get("summary")
        if is_low_quality_card(headline, summary, enriched.get("source_url"), c["link"]):
            print(f"SKIP_NOCONTENT {c['title'] or c['link']}")
            continue
        headline_ar = translate_to_arabic(headline)
        summary_ar = translate_to_arabic(summary)
        embed = build_embed(c, headline=headline_ar, summary=summary_ar)
        image = enriched.get("image")
        if image:
            embed["image"] = {"url": image}
        img_domain = _url_domain(image) or "none"
        src_domain = _url_domain(enriched.get("source_url")) or _url_domain(c["link"]) or "unknown"
        sum_len = len(enriched.get("summary") or "")
        print(f"ITEM img={img_domain} sum={sum_len} src={src_domain} :: {c['title']}")
        title_ar_ok = 1 if _is_probably_arabic(headline_ar) else 0
        sum_ar_ok = 1 if summary_ar and _is_probably_arabic(summary_ar) else 0
        print(f"TR title_ar_ok={title_ar_ok} sum_ar_ok={sum_ar_ok} :: {(headline_ar or '')[:60]}")

        ok = post_chunk(webhook, [embed])
        if not ok:
            break
        posted_items.append(c)
        print(f"SENT {c['title']}")

        if idx + 1 < len(to_post):
            time.sleep(POST_SLEEP_SECONDS)

    now_after = datetime.now(timezone.utc)
    for cand in posted_items:
        sent_items.append(
            {
                "normalized_title": cand["normalized_title"],
                "title": cand["title"],
                "url": cand["link"],
                "sent_at": now_after.isoformat().replace("+00:00", "Z"),
            }
        )
        recent_signatures.append(cand["story_signature"])

    # Surplus items shed by the per-run cap must still be marked as seen so
    # they don't pile up / repeat on later runs, even though they never post.
    for cand in shed:
        sent_items.append(
            {
                "normalized_title": cand["normalized_title"],
                "title": cand["title"],
                "url": cand["link"],
                "sent_at": now_after.isoformat().replace("+00:00", "Z"),
            }
        )
        recent_signatures.append(cand["story_signature"])

    sent_items = prune_sent_items(sent_items, now_after)
    if len(recent_signatures) > RECENT_SIGNATURES_MAX:
        recent_signatures = recent_signatures[-RECENT_SIGNATURES_MAX:]

    state["sent_items"] = sent_items
    state["recent_signatures"] = [sorted(sig) for sig in recent_signatures]
    state["last_news_run"] = now_after.isoformat().replace("+00:00", "Z")

    save_state(state)

    print(f"POSTED={len(posted_items)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
