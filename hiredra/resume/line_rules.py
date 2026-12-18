"""The rules a new résumé line is checked against before the owner approves it (docs/resume.md; decisions #66-#72).

``problems`` are about truth and block approval: a number that neither the point's own facts nor those of the points the
line covers contain, or a phrase the profile may never claim. (A Familiar skill in a line is refused by the profile reader.) ``warnings`` are about style: the owner
sees them and decides. Pure code, no model.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from hiredra.resume.claims import numbers
from hiredra.resume.library import Point

MIN_WORDS, MAX_WORDS = 15, 35
_MILLION = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*million\b", re.IGNORECASE)
_WEAK = re.compile(
    r"\b(responsible for|worked on|helped|assisted|participated in|involved in|tasked with|spearheaded|leverag\w+|"
    r"utili[sz]\w+|synergy|cutting[- ]edge|state[- ]of[- ]the[- ]art|passionate|robust|seamless\w*|innovative|"
    r"streamlined|empower\w+|orchestrated|championed|fostered|pivotal|holistic|transformative|next[- ]gen\w*|"
    r"world[- ]class|best[- ]in[- ]class|showcasing|comprehensive)\b",
    re.IGNORECASE,
)
_COUNT = re.compile(
    r"\b\d[\d,]*\+?\s+(?:\w+\s+){0,2}(tests?|checks?|prs?|pull requests?|commits?|ci jobs?)\b", re.IGNORECASE
)
_FAILURE = re.compile(r"\b(crash\w*|bugs?|buggy|broke|broken|mistakes?|accidentally|forgot|wrongly)\b", re.IGNORECASE)
_PRONOUN = re.compile(r"\b(i|my|me|we|our|us)\b", re.IGNORECASE)
_OXFORD = re.compile(r",\s[^,;:()]{1,60},\s(?:and|or)\s", re.IGNORECASE)


def facts(*points: Point) -> str:
    return " ".join(p.fields.get(k, "") for p in points for k in ("what", "proof", "how"))


def _unsupported_numbers(line: str, source: str) -> list[str]:
    have = {n.rstrip("%x") for n in numbers(source)}
    out = []
    millions = {m.group(1).replace(",", "") for m in _MILLION.finditer(line)}
    for n in sorted(numbers(line)):
        plain = n.rstrip("%x")
        if plain in have:
            continue
        target = float(plain) * 1e6
        if plain in millions and any(abs(float(h) - target) <= 0.05 * target for h in have):
            continue  # "21 million" for 21,054,159
        out.append(n)
    return out


def check_line(
    point: Point, banned: tuple[str, ...] = (), covered: Iterable[Point] = ()
) -> tuple[list[str], list[str]]:
    """``(problems, warnings)`` for the point's line; ``covered`` are the other points it tells."""
    line = point.fields.get("line", "").replace("**", "")
    problems = [
        f"the number {n} is not in this point's what, proof or how, or in a point it covers"
        for n in _unsupported_numbers(line, facts(point, *covered))
    ]
    problems += [f"{b!r} may never be claimed" for b in banned if b.casefold() in line.casefold()]
    warnings = []
    words = len(line.split())
    if not MIN_WORDS <= words <= MAX_WORDS:
        warnings.append(f"{words} words; {MIN_WORDS} to {MAX_WORDS} reads best")
    if re.search(r"[–—]| - ", line):
        warnings.append("has a dash; use a comma or a full stop")
    for pattern, why in (
        (_PRONOUN, "a pronoun"),
        (_WEAK, "a weak or overused word"),
        (_COUNT, "a count of tests or checks, which proves little"),
        (_FAILURE, "a failure; describe what was built instead"),
    ):
        if m := pattern.search(line):
            warnings.append(f"has {why}: {m.group(0)!r}")
    if _OXFORD.search(line):
        warnings.append("has a comma before the last 'and' or 'or' of a list")
    return problems, warnings
