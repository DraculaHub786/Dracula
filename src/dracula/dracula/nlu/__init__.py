"""Rule-based understanding from language packs (T2.3).

The public surface is deliberately two functions with the same shape as the module they are
replacing, plus the loader for anything that needs the packs themselves:

    from .dracula import nlu
    found = nlu.match(text, language)      # one command, or None  (== fast_path.match)
    every = nlu.match_all(text, language)  # every command, in order

`fast_path` stays in the tree and stays wired in until these packs match everything it does.
A rule that quietly stops working is worse than one that was never moved, so the swap is
made in one place (the orchestrator) and the old path is the fallback, not the reverse.

The engine compiles every pack once and is cached, because this runs on the path between
"the user stopped speaking" and "the tool starts running".
"""

from __future__ import annotations

import logging
import threading

# `detect` deliberately stays a *module* name. Re-exporting the function under the same name
# shadowed the module, so `from dracula.dracula.nlu import detect` returned a function and every
# `detect.marker_scores(...)` call failed with AttributeError. `identify` is the public entry point.
from . import detect
from .detect import Detection, marker_scores
from .engine import Engine, Match
from .pack import PACKS_DIR, Pack, PackError, available, load_all, load_pack

log = logging.getLogger(__name__)

_engine: Engine | None = None
_lock = threading.Lock()
_offered: frozenset[str] | None = None


def _offered_tools() -> frozenset[str]:
    """The tools a template is allowed to name.

    Imported lazily: `jarvis.tools` pulls in every tool module, and nothing in this package
    should have to for a unit test of the tokeniser. `load_pack` still fails loudly if a
    template names a tool that is not in this set.
    """
    from ... import tools as tools_module

    return tools_module.OFFERED


def engine() -> Engine:
    """The compiled packs, loaded once per process."""
    global _engine, _offered
    with _lock:
        if _engine is None:
            # A broken pack is a programming error, not a runtime condition to paper over.
            # `load_all` raises PackError naming the file and the problem, so the first command
            # of the session fails loudly rather than every Hindi command silently becoming a
            # model turn. Nothing is caught here on purpose.
            _offered = _offered_tools()
            _engine = Engine.load(_offered)
            log.info("NLU packs loaded: %s", ", ".join(_engine.languages) or "none")
        return _engine


def reload() -> Engine:
    """Recompile from disk. For tests and for a pack edited while the app is running."""
    global _engine
    with _lock:
        _engine = None
    return engine()


def match(text: str, language: str = "en") -> Match | None:
    """One command in `text`, or None. Same contract as ``fast_path.match``."""
    return engine().match(text, language)


def match_all(text: str, language: str = "en") -> list[Match]:
    """Every command the packs recognise, in the order spoken."""
    return engine().match_all(text, language)


def identify(text: str, *, heard: str = "", preference: str = "auto") -> Detection:
    """Which language an utterance is in, by the T2.4 order.

    Separate from `match` on purpose: matching needs a language to try first, detection
    produces one. A caller with a detected language passes it to `match_all`; a caller
    without one gets English, which is what it had before T2.4.
    """
    return detect.detect(text, engine().packs, heard=heard, preference=preference)


__all__ = [
    "PACKS_DIR",
    "Detection",
    "Engine",
    "Match",
    "Pack",
    "PackError",
    "available",
    "detect",
    "engine",
    "identify",
    "load_all",
    "load_pack",
    "marker_scores",
    "match",
    "match_all",
    "reload",
]
