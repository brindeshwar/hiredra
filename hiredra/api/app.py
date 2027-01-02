"""The sidecar API: the only way the desktop app reaches the pipeline (plan contract 3.10).

Local only: the server binds 127.0.0.1, and every request but ``/health`` needs ``Authorization: Bearer <token>``
with the token the app generated for this launch. Read-mostly: it lists and shows jobs, packets and runs, starts
pipeline stages (``runs.py``), records the owner's own triage, and saves the owner's changes to the profile. It never submits or sends anything, and it never
returns a secret or the database address.
"""

from __future__ import annotations

import json
import secrets
from collections.abc import Iterator
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse
from pydantic import BaseModel

from hiredra.api.home import add_home
from hiredra.api.runpage import add_run_page
from hiredra.api.runs import Runs
from hiredra.api.settings_page import add_settings
from hiredra.api.whole import WholeRun
from hiredra.autofill import batch
from hiredra.graph import overlay
from hiredra.profile import DEFAULT_PROFILE_PATH, ProfileError, parse_skills
from hiredra.resume import edit
from hiredra.resume.library import read_library
from hiredra.resume.packet import PACKETS_DIR, folder_name
from hiredra.resume.page import write_general
from hiredra.resume.prompts import KINDS, prompt
from hiredra.resume.settings import load_resume_config, load_skill_display
from hiredra.scoring.learn import resume_line, weights_in_use
from hiredra.scoring.score import stars
from hiredra.storage import artifacts_for, connect, get_job, release_job, set_status, status_counts

VIEWS = {
    "ranked": "j.status = 'scored' AND j.review_reason IS NULL",
    "review": "j.status = 'scored' AND j.review_reason IS NOT NULL AND j.released_at IS NULL",
    "tailored": "j.status = 'tailored'",
    "queued": "j.status = 'queued'",
    "applied": "j.status IN ('applied', 'outcome')",
    "all": "j.status IN ('scored', 'tailored', 'queued', 'applied', 'outcome')",
}
EXPORTS_DIR = Path(__file__).resolve().parents[2] / "data" / "exports"
PACKET_FILES = {"cv.docx", "cv.pdf", "cover.docx", "cover.pdf", "choice.json", "payload.json", "claims.json",
                "form_scan.json", "answers.json"}  # fmt: skip


class StartRun(BaseModel):
    top: int = 10


class Reject(BaseModel):
    reason: str = "rejected"


class MakeBatch(BaseModel):
    min: int = 1


class Decision(BaseModel):
    decision: str
    confirmation: str = ""


class ProfileEdit(BaseModel):
    section: str
    name: str | None = None
    text: str
    skills: dict[str, str] = {}
    approve: list[str] | None = None
    keep_old: bool = False
    base: str = ""  # the hash of the profile the owner was looking at (needed to save)

    def edit(self) -> edit.Edit:
        approve = None if self.approve is None else frozenset(self.approve)
        return edit.Edit(self.section, self.text, self.name, self.skills, approve, self.keep_old)


class AnswerLinks(BaseModel):
    same: dict[str, bool]  # the profile's skill -> whether it is the graph skill it was compared with


class RestoreProfile(BaseModel):
    version: str
    base: str


def create_app(*, token: str, db_url: str | None = None, runs: Runs | None = None,
               packets_dir: Path = PACKETS_DIR, profile_path: Path = DEFAULT_PROFILE_PATH,
               exports_dir: Path = EXPORTS_DIR, links_path: Path = overlay.DEFAULT_LINKS_PATH,
               overlay_path: Path = overlay.DEFAULT_OVERLAY_PATH) -> FastAPI:  # fmt: skip
    if not token:
        raise ValueError("the API needs a token")
    run_table = runs or Runs()
    whole = WholeRun(run_table, db_url)

    @asynccontextmanager
    async def lifespan(_app):
        yield
        whole.stop()  # first, or it would start its next stage
        run_table.stop_all()  # the app quit: no stage keeps running without it

    app = FastAPI(title="Hiredra sidecar", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.runs, app.state.whole = run_table, whole

    def auth(authorization: str = Header(default="")) -> None:
        if not secrets.compare_digest(authorization, f"Bearer {token}"):
            raise HTTPException(status_code=401, detail="missing or wrong token")

    def db() -> Iterator:
        conn = connect(db_url)
        try:
            yield conn
        finally:
            conn.close()

    def job_or_404(conn, job_key: str) -> dict:
        job = get_job(conn, job_key)
        if job is None:
            raise HTTPException(status_code=404, detail="no such job")
        return job

    # first: its "/jobs/{key}/why" and "/packets/{key}/letter" would otherwise be read as job keys by the routes below
    add_run_page(app, auth=auth, db=db, whole=whole, packets_dir=packets_dir)
    add_home(app, auth=auth, db=db)
    add_settings(app, auth=auth, db=db)

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.get("/status", dependencies=[Depends(auth)])
    def status(conn=Depends(db)):
        usage = conn.execute(
            "SELECT provider, model, calls, exhausted_at IS NOT NULL AS exhausted FROM api_usage "
            "WHERE day = (SELECT max(day) FROM api_usage) ORDER BY provider, model"
        ).fetchall()
        audits = sorted((Path(__file__).resolve().parents[2] / "data" / "graph-audit").glob("*.md"))
        return jsonable_encoder({
            "jobs": status_counts(conn),
            "usage": [dict(r) for r in usage],
            "latest_audit": audits[-1].name if audits else None,
            "runs": [r.view() | {"log": r.view()["log"][-3:]} for r in app.state.runs.all()[:10]],
        })  # fmt: skip

    @app.get("/jobs", dependencies=[Depends(auth)])
    def jobs(view: str = "ranked", limit: int = Query(100, ge=1, le=1000), offset: int = Query(0, ge=0),
             conn=Depends(db)):  # fmt: skip
        if view not in VIEWS:
            raise HTTPException(status_code=400, detail=f"view must be one of {sorted(VIEWS)}")
        where = VIEWS[view]
        total = conn.execute(f"SELECT count(*) FROM jobs j WHERE {where}").fetchone()[0]
        rows = conn.execute(
            "SELECT j.job_key AS job_id, j.title, j.company, j.location, j.score, j.status, j.review_reason, "
            f"j.released_at, j.apply_url, j.url FROM jobs j WHERE {where} "
            "ORDER BY j.score DESC NULLS LAST, j.job_key LIMIT %s OFFSET %s",
            (limit, offset),
        ).fetchall()
        return jsonable_encoder({"view": view, "total": total, "items": [dict(r) for r in rows]})

    @app.get("/jobs/{job_key:path}/events", dependencies=[Depends(auth)])
    def job_events(job_key: str, conn=Depends(db)):
        job_or_404(conn, job_key)
        rows = conn.execute(
            "SELECT e.kind, e.at, e.detail FROM job_events e JOIN jobs j ON j.id = e.job_id WHERE j.job_key = %s "
            "ORDER BY e.at DESC, e.id DESC LIMIT 100",
            (job_key,),
        ).fetchall()
        return jsonable_encoder([dict(r) for r in rows])

    @app.post("/jobs/{job_key:path}/release", dependencies=[Depends(auth)])
    def release(job_key: str, conn=Depends(db)):
        job_or_404(conn, job_key)
        try:
            release_job(conn, job_key)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"ok": True}

    @app.post("/jobs/{job_key:path}/reject", dependencies=[Depends(auth)])
    def reject(job_key: str, body: Reject | None = None, conn=Depends(db)):
        job = job_or_404(conn, job_key)
        if job["status"] != "scored":
            raise HTTPException(status_code=409, detail=f"only a scored job can be rejected (it is {job['status']})")
        set_status(conn, job_key, "dropped", detail=f"review: {(body or Reject()).reason}")
        return {"ok": True}

    @app.get("/jobs/{job_key:path}", dependencies=[Depends(auth)])
    def job(job_key: str, conn=Depends(db)):
        got = job_or_404(conn, job_key)
        score = got.get("score")
        got["stars"] = None if score is None else stars(score, weights_in_use(conn).star_lines)
        return jsonable_encoder(got)

    @contextmanager
    def profile_errors() -> Iterator[None]:
        try:
            yield
        except edit.StaleProfile as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (KeyError, FileNotFoundError) as exc:
            why = "there is no profile yet" if isinstance(exc, FileNotFoundError) else exc.args[0]
            raise HTTPException(status_code=404, detail=why) from exc
        except ProfileError as exc:
            raise HTTPException(status_code=422, detail=f"the profile file is broken: {exc}") from exc

    def banned() -> tuple[str, ...]:
        return tuple(load_resume_config().banned_phrases)

    def avoid():
        from hiredra.resume.words import load_avoid

        return load_avoid()

    @app.get("/profile", dependencies=[Depends(auth)])
    def profile():
        with profile_errors():
            return edit.view(profile_path)

    @app.post("/profile/check", dependencies=[Depends(auth)])
    def check_profile(body: ProfileEdit):
        """What saving this text would do. Writes nothing."""
        with profile_errors():
            return edit.check(profile_path.read_bytes(), body.edit(), banned=banned(), avoid=avoid()).view()

    @app.post("/profile/save", dependencies=[Depends(auth)])
    def save_profile(body: ProfileEdit):
        with profile_errors():
            checked, version = edit.save(body.edit(), base=body.base, path=profile_path, banned=banned(), avoid=avoid())
        return checked.view() | {"saved": version is not None, "version": version}

    @app.get("/profile/prompt/{kind}", dependencies=[Depends(auth)])
    def profile_prompt(kind: Literal["project", "job", "certification"], name: str | None = None):
        """The text the owner copies into the chat that knows the work: for a new entry, or to update the one named."""
        with profile_errors():
            saved = {} if name is None else edit.for_update(KINDS[kind], name, profile_path)
            return {"text": prompt(kind, parse_skills(profile_path), **saved, avoid=avoid().prompt_words())}

    @app.get("/profile/history", dependencies=[Depends(auth)])
    def profile_history():
        return edit.history(profile_path)

    @app.post("/profile/restore", dependencies=[Depends(auth)])
    def restore_profile(body: RestoreProfile):
        with profile_errors():
            return {"ok": True, "skills_changed": edit.restore(body.version, base=body.base, path=profile_path)}

    @app.post("/profile/export", dependencies=[Depends(auth)])
    def export_resume():
        """The résumé for no particular job, as a Word file and a PDF, in ``data/exports``."""
        with profile_errors():
            library = read_library(profile_path)
        try:
            made = write_general(library, load_skill_display(), exports_dir)
        except PermissionError as exc:
            detail = "the last export is open in another program: close it, then export again"
            raise HTTPException(status_code=409, detail=detail) from exc
        return {"files": [p.name for p in (made.docx, made.pdf) if p], "pages": made.pages}

    @app.get("/profile/rescore", dependencies=[Depends(auth)])
    def rescore_needed(conn=Depends(db)):
        """Whether the job scores still use other skills than the profile's, and the questions a re-score waits for."""
        with profile_errors():
            skills = parse_skills(profile_path)
        jobs = conn.execute(
            "SELECT count(*) FROM jobs WHERE status = 'scored' AND score_skills_hash IS DISTINCT FROM %s",
            (skills.skills_hash,),
        ).fetchone()[0]
        applied = overlay_path.exists() and json.loads(overlay_path.read_text(encoding="utf-8")).get("skills_hash")
        links = [{"token": k["token"], "node": k["node"]} for k in overlay.waiting_links(skills, links_path)]
        return {"needed": jobs > 0 or applied != skills.skills_hash, "jobs": jobs, "links": links}

    @app.post("/profile/links", dependencies=[Depends(auth)])
    def answer_links(body: AnswerLinks):
        """The owner's answers; the next re-score uses them."""
        with profile_errors():
            overlay.answer_links(body.same, links_path)
        return {"ok": True}

    @app.get("/run", dependencies=[Depends(auth)])
    def whole_run(conn=Depends(db)):
        """The run from the one button: how far it is, the good new jobs, what went wrong."""
        return jsonable_encoder(whole.view(conn, resume_line(conn)))

    @app.post("/run", dependencies=[Depends(auth)])
    def start_whole_run():
        try:
            whole.start()
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"ok": True}

    @app.post("/run/stop", dependencies=[Depends(auth)])
    def stop_whole_run():
        whole.stop()
        return {"ok": True}

    @app.post("/runs/{stage}", dependencies=[Depends(auth)])
    def start_run(stage: str, body: StartRun | None = None):
        # scan is per job: /apply/{key}/scan; new-packets is the whole run's; the Run page has its own routes
        own = ("scan", "new-packets", "wanted-packets", "open-check")
        stages = sorted(s for s in app.state.runs.stages if s not in own)
        if stage not in stages:
            raise HTTPException(status_code=404, detail=f"stage must be one of {stages}")
        if whole.running:
            raise HTTPException(status_code=409, detail="the run is going: stop it first, or wait until it is done")
        try:
            run = app.state.runs.start(stage, top=(body or StartRun()).top)
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return run.view()

    @app.get("/runs", dependencies=[Depends(auth)])
    def list_runs():
        return [r.view() | {"log": r.view()["log"][-3:]} for r in app.state.runs.all()]

    @app.get("/runs/{run_id}", dependencies=[Depends(auth)])
    def get_run(run_id: str):
        run = app.state.runs.get(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="no such run")
        return run.view()

    @app.get("/batches", dependencies=[Depends(auth)])
    def batches(conn=Depends(db)):
        return jsonable_encoder(batch.list_batches(conn))

    @app.post("/batches", dependencies=[Depends(auth)])
    def new_batch(body: MakeBatch | None = None, conn=Depends(db)):
        made = batch.make_batch(conn, min_size=(body or MakeBatch()).min)
        if made is None:
            raise HTTPException(status_code=409, detail="no tailored job with a read form is waiting for a batch")
        return jsonable_encoder(made)

    @app.get("/batches/{batch_id}", dependencies=[Depends(auth)])
    def one_batch(batch_id: str, conn=Depends(db)):
        found = batch.get_batch(conn, batch_id)
        if found is None:
            raise HTTPException(status_code=404, detail="no such batch")
        return jsonable_encoder(found)

    @app.post("/apply/{job_key:path}/scan", dependencies=[Depends(auth)])
    def scan(job_key: str):
        """Read this job's form (no draft answers: those need the model, run from the Pipeline)."""
        run = app.state.runs.start("scan", job=job_key) if "scan" in app.state.runs.stages else None
        if run is None:
            raise HTTPException(status_code=404, detail="scan is not available")
        return run.view()

    @app.post("/apply/{job_key:path}/decision", dependencies=[Depends(auth)])
    def decision(job_key: str, body: Decision, conn=Depends(db)):
        job_or_404(conn, job_key)
        try:
            return batch.decide(conn, job_key, body.decision, body.confirmation)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/apply/{job_key:path}", dependencies=[Depends(auth)])
    def apply_view(job_key: str, conn=Depends(db)):
        job_or_404(conn, job_key)
        path = packets_dir / folder_name(job_key) / "answers.json"
        if not path.exists():
            raise HTTPException(status_code=404, detail="Not Found: this job's form has not been read yet")
        answers = json.loads(path.read_text(encoding="utf-8"))
        for f in answers.get("fields") or []:
            if f.get("class") == "FILE":
                f["value"] = f.get("file")  # a file name, never a path on this machine
        return answers

    @app.get("/packets/{job_key:path}/files/{name}", dependencies=[Depends(auth)])
    def packet_file(job_key: str, name: str, conn=Depends(db)):
        job_or_404(conn, job_key)
        if name not in PACKET_FILES:
            raise HTTPException(status_code=400, detail="not a packet file")
        path = (packets_dir / folder_name(job_key) / name).resolve()
        if not path.is_relative_to(packets_dir.resolve()) or not path.exists():
            raise HTTPException(status_code=404, detail="no such file in this packet")
        return FileResponse(path, filename=name)

    @app.get("/packets/{job_key:path}", dependencies=[Depends(auth)])
    def packet(job_key: str, conn=Depends(db)):
        job_or_404(conn, job_key)
        folder = packets_dir / folder_name(job_key)
        files = sorted(p.name for p in folder.iterdir() if p.name in PACKET_FILES) if folder.exists() else []
        notes = conn.execute(
            "SELECT e.detail FROM job_events e JOIN jobs j ON j.id = e.job_id WHERE j.job_key = %s AND e.kind = 'note' "
            "AND e.detail LIKE 'packet:%%' ORDER BY e.at DESC LIMIT 1",
            (job_key,),
        ).fetchone()
        return jsonable_encoder({
            "job_id": job_key, "folder": folder.name, "files": files, "artifacts": artifacts_for(conn, job_key),
            "flags": notes[0].removeprefix("packet: ").split(", ") if notes else [],
        })  # fmt: skip

    return app
