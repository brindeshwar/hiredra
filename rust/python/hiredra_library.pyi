"""Hiredra's library and its search, in Rust (rust/library)."""

from os import PathLike

class Library:
    """A library folder (tab-separated files, one per kind), loaded once."""

    def __init__(self, path: str | PathLike[str]) -> None: ...
    def kinds(self) -> list[str]:
        """The kinds the search box can search, sorted."""
    def search(self, kind: str, query: str, limit: int = 10) -> list[tuple[str, str, int, str]]:
        """Up to ``limit`` (name, group, count, how it matched) for what was typed; how is "start", "word" or "typo"."""
    def scan(self, kind: str, text: str) -> list[tuple[str, str]]:
        """Every (name, group) of ``kind`` found in ``text`` on whole words, each once, in the order first seen."""
    def related(self, name: str, limit: int = 12) -> list[tuple[str, float]]:
        """The roles most alike to ``name`` by the skills their jobs ask for, with how alike (0 to 1)."""

class Tagger:
    """The skill dictionary tagger, with the same rules as ``hiredra/skilltag.py``."""

    def __init__(self, path: str | PathLike[str]) -> None: ...
    def parse(self, text: str, category: str | None = None) -> list[str]:
        """The skill slugs ``text`` names, sorted."""
