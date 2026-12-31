"""A packet: everything prepared for one job, in one folder, and the job moved to ``tailored``.

The résumé is made by code alone (résumé maker v2): ``choose`` picks the owner's approved lines and skills for the
job from what the scorer stored, and ``page.fit_choice`` prints them in the owner's layout on one page. No model
writes a résumé line. The cover letter is still written by a model from those lines and checked by the claim gate.

``data/packets/<folder>/`` (git-ignored) holds ``cv.docx``, ``cv.pdf``, ``cover.docx``, ``cover.pdf``,
``choice.json`` (what was chosen and why), ``payload.json`` (the résumé's data, the shape the cover letter and the
form answers read) and ``claims.json`` (the claim gate's findings on the letter). Each file is recorded in the
``artifacts`` table with its sha256, the model and the prompt version. A packet whose letter needed repair is
flagged in a note on the job; it is still built, because a repaired piece uses only the profile's own words.

Which jobs get packets: ``candidates`` (the promoted jobs not known to be closed, best score first), then
``open_jobs`` looks each one up on its company's board just before its packet is made. A closed job never gets one.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from hiredra.liveness import GONE, BoardCheck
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
from hiredra.resume.words import FULL_STACK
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
    from hiredra.resume.words import load_avoid

    banned = tuple(load_resume_config().banned_phrases)
    return Gate(profile, names | set(aliases), aliases=aliases, ignore=frozenset(generic), banned=banned,
                avoid=load_avoid())  # fmt: skip


def candidates(conn, apply_line: float | None, unchecked_days: int) -> list[str]:
    """The jobs that may get a packet, best score first: released by the owner, or at or above the apply line with no
    review reason (D13). Left out: a job recorded as closed, and one with no company board to look it up on
    (Indeed, LinkedIn) last seen more than ``unchecked_days`` ago, unless the owner released it."""
    rows = conn.execute(
        "SELECT j.job_key FROM jobs j WHERE j.status = 'scored' AND j.closed_at IS NULL "
        "AND (j.released_at IS NOT NULL OR (j.review_reason IS NULL AND j.score >= %s "
        "     AND (j.board_id IS NOT NULL OR j.last_seen_at >= now() - make_interval(days => %s)))) "
        "AND NOT EXISTS (SELECT 1 FROM artifacts a WHERE a.job_id = j.id AND a.kind = 'cv_docx') "
        "ORDER BY j.score DESC NULLS LAST, j.job_key",
        (apply_line, unchecked_days),
    )
    return [r[0] for r in rows]


def new_since(conn) -> datetime | None:
    """When the latest run from the app's Run button began: what was scored after it is new to the owner (#82)."""
    row = conn.execute("SELECT max(started_at) FROM runs WHERE kind = 'whole'").fetchone()
    return row[0]


def new_jobs(conn, apply_line: float | None, since: datetime) -> list[tuple[str, bool]]:
    """``(job, has a packet)`` for the good jobs first scored after ``since`` that the owner has not decided on, best
    first: the New list of the Run page (``hiredra.runlist``). A re-score of an older job does not make it new."""
    from hiredra.runlist import FIRST_SCORED, GOOD

    rows = conn.execute(
        f"SELECT j.job_key, j.status <> 'scored' FROM jobs j WHERE {GOOD} AND {FIRST_SCORED} "
        "ORDER BY j.score DESC NULLS LAST, j.job_key",
        {"line": apply_line, "since": since},
    )
    return [(r[0], r[1]) for r in rows]


def want(conn, jobs: Iterable[str], *, ahead: bool = False) -> int:
    """Put jobs on the list waiting for a packet (#84): the one the owner opened, or the next ones (``ahead``). A job
    opened that was already waiting as one ahead moves up. Returns how many are waiting now."""
    with conn.transaction():
        for key in jobs:
            conn.execute(
                "INSERT INTO packet_wants (job_id, ahead) SELECT id, %s FROM jobs WHERE job_key = %s "
                "ON CONFLICT (job_id) DO UPDATE SET ahead = packet_wants.ahead AND EXCLUDED.ahead, "
                "asked_at = CASE WHEN EXCLUDED.ahead THEN packet_wants.asked_at ELSE now() END",
                (ahead, key),
            )
    return conn.execute("SELECT count(*) FROM packet_wants").fetchone()[0]


#: a packet takes a minute; a job taken longer ago than this was left by a process that died, and is taken again
STALE = "15 minutes"


def take_wanted(conn) -> tuple[str, bool] | None:
    """The next job waiting for a packet, marked as being made: ``(job, opened by the owner)``. Opened ones first, in
    the order opened; then the ones ahead, best score first."""
    row = conn.execute(
        "UPDATE packet_wants SET taken_at = now() WHERE job_id = (SELECT w.job_id FROM packet_wants w "
        f"JOIN jobs j ON j.id = w.job_id WHERE w.taken_at IS NULL OR w.taken_at < now() - interval '{STALE}' "
        "ORDER BY w.ahead, CASE WHEN w.ahead THEN NULL ELSE w.asked_at END, j.score DESC NULLS LAST, j.job_key "
        "LIMIT 1 FOR UPDATE OF w SKIP LOCKED) RETURNING job_id, ahead"
    ).fetchone()
    if row is None:
        return None
    key = conn.execute("SELECT job_key FROM jobs WHERE id = %s", (row[0],)).fetchone()[0]
    return key, not row[1]


def done_wanted(conn, job: str) -> None:
    conn.execute("DELETE FROM packet_wants WHERE job_id = (SELECT id FROM jobs WHERE job_key = %s)", (job,))


def wanted_open(conn) -> bool:
    """Whether a job waits that no process is making."""
    return bool(conn.execute(
        f"SELECT EXISTS (SELECT 1 FROM packet_wants WHERE taken_at IS NULL OR taken_at < now() - interval '{STALE}')"
    ).fetchone()[0])  # fmt: skip


def wanted_first(conn, jobs: Iterable[str], asked: set[str]) -> Iterator[str]:
    """The waiting jobs before each next one of ``jobs``, so a job the owner opens is made next even while a run's
    packets are being made. A job opened by the owner is added to ``asked``. The one handed out stays on the list
    until the next is asked for, or this ends: by then its packet is made, failed or not needed."""
    rest = iter(jobs)
    taken: str | None = None
    try:
        while True:
            if taken is not None:
                done_wanted(conn, taken)
                taken = None
            if (w := take_wanted(conn)) is not None:
                taken, opened = w
                if opened:
                    asked.add(taken)
                yield taken
                continue
            key = next(rest, None)
            if key is None:
                return
            yield key
    finally:
        if taken is not None:
            done_wanted(conn, taken)


def first_page(conn, apply_line: float | None, since: datetime, size: int) -> Iterator[str]:
    """The jobs among the best ``size`` new ones that still need a packet, best first. Asked again after each one, so
    when a job turns out closed the next best takes its place."""
    tried: set[str] = set()
    while job := next(
        (j for j, ready in new_jobs(conn, apply_line, since)[:size] if not ready and j not in tried), None
    ):
        tried.add(job)
        yield job


def open_jobs(conn, jobs: Iterable[str], boards: BoardCheck, unchecked_days: int, *, asked: bool | set[str] = False,
              say: Callable[[str], None] = print) -> Iterator[tuple[str, str | None]]:  # fmt: skip
    """``(job, label)`` for each job that may get a packet now, looked up as it is asked for. A job gone from its
    board is dropped. One that can't be checked passes only when seen within ``unchecked_days``, released, or
    ``asked`` for by name, and its label says so."""
    oldest = datetime.now(UTC) - timedelta(days=unchecked_days)
    for job_id in jobs:
        job = get_job(conn, job_id)
        if job is None or job["status"] != "scored":
            yield job_id, None  # build_packet says what is wrong with it
            continue
        state = boards.state(job)
        seen = job["last_seen_at"]
        if state == "gone" or job["closed_at"]:
            if state == "gone":
                set_status(conn, job_id, "dropped", detail=GONE)
            say(f"  {job_id}: closed, no résumé")
        elif state == "open":
            yield job_id, None
        elif (asked is True or (isinstance(asked, set) and job_id in asked)) or job["released_at"] or seen >= oldest:
            yield job_id, f"not checked (last seen {seen:%d %b %Y})"
        else:
            say(f"  {job_id}: could not be checked and last seen {seen:%d %b %Y}, left for later")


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
    gate: Gate,
    caller,
    display: SkillDisplay,
    cfg: ResumeConfig,
    out_root: Path = PACKETS_DIR,
    rebuild: bool = False,
    label: str | None = None,
) -> PacketResult:
    """``rebuild`` remakes the packet of a job already ``tailored`` (new files, new artifact rows). ``label``: what
    ``open_jobs`` says about a job that could not be checked; the owner sees it with the packet."""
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
    cv_files = fit_choice(choose(library, needs, display, max_projects=cfg.max_projects), library, folder, name="cv")
    payload = payload_from_choice(cv_files.choice, profile.candidate)
    required = [k.skill for k in needs.skills if k.required]
    allow = FULL_STACK if gate.avoid and gate.avoid.full_stack_ok(job.get("title") or "", required) else ()
    letter, cover_claims, cover_flags = cover.write_letter(job, profile, payload, gate, caller, cfg, allow)
    cover_files = write_cover(letter, folder)

    chosen = {**cv_files.choice.to_dict(), "fit": {"size": cv_files.size, "pages": cv_files.pages},
              "dropped_to_fit": cv_files.dropped}  # fmt: skip
    (folder / "choice.json").write_text(json.dumps(chosen, indent=1, ensure_ascii=False), encoding="utf-8")
    (folder / "payload.json").write_text(payload.model_dump_json(indent=1), encoding="utf-8")
    (folder / "claims.json").write_text(json.dumps({"cover": cover_claims}, indent=1), encoding="utf-8")
    (folder / "letter.json").write_text(letter.model_dump_json(indent=1), encoding="utf-8")  # what the app edits

    model = caller.model.model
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
        if label:
            flags.append(label)
        if flags:
            add_note(conn, job_id, "packet: " + ", ".join(flags))
        if job["status"] == "scored":
            set_status(conn, job_id, "tailored")
    return PacketResult(job_id, folder, cv_files.pages, flags, caller.calls - before)
