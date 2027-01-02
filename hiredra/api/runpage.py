"""The routes of the Run page and the opened job (decisions #82, #83, #84). Nothing here submits or sends anything.

- ``GET /run/jobs``: a page of New or Earlier (``hiredra.runlist``).
- ``POST /run/check``: "Check if still open" for Earlier, as its own process; refused while the run goes, because the run
  reads the same boards.
- ``POST /jobs/{key}/open``: the owner opened a job. Without a résumé and letter it waits for them, and in New the next
  five do too; a packet process is started when none runs (a running one takes the waiting jobs first).
- ``POST /jobs/{key}/decide`` (applied, skipped), ``POST /jobs/{key}/back`` (undo a skip): the owner's own decisions.
- ``GET /jobs/{key}/why``: the reasons the job fits, from what scoring saved.
- ``GET /packets/{key}/thumbnail``, ``/lines``, ``/letter`` (and ``POST`` to save the owner's edit), and
  ``POST /jobs/{key}/wrong-line``: a résumé line marked to be looked at in Profile, never fixed here.
"""

from __future__ import annotations

import base64
import json
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel

from hiredra import runlist, why
from hiredra.api.whole import last_word
from hiredra.autofill import batch
from hiredra.resume.packet import folder_name, new_since, want, wanted_open
from hiredra.scoring.learn import resume_line, weights_in_use
from hiredra.scoring.score import stars
from hiredra.storage import add_note

RETRY = timedelta(minutes=5)
PACKET_STAGES = ("packets", "new-packets", "wanted-packets")
#: Windows' own PDF reader draws the first page as a picture (no extra library); half a second a page
_THUMB = Path(__file__).with_name("thumbnail.ps1")


class Decide(BaseModel):
    decision: str  # applied | skipped
    confirmation: str = ""
    reason: str = ""


class Letter(BaseModel):
    text: str


class WrongLine(BaseModel):
    entry: str = ""
    point: str = ""
    text: str


def _ago(iso: str) -> timedelta:
    return datetime.now(UTC) - datetime.fromisoformat(iso)


def plain(text: str) -> str:
    return re.sub(r"\*\*(.+?)\*\*", r"\1", text)


def thumbnail(pdf: Path, png: Path, width: int = 360) -> Path:
    """The first page of ``pdf`` as a picture, made once and kept beside it. RuntimeError when it can't be made."""
    if png.exists() and png.stat().st_mtime >= pdf.stat().st_mtime:
        return png
    if sys.platform != "win32":
        raise RuntimeError("the résumé picture is made by Windows' PDF reader")
    done = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(_THUMB), str(pdf), str(png), str(width)],
        capture_output=True, text=True, timeout=60,
    )  # fmt: skip
    if done.returncode != 0 or not png.exists():
        raise RuntimeError(
            (done.stderr or done.stdout).strip().splitlines()[0] if (done.stderr or done.stdout) else "failed"
        )
    return png


def add_run_page(app: FastAPI, *, auth, db, whole, packets_dir: Path) -> None:
    runs = app.state.runs

    def apply_line(conn) -> float | None:
        return resume_line(conn)

    def job_id(conn, key: str) -> int:
        row = conn.execute("SELECT id FROM jobs WHERE job_key = %s", (key,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="no such job")
        return row[0]

    def folder(conn, key: str) -> Path:
        job_id(conn, key)
        return packets_dir / folder_name(key)

    def keep_making(conn, *, again: bool = False) -> tuple[bool, str | None]:
        """Start a packet process for the waiting jobs when none runs: ``(making, problem)``. The run's own packet step
        takes them too, so none is started while one goes. After a process that failed, none is started for
        ``RETRY`` unless the owner opens a job (``again``): the problem is shown instead of trying every few seconds."""
        if any(runs.active(s) for s in PACKET_STAGES):
            return True, None
        waiting = conn.execute("SELECT EXISTS (SELECT 1 FROM packet_wants)").fetchone()[0]
        last = next((r for r in runs.all() if r.stage == "wanted-packets"), None)
        problem = last_word(last) if last and last.state == "failed" and waiting else None
        if not wanted_open(conn):
            return waiting, problem
        if problem and not again and last and last.finished_at and _ago(last.finished_at) < RETRY:
            return False, problem
        try:
            runs.start("wanted-packets")
        except RuntimeError:
            pass  # started a moment ago by another request
        return True, None

    @app.get("/run/jobs", dependencies=[Depends(auth)])
    def run_jobs(section: str = "new", page: int = Query(0, ge=0), found: str = "any", conn=Depends(db)):
        w = weights_in_use(conn)
        try:
            got = runlist.page(conn, section, resume_line(conn, w), new_since(conn), number=page, found=found)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        for item in got["items"]:
            item["stars"] = None if item["score"] is None else stars(item["score"], w.star_lines)
        got["making"], got["problem"] = keep_making(conn)
        return jsonable_encoder(got)

    @app.post("/run/check", dependencies=[Depends(auth)])
    def check_open():
        if whole.running:
            raise HTTPException(status_code=409, detail="The run is reading the same job pages. Check when it is done.")
        try:
            return runs.start("open-check").view()
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail="The check is already going.") from exc

    @app.get("/run/check", dependencies=[Depends(auth)])
    def last_check():
        done = [r for r in runs.all() if r.stage == "open-check"]
        return done[0].view() if done else None

    @app.post("/jobs/{job_key:path}/open", dependencies=[Depends(auth)])
    def opened(job_key: str, conn=Depends(db)):
        job_id(conn, job_key)
        status = conn.execute("SELECT status FROM jobs WHERE job_key = %s", (job_key,)).fetchone()[0]
        if status == "scored":
            want(conn, [job_key])
        from hiredra.resume.settings import load_resume_config

        days = load_resume_config().unchecked_days
        ahead = runlist.ahead_of(conn, job_key, apply_line(conn), new_since(conn), seen_days=days)
        if ahead:
            want(conn, ahead, ahead=True)
        making, problem = keep_making(conn, again=True)
        return {"making": making, "ahead": len(ahead), "problem": problem}

    @app.post("/jobs/{job_key:path}/decide", dependencies=[Depends(auth)])
    def decide(job_key: str, body: Decide, conn=Depends(db)):
        job_id(conn, job_key)
        if body.decision not in ("applied", "skipped"):
            raise HTTPException(status_code=400, detail="decision must be applied or skipped")
        try:
            return batch.decide(conn, job_key, body.decision, body.confirmation, body.reason)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/jobs/{job_key:path}/back", dependencies=[Depends(auth)])
    def back(job_key: str, conn=Depends(db)):
        job_id(conn, job_key)
        try:
            return batch.bring_back(conn, job_key)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/jobs/{job_key:path}/why", dependencies=[Depends(auth)])
    def fits(job_key: str, conn=Depends(db)):
        job_id(conn, job_key)
        row = conn.execute(
            "SELECT score_features, domain_bucket, years_required FROM jobs WHERE job_key = %s", (job_key,)
        ).fetchone()
        return why.reasons(dict(row), weights_in_use(conn).domain_fit)

    @app.post("/jobs/{job_key:path}/wrong-line", dependencies=[Depends(auth)])
    def wrong_line(job_key: str, body: WrongLine, conn=Depends(db)):
        job_id(conn, job_key)
        where = ": ".join(x for x in (body.entry, body.point) if x)
        add_note(
            conn,
            job_key,
            f"wrong line: {where}: {plain(body.text)[:300]}" if where else f"wrong line: {body.text[:300]}",
        )
        return {"ok": True}

    @app.get("/packets/{job_key:path}/thumbnail", dependencies=[Depends(auth)])
    def packet_thumbnail(job_key: str, conn=Depends(db)):
        pdf = folder(conn, job_key) / "cv.pdf"
        if not pdf.exists():
            raise HTTPException(status_code=404, detail="this résumé has no PDF")
        try:
            png = thumbnail(pdf, pdf.with_name("cv.png"))
        except (RuntimeError, subprocess.TimeoutExpired) as exc:
            raise HTTPException(status_code=503, detail=f"the picture could not be made: {exc}") from exc
        return {"png": base64.b64encode(png.read_bytes()).decode()}

    @app.get("/packets/{job_key:path}/lines", dependencies=[Depends(auth)])
    def packet_lines(job_key: str, conn=Depends(db)):
        path = folder(conn, job_key) / "choice.json"
        if not path.exists():
            raise HTTPException(status_code=404, detail="this job has no résumé yet")
        choice = json.loads(path.read_text(encoding="utf-8"))
        return [
            {"entry": e["name"], "point": line.get("point", ""), "text": plain(line["text"])}
            for part in ("jobs", "projects")
            for e in choice.get(part, [])
            for line in e.get("lines", [])
        ]

    @app.get("/packets/{job_key:path}/letter", dependencies=[Depends(auth)])
    def get_letter(job_key: str, conn=Depends(db)):
        path = folder(conn, job_key) / "letter.json"
        if not path.exists():
            raise HTTPException(status_code=404, detail="this letter was made before letters could be edited")
        from hiredra.resume.payload import CoverLetter

        data = json.loads(path.read_text(encoding="utf-8"))
        edited = bool(data.pop("edited", False))
        letter = CoverLetter.model_validate(data)
        return {"text": "\n\n".join(letter.paragraphs), "greeting": letter.greeting, "closing": letter.closing,
                "name": letter.candidate.name, "edited": edited}  # fmt: skip

    @app.post("/packets/{job_key:path}/letter", dependencies=[Depends(auth)])
    def save_letter(job_key: str, body: Letter, conn=Depends(db)):
        """The owner's words are kept as typed (#84): the claim check is for what a model writes."""
        from hiredra.resume.build import write_cover
        from hiredra.resume.payload import CoverLetter

        path = folder(conn, job_key) / "letter.json"
        if not path.exists():
            raise HTTPException(status_code=404, detail="this letter was made before letters could be edited")
        paragraphs = [" ".join(p.split()) for p in re.split(r"\n\s*\n", body.text) if p.strip()]
        if not paragraphs:
            raise HTTPException(status_code=400, detail="the letter is empty")
        data = json.loads(path.read_text(encoding="utf-8"))
        data.pop("edited", None)
        letter = CoverLetter.model_validate(data | {"paragraphs": paragraphs})
        made = write_cover(letter, path.parent)
        path.write_text(
            json.dumps(letter.model_dump() | {"edited": True}, indent=1, ensure_ascii=False), encoding="utf-8"
        )
        add_note(conn, job_key, "packet: letter edited by the owner")
        return {"ok": True, "pdf": made.pdf is not None, "note": made.note}
