"""The whole run from one button, in rounds (decision #82).

The search goes on in the background. About every 15 minutes, counted from the start of the last round, a round takes
what the search has saved so far through the stages in ``ROUND``, each its own process (``runs.py``); one more round
follows the search's end, then the graph audit. So the first jobs are on the list while the search still reads.

A stage that fails does not end the run: every stage keeps what it finished, and the next round tries again. Its last
word is kept in ``problems`` until it works. ``stop`` ends the processes at once: each stage saves as it goes, and the
next ``start`` goes on with the same run when it is under ``GOES_ON`` old. An older one is left, and a new run begins:
its boards are due again by then.

The run is a row in ``runs`` (kind ``whole``), so what is new to the owner (``packet.new_jobs``) is known after a restart.
Nothing here submits anything.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from hiredra.api.runs import Run, Runs
from hiredra.resume.packet import new_jobs
from hiredra.storage import db

log = logging.getLogger("hiredra.api.whole")
SEARCH, LAST = "find", "audit"
ROUND = ("filter", "extraction", "sync", "describe", "scoring", "new-packets")
EVERY_S = 15 * 60.0
GOES_ON = timedelta(hours=20)  # a daily board is due again after this long
KIND = "whole"
_WHY = ("NOT RUN", "STOPPED", "NOT MADE")


def _last_word(run: Run) -> str:
    """The line that says why a stage failed, else its last one."""
    lines = [x.strip() for x in run.log if x.strip()]
    said = [x for x in lines if any(w in x for w in _WHY)] or lines
    return said[-1][:300] if said else f"exit code {run.exit_code}"


class WholeRun:
    def __init__(self, runs: Runs, db_url: str | None = None, *, every_s: float = EVERY_S) -> None:
        self.runs, self.db_url, self.every_s = runs, db_url, every_s
        self._lock = threading.Lock()
        self._stopping = threading.Event()
        self._thread: threading.Thread | None = None
        self._run_id = ""
        self._step: str | None = None
        self._find: Run | None = None
        self._active: list[Run] = []
        self._state: dict = {}  # rounds done, whether the search is done, problems: the row's detail
        self._last_round_s = 0.0

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        """RuntimeError when it is going already, or when one of its stages is."""
        with self._lock:
            if self.running:
                raise RuntimeError("the run is already going")
            busy = [s for s in (SEARCH, *ROUND, LAST) if self.runs.active(s)]
            if busy:
                raise RuntimeError(f"{busy[0]} is still running: wait until it is done")
            conn = db.connect(self.db_url)
            try:
                db.init_db(conn)
                old = db.unfinished_run(conn, KIND, None)
                goes_on, resume = old is not None and _young(old["started_at"]), False
                if old is not None and goes_on:
                    self._run_id, self._state = old["run_id"], dict(old["detail"] or {})
                    # its own search only: a stop can come before that began, and an older one may lie unfinished
                    resume = (
                        conn.execute(
                            "SELECT 1 FROM runs WHERE kind = 'scoring' AND finished_at IS NULL AND started_at >= %s LIMIT 1",
                            (old["started_at"],),
                        ).fetchone()
                        is not None
                    )
                else:
                    db.sweep_stale_runs(conn, KIND, None)
                    self._run_id, self._state = db.new_run_id(), {}
                    db.open_run(conn, self._run_id, kind=KIND, config_name=None)
            finally:
                conn.close()
            self._stopping.clear()
            self._active, self._find, self._step, self._last_round_s = [], None, None, 0.0
            self._thread = threading.Thread(target=self._go, args=(goes_on, resume), name="whole-run", daemon=True)
            self._thread.start()

    def stop(self, wait_s: float = 10.0) -> None:
        """Ends the run's processes and waits for them. Nothing found is lost: the next ``start`` goes on."""
        self._stopping.set()
        for run in list(self._active):
            self.runs.stop(run)
        if self._thread is not None:
            self._thread.join(wait_s)

    # ── the run's own thread ────────────────────────────────────────────────────────────────────
    def _go(self, goes_on: bool, resume: bool) -> None:
        try:
            if not self._state.get("search_done"):
                self._search(goes_on, resume)
            self._round()
            self._stage(LAST)
        except Exception as exc:  # noqa: BLE001 -- said in the app; a thread's traceback would be seen by nobody
            log.exception("the whole run failed")
            self._problem("run", f"{type(exc).__name__}: {exc}")
        if not self._stopping.is_set():
            status = "partial" if self._state.get("problems") else "ok"
            self._write(lambda conn: db.finish_run(conn, self._run_id, status=status))
        self._step = None

    def _search(self, goes_on: bool, resume: bool) -> None:
        self._find = search = self._begin(SEARCH, *(["--resume"] if resume else []))
        wait_s = 0.0 if goes_on else self.every_s  # a stop may have left jobs found but not yet looked at
        while search is not None and not self._stopping.is_set():
            if search.done.wait(wait_s):
                break
            began = time.monotonic()
            self._round()
            self._last_round_s = time.monotonic() - began
            wait_s = max(0.0, self.every_s - self._last_round_s)
        if search is not None and not self._stopping.is_set():
            self._judge(search)
            self._state["search_done"] = True
            self._save()

    def _round(self) -> None:
        for stage in ROUND:
            self._stage(stage)
        if not self._stopping.is_set():
            self._state["rounds"] = self._state.get("rounds", 0) + 1
            self._save()

    def _stage(self, stage: str) -> None:
        if stage == "new-packets":  # the packets for jobs the owner opened go first; they hold the same model lock
            while (other := self.runs.active("wanted-packets")) and not self._stopping.is_set():
                other.done.wait(1.0)
        run = self._begin(stage)
        if run is None:
            return
        self._step = stage
        run.done.wait()
        self._step = None
        if not self._stopping.is_set():
            self._judge(run)

    def _begin(self, stage: str, *more: str) -> Run | None:
        if self._stopping.is_set():
            return None
        run = self.runs.start(stage, *more)
        self._active = [r for r in self._active if r.state == "running"] + [run]
        if self._stopping.is_set():  # asked to stop while it was starting
            self.runs.stop(run)
        return run

    def _judge(self, run: Run) -> None:
        if run.exit_code:
            self._problem(run.stage, _last_word(run))
        elif self._state.get("problems", {}).pop(run.stage, None):
            self._save()

    def _problem(self, stage: str, why: str) -> None:
        self._state.setdefault("problems", {})[stage] = why
        self._save()

    def _save(self) -> None:
        self._write(lambda conn: db.checkpoint_run(conn, self._run_id, detail=json.dumps(self._state)))

    def _write(self, what: Callable) -> None:
        conn = db.connect(self.db_url)
        try:
            what(conn)
        finally:
            conn.close()

    # ── what the app shows ──────────────────────────────────────────────────────────────────────
    def view(self, conn, apply_line: float | None) -> dict:
        """``state``: never | running | stopped (the next start goes on with it) | done. ``seconds_left`` is a guess
        from how long each board took last time, None while there is nothing to go by."""
        row = conn.execute(
            "SELECT run_id, started_at, finished_at, detail FROM runs WHERE kind = %s ORDER BY started_at DESC LIMIT 1",
            (KIND,),
        ).fetchone()
        if row is None:
            return {"state": "never"}
        running = self.running and row["run_id"] == self._run_id
        detail = row["detail"] or {}
        stopped = not running and row["finished_at"] is None
        over = self._find is not None and self._find.done.is_set()  # the last round may still be to come
        searching = running and not over and not detail.get("search_done")
        search = None
        if searching:
            found = conn.execute(
                "SELECT detail->'progress' FROM runs WHERE kind = 'scoring' AND started_at >= %s "
                "AND finished_at IS NULL ORDER BY started_at DESC LIMIT 1",
                (row["started_at"],),
            ).fetchone()
            search = found[0] if found else None
        jobs = new_jobs(conn, apply_line, row["started_at"])
        return {
            "state": "running" if running else "stopped" if stopped else "done",
            "goes_on": stopped and _young(row["started_at"]),
            "started_at": row["started_at"], "finished_at": row["finished_at"],
            "searching": searching, "search": search,
            "step": self._step if running else None, "rounds": detail.get("rounds", 0),
            "seconds_left": search["seconds_left"] + round(self._last_round_s) if search else None,
            "good": len(jobs), "ready": sum(ready for _, ready in jobs),
            "problems": detail.get("problems") or {},
        }  # fmt: skip


def _young(started_at: datetime) -> bool:
    return datetime.now(UTC) - started_at < GOES_ON
