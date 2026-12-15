#!/usr/bin/env python3
"""
Global Smart Sleep Daily Briefing -> DingTalk Bot (Cloud / GitHub Actions Edition)

Zero external dependencies (Python 3 standard library only).
Features:
  - 10 global multi-region RSS feeds (US/EU, China, Japan/Korea, patents, FDA, startups, clinical)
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
from typing import Any

USER_AGENT = (
    "Mozilla/5.0 (compatible; SmartSleepBriefingBot/2.0; +https://github.com)"
)
MAX_CHUNK_BYTES = 16000
HISTORY_RETENTION_DAYS = 45
HISTORY_DEDUP_DAYS = 30
HISTORY_MAX_ITEMS = 300
PROMPT_HISTORY_DAYS = 14
PROMPT_CANDIDATE_LIMIT = 40

DEFAULT_HISTORY_PATH = Path(__file__).resolve().with_name("data") / "sent_history.json"

# 10 diversified global RSS feeds covering leaders, products, sensors, patents, FDA, startups, China & JP/KR
RSS_FEEDS = [
    (
        "Global Sleep Leaders",
        "https://news.google.com/rss/search?q=(%22Eight+Sleep%22+OR+%22Oura+Ring%22+OR+%22Sleep+Number%22+OR+%22Withings%22+OR+%22ResMed%22+OR+%22Whoop%22+OR+%22Garmin%22)+sleep+when:14d&hl=en-US&gl=US&ceid=US:en",
    ),
    (
        "Smart Beds & Sleep Wearables",
        "https://news.google.com/rss/search?q=(%22smart+mattress%22+OR+%22smart+bed%22+OR+%22sleep+tech%22+OR+%22sleep+wearable%22+OR+%22sleep+tracker%22+OR+%22sleepbuds%22)+when:14d&hl=en-US&gl=US&ceid=US:en",
    ),
    (
        "Sleep Sensors, Radar & EEG AI",
        "https://news.google.com/rss/search?q=(%22sleep+sensor%22+OR+%22sleep+monitoring%22+OR+%22contactless+sleep%22+OR+%22radar+sleep%22+OR+%22EEG+sleep%22+OR+%22sleep+staging%22+AI)+when:30d&hl=en-US&gl=US&ceid=US:en",
    ),
    (
        "Patents & FDA Clearance",
        "https://news.google.com/rss/search?q=(%22sleep+patent%22+OR+%22smart+mattress+patent%22+OR+%22sleep+apnea%22+FDA+OR+%22insomnia%22+FDA+OR+%22sleep+therapy%22+clearance)+when:30d&hl=en-US&gl=US&ceid=US:en",
    ),
    (
        "Sleep Startups & Funding",
        "https://news.google.com/rss/search?q=(%22sleep+tech%22+OR+%22sleep+startup%22+OR+%22smart+mattress%22+OR+%22sleep+apnea%22)+(funding+OR+raises+OR+launch+OR+unveils+OR+acquisition)+when:30d&hl=en-US&gl=US&ceid=US:en",
    ),
    (
        "China Smart Sleep Industry",
        "https://news.google.com/rss/search?q=(%22%E6%99%BA%E8%83%BD%E7%9D%A1%E7%9C%A0%22+OR+%22%E6%99%BA%E8%83%BD%E5%BA%8A%E5%9E%AB%22+OR+%22%E6%99%BA%E8%83%BD%E5%BA%8A%22+OR+%22%E5%8A%A9%E7%9C%A0%E7%A7%91%E6%8A%80%22+OR+%22%E7%9D%A1%E7%9C%A0%E7%9B%91%E6%B5%8B%22)+when:30d&hl=zh-CN&gl=CN&ceid=CN:zh-Hans",
    ),
    (
        "China Leading Sleep Brands",
        "https://news.google.com/rss/search?q=(%22%E6%85%95%E6%80%9D%22+OR+%22%E5%96%9C%E4%B8%B4%E9%97%A8%22+OR+%22%E8%88%92%E7%A6%8F%E5%BE%B7%22+OR+%22%E6%A2%A6%E7%99%BE%E5%90%88%22+OR+%22%E9%A1%BE%E5%AE%B6%22+OR+%22%E5%8D%8E%E4%B8%BA%22+OR+%22%E5%B0%8F%E7%B1%B3%22)+(%22%E6%99%BA%E8%83%BD%E5%BA%8A%22+OR+%22%E6%99%BA%E8%83%BD%E5%BA%8A%E5%9E%AB%22+OR+%22%E7%9D%A1%E7%9C%A0%E7%9B%91%E6%B5%8B%22+OR+%22%E5%8A%A9%E7%9C%A0%22)+when:30d&hl=zh-CN&gl=CN&ceid=CN:zh-Hans",
    ),
    (
        "China Sleep Patents & Clinical",
        "https://news.google.com/rss/search?q=(%22%E6%99%BA%E8%83%BD%E5%BA%8A%22+OR+%22%E6%99%BA%E8%83%BD%E5%BA%8A%E5%9E%AB%22+OR+%22%E7%9D%A1%E7%9C%A0%E7%9B%91%E6%B5%8B%22+OR+%22%E5%8A%A9%E7%9C%A0%22)+(%22%E4%B8%93%E5%88%A9%22+OR+%22%E4%B8%B4%E5%BA%8A%22+OR+%22%E5%8C%BB%E7%96%97%E5%99%A8%E6%A2%B0%22+OR+%22%E6%A0%87%E5%87%86%22)+when:30d&hl=zh-CN&gl=CN&ceid=CN:zh-Hans",
    ),
    (
        "Japan & Korea Sleep Tech",
        "https://news.google.com/rss/search?q=(%22Paramount+Bed%22+OR+%22%E3%83%91%E3%83%A9%E3%83%9E%E3%82%A6%E3%83%B3%E3%83%88%E3%83%99%E3%83%83%E3%83%89%22+OR+%22%E3%82%B9%E3%83%AA%E3%83%BC%E3%83%97%E3%83%86%E3%83%83%E3%82%AF%22+OR+(%22Samsung%22+%22sleep+apnea%22)+OR+(%22sleep+tech%22+(Japan+OR+Korea)))+when:30d&hl=en-US&gl=US&ceid=US:en",
    ),
    (
        "Sleep Science & Market Trends",
        "https://news.google.com/rss/search?q=(%22sleep+technology%22+market+OR+%22sleep+apnea%22+study+OR+%22circadian%22+wearable+OR+%22sleep+innovation%22)+when:21d&hl=en-US&gl=US&ceid=US:en",
    ),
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


def fetch_rss_items(limit_per_feed: int = 12) -> list[dict[str, Any]]:
    raw_items: list[dict[str, Any]] = []

    for category, feed_url in RSS_FEEDS:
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
            raw_items.append(
                {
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

    print(
        f"INFO: Fetched {len(raw_items)} raw RSS items across {len(RSS_FEEDS)} feeds -> {len(deduped)} unique stories."
    )
    return deduped


def select_fresh_candidates(
    all_items: list[dict[str, Any]],
    history: list[dict[str, str]],
    today_date: dt.date,
    max_candidates: int = PROMPT_CANDIDATE_LIMIT,
) -> list[dict[str, Any]]:
    """Filter out already-sent stories (30d window) and balance fresh items across categories."""
    recent_30d = filter_history_by_days(history, today_date, HISTORY_DEDUP_DAYS)
    unseen = [it for it in all_items if not matches_any_history(it, recent_30d)]
    print(
        f"INFO: After 30-day cross-day dedup ({len(recent_30d)} historical items): {len(unseen)} brand-new unseen candidates."
    )

    pool = unseen
    if len(pool) < 5:
        # Graceful fallback if the entire industry had <5 unseen stories in 30 days:
        # relax to 7-day exclusion so the daily push still succeeds without repeating this week's items.
        recent_7d = filter_history_by_days(history, today_date, 7)
        relaxed = [
            it
            for it in all_items
            if it not in pool and not matches_any_history(it, recent_7d)
        ]
        pool = pool + relaxed
        print(
            f"WARN: Fewer than 5 unseen candidates in 30d window; relaxed to 7d window -> {len(pool)} candidates."
        )

    # Round-robin across categories (each already newest-first) to guarantee global + topic diversity
    by_category: dict[str, list[dict[str, Any]]] = {}
    for it in pool:
        by_category.setdefault(it["category"], []).append(it)

    selected: list[dict[str, Any]] = []
    cat_order = [cat for cat, _ in RSS_FEEDS if cat in by_category]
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

    # Re-sort final shortlist newest-first so the LLM prioritizes freshest stories
    selected.sort(key=lambda x: x["pub_ts"], reverse=True)
    return selected


def build_prompt(
    today: str,
    keyword: str,
    rss_items: list[dict[str, Any]],
    recent_history: list[dict[str, str]],
) -> str:
    candidate_lines = []
    for idx, it in enumerate(rss_items[:PROMPT_CANDIDATE_LIMIT], start=1):
        candidate_lines.append(
            f"{idx}. [{it['category']}] {it['title']} | Source: {it['source']} | Date: {it['pub_date']} | URL: {it['link']}"
        )
    candidates_block = (
        "\n".join(candidate_lines)
        if candidate_lines
        else "(暂无预抓取条目，请通过实时搜索获取)"
    )

    if recent_history:
        hist_lines = []
        for rec in recent_history[-40:]:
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
        f"> 📡 {keyword} ｜ 每日精选 **5** 条高价值情报"
        if keyword
        else "> 📡 全球智能睡眠前沿情报 ｜ 每日精选 **5** 条"
    )

    return f"""你是全球智能睡眠（Smart Sleep / Sleep Tech）行业情报分析师。请结合下方**今日全新未推送过的候选资讯列表**（以及如有实时搜索能力时的最新动态），精选 **正好 5 条** 与近期已推送内容**完全不同**的全球智能睡眠高价值动态，直接输出适用于钉钉 Markdown 渲染的精美简报。

今日日期：{today}

严格去重与筛选要求：
1. **每日内容绝不重复**：严禁选取与下方「最近已推送主题」相同的事件、同一产品的同一则发布/融资/评测新闻或同一项专利；若使用实时搜索，同样必须避开已推送主题。
2. **当日 5 条彼此独立**：今天的 5 条动态必须对应 **5 个不同事件/不同厂商或机构**，严禁 2 条写同一件事。
3. **优先最新与全球多元**：优先选择发布日期最接近 {today} 的最新资讯，并覆盖欧美、中国、日韩等全球视角，尽量均衡涵盖以下 4 类维度：
   - 🏢 头部厂家（Eight Sleep、Oura、Sleep Number、ResMed、Withings、Paramount Bed、Samsung、Apple、华为、小米、慕思、喜临门、舒福德、梦百合等合作、融资、战略或临床进展）
   - ✨ 创新产品（智能控温/自适应床垫、智能床、智能戒指、无感雷达/压电监测、脑电 EEG/神经调控助眠头带等）
   - 📜 核心专利（智能睡眠传感器、AI 算法、温控或床体结构相关专利动态）
   - 📈 行业趋势（FDA/医疗器械审批、临床研究、权威市场报告或展会亮点）
4. **相关性过滤**：剔除与智能睡眠硬件、传感器、AI 算法、专利、医疗器械审批或睡眠科技企业无关的纯消费比价软文、通用减肥药指南或泛养生文章。
5. **链接必须真实可核验**：优先直接原样使用候选列表中的真实 URL，绝不编造链接或专利号。
6. 全部整理为流畅的简体中文，保留品牌名、产品型号及专利号原文。

钉钉排版规范（严格遵守，不要输出任何额外解释或代码块包裹）：
- 严禁使用嵌套圆点列表，每个模块之间必须用空行和 `---` 分割；
- 每条核心看点控制在 1–2 句话（60–90 字），精炼直击重点；
- 每条只放 1 个干净链接：`🔗 [查看原文 · 媒体名](真实链接)`。

严格套用以下输出模板：

### 🌙 全球智能睡眠每日简报 · {today}

{keyword_line}

---

#### 01｜🏢 头部厂家 · 简短主题标签
**一句话新闻主标题**

📍 *国家/地区 · 涉及厂家*

1–2 句精炼中文摘要，说明产品亮点、技术/专利创新点或行业意义。

🔗 [查看原文 · 媒体名](真实URL)

---
（依次输出 01 至 05，图标按类型选用 🏢 头部厂家 / ✨ 创新产品 / 📜 核心专利 / 📈 行业趋势）

> 💡 **今日趋势小结**
>
> 用 1–2 句话提炼当日 5 条情报反映的核心行业方向。

最近 {PROMPT_HISTORY_DAYS} 天已推送主题（严禁重复）：
{history_block}

今日全新候选资讯列表（已按发布时间从新到旧排序并排除历史已发条目）：
{candidates_block}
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
    today: str, keyword: str, rss_items: list[dict[str, Any]]
) -> str:
    """Fallback formatter when no LLM API key is configured."""
    keyword_line = (
        f"> 📡 {keyword} ｜ 每日精选 **5** 条（RSS 速递模式）"
        if keyword
        else "> 📡 全球智能睡眠前沿情报 ｜ 每日精选 **5** 条"
    )
    lines = [
        f"### 🌙 全球智能睡眠每日简报 · {today}",
        "",
        keyword_line,
        "",
        "---",
        "",
    ]
    selected = rss_items[:5]
    icons = ["🏢 行业动态", "✨ 产品资讯", "📜 专利前沿", "📈 市场趋势", "🌍 全球动态"]
    for idx, item in enumerate(selected, start=1):
        tag = icons[(idx - 1) % len(icons)]
        lines.extend(
            [
                f"#### 0{idx}｜{tag}",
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

    # Split briefing by item headings (#### 01 ... #### 05) to pair each headline with its URL
    sections = re.split(r"(?=^####\s*0?[1-9])", briefing, flags=re.MULTILINE)
    for sec in sections:
        if not re.match(r"^####\s*0?[1-9]", sec.strip()):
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

    all_rss_items = fetch_rss_items(limit_per_feed=12)
    fresh_candidates = select_fresh_candidates(all_rss_items, history, today_date)
    prompt = build_prompt(today, keyword, fresh_candidates, recent_prompt_history)

    deepseek_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    deepseek_model = os.environ.get("DEEPSEEK_MODEL", "").strip() or "deepseek-chat"
    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    gemini_model = os.environ.get("GEMINI_MODEL", "").strip() or "gemini-2.5-flash"
    openai_key = os.environ.get("OPENAI_API_KEY", "").strip()
    openai_base = os.environ.get("OPENAI_BASE_URL", "").strip() or "https://api.openai.com/v1"
    openai_model = os.environ.get("OPENAI_MODEL", "").strip() or "gpt-4o-mini"

    briefing = ""
    if deepseek_key:
        briefing = generate_with_openai_compat(
            prompt, deepseek_key, "https://api.deepseek.com/v1", deepseek_model
        )
    elif gemini_key:
        briefing = generate_with_gemini(prompt, gemini_key, gemini_model)
    elif openai_key:
        briefing = generate_with_openai_compat(
            prompt, openai_key, openai_base, openai_model
        )
    else:
        print("WARN: No LLM API key set; using RSS fallback.")
        briefing = generate_rss_fallback(today, keyword, fresh_candidates)

    if dry_run:
        print("\n--- DRY RUN OUTPUT ---\n")
        print(briefing)
        extracted = extract_sent_records(briefing, fresh_candidates, today)
        print(f"\n--- DRY RUN EXTRACTED HISTORY ({len(extracted)} items) ---")
        print(json.dumps(extracted, ensure_ascii=False, indent=2))
        return 0

    send_to_dingtalk(webhook_url, secret, keyword, briefing)

    sent_records = extract_sent_records(briefing, fresh_candidates, today)
    if sent_records:
        save_sent_history(history_path, history + sent_records, today_date)
    return 0


if __name__ == "__main__":
    sys.exit(main())
