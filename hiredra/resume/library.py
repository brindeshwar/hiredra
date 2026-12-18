"""The profile, format version 2: a strict reader for ``data/profile/profile.md`` (git-ignored; personal data).

``##`` is a section, ``###`` an entry, ``####`` a point, and every field is ``- key: value``. A point's ``line`` is a
résumé sentence the owner approved; a project's lines form a bank, where ``slot`` is the part of the story a line tells
and ``angle`` what it stresses. An entry has at most ``max-lines`` printed lines, which together tell all its work
(#73): ``covers`` on a point names the other points its line also tells. The Skills section keeps its own grammar (``hiredra.profile``).

Nothing partial is returned: ``read_library`` raises ``ProfileError`` listing every problem with its line number. A
printed line may not name a Familiar skill, because only Strong and Working skills may be claimed.

The résumé's core skills are Guidance lines ``- skill-group-<n>: <Label>: token, token, ...``, one per group in page
order: printed on every résumé, so each token must be a Strong or Working skill.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from hiredra.profile import DEFAULT_PROFILE_PATH, ProfileError, ProfileSkills, skills_from

SLOTS = ("scope", "core", "proof", "engineering")  # in story order
TIERS = ("main", "side")  # a project's weight on a résumé; no tier = main
STATUSES = ("done", "in progress", "planned")
JOB_LINES, PROJECT_LINES = 4, 5  # an entry's limit of printed lines when it has no ``max-lines``

_SECTIONS = ("Guidance", "Never claim", "Skills", "Education", "Certifications", "Experience", "Projects", "Evidence")
_FLAT = {  # sections without entries: their allowed keys, None = any key
    "": {"name", "city", "email", "phone", "linkedin", "github", "portfolio", "updated"},
    "Guidance": None,
}
_PROJECT_KEYS = {"max-lines", "dates", "status", "order", "tier", "achievement", "heading", "links", "about",
                 "stack", "note"}  # fmt: skip
#: entry type -> (its section, required keys, optional keys). Printed on the résumé as written: a job's
#: ``headline`` (the italic line under it; else the first sentence of ``about``), a project's or a degree's
#: ``heading`` (else "Name: tagline", or the degree's name) and a degree's ``detail`` line.
_TYPES = {
    "education": ("Education", {"school", "dates"}, {"grade", "minor", "courses", "heading", "detail", "note"}),
    "certification": ("Certifications", {"issuer", "date"}, {"link", "note"}),
    "job": ("Experience", {"titles", "dates"}, {"place", "team", "about", "headline", "stack", "note", "max-lines"}),
    "project": ("Projects", {"tagline"}, _PROJECT_KEYS),
    "research": ("Projects", {"tagline"}, _PROJECT_KEYS),
    "evidence": ("Evidence", set(), {"note"}),
}
_POINT_KEYS = {"what", "proof", "how", "skills", "status", "line", "covers", "pin", "print", "slot", "angle"}
_FIELD = re.compile(r"^- ([a-z][a-z0-9-]*):\s*(.*)$")
_GROUP_KEY = re.compile(r"^skill-group-(\d+)$")
_DATES = re.compile(r"^[A-Z][a-z]{2} \d{4} - ([A-Z][a-z]{2} \d{4}|present)$")

_ACHIEVEMENT = re.compile(r"^([^|]+) \| ([^|]+) \| ([A-Z][a-z]{2} \d{4})$")


@dataclass
class Point:
    id: str
    lineno: int
    fields: dict[str, str] = field(default_factory=dict)

    @property
    def skills(self) -> tuple[str, ...]:
        return tuple(s.strip() for s in self.fields.get("skills", "").split(",") if s.strip())

    @property
    def line(self) -> str:
        """The approved sentence, or "" when the point has none or is marked ``print: no``."""
        return "" if self.fields.get("print") == "no" else self.fields.get("line", "")

    @property
    def covers(self) -> tuple[str, ...]:
        """The other points of the entry that the line also tells."""
        return tuple(s.strip() for s in self.fields.get("covers", "").split(",") if s.strip())

    @property
    def slot(self) -> str:
        return self.fields.get("slot", "")

    @property
    def angle(self) -> str:
        return self.fields.get("angle", "")

    @property
    def pinned(self) -> bool:
        return self.fields.get("pin") == "yes"


@dataclass
class Entry:
    name: str
    section: str
    lineno: int
    fields: dict[str, str] = field(default_factory=dict)
    points: list[Point] = field(default_factory=list)

    @property
    def type(self) -> str:
        return self.fields.get("type", "")

    @property
    def lines(self) -> list[Point]:
        """The points a résumé may print."""
        return [p for p in self.points if p.line]

    @property
    def tier(self) -> str:
        return self.fields.get("tier", "main")

    @property
    def always(self) -> bool:
        """A project every résumé prints (``order``): where its match puts it, and first when there is no job."""
        return bool(self.fields.get("order"))

    @property
    def achievement(self) -> tuple[str, str, str] | None:
        """``title | detail | date``: the line under ACHIEVEMENTS on a résumé that does not print the project."""
        m = _ACHIEVEMENT.match(self.fields.get("achievement", ""))
        return (m[1], m[2], m[3]) if m else None

    @property
    def max_lines(self) -> int:
        return int(self.fields.get("max-lines", JOB_LINES if self.type == "job" else PROJECT_LINES))


@dataclass
class Library:
    header: dict[str, str]
    guidance: dict[str, str]
    never_claim: list[str]
    entries: list[Entry]
    skills: ProfileSkills

    def of_type(self, *types: str) -> list[Entry]:
        return [e for e in self.entries if e.type in types]

    @property
    def skill_groups(self) -> list[tuple[str, list[str]]]:
        """The core skills, ``(label, tokens)`` per group, in the ``skill-group-<n>`` order."""
        keyed = sorted((int(m.group(1)), v) for k, v in self.guidance.items() if (m := _GROUP_KEY.match(k)))
        return [_split_group(v) for _, v in keyed]


def _split_group(value: str) -> tuple[str, list[str]]:
    label, _, tokens = value.partition(":")
    return label.strip(), [t.strip() for t in tokens.split(",") if t.strip()]


def _check_group(value: str, skills: ProfileSkills | None) -> list[str]:
    label, tokens = _split_group(value)
    if not label or not tokens:
        return ["a skill group must look like 'Label: token, token'"]
    if skills is None:
        return []
    claimable = {*skills.tiers["strong"], *skills.tiers["working"]}
    return [f"skill group {label!r}: {t!r} is not a Strong or Working skill" for t in tokens if t not in claimable]


def names_skill(text: str, token: str) -> bool:
    """Whether ``text`` names the skill ``token`` as a whole word ("rust" in "the Rust gateway", not in "trusted")."""
    words = re.escape(token.lower()).replace(r"\-", "[- ]")
    return re.search(rf"(?<![a-z0-9+#]){words}(?![a-z0-9+#])", text.lower()) is not None


def _check_point(p: Point, e: Entry, skills: ProfileSkills | None) -> list[tuple[int, str]]:
    where, f = f"{e.name} / {p.id}", p.fields
    out = [(p.lineno, f"{where}: unknown key {k!r}") for k in f if k not in _POINT_KEYS]
    need = ["what", "skills", "status"] + (["how"] if p.line else [])
    if p.line and e.type in ("project", "research"):
        need += ["slot", "angle"]
    out += [(p.lineno, f"{where}: {k!r} is missing") for k in need if not f.get(k)]
    allowed = {"status": STATUSES, "slot": SLOTS, "print": ("yes", "no"), "pin": ("yes", "no")}
    out += [(p.lineno, f"{where}: {k} {f[k]!r} is not one of {', '.join(ok)}")
            for k, ok in allowed.items() if f.get(k) and f[k] not in ok]  # fmt: skip
    others = {q.id for q in e.points} - {p.id}
    out += [(p.lineno, f"{where}: covers {c!r}, which is not another point of this entry")
            for c in p.covers if c not in others]  # fmt: skip
    if p.line and f.get("status") == "planned":
        out.append((p.lineno, f"{where}: a planned point can't have a printed line"))
    if skills:
        known = {t for t, _ in skills.tokens()}
        out += [(p.lineno, f"{where}: skill {s!r} is not in the Skills section") for s in p.skills if s not in known]
        out += [(p.lineno, f"{where}: the line names {s!r}, a Familiar skill, which may not be claimed")
                for s in skills.tiers["familiar"] if p.line and names_skill(p.line, s)]  # fmt: skip
    return out


def _check_entry(e: Entry, skills: ProfileSkills | None) -> list[tuple[int, str]]:
    if e.type not in _TYPES:
        return [(e.lineno, f"{e.name}: type {e.type!r} is not one of {', '.join(_TYPES)}")]
    section, required, optional = _TYPES[e.type]
    out = []
    if e.section != section:
        out.append((e.lineno, f"{e.name}: a {e.type} belongs under '## {section}', not '## {e.section}'"))
    out += [(e.lineno, f"{e.name}: {k!r} is missing") for k in sorted(required) if not e.fields.get(k)]
    out += [(e.lineno, f"{e.name}: unknown key {k!r}") for k in e.fields if k not in required | optional | {"type"}]
    if (dates := e.fields.get("dates")) and not _DATES.match(dates):
        out.append((e.lineno, f"{e.name}: dates {dates!r} must look like 'Aug 2026 - present'"))
    if not e.fields.get("order", "1").isdigit():
        out.append((e.lineno, f"{e.name}: order {e.fields['order']!r} is not a number"))
    if not re.fullmatch(r"[1-9]\d?", e.fields.get("max-lines", "1")):
        out.append((e.lineno, f"{e.name}: max-lines {e.fields['max-lines']!r} is not a number from 1 to 99"))
    if e.fields.get("tier", "main") not in TIERS:
        out.append((e.lineno, f"{e.name}: tier {e.fields['tier']!r} must be one of {', '.join(TIERS)}"))
    if "achievement" in e.fields and not e.achievement:
        out.append((e.lineno, f"{e.name}: achievement must look like 'Title | what it is | Oct 2026'"))
    for p in e.points:
        out += _check_point(p, e, skills)
    return out


def read_library(path: Path | str = DEFAULT_PROFILE_PATH) -> Library:
    return library_from(Path(path).read_bytes(), path)


def library_from(raw_file: bytes, path: Path | str) -> Library:
    """``read_library`` on a file's bytes; ``path`` is only named in errors."""
    problems: list[tuple[int, str]] = []
    skills: ProfileSkills | None = None
    skills_error, skills_problems = "", []
    try:
        skills = skills_from(raw_file, path)
    except ProfileError as exc:
        skills_error, skills_problems = str(exc), exc.problems

    flat: dict[str, dict[str, str]] = {"": {}, "Guidance": {}}
    never_claim: list[str] = []
    entries: list[Entry] = []
    section, seen = "", set()
    target: dict[str, str] | None = flat[""]  # where the next field goes; None = nowhere
    lines = raw_file.decode("utf-8").splitlines()
    if not lines or lines[0].strip() != "# Profile":
        problems.append((1, "the file must start with '# Profile'"))
    for n, raw in enumerate(lines[1:], start=2):
        text = raw.strip()
        if text.startswith("## "):
            # The Skills heading may carry a note; every other heading is exact.
            section = "Skills" if text.startswith("## Skills") else text[3:]
            target = flat.get(section)
            if section not in _SECTIONS:
                problems.append((n, f"unknown section {section!r}"))
            elif section in seen:
                problems.append((n, f"section {section!r} appears twice"))
            seen.add(section)
        elif not text or section == "Skills" or section not in ("", *_SECTIONS):
            continue
        elif text.startswith("### ") and section not in flat and section != "Never claim":
            entry = Entry(text[4:].strip(), section, n)
            if any(e.name == entry.name and e.section == section for e in entries):
                problems.append((n, f"entry {entry.name!r} appears twice"))
            entries.append(entry)
            target = entry.fields
        elif text.startswith("#### ") and entries and entries[-1].section == section:
            point = Point(text[5:].strip(), n)
            if any(p.id == point.id for p in entries[-1].points):
                problems.append((n, f"{entries[-1].name}: point {point.id!r} appears twice"))
            entries[-1].points.append(point)
            target = point.fields
        elif section == "Never claim" and text.startswith("- "):
            never_claim.append(text[2:])
        elif (m := _FIELD.match(text)) and target is not None:
            key, value = m.group(1), m.group(2).strip()
            allowed = _FLAT.get(section)
            if allowed is not None and key not in allowed:
                problems.append((n, f"unknown key {key!r}"))
            elif key in target:
                problems.append((n, f"key {key!r} appears twice"))
            elif not value:
                problems.append((n, f"key {key!r} has no value"))
            else:
                target[key] = value
                if section == "Guidance" and _GROUP_KEY.match(key):
                    problems += [(n, why) for why in _check_group(value, skills)]
        else:
            problems.append((n, f"unexpected line: {text[:60]!r}"))

    problems += [(1, f"header: {k!r} is missing") for k in ("name", "email") if k not in flat[""]]
    for e in entries:
        problems += _check_entry(e, skills)
    if problems or skills is None:
        listed = [f"line {n}: {why}" for n, why in sorted(problems)]
        message = "\n  ".join([f"{path}: {len(listed)} problem(s)", *listed]) + f"\n{skills_error}".rstrip()
        raise ProfileError(message, sorted([*problems, *skills_problems]))
    return Library(flat[""], flat["Guidance"], never_claim, entries, skills)
