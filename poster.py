#!/usr/bin/env python3
"""
Daily Smart Sleep Briefing -> High-Resolution Summary Poster (PNG)

Zero external Python dependencies (Python 3 standard library + headless Chrome).
Features:
  - Parses the generated 5-item DingTalk Markdown briefing (3 Global + 2 China + Trend Insight)
  - Renders a deep midnight-blue tech poster (1080px wide, 2x Retina DPR)
  - Two-pass headless Chrome measurement so poster height fits content pixel-perfectly
  - Auto-prunes old poster PNGs in posters/ beyond retention window
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import html
import json
import os
import re
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any

POSTER_CSS_WIDTH = 540  # Rendered at 2x DPR -> 1080px crisp PNG
POSTER_RETENTION_DAYS = 30
WEEKDAYS_ZH = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")

SVG_MOON = """<svg viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
  <path d="M20.354 15.354A9 9 0 018.646 3.646 9.003 9.003 0 0012 21a9.003 9.003 0 008.354-5.646z" fill="url(#moonGrad)" stroke="#F6D78B" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>
  <circle cx="17.5" cy="6.5" r="1.1" fill="#FDE68A"/>
  <circle cx="20.5" cy="9.5" r="0.7" fill="#93C5FD"/>
  <defs><linearGradient id="moonGrad" x1="4" y1="4" x2="20" y2="20" gradientUnits="userSpaceOnUse"><stop stop-color="#FDE68A"/><stop offset="1" stop-color="#D4AF37"/></linearGradient></defs>
</svg>"""

SVG_GLOBE = """<svg viewBox="0 0 20 20" fill="none" xmlns="http://www.w3.org/2000/svg">
  <circle cx="10" cy="10" r="7.5" stroke="#60A5FA" stroke-width="1.5"/>
  <ellipse cx="10" cy="10" rx="3.4" ry="7.5" stroke="#60A5FA" stroke-width="1.3"/>
  <path d="M2.8 10h14.4M3.9 6.5h12.2M3.9 13.5h12.2" stroke="#60A5FA" stroke-width="1.2" stroke-linecap="round"/>
</svg>"""

SVG_CHINA = """<svg viewBox="0 0 20 20" fill="none" xmlns="http://www.w3.org/2000/svg">
  <rect x="2" y="3.5" width="16" height="13" rx="2.5" fill="rgba(245,158,11,0.18)" stroke="#F5B951" stroke-width="1.4"/>
  <path d="M7.2 6.8l.85 2.05 2.22.18-1.7 1.44.52 2.16-1.89-1.17-1.89 1.17.52-2.16-1.7-1.44 2.22-.18.85-2.05z" fill="#FCD34D"/>
  <circle cx="13.3" cy="7.2" r="0.85" fill="#FDE68A"/>
  <circle cx="14.6" cy="9.3" r="0.85" fill="#FDE68A"/>
  <circle cx="13.8" cy="11.6" r="0.85" fill="#FDE68A"/>
</svg>"""

SVG_SPARK = """<svg viewBox="0 0 20 20" fill="none" xmlns="http://www.w3.org/2000/svg">
  <path d="M10 2.5l1.75 4.75L16.5 9l-4.75 1.75L10 15.5l-1.75-4.75L3.5 9l4.75-1.75L10 2.5z" fill="#FCD34D" stroke="#F59E0B" stroke-width="1.1" stroke-linejoin="round"/>
  <circle cx="15.8" cy="15.2" r="1.2" fill="#93C5FD"/>
</svg>"""

TAG_STYLES: dict[str, tuple[str, str, str]] = {
    # keyword -> (label, bg, fg)
    "头部厂家": ("头部厂家", "rgba(59, 130, 246, 0.22)", "#93C5FD"),
    "行业动态": ("行业动态", "rgba(59, 130, 246, 0.22)", "#93C5FD"),
    "国内行业": ("国内行业", "rgba(245, 158, 11, 0.22)", "#FCD34D"),
    "创新产品": ("创新产品", "rgba(16, 185, 129, 0.20)", "#6EE7B7"),
    "产品资讯": ("产品资讯", "rgba(16, 185, 129, 0.20)", "#6EE7B7"),
    "国内创新": ("国内创新", "rgba(16, 185, 129, 0.20)", "#6EE7B7"),
    "核心专利": ("核心专利", "rgba(168, 85, 247, 0.22)", "#D8B4FE"),
    "专利前沿": ("专利前沿", "rgba(168, 85, 247, 0.22)", "#D8B4FE"),
    "国内专利": ("国内专利", "rgba(168, 85, 247, 0.22)", "#D8B4FE"),
    "行业趋势": ("行业趋势", "rgba(245, 158, 11, 0.22)", "#FCD34D"),
    "市场趋势": ("市场趋势", "rgba(245, 158, 11, 0.22)", "#FCD34D"),
}


def find_chrome_binary() -> str | None:
    custom = os.environ.get("CHROME_BIN", "").strip()
    if custom and Path(custom).exists():
        return custom
    candidates = [
        "/usr/bin/google-chrome",
        "/usr/bin/google-chrome-stable",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    ]
    for c in candidates:
        if Path(c).exists():
            return c
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            return found
    return None


def _strip_inline_md(text: str) -> str:
    cleaned = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    cleaned = re.sub(r"\*(.+?)\*", r"\1", cleaned)
    cleaned = re.sub(r"`(.+?)`", r"\1", cleaned)
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", cleaned)
    return cleaned.strip()


def _clean_tag_label(raw_tag: str) -> tuple[str, str]:
    """Split heading suffix like '🏢 头部厂家 · 战略合作' into (category_label, topic_label)."""
    # Remove leading emojis / decorative symbols
    cleaned = re.sub(r"^[\W_]+", "", raw_tag.strip(), flags=re.UNICODE)
    cleaned = re.sub(r"^[^\u4e00-\u9fffA-Za-z0-9]+", "", cleaned).strip()
    if "·" in cleaned:
        left, right = cleaned.split("·", 1)
        return left.strip(), right.strip()
    return cleaned.strip(), ""


def parse_briefing_markdown(briefing: str, today: str) -> dict[str, Any]:
    """Extract structured items and daily trend insight from the Markdown briefing."""
    china_marker = re.search(r"^###\s*.*中国国内", briefing, flags=re.MULTILINE)
    china_pos = china_marker.start() if china_marker else -1

    items: list[dict[str, str]] = []
    heading_matches = list(
        re.finditer(r"^#{3,4}\s*0?([1-9])\s*[｜|：:.\-—]\s*(.+)$", briefing, flags=re.MULTILINE)
    )

    for idx, match in enumerate(heading_matches):
        start = match.start()
        end = heading_matches[idx + 1].start() if idx + 1 < len(heading_matches) else len(briefing)
        sec = briefing[start:end]

        # Cut off trailing section dividers like '### 🇨🇳 中国国内' or '> 💡 **今日趋势小结**'
        stop_match = re.search(r"^(?:###\s|> 💡|\s*---\s*$)", sec[match.end() - start :], flags=re.MULTILINE)
        if stop_match:
            sec = sec[: (match.end() - start) + stop_match.start()]

        num_int = int(match.group(1))
        num_str = f"{num_int:02d}"
        cat_label, topic_label = _clean_tag_label(match.group(2))

        headline_m = re.search(r"^\*\*(.+?)\*\*", sec, flags=re.MULTILINE)
        headline = _strip_inline_md(headline_m.group(1)) if headline_m else ""

        meta_m = re.search(r"^📍\s*\*?(.+?)\*?\s*$", sec, flags=re.MULTILINE)
        meta = _strip_inline_md(meta_m.group(1)) if meta_m else ""

        source_m = re.search(r"🔗\s*\[查看原文\s*[·・]\s*([^\]]+)\]", sec)
        source = source_m.group(1).strip() if source_m else ""

        # Collect summary lines (non-empty lines excluding heading, headline, meta, link, dividers)
        summary_lines: list[str] = []
        for raw_line in sec.splitlines()[1:]:
            line = raw_line.strip()
            if not line or line == "---":
                continue
            if line.startswith("**") and line.endswith("**"):
                continue
            if line.startswith("📍") or line.startswith("🔗") or line.startswith("#") or line.startswith(">"):
                continue
            summary_lines.append(_strip_inline_md(line))
        summary = " ".join(summary_lines).strip()

        if china_pos >= 0:
            region = "china" if start >= china_pos else "global"
        else:
            region = "china" if (num_int >= 4 or meta.startswith("中国")) else "global"

        if headline:
            items.append(
                {
                    "num": num_str,
                    "region": region,
                    "cat_label": cat_label or ("国内动态" if region == "china" else "国际前沿"),
                    "topic_label": topic_label,
                    "headline": headline,
                    "meta": meta,
                    "summary": summary,
                    "source": source,
                }
            )

    # Extract trend insight blockquote
    trend_summary = ""
    insight_m = re.search(
        r">\s*💡\s*\*\*今日趋势小结\*\*([\s\S]+?)(?:\n\n(?!>)|\Z)",
        briefing,
    )
    if insight_m:
        quote_lines = []
        for ln in insight_m.group(1).splitlines():
            s = re.sub(r"^>\s*", "", ln).strip()
            if s:
                quote_lines.append(_strip_inline_md(s))
        trend_summary = " ".join(quote_lines).strip()

    try:
        d = dt.date.fromisoformat(today)
        date_display = d.strftime("%Y.%m.%d")
        weekday_zh = WEEKDAYS_ZH[d.weekday()]
    except ValueError:
        date_display = today
        weekday_zh = ""

    return {
        "today": today,
        "date_display": date_display,
        "weekday_zh": weekday_zh,
        "items": items[:5],
        "trend_summary": trend_summary,
    }


def _render_card_html(item: dict[str, str]) -> str:
    is_china = item["region"] == "china"
    accent_cls = "card-china" if is_china else "card-global"
    cat = item["cat_label"]
    label, bg, fg = TAG_STYLES.get(
        cat,
        (cat, "rgba(245, 158, 11, 0.20)" if is_china else "rgba(59, 130, 246, 0.22)", "#FCD34D" if is_china else "#93C5FD"),
    )
    topic_html = (
        f'<span class="topic-sep">·</span><span class="topic-text">{html.escape(item["topic_label"])}</span>'
        if item["topic_label"]
        else ""
    )
    meta_html = (
        f'<span class="card-meta">{html.escape(item["meta"])}</span>'
        if item["meta"]
        else ""
    )
    summary_html = (
        f'<p class="card-summary">{html.escape(item["summary"])}</p>'
        if item["summary"]
        else ""
    )
    source_html = (
        f'<div class="card-source">来源 · {html.escape(item["source"])}</div>'
        if item["source"]
        else ""
    )

    return f"""
    <article class="news-card {accent_cls}">
      <div class="card-top">
        <div class="card-left-tags">
          <span class="card-num">{html.escape(item["num"])}</span>
          <span class="cat-pill" style="background:{bg};color:{fg};">{html.escape(label)}</span>
          {topic_html}
        </div>
        {meta_html}
      </div>
      <h3 class="card-headline">{html.escape(item["headline"])}</h3>
      {summary_html}
      {source_html}
    </article>"""


def build_poster_html(parsed: dict[str, Any]) -> str:
    items = parsed["items"]
    global_items = [it for it in items if it["region"] == "global"]
    china_items = [it for it in items if it["region"] == "china"]

    sections_html_parts: list[str] = []
    if global_items:
        cards = "\n".join(_render_card_html(it) for it in global_items)
        sections_html_parts.append(
            f"""
            <section class="group-block">
              <div class="section-header section-global">
                <div class="section-title-wrap">
                  <span class="sec-icon">{SVG_GLOBE}</span>
                  <span class="sec-title">国际前沿</span>
                  <span class="sec-en">GLOBAL FRONTIER</span>
                </div>
                <div class="sec-line"></div>
              </div>
              <div class="cards-stack">{cards}</div>
            </section>"""
        )

    if china_items:
        cards = "\n".join(_render_card_html(it) for it in china_items)
        sections_html_parts.append(
            f"""
            <section class="group-block">
              <div class="section-header section-china">
                <div class="section-title-wrap">
                  <span class="sec-icon">{SVG_CHINA}</span>
                  <span class="sec-title">中国国内</span>
                  <span class="sec-en">CHINA DOMESTIC</span>
                </div>
                <div class="sec-line sec-line-gold"></div>
              </div>
              <div class="cards-stack">{cards}</div>
            </section>"""
        )

    insight_html = ""
    if parsed.get("trend_summary"):
        insight_html = f"""
        <section class="insight-box">
          <div class="insight-head">
            <span class="insight-icon">{SVG_SPARK}</span>
            <span class="insight-title">今日趋势小结</span>
            <span class="insight-en">DAILY INSIGHT</span>
          </div>
          <p class="insight-text">{html.escape(parsed["trend_summary"])}</p>
        </section>"""

    date_badge = html.escape(
        f"{parsed['date_display']} · {parsed['weekday_zh']}"
        if parsed["weekday_zh"]
        else parsed["date_display"]
    )
    g_cnt = len(global_items)
    c_cnt = len(china_items)
    total_cnt = len(items)

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>POSTER_READY</title>
<style>
  * {{
    box-sizing: border-box;
    margin: 0;
    padding: 0;
  }}
  html, body {{
    width: {POSTER_CSS_WIDTH}px;
    background: #060B18;
    font-family: "PingFang SC", "Noto Sans CJK SC", "Noto Sans SC", "Hiragino Sans GB", "Microsoft YaHei", -apple-system, BlinkMacSystemFont, sans-serif;
    color: #F8FAFC;
    -webkit-font-smoothing: antialiased;
    text-rendering: optimizeLegibility;
  }}
  #poster {{
    position: relative;
    width: {POSTER_CSS_WIDTH}px;
    padding: 28px 24px 30px;
    background:
      radial-gradient(420px 260px at 88% 4%, rgba(56, 130, 246, 0.26), transparent 68%),
      radial-gradient(360px 220px at 10% 8%, rgba(212, 175, 55, 0.16), transparent 65%),
      radial-gradient(400px 300px at 85% 92%, rgba(99, 102, 241, 0.14), transparent 70%),
      linear-gradient(175deg, #071026 0%, #0B1633 48%, #070E20 100%);
    overflow: hidden;
  }}
  /* Subtle starlight grid glow */
  #poster::before {{
    content: "";
    position: absolute;
    inset: 0;
    background-image:
      radial-gradient(rgba(255, 255, 255, 0.14) 1px, transparent 1px);
    background-size: 28px 28px;
    opacity: 0.14;
    pointer-events: none;
  }}
  .content-layer {{
    position: relative;
    z-index: 1;
  }}

  /* Header */
  .poster-header {{
    padding-bottom: 18px;
    margin-bottom: 18px;
    border-bottom: 1px solid rgba(148, 179, 255, 0.16);
  }}
  .top-bar {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 14px;
  }}
  .kicker {{
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 0.16em;
    color: #E7C77A;
    text-transform: uppercase;
  }}
  .date-pill {{
    font-size: 11px;
    font-weight: 600;
    color: #E2E8F0;
    background: rgba(30, 48, 92, 0.72);
    border: 1px solid rgba(148, 179, 255, 0.24);
    padding: 4px 10px;
    border-radius: 999px;
    letter-spacing: 0.03em;
  }}
  .title-row {{
    display: flex;
    align-items: center;
    gap: 12px;
    margin-bottom: 12px;
  }}
  .moon-badge {{
    width: 44px;
    height: 44px;
    flex-shrink: 0;
    border-radius: 13px;
    background: linear-gradient(145deg, rgba(30, 58, 138, 0.65), rgba(15, 23, 42, 0.9));
    border: 1px solid rgba(231, 199, 122, 0.42);
    box-shadow: 0 6px 18px rgba(0, 0, 0, 0.35), inset 0 1px 0 rgba(255, 255, 255, 0.12);
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 9px;
  }}
  .moon-badge svg {{
    width: 100%;
    height: 100%;
  }}
  .main-title {{
    font-size: 25px;
    font-weight: 800;
    line-height: 1.2;
    letter-spacing: 0.02em;
    color: #FFFFFF;
  }}
  .sub-caption {{
    font-size: 12px;
    color: #94A3B8;
    margin-top: 3px;
    letter-spacing: 0.02em;
  }}
  .stats-row {{
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }}
  .stat-chip {{
    font-size: 11px;
    font-weight: 600;
    padding: 4px 10px;
    border-radius: 8px;
    display: inline-flex;
    align-items: center;
    gap: 5px;
  }}
  .chip-total {{
    background: rgba(255, 255, 255, 0.08);
    border: 1px solid rgba(255, 255, 255, 0.14);
    color: #F1F5F9;
  }}
  .chip-global {{
    background: rgba(59, 130, 246, 0.16);
    border: 1px solid rgba(96, 165, 250, 0.32);
    color: #93C5FD;
  }}
  .chip-china {{
    background: rgba(245, 158, 11, 0.15);
    border: 1px solid rgba(245, 185, 81, 0.34);
    color: #FCD34D;
  }}

  /* Sections */
  .group-block {{
    margin-bottom: 18px;
  }}
  .section-header {{
    display: flex;
    align-items: center;
    gap: 10px;
    margin-bottom: 10px;
  }}
  .section-title-wrap {{
    display: inline-flex;
    align-items: center;
    gap: 7px;
    flex-shrink: 0;
  }}
  .sec-icon {{
    width: 18px;
    height: 18px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
  }}
  .sec-icon svg {{
    width: 18px;
    height: 18px;
  }}
  .sec-title {{
    font-size: 14px;
    font-weight: 700;
    color: #F8FAFC;
    letter-spacing: 0.04em;
  }}
  .sec-en {{
    font-size: 9.5px;
    font-weight: 600;
    letter-spacing: 0.12em;
    color: #64748B;
  }}
  .sec-line {{
    flex: 1;
    height: 1px;
    background: linear-gradient(90deg, rgba(96, 165, 250, 0.45), rgba(96, 165, 250, 0.03));
  }}
  .sec-line-gold {{
    background: linear-gradient(90deg, rgba(245, 185, 81, 0.50), rgba(245, 185, 81, 0.03));
  }}

  /* Cards */
  .cards-stack {{
    display: flex;
    flex-direction: column;
    gap: 10px;
  }}
  .news-card {{
    position: relative;
    background: linear-gradient(160deg, rgba(19, 32, 64, 0.88), rgba(12, 22, 46, 0.92));
    border: 1px solid rgba(148, 179, 255, 0.15);
    border-radius: 14px;
    padding: 13px 15px 12px 17px;
    box-shadow: 0 8px 20px rgba(2, 6, 23, 0.34);
    overflow: hidden;
  }}
  .news-card::before {{
    content: "";
    position: absolute;
    left: 0;
    top: 10px;
    bottom: 10px;
    width: 3.5px;
    border-radius: 0 4px 4px 0;
  }}
  .card-global::before {{
    background: linear-gradient(180deg, #60A5FA, #3B82F6);
  }}
  .card-china {{
    border-color: rgba(245, 185, 81, 0.22);
    background: linear-gradient(160deg, rgba(28, 34, 62, 0.88), rgba(14, 21, 44, 0.92));
  }}
  .card-china::before {{
    background: linear-gradient(180deg, #FCD34D, #F59E0B);
  }}
  .card-top {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    margin-bottom: 7px;
  }}
  .card-left-tags {{
    display: flex;
    align-items: center;
    gap: 6px;
    min-width: 0;
    flex-wrap: nowrap;
  }}
  .card-num {{
    font-size: 13px;
    font-weight: 800;
    font-variant-numeric: tabular-nums;
    color: #93C5FD;
    letter-spacing: 0.04em;
  }}
  .card-china .card-num {{
    color: #FCD34D;
  }}
  .cat-pill {{
    font-size: 10.5px;
    font-weight: 700;
    padding: 2px 7px;
    border-radius: 5px;
    white-space: nowrap;
  }}
  .topic-sep {{
    color: #475569;
    font-size: 11px;
  }}
  .topic-text {{
    font-size: 11px;
    font-weight: 600;
    color: #94A3B8;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }}
  .card-meta {{
    font-size: 10.5px;
    color: #7D93B8;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    max-width: 190px;
    flex-shrink: 1;
    text-align: right;
  }}
  .card-headline {{
    font-size: 15px;
    font-weight: 700;
    line-height: 1.42;
    color: #FFFFFF;
    margin-bottom: 6px;
  }}
  .card-summary {{
    font-size: 12.2px;
    line-height: 1.62;
    color: #CBD5E1;
    text-align: justify;
  }}
  .card-source {{
    margin-top: 7px;
    font-size: 10.5px;
    color: #64748B;
    letter-spacing: 0.02em;
  }}

  /* Insight Box */
  .insight-box {{
    margin-top: 4px;
    margin-bottom: 18px;
    padding: 14px 16px;
    border-radius: 14px;
    background: linear-gradient(135deg, rgba(212, 175, 55, 0.14) 0%, rgba(30, 58, 138, 0.24) 100%);
    border: 1px solid rgba(231, 199, 122, 0.36);
    box-shadow: 0 8px 22px rgba(2, 6, 23, 0.32);
  }}
  .insight-head {{
    display: flex;
    align-items: center;
    gap: 7px;
    margin-bottom: 7px;
  }}
  .insight-icon {{
    width: 16px;
    height: 16px;
    display: inline-flex;
  }}
  .insight-icon svg {{
    width: 16px;
    height: 16px;
  }}
  .insight-title {{
    font-size: 13px;
    font-weight: 700;
    color: #FDE68A;
    letter-spacing: 0.04em;
  }}
  .insight-en {{
    font-size: 9.5px;
    font-weight: 600;
    letter-spacing: 0.12em;
    color: rgba(253, 230, 138, 0.55);
  }}
  .insight-text {{
    font-size: 12.5px;
    line-height: 1.65;
    color: #F1F5F9;
    text-align: justify;
  }}

  /* Footer */
  .poster-footer {{
    padding-top: 14px;
    border-top: 1px solid rgba(148, 179, 255, 0.14);
    display: flex;
    align-items: center;
    justify-content: space-between;
    font-size: 10.5px;
    color: #64748B;
  }}
  .footer-brand {{
    color: #94A3B8;
    font-weight: 600;
  }}
</style>
</head>
<body>
  <div id="poster">
    <div class="content-layer">
      <header class="poster-header">
        <div class="top-bar">
          <span class="kicker">SMART SLEEP DAILY BRIEFING</span>
          <span class="date-pill">{date_badge}</span>
        </div>
        <div class="title-row">
          <div class="moon-badge">{SVG_MOON}</div>
          <div>
            <h1 class="main-title">全球智能睡眠每日简报</h1>
            <div class="sub-caption">头部厂家 · 创新产品 · 核心专利 · 行业趋势</div>
          </div>
        </div>
        <div class="stats-row">
          <span class="stat-chip chip-total">每日精选 {total_cnt} 条高价值情报</span>
          <span class="stat-chip chip-global">国际前沿 {g_cnt} 条</span>
          <span class="stat-chip chip-china">中国国内 {c_cnt} 条</span>
        </div>
      </header>

      {"".join(sections_html_parts)}

      {insight_html}

      <footer class="poster-footer">
        <span class="footer-brand">全球智能睡眠情报速递 · 每日 08:30</span>
        <span>原文链接请见上方文字简报</span>
      </footer>
    </div>
  </div>
  <script>
    (function () {{
      var el = document.getElementById("poster");
      var h = Math.ceil(el.getBoundingClientRect().height);
      document.title = "POSTER_HEIGHT=" + h;
    }})();
  </script>
</body>
</html>
"""


class _SimpleCDPClient:
    """Minimal RFC 6455 WebSocket client for local Chrome DevTools Protocol (stdlib only)."""

    def __init__(self, ws_url: str, timeout: float = 30.0) -> None:
        m = re.match(r"^ws://([^:/]+):(\d+)(/.*)$", ws_url)
        if not m:
            raise RuntimeError(f"Unsupported CDP WebSocket URL: {ws_url}")
        host, port_s, path = m.group(1), m.group(2), m.group(3)
        self.sock = socket.create_connection((host, int(port_s)), timeout=timeout)
        self.sock.settimeout(timeout)
        self._buf = bytearray()
        self._msg_id = 0

        ws_key = base64.b64encode(os.urandom(16)).decode("ascii")
        handshake = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port_s}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {ws_key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(handshake.encode("ascii"))
        while b"\r\n\r\n" not in self._buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("CDP WebSocket handshake closed unexpectedly")
            self._buf.extend(chunk)
        header_end = self._buf.index(b"\r\n\r\n")
        header_text = self._buf[:header_end].decode("latin1")
        del self._buf[: header_end + 4]
        expected_accept = base64.b64encode(
            hashlib.sha1((ws_key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()
        ).decode("ascii")
        if "101" not in header_text.splitlines()[0] or expected_accept not in header_text:
            raise RuntimeError(f"CDP WebSocket handshake failed: {header_text.splitlines()[0]}")

    def _recv_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(max(4096, n - len(self._buf)))
            if not chunk:
                raise RuntimeError("CDP WebSocket closed while reading")
            self._buf.extend(chunk)
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def _send_frame(self, payload: bytes, opcode: int = 0x1) -> None:
        mask = os.urandom(4)
        length = len(payload)
        header = bytearray([0x80 | opcode])
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask)
        masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def _recv_message(self) -> str:
        fragments: list[bytes] = []
        while True:
            b1, b2 = self._recv_exact(2)
            fin = (b1 & 0x80) != 0
            opcode = b1 & 0x0F
            masked = (b2 & 0x80) != 0
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._recv_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._recv_exact(8))[0]
            mask = self._recv_exact(4) if masked else b""
            data = self._recv_exact(length)
            if masked:
                data = bytes(b ^ mask[i & 3] for i, b in enumerate(data))
            if opcode == 0x8:
                raise RuntimeError("CDP WebSocket closed by Chrome")
            if opcode == 0x9:
                self._send_frame(data, opcode=0xA)
                continue
            if opcode in (0x0, 0x1, 0x2):
                fragments.append(data)
                if fin:
                    return b"".join(fragments).decode("utf-8")

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._msg_id += 1
        req_id = self._msg_id
        body = json.dumps({"id": req_id, "method": method, "params": params or {}}).encode("utf-8")
        self._send_frame(body, opcode=0x1)
        while True:
            msg = json.loads(self._recv_message())
            if msg.get("id") == req_id:
                if "error" in msg:
                    raise RuntimeError(f"CDP {method} error: {msg['error']}")
                return msg.get("result", {})

    def close(self) -> None:
        try:
            self.sock.close()
        except Exception:
            pass


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _render_via_cdp(chrome_bin: str, html_uri: str, output_path: Path, tmp_dir: str) -> int:
    port = _find_free_port()
    proc = subprocess.Popen(
        [
            chrome_bin,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--hide-scrollbars",
            f"--remote-debugging-port={port}",
            "--remote-allow-origins=*",
            f"--user-data-dir={tmp_dir}",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    cdp: _SimpleCDPClient | None = None
    try:
        ws_url = ""
        deadline = time.time() + 20.0
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=2) as resp:
                    targets = json.loads(resp.read().decode("utf-8"))
                for t in targets:
                    if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                        ws_url = str(t["webSocketDebuggerUrl"])
                        break
                if ws_url:
                    break
            except Exception:
                time.sleep(0.2)
        if not ws_url:
            raise RuntimeError("Timed out waiting for Chrome DevTools target")

        cdp = _SimpleCDPClient(ws_url, timeout=30.0)
        cdp.call("Page.enable")
        cdp.call(
            "Emulation.setDeviceMetricsOverride",
            {
                "width": POSTER_CSS_WIDTH,
                "height": 2400,
                "deviceScaleFactor": 2,
                "mobile": False,
            },
        )
        cdp.call("Page.navigate", {"url": html_uri})

        # Wait for page layout + fonts ready
        height = 1480
        for _ in range(40):
            res = cdp.call(
                "Runtime.evaluate",
                {
                    "expression": (
                        "(() => { const el = document.getElementById('poster'); "
                        "if (!el || document.readyState !== 'complete') return 0; "
                        "return Math.ceil(el.getBoundingClientRect().height); })()"
                    ),
                    "returnByValue": True,
                },
            )
            val = int(res.get("result", {}).get("value") or 0)
            if val > 0:
                height = max(600, min(val, 4000))
                break
            time.sleep(0.15)

        # Wait briefly for webfonts/system fonts to finish painting
        cdp.call(
            "Runtime.evaluate",
            {"expression": "document.fonts ? document.fonts.ready.then(() => true) : true", "awaitPromise": True},
        )
        res_final = cdp.call(
            "Runtime.evaluate",
            {
                "expression": "Math.ceil(document.getElementById('poster').getBoundingClientRect().height)",
                "returnByValue": True,
            },
        )
        final_val = int(res_final.get("result", {}).get("value") or 0)
        if final_val > 0:
            height = max(600, min(final_val, 4000))

        cdp.call(
            "Emulation.setDeviceMetricsOverride",
            {
                "width": POSTER_CSS_WIDTH,
                "height": height,
                "deviceScaleFactor": 2,
                "mobile": False,
            },
        )
        shot = cdp.call(
            "Page.captureScreenshot",
            {
                "format": "png",
                "captureBeyondViewport": True,
                "clip": {
                    "x": 0,
                    "y": 0,
                    "width": POSTER_CSS_WIDTH,
                    "height": height,
                    "scale": 1,
                },
            },
        )
        png_bytes = base64.b64decode(shot["data"])
        tmp_out = output_path.with_name(f".{output_path.name}.tmp")
        tmp_out.write_bytes(png_bytes)
        os.replace(tmp_out, output_path)
        return height
    finally:
        if cdp is not None:
            cdp.close()
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except Exception:
            try:
                proc.terminate()
            except Exception:
                pass
        try:
            proc.wait(timeout=5)
        except Exception:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            try:
                proc.wait(timeout=3)
            except Exception:
                pass


def render_briefing_poster(
    briefing_markdown: str,
    today: str,
    output_path: Path,
) -> Path | None:
    """Render today's briefing Markdown to a crisp 2x PNG poster via headless Chrome CDP."""
    chrome_bin = find_chrome_binary()
    if not chrome_bin:
        print("WARN: No Chrome/Chromium binary found; skipping poster rendering.", file=sys.stderr)
        return None

    parsed = parse_briefing_markdown(briefing_markdown, today)
    if not parsed["items"]:
        print("WARN: No items parsed from briefing; skipping poster rendering.", file=sys.stderr)
        return None
    g_cnt = sum(1 for it in parsed["items"] if it["region"] == "global")
    c_cnt = sum(1 for it in parsed["items"] if it["region"] == "china")
    print(
        f"INFO: Parsed {len(parsed['items'])} item(s) for poster (global={g_cnt}, china={c_cnt})."
    )
    if len(parsed["items"]) < 5:
        print(
            f"WARN: Expected 5 items for poster but parsed {len(parsed['items'])}.",
            file=sys.stderr,
        )

    poster_html = build_poster_html(parsed)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    tmp = tempfile.mkdtemp(prefix="sleep_poster_")
    try:
        tmp_path = Path(tmp)
        html_file = tmp_path / "poster.html"
        html_file.write_text(poster_html, encoding="utf-8")
        html_uri = html_file.resolve().as_uri()
        height = _render_via_cdp(chrome_bin, html_uri, output_path, str(tmp_path / "chrome_cdp"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if not output_path.exists() or output_path.stat().st_size == 0:
        print(f"WARN: Poster screenshot failed to produce {output_path}.", file=sys.stderr)
        return None

    size_kb = output_path.stat().st_size / 1024
    print(
        f"OK: Rendered briefing poster ({POSTER_CSS_WIDTH * 2}x{height * 2}px, {size_kb:.1f} KB) -> {output_path}"
    )
    return output_path


def prune_old_posters(posters_dir: Path, today_date: dt.date, retention_days: int = POSTER_RETENTION_DAYS) -> int:
    """Remove old briefing-YYYY-MM-DD.png files older than retention_days."""
    if not posters_dir.exists():
        return 0
    cutoff = today_date - dt.timedelta(days=retention_days)
    removed = 0
    for png in posters_dir.glob("briefing-*.png"):
        m = re.match(r"briefing-(\d{4}-\d{2}-\d{2})\.png$", png.name)
        if not m:
            continue
        try:
            d = dt.date.fromisoformat(m.group(1))
        except ValueError:
            continue
        if d < cutoff:
            png.unlink(missing_ok=True)
            removed += 1
    if removed:
        print(f"INFO: Pruned {removed} old poster(s) older than {retention_days} days.")
    return removed
