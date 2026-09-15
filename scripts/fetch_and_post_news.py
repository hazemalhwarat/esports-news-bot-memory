#!/usr/bin/env python3
"""Fetch fresh esports news from RSS feeds and post new items to Discord.

Deterministic pipeline:
  1. Fetch a fixed set of RSS feeds (Google News searches + direct site feeds).
  2. Keep only entries with a title, link and a publish timestamp that fall
     between 1 hour in the future and 12 hours in the past.
  3. Dedup within this run by normalized title.
  4. Drop anything already recorded as sent in state.json (by normalized
     title or canonical URL).
  5. Post the remaining items to Discord, newest first, in chunks of 10
     embeds, only recording an item as sent once its chunk POST succeeds.
"""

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
CHUNK_SIZE = 10
CHUNK_SLEEP_SECONDS = 1.2
SENT_ITEMS_MAX_AGE_DAYS = 10
MIN_AGE_HOURS = -1
MAX_AGE_HOURS = 12
MAX_AGE_HOURS_AR = 6
FOOTER_TEXT = "GG Esports Watch"
IMAGE_FETCH_TIMEOUT = 6
NETWORK_FETCH_MAX_PER_RUN = 50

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


SOURCE_BLOCKLIST = [
    "الشرق الأوسط", "aawsat", "asharq",
    "بالبلدي", "صدى البلد", "sadaelbalad", "el balad", "elbalad",
    "اليوم السابع", "youm7",
    "المصري اليوم", "almasry",
    "الأهرام", "ahram",
    "سبوتنيك", "sputnik",
    "روسيا اليوم", "rt arabic",
    "اندبندنت", "independent arabia",
    "العين الإخبارية",
    "المصدر",
    "مصراوي", "masrawy",
]


def is_blocked_source(source_name, title, summary):
    text = f"{source_name or ''} {title or ''} {summary or ''}".lower()
    return any(term in text for term in SOURCE_BLOCKLIST)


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
    q = f"{query} when:12h"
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
        if is_blocked_source(source, title, summary_text):
            print(f"SKIP_SOURCE {title}")
            continue
        if any(term in text.lower() for term in EXCLUDE_TERMS):
            print(f"SKIP_IRRELEVANT {title}")
            continue
        regional = is_regional(text)
        if not is_relevant(text):
            print(f"SKIP_IRRELEVANT {title}")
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

def load_state():
    if not os.path.exists(STATE_PATH):
        return {"sent_items": []}
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (json.JSONDecodeError, OSError):
        return {"sent_items": []}
    if "sent_items" not in data or not isinstance(data["sent_items"], list):
        data["sent_items"] = []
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
_HTTPS_URL_PATTERN = re.compile(r"""https://[^\s"'<>\\]+""")
_TITLE_TAG_PATTERN = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_TITLE_SUFFIX_PATTERN = re.compile(r"\s+[-|]\s+([^-|]{1,40})$")


def _host_matches(host, candidates):
    host = (host or "").lower()
    if any(host == h or host.endswith("." + h) for h in candidates):
        return True
    return any(s in host for s in _GOOGLE_INFRA_SUBSTRINGS)


def _pick_external_url(html_text):
    """Scan raw HTML for the first https URL that looks like the real article."""
    if not html_text:
        return None
    text = html_text.replace("\\/", "/")
    for match in _HTTPS_URL_PATTERN.finditer(text):
        url = match.group(0).rstrip(").,;\"'")
        try:
            split = urllib.parse.urlsplit(url)
        except Exception:  # noqa: BLE001
            continue
        if not split.netloc or _host_matches(split.netloc, _GOOGLE_REDIRECT_SKIP_HOSTS):
            continue
        if len(split.path) <= 1:
            continue
        return url
    return None


def resolve_article_url(link):
    """Follow a Google News redirect link to the real publisher URL, if any."""
    try:
        split = urllib.parse.urlsplit(link)
        if not _host_matches(split.netloc, _GOOGLE_NEWS_ARTICLE_HOSTS):
            return link
        if "/articles/" not in split.path:
            return link
        if not _reserve_network_fetch():
            return None
        req = urllib.request.Request(link, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=IMAGE_FETCH_TIMEOUT) as resp:
            final_url = resp.geturl()
            raw = resp.read()

        final_host = urllib.parse.urlsplit(final_url).netloc.lower()
        if final_host and not _host_matches(final_host, _GOOGLE_REDIRECT_SKIP_HOSTS):
            return final_url

        try:
            html_text = raw.decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            html_text = raw.decode("latin-1", errors="replace")

        picked = _pick_external_url(html_text)
        if picked:
            return picked

        refresh_match = _META_REFRESH_PATTERN.search(html_text)
        if refresh_match:
            target = _valid_image_url(html.unescape(refresh_match.group(1).strip().strip("'\"")))
            if target:
                target_host = urllib.parse.urlsplit(target).netloc.lower()
                if target_host and not _host_matches(target_host, _GOOGLE_REDIRECT_SKIP_HOSTS):
                    return target
        return None
    except Exception:  # noqa: BLE001
        return None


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


def fetch_article_meta(url):
    """Fetch a publisher page once and pull og:image/og:title/og:description."""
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

        return {"image": image, "title": title, "description": description}
    except Exception:  # noqa: BLE001
        return {}


def _entry_get(entry, key):
    if entry is None:
        return None
    if hasattr(entry, "get"):
        return entry.get(key)
    return getattr(entry, key, None)


def enrich_item(entry, link):
    """Resolve the real publisher URL and pull a real image + headline + summary.

    At most 2 network GETs (resolve_article_url + fetch_article_meta), and only
    ever called for items that already passed dedup and are about to be posted.
    """
    try:
        feed_image = _image_from_entry(entry)
    except Exception:  # noqa: BLE001
        feed_image = None
    if feed_image and _is_generic_placeholder(feed_image):
        feed_image = None

    try:
        resolved = resolve_article_url(link)
    except Exception:  # noqa: BLE001
        resolved = None

    meta = {}
    if resolved:
        try:
            meta = fetch_article_meta(resolved) or {}
        except Exception:  # noqa: BLE001
            meta = {}

    image = feed_image or meta.get("image")
    if image and _is_generic_placeholder(image):
        image = None

    meta_title = meta.get("title")
    if meta_title:
        headline = meta_title
    else:
        entry_title = _entry_get(entry, "title")
        headline = strip_title_suffix(entry_title) if entry_title else None

    summary_raw = _entry_get(entry, "summary") or _entry_get(entry, "description")
    feed_summary = strip_html(summary_raw) if summary_raw else ""
    if feed_summary and len(feed_summary) > 60:
        summary = _truncate_at_word(feed_summary, 300)
    else:
        summary = meta.get("description") or ""

    return {
        "image": image,
        "headline": headline,
        "summary": summary,
        "source_url": resolved or link,
    }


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

    state = load_state()
    sent_items = state.get("sent_items", [])
    sent_titles = {item.get("normalized_title") for item in sent_items if item.get("normalized_title")}
    sent_urls = {canonical_url(item.get("url", "")) for item in sent_items if item.get("url")}

    new_items = [
        cand
        for cand in fresh
        if cand["normalized_title"] not in sent_titles and cand["canonical_url"] not in sent_urls
    ]

    print(f"TOTAL_FRESH={len(fresh)} NEW={len(new_items)}")

    new_items.sort(key=lambda c: c["published_dt"], reverse=True)
    new_items.sort(key=lambda c: not c.get("is_regional"))

    posted_items = []
    stop_posting = False
    for i in range(0, len(new_items), CHUNK_SIZE):
        if stop_posting:
            break
        chunk = new_items[i : i + CHUNK_SIZE]
        embeds = []
        for c in chunk:
            enriched = enrich_item(c.get("entry"), c["link"])
            embed = build_embed(c, headline=enriched.get("headline"), summary=enriched.get("summary"))
            image = enriched.get("image")
            if image:
                embed["image"] = {"url": image}
            img_domain = _url_domain(image) or "none"
            src_domain = _url_domain(enriched.get("source_url")) or _url_domain(c["link"]) or "unknown"
            sum_len = len(enriched.get("summary") or "")
            print(f"ITEM img={img_domain} sum={sum_len} src={src_domain} :: {c['title']}")
            embeds.append(embed)
        ok = post_chunk(webhook, embeds)
        if ok:
            posted_items.extend(chunk)
        else:
            stop_posting = True
        if i + CHUNK_SIZE < len(new_items):
            time.sleep(CHUNK_SLEEP_SECONDS)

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

    sent_items = prune_sent_items(sent_items, now_after)

    state["sent_items"] = sent_items
    state["last_news_run"] = now_after.isoformat().replace("+00:00", "Z")

    save_state(state)

    print(f"POSTED={len(posted_items)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
