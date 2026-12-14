#!/usr/bin/env python3
"""
Global Smart Sleep Daily Briefing -> DingTalk Bot (Cloud / GitHub Actions Edition)

Zero external dependencies (Python 3 standard library only).
Supports:
  1. Gemini API (free tier via Google AI Studio, with live Google Search Grounding)
  2. Any OpenAI-compatible API (DeepSeek / SiliconFlow / Qwen / OpenAI / OpenRouter)
  3. Zero-key fallback using live global Google News RSS feeds
"""

from __future__ import annotations

import base64
import datetime as dt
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
from pathlib import Path
from typing import Any

USER_AGENT = (
    "Mozilla/5.0 (compatible; SmartSleepBriefingBot/1.0; +https://github.com)"
)
MAX_CHUNK_BYTES = 16000

# Multi-region global RSS feeds covering manufacturers, products, patents, and Asia/China
RSS_FEEDS = [
    (
        "Global Sleep Tech & Manufacturers",
        "https://news.google.com/rss/search?q=(%22smart+sleep%22+OR+%22sleep+tech%22+OR+%22Eight+Sleep%22+OR+%22Oura+Ring%22+OR+%22Sleep+Number%22+OR+%22Withings%22+OR+%22ResMed%22)+when:14d&hl=en-US&gl=US&ceid=US:en",
    ),
    (
        "Smart Sleep Patents & Sensors",
        "https://news.google.com/rss/search?q=(%22sleep+patent%22+OR+%22smart+mattress+patent%22+OR+%22sleep+monitoring+sensor%22+OR+%22sleep+apnea+FDA%22)+when:30d&hl=en-US&gl=US&ceid=US:en",
    ),
    (
        "China Smart Sleep Industry",
        "https://news.google.com/rss/search?q=(%E6%99%BA%E8%83%BD%E7%9D%A1%E7%9C%A0+OR+%E6%99%BA%E8%83%BD%E5%BA%8A%E5%9E%AB+OR+%E6%99%BA%E8%83%BD%E5%BA%8A+%E4%B8%93%E5%88%A9+OR+%E6%85%95%E6%80%9D+%E5%96%9C%E4%B8%B4%E9%97%A8+%E8%88%92%E7%A6%8F%E5%BE%B7)+when:30d&hl=zh-CN&gl=CN&ceid=CN:zh-Hans",
    ),
    (
        "Japan & Global Sleep Startups",
        "https://news.google.com/rss/search?q=(%22Paramount+Bed%22+OR+%22Somnee%22+OR+%22Elemind%22+OR+%22smart+mattress%22+launch+OR+funding)+when:30d&hl=en-US&gl=US&ceid=US:en",
    ),
]


def beijing_today_str() -> str:
    tz = dt.timezone(dt.timedelta(hours=8))
    return dt.datetime.now(tz).strftime("%Y-%m-%d")


def http_json_post(
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str] | None = None,
    timeout: int = 60,
) -> dict[str, Any]:
    req_headers = {
        "Content-Type": "application/json; charset=utf-8",
        "User-Agent": USER_AGENT,
    }
    if headers:
        req_headers.update(headers)
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=req_headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
    return json.loads(raw)


def fetch_rss_items(limit_per_feed: int = 8) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    seen_titles: set[str] = set()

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
            norm = title.lower()
            if norm in seen_titles:
                continue
            seen_titles.add(norm)
            items.append(
                {
                    "category": category,
                    "title": title,
                    "source": source,
                    "pub_date": pub_date,
                    "link": link,
                }
            )
            count += 1
            if count >= limit_per_feed:
                break

    print(f"INFO: Collected {len(items)} candidate global RSS items.")
    return items


def build_prompt(today: str, keyword: str, rss_items: list[dict[str, str]]) -> str:
    candidate_lines = []
    for idx, it in enumerate(rss_items[:32], start=1):
        candidate_lines.append(
            f"{idx}. [{it['category']}] {it['title']} | Source: {it['source']} | Date: {it['pub_date']} | URL: {it['link']}"
        )
    candidates_block = "\n".join(candidate_lines) if candidate_lines else "(暂无预抓取条目，请通过实时搜索获取)"

    keyword_line = (
        f"> 📡 {keyword} ｜ 每日精选 **5** 条高价值情报"
        if keyword
        else "> 📡 全球智能睡眠前沿情报 ｜ 每日精选 **5** 条"
    )

    return f"""你是全球智能睡眠（Smart Sleep / Sleep Tech）行业情报分析师。请结合实时全球信息与下方最新候选新闻，精选 **正好 5 条** 最具价值的全球智能睡眠动态，直接输出适用于钉钉 Markdown 渲染的精美简报。

今日日期：{today}

筛选要求：
1. 覆盖全球视角（欧美、中国、日韩等），尽量均衡涵盖以下 4 类维度：
   - 🏢 头部厂家（Eight Sleep、Oura、Sleep Number、ResMed、Withings、Paramount Bed、Apple、华为、慕思、喜临门、舒福德、梦百合等合作、融资、战略或临床进展）
   - ✨ 创新产品（智能控温/自适应床垫、智能床、智能戒指、无感雷达/压电监测、脑电 EEG/神经调控助眠头带等）
   - 📜 核心专利（智能睡眠传感器、AI 算法、温控或床体结构相关专利动态）
   - 📈 行业趋势（FDA/医疗器械审批、临床研究、权威市场报告或展会亮点）
2. 所有新闻、厂家、数据与 URL 必须真实可核验，优先直接使用候选列表中的真实链接，绝不编造链接或专利号。
3. 全部整理为流畅的简体中文，保留品牌名、产品型号及专利号原文。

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

最新全球候选资讯列表：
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
        "generationConfig": {"temperature": 0.3},
    }

    # Try with live Google Search Grounding first; fall back to RSS-only prompt if unsupported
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
        "temperature": 0.3,
        "messages": [
            {
                "role": "system",
                "content": "你是严谨的全球智能睡眠行业分析师，擅长用精炼美观的钉钉 Markdown 输出每日简报。",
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
    today: str, keyword: str, rss_items: list[dict[str, str]]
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
            "> 当前为免 API Key 的 RSS 速递模式；在 GitHub Secrets 中配置免费的 `GEMINI_API_KEY` 后，将自动启用 AI 中文深度翻译与专利摘要。",
        ]
    )
    return "\n".join(lines).strip()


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

    today = beijing_today_str()
    rss_items = fetch_rss_items(limit_per_feed=8)
    prompt = build_prompt(today, keyword, rss_items)

    deepseek_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    deepseek_model = os.environ.get("DEEPSEEK_MODEL", "deepseek-chat").strip()
    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    gemini_model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash").strip()
    openai_key = os.environ.get("OPENAI_API_KEY", "").strip()
    openai_base = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").strip()
    openai_model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini").strip()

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
        briefing = generate_rss_fallback(today, keyword, rss_items)

    if dry_run:
        print("\n--- DRY RUN OUTPUT ---\n")
        print(briefing)
        return 0

    send_to_dingtalk(webhook_url, secret, keyword, briefing)
    return 0


if __name__ == "__main__":
    sys.exit(main())
