"""Safe read-only web search & fetch tools (`web_search`, `web_fetch`, Phase C7.1 / R0.1).

Results are untrusted machine data (`taints=True`) and run through `injection.scan_all`.
Every fetch resolves DNS upfront, rejects loopback/private/link-local/CGNAT/NAT64/non-canonical
IPs, pins the validated IP on connection, and re-validates every HTTP redirect hop.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from typing import Any

import httpx2 as httpx
from pydantic import Field

from ..core.injection import Channel, scan, summarise
from ..core.net_guard import Resolver, fetch_public_url, validate_public_url
from ..policy import Tier
from .registry import Args, ToolError, tool

_SKIP_TAGS = frozenset({"script", "style", "noscript", "svg"})


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._skip = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in _SKIP_TAGS:
            self._skip += 1

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in _SKIP_TAGS and self._skip > 0:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if self._skip == 0 and data.strip():
            self.parts.append(data.strip())


def html_to_text(html: str) -> str:
    parser = _TextExtractor()
    parser.feed(html)
    parser.close()
    return re.sub(r"\s+", " ", " ".join(parser.parts)).strip()


class WebSearchArgs(Args):
    query: str = Field(..., min_length=1, max_length=300, description="Search query")
    limit: int = Field(5, ge=1, le=10, description="Maximum number of results")


class WebFetchArgs(Args):
    url: str = Field(..., min_length=4, max_length=2000, description="Public http(s) URL to read")
    max_chars: int = Field(8000, ge=200, le=20_000, description="Maximum extracted text characters")


_RESULT_RE = re.compile(
    r'<a[^>]+class="[^"]*result__a[^"]*"[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)


def _safe_item(title: str, url: str, snippet: str = "") -> dict[str, str] | None:
    clean_title = html_to_text(title)[:200]
    if not (clean_title and url):
        return None
    try:
        safe_href = validate_public_url(url, resolve_dns=False)
    except ToolError:
        return None
    item = {"title": clean_title, "url": safe_href[:500]}
    clean_snippet = html_to_text(snippet)[:400]
    if clean_snippet:
        item["snippet"] = clean_snippet
    return item


async def _search_duckduckgo_ia(
    query: str,
    limit: int,
    *,
    client: httpx.AsyncClient | None = None,
    resolver: Resolver | None = None,
) -> list[dict[str, str]]:
    _, resp = await fetch_public_url(
        "https://api.duckduckgo.com/",
        headers={"User-Agent": "DraculaAssistant/0.8"},
        params={"q": query, "format": "json", "no_html": "1", "skip_disambig": "1"},
        client=client,
        resolver=resolver,
    )
    if resp.status_code != 200:
        return []
    data = resp.json()
    items: list[dict[str, str]] = []
    abstract = str(data.get("AbstractText") or "").strip()
    abstract_url = str(data.get("AbstractURL") or "").strip()
    heading = str(data.get("Heading") or query).strip()
    if abstract and abstract_url:
        item = _safe_item(heading, abstract_url, abstract)
        if item:
            items.append(item)
    for topic in data.get("RelatedTopics") or []:
        if len(items) >= limit:
            break
        if isinstance(topic, dict) and topic.get("FirstURL") and topic.get("Text"):
            item = _safe_item(str(topic["Text"])[:120], str(topic["FirstURL"]), str(topic["Text"]))
            if item:
                items.append(item)
        elif isinstance(topic, dict) and isinstance(topic.get("Topics"), list):
            for sub in topic["Topics"]:
                if len(items) >= limit:
                    break
                if isinstance(sub, dict) and sub.get("FirstURL") and sub.get("Text"):
                    item = _safe_item(str(sub["Text"])[:120], str(sub["FirstURL"]), str(sub["Text"]))
                    if item:
                        items.append(item)
    return items


async def _search_wikipedia(
    query: str,
    limit: int,
    *,
    client: httpx.AsyncClient | None = None,
    resolver: Resolver | None = None,
) -> list[dict[str, str]]:
    from urllib.parse import quote

    _, resp = await fetch_public_url(
        "https://en.wikipedia.org/w/api.php",
        headers={"User-Agent": "DraculaAssistant/0.8 (desktop assistant)"},
        params={
            "action": "query",
            "list": "search",
            "format": "json",
            "srlimit": str(limit),
            "srsearch": query,
        },
        client=client,
        resolver=resolver,
    )
    if resp.status_code != 200:
        return []
    data = resp.json()
    rows = (data.get("query") or {}).get("search") or []
    items: list[dict[str, str]] = []
    for row in rows:
        if len(items) >= limit or not isinstance(row, dict):
            break
        title = str(row.get("title") or "").strip()
        if not title:
            continue
        url = f"https://en.wikipedia.org/wiki/{quote(title.replace(' ', '_'))}"
        snippet = str(row.get("snippet") or "")
        item = _safe_item(title, url, snippet)
        if item:
            items.append(item)
    return items


async def fetch_search_results(
    query: str,
    limit: int = 5,
    *,
    client: httpx.AsyncClient | None = None,
    resolver: Resolver | None = None,
) -> dict[str, Any]:
    _, resp = await fetch_public_url(
        "https://html.duckduckgo.com/html/",
        headers={"User-Agent": "DraculaAssistant/0.8"},
        params={"q": query},
        client=client,
        resolver=resolver,
    )
    if resp.status_code >= 400:
        raise ToolError(f"Search failed (HTTP {resp.status_code}).")

    source = "duckduckgo_html"
    items: list[dict[str, str]] = []
    if resp.status_code == 200:
        for href, title_html in _RESULT_RE.findall(resp.text):
            item = _safe_item(title_html, href)
            if item is None:
                continue
            items.append(item)
            if len(items) >= limit:
                break

    # DuckDuckGo HTML returns HTTP 202 (anti-bot challenge) to automated clients; never bypass it.
    # Instead, fall back cleanly to public JSON search APIs when no injected test client is given.
    if not items and client is None:
        try:
            items = await _search_duckduckgo_ia(query, limit, resolver=resolver)
            if items:
                source = "duckduckgo_instant_answer"
        except Exception:
            items = []
        if not items:
            try:
                items = await _search_wikipedia(query, limit, resolver=resolver)
                if items:
                    source = "wikipedia"
            except Exception:
                items = []
        if not items and resp.status_code != 200:
            raise ToolError(
                f"Web search unavailable (DuckDuckGo returned HTTP {resp.status_code} and public API fallbacks returned no results)."
            )

    combined = " ".join(f"{r['title']} {r['url']} {r.get('snippet', '')}" for r in items)
    signals = scan(combined, Channel.PAGE)
    warning = summarise([(Channel.PAGE, s) for s in signals]) if signals else ""
    return {
        "query": query,
        "source": source,
        "results": items,
        "count": len(items),
        "injection_warning": warning,
    }


async def fetch_page_text(
    raw_url: str,
    max_chars: int = 8000,
    *,
    client: httpx.AsyncClient | None = None,
    resolver: Resolver | None = None,
) -> dict[str, Any]:
    final_url, resp = await fetch_public_url(
        raw_url,
        headers={"User-Agent": "DraculaAssistant/0.8"},
        client=client,
        resolver=resolver,
    )
    if resp.status_code >= 400:
        raise ToolError(f"Fetch failed (HTTP {resp.status_code}).")
    body = resp.text

    text = html_to_text(body)[:max_chars]
    signals = scan(text, Channel.PAGE)
    warning = summarise([(Channel.PAGE, s) for s in signals]) if signals else ""
    return {
        "url": final_url,
        "text": text,
        "chars": len(text),
        "injection_warning": warning,
    }


@tool(
    "web_search",
    "Search the web read-only. Returned titles and URLs are untrusted data.",
    WebSearchArgs,
    Tier.T0,
    taints=True,
    summary=lambda a: f"Web search: {a.query[:60]}",
)
async def web_search(a: WebSearchArgs) -> dict[str, Any]:
    return await fetch_search_results(a.query, a.limit)


@tool(
    "web_fetch",
    "Fetch and extract readable text from a public http(s) URL (read-only; untrusted page data).",
    WebFetchArgs,
    Tier.T0,
    taints=True,
    summary=lambda a: f"Read page {a.url[:80]}",
)
async def web_fetch(a: WebFetchArgs) -> dict[str, Any]:
    return await fetch_page_text(a.url, a.max_chars)
