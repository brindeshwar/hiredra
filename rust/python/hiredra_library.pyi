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
    def roles(self, picked: list[str]) -> Roles:
        """A matcher for the roles a user picked (the Roles setting)."""
    def roles_info(self, names: list[str]) -> list[tuple[str, str, int]]:
        """The named roles as (name, field, count of jobs); a name the library lacks is left out."""

class Roles:
    """The roles one user picked, checked against job titles."""

    def judge(self, title: str) -> tuple[bool, str, str]:
        """(keep, how, role): how is "picked" or "not picked" when the title is that library role, "names" when it
        is no library role but names a picked one, "none" otherwise (role is then "")."""
    def role_of(self, title: str) -> str | None:
        """The library role a title is, if any."""

class Words:
    """A list of words and phrases, found in a text on whole words with case ignored."""

    def __init__(self, terms: list[str]) -> None: ...
    def hits(self, text: str) -> list[str]:
        """The listed terms found in ``text``, each once, in list order."""
    def distinct(self, text: str) -> list[str]:
        """The listed terms said in ``text`` as separate phrases (a term inside a longer one at the same place counts
        once, as the longer), each once, in the order first seen."""

class Tagger:
    """The skill dictionary tagger, with the same rules as ``hiredra/skilltag.py``."""

    def __init__(self, path: str | PathLike[str]) -> None: ...
    def parse(self, text: str, category: str | None = None) -> list[str]:
        """The skill slugs ``text`` names, sorted."""
