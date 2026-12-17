"""A packet: everything prepared for one job, in one folder, and the job moved to ``tailored``.

The résumé is made by code alone (résumé maker v2): ``choose`` picks the owner's approved lines and skills for the
job from what the scorer stored, and ``page.fit_choice`` prints them in the owner's layout on one page. No model
writes a résumé line. The cover letter is still written by a model from those lines and checked by the claim gate.

``data/packets/<folder>/`` (git-ignored) holds ``cv.docx``, ``cv.pdf``, ``cover.docx``, ``cover.pdf``,
``choice.json`` (what was chosen and why), ``payload.json`` (the résumé's data, the shape the cover letter and the
form answers read) and ``claims.json`` (the claim gate's findings on the letter). Each file is recorded in the
``artifacts`` table with its sha256, the model and the prompt version. A packet whose letter needed repair is
flagged in a note on the job; it is still built, because a repaired piece uses only the profile's own words.

Which jobs get packets (``select_jobs``): ``scored`` jobs with no review reason and no packet yet, best score first.
The weights are placeholders until Step 7, so this order is provisional.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from hiredra.resume import cover
from hiredra.resume.build import write_cover
from hiredra.resume.choose import Choice, choose, needs_from_features
from hiredra.resume.claims import Gate
from hiredra.resume.library import Library
from hiredra.resume.page import fit_choice, project_heading
from hiredra.resume.payload import Candidate, CvPayload, Experience, Project
from hiredra.resume.settings import ResumeConfig, SkillDisplay
from hiredra.resume.skills import fold
from hiredra.resume.source import ProfileText
from hiredra.storage import add_artifact, add_note, get_job, set_status

_REPO_ROOT = Path(__file__).resolve().parents[2]
PACKETS_DIR = _REPO_ROOT / "data" / "packets"
CHOOSER_VERSION = "choose-v2"  # the artifacts' "prompt version" for a résumé made by code


@dataclass
class PacketResult:
    job_id: str
    folder: Path
    pages: int | None
    flags: list[str] = field(default_factory=list)
    calls: int = 0


def folder_name(job_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", job_id)[:80]


def build_gate(conn, profile: ProfileText) -> Gate:
    """The claim gate for this run: every skill name and alias in the graph (what it looks for in text), the alias
    table (so "mcp servers" is checked as "mcp"), and extraction's generic words (never a claim on their own)."""
    from hiredra.extraction import load_extraction_config

    names = {fold(r[0]) for r in conn.execute("SELECT name FROM skill_vocab")}
    aliases = {fold(r[0]): fold(r[1]) for r in conn.execute("SELECT alias, canonical FROM skill_alias")}
    generic = load_extraction_config().generic_skills
    from hiredra.resume.settings import load_resume_config

    banned = tuple(load_resume_config().banned_phrases)
    return Gate(profile, names | set(aliases), aliases=aliases, ignore=frozenset(generic), banned=banned)


def select_jobs(conn, top: int) -> list[str]:
    rows = conn.execute(
        "SELECT j.job_key FROM jobs j WHERE j.status = 'scored' AND j.review_reason IS NULL "
        "AND NOT EXISTS (SELECT 1 FROM artifacts a WHERE a.job_id = j.id AND a.kind = 'cv_docx') "
        "ORDER BY j.score DESC NULLS LAST, j.job_key LIMIT %s",
        (top,),
    )
    return [r[0] for r in rows]


def payload_from_choice(choice: Choice, candidate: Candidate) -> CvPayload:
    """The printed résumé in the payload shape (the cover letter's evidence and the form answers read it)."""
    experience = [
        Experience(company=c.entry.name, role=c.title, dates=c.entry.fields.get("dates", ""),
                   about=c.entry.fields.get("headline", ""), bullets=[x.text for x in c.lines])
        for c in choice.jobs
    ]  # fmt: skip
    projects = [
        Project(name=project_heading(c.entry), tech=c.entry.fields.get("stack", ""), bullets=[x.text for x in c.lines])
        for c in choice.projects
    ]
    return CvPayload(candidate=candidate, experience=experience, projects=projects)


def _record(conn, job_id: str, kind: str, path: Path, model: str | None, prompt: str | None) -> None:
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    rel = path.resolve().relative_to(_REPO_ROOT).as_posix() if path.resolve().is_relative_to(_REPO_ROOT) else str(path)
    add_artifact(conn, job_id, kind, rel, digest, model=model, prompt_version=prompt)


def build_packet(
    conn,
    job_id: str,
    *,
    profile: ProfileText,
    library: Library,
    candidate,
    gate: Gate,
    caller,
    display: SkillDisplay,
    cfg: ResumeConfig,
    out_root: Path = PACKETS_DIR,
    rebuild: bool = False,
) -> PacketResult:
    """``rebuild`` remakes the packet of a job already ``tailored`` (new files, new artifact rows)."""
    job = get_job(conn, job_id)
    allowed = ("scored", "tailored") if rebuild else ("scored",)
    if job is None or job["status"] not in allowed:
        raise ValueError(
            f"{job_id}: a packet needs a scored job (it is {job and job['status']}; --rebuild for tailored)"
        )
    if not job.get("score_features"):
        raise ValueError(f"{job_id}: no stored score features to choose résumé lines from")
    before = caller.calls
    folder = out_root / folder_name(job_id)
    folder.mkdir(parents=True, exist_ok=True)

    needs = needs_from_features(
        job["score_features"], title=job.get("title") or "", description=job.get("description") or ""
    )
    cv_files = fit_choice(choose(library, needs, display), library, folder, name="cv")
    payload = payload_from_choice(cv_files.choice, candidate)
    letter, cover_claims, cover_flags = cover.write_letter(job, profile, payload, gate, caller, cfg)
    cover_files = write_cover(letter, folder)

    chosen = {**cv_files.choice.to_dict(), "fit": {"size": cv_files.size, "pages": cv_files.pages},
              "dropped_to_fit": cv_files.dropped}  # fmt: skip
    (folder / "choice.json").write_text(json.dumps(chosen, indent=1, ensure_ascii=False), encoding="utf-8")
    (folder / "payload.json").write_text(payload.model_dump_json(indent=1), encoding="utf-8")
    (folder / "claims.json").write_text(json.dumps({"cover": cover_claims}, indent=1), encoding="utf-8")

    model = cfg.model
    with conn.transaction():
        _record(conn, job_id, "cv_docx", cv_files.docx, None, CHOOSER_VERSION)
        if cv_files.pdf:
            _record(conn, job_id, "cv_pdf", cv_files.pdf, None, CHOOSER_VERSION)
        _record(conn, job_id, "cover_docx", cover_files.docx, model, cover.PROMPT_VERSION)
        if cover_files.pdf:
            _record(conn, job_id, "cover_pdf", cover_files.pdf, model, cover.PROMPT_VERSION)
        _record(conn, job_id, "choice", folder / "choice.json", None, CHOOSER_VERSION)
        _record(conn, job_id, "payload", folder / "payload.json", None, None)
        _record(conn, job_id, "claims", folder / "claims.json", None, None)
        flags = sorted({f"cover:{f}" for f in cover_flags})
        if cv_files.pages is not None and cv_files.pages > 1:
            flags.append("page_overflow")
        if cv_files.pdf is None:
            flags.append("no_pdf")
        if flags:
            add_note(conn, job_id, "packet: " + ", ".join(flags))
        if job["status"] == "scored":
            set_status(conn, job_id, "tailored")
    return PacketResult(job_id, folder, cv_files.pages, flags, caller.calls - before)
