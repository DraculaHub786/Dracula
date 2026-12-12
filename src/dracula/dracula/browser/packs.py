# path: src/dracula/dracula/browser/packs.py
"""T5.6: site packs - what a page's buttons and fields are called, as data.

A site change must be a YAML edit with a golden fixture, never a code patch. That only works if the
loader is strict: a typo'd selector must fail at load, a pack must not name a domain outside its own
URL, and the selectors must be the same objects the extension resolves.

**Three strategies, in the plan's order.** `role` + accessible name first, then a semantic attribute
(`label`, `placeholder`, `name`, `autocomplete`, `text`), then short structural CSS. Coordinates are
deliberately absent: every selector resolves to an element, never a point, so a ref is what gets
clicked and a page cannot move an instruction under the pointer.

**The URL is checked through the same gate as `web_open`.** A pack is reviewed data but it is still
data; the moment it becomes a browser argument is too late to discover it was `file://`.

**The fixtures are not live pages.** These selectors describe the shape of the sites named in the
work order. They are proved against saved HTML, not live sites - live verification is T5.9, and a
pack that passes its fixture may still need a data edit when a real page differs.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml

from ...policy import normalise_web_url

PACKS_DIR = Path(__file__).resolve().parents[4] / "packs" / "sites"

_KINDS = frozenset({"role", "label", "placeholder", "name", "autocomplete", "text", "css"})
# The plan's order: role + accessible name, then semantic attributes, then short structural CSS.
_RANK = {
    "role": 0,
    "label": 1,
    "placeholder": 1,
    "name": 1,
    "autocomplete": 1,
    "text": 1,
    "css": 2,
}


class PackError(Exception):
    """A site pack is malformed. Raised at load, never while a command is running."""


@dataclass(frozen=True)
class Selector:
    """One way to find an element, in the plan's preference order.

    Exactly one key is set. `role` may carry `name`; the rest carry a string value. A selector is
    serialisable straight into the extension's `find` command, so there is no translation layer in
    which a selector could become a different selector.
    """

    kind: str
    value: str
    name: str = ""

    def as_message(self) -> dict[str, str]:
        message = {"kind": self.kind, "value": self.value}
        if self.name:
            message["name"] = self.name
        return message


@dataclass(frozen=True)
class SitePack:
    """One site's name, address, and the elements the Kimi/login flows need."""

    name: str
    url: str
    domains: tuple[str, ...]
    elements: dict[str, tuple[Selector, ...]]

    @property
    def host(self) -> str:
        return (urlparse(self.url).hostname or "").lower()

    def strategies(self, element: str) -> tuple[Selector, ...]:
        try:
            return self.elements[element]
        except KeyError:
            raise PackError(f"pack {self.name!r} has no element {element!r}") from None


def _selector(raw: Any, where: str) -> Selector:
    if not isinstance(raw, dict) or len(raw) != 1:
        raise PackError(f"{where}: a selector must be a one-key mapping, got {raw!r}")
    kind, value = next(iter(raw.items()))
    if kind == "role":
        if not isinstance(value, dict):
            raise PackError(f"{where}: role selector needs {{role: ..., name: ...}}")
        role = str(value.get("role") or "").strip()
        name = str(value.get("name") or "").strip()
        if not role:
            raise PackError(f"{where}: role selector has no role")
        return Selector("role", role, name)
    if kind not in _KINDS:
        raise PackError(f"{where}: unknown selector kind {kind!r}")
    text = str(value or "").strip()
    if not text:
        raise PackError(f"{where}: empty {kind} selector")
    return Selector(kind, text)


def _host_allowed(host: str, domain: str) -> bool:
    clean = domain.lower().removeprefix("*.").strip()
    return bool(clean) and (host == clean or host.endswith("." + clean))


def load_pack(name: str, directory: Path | None = None) -> SitePack:
    """Load and validate one pack. Refuses anything a reviewer would reject."""
    folder = directory or PACKS_DIR
    file = folder / f"{name}.yaml"
    if not file.exists():
        raise PackError(f"no site pack {name!r} at {file}")
    try:
        raw = yaml.safe_load(file.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise PackError(f"{file.name}: invalid YAML: {exc}") from exc
    if not isinstance(raw, dict):
        raise PackError(f"{file.name}: expected a mapping at the top level")
    if str(raw.get("name") or "").strip() != name:
        raise PackError(f"{file.name}: `name` must equal the file name {name!r}")

    url = normalise_web_url(str(raw.get("url") or ""))
    if url is None:
        raise PackError(f"{file.name}: `url` is not a plain http(s) address")
    host = (urlparse(url).hostname or "").lower()

    domains_raw = raw.get("domains") or []
    if not isinstance(domains_raw, list) or not domains_raw:
        raise PackError(f"{file.name}: `domains` must be a non-empty list")
    domains: list[str] = []
    for entry in domains_raw:
        domain = str(entry or "").strip().lower().removeprefix("*.")
        if not domain:
            raise PackError(f"{file.name}: empty domain")
        if not _host_allowed(host, domain):
            raise PackError(f"{file.name}: domain {domain!r} does not contain {host!r}")
        if domain not in domains:
            domains.append(domain)

    elements_raw = raw.get("elements") or {}
    if not isinstance(elements_raw, dict) or not elements_raw:
        raise PackError(f"{file.name}: `elements` must be a non-empty mapping")
    elements: dict[str, tuple[Selector, ...]] = {}
    for element, rows in elements_raw.items():
        if not isinstance(rows, list) or not rows:
            raise PackError(f"{file.name}: element {element!r} must list at least one selector")
        parsed = tuple(_selector(row, f"{file.name}.{element}") for row in rows)
        ranks = [_RANK[strategy.kind] for strategy in parsed]
        if ranks != sorted(ranks):
            raise PackError(
                f"{file.name}.{element}: order selectors role -> semantic -> CSS, "
                f"got {[strategy.kind for strategy in parsed]}"
            )
        elements[str(element)] = parsed

    return SitePack(name=name, url=url, domains=tuple(domains), elements=elements)


def load_packs(directory: Path | None = None) -> dict[str, SitePack]:
    """Every pack in the directory. An unreadable one stops the load rather than being skipped."""
    folder = directory or PACKS_DIR
    if not folder.exists():
        return {}
    packs: dict[str, SitePack] = {}
    for file in sorted(folder.glob("*.yaml")):
        pack = load_pack(file.stem, folder)
        packs[pack.name] = pack
    return packs
