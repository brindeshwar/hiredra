"""Choose a résumé's content for one job, by code alone (résumé maker v2, step 3).

No model writes anything here: every printed sentence is an approved ``line`` from the profile, word for word. Code
decides which lines, in which order, which terms are bold, and the skills section. The input is what the scorer
already stored for the job (``score_features``): for each skill the job asks for, the owner skill it matched
(``nearest``), how well (``fit``), its weight (required 1, good to have less) and its band (have / adjacent / gap).

* Jobs (``type: job``): every printed line, in the profile's order: a fixed list (decision #67), under the title
  the profile gives for the job's domain (``titles: agent_llm=AI Engineer; backend=Software Engineer``).
* Projects and research: entries with ``order`` come first, in that order; then, one at a time, the project whose
  chosen lines add the most job skills the page does not already show (the job entries and the projects chosen
  before it; each job skill counted once, so Python, on every entry, does not decide the order, and a project that
  retells a job is not picked for skills the job already shows); at most ``max_projects``. Inside one: the best
  scope line, then for each other slot the variant that adds the most job skills not yet shown; a slot with no
  match is left out (#66). A ``pin: yes`` variant always wins its slot. A one-line project reads as filler: one
  without ``order`` that would print fewer than ``MIN_PROJECT_LINES`` lines is not printed, and one with ``order``
  (always printed) fills up to it with its first unmatched slots.
* Bold: at most two terms per line, the job's matched skills that the line names; a skill is bold at most once
  per entry, so one term is not repeated in bold down a section.
* Skills: the profile's core skill groups are always printed, in the owner's spelling. A job skill the owner has
  (the scorer's ``have`` band, Strong or Working only) moves to the front of its group when it is core. When it is
  not core it is added at the front, required ones first, only if (a) a line on the page shows it (the line's
  skills list it, or its text names it), (b) nothing printed already covers it (a group's own name, an item whose
  words contain it, or an item with the same, not generic, first word: "Vector Databases" covers "Vector search"),
  and (c) its group still fits in as many printed lines as the core skills alone take (``line_chars`` characters a
  line). A job skill the owner lacks is never printed, however close.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from hiredra.resume.library import SLOTS, Entry, Library, Point
from hiredra.resume.settings import SkillDisplay

BOLD_PER_LINE = 2
MIN_PROJECT_LINES = 2
LINE_CHARS = 92  # characters of a skills row on one printed line: measured in the owner's layout, Arial 9.5 pt
# A shared first word that does not make two skills the same ("AI Agents" does not cover "AI Safety").
_GENERIC_FIRST = frozenset({"ai", "data", "machine", "deep", "model", "computer", "software", "web", "cloud", "system"})
_BOLD = re.compile(r"\*\*(.+?)\*\*")


def fold(name: str) -> str:
    """One spelling for comparing a profile token ("llm-integration") with a graph name ("llm integration")."""
    return " ".join(name.lower().replace("-", " ").split())


def _find(text: str, term: str) -> re.Match[str] | None:
    """``term`` in ``text`` as whole words, any case; a hyphen in the term also matches a space."""
    if not term.strip():
        return None
    words = re.escape(term.lower()).replace(r"\-", "[- ]").replace(r"\ ", "[- ]")
    return re.search(rf"(?<![A-Za-z0-9+#]){words}(?![A-Za-z0-9+#])", text, re.IGNORECASE)


@dataclass(frozen=True)
class JobSkill:
    skill: str  # the job's skill, canonical name
    nearest: str  # the owner skill the scorer matched it to
    fit: float  # 0..1, after the scorer's thresholds
    weight: float  # 1 for required, less for good to have
    required: bool
    band: str  # have | adjacent | gap

    @property
    def credit(self) -> float:
        return self.weight * self.fit


@dataclass(frozen=True)
class JobNeeds:
    skills: tuple[JobSkill, ...]
    domain: str = ""
    text: str = ""  # the posting's title and description, for its own spelling of a skill


def needs_from_features(features: dict, *, title: str = "", description: str = "") -> JobNeeds:
    rows = features.get("skills") or []
    skills = tuple(
        JobSkill(
            skill=str(r["skill"]),
            nearest=str(r.get("nearest") or ""),
            fit=float(r.get("fit") or 0.0),
            weight=float(r.get("w") or 0.0),
            required=r.get("req") == "required",
            band=str(r.get("band") or ""),
        )
        for r in rows
        if r.get("skill")
    )
    return JobNeeds(skills, str(features.get("domain_bucket") or ""), f"{title}\n{description or ''}")


@dataclass
class ChosenLine:
    point: str
    slot: str
    text: str  # the approved line, with the bold chosen for this job
    score: float
    matched: list[str]  # the job skills this line answers


@dataclass
class ChosenEntry:
    entry: Entry
    title: str  # a job's role title for this job; "" for a project
    lines: list[ChosenLine]
    score: float  # for a project: the credit of the job skills it adds to the page
    covered: set[JobSkill] = field(default_factory=set)  # the job skills its lines answer
    raw: float = 0.0  # the credit of all of them, shown elsewhere or not


@dataclass
class SkillItem:
    token: str
    text: str
    source: str  # core | job-required | job-nice | core+job-required | core+job-nice
    evidence: tuple[str, ...] = ()  # an added skill: the printed lines that show it, as "entry / point"


@dataclass
class Choice:
    jobs: list[ChosenEntry]
    projects: list[ChosenEntry]
    skills: list[tuple[str, list[SkillItem]]]
    left_out: list[str] = field(default_factory=list)  # projects not chosen, best first

    def to_dict(self) -> dict:
        def entry(c: ChosenEntry) -> dict:
            return {
                "name": c.entry.name,
                "title": c.title,
                "order": c.entry.fields.get("order", ""),
                "score": round(c.score, 3),
                "lines": [
                    {"point": x.point, "slot": x.slot, "score": round(x.score, 3), "matched": x.matched, "text": x.text}
                    for x in c.lines
                ],
            }

        return {
            "jobs": [entry(c) for c in self.jobs],
            "projects": [entry(c) for c in self.projects],
            "projects_left_out": self.left_out,
            "skills": [
                {
                    "group": g,
                    "items": [
                        {"text": i.text, "token": i.token, "source": i.source, "evidence": list(i.evidence)}
                        for i in items
                    ],
                }
                for g, items in self.skills
            ],
        }


def line_score(point: Point, needs: JobNeeds) -> tuple[float, list[JobSkill]]:
    """How much of the job a line answers: the summed credit of the job skills matched to one of its skills."""
    mine = {fold(s) for s in point.skills}
    matched = [k for k in needs.skills if k.credit > 0 and (fold(k.nearest) in mine or fold(k.skill) in mine)]
    return sum(k.credit for k in matched), matched


def embolden(text: str, matched: list[JobSkill], display: SkillDisplay, used: set[str] | None = None) -> str:
    """The line with its old bold removed and at most ``BOLD_PER_LINE`` matched terms made bold, strongest first.
    ``used`` holds the skills already bold in this entry; they are skipped, and the ones bolded here are added."""
    plain = _BOLD.sub(r"\1", text)
    used = set() if used is None else used
    spans: list[tuple[int, int]] = []
    for k in sorted(matched, key=lambda k: -k.credit):
        if fold(k.nearest) in used:
            continue
        for term in (display.display(k.nearest), k.nearest, k.skill):
            m = _find(plain, term)
            if m and not any(m.start() < b and a < m.end() for a, b in spans):
                spans.append(m.span())
                used.add(fold(k.nearest))
                break
        if len(spans) == BOLD_PER_LINE:
            break
    for a, b in sorted(spans, reverse=True):
        plain = f"{plain[:a]}**{plain[a:b]}**{plain[b:]}"
    return plain


def title_for(entry: Entry, domain: str) -> str:
    """``titles: agent_llm=AI Engineer; backend=Software Engineer`` picks by domain; a plain value is the title."""
    raw = entry.fields.get("titles", "")
    if "=" not in raw:
        return raw
    pairs: dict[str, str] = {}
    for part in raw.split(";"):
        key, sep, value = part.partition("=")
        if sep:
            pairs[key.strip()] = value.strip()
    return pairs.get(domain) or next(iter(pairs.values()), "")


def _chosen(p: Point, slot: str, needs: JobNeeds, display: SkillDisplay, used: set[str]) -> ChosenLine:
    score, matched = line_score(p, needs)
    return ChosenLine(p.id, slot, embolden(p.line, matched, display, used), score, [k.skill for k in matched])


def choose_project(
    entry: Entry,
    needs: JobNeeds,
    display: SkillDisplay,
    shown: frozenset[JobSkill] = frozenset(),
    *,
    min_lines: int = 0,
) -> ChosenEntry:
    """``shown``: the job skills the page already shows; a line is chosen for what it adds beyond them.
    ``min_lines``: when fewer slots match, the first unmatched slots fill up to it, in slot order (a project that is
    always printed never prints a single line)."""
    picked: list[tuple[str, Point]] = []
    unmatched: list[tuple[str, Point]] = []
    covered: set[JobSkill] = set()
    for slot in SLOTS:
        variants = [p for p in entry.lines if p.slot == slot]
        if not variants:
            continue
        pinned = [p for p in variants if p.pinned]
        if pinned:
            best = pinned[0]
        else:
            # The variant adding the most job skills not already shown by this project's earlier lines; then the
            # best match overall; then file order.
            def key(t: tuple[int, Point]) -> tuple[float, float, int]:
                score, matched = line_score(t[1], needs)
                return sum(k.credit for k in matched if k not in covered and k not in shown), score, -t[0]

            best = max(enumerate(variants), key=key)[1]
            if slot != "scope" and line_score(best, needs)[0] <= 0:
                unmatched.append((slot, best))
                continue
        picked.append((slot, best))
        covered.update(line_score(best, needs)[1])
    picked += unmatched[: max(0, min_lines - len(picked))]
    picked.sort(key=lambda t: SLOTS.index(t[0]))
    used: set[str] = set()
    lines = [_chosen(p, slot, needs, display, used) for slot, p in picked]
    new = sum(k.credit for k in covered if k not in shown)
    return ChosenEntry(entry, "", lines, new, covered, sum(k.credit for k in covered))


def _group_for(token: str, groups: list[tuple[str, list[SkillItem]]], display: SkillDisplay) -> int:
    """The group whose core skills most often share ``token``'s display category; the last group when none do."""
    cat = display.category_of(token)
    votes = Counter(gi for gi, (_, items) in enumerate(groups) for i in items if display.category_of(i.token) == cat)
    return votes.most_common(1)[0][0] if votes else len(groups) - 1


def _text(needs: JobNeeds, k: JobSkill, token: str, display: SkillDisplay) -> str:
    """An added skill's printed name: the owner's display name; else the posting's spelling of exactly this skill
    when it has a capital past its first letter ("GraphQL", not a sentence's first word); else the plain name, in
    title case when it is several words."""
    if token in display.name:
        return display.name[token]
    shown = display.display(token)
    if fold(k.skill) == fold(token):
        m = _find(needs.text, shown)
        if m and any(ch.isupper() for ch in m.group(0)[1:]):
            return m.group(0)
    return shown.title() if " " in shown and shown == shown.lower() else shown


def _words(text: str) -> list[str]:
    return [w[:-1] if len(w) > 3 and w.endswith("s") else w for w in re.findall(r"[a-z0-9.+#]+", text.lower())]


def _covered(text: str, labels: set[str], printed: list[str]) -> bool:
    """Whether ``text`` says nothing the section does not: a group's own name, an item whose words contain it
    ("GitHub" in "GitHub Actions", "LLMs" in "LLM Evaluation"), or an item with the same specific first word."""
    words = _words(text)
    if not words or fold(text) in labels:
        return True
    for other in printed:
        theirs = _words(other)
        if set(words) <= set(theirs) or (theirs and words[0] == theirs[0] and words[0] not in _GENERIC_FIRST):
            return True
    return False


def _rows(texts: list[str], width: int) -> int:
    """Printed lines a skills row takes, wrapping ``"a, b, c"`` on spaces at ``width`` characters."""
    rows, used = 1, 0
    for word in ", ".join(texts).split(" "):
        if used and used + 1 + len(word) > width:
            rows, used = rows + 1, len(word)
        else:
            used += (1 if used else 0) + len(word)
    return rows


def _evidence(token: str, text: str, points: list[tuple[str, Point]]) -> tuple[str, ...]:
    return tuple(f"{name} / {p.id}" for name, p in points if token in p.skills or _find(_BOLD.sub(r"\1", p.line), text))


def choose_skills(
    lib: Library,
    needs: JobNeeds,
    display: SkillDisplay,
    points: list[tuple[str, Point]],
    *,
    line_chars: int = LINE_CHARS,
) -> list[tuple[str, list[SkillItem]]]:
    """``points``: the lines printed on the page, ``(entry name, point)``, the evidence an added skill needs."""
    claimable = [*lib.skills.tiers["strong"], *lib.skills.tiers["working"]]
    by_fold = {fold(t): t for t in claimable}
    groups = [(label, [SkillItem(t, display.display(t), "core") for t in tokens]) for label, tokens in lib.skill_groups]
    if not groups:  # no core groups in the profile: one group per display category, filled by the job alone
        groups = [(c, []) for c in display.categories]
    labels = {fold(label) for label, _ in groups}
    allowed = [_rows([i.text for i in items], line_chars) if items else 1 for _, items in groups]

    front: dict[int, list[SkillItem]] = {gi: [] for gi in range(len(groups))}
    wanted = sorted(
        (k for k in needs.skills if k.band == "have" and fold(k.nearest) in by_fold),
        key=lambda k: (not k.required, -k.credit),
    )
    seen: set[str] = set()
    for k in wanted:
        token = by_fold[fold(k.nearest)]
        if token in seen or token in display.hide:
            continue
        seen.add(token)
        src = "job-required" if k.required else "job-nice"
        found = next(((gi, it) for gi, (_, items) in enumerate(groups) for it in items if it.token == token), None)
        if found:
            gi, item = found
            groups[gi][1].remove(item)
            front[gi].append(SkillItem(token, item.text, f"core+{src}"))
            continue
        text = _text(needs, k, token, display)
        evidence = _evidence(token, text, points)
        printed = [i.text for gi in front for i in front[gi]] + [i.text for _, items in groups for i in items]
        if not evidence or _covered(text, labels, printed):
            continue
        gi = _group_for(token, groups, display)
        candidate = [*front[gi], SkillItem(token, text, src, evidence), *groups[gi][1]]
        if _rows([i.text for i in candidate], line_chars) <= allowed[gi]:
            front[gi].append(candidate[len(front[gi])])

    return [(label, front[gi] + items) for gi, (label, items) in enumerate(groups) if front[gi] + items]


def choose(
    lib: Library, needs: JobNeeds, display: SkillDisplay, *, max_projects: int = 4, line_chars: int = LINE_CHARS
) -> Choice:
    jobs = []
    for e in lib.of_type("job"):
        if e.lines:
            used: set[str] = set()
            lines = [_chosen(p, p.slot, needs, display, used) for p in e.lines]
            covered = {k for p in e.lines for k in line_score(p, needs)[1]}
            score = max((x.score for x in lines), default=0.0)
            jobs.append(ChosenEntry(e, title_for(e, needs.domain), lines, score, covered))
    shown = frozenset(k for c in jobs for k in c.covered)

    entries = [e for e in lib.of_type("project", "research") if e.lines]
    index = {e.name: i for i, e in enumerate(entries)}
    ordered = sorted((e for e in entries if e.fields.get("order")), key=lambda e: int(e.fields["order"]))
    projects: list[ChosenEntry] = []
    for e in ordered:
        projects.append(choose_project(e, needs, display, shown, min_lines=MIN_PROJECT_LINES))
        shown |= projects[-1].covered

    def rank(c: ChosenEntry) -> tuple:
        return -c.score, -c.raw, index[c.entry.name]

    rest = [e for e in entries if not e.fields.get("order")]
    while rest:
        tried = sorted((choose_project(e, needs, display, shown) for e in rest), key=rank)
        fit = [c for c in tried if len(c.lines) >= MIN_PROJECT_LINES]
        if len(projects) >= max_projects or not fit:
            left_out = [c.entry.name for c in tried]
            break
        projects.append(fit[0])
        shown |= fit[0].covered
        rest.remove(fit[0].entry)
    else:
        left_out = []

    chosen = {(c.entry.name, x.point) for c in [*jobs, *projects] for x in c.lines}
    points = [(e.name, p) for e in [*lib.of_type("job"), *entries] for p in e.lines if (e.name, p.id) in chosen]
    return Choice(
        jobs=jobs,
        projects=projects,
        skills=choose_skills(lib, needs, display, points, line_chars=line_chars),
        left_out=left_out,
    )
