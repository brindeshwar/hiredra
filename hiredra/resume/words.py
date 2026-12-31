"""The words a résumé avoids (#93): what the Résumé page's "What should your résumé avoid?" sets.

A ticked kind's words **warn** on a profile line (the owner may still approve it), are listed in the line-writing
prompt, and send a cover letter back to be rewritten without them. Two kinds are **refused** instead: overstated
seniority, and fields the user does not work in. "Full stack" is the one field word a cover letter may use, when
the job itself is full stack and front-end skills are under ``full_stack_line`` of its required skills.

With no Résumé section in the settings file, today's checks stay as they are: ``banned_phrases`` from
``config/resume.yml`` refused, the built-in weak-word list (``line_rules._WEAK``) warned, letters not checked for style.

Words are found on whole words, case ignored (``hiredra_library.Words``); a phrase also matches its hyphened and
joined spellings ("full stack", "full-stack", "fullstack").
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import cached_property

import hiredra_library

KINDS = ("vague", "buzzword", "self_praise", "seniority", "filler", "fields")
REFUSED_KINDS = ("seniority", "fields")
KIND_NAMES = {
    "vague": "Vague duties",
    "buzzword": "Buzzwords",
    "self_praise": "Self-praise",
    "seniority": "Overstated seniority",
    "filler": "Filler",
    "fields": "Fields you don't work in",
    "own": "Your own words",
}
FULL_STACK = ("full stack",)
_TITLE_FULL_STACK = re.compile(r"\bfull[- ]?stack\b", re.IGNORECASE)


def spellings(word: str) -> list[str]:
    """``word`` and, for a phrase, its spaced, hyphened and joined forms ("cutting-edge", "cutting edge")."""
    parts = re.split(r"[- ]+", word.strip())
    if len(parts) < 2:
        return [word]
    return list(dict.fromkeys([word, " ".join(parts), "-".join(parts), "".join(parts)]))


@dataclass(frozen=True)
class Avoid:
    refuse: tuple[tuple[str, str], ...] = ()  # (word, kind)
    warn: tuple[tuple[str, str], ...] = ()
    weak: bool = False  # today's built-in weak-word list, when there is no Résumé section
    by_job: bool = False  # "full stack" is decided per job (#93); otherwise it stays refused
    full_stack_line: float = 0.3
    frontend: frozenset[str] = field(default_factory=frozenset)  # folded front-end skill names

    @classmethod
    def today(cls, banned: Iterable[str]) -> Avoid:
        return cls(refuse=tuple((b, "banned") for b in banned), weak=True)

    @cached_property
    def _matchers(self) -> dict[str, tuple[hiredra_library.Words, dict[str, tuple[str, str]]]]:
        out = {}
        for force, pairs in (("refuse", self.refuse), ("warn", self.warn)):
            back = {s.casefold(): (w, k) for w, k in pairs for s in spellings(w)}
            out[force] = (hiredra_library.Words(list(back)), back)
        return out

    def _find(self, force: str, text: str) -> list[tuple[str, str]]:
        words, back = self._matchers[force]
        out: list[tuple[str, str]] = []
        for hit in words.hits(text.replace("**", "")):
            pair = back[hit.casefold()]
            if pair not in out:
                out.append(pair)
        return out

    def refused(self, text: str, allow: Iterable[str] = ()) -> list[tuple[str, str]]:
        """(word, kind) the text may never say; ``allow`` lifts some (a job that may say "full stack")."""
        allowed = {a.casefold() for a in allow}
        if self.weak:  # today's check: each banned phrase as written, anywhere in the text
            low = text.casefold()
            return [(w, k) for w, k in self.refuse if w.casefold() in low and w.casefold() not in allowed]
        return [(w, k) for w, k in self._find("refuse", text) if w.casefold() not in allowed]

    def warned(self, text: str) -> list[tuple[str, str]]:
        if self.weak:
            from hiredra.resume.line_rules import _WEAK

            return [(m.group(0), "weak") for m in _WEAK.finditer(text)][:1]
        return self._find("warn", text)

    def prompt_words(self) -> list[str]:
        """The words the line-writing prompt lists; empty means today's fixed list."""
        if self.weak:
            return []
        return [w for w, _ in (*self.refuse, *self.warn)]

    def full_stack_ok(self, title: str, required: Iterable[str]) -> bool:
        """A full-stack job whose front-end skills are under the line of its required skills (#93)."""
        if not self.by_job or not _TITLE_FULL_STACK.search(title or ""):
            return False
        req = [" ".join(s.lower().replace("-", " ").split()) for s in required]
        if not req:
            return False
        return sum(s in self.frontend for s in req) / len(req) < self.full_stack_line


def load_avoid() -> Avoid:
    """The words in use: from the Résumé section of the settings file, or today's checks when it has none."""
    from hiredra import settings
    from hiredra.resume.settings import load_resume_config

    cfg = load_resume_config()
    data = settings.read()
    if data.get("resume") is None:
        return Avoid.today(cfg.banned_phrases)
    use = settings.resume_words(settings.resume(data), settings.experience(data), settings.roles(data))
    refuse, warn = [], []
    for kind, _, words in use["groups"]:
        (refuse if kind in REFUSED_KINDS else warn).extend((w, kind) for w in words)
    warn += [(w, "own") for w in use["own"]]
    return Avoid(
        refuse=tuple(refuse),
        warn=tuple(warn),
        by_job=True,
        full_stack_line=cfg.full_stack_line,
        frontend=frozenset(" ".join(s.lower().replace("-", " ").split()) for s in cfg.frontend_skills),
    )
