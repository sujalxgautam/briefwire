import hashlib
import html
import json
import os
import re
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import feedparser
import requests
from bs4 import BeautifulSoup

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "feeds.json"
SEEN_PATH = BASE_DIR / "seen.json"
ENV_PATH = BASE_DIR / ".env"
DIGEST_DIR = BASE_DIR / "digests"

HEADERS = {"User-Agent": "PersonalNewsBrief/3.1 (+github-portfolio)"}

STOPWORDS = {
    "the", "a", "an", "and", "or", "in", "on", "at", "to", "for", "of", "with",
    "by", "from", "as", "is", "are", "was", "were", "be", "been", "being", "that",
    "this", "it", "its", "over", "into", "after", "amid", "says", "said", "new",
    "how", "why", "what", "who", "will", "more", "than", "about", "out", "up",
}

CATEGORY_ICONS = {
    "World": "🌍",
    "Nepal": "🇳🇵",
    "AI & Tech": "🤖",
    "Cybersecurity": "🔒",
    "Business": "💼",
}


def load_env(path: Path) -> dict[str, str]:
    env_vars: dict[str, str] = {}
    if not path.exists():
        return env_vars
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        env_vars[key.strip()] = val.strip().strip('"').strip("'")
    return env_vars


def clean_text(raw: str, max_len: int = 360) -> str:
    text = re.sub(r"<[^>]+>", " ", raw or "")
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_len:
        return text[: max_len - 3].rstrip() + "..."
    return text


def strip_html(text: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", text)).strip()


def tokenize(title: str) -> set[str]:
    words = re.findall(r"[a-z0-9]{3,}", title.lower())
    return {w for w in words if w not in STOPWORDS}


def similarity(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def item_key(entry: dict, fallback_url: str) -> str:
    raw_id = entry.get("id") or entry.get("guid") or entry.get("link") or fallback_url or entry.get("title", "")
    return hashlib.sha256(str(raw_id).encode("utf-8")).hexdigest()


def parse_age(entry: dict) -> str:
    raw_date = entry.get("published") or entry.get("updated") or ""
    if not raw_date:
        return ""
    try:
        dt = parsedate_to_datetime(raw_date)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        hours = int((datetime.now(timezone.utc) - dt).total_seconds() // 3600)
        if hours < 1:
            return "just now"
        if hours < 24:
            return f"{hours}h ago"
        return f"{hours // 24}d ago"
    except Exception:
        return ""


def load_seen(path: Path) -> set[str]:
    if not path.exists():
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return set(str(x) for x in data)
    except Exception:
        pass
    return set()


def save_seen(path: Path, seen: set[str]) -> None:
    path.write_text(json.dumps(sorted(seen)[-3000:], indent=2), encoding="utf-8")


def fetch_excerpt(url: str, fallback: str, timeout_sec: int = 8) -> tuple[str, bool]:
    try:
        resp = requests.get(url, timeout=timeout_sec, headers=HEADERS)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        meta = soup.find("meta", attrs={"property": "og:description"}) or soup.find("meta", attrs={"name": "description"})
        if meta and meta.get("content") and len(meta["content"].strip()) >= 80:
            return clean_text(meta["content"], 320), False
        for tag in soup(["script", "style", "nav", "header", "footer", "aside"]):
            tag.decompose()
        for p in soup.find_all("p"):
            txt = clean_text(p.get_text(" ", strip=True), 320)
            if len(txt) >= 90:
                return txt, False
    except Exception:
        pass
    return clean_text(fallback, 280), True


def collect_items(cfg: dict, seen: set[str]) -> tuple[list[dict], set[str], int, int]:
    max_per_feed = int(cfg.get("max_items_per_feed", 3))
    max_total = int(cfg.get("max_total_items", 16))
    timeout_sec = int(cfg.get("feed_timeout_sec", 15))
    keywords = [k.lower() for k in cfg.get("watchlist_keywords", [])]

    updated_seen = set(seen)
    buckets: list[list[dict]] = []
    feeds_ok, feeds_failed = 0, 0

    for feed in cfg.get("feeds", []):
        name = feed.get("name", "Feed")
        url = feed["url"]
        try:
            print(f"Fetching feed: {name}...", flush=True)
            resp = requests.get(url, timeout=timeout_sec, headers=HEADERS)
            resp.raise_for_status()
            parsed = feedparser.parse(resp.content)
            feeds_ok += 1
        except Exception as exc:
            feeds_failed += 1
            print(f"Warning: {name} failed: {exc}", file=sys.stderr, flush=True)
            continue

        bucket: list[dict] = []
        for entry in getattr(parsed, "entries", []):
            if len(bucket) >= max_per_feed:
                break
            key = item_key(entry, url)
            if key in updated_seen:
                continue
            updated_seen.add(key)

            title = clean_text(entry.get("title", ""), 180)
            if not title:
                continue
            link = (entry.get("link") or url).strip()
            snippet = clean_text(entry.get("summary") or entry.get("description") or "", 300)
            tokens = tokenize(title)
            priority = any(k in title.lower() for k in keywords)

            bucket.append({
                "category": feed.get("category", "General"),
                "source": name,
                "tier": feed.get("tier", "general"),
                "title": title,
                "snippet": snippet,
                "link": link,
                "age": parse_age(entry),
                "tokens": tokens,
                "priority": priority,
            })
        if bucket:
            buckets.append(bucket)

    selected: list[dict] = []
    idx = 0
    while len(selected) < max_total:
        added = False
        for bucket in buckets:
            if idx < len(bucket) and len(selected) < max_total:
                selected.append(bucket[idx])
                added = True
        if not added:
            break
        idx += 1

    return selected, updated_seen, feeds_ok, feeds_failed


def cluster_stories(items: list[dict], threshold: float = 0.45) -> list[dict]:
    clusters: list[dict] = []
    for item in items:
        matched = None
        for c in clusters:
            if similarity(item["tokens"], c["tokens"]) >= threshold:
                matched = c
                break
        if matched:
            if item["source"] not in [s["name"] for s in matched["sources"]]:
                matched["sources"].append({"name": item["source"], "link": item["link"]})
                matched["priority"] = matched["priority"] or item["priority"]
        else:
            clusters.append({
                "category": item["category"],
                "title": item["title"],
                "snippet": item["snippet"],
                "link": item["link"],
                "age": item["age"],
                "tokens": item["tokens"],
                "priority": item["priority"],
                "sources": [{"name": item["source"], "link": item["link"]}],
            })

    for i, c in enumerate(clusters, 1):
        print(f"Scraping excerpt [{i}/{len(clusters)}]: {c['title'][:55]}...", flush=True)
        excerpt, is_fallback = fetch_excerpt(c["link"], c["snippet"])
        c["excerpt"] = excerpt
        c["rss_only"] = is_fallback

    return clusters


def build_messages(clusters: list[dict], feeds_ok: int, feeds_failed: int) -> list[str]:
    now_str = datetime.now(timezone.utc).strftime("%d %b %Y • %H:%M UTC")
    status = f"{feeds_ok} sources checked"
    if feeds_failed:
        status += f" ({feeds_failed} failed)"

    header = (
        f"<b>📰 Personal Information Brief</b>\n"
        f"<i>{html.escape(now_str)}  |  {len(clusters)} stories  |  {html.escape(status)}</i>"
    )
    messages = [header]

    grouped: dict[str, list[dict]] = defaultdict(list)
    for c in clusters:
        grouped[c["category"]].append(c)

    order = ["World", "Nepal", "AI & Tech", "Cybersecurity", "Business"]
    for cat in grouped:
        if cat not in order:
            order.append(cat)

    for cat in order:
        stories = grouped.get(cat)
        if not stories:
            continue
        icon = CATEGORY_ICONS.get(cat, "•")
        stories.sort(key=lambda x: (len(x["sources"]) > 1, x["priority"]), reverse=True)

        for s in stories:
            star = "★ " if s["priority"] else ""
            title = html.escape(s["title"])
            primary_link = html.escape(s["link"], quote=True)
            source_links = " · ".join(
                f'<a href="{html.escape(src["link"], quote=True)}">{html.escape(src["name"])}</a>'
                for src in s["sources"]
            )
            badges = []
            if len(s["sources"]) > 1:
                badges.append(f"{len(s['sources'])} sources")
            if s["age"]:
                badges.append(s["age"])
            if s["rss_only"]:
                badges.append("RSS snippet")
            meta = f"<i>{source_links}" + (f" • {' • '.join(badges)}" if badges else "") + "</i>"

            parts = [
                f"<b>{icon} {html.escape(cat.upper())}</b>",
                "",
                f"{star}<b><a href=\"{primary_link}\">{title}</a></b>",
            ]
            if s["excerpt"]:
                parts.append(f"<blockquote>{html.escape(s['excerpt'])}</blockquote>")
            parts.append(meta)
            messages.append("\n".join(parts))

    return messages


def get_telegram_creds() -> tuple[str, str]:
    env = load_env(ENV_PATH)
    token = (env.get("TELEGRAM_BOT_TOKEN") or os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
    chat_id = (env.get("TELEGRAM_CHAT_ID") or os.environ.get("TELEGRAM_CHAT_ID") or "").strip()
    return token, chat_id


def send_one_message(url: str, chat_id: str, text: str, silent: bool = False) -> bool:
    payload = {
        "chat_id": chat_id,
        "text": text[:4000],
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
        "disable_notification": silent,
    }
    for attempt in range(1, 4):
        try:
            r = requests.post(url, json=payload, timeout=30)
            if r.status_code == 429:
                retry_after = int((r.json().get("parameters") or {}).get("retry_after", 5))
                print(f"Rate limited (429). Sleeping {retry_after + 1}s...", flush=True)
                time.sleep(retry_after + 1)
                continue
            if r.status_code == 400 and "parse_mode" in payload:
                print(f"HTML parse failed ({r.text[:120]}). Retrying plain text...", file=sys.stderr, flush=True)
                payload.pop("parse_mode", None)
                payload["text"] = strip_html(text)[:4000]
                continue
            if r.status_code >= 500:
                time.sleep(2 * attempt)
                continue
            r.raise_for_status()
            return True
        except Exception as exc:
            print(f"Send attempt {attempt}/3 failed: {exc}", file=sys.stderr, flush=True)
            time.sleep(2 * attempt)
    return False


def send_telegram_messages(token: str, chat_id: str, messages: list[str], delay_sec: float = 1.2) -> tuple[int, int]:
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    sent, failed = 0, 0
    for i, msg in enumerate(messages):
        if i > 0:
            time.sleep(delay_sec)
        # First header pings normally; individual story cards send silently
        ok = send_one_message(url, chat_id, msg, silent=(i > 0))
        if ok:
            sent += 1
            print(f"Telegram [{i + 1}/{len(messages)}] sent.", flush=True)
        else:
            failed += 1
            print(f"Telegram [{i + 1}/{len(messages)}] FAILED.", file=sys.stderr, flush=True)
    return sent, failed


def main() -> int:
    send_tg = "--send-telegram" in sys.argv
    dry_run = "--dry-run" in sys.argv

    cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    seen = load_seen(SEEN_PATH)
    items, updated_seen, ok_count, fail_count = collect_items(cfg, seen)

    if not items:
        print("No new items since last run.")
        return 0

    clusters = cluster_stories(items, float(cfg.get("similarity_threshold", 0.45)))
    messages = build_messages(clusters, ok_count, fail_count)

    DIGEST_DIR.mkdir(parents=True, exist_ok=True)
    out_file = DIGEST_DIR / f"digest_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}.html"
    out_file.write_text("\n\n<hr/>\n\n".join(messages), encoding="utf-8")
    print(f"Collected {len(items)} items -> {len(clusters)} unique stories. Saved {out_file.name}")

    if send_tg:
        token, chat_id = get_telegram_creds()
        if token and chat_id and "replace_with_" not in token:
            sent, failed = send_telegram_messages(token, chat_id, messages)
            print(f"Telegram delivery complete: {sent} sent, {failed} failed.")
            if failed and sent == 0:
                return 1
        else:
            print("Telegram credentials not configured; skipped send.")

    if not dry_run:
        save_seen(SEEN_PATH, updated_seen)
        print("Updated seen.json.")
    else:
        print("Dry run: seen.json not updated.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
