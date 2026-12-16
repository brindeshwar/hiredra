"""Choose a résumé's content for one job, by code alone (résumé maker v2, step 3).

No model writes anything here: every printed sentence is an approved ``line`` from the profile, word for word. Code
decides which lines, in which order, which terms are bold, and the skills section. The input is what the scorer
already stored for the job (``score_features``): for each skill the job asks for, the owner skill it matched
(``nearest``), how well (``fit``), its weight (required 1, good to have less) and its band (have / adjacent / gap).

* Jobs (``type: job``): every printed line, in the profile's order: a fixed list (decision #67), under the title
  the profile gives for the job's domain (``titles: agent_llm=AI Engineer; backend=Software Engineer``).
* Projects and research: entries with ``order`` come first, in that order; the rest by how much of the job their
  chosen lines cover together (each job skill counted once, so a skill every project has, such as Python, does not
  decide the order); at most ``max_projects``. Inside one: the best scope line, then for each other slot the
  variant that adds the most job skills the project's earlier lines don't already show; a slot with no match is
  left out (#66). A ``pin: yes`` variant always wins its slot.
* Bold: at most two terms per line, the job's matched skills that the line names; a skill is bold at most once
  per entry, so one term is not repeated in bold down a section.
* Skills: the profile's core skill groups are always printed. A job skill the owner has (the scorer's ``have``
  band, Strong or Working only) moves to, or is added at, the front of its group, required ones first, in the
  job's own spelling when the posting writes the same term. Over the cap, added nice-to-haves drop first; core
  skills and required matches never drop. A job skill the owner lacks is never printed, however close.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from hiredra.resume.library import SLOTS, Entry, Library, Point
from hiredra.resume.settings import SkillDisplay

BOLD_PER_LINE = 2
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
    score: float


@dataclass
class SkillItem:
    token: str
    text: str
    source: str  # core | job-required | job-nice | core+job-required | core+job-nice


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
                {"group": g, "items": [{"text": i.text, "token": i.token, "source": i.source} for i in items]}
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


def choose_project(entry: Entry, needs: JobNeeds, display: SkillDisplay) -> ChosenEntry:
    picked: list[tuple[str, Point]] = []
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
                return sum(k.credit for k in matched if k not in covered), score, -t[0]

            best = max(enumerate(variants), key=key)[1]
            if slot != "scope" and line_score(best, needs)[0] <= 0:
                continue
        picked.append((slot, best))
        covered.update(line_score(best, needs)[1])
    used: set[str] = set()
    lines = [_chosen(p, slot, needs, display, used) for slot, p in picked]
    return ChosenEntry(entry, "", lines, sum(k.credit for k in covered))


def _group_for(token: str, groups: list[tuple[str, list[SkillItem]]], display: SkillDisplay) -> int:
    """The group whose core skills most often share ``token``'s display category; the last group when none do."""
    cat = display.category_of(token)
    votes = Counter(gi for gi, (_, items) in enumerate(groups) for i in items if display.category_of(i.token) == cat)
    return votes.most_common(1)[0][0] if votes else len(groups) - 1


def _spelling(needs: JobNeeds, k: JobSkill, token: str, display: SkillDisplay) -> str:
    """The posting's own spelling when the job asked for exactly this skill and writes it with capitals."""
    shown = display.display(token)
    if fold(k.skill) != fold(token):
        return shown
    for term in (shown, token):
        m = _find(needs.text, term)
        if m and m.group(0) != m.group(0).lower():
            return m.group(0)
    return shown


def choose_skills(
    lib: Library, needs: JobNeeds, display: SkillDisplay, *, cap: int = 12
) -> list[tuple[str, list[SkillItem]]]:
    claimable = [*lib.skills.tiers["strong"], *lib.skills.tiers["working"]]
    by_fold = {fold(t): t for t in claimable}
    groups = [(label, [SkillItem(t, display.display(t), "core") for t in tokens]) for label, tokens in lib.skill_groups]
    if not groups:  # no core groups in the profile: one group per display category, filled by the job alone
        groups = [(c, []) for c in display.categories]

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
        text = _spelling(needs, k, token, display)
        found = next(((gi, it) for gi, (_, items) in enumerate(groups) for it in items if it.token == token), None)
        if found:
            gi, item = found
            groups[gi][1].remove(item)
            front[gi].append(SkillItem(token, text, f"core+{src}"))
        else:
            front[_group_for(token, groups, display)].append(SkillItem(token, text, src))

    out = []
    for gi, (label, items) in enumerate(groups):
        merged = front[gi] + items
        while len(merged) > cap:
            nice = [i for i in merged if i.source == "job-nice"]
            if not nice:
                break
            merged.remove(nice[-1])
        if merged:
            out.append((label, merged))
    return out


def choose(
    lib: Library, needs: JobNeeds, display: SkillDisplay, *, max_projects: int = 4, skills_cap: int = 12
) -> Choice:
    jobs = []
    for e in lib.of_type("job"):
        if e.lines:
            used: set[str] = set()
            lines = [_chosen(p, p.slot, needs, display, used) for p in e.lines]
            jobs.append(ChosenEntry(e, title_for(e, needs.domain), lines, max((x.score for x in lines), default=0.0)))

    found = [choose_project(e, needs, display) for e in lib.of_type("project", "research") if e.lines]
    index = {id(c): i for i, c in enumerate(found)}

    def rank(c: ChosenEntry) -> tuple:
        order = c.entry.fields.get("order")
        return (0, int(order)) if order else (1, 0), -c.score, index[id(c)]

    ranked = sorted(found, key=rank)
    return Choice(
        jobs=jobs,
        projects=ranked[:max_projects],
        skills=choose_skills(lib, needs, display, cap=skills_cap),
        left_out=[c.entry.name for c in ranked[max_projects:]],
    )
