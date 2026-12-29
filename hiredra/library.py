"""The library (roles, related roles, level words, senior phrases, résumé wording, places, countries) and its
search, in Rust (#88, #89). This module only finds the folder and loads it once; the work is in
``rust/library`` (``hiredra_library``). ``rust/target/release/build-library`` rebuilds the folder from the
database (see ``architecture/RUNBOOK.md``)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import hiredra_library

LIBRARY_DIR = Path(__file__).resolve().parent.parent / "library"


@lru_cache(maxsize=1)
def load() -> hiredra_library.Library:
    """The library folder, read once per process."""
    return hiredra_library.Library(str(LIBRARY_DIR))
