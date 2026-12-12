"""What a person says, and where it goes (T3.3).

"Search kimi" has to become a URL, and the work order is specific about how: the site table is
data, "confirmed once, stored in the memory store", and "domains are never hard-coded in tools".

That last clause is the design constraint, and it is not about tidiness. A tool with domains in its
source has three problems: the site list changes without a code change being possible, the reach of
the tool is decided by reading a diff rather than a table, and every new site is a new build. Here
the table is `sites/aliases.yaml`; the tool reads it. A user's own confirmation goes in the memory
store and wins, which is what makes "kimi" mean their Kimi and not a guess.

**Resolution order, and why it is that order.**

1. The user's remembered alias. They said what it means, once, and that outranks anything shipped.
2. The seed table. This is Jarvis's best guess, and it is not confirmation: a name resolved here is
   reported as `confirmed=False` so the caller can offer to remember it.
3. Nothing. The caller gets `None` and can ask, which is better than inventing a domain.

**Every URL is normalised through `policy.normalise_web_url` at load time.** The YAML is in the
repository and reviewed, but it is still data: a typo, or an entry added by someone who did not read
the header, must fail here rather than become an argument to a browser later. The same check the
`web_open` tool uses is the one applied to the table.

**A query is percent-encoded, never pasted.** `{query}` is replaced by `quote_plus(query)`, because
a search containing `&` would otherwise become an extra query parameter, and one containing `#`
would silently truncate the URL at the anchor. That is the same class of bug as an unquoted shell
argument, one layer up.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

import yaml

from ...policy import normalise_web_url

log = logging.getLogger(__name__)

# .../src/dracula/dracula/browser/aliases.py -> parents[4] is the repository root.
SITES_DIR = Path(__file__).resolve().parents[4] / "sites"
ALIASES_FILE = "aliases.yaml"

# The memory-store tag a confirmed alias is filed under. One constant so the reader and the writer
# cannot disagree about where to look, which they would if each had its own string literal.
MEMORY_TAG = "site_alias"
MEMORY_PREFIX = "site:"


class AliasError(Exception):
    """The site table is malformed. Raised at load, never at resolve time."""


@dataclass(frozen=True)
class Site:
    """One name a person can say, and the address it means."""

    name: str  # casefolded; the key a person's speech is matched against
    url: str  # already normalised; never the raw YAML value
    search: str = ""  # a URL template containing {query}, or "" when the site has no search

    @property
    def can_search(self) -> bool:
        return "{query}" in self.search

    def search_url(self, query: str) -> str:
        """The search URL for this site, or "" when it has no search template.

        `quote_plus` is not decoration: without it a query containing `&` becomes extra
        parameters and one containing `#` drops everything after it.
        """
        if not self.can_search:
            return ""
        return self.search.replace("{query}", quote_plus(query.strip()))

    def open_url(self) -> str:
        return self.url


def _site_from(raw: Any, index: int) -> Site:
    if not isinstance(raw, dict):
        raise AliasError(f"sites[{index}] is not a mapping")
    name = str(raw.get("name") or "").strip().casefold()
    if not name:
        raise AliasError(f"sites[{index}]: missing `name`")
    if any(c in name for c in " \t\n/\\{}"):
        raise AliasError(f"sites[{index}]: name {name!r} contains a character that cannot be spoken cleanly")
    url = normalise_web_url(str(raw.get("url") or ""))
    if url is None:
        raise AliasError(f"site {name!r}: `url` is not a plain http(s) address: {raw.get('url')!r}")
    search_raw = str(raw.get("search") or "").strip()
    search = ""
    if search_raw:
        if "{query}" not in search_raw:
            raise AliasError(f"site {name!r}: `search` must contain {{query}}, or be omitted")
        # Check the template with the placeholder filled, because that is what will be opened.
        if normalise_web_url(search_raw.replace("{query}", "test")) is None:
            raise AliasError(f"site {name!r}: `search` is not a plain http(s) address: {search_raw!r}")
        search = search_raw
    return Site(name=name, url=url, search=search)


def load_sites(path: Path | None = None) -> dict[str, Site]:
    """Read the site table. Raises AliasError on anything a reviewer would reject.

    Returns a dict keyed by the casefolded name, so resolution is a lookup and not a scan of
    spellings that differ only in case.
    """
    file = path or (SITES_DIR / ALIASES_FILE)
    if not file.exists():
        # A user who deleted the seeds has an empty table, not a broken install. Their own
        # remembered aliases still work, because those never come from this file.
        log.info("no site table at %s; only remembered aliases are available", file)
        return {}
    try:
        raw = yaml.safe_load(file.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise AliasError(f"{file.name}: invalid YAML: {exc}") from exc
    if not isinstance(raw, dict):
        raise AliasError(f"{file.name}: expected a mapping at the top level")
    rows = raw.get("sites") or []
    if not isinstance(rows, list):
        raise AliasError(f"{file.name}: `sites` must be a list")
    sites: dict[str, Site] = {}
    for index, row in enumerate(rows):
        site = _site_from(row, index)
        if site.name in sites:
            # Two entries for one name is an edit mistake the user cannot see: one of them
            # silently never wins. Refuse rather than pick.
            raise AliasError(f"{file.name}: two entries named {site.name!r}")
        sites[site.name] = site
    return sites


def normalise_name(name: str) -> str:
    """The form a spoken site name is stored and looked up in: casefolded, trimmed."""
    return (name or "").strip().casefold()


def remembered(memory: Any) -> dict[str, Site]:
    """Aliases the user confirmed, read from the memory store.

    Stored as one memory per alias, `site:<name>` under the `site_alias` tag, so that forgetting
    one does not mean rewriting a blob. A malformed remembered URL is skipped with a warning
    rather than raised: the memory store is user-editable through other tools, and one bad row
    must not stop the assistant from opening anything at all.
    """
    found: dict[str, Site] = {}
    if memory is None:
        return found
    try:
        rows = memory.recall(type_="entity", limit=200)
    except Exception:
        log.warning("could not read remembered site aliases", exc_info=True)
        return found
    for row in rows:
        tags = row.get("tags") or ""
        content = str(row.get("content") or "")
        if MEMORY_TAG not in str(tags) or not content.startswith(MEMORY_PREFIX):
            continue
        name, _, url_raw = content[len(MEMORY_PREFIX):].partition("=")
        site_url = normalise_web_url(url_raw.strip())
        key = normalise_name(name)
        if not key or site_url is None:
            log.warning("ignoring unusable remembered alias: %r", content)
            continue
        found[key] = Site(name=key, url=site_url)
    return found


def remember(memory: Any, name: str, url: str) -> Site:
    """Store a confirmed alias. Raises ValueError for a name or URL that cannot be kept."""
    key = normalise_name(name)
    if not key:
        raise ValueError("a site alias needs a name")
    site_url = normalise_web_url(url)
    if site_url is None:
        raise ValueError(f"{url!r} is not a plain http(s) address")
    if memory is None:
        raise ValueError("no memory store is available to remember this")
    memory.remember(f"{MEMORY_PREFIX}{key}={site_url}", type_="entity", tags=[MEMORY_TAG],
                    source="user", importance=0.8)
    return Site(name=key, url=site_url)


def resolve(name: str, memory: Any = None, sites: dict[str, Site] | None = None) -> Site | None:
    """The site a spoken name means, or None. Remembered aliases win over the seed table."""
    key = normalise_name(name)
    if not key:
        return None
    from_memory = remembered(memory)
    if key in from_memory:
        return from_memory[key]
    table = sites if sites is not None else load_sites()
    return table.get(key)


def resolve_for(name: str, query: str, memory: Any = None,
                sites: dict[str, Site] | None = None) -> tuple[Site, str] | None:
    """The site and the URL to open for "search <name> for <query>".

    Returns None when the name is unknown, and also when the name is known but the site has no
    search template. The caller has to distinguish those, so it uses `resolve` first and calls
    `Site.search_url` - this helper exists for the common case where it does not need to.
    """
    site = resolve(name, memory, sites)
    if site is None:
        return None
    url = site.search_url(query)
    return (site, url) if url else None
