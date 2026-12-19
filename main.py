#!/usr/bin/env python3
"""
Global Smart Sleep Daily Briefing -> DingTalk Bot (Cloud / GitHub Actions Edition)

Zero external dependencies (Python 3 standard library only).
Features:
  - 11 global + China multi-region RSS feeds (US/EU, China domestic industry/brands/medical/patents, Japan/Korea, FDA, startups)
  - Built-in SEO/advertorial spam filtering + dual-pool region balancing (strict 3 Global + 2 China domestic daily quota)
  - Persistent cross-day deduplication via data/sent_history.json (URL + title + fuzzy story match)
  - Negative history constraints injected into LLM prompt so every day's 5 items are fresh & distinct
  - Supports DeepSeek / Gemini (with Google Search Grounding) / any OpenAI-compatible API / RSS fallback
"""

from __future__ import annotations

import base64
import datetime as dt
import email.utils
import hashlib
import hmac
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Callable

try:
    from poster import prune_old_posters, render_briefing_poster
except Exception:
    prune_old_posters = None  # type: ignore[assignment]
    render_briefing_poster = None  # type: ignore[assignment]

USER_AGENT = (
    "Mozilla/5.0 (compatible; SmartSleepBriefingBot/2.0; +https://github.com)"
)
MAX_CHUNK_BYTES = 16000
HISTORY_RETENTION_DAYS = 90
HISTORY_DEDUP_DAYS = 60
HISTORY_MIN_DEDUP_DAYS = 30
HISTORY_MAX_ITEMS = 500
PROMPT_HISTORY_DAYS = 21
PROMPT_HISTORY_MAX_ITEMS = 105
RSS_LIMIT_PER_FEED = 25
GLOBAL_QUOTA = 3
CHINA_QUOTA = 2
GLOBAL_CANDIDATE_LIMIT = 24
CHINA_CANDIDATE_LIMIT = 18

DEFAULT_HISTORY_PATH = Path(__file__).resolve().with_name("data") / "sent_history.json"
DEFAULT_POSTERS_DIR = Path(__file__).resolve().with_name("posters")

# Negative search operators to suppress shopping-guide / AI-generated FAQ spam in China Google News feeds
_CN_NEG = "+-FAQ+-%E6%94%BB%E7%95%A5+-%E9%A2%84%E7%AE%97+-%E5%80%BC%E5%BE%97%E4%B9%B0+-%E6%80%8E%E4%B9%88%E9%80%89+-%E9%81%BF%E5%9D%91+-%E5%8F%8C11"

# 11 diversified RSS feeds partitioned by region ("global" vs "china")
RSS_FEEDS = [
    (
        "global",
        "Global Sleep Leaders",
        "https://news.google.com/rss/search?q=(%22Eight+Sleep%22+OR+%22Oura+Ring%22+OR+%22Sleep+Number%22+OR+%22Withings%22+OR+%22ResMed%22+OR+%22Whoop%22+OR+%22Garmin%22)+sleep+when:14d&hl=en-US&gl=US&ceid=US:en",
    ),
    (
        "global",
        "Smart Beds & Sleep Wearables",
        "https://news.google.com/rss/search?q=(%22smart+mattress%22+OR+%22smart+bed%22+OR+%22sleep+tech%22+OR+%22sleep+wearable%22+OR+%22sleep+tracker%22+OR+%22sleepbuds%22)+when:14d&hl=en-US&gl=US&ceid=US:en",
    ),
    (
        "global",
        "Sleep Sensors, Radar & EEG AI",
        "https://news.google.com/rss/search?q=(%22sleep+sensor%22+OR+%22sleep+monitoring%22+OR+%22contactless+sleep%22+OR+%22radar+sleep%22+OR+%22EEG+sleep%22+OR+%22sleep+staging%22+AI)+when:30d&hl=en-US&gl=US&ceid=US:en",
    ),
    (
        "global",
        "Patents & FDA Clearance",
        "https://news.google.com/rss/search?q=(%22sleep+patent%22+OR+%22smart+mattress+patent%22+OR+%22sleep+apnea%22+FDA+OR+%22insomnia%22+FDA+OR+%22sleep+therapy%22+clearance)+when:30d&hl=en-US&gl=US&ceid=US:en",
    ),
    (
        "global",
        "Sleep Startups & Funding",
        "https://news.google.com/rss/search?q=(%22sleep+tech%22+OR+%22sleep+startup%22+OR+%22smart+mattress%22+OR+%22sleep+apnea%22)+(funding+OR+raises+OR+launch+OR+unveils+OR+acquisition)+when:30d&hl=en-US&gl=US&ceid=US:en",
    ),
    (
        "global",
        "Japan & Korea Sleep Tech",
        "https://news.google.com/rss/search?q=(%22Paramount+Bed%22+OR+%22%E3%83%91%E3%83%A9%E3%83%9E%E3%82%A6%E3%83%B3%E3%83%88%E3%83%99%E3%83%83%E3%83%89%22+OR+%22%E3%82%B9%E3%83%AA%E3%83%BC%E3%83%97%E3%83%86%E3%83%83%E3%82%AF%22+OR+(%22Samsung%22+%22sleep+apnea%22)+OR+(%22sleep+tech%22+(Japan+OR+Korea)))+when:30d&hl=en-US&gl=US&ceid=US:en",
    ),
    (
        "global",
        "Sleep Science & Market Trends",
        "https://news.google.com/rss/search?q=(%22sleep+technology%22+market+OR+%22sleep+apnea%22+study+OR+%22circadian%22+wearable+OR+%22sleep+innovation%22)+when:21d&hl=en-US&gl=US&ceid=US:en",
    ),
    (
        "china",
        "China Smart Sleep Industry",
        f"https://news.google.com/rss/search?q=(%22%E6%99%BA%E8%83%BD%E7%9D%A1%E7%9C%A0%22+OR+%22%E6%99%BA%E8%83%BD%E5%BA%8A%E5%9E%AB%22+OR+%22%E6%99%BA%E8%83%BD%E5%BA%8A%22+OR+%22%E7%9D%A1%E7%9C%A0%E7%A7%91%E6%8A%80%22+OR+%22%E5%8A%A9%E7%9C%A0%E7%A7%91%E6%8A%80%22+OR+%22%E7%9D%A1%E7%9C%A0%E7%BB%8F%E6%B5%8E%22)+(%E5%8F%91%E5%B8%83+OR+%E8%9E%8D%E8%B5%84+OR+%E5%90%88%E4%BD%9C+OR+%E5%8D%87%E7%BA%A7+OR+%E8%B6%8B%E5%8A%BF+OR+%E6%8A%A5%E5%91%8A+OR+%E5%B1%95%E4%BC%9A+OR+AI){_CN_NEG}+when:30d&hl=zh-CN&gl=CN&ceid=CN:zh-Hans",
    ),
    (
        "china",
        "China Leading Sleep Brands",
        f"https://news.google.com/rss/search?q=(%22%E6%85%95%E6%80%9D%22+OR+%22%E5%96%9C%E4%B8%B4%E9%97%A8%22+OR+%22%E9%BA%92%E7%9B%9B%E7%A7%91%E6%8A%80%22+OR+%22%E8%88%92%E7%A6%8F%E5%BE%B7%22+OR+%22%E6%A2%A6%E7%99%BE%E5%90%88%22+OR+%22%E8%B6%A3%E7%9D%A1%E7%A7%91%E6%8A%80%22+OR+%22%E9%A1%BE%E5%AE%B6%22+OR+%22%E8%88%92%E8%BE%BE%22+OR+%22%E5%8D%9A%E5%AE%9E%E7%BB%93%22)+(%22%E6%99%BA%E8%83%BD%E5%BA%8A%22+OR+%22%E6%99%BA%E8%83%BD%E5%BA%8A%E5%9E%AB%22+OR+%22%E7%9D%A1%E7%9C%A0%22+OR+%22%E5%8A%A9%E7%9C%A0%22){_CN_NEG}+when:45d&hl=zh-CN&gl=CN&ceid=CN:zh-Hans",
    ),
    (
        "china",
        "China Sleep Wearables & Medical",
        f"https://news.google.com/rss/search?q=(%22%E5%8D%8E%E4%B8%BA%22+OR+%22%E5%B0%8F%E7%B1%B3%22+OR+%22%E9%B1%BC%E8%B7%83%22+OR+%22%E6%80%A1%E5%92%8C%E5%98%89%E4%B8%9A%22+OR+%22%E7%91%9E%E8%BF%88%E7%89%B9%22+OR+%22%E8%84%91%E6%9C%BA%E6%8E%A5%E5%8F%A3%22+OR+%22%E6%AF%AB%E7%B1%B3%E6%B3%A2%E9%9B%B7%E8%BE%BE%22+OR+%22%E6%9F%94%E6%80%A7%E4%BC%A0%E6%84%9F%22)+(%22%E7%9D%A1%E7%9C%A0%E7%9B%91%E6%B5%8B%22+OR+%22%E7%9D%A1%E7%9C%A0%E5%91%BC%E5%90%B8%E6%9A%82%E5%81%9C%22+OR+%22%E5%91%BC%E5%90%B8%E6%9C%BA%22+OR+%22%E5%8A%A9%E7%9C%A0%22+OR+%22%E7%9D%A1%E7%9C%A0%E5%88%86%E6%9C%9F%22){_CN_NEG}+when:45d&hl=zh-CN&gl=CN&ceid=CN:zh-Hans",
    ),
    (
        "china",
        "China Sleep Patents & Clinical",
        f"https://news.google.com/rss/search?q=(%22%E6%99%BA%E8%83%BD%E5%BA%8A%22+OR+%22%E6%99%BA%E8%83%BD%E5%BA%8A%E5%9E%AB%22+OR+%22%E7%9D%A1%E7%9C%A0%E7%9B%91%E6%B5%8B%22+OR+%22%E7%9D%A1%E7%9C%A0%E5%91%BC%E5%90%B8%E6%9A%82%E5%81%9C%22+OR+%22%E5%8A%A9%E7%9C%A0%22)+(%22%E4%B8%93%E5%88%A9%22+OR+%22%E8%8D%AF%E7%9B%91%E5%B1%80%22+OR+%22%E5%8C%BB%E7%96%97%E5%99%A8%E6%A2%B0%22+OR+%22%E6%B3%A8%E5%86%8C%E8%AF%81%22+OR+%22%E4%B8%B4%E5%BA%8A%22+OR+%22%E8%9E%8D%E8%B5%84%22+OR+%22%E6%A0%87%E5%87%86%22+OR+%22%E7%A0%94%E7%A9%B6%E6%89%80%22){_CN_NEG}+when:45d&hl=zh-CN&gl=CN&ceid=CN:zh-Hans",
    ),
]

# Patterns for filtering out low-value SEO shopping guides, advertorials, and non-industry clickbait
LOW_VALUE_TITLE_PATTERNS = [
    re.compile(r"\+\s*faq\b", re.IGNORECASE),
    re.compile(r"3个维度|三档方案|3档方案|直接抄|拆穿真相|说清真相|说清残酷真相|说透真相"),
    re.compile(r"值得买吗|怎么选[？?]|预算内|以旧换新补贴叠加攻略|避坑指南|选购攻略|双11.*预算"),
    re.compile(r"网红.*零食|助眠软糖|儿童褪黑素|睡前吃什么|睡个好觉.*健康科普"),
    re.compile(r"司法拍卖|重点专科通过终期验收"),
    re.compile(r"\b(coupon code|promo code|discount code|black friday deals?)\b", re.IGNORECASE),
    re.compile(r"妙佑医疗国际|mayo clinic", re.IGNORECASE),
]

EN_STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "into", "over", "after",
    "more", "about", "your", "their", "have", "has", "will", "new", "best", "top",
    "how", "why", "what", "are", "was", "were", "can", "all", "out", "now", "says",
    "report", "news", "review", "2025", "2026", "2027",
    # Domain-generic terms (present in almost every sleep-tech headline)
    "sleep", "smart", "tech", "technology", "mattress", "bed", "device", "health",
    "monitoring", "monitor", "tracker", "tracking", "wearable", "app", "global",
    "market", "industry", "company", "system",
}

ZH_STOPWORDS = {
    "智能", "睡眠", "床垫", "科技", "监测", "产品", "行业", "发布", "推出", "最新",
    "全球", "中国", "市场", "发展", "研究", "技术", "系统", "设备", "健康", "助眠",
    "智能床", "报道", "消息", "如何", "什么", "我们", "成为", "全新", "升级",
}


def beijing_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=8)))


def beijing_today_str() -> str:
    return beijing_now().strftime("%Y-%m-%d")


def get_history_path() -> Path:
    custom = os.environ.get("HISTORY_FILE", "").strip()
    return Path(custom) if custom else DEFAULT_HISTORY_PATH


def canonicalize_url(url: str) -> str:
    url = url.strip()
    if not url:
        return ""
    try:
        parsed = urllib.parse.urlsplit(url)
        query_pairs = [
            (k, v)
            for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
            if not k.lower().startswith("utm_")
            and k.lower() not in {"oc", "fbclid", "gclid", "ref", "source"}
        ]
        clean_query = urllib.parse.urlencode(sorted(query_pairs))
        clean_path = parsed.path.rstrip("/")
        return urllib.parse.urlunsplit(
            (parsed.scheme.lower(), parsed.netloc.lower(), clean_path, clean_query, "")
        )
    except Exception:
        return url


def strip_media_suffix(title: str) -> str:
    """Strip trailing ' - Publisher' or ' | Publisher' appended by Google News RSS."""
    cleaned = html.unescape(title or "").strip()
    for sep in (" - ", " | ", " — ", " – "):
        if sep in cleaned:
            left, right = cleaned.rsplit(sep, 1)
            if len(left) >= 12 and len(right) <= 45:
                cleaned = left.strip()
                break
    return cleaned


def normalize_title(title: str) -> str:
    base = strip_media_suffix(title).lower()
    base = re.sub(r"[\s\-_|:,.;!?()\[\]{}\"'“”‘’《》【】·・/\\]+", "", base)
    return base


def extract_story_tokens(title: str) -> set[str]:
    """Extract language-agnostic specific tokens (EN words + CJK character bigrams)."""
    base = strip_media_suffix(title).lower()
    tokens: set[str] = set()

    # English / numeric tokens
    for word in re.findall(r"[a-z0-9]+", base):
        if len(word) >= 2 and word not in EN_STOPWORDS:
            tokens.add(word)

    # CJK character bigrams (after removing generic domain phrases)
    cjk_text = base
    for sw in ZH_STOPWORDS:
        cjk_text = cjk_text.replace(sw, " ")
    for run in re.findall(r"[\u4e00-\u9fff\u3040-\u30ff]+", cjk_text):
        if len(run) == 1:
            continue
        if len(run) == 2:
            tokens.add(run)
        else:
            for i in range(len(run) - 1):
                tokens.add(run[i : i + 2])

    return tokens


def is_similar_story(title_a: str, title_b: str) -> bool:
    norm_a = normalize_title(title_a)
    norm_b = normalize_title(title_b)
    if not norm_a or not norm_b:
        return False
    if norm_a == norm_b:
        return True
    if len(norm_a) >= 10 and len(norm_b) >= 10:
        if norm_a in norm_b or norm_b in norm_a:
            return True
        if SequenceMatcher(None, norm_a, norm_b).ratio() >= 0.62:
            return True

    tok_a = extract_story_tokens(title_a)
    tok_b = extract_story_tokens(title_b)
    if len(tok_a) >= 3 and len(tok_b) >= 3:
        inter = tok_a & tok_b
        union = tok_a | tok_b
        jaccard = len(inter) / len(union)
        overlap = len(inter) / min(len(tok_a), len(tok_b))
        if jaccard >= 0.38 or (len(inter) >= 3 and overlap >= 0.55):
            return True
    return False


def parse_pub_timestamp(pub_date: str) -> float:
    if not pub_date:
        return 0.0
    try:
        parsed = email.utils.parsedate_to_datetime(pub_date)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.timestamp()
    except Exception:
        return 0.0


def load_sent_history(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        items = raw.get("items", []) if isinstance(raw, dict) else []
        return [it for it in items if isinstance(it, dict)]
    except Exception as exc:
        print(f"WARN: Failed to read history file ({path}): {exc}", file=sys.stderr)
        return []


def prune_history(items: list[dict[str, str]], today_date: dt.date) -> list[dict[str, str]]:
    cutoff = today_date - dt.timedelta(days=HISTORY_RETENTION_DAYS)
    kept: list[dict[str, str]] = []
    seen_keys: set[str] = set()
    for it in items:
        date_str = str(it.get("date", "")).strip()
        try:
            d = dt.date.fromisoformat(date_str)
            if d < cutoff:
                continue
        except ValueError:
            pass
        key = canonicalize_url(str(it.get("url", ""))) or normalize_title(
            str(it.get("title", "") or it.get("headline_zh", ""))
        )
        if not key or key in seen_keys:
            continue
        seen_keys.add(key)
        kept.append(it)
    return kept[-HISTORY_MAX_ITEMS:]


def save_sent_history(path: Path, items: list[dict[str, str]], today_date: dt.date) -> None:
    pruned = prune_history(items, today_date)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "updated_at": beijing_now().isoformat(timespec="seconds"),
        "count": len(pruned),
        "items": pruned,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"INFO: Saved {len(pruned)} record(s) to history file {path}.")


def filter_history_by_days(
    history: list[dict[str, str]], today_date: dt.date, days: int
) -> list[dict[str, str]]:
    cutoff = today_date - dt.timedelta(days=days)
    recent: list[dict[str, str]] = []
    for it in history:
        try:
            d = dt.date.fromisoformat(str(it.get("date", "")))
            if d >= cutoff:
                recent.append(it)
        except ValueError:
            recent.append(it)
    return recent


def matches_any_history(item: dict[str, Any], history_records: list[dict[str, str]]) -> bool:
    cand_url = canonicalize_url(str(item.get("link", "")))
    cand_title = str(item.get("title", ""))
    for rec in history_records:
        rec_url = canonicalize_url(str(rec.get("url", "")))
        if cand_url and rec_url and cand_url == rec_url:
            return True
        rec_title = str(rec.get("title", ""))
        rec_zh = str(rec.get("headline_zh", ""))
        if rec_title and is_similar_story(cand_title, rec_title):
            return True
        if rec_zh and is_similar_story(cand_title, rec_zh):
            return True
    return False


def http_json_post(
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str] | None = None,
    timeout: int = 60,
    max_attempts: int = 3,
) -> dict[str, Any]:
    req_headers = {
        "Content-Type": "application/json; charset=utf-8",
        "User-Agent": USER_AGENT,
    }
    if headers:
        req_headers.update(headers)
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    last_exc: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        req = urllib.request.Request(url, data=data, headers=req_headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8")
            return json.loads(raw)
        except urllib.error.HTTPError as exc:
            last_exc = exc
            # Do not retry permanent 4xx client errors (except 429 rate-limit)
            if 400 <= exc.code < 500 and exc.code != 429:
                raise
            print(
                f"WARN: HTTP {exc.code} on attempt {attempt}/{max_attempts} for {url.split('?')[0]}",
                file=sys.stderr,
            )
        except Exception as exc:
            last_exc = exc
            print(
                f"WARN: Request error on attempt {attempt}/{max_attempts}: {exc}",
                file=sys.stderr,
            )
        if attempt < max_attempts:
            time.sleep(attempt * 2)

    assert last_exc is not None
    raise last_exc


def is_low_value_article(title: str, source: str = "") -> bool:
    """Filter out obvious SEO shopping guides, advertorials, and stub titles."""
    cleaned = strip_media_suffix(title)
    if len(cleaned) < 8:
        return True
    if source and cleaned.strip().lower() == source.strip().lower():
        return True
    return any(pat.search(title) for pat in LOW_VALUE_TITLE_PATTERNS)


def fetch_rss_items(limit_per_feed: int = RSS_LIMIT_PER_FEED) -> list[dict[str, Any]]:
    raw_items: list[dict[str, Any]] = []
    filtered_spam = 0

    for region, category, feed_url in RSS_FEEDS:
        try:
            req = urllib.request.Request(feed_url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=20) as resp:
                xml_bytes = resp.read()
            root = ET.fromstring(xml_bytes)
        except Exception as exc:
            print(f"WARN: Failed fetching RSS ({category}): {exc}", file=sys.stderr)
            continue

        count = 0
        for item in root.findall(".//item"):
            title = html.unescape((item.findtext("title") or "").strip())
            link = (item.findtext("link") or "").strip()
            pub_date = (item.findtext("pubDate") or "").strip()
            source_el = item.find("source")
            source = (
                source_el.text.strip()
                if source_el is not None and source_el.text
                else category
            )
            if not title or not link:
                continue
            if is_low_value_article(title, source):
                filtered_spam += 1
                continue
            raw_items.append(
                {
                    "region": region,
                    "category": category,
                    "title": title,
                    "source": source,
                    "pub_date": pub_date,
                    "pub_ts": parse_pub_timestamp(pub_date),
                    "link": link,
                }
            )
            count += 1
            if count >= limit_per_feed:
                break

    # Sort newest first and deduplicate syndicated stories across outlets within today's pool
    raw_items.sort(key=lambda x: x["pub_ts"], reverse=True)
    deduped: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    for it in raw_items:
        c_url = canonicalize_url(it["link"])
        if c_url in seen_urls:
            continue
        if any(is_similar_story(it["title"], kept["title"]) for kept in deduped):
            continue
        seen_urls.add(c_url)
        deduped.append(it)

    global_cnt = sum(1 for it in deduped if it["region"] == "global")
    china_cnt = sum(1 for it in deduped if it["region"] == "china")
    print(
        f"INFO: Fetched {len(raw_items)} raw RSS items (filtered {filtered_spam} low-value/SEO items) "
        f"across {len(RSS_FEEDS)} feeds -> {len(deduped)} unique stories "
        f"(global={global_cnt}, china={china_cnt})."
    )
    return deduped


def _select_pool_for_region(
    region_items: list[dict[str, Any]],
    region: str,
    min_needed: int,
    max_candidates: int,
    history: list[dict[str, str]],
    today_date: dt.date,
) -> list[dict[str, Any]]:
    """Deduplicate and round-robin balance candidates for a single region ('global' or 'china')."""
    recent_primary = filter_history_by_days(history, today_date, HISTORY_DEDUP_DAYS)
    unseen = [it for it in region_items if not matches_any_history(it, recent_primary)]

    pool = unseen
    if len(pool) < min_needed:
        recent_min = filter_history_by_days(history, today_date, HISTORY_MIN_DEDUP_DAYS)
        relaxed = [
            it
            for it in region_items
            if it not in pool and not matches_any_history(it, recent_min)
        ]
        pool = pool + relaxed
        print(
            f"WARN: Region '{region}' had <{min_needed} unseen candidates in {HISTORY_DEDUP_DAYS}d window; "
            f"relaxed to {HISTORY_MIN_DEDUP_DAYS}d window -> {len(pool)} candidates."
        )

    by_category: dict[str, list[dict[str, Any]]] = {}
    for it in pool:
        by_category.setdefault(it["category"], []).append(it)

    selected: list[dict[str, Any]] = []
    cat_order = [
        cat for reg, cat, _ in RSS_FEEDS if reg == region and cat in by_category
    ]
    idx = 0
    while len(selected) < max_candidates and cat_order:
        next_order: list[str] = []
        for cat in cat_order:
            bucket = by_category[cat]
            if idx < len(bucket):
                selected.append(bucket[idx])
                if len(selected) >= max_candidates:
                    break
                if idx + 1 < len(bucket):
                    next_order.append(cat)
        cat_order = next_order
        idx += 1

    selected.sort(key=lambda x: x["pub_ts"], reverse=True)
    return selected


def select_fresh_candidates(
    all_items: list[dict[str, Any]],
    history: list[dict[str, str]],
    today_date: dt.date,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Build two independent fresh candidate pools: Global (for 3 slots) and China (for 2 slots)."""
    global_raw = [it for it in all_items if it.get("region") == "global"]
    china_raw = [it for it in all_items if it.get("region") == "china"]

    global_pool = _select_pool_for_region(
        global_raw,
        region="global",
        min_needed=GLOBAL_QUOTA,
        max_candidates=GLOBAL_CANDIDATE_LIMIT,
        history=history,
        today_date=today_date,
    )
    china_pool = _select_pool_for_region(
        china_raw,
        region="china",
        min_needed=CHINA_QUOTA,
        max_candidates=CHINA_CANDIDATE_LIMIT,
        history=history,
        today_date=today_date,
    )
    print(
        f"INFO: Candidate pools ready after cross-day dedup -> "
        f"global={len(global_pool)} (quota {GLOBAL_QUOTA}), "
        f"china={len(china_pool)} (quota {CHINA_QUOTA})."
    )
    return global_pool, china_pool


def build_prompt(
    today: str,
    keyword: str,
    global_items: list[dict[str, Any]],
    china_items: list[dict[str, Any]],
    recent_history: list[dict[str, str]],
) -> str:
    global_lines = [
        f"G{idx}. [{it['category']}] {it['title']} | Source: {it['source']} | Date: {it['pub_date']} | URL: {it['link']}"
        for idx, it in enumerate(global_items[:GLOBAL_CANDIDATE_LIMIT], start=1)
    ]
    global_block = (
        "\n".join(global_lines)
        if global_lines
        else "(暂无国际预抓取条目，请通过实时搜索获取)"
    )

    china_lines = [
        f"C{idx}. [{it['category']}] {it['title']} | Source: {it['source']} | Date: {it['pub_date']} | URL: {it['link']}"
        for idx, it in enumerate(china_items[:CHINA_CANDIDATE_LIMIT], start=1)
    ]
    china_block = (
        "\n".join(china_lines)
        if china_lines
        else "(暂无中国国内预抓取条目，请通过实时搜索获取)"
    )

    if recent_history:
        hist_lines = []
        for rec in recent_history[-PROMPT_HISTORY_MAX_ITEMS:]:
            label = rec.get("headline_zh") or rec.get("title") or ""
            orig = rec.get("title") or ""
            if label and orig and label != orig:
                hist_lines.append(f"- [{rec.get('date', '')}] {label} ({orig})")
            elif label:
                hist_lines.append(f"- [{rec.get('date', '')}] {label}")
        history_block = "\n".join(hist_lines)
    else:
        history_block = "（暂无历史记录）"

    keyword_line = (
        f"> 📡 {keyword} ｜ 每日精选 **5** 条（{GLOBAL_QUOTA} 条国际前沿 + {CHINA_QUOTA} 条中国国内）"
        if keyword
        else f"> 📡 全球智能睡眠前沿情报 ｜ 每日精选 **5** 条（{GLOBAL_QUOTA} 条国际前沿 + {CHINA_QUOTA} 条中国国内）"
    )

    return f"""你是全球与中国智能睡眠（Smart Sleep / Sleep Tech）行业情报分析师。请结合下方**今日全新未推送过的双池候选资讯**（以及如有实时搜索能力时的最新动态），精选 **正好 5 条** 与近期已推送内容**完全不同**的高价值动态，直接输出适用于钉钉 Markdown 渲染的精美简报。

今日日期：{today}

硬性配额与筛选要求（必须全部满足）：
1. **严格执行 3+2 国内外配额**：
   - **01–03（🌍 国际前沿，正好 {GLOBAL_QUOTA} 条）**：从「A 池：国际前沿候选资讯列表」中精选 {GLOBAL_QUOTA} 条，覆盖欧美、日韩等国际头部厂商、创新硬件、传感器/AI 算法、专利、FDA 审批或投融资动态。
   - **04–05（🇨🇳 中国国内，正好 {CHINA_QUOTA} 条）**：从「B 池：中国国内候选资讯列表」中精选 {CHINA_QUOTA} 条**中国本土高价值行业资讯**，聚焦中国智能睡眠与床垫/智能床品牌（慕思、喜临门、麒盛/舒福德、梦百合、舒达中国、顾家、趣睡等）、国内科技与医疗厂商（华为、小米、鱼跃、怡和嘉业/瑞迈特、博实结等）、国内睡眠脑机接口/毫米波雷达/柔性传感初创、高校/科研院所技术突破、国内专利、NMPA 医疗器械审批、投融资及 B 端酒店/康养战略合作。
   - **中国国内名额纯度要求**：04–05 两条的主角必须是中国本土企业、科研机构或中国本土市场事件；**严禁**把纯海外药企/海外机构的中文转述报道（例如海外减重药 FDA 试验、海外酒店开业等）充当中国国内名额。
2. **每日内容绝不重复**：严禁选取与下方「最近已推送主题」相同的事件、同一产品的同一则发布/融资/评测新闻或同一项专利；若使用实时搜索，同样必须避开已推送主题。
3. **当日 5 条彼此独立**：今天的 5 条动态必须对应 **5 个不同事件/不同厂商或机构**，严禁 2 条写同一件事。
4. **优先最新与高行业含金量**：优先选择发布日期最接近 {today} 的最新资讯，尽量均衡涵盖以下 4 类维度：
   - 🏢 头部厂家（战略合作、投融资、财报业务增量、B 端酒店/康养落地）
   - ✨ 创新产品（智能控温/自适应床垫、智能床、智能戒指/手表、无感雷达/柔性传感、脑电 EEG/脑机接口助眠设备等）
   - 📜 核心专利（智能睡眠传感器、AI 算法、温控或床体结构专利与科研突破）
   - 📈 行业趋势（FDA/NMPA 医疗器械审批、临床研究、权威行业报告或展会亮点）
5. **剔除低价值软文**：严禁选取消费比价导购（如“值得买吗”“预算怎么选”“FAQ”）、普通褪黑素零食科普、与智能睡眠产业无关的会议通稿或股票司法拍卖公告。
6. **链接必须真实可核验**：优先直接原样使用候选列表中的真实 URL，绝不编造链接或专利号。
7. 全部整理为流畅的简体中文，保留品牌名、产品型号及专利号原文。

钉钉排版规范（严格遵守，不要输出任何额外解释或代码块包裹）：
- 严禁使用嵌套圆点列表，每个模块之间必须用空行和 `---` 分割；
- 每条核心看点控制在 1–2 句话（60–90 字），精炼直击重点；
- 每条只放 1 个干净链接：`🔗 [查看原文 · 媒体名](真实链接)`。

严格套用以下输出模板：

### 🌙 全球智能睡眠每日简报 · {today}

{keyword_line}

---

### 🌍 国际前沿

#### 01｜🏢 头部厂家 · 简短主题标签
**一句话新闻主标题**

📍 *国家/地区 · 涉及厂家*

1–2 句精炼中文摘要，说明产品亮点、技术/专利创新点或行业意义。

🔗 [查看原文 · 媒体名](真实URL)

---
（依次输出 01 至 03，图标按类型选用 🏢 头部厂家 / ✨ 创新产品 / 📜 核心专利 / 📈 行业趋势）

### 🇨🇳 中国国内

#### 04｜🏢 头部厂家 · 简短主题标签
**一句话新闻主标题**

📍 *中国 · 涉及厂家或机构*

1–2 句精炼中文摘要，说明产品亮点、技术/专利创新点、商业合作或行业意义。

🔗 [查看原文 · 媒体名](真实URL)

---
（依次输出 04 至 05，共 2 条中国国内高价值资讯）

> 💡 **今日趋势小结**
>
> 用 1–2 句话提炼当日国际与国内 5 条情报反映的核心行业方向。

最近 {PROMPT_HISTORY_DAYS} 天已推送主题（严禁重复）：
{history_block}

【A 池：国际前沿候选资讯列表（供 01–03 条选取，精选 {GLOBAL_QUOTA} 条）】：
{global_block}

【B 池：中国国内候选资讯列表（供 04–05 条选取，精选 {CHINA_QUOTA} 条）】：
{china_block}
"""


def clean_markdown(text: str) -> str:
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:markdown|md)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


def generate_with_gemini(prompt: str, api_key: str, model: str) -> str:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    base_payload: dict[str, Any] = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.45},
    }

    for use_grounding in (True, False):
        payload = dict(base_payload)
        if use_grounding:
            payload["tools"] = [{"google_search": {}}]
        try:
            resp = http_json_post(url, payload, timeout=90)
            candidates = resp.get("candidates") or []
            if not candidates:
                raise RuntimeError(f"Empty Gemini candidates: {resp}")
            parts = candidates[0].get("content", {}).get("parts") or []
            text = "".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
            if text:
                mode = "with Google Search Grounding" if use_grounding else "without grounding"
                print(f"INFO: Generated briefing via Gemini ({model}, {mode}).")
                return clean_markdown(text)
        except Exception as exc:
            print(
                f"WARN: Gemini call (grounding={use_grounding}) failed: {exc}",
                file=sys.stderr,
            )
            if not use_grounding:
                raise
    raise RuntimeError("Gemini failed to generate content.")


def generate_with_openai_compat(
    prompt: str, api_key: str, base_url: str, model: str
) -> str:
    endpoint = base_url.rstrip("/") + "/chat/completions"
    payload = {
        "model": model,
        "temperature": 0.45,
        "messages": [
            {
                "role": "system",
                "content": "你是严谨的全球智能睡眠行业分析师，擅长挑选每日全新不重复的前沿动态，并用精炼美观的钉钉 Markdown 输出每日简报。",
            },
            {"role": "user", "content": prompt},
        ],
    }
    resp = http_json_post(
        endpoint,
        payload,
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=90,
    )
    choices = resp.get("choices") or []
    if not choices:
        raise RuntimeError(f"Empty chat completion choices: {resp}")
    content = choices[0].get("message", {}).get("content", "").strip()
    if not content:
        raise RuntimeError("Blank content from OpenAI-compatible API.")
    print(f"INFO: Generated briefing via OpenAI-compatible API ({model}).")
    return clean_markdown(content)


def generate_rss_fallback(
    today: str,
    keyword: str,
    global_items: list[dict[str, Any]],
    china_items: list[dict[str, Any]],
) -> str:
    """Fallback formatter when no LLM API key is configured (preserves 3 Global + 2 China quota)."""
    keyword_line = (
        f"> 📡 {keyword} ｜ 每日精选 **5** 条（{GLOBAL_QUOTA} 条国际前沿 + {CHINA_QUOTA} 条中国国内 · RSS 速递模式）"
        if keyword
        else f"> 📡 全球智能睡眠前沿情报 ｜ 每日精选 **5** 条（{GLOBAL_QUOTA} 条国际前沿 + {CHINA_QUOTA} 条中国国内）"
    )
    lines = [
        f"### 🌙 全球智能睡眠每日简报 · {today}",
        "",
        keyword_line,
        "",
        "---",
        "",
    ]

    chosen_global = global_items[:GLOBAL_QUOTA]
    chosen_china = china_items[:CHINA_QUOTA]
    # Backfill if either region happens to have fewer than its quota
    if len(chosen_global) < GLOBAL_QUOTA:
        chosen_china = china_items[: CHINA_QUOTA + (GLOBAL_QUOTA - len(chosen_global))]
    elif len(chosen_china) < CHINA_QUOTA:
        chosen_global = global_items[: GLOBAL_QUOTA + (CHINA_QUOTA - len(chosen_china))]

    sections_data = [
        ("### 🌍 国际前沿", chosen_global, ["🏢 行业动态", "✨ 产品资讯", "📜 专利前沿"]),
        ("### 🇨🇳 中国国内", chosen_china, ["🏢 国内行业", "✨ 国内创新", "📜 国内专利"]),
    ]

    item_num = 1
    for header, bucket, tags in sections_data:
        if not bucket:
            continue
        lines.extend([header, ""])
        for idx, item in enumerate(bucket):
            tag = tags[idx % len(tags)]
            lines.extend(
                [
                    f"#### 0{item_num}｜{tag}",
                    f"**{item['title']}**",
                    "",
                    f"📍 *{item['source']} · {item['pub_date'][:16]}*",
                    "",
                    f"🔗 [查看原文 · {item['source']}]({item['link']})",
                    "",
                    "---",
                    "",
                ]
            )
            item_num += 1

    lines.extend(
        [
            "> 💡 **提示**",
            ">",
            "> 当前为免 API Key 的 RSS 速递模式；在 GitHub Secrets 中配置免费的 `GEMINI_API_KEY` 或 `DEEPSEEK_API_KEY` 后，将自动启用 AI 中文深度翻译与专利摘要。",
        ]
    )
    return "\n".join(lines).strip()


def extract_sent_records(
    briefing: str,
    candidates: list[dict[str, Any]],
    today: str,
) -> list[dict[str, str]]:
    """Extract the 5 items actually included in the generated briefing for cross-day dedup."""
    by_canon_url: dict[str, dict[str, Any]] = {}
    for it in candidates:
        c_url = canonicalize_url(str(it.get("link", "")))
        if c_url:
            by_canon_url[c_url] = it

    records: list[dict[str, str]] = []
    seen_urls: set[str] = set()

    # Split briefing by item headings (#### 01 ... #### 05, tolerating ### and varied separators)
    sections = re.split(r"(?=^#{3,4}\s*0?[1-9]\s*[｜|：:.\-—])", briefing, flags=re.MULTILINE)
    for sec in sections:
        if not re.match(r"^#{3,4}\s*0?[1-9]\s*[｜|：:.\-—]", sec.strip()):
            continue
        headline_match = re.search(r"^\*\*(.+?)\*\*", sec, flags=re.MULTILINE)
        headline_zh = headline_match.group(1).strip() if headline_match else ""
        url_match = re.search(r"\]\((https?://[^\s)]+)\)", sec)
        url = url_match.group(1).strip() if url_match else ""
        c_url = canonicalize_url(url)
        matched = by_canon_url.get(c_url) if c_url else None

        if not url and not headline_zh:
            continue
        if c_url and c_url in seen_urls:
            continue
        if c_url:
            seen_urls.add(c_url)

        records.append(
            {
                "date": today,
                "region": matched["region"] if matched else ("china" if len(records) >= GLOBAL_QUOTA else "global"),
                "headline_zh": headline_zh,
                "title": matched["title"] if matched else headline_zh,
                "source": matched["source"] if matched else "",
                "category": matched["category"] if matched else "",
                "url": c_url or url,
            }
        )

    # Fallback: if LLM deviated from heading format, still capture any markdown links
    if not records:
        for url in re.findall(r"\]\((https?://[^\s)]+)\)", briefing):
            c_url = canonicalize_url(url)
            if not c_url or c_url in seen_urls:
                continue
            seen_urls.add(c_url)
            matched = by_canon_url.get(c_url)
            records.append(
                {
                    "date": today,
                    "headline_zh": "",
                    "title": matched["title"] if matched else "",
                    "source": matched["source"] if matched else "",
                    "category": matched["category"] if matched else "",
                    "url": c_url,
                }
            )

    print(f"INFO: Extracted {len(records)} sent briefing item(s) to persist in history.")
    return records


def find_briefing_duplicates(
    briefing: str,
    candidates: list[dict[str, Any]],
    history_records: list[dict[str, str]],
) -> list[str]:
    """Post-LLM audit: detect any item repeating recent history or another item in the same briefing."""
    by_canon_url: dict[str, dict[str, Any]] = {}
    for it in candidates:
        c_url = canonicalize_url(str(it.get("link", "")))
        if c_url:
            by_canon_url[c_url] = it

    issues: list[str] = []
    seen_today: list[tuple[str, str, str]] = []  # (num, c_url, combined_title)

    sections = re.split(r"(?=^#{3,4}\s*0?[1-9]\s*[｜|：:.\-—])", briefing, flags=re.MULTILINE)
    for sec in sections:
        head_m = re.match(r"^#{3,4}\s*0?([1-9])\s*[｜|：:.\-—]", sec.strip())
        if not head_m:
            continue
        num = f"0{head_m.group(1)}"
        headline_m = re.search(r"^\*\*(.+?)\*\*", sec, flags=re.MULTILINE)
        headline_zh = headline_m.group(1).strip() if headline_m else ""
        url_m = re.search(r"\]\((https?://[^\s)]+)\)", sec)
        url = url_m.group(1).strip() if url_m else ""
        c_url = canonicalize_url(url)
        matched = by_canon_url.get(c_url) if c_url else None
        orig_title = str(matched["title"]) if matched else ""

        # Check against historical records
        for rec in history_records:
            rec_url = canonicalize_url(str(rec.get("url", "")))
            rec_title = str(rec.get("title", ""))
            rec_zh = str(rec.get("headline_zh", ""))
            rec_label = rec_zh or rec_title
            if c_url and rec_url and c_url == rec_url:
                issues.append(f"第 {num} 条 URL 与历史已推送重复：[{rec.get('date', '')}] {rec_label}")
                break
            if headline_zh and (
                (rec_zh and is_similar_story(headline_zh, rec_zh))
                or (rec_title and is_similar_story(headline_zh, rec_title))
            ):
                issues.append(f"第 {num} 条「{headline_zh}」与历史主题重复：[{rec.get('date', '')}] {rec_label}")
                break
            if orig_title and (
                (rec_title and is_similar_story(orig_title, rec_title))
                or (rec_zh and is_similar_story(orig_title, rec_zh))
            ):
                issues.append(f"第 {num} 条「{headline_zh or orig_title}」与历史原题重复：[{rec.get('date', '')}] {rec_label}")
                break

        # Check intra-day duplicates within today's 5 items
        check_title = headline_zh or orig_title
        for prev_num, prev_url, prev_title in seen_today:
            if c_url and prev_url and c_url == prev_url:
                issues.append(f"第 {num} 条与当日第 {prev_num} 条使用相同链接")
                break
            if check_title and prev_title and is_similar_story(check_title, prev_title):
                issues.append(f"第 {num} 条「{check_title}」与当日第 {prev_num} 条「{prev_title}」内容重复")
                break
        seen_today.append((num, c_url, check_title))

    return issues


def generate_briefing_with_dedup_retry(
    prompt: str,
    all_candidates: list[dict[str, Any]],
    recent_dedup_history: list[dict[str, str]],
    llm_fn: Callable[[str], str],
) -> str:
    """Call the LLM and verify output has zero historical or intra-day duplicates; retry once if needed."""
    briefing = llm_fn(prompt)
    issues = find_briefing_duplicates(briefing, all_candidates, recent_dedup_history)
    if not issues:
        print("INFO: Post-LLM dedup audit passed (0 historical or intra-day duplicates).")
        return briefing

    print(
        "WARN: Post-LLM dedup audit detected duplicate(s); retrying once:\n  - "
        + "\n  - ".join(issues),
        file=sys.stderr,
    )
    correction = (
        "\n\n【重要修正要求】你刚才生成的初稿触发了重复拦截，存在以下问题：\n"
        + "\n".join(f"- {issue}" for issue in issues)
        + "\n\n请立刻重写完整简报：彻底替换上述重复条目，从对应的 A 池（国际）或 B 池（中国国内）中挑选完全未推送过的新条目，"
        "保持严格 3 条国际前沿 + 2 条中国国内，且严格遵守原有模板格式。"
    )
    try:
        retried = llm_fn(prompt + correction)
        retry_issues = find_briefing_duplicates(retried, all_candidates, recent_dedup_history)
        if len(retry_issues) < len(issues):
            print(
                f"INFO: Retry improved dedup audit ({len(issues)} -> {len(retry_issues)} issue(s))."
            )
            return retried
        print(
            f"WARN: Retry still had {len(retry_issues)} duplicate issue(s); keeping best result.",
            file=sys.stderr,
        )
    except Exception as exc:
        print(f"WARN: Dedup retry failed ({exc}); keeping initial briefing.", file=sys.stderr)
    return briefing


def build_signed_dingtalk_url(webhook_url: str, secret: str) -> str:
    if not secret:
        return webhook_url
    timestamp = str(int(round(time.time() * 1000)))
    string_to_sign = f"{timestamp}\n{secret}".encode("utf-8")
    hmac_code = hmac.new(
        secret.encode("utf-8"), string_to_sign, digestmod=hashlib.sha256
    ).digest()
    sign = urllib.parse.quote_plus(base64.b64encode(hmac_code))
    sep = "&" if "?" in webhook_url else "?"
    return f"{webhook_url}{sep}timestamp={timestamp}&sign={sign}"


def split_markdown(markdown_text: str, max_bytes: int = MAX_CHUNK_BYTES) -> list[str]:
    if len(markdown_text.encode("utf-8")) <= max_bytes:
        return [markdown_text]
    chunks: list[str] = []
    current: list[str] = []
    current_size = 0
    for block in markdown_text.split("\n\n"):
        block_bytes = len((block + "\n\n").encode("utf-8"))
        if current and current_size + block_bytes > max_bytes:
            chunks.append("\n\n".join(current))
            current = [block]
            current_size = block_bytes
        else:
            current.append(block)
            current_size += block_bytes
    if current:
        chunks.append("\n\n".join(current))
    return chunks


def send_to_dingtalk(webhook_url: str, secret: str, keyword: str, content: str) -> None:
    today = beijing_today_str()
    base_title = f"🌙 全球智能睡眠每日简报 · {today}"
    if keyword and keyword not in base_title:
        base_title = f"{keyword} | {base_title}"[:64]

    chunks = split_markdown(content)
    for idx, chunk in enumerate(chunks, start=1):
        title = base_title if len(chunks) == 1 else f"{base_title} ({idx}/{len(chunks)})"
        body = chunk
        if keyword and keyword not in body:
            body = f"> 📡 {keyword}\n\n{body}"

        url = build_signed_dingtalk_url(webhook_url, secret)
        payload = {
            "msgtype": "markdown",
            "markdown": {"title": title, "text": body},
        }
        result = http_json_post(url, payload, timeout=20)
        if result.get("errcode") != 0:
            raise RuntimeError(f"DingTalk API error: {result}")
        if idx < len(chunks):
            time.sleep(1)

    print(f"OK: Sent {len(chunks)} DingTalk markdown message(s) for '{base_title}'.")


def _write_github_output(key: str, value: str) -> None:
    out_path = os.environ.get("GITHUB_OUTPUT", "").strip()
    if not out_path:
        return
    try:
        with open(out_path, "a", encoding="utf-8") as f:
            f.write(f"{key}={value}\n")
    except Exception as exc:
        print(f"WARN: Failed writing GITHUB_OUTPUT ({key}): {exc}", file=sys.stderr)


def _url_is_reachable(url: str, timeout: int = 10) -> bool:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT}, method="HEAD")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= resp.status < 300
    except Exception:
        return False


def resolve_poster_public_url(
    rel_path: str,
    repo: str,
    sha: str,
    custom_base: str = "",
) -> str:
    """Resolve a public CDN URL for a committed poster PNG, waiting briefly for CDN warmup."""
    clean_rel = rel_path.lstrip("/")
    if custom_base:
        return f"{custom_base.rstrip('/')}/{clean_rel}"

    ref = sha or "main"
    jsdelivr_url = f"https://cdn.jsdelivr.net/gh/{repo}@{ref}/{clean_rel}"
    raw_url = f"https://raw.githubusercontent.com/{repo}/{ref}/{clean_rel}"

    for attempt in range(1, 5):
        if _url_is_reachable(jsdelivr_url):
            print(f"INFO: Verified jsDelivr poster URL (attempt {attempt}): {jsdelivr_url}")
            return jsdelivr_url
        if attempt < 4:
            time.sleep(2.5)

    print(
        f"WARN: jsDelivr URL not immediately reachable; falling back to raw GitHub URL: {raw_url}",
        file=sys.stderr,
    )
    return raw_url


def send_poster_to_dingtalk(
    webhook_url: str,
    secret: str,
    keyword: str,
    image_url: str,
    today: str,
) -> None:
    base_title = f"🖼️ 全球智能睡眠每日海报 · {today}"
    if keyword and keyword not in base_title:
        base_title = f"{keyword} | {base_title}"[:64]

    keyword_line = (
        f"> 📡 {keyword} ｜ 一图速览今日 **5** 条高价值情报（{GLOBAL_QUOTA} 国际 + {CHINA_QUOTA} 国内）"
        if keyword
        else f"> 📡 一图速览今日 **5** 条高价值情报（{GLOBAL_QUOTA} 国际 + {CHINA_QUOTA} 国内）"
    )
    body = (
        f"### 🖼️ 全球智能睡眠每日简报海报 · {today}\n\n"
        f"{keyword_line}\n\n"
        f"![全球智能睡眠每日简报海报 · {today}]({image_url})\n\n"
        f"🔗 [点击查看高清原图（支持长按保存转发）]({image_url})"
    )

    url = build_signed_dingtalk_url(webhook_url, secret)
    payload = {
        "msgtype": "markdown",
        "markdown": {"title": base_title, "text": body},
    }
    result = http_json_post(url, payload, timeout=20)
    if result.get("errcode") != 0:
        raise RuntimeError(f"DingTalk API error (poster): {result}")
    print(f"OK: Sent DingTalk poster message for '{base_title}' -> {image_url}")


def _generate_poster_safe(briefing: str, today: str, today_date: dt.date) -> Path | None:
    if os.environ.get("ENABLE_POSTER", "true").strip().lower() in {"0", "false", "no"}:
        print("INFO: Poster generation disabled via ENABLE_POSTER.")
        return None
    if render_briefing_poster is None:
        print("WARN: poster module unavailable; skipping poster generation.", file=sys.stderr)
        return None
    poster_path = DEFAULT_POSTERS_DIR / f"briefing-{today}.png"
    existed_before = poster_path.exists()
    mtime_before = poster_path.stat().st_mtime_ns if existed_before else 0

    rendered: Path | None = None
    try:
        rendered = render_briefing_poster(briefing, today, poster_path)
    except Exception as exc:
        print(f"WARN: Poster generation raised post-render/runtime error: {exc}", file=sys.stderr)
        # Recover if atomic PNG write already succeeded before a cleanup error
        if (
            poster_path.exists()
            and poster_path.stat().st_size > 0
            and (not existed_before or poster_path.stat().st_mtime_ns > mtime_before)
        ):
            print(
                f"INFO: Recovered already-rendered poster file despite cleanup error: {poster_path}",
                file=sys.stderr,
            )
            rendered = poster_path

    if rendered and prune_old_posters is not None:
        try:
            prune_old_posters(DEFAULT_POSTERS_DIR, today_date)
        except Exception as exc:
            print(f"WARN: Failed pruning old posters (ignored): {exc}", file=sys.stderr)
    return rendered


def _run_send_poster_mode(rel_path: str) -> int:
    load_local_dotenv()
    webhook_url = os.environ.get("DINGTALK_WEBHOOK", "").strip()
    secret = os.environ.get("DINGTALK_SECRET", "").strip()
    keyword = os.environ.get("DINGTALK_KEYWORD", "智能推送全球智能数据").strip()
    if not webhook_url:
        print("ERROR: Missing environment variable DINGTALK_WEBHOOK", file=sys.stderr)
        return 1

    m_date = re.search(r"briefing-(\d{4}-\d{2}-\d{2})\.png$", rel_path.strip())
    poster_date = m_date.group(1) if m_date else beijing_today_str()
    direct_url = os.environ.get("POSTER_IMAGE_URL", "").strip()
    if direct_url:
        image_url = direct_url
    else:
        repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
        sha = os.environ.get("POSTER_COMMIT_SHA", "").strip()
        custom_base = os.environ.get("POSTER_PUBLIC_BASE_URL", "").strip()
        if not repo and not custom_base:
            print(
                "ERROR: Missing GITHUB_REPOSITORY or POSTER_IMAGE_URL for poster push.",
                file=sys.stderr,
            )
            return 1
        image_url = resolve_poster_public_url(rel_path, repo, sha, custom_base)

    send_poster_to_dingtalk(webhook_url, secret, keyword, image_url, poster_date)
    return 0


def load_local_dotenv() -> None:
    """Load local .env file (gitignored) when running locally for testing."""
    env_path = Path(__file__).resolve().with_name(".env")
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k:
            os.environ.setdefault(k, v)


def main() -> int:
    if len(sys.argv) >= 3 and sys.argv[1] == "--send-poster":
        return _run_send_poster_mode(sys.argv[2])

    load_local_dotenv()
    webhook_url = os.environ.get("DINGTALK_WEBHOOK", "").strip()
    secret = os.environ.get("DINGTALK_SECRET", "").strip()
    keyword = os.environ.get("DINGTALK_KEYWORD", "智能推送全球智能数据").strip()
    dry_run = os.environ.get("DRY_RUN", "").strip().lower() in {"1", "true", "yes"}

    if not dry_run and not webhook_url:
        print("ERROR: Missing environment variable DINGTALK_WEBHOOK", file=sys.stderr)
        return 1

    now_bj = beijing_now()
    today = now_bj.strftime("%Y-%m-%d")
    today_date = now_bj.date()

    history_path = get_history_path()
    history = load_sent_history(history_path)
    recent_prompt_history = filter_history_by_days(history, today_date, PROMPT_HISTORY_DAYS)
    recent_dedup_history = filter_history_by_days(history, today_date, HISTORY_DEDUP_DAYS)

    all_rss_items = fetch_rss_items(limit_per_feed=RSS_LIMIT_PER_FEED)
    global_candidates, china_candidates = select_fresh_candidates(
        all_rss_items, history, today_date
    )
    all_candidates = global_candidates + china_candidates
    prompt = build_prompt(
        today, keyword, global_candidates, china_candidates, recent_prompt_history
    )

    deepseek_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    deepseek_model = os.environ.get("DEEPSEEK_MODEL", "").strip() or "deepseek-chat"
    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    gemini_model = os.environ.get("GEMINI_MODEL", "").strip() or "gemini-2.5-flash"
    openai_key = os.environ.get("OPENAI_API_KEY", "").strip()
    openai_base = os.environ.get("OPENAI_BASE_URL", "").strip() or "https://api.openai.com/v1"
    openai_model = os.environ.get("OPENAI_MODEL", "").strip() or "gpt-4o-mini"

    briefing = ""
    if deepseek_key:
        briefing = generate_briefing_with_dedup_retry(
            prompt,
            all_candidates,
            recent_dedup_history,
            lambda p: generate_with_openai_compat(
                p, deepseek_key, "https://api.deepseek.com/v1", deepseek_model
            ),
        )
    elif gemini_key:
        briefing = generate_briefing_with_dedup_retry(
            prompt,
            all_candidates,
            recent_dedup_history,
            lambda p: generate_with_gemini(p, gemini_key, gemini_model),
        )
    elif openai_key:
        briefing = generate_briefing_with_dedup_retry(
            prompt,
            all_candidates,
            recent_dedup_history,
            lambda p: generate_with_openai_compat(p, openai_key, openai_base, openai_model),
        )
    else:
        print("WARN: No LLM API key set; using RSS fallback.")
        briefing = generate_rss_fallback(
            today, keyword, global_candidates, china_candidates
        )

    if dry_run:
        print("\n--- DRY RUN OUTPUT ---\n")
        print(briefing)
        extracted = extract_sent_records(briefing, all_candidates, today)
        print(f"\n--- DRY RUN EXTRACTED HISTORY ({len(extracted)} items) ---")
        print(json.dumps(extracted, ensure_ascii=False, indent=2))
        rendered_poster = _generate_poster_safe(briefing, today, today_date)
        if rendered_poster:
            print(f"\n--- DRY RUN POSTER ---\n{rendered_poster}")
        return 0

    send_to_dingtalk(webhook_url, secret, keyword, briefing)

    sent_records = extract_sent_records(briefing, all_candidates, today)
    if sent_records:
        save_sent_history(history_path, history + sent_records, today_date)

    rendered_poster = _generate_poster_safe(briefing, today, today_date)
    if rendered_poster:
        rel_poster = f"posters/{rendered_poster.name}"
        _write_github_output("poster_path", rel_poster)
        direct_url = os.environ.get("POSTER_IMAGE_URL", "").strip()
        if direct_url:
            send_poster_to_dingtalk(webhook_url, secret, keyword, direct_url, today)
    return 0


if __name__ == "__main__":
    sys.exit(main())
