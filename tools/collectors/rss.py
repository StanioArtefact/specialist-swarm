"""
RSS/Atom collector. We fetch the bytes ourselves (so the shared safe HTTP
helper applies) and hand them to feedparser.

RSS items rarely carry a company or a location: the company falls back to the
feed's author or title, and the location stays empty rather than guessed.
"""

from __future__ import annotations

import hashlib
from datetime import date

import feedparser
import httpx

from tools.collectors.base import Posting, clean_text, make_client, safe_request


def _entry_date(entry) -> date | None:
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    return date(parsed.tm_year, parsed.tm_mon, parsed.tm_mday) if parsed else None


def parse_feed(content: bytes, feed_name: str = "") -> list[Posting]:
    feed = feedparser.parse(content)
    default_company = feed.feed.get("author") or feed.feed.get("title") or feed_name
    postings = []
    for entry in feed.entries:
        link = entry.get("link", "")
        ext_id = entry.get("id") or link or entry.get("title", "")
        postings.append(
            Posting(
                id="rss:" + hashlib.sha1(ext_id.encode()).hexdigest()[:16],
                title=clean_text(entry.get("title", ""), 300),
                company=clean_text(entry.get("author") or default_company, 200),
                location="",
                url=link,
                date_posted=_entry_date(entry),
                description=clean_text(entry.get("summary") or entry.get("description", "")),
                source="rss",
            )
        )
    return postings


def collect_rss(feed_urls: list[str], client: httpx.Client | None = None) -> list[Posting]:
    client = client or make_client()
    postings: list[Posting] = []
    for url in feed_urls:
        response = safe_request(client, "GET", url)
        postings.extend(parse_feed(response.content, feed_name=url.split("/")[2] if "//" in url else ""))
    return postings
