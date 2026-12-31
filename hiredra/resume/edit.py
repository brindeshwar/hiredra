"""Changing the profile from the app: check a proposed text, save it with history, restore an old version (#62, #72).

One change is one ``Edit``: the new text of an entry (``### ...``), of a section without entries, or "" to remove an
entry. ``check`` writes nothing. It puts the text in place, runs the strict reader on the whole file and returns the
problems by line of the proposed text. ``save`` runs the same check and writes only if there is no problem.

- A skill the profile does not have is given a level by the owner (``skills``) or dropped from the points.
- An entry's printed lines are one set, at most ``max-lines``, that together tells all its work (#73). The owner chooses
  the set: ``approve`` names every point whose line is printed, or ``keep_old`` saves the new facts with the old lines.
  Any other line is stored with ``print: no``, so it can never be printed. Without a choice, only lines approved before
  stay printed. Here, not the app, is where that is enforced.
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
from hiredra.resume.words import Avoid

FLAT = ("", "Guidance", "Never claim", "Skills")  # sections without entries; "" is the header
NEWEST_FIRST = ("Education", "Certifications", "Experience")  # a new entry goes on top; elsewhere, at the end
DROP = "drop"
_TOKEN = re.compile(r"^[a-z0-9][a-z0-9+#./-]*$")
_VERSION = re.compile(r"\d{8}T\d{6}-\d{6}")
_WRITE = threading.Lock()
_FACT_KEYS = ("what", "proof", "how", "skills", "status")  # what a chat's answer brings when the old lines are kept
_LINE_KEYS = ("line", "print", "covers")


class StaleProfile(RuntimeError):
    """The file changed after the owner opened it."""


@dataclass(frozen=True)
class Edit:
    section: str
    text: str
    name: str | None = None  # the entry being changed; None adds one (or edits a section without entries)
    skills: dict[str, str] = field(default_factory=dict)  # new skill -> strong | working | familiar | drop
    approve: frozenset[str] | None = None  # the points whose lines are printed; None: the owner has not chosen
    keep_old: bool = False  # take the facts from ``text`` and leave the lines as they are in the profile


@dataclass
class Line:
    point: str
    line: str
    covers: tuple[str, ...]
    printed: bool  # in the set: as the text has it, or as the owner chose
    fresh: bool  # not in the saved entry in these words
    problems: list[str]
    warnings: list[str]


@dataclass
class Checked:
    text: str  # the proposed text as it was checked (a code fence around it removed): line numbers refer to it
    problems: list[dict] = field(default_factory=list)  # {"line": int | None, "why": str}
    new_skills: list[str] = field(default_factory=list)  # still without a level
    old_lines: list[dict] = field(default_factory=list)  # printed today: {"point", "line"}
    lines: list[Line] = field(default_factory=list)  # every line of the text
    max_lines: int = 0
    uncovered: list[str] = field(default_factory=list)  # points that no line of the set tells
    blocked: list[str] = field(default_factory=list)  # why this set of lines can't be saved
    notes: list[str] = field(default_factory=list)  # what the owner should know; never blocks saving
    diff: list[str] = field(default_factory=list)
    changes: list[dict] = field(default_factory=list)  # the same in plain words: {"where", "before", "after"}
    skills_changed: bool = False
    result: bytes | None = None  # the whole new file; None while there is a problem

    def view(self) -> dict:
        out = asdict(self)
        del out["result"]
        return out | {"ok": self.result is not None, "changed": bool(self.diff)}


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


def _facts_of(point: Point) -> dict[str, str]:
    return {k: v for k, v in point.fields.items() if k not in _LINE_KEYS}


def _differences(before: dict[str, str], after: dict[str, str]) -> list[dict]:
    return [
        {"where": k, "before": before.get(k, ""), "after": after.get(k, "")}
        for k in {**after, **before}
        if before.get(k) != after.get(k)
    ]


def _entry_changes(was: Entry | None, now: Entry | None) -> list[dict]:
    """What is new in the facts; the lines are shown on their own. A new or removed point is one row."""
    if was is None or now is None:
        out = [{"where": e.name, "before": _size(was) if was else "", "after": _size(now) if now else ""}
               for e in (now or was,) if e]  # fmt: skip
        if now is None:
            return out
    else:
        out = _differences({"name": was.name} | was.fields, {"name": now.name} | now.fields)
    old = {p.id: p for p in was.points} if was else {}
    for p in now.points:
        if q := old.pop(p.id, None):
            out += [d | {"where": f"{p.id}, {d['where']}"} for d in _differences(_facts_of(q), _facts_of(p))]
        else:
            out.append({"where": p.id, "before": "", "after": f"{p.fields.get('what')} ({p.fields.get('status')})"})
    return out + [{"where": i, "before": q.fields.get("what", ""), "after": ""} for i, q in old.items()]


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
        out = _entry_changes(old.get(edit.name or ""), now.get(name))
    skills = _differences(dict(before.skills.tokens()), dict(after.skills.tokens()))
    return out + [s | {"where": f"skill {s['where']}"} for s in skills]


def _lost(old: Entry | None, entry: Entry) -> list[str]:
    """A chat that updates an entry can leave points out without saying so."""
    now = {p.id: p for p in entry.points}
    gone = [p.id for p in old.points if p.id not in now] if old else []
    unprinted = [p.id for p in old.points if p.id in now and p.fields.get("line") and not p.line
                 and not now[p.id].fields.get("line")] if old else []  # fmt: skip
    out = [f"This removes {len(gone)} point{'' if len(gone) == 1 else 's'}: {', '.join(gone)}."] if gone else []
    if unprinted:
        out.append(f"Saving these lines drops the unprinted ones kept for: {', '.join(unprinted)}. Their facts stay.")
    return out


def _nothing_new(old: Entry, entry: Entry) -> bool:
    """The text differs from the saved entry, but brings no fact and no line: an earlier answer, or nothing merged."""
    had = {(p.fields.get("line"), p.covers) for p in old.points}
    return not _entry_changes(old, entry) and all(
        (p.fields["line"], p.covers) in had for p in entry.points if p.fields.get("line")
    )


def _notes(entry: Entry, n: int) -> list[str]:
    """Why a résumé would leave the entry off with ``n`` lines in its set (``hiredra.resume.choose``)."""
    if entry.type == "job" and n == 0:
        return ["With no approved line, this job is left off every résumé."]
    if entry.type in ("project", "research") and n < MIN_PROJECT_LINES and not (entry.always or entry.achievement):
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


def _with_old_lines(new: list[str], old: Entry) -> list[str]:
    """The new text with the old lines in it: each old point that has a line keeps everything but its facts, and comes
    back if the text left it out while its line is printed. Any other line in the text is dropped."""
    blocks: list[list[str]] = [[]]
    for line in new:
        if line.startswith("#### "):
            blocks.append([])
        blocks[-1].append(line)
    had, out = {p.id: p for p in old.points if p.fields.get("line")}, blocks[0]
    for block in blocks[1:]:
        p = had.pop(block[0][5:].strip(), None)
        kept = [x for x in block if x and (x.startswith(tuple(f"- {k}:" for k in _FACT_KEYS))
                                           or not x.startswith("- " if p else tuple(f"- {k}:" for k in _LINE_KEYS)))]  # fmt: skip
        rest = [f"- {k}: {v}" for k, v in p.fields.items() if k not in _FACT_KEYS] if p else []
        out += [*kept, *rest, ""]
    for p in had.values():
        if p.line:
            out += [f"#### {p.id}", *(f"- {k}: {v}" for k, v in p.fields.items()), ""]
    return out[: _trim(out, 0, len(out))]


def _untold(entry: Entry, shown: list[Point]) -> list[str]:
    """The points with work to tell that no line in ``shown`` tells."""
    told = {p.id for p in shown} | {c for p in shown for c in p.covers}
    return [p.id for p in entry.points if p.id not in told and p.fields.get("status") != "planned"]


def _judge_lines(out: Checked, entry: Entry, old: Entry | None, approve: frozenset[str] | None,
                 banned: tuple[str, ...], avoid: Avoid | None = None) -> list[Point]:  # fmt: skip
    """Fill in the lines, what they leave untold and why the set can't be saved. Returns the points to hold back."""

    def told(p: Point, e: Entry) -> list[Point]:
        return [q for q in e.points if q.id in p.covers]

    approved = {p.line: facts(p, *told(p, old)) for p in old.lines} if old else {}
    saved = {p.fields.get("line") for p in old.points} if old else set()
    out.old_lines = [{"point": p.id, "line": p.line} for p in old.lines] if old else []
    out.max_lines = entry.max_lines
    held, shown = [], []
    for p in (p for p in entry.points if p.fields.get("line")):
        line = p.fields["line"]
        problems, warnings = check_line(p, banned, told(p, entry), avoid)
        if approved.get(p.line) == facts(p, *told(p, entry)):
            problems = []  # the owner approved it on these same facts
        open_work = [q.id for q in told(p, entry) if q.fields.get("status") != "done"]
        if p.fields.get("status") == "done" and open_work:
            warnings.append(f"also tells unfinished work ({', '.join(open_work)}); it must not read as finished")
        printed = bool(p.line) if approve is None else p.id in approve
        out.lines.append(Line(p.id, line, p.covers, printed, line not in saved, problems, warnings))
        if printed:
            shown.append(p)
            out.blocked += [f"{p.id}: {why}" for why in problems]
        if p.line and not (printed if approve is not None else p.line in approved and not problems):
            held.append(p)
    if len(shown) > entry.max_lines:
        out.blocked.append(f"{len(shown)} lines, and the limit is {entry.max_lines}: merge some, or leave some out")
    out.uncovered = _untold(entry, shown)
    return held


def check(raw: bytes, edit: Edit, *, banned: tuple[str, ...] = (), avoid: Avoid | None = None) -> Checked:
    """What would happen if ``edit`` were saved over ``raw``. Raises ``KeyError`` for a section or entry that is not
    there and ``ProfileError`` if the current file is itself broken."""
    before = library_from(raw, "the profile")
    lines, new = _lines(raw), _clean(edit.text)
    flat, approve = edit.section in FLAT, edit.approve
    old = next((e for e in before.entries if e.section == edit.section and e.name == edit.name), None)
    if edit.keep_old and old and new:
        new, approve = _with_old_lines(new, old), frozenset(p.id for p in old.lines)
    out = Checked(text="\n".join(new))
    pasted = old is not None and not edit.keep_old and new != lines[slice(*_entry(lines, edit.section, old.name))]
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
        _let_through(new, approve or frozenset())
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
        held = _judge_lines(out, entry, old, approve, banned, avoid)
        if old and pasted and entry.points and _nothing_new(old, entry):
            out.notes = ["This text has no new fact and no new line. If a chat wrote it, it is an earlier answer or the "
                         "chat merged nothing: copy the prompt again and paste the answer that comes after it."]  # fmt: skip
        if out.blocked and approve is not None:
            return out
        _hold_back(lines, held)

    out.result = _join(lines)
    final = library_from(out.result, "the profile")
    if not flat and new:
        name = new[0][4:].strip()
        entry = next(e for e in final.entries if e.section == edit.section and e.name == name)
        out.notes += _lost(old, entry) + _notes(entry, sum(x.printed for x in out.lines))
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
    avoid: Avoid | None = None,
    today: date | None = None,
) -> tuple[Checked, str | None]:
    """``(the check, the history version that holds the file as it was)``; the version is None if nothing was written
    (a problem, or no change)."""
    path = Path(path)
    with _WRITE:
        raw = _current(path, base)
        checked = check(raw, edit, banned=banned, avoid=avoid)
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


def for_update(section: str, name: str, path: Path | str = DEFAULT_PROFILE_PATH) -> dict:
    """What the prompt to update an entry needs: its saved text without its lines, its limit, the lines printed today
    and the points they leave untold."""
    raw = Path(path).read_bytes()
    text = _lines(raw)[slice(*_entry(_lines(raw), section, name))]
    entry = next(e for e in library_from(raw, path).entries if e.section == section and e.name == name)
    return {"entry": "\n".join(x for x in text if not x.startswith(tuple(f"- {k}:" for k in _LINE_KEYS))),
            "limit": entry.max_lines, "lines": [(p.id, p.line) for p in entry.lines],
            "untold": _untold(entry, entry.lines)}  # fmt: skip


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
                            "printed": [p.line.replace("**", "") for p in e.lines],
                            "text": "\n".join(lines[i:stop])})  # fmt: skip
        sections.append({"section": section, "text": None, "entries": entries})
    return {"hash": digest(raw), "updated": library.header.get("updated"), "sections": sections}
