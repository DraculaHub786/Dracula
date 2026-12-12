"""T3.3: site aliases are data, confirmed once, and never domains in a tool.

Four things this pins, each of which is a way the feature can quietly go wrong:

1. **The table is valid data.** Every `url` and every `search` template survives
   `normalise_web_url`, the same check `web_open` applies. A typo in YAML has to fail at load,
   not become an argument to a browser.
2. **A query is encoded.** `&` and `#` in a search must not become URL structure.
3. **A remembered alias beats the shipped one.** That is what "confirmed once" means, and it is
   tested against a real `MemoryStore`, not a stand-in - the storage format is the interface.
4. **Nothing is hard-coded in the tool.** Asserted by reading the module's source for the
   hostnames in the table: if a domain appeared there, the table would not be the whole story.
"""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest

from dracula.dracula.browser import aliases
from dracula.memory import MemoryStore


@pytest.fixture()
def memory(tmp_path: Path):
    store = MemoryStore(tmp_path / "memory.db")
    yield store
    store.close()


# -- the shipped table ----------------------------------------------------------------------------

def test_the_shipped_table_loads_and_every_entry_is_usable():
    sites = aliases.load_sites()
    print(f"\nseed sites: {len(sites)}")
    assert sites, "the seed table must not be empty"
    for name, site in sites.items():
        assert name == site.name
        assert site.url.startswith(("http://", "https://")), name
        if site.search:
            assert site.can_search, name


def test_kimi_is_present_and_can_be_opened():
    """The flagship utterance names kimi, so this entry existing is part of T3.4 working."""
    site = aliases.load_sites()["kimi"]
    assert site.url == "https://kimi.moonshot.cn"


def test_kimi_declares_no_search_rather_than_guessing_one():
    """A made-up search URL would 404 while the reply claimed a search happened."""
    assert aliases.load_sites()["kimi"].can_search is False
    assert aliases.load_sites()["kimi"].search_url("anything") == ""


def test_a_site_with_a_search_template_builds_the_url():
    url = aliases.load_sites()["google"].search_url("dracula voice assistant")
    assert url.startswith("https://www.google.com/search?q=")
    assert "dracula" in url


# -- the query must not become URL structure ------------------------------------------------------

def test_a_query_containing_ampersand_is_encoded():
    """Unencoded, `&` would add a second parameter and the search would be truncated."""
    url = aliases.load_sites()["google"].search_url("cats & dogs")
    assert "cats+%26+dogs" in url
    assert url.count("&") == 0


def test_a_query_containing_a_hash_is_encoded():
    """Unencoded, `#` would end the URL and drop the query entirely."""
    url = aliases.load_sites()["google"].search_url("C# tutorial")
    assert "%23" in url
    assert "#" not in url


def test_a_query_is_trimmed():
    assert aliases.load_sites()["google"].search_url("  spaced  ").endswith("spaced")


# -- loading refuses bad data ---------------------------------------------------------------------

def _write(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "aliases.yaml"
    path.write_text(body, encoding="utf-8")
    return path


def test_a_non_http_url_is_refused(tmp_path):
    path = _write(tmp_path, "sites:\n  - name: bad\n    url: javascript:alert(1)\n")
    with pytest.raises(aliases.AliasError):
        aliases.load_sites(path)


def test_a_file_url_is_refused(tmp_path):
    path = _write(tmp_path, "sites:\n  - name: bad\n    url: file:///C:/Windows\n")
    with pytest.raises(aliases.AliasError):
        aliases.load_sites(path)


def test_a_search_template_without_the_placeholder_is_refused(tmp_path):
    """Otherwise the query has nowhere to go and the reply would lie."""
    path = _write(tmp_path, "sites:\n  - name: s\n    url: https://example.com\n"
                            "    search: https://example.com/find\n")
    with pytest.raises(aliases.AliasError):
        aliases.load_sites(path)


def test_a_search_template_that_is_not_a_url_is_refused(tmp_path):
    path = _write(tmp_path, "sites:\n  - name: s\n    url: https://example.com\n"
                            "    search: javascript:{query}\n")
    with pytest.raises(aliases.AliasError):
        aliases.load_sites(path)


def test_two_entries_with_one_name_are_refused(tmp_path):
    """One would silently never win, and nothing would say which."""
    path = _write(tmp_path, "sites:\n  - name: dup\n    url: https://a.example\n"
                            "  - name: dup\n    url: https://b.example\n")
    with pytest.raises(aliases.AliasError):
        aliases.load_sites(path)


def test_a_missing_table_is_empty_not_an_error(tmp_path):
    """A user who deletes the seeds still has their remembered aliases."""
    assert aliases.load_sites(tmp_path / "nope.yaml") == {}


def test_invalid_yaml_is_refused(tmp_path):
    path = _write(tmp_path, "sites: [ {name: broken\n")
    with pytest.raises(aliases.AliasError):
        aliases.load_sites(path)


# -- remembered aliases win -----------------------------------------------------------------------

def test_a_remembered_alias_beats_the_shipped_one(memory):
    aliases.remember(memory, "kimi", "https://kimi.example.test")
    assert aliases.resolve("kimi", memory).url == "https://kimi.example.test"


def test_a_remembered_alias_works_for_a_name_the_table_does_not_have(memory):
    aliases.remember(memory, "notion", "https://notion.so")
    site = aliases.resolve("notion", memory)
    assert site is not None and site.url == "https://notion.so"


def test_lookup_ignores_case_and_spacing(memory):
    assert aliases.resolve("  KIMI  ", memory) is not None


def test_an_unknown_name_resolves_to_nothing(memory):
    """Better to ask than to invent a domain."""
    assert aliases.resolve("definitely not a site", memory) is None


def test_forgetting_a_remembered_alias_falls_back_to_the_shipped_one(memory):
    aliases.remember(memory, "google", "https://google.example.test")
    assert aliases.resolve("google", memory).url == "https://google.example.test"
    for row in memory.recall("entity", 200):
        if aliases.MEMORY_TAG in str(row.get("tags")):
            memory.forget(row["id"])
    assert aliases.resolve("google", memory).url == "https://www.google.com"


def test_remember_refuses_a_bad_url(memory):
    with pytest.raises(ValueError):
        aliases.remember(memory, "bad", "javascript:alert(1)")


def test_remember_refuses_an_empty_name(memory):
    with pytest.raises(ValueError):
        aliases.remember(memory, "   ", "https://example.com")


def test_a_corrupt_remembered_row_is_skipped_not_raised(memory):
    """The memory store is user-editable through other tools; one bad row must not break lookup."""
    memory.remember(f"{aliases.MEMORY_PREFIX}broken=not-a-url", type_="entity",
                    tags=[aliases.MEMORY_TAG], source="user")
    assert aliases.resolve("kimi", memory) is not None


def test_no_memory_store_still_resolves_the_seed_table():
    assert aliases.resolve("kimi", None) is not None


# -- the domains live in the data, not the code ---------------------------------------------------

def test_the_module_contains_no_domains():
    """T3.3: "Domains are never hard-coded in tools." Read the module, do not trust a comment."""
    source = inspect.getsource(aliases)
    for host in ("kimi.moonshot.cn", "google.com", "youtube.com", "github.com"):
        assert host not in source, f"{host} is hard-coded in aliases.py"


def test_resolve_for_returns_the_search_url():
    result = aliases.resolve_for("google", "hello world")
    assert result is not None
    site, url = result
    assert site.name == "google"
    assert "hello+world" in url


def test_resolve_for_is_none_when_the_site_cannot_search():
    assert aliases.resolve_for("kimi", "hello") is None


# -- the package must not shadow its own submodules -----------------------------------------------

def test_no_export_shadows_a_submodule():
    """The bug this exists to stop, which already happened once.

    Re-exporting the `launch` *function* from `dracula/browser/__init__.py` made
    `from ..browser import launch` bind the function, so `launch.build_plan` raised
    AttributeError and seven tests failed. `nlu.detect` hit the identical problem at T2.4.
    """
    import types

    from dracula.dracula import browser

    for name in ("aliases", "launch", "profiles"):
        attribute = getattr(browser, name)
        assert isinstance(attribute, types.ModuleType), (
            f"dracula.browser.{name} is a {type(attribute).__name__}, not the module - "
            "something in __init__ is shadowing it"
        )
