"""Changing the profile from the app: check a proposed text, save it with history, restore an old version (#62, #72).

One change is one ``Edit``: the new text of an entry (``### ...``), of a section without entries, or "" to remove an
entry. ``check`` writes nothing. It puts the text in place, runs the strict reader on the whole file and returns the
problems by line of the proposed text. ``save`` runs the same check and writes only if there is no problem.

- A skill the profile does not have is given a level by the owner (``skills``) or dropped from the points.
- A new résumé line needs the owner's approval by point name (``approve``). Without it the line is stored with
  ``print: no``, so it can never be printed, and is offered for approval again each time the entry is changed. Here,
  not the app, is where that is enforced.
- Every save and restore first copies the current file to ``history/`` beside it. ``base`` is the hash of the file the
  owner was looking at: if the file has changed since, nothing is written.
"""

from __future__ import annotations

import difflib
import hashlib
import os
import re
import threading
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

from hiredra.profile import DEFAULT_PROFILE_PATH, TIERS, ProfileError, skills_from
from hiredra.resume.choose import MIN_PROJECT_LINES
from hiredra.resume.library import Entry, Library, Point, library_from
from hiredra.resume.line_rules import check_line, facts

FLAT = ("", "Guidance", "Never claim", "Skills")  # sections without entries; "" is the header
NEWEST_FIRST = ("Education", "Certifications", "Experience")  # a new entry goes on top; elsewhere, at the end
DROP = "drop"
_TOKEN = re.compile(r"^[a-z0-9][a-z0-9+#./-]*$")
_VERSION = re.compile(r"\d{8}T\d{6}-\d{6}")
_WRITE = threading.Lock()


class StaleProfile(RuntimeError):
    """The file changed after the owner opened it."""


@dataclass(frozen=True)
class Edit:
    section: str
    text: str
    name: str | None = None  # the entry being changed; None adds one (or edits a section without entries)
    skills: dict[str, str] = field(default_factory=dict)  # new skill -> strong | working | familiar | drop
    approve: frozenset[str] = frozenset()  # points whose new line the owner approved


@dataclass
class NewLine:
    point: str
    line: str
    approved: bool
    problems: list[str]
    warnings: list[str]
    fresh: bool = True  # not in the saved entry in these words; False is an old line still waiting for approval


@dataclass
class Checked:
    text: str  # the proposed text as it was checked (a code fence around it removed): line numbers refer to it
    problems: list[dict] = field(default_factory=list)  # {"line": int | None, "why": str}
    new_skills: list[str] = field(default_factory=list)  # still without a level
    new_lines: list[NewLine] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # what the owner should know; never blocks saving
    diff: list[str] = field(default_factory=list)
    changes: list[dict] = field(default_factory=list)  # the same in plain words: {"where", "before", "after"}
    skills_changed: bool = False
    result: bytes | None = None  # the whole new file; None while there is a problem

    def view(self) -> dict:
        out = asdict(self)
        del out["result"]
        return out | {"ok": self.result is not None}


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _lines(raw: bytes) -> list[str]:
    return raw.decode("utf-8").replace("\r\n", "\n").rstrip("\n").split("\n")


def _join(lines: list[str]) -> bytes:
    return ("\n".join(lines) + "\n").encode("utf-8")


def _trim(lines: list[str], start: int, end: int) -> int:
    """``end`` moved back over trailing blank lines."""
    while end > start and not lines[end - 1].strip():
        end -= 1
    return end


def _section(lines: list[str], section: str) -> tuple[int, int]:
    """The body of ``section`` as a slice, its heading and trailing blank lines left out."""
    heads = [i for i, line in enumerate(lines) if line.startswith("## ")] + [len(lines)]
    if section == "":
        return 1, _trim(lines, 1, heads[0])
    for i, end in zip(heads, heads[1:], strict=False):
        title = lines[i][3:].strip()
        if title == section or (section == "Skills" and title.startswith("Skills")):
            return i + 1, _trim(lines, i + 1, end)
    raise KeyError(f"the profile has no '## {section}' section")


def _entry(lines: list[str], section: str, name: str) -> tuple[int, int]:
    start, end = _section(lines, section)
    heads = [i for i in range(start, end) if lines[i].startswith("### ")] + [end]
    for i, stop in zip(heads, heads[1:], strict=False):
        if lines[i][4:].strip() == name:
            return i, _trim(lines, i, stop)
    raise KeyError(f"no entry {name!r} under '## {section}'")


def _clean(text: str) -> list[str]:
    """The pasted text's lines, without blank edges and without a code fence around the whole of it."""
    lines = text.replace("\r\n", "\n").strip("\n").split("\n")
    lines = [line.rstrip() for line in lines]
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    if len(lines) > 1 and lines[0].startswith("```") and lines[-1] == "```":
        return _clean("\n".join(lines[1:-1]))
    return lines


def _shape(new: list[str], flat: bool) -> list[dict]:
    """The text must stay inside its own place in the file: no heading that would open another section or entry."""
    out = []
    if not flat and not new[0].startswith("### "):
        out.append({"line": 1, "why": "an entry must start with '### Name'"})
    for n, line in enumerate(new, start=1):
        if line.startswith(("# ", "## ")) or (line.startswith("### ") and (flat or n > 1)):
            out.append({"line": n, "why": f"only one entry at a time, without section headings: {line[:60]!r}"})
    return out


def _point_skills(line: str) -> list[str] | None:
    return (
        [s.strip() for s in line[len("- skills:") :].split(",") if s.strip()] if line.startswith("- skills:") else None
    )


def _add_skills(lines: list[str], skills: dict[str, str]) -> None:
    """Append each new skill to its level's token line (no line is added, so line numbers stay true)."""
    start, end = _section(lines, "Skills")
    for tier in TIERS:
        tokens = [t for t, level in skills.items() if level == tier]
        label = next((i for i in range(start, end) if lines[i].strip().startswith(f"**{tier.title()}")), None)
        if tokens and label is not None:
            at = next(i for i in range(label + 1, end) if lines[i].strip())
            lines[at] = ", ".join([lines[at].rstrip(), *tokens])


def _size(entry: Entry) -> str:
    counts = ((len(entry.points), "point"), (len(entry.lines), "approved line"))
    return ", ".join(f"{n} {word}{'' if n == 1 else 's'}" for n, word in counts)


def _facts_of(entry: Entry) -> dict[str, str]:
    """Every field of the entry under a name the owner can read; ``print`` becomes whether the line is printed."""
    out = {"name": entry.name} | entry.fields
    for p in entry.points:
        out |= {f"{p.id}, {k}": v for k, v in p.fields.items() if k != "print"}
        if p.fields.get("line"):
            out[f"{p.id}, printed on résumés"] = "yes" if p.line else "no"
    return out


def _differences(before: dict[str, str], after: dict[str, str]) -> list[dict]:
    return [
        {"where": k, "before": before.get(k, ""), "after": after.get(k, "")}
        for k in {**after, **before}
        if before.get(k) != after.get(k)
    ]


def _changes(raw: bytes, new: bytes, before: Library, after: Library, edit: Edit) -> list[dict]:
    if edit.section in FLAT and edit.section != "Skills":
        a, b = ([*filter(None, _lines(x)[slice(*_section(_lines(x), edit.section))])] for x in (raw, new))
        ops = difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
        return [{"where": "", "before": "\n".join(a[i:j]), "after": "\n".join(b[k:m])}
                for op, i, j, k, m in ops if op != "equal"]  # fmt: skip
    out = []
    if edit.section not in FLAT:
        old, now = ({e.name: e for e in lib.entries if e.section == edit.section} for lib in (before, after))
        name = next(iter(now.keys() - old.keys()), edit.name) or ""
        was, is_ = old.get(edit.name or ""), now.get(name)
        if was and is_:
            out = _differences(_facts_of(was), _facts_of(is_))
        else:
            out = [{"where": name, "before": _size(was) if was else "", "after": _size(is_) if is_ else ""}]
    skills = _differences(dict(before.skills.tokens()), dict(after.skills.tokens()))
    return out + [s | {"where": f"skill {s['where']}"} for s in skills]


def _lost(old: Entry | None, entry: Entry) -> list[str]:
    """A chat that updates an entry can leave points out without saying so."""
    gone = [p.id for p in old.points if p.id not in {q.id for q in entry.points}] if old else []
    return [f"This removes {len(gone)} point{'' if len(gone) == 1 else 's'}: {', '.join(gone)}."] if gone else []


def _notes(entry: Entry) -> list[str]:
    """Why a résumé would leave the entry off as it stands (``hiredra.resume.choose``)."""
    n = len(entry.lines)
    if entry.type == "job" and n == 0:
        return ["With no approved line, this job is left off every résumé."]
    if entry.type in ("project", "research") and n < MIN_PROJECT_LINES and not entry.fields.get("order"):
        return [f"A résumé prints a project only with {MIN_PROJECT_LINES} or more approved lines. This one has {n}, "
                "so it is left off every résumé."]  # fmt: skip
    return []


def _hold_back(lines: list[str], points: list[Point]) -> None:
    """Mark each point ``print: no``, last point first so the earlier line numbers stay true."""
    for p in sorted(points, key=lambda p: p.lineno, reverse=True):
        start = end = p.lineno  # the line after the "#### name" heading (lineno counts from 1)
        while end < len(lines) and not lines[end].startswith("#"):
            end += 1
        body = [line for line in lines[start:end] if not line.startswith("- print:")]
        at = next(i for i, line in enumerate(body) if line.startswith("- line:"))
        lines[start:end] = [*body[: at + 1], "- print: no", *body[at + 1 :]]


def _let_through(new: list[str], approve: frozenset[str]) -> None:
    """Turn ``print: no`` into ``print: yes`` in each approved point, so the reader checks it as a printed line. The row
    stays, so line numbers stay true."""
    point = ""
    for i, line in enumerate(new):
        if line.startswith("#### "):
            point = line[5:].strip()
        elif line.startswith("- print:") and point in approve:
            new[i] = "- print: yes"


def check(raw: bytes, edit: Edit, *, banned: tuple[str, ...] = ()) -> Checked:
    """What would happen if ``edit`` were saved over ``raw``. Raises ``KeyError`` for a section or entry that is not
    there and ``ProfileError`` if the current file is itself broken."""
    before = library_from(raw, "the profile")
    lines, new = _lines(raw), _clean(edit.text)
    flat = edit.section in FLAT
    out = Checked(text="\n".join(new))
    if not new:
        if flat or edit.name is None:
            out.problems = [{"line": None, "why": "there is no text"}]
    else:
        out.problems = _shape(new, flat)
    if out.problems:
        return out

    known = {t for t, _ in before.skills.tokens()}
    bad = [t for t, level in edit.skills.items() if level not in (*TIERS, DROP) or not _TOKEN.match(t)]
    if bad:
        out.problems = [{"line": None, "why": f"not a skill name and level: {t!r}"} for t in bad]
        return out
    if not flat:
        used = dict.fromkeys(s for line in new for s in _point_skills(line) or [] if s not in known)
        out.new_skills = [s for s in used if s not in edit.skills]
        for i, line in enumerate(new):
            if (skills := _point_skills(line)) is not None:
                new[i] = "- skills: " + ", ".join(s for s in skills if edit.skills.get(s) != DROP)
        added = {t: level for t, level in edit.skills.items() if t in used and level != DROP}
        _let_through(new, edit.approve)
    else:
        added = {}

    if flat:
        start, end = _section(lines, edit.section)
        while start < end and not lines[start].strip():
            start += 1
        offset = start
        lines[start:end] = new
    elif edit.name is not None:
        start, end = _entry(lines, edit.section, edit.name)
        offset = start
        if not new:  # remove the entry and the blank lines after it
            while end < len(lines) and not lines[end].strip():
                end += 1
        lines[start:end] = new
    else:
        start, end = _section(lines, edit.section)
        if edit.section in NEWEST_FIRST and start < end:
            at = next((i for i in range(start, end) if lines[i].startswith("### ")), end)
            offset = at
            lines[at:at] = [*new, ""]
        else:
            offset = end + (start < end)
            lines[end:end] = ["", *new] if start < end else new
    _add_skills(lines, added)

    try:
        after = library_from(_join(lines), "the profile")
    except ProfileError as exc:
        waiting = {f"skill {s!r} is not in the Skills section" for s in out.new_skills}
        for n, why in exc.problems:
            if any(why.endswith(w) for w in waiting):
                continue  # already in ``new_skills``: it needs a level, not a correction
            inside = offset < n <= offset + len(new)
            out.problems.append({"line": n - offset if inside else None,
                                 "why": why if inside else f"elsewhere in the profile, line {n}: {why}"})  # fmt: skip
        return out

    if not flat and new:
        entry = next(e for e in after.entries if e.section == edit.section and e.name == new[0][4:].strip())
        old = next((e for e in before.entries if e.section == edit.section and e.name == edit.name), None)
        old_lines = {p.line: facts(p) for p in old.lines} if old else {}
        held = []
        for p in (p for p in entry.points if p.fields.get("line")):
            problems, warnings = check_line(p, banned)
            if not p.line:  # held back before, and still not approved
                out.new_lines.append(NewLine(p.id, p.fields["line"], False, problems, warnings))
                continue
            if p.line in old_lines and (old_lines[p.line] == facts(p) or not problems):
                continue  # approved before, and its facts still support it
            approved = p.id in edit.approve
            out.new_lines.append(NewLine(p.id, p.line, approved, problems, warnings))
            if not approved:
                held.append(p)
            elif problems:
                out.problems += [{"line": p.lineno - offset, "why": f"{p.id}: {why}"} for why in problems]
        saved = {p.fields.get("line") for p in old.points} if old else set()
        for n in out.new_lines:
            n.fresh = n.line not in saved
        out.new_lines.sort(key=lambda n: not n.fresh)
        if out.problems:
            return out
        _hold_back(lines, held)

    out.result = _join(lines)
    final = library_from(out.result, "the profile")
    if not flat and new:
        name = new[0][4:].strip()
        entry = next(e for e in final.entries if e.section == edit.section and e.name == name)
        old = next((e for e in before.entries if e.section == edit.section and e.name == edit.name), None)
        out.notes = _lost(old, entry) + _notes(entry)
    out.skills_changed = final.skills.skills_hash != before.skills.skills_hash
    out.changes = _changes(raw, out.result, before, final, edit)
    out.diff = list(difflib.unified_diff(_lines(raw), _lines(out.result), lineterm="", n=1))[2:]
    return out


def _stamp_updated(raw: bytes, today: date) -> bytes:
    lines = _lines(raw)
    start, end = _section(lines, "")
    at = next((i for i in range(start, end) if lines[i].startswith("- updated:")), None)
    if at is None:
        lines.insert(end, f"- updated: {today.isoformat()}")
    else:
        lines[at] = f"- updated: {today.isoformat()}"
    return _join(lines)


def _replace(path: Path, current: bytes, new: bytes) -> str:
    """Keep ``current`` in the history, then put ``new`` in its place in one step."""
    version = datetime.now(UTC).strftime("%Y%m%dT%H%M%S-%f")
    folder = path.parent / "history"
    folder.mkdir(exist_ok=True)
    (folder / f"{version}.md").write_bytes(current)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(new)
    os.replace(tmp, path)
    return version


def _current(path: Path, base: str) -> bytes:
    raw = path.read_bytes()
    if digest(raw) != base:
        raise StaleProfile("the profile changed since you opened it: reload it, then make your change again")
    return raw


def save(
    edit: Edit,
    *,
    base: str,
    path: Path | str = DEFAULT_PROFILE_PATH,
    banned: tuple[str, ...] = (),
    today: date | None = None,
) -> tuple[Checked, str | None]:
    """``(the check, the history version that holds the file as it was)``; the version is None if nothing was written
    (a problem, or no change)."""
    path = Path(path)
    with _WRITE:
        raw = _current(path, base)
        checked = check(raw, edit, banned=banned)
        if checked.result is None or not checked.diff:
            return checked, None
        return checked, _replace(path, raw, _stamp_updated(checked.result, today or date.today()))


def _versions(path: Path) -> dict[str, Path]:
    """The files in the history folder, by version. A version asked for is only ever looked up here: no path is built
    from what the caller sent."""
    return {p.stem: p for p in (path.parent / "history").glob("*.md") if _VERSION.fullmatch(p.stem)}


def history(path: Path | str = DEFAULT_PROFILE_PATH) -> list[dict]:
    """The kept versions, newest first. ``replaced_at`` is when the version stopped being the current one."""
    when = lambda v: datetime.strptime(v, "%Y%m%dT%H%M%S-%f").replace(tzinfo=UTC).isoformat(timespec="seconds")  # noqa: E731
    return [{"version": v, "replaced_at": when(v)} for v in sorted(_versions(Path(path)), reverse=True)]


def restore(version: str, *, base: str, path: Path | str = DEFAULT_PROFILE_PATH) -> bool:
    """Put an old version back, byte for byte; the current one goes into the history. True if the skills changed."""
    path = Path(path)
    old = _versions(path).get(version)
    if old is None:
        raise KeyError(f"no saved version {version!r}")
    with _WRITE:
        raw, wanted = _current(path, base), old.read_bytes()
        library_from(wanted, f"the version {old.stem}")  # never put a broken file in place
        _replace(path, raw, wanted)
    return skills_from(raw, path).skills_hash != skills_from(wanted, path).skills_hash


def entry_text(section: str, name: str, path: Path | str = DEFAULT_PROFILE_PATH) -> str:
    lines = _lines(Path(path).read_bytes())
    return "\n".join(lines[slice(*_entry(lines, section, name))])


def view(path: Path | str = DEFAULT_PROFILE_PATH) -> dict:
    """The profile for the app: each section, with its text or its entries."""
    raw = Path(path).read_bytes()
    library, lines = library_from(raw, path), _lines(raw)
    sections = []
    for section in ("", *(line[3:].strip() for line in lines if line.startswith("## "))):
        section = "Skills" if section.startswith("Skills") else section
        start, end = _section(lines, section)
        if section in FLAT:
            sections.append({"section": section, "text": "\n".join(lines[start:end]).strip("\n"), "entries": []})
            continue
        entries = []
        for e in (e for e in library.entries if e.section == section):
            i, stop = _entry(lines, section, e.name)
            entries.append({"name": e.name, "type": e.type, "points": len(e.points), "lines": len(e.lines),
                            "text": "\n".join(lines[i:stop])})  # fmt: skip
        sections.append({"section": section, "text": None, "entries": entries})
    return {"hash": digest(raw), "updated": library.header.get("updated"), "sections": sections}
