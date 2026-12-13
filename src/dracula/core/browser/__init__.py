"""The user's own Chrome: which profiles exist, launching one, and what a site name means.

Three modules, each doing one thing:

* `profiles` - read Chrome's `Local State` and decide what can actually be launched (T3.1).
* `launch` - build an argv with no debugging port and start Chrome (T3.2).
* `aliases` - spoken site names resolved against a data file and the memory store (T3.3).
* `packs` - the elements a site's saved HTML proves are there (T5.6).

**Names here must not shadow the submodules.** An earlier version re-exported the `launch`
*function* from this package, and `from ..browser import launch` then bound the function instead of
the module - the same failure that hit `nlu.detect` at T2.4. The package therefore exports the
modules themselves plus the names that cannot collide, and `test_no_export_shadows_a_submodule`
holds it.
"""

from __future__ import annotations

from . import aliases, launch, packs, profiles
from .aliases import AliasError, Site
from .profiles import ChromeRoot, Profile

__all__ = [
    "AliasError",
    "ChromeRoot",
    "Profile",
    "Site",
    "aliases",
    "launch",
    "packs",
    "profiles",
]
