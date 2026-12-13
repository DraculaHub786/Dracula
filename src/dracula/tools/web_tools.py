"""Safe read-only web search & fetch tools (`web_search`, `web_fetch`, Phase C7.1).

Results are untrusted machine data (`taints=True`) and run through `injection.scan_all`.
Public `http(s)` URLs only; loopback, link-local metadata, and private IP literals are refused.
"""

from __future__ import annotations

import ipaddress
import re
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urlparse

import httpx2 as httpx
from pydantic import Field

from ..core.injection import Channel, scan, summarise
from ..policy import Tier, normalise_web_url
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


def validate_public_url(raw_url: str) -> str:
    url = normalise_web_url(raw_url)
    if url is None:
        raise ToolError("Only http:// or https:// web URLs are permitted.")
    host = (urlparse(url).hostname or "").strip().lower()
    if not host or host in {"localhost", "127.0.0.1", "::1"} or host.endswith(".local"):
        raise ToolError(f"Refused private or loopback host: {host or raw_url}")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return url
    if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
        raise ToolError(f"Refused non-public IP address: {host}")
    return url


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


async def fetch_search_results(
    query: str,
    limit: int = 5,
    *,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    http = client or httpx.AsyncClient(timeout=12.0, follow_redirects=False)
    try:
        resp = await http.get(
            "https://html.duckduckgo.com/html/",
            params={"q": query},
            headers={"User-Agent": "DraculaAssistant/0.8"},
        )
        if resp.status_code >= 400:
            raise ToolError(f"Search failed (HTTP {resp.status_code}).")
        html = resp.text
    except ToolError:
        raise
    except httpx.HTTPError as exc:
        raise ToolError(f"Web search unreachable ({type(exc).__name__}).") from exc
    finally:
        if client is None:
            await http.aclose()

    items: list[dict[str, str]] = []
    for href, title_html in _RESULT_RE.findall(html):
        title = html_to_text(title_html)
        if title and href:
            items.append({"title": title[:200], "url": href[:500]})
        if len(items) >= limit:
            break

    combined = " ".join(f"{r['title']} {r['url']}" for r in items)
    signals = scan(combined, Channel.PAGE)
    warning = summarise([(Channel.PAGE, s) for s in signals]) if signals else ""
    return {
        "query": query,
        "results": items,
        "count": len(items),
        "injection_warning": warning,
    }


async def fetch_page_text(
    raw_url: str,
    max_chars: int = 8000,
    *,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    url = validate_public_url(raw_url)
    http = client or httpx.AsyncClient(timeout=12.0, follow_redirects=False)
    try:
        resp = await http.get(url, headers={"User-Agent": "DraculaAssistant/0.8"})
        if resp.status_code >= 400:
            raise ToolError(f"Fetch failed (HTTP {resp.status_code}).")
        body = resp.text
    except ToolError:
        raise
    except httpx.HTTPError as exc:
        raise ToolError(f"Page fetch failed ({type(exc).__name__}).") from exc
    finally:
        if client is None:
            await http.aclose()

    text = html_to_text(body)[:max_chars]
    signals = scan(text, Channel.PAGE)
    warning = summarise([(Channel.PAGE, s) for s in signals]) if signals else ""
    return {
        "url": url,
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
