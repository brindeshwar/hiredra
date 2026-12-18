"""The profile as plain text, for the steps that need prose: the cover letter, the claim gate and the form answers.

There is one profile, ``data/profile/profile.md``, and one reader, ``hiredra.resume.library``. This only reshapes what
that reader returns. An entry's bullets are its approved lines and nothing else: a fact the owner has not approved as a
sentence (a point without a line, ``print: no``, a ``note``) never reaches a prompt or counts as a source for a claim,
and an entry with no approved line is left out. ``Never claim`` and the framing become the standing rules.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from hiredra.profile import DEFAULT_PROFILE_PATH, ProfileSkills
from hiredra.resume import library as lib
from hiredra.resume.payload import Candidate, CvPayload, Education, Experience, Project, SkillGroup


@dataclass
class Entry:
    section: str  # experience | projects
    heading: str  # "Name — role, dates" or "Name — tagline": the reference a claim check points at
    name: str
    role: str = ""  # experience: the titles; projects: the tagline
    dates: str = ""
    intro: str = ""
    bullets: list[str] = field(default_factory=list)
    stack: str = ""
    url: str = ""


@dataclass
class ProfileText:
    candidate: Candidate
    education: list[Education]
    entries: list[Entry]  # jobs, then projects by their ``order``
    guidance: list[str]  # steers the writer, never printed
    rules: list[str]  # the standing rules
    skills: ProfileSkills

    def section(self, name: str) -> list[Entry]:
        return [e for e in self.entries if e.section == name]


def all_titles(value: str) -> str:
    """``agent_llm=AI Engineer; backend=Software Engineer`` -> "AI Engineer / Software Engineer"."""
    titles = [part.partition("=")[2].strip() or part.strip() for part in value.split(";") if part.strip()]
    return " / ".join(dict.fromkeys(titles))


def _entry(e: lib.Entry) -> Entry:
    f = e.fields
    job = e.type == "job"
    role = all_titles(f["titles"]) if job else f["tagline"]
    return Entry(
        section="experience" if job else "projects",
        heading=f"{e.name} — {role}, {f['dates']}" if job else f"{e.name} — {role}",
        name=e.name,
        role=role,
        dates=f.get("dates", ""),
        intro=f.get("about", ""),
        bullets=[p.line for p in e.lines],
        stack=f.get("stack", ""),
        url=f.get("links", "").split(",")[0].strip(),
    )


def _education(e: lib.Entry) -> Education:
    year = re.search(r"\d{4}$", e.fields["dates"])
    return Education(title=e.name, org=e.fields["school"], year=year.group(0) if year else "",
                     description=e.fields.get("detail") or e.fields.get("grade", ""))  # fmt: skip


def profile_text(library: lib.Library) -> ProfileText:
    h, guidance = library.header, library.guidance
    projects = sorted(library.of_type("project", "research"), key=lambda e: int(e.fields.get("order", "99")))
    rules = [f"Never claim: {x}" for x in library.never_claim]
    if framing := guidance.get("framing"):
        rules.append(f"Framing: {framing}")
    return ProfileText(
        candidate=Candidate(name=h["name"], location=h.get("city", ""),
                            **{k: h.get(k, "") for k in ("email", "phone", "linkedin", "github", "portfolio")}),
        education=[_education(e) for e in library.of_type("education")],
        entries=[_entry(e) for e in [*library.of_type("job"), *projects] if e.lines],
        guidance=[f"{k}: {v}" for k, v in guidance.items() if not k.startswith("skill-group-") and k != "framing"],
        rules=rules,
        skills=library.skills,
    )  # fmt: skip


def read_profile(path: Path | str = DEFAULT_PROFILE_PATH) -> ProfileText:
    return profile_text(lib.read_library(path))


def format_dates(text: str) -> str:
    """The profile's dates as printed: "Aug 2026 - present" -> "Aug 2026 - Present"."""
    return text.replace("present", "Present")


def first_sentence(text: str) -> str:
    return re.split(r"(?<=[.!?])\s", text.strip(), maxsplit=1)[0]


def display(token: str) -> str:
    """A skill token as a reader sees it: "llm-integration" -> "LLM integration" comes with the display table in
    the tailoring step; here hyphens become spaces."""
    return token.replace("-", " ")


def baseline_payload(profile: ProfileText, *, bullets: int = 3, projects: int = 3) -> CvPayload:
    """A résumé straight from the profile, no model involved: every entry's first lines, as written. It is the
    renderer's test input; every word is the owner's own."""
    return CvPayload(
        candidate=profile.candidate,
        experience=[
            Experience(
                company=e.name,
                role=e.role.split(" / ")[0],
                dates=format_dates(e.dates),
                about=first_sentence(e.intro),
                bullets=e.bullets[:bullets],
            )
            for e in profile.section("experience")
        ],
        projects=[
            Project(
                name=e.name,
                tagline=e.role[:1].upper() + e.role[1:],
                bullets=e.bullets[: max(1, bullets - 1)],
                url=e.url,
            )
            for e in profile.section("projects")[:projects]
        ],
        education=profile.education,
        skills=[
            SkillGroup(category="Core", items=[display(t) for t in profile.skills.tiers["strong"][:22]]),
            SkillGroup(category="Working knowledge", items=[display(t) for t in profile.skills.tiers["working"][:18]]),
        ],
    )
