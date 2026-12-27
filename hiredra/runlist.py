"""The two lists of the Run page (decisions #82 and #84): New and Earlier.

- **New**: the good jobs first scored since the latest run from the app's Run button began, not yet applied to or
  skipped. Pressing Run again starts a new run, so what was left in New moves to Earlier by itself.
- **Earlier**: every other good job not yet decided, with "Found in" (24 hours, 3 days, 7 days or any time), counted
  from when the job was first found.

A good job: scored at or above the apply line with no review reason, or released by the owner (D13), and not closed.
Best score first, 25 a page. ``check`` looks the Earlier jobs up on their company boards and takes the closed ones off;
Indeed and LinkedIn postings have no board to look on, so they are left as they are.

    python -m hiredra.runlist check      # "Check if still open", the same as the app's button
"""

from __future__ import annotations

import argparse
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

GOOD = (
    "j.status IN ('scored', 'tailored', 'queued') AND j.closed_at IS NULL "
    "AND (j.released_at IS NOT NULL OR (j.review_reason IS NULL AND j.score >= %(line)s))"
)
#: first scored at or after ``since``: a re-score of an older job does not make it new
FIRST_SCORED = (
    "EXISTS (SELECT 1 FROM job_events e WHERE e.job_id = j.id AND e.kind = 'status' "
    "AND e.from_status = 'extracted' AND e.to_status = 'scored' AND e.at >= %(since)s)"
)
FOUND_DAYS = {"24h": 1, "3d": 3, "7d": 7, "any": None}
SECTIONS = ("new", "earlier")
PAGE = 25
AHEAD = 5


def _where(section: str, since: datetime | None, found: str) -> str | None:
    """The condition for a section; None when it is empty by definition (New before any run)."""
    if section not in SECTIONS:
        raise ValueError(f"section must be one of {SECTIONS}")
    if found not in FOUND_DAYS:
        raise ValueError(f"found must be one of {sorted(FOUND_DAYS)}")
    if section == "new":
        return None if since is None else f"{GOOD} AND {FIRST_SCORED}"
    where = GOOD if since is None else f"{GOOD} AND NOT {FIRST_SCORED}"
    if FOUND_DAYS[found] is not None:
        where += " AND j.first_seen_at >= now() - make_interval(days => %(days)s)"
    return where


def page(conn, section: str, apply_line: float | None, since: datetime | None, *, number: int = 0,
         found: str = "any", size: int = PAGE) -> dict:  # fmt: skip
    """One page of a section: ``total`` and the ``items``, best first. ``ready``: its résumé and letter are made;
    ``making``: it waits for them; ``checkable``: it has a company board to be looked up on."""
    where = _where(section, since, found)
    if where is None:
        return {"section": section, "total": 0, "items": []}
    params = {"line": apply_line, "since": since, "days": FOUND_DAYS[found]}
    total = conn.execute(f"SELECT count(*) FROM jobs j WHERE {where}", params).fetchone()[0]
    rows = conn.execute(
        "SELECT j.job_key AS job_id, j.title, j.company, j.location, j.score, j.status IN ('tailored', 'queued') AS ready, "
        "j.status = 'scored' AND EXISTS (SELECT 1 FROM packet_wants w WHERE w.job_id = j.id) AS making, j.board_id IS NOT NULL AS checkable, "
        f"j.first_seen_at, j.last_seen_at FROM jobs j WHERE {where} "
        "ORDER BY j.score DESC NULLS LAST, j.job_key LIMIT %(size)s OFFSET %(offset)s",
        params | {"size": size, "offset": max(0, number) * size},
    ).fetchall()
    return {"section": section, "total": total, "items": [dict(r) for r in rows]}


def ahead_of(conn, job_key: str, apply_line: float | None, since: datetime | None, n: int = AHEAD,
             seen_days: int = 14) -> list[str]:  # fmt: skip
    """The next ``n`` jobs after ``job_key`` in New that have no résumé and letter yet. Empty when the job is not in
    New: in Earlier a package is made only for the job opened (#82). A job not seen for ``seen_days`` is left out:
    one that can't be looked up would only be left for later again; opening it makes its package."""
    where = _where("new", since, "any")
    if where is None:
        return []
    rows = conn.execute(
        f"SELECT j.job_key, j.status = 'scored' AND j.last_seen_at >= now() - make_interval(days => %(days)s) "
        f"FROM jobs j WHERE {where} ORDER BY j.score DESC NULLS LAST, j.job_key",
        {"line": apply_line, "since": since, "days": seen_days},
    ).fetchall()
    keys = [r[0] for r in rows]
    if job_key not in keys:
        return []
    later = rows[keys.index(job_key) + 1 :]
    return [r[0] for r in later if r[1]][:n]


def earlier_jobs(conn, apply_line: float | None, since: datetime | None) -> list[str]:
    """Every job in Earlier that has a company board, best first."""
    where = _where("earlier", since, "any")
    rows = conn.execute(
        f"SELECT j.job_key FROM jobs j WHERE {where} AND j.board_id IS NOT NULL ORDER BY j.score DESC NULLS LAST, j.job_key",
        {"line": apply_line, "since": since},
    )
    return [r[0] for r in rows]


#: boards read at once; a thread waiting for its site's turn costs nothing
WORKERS = 16
#: seconds one board may take: a few list thousands of postings (Eightfold's largest took over 6 minutes), and the
#: jobs on a board that runs out of time count as "could not be looked up", never as closed
WITHIN = 120.0
#: seconds after which a board still waiting for its turn is not read: the whole check stays within a few minutes
START_BY = 300.0
#: requests a second one board read makes: 2 in flight, about a second each; Eightfold and Phenom keep their own pace of
#: about one a second outside the crawl (``FetchContext.pace``)
BOARD_RATE = {"eightfold": 1.0, "phenom": 1.0}


def check(conn, boards, jobs: list[str], say=print, *, workers: int = WORKERS,
          at_once: dict[str, int] | None = None, within: float | None = WITHIN,
          start_by: float | None = START_BY) -> dict:  # fmt: skip
    """Look each job up on its board. A job gone from it is dropped (and reopened if it is listed again later, as
    everywhere). One whose board can't be read stays: an error is never taken as a closed job.

    The boards are read ``workers`` at a time, at most ``at_once[platform]`` of one platform (2 when not named), and the
    HTTP client keeps each site's own limit and cooldown, as in the crawl. A board may take ``within`` seconds, and one
    still waiting for its turn ``start_by`` seconds after the start is not read; their jobs count as could not be
    looked up, never as closed. A board's jobs are settled as soon as it is read, here, on this thread: the database connection is never shared."""
    from hiredra.liveness import GONE
    from hiredra.storage import get_job, set_status

    counts = {"open": 0, "closed": 0, "unclear": 0}
    done = 0

    def settle(key: str, job: dict | None) -> None:
        nonlocal done
        state = boards.state(job) if job else "unclear"
        if state == "gone":
            set_status(conn, key, "dropped", detail=GONE)
            counts["closed"] += 1
        elif state == "open":
            counts["open"] += 1
        else:
            counts["unclear"] += 1
        done += 1
        if done % 25 == 0 or done == len(jobs):
            say(f"checked {done} of {len(jobs)}", flush=True)

    waiting: dict[str, tuple] = {}  # board key -> (provider, entry, [(job key, job)])
    for key in jobs:
        job = get_job(conn, key)
        found = boards.board(job) if job else "unclear"
        if isinstance(found, str):
            settle(key, job)
        else:
            board, provider, entry = found
            waiting.setdefault(board, (provider, entry, []))[2].append((key, job))
    caps = at_once or {}
    turns = {p.name: threading.BoundedSemaphore(caps.get(p.name, 2)) for p, _, _ in waiting.values()}

    began = time.monotonic()

    def read(board: str, provider, entry) -> None:
        with turns[provider.name]:
            if start_by is not None and time.monotonic() - began > start_by:
                boards.skip(board)
                return
            boards.read(board, provider, entry, within=within)

    with ThreadPoolExecutor(max_workers=max(1, workers), thread_name_prefix="check") as pool:
        futures = {pool.submit(read, board, p, e): board for board, (p, e, _) in waiting.items()}
        for future in as_completed(futures):
            failed = future.exception() is not None  # one board's error never stops the check: its jobs stay
            for key, job in waiting[futures[future]][2]:
                settle(key, None if failed else job)
    return counts


def platform_turns(cfg) -> dict[str, int]:
    """How many boards of one platform the belt holds to a rate may be read at once: its share of the measured limit
    (``limit`` x ``fill``) over what one board read asks (``BOARD_RATE``), at least one."""
    return {name: max(1, round(p.limit * cfg.fill / BOARD_RATE.get(name, 2.0))) for name, p in cfg.platforms.items()}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m hiredra.runlist", description="The two lists of the Run page.")
    sub = ap.add_subparsers(dest="command", required=True)
    c = sub.add_parser("check", help="look the Earlier jobs up on their company boards; take the closed ones off")
    c.add_argument("--db", default=None, help="database URL (default: HIREDRA_DATABASE_URL)")
    args = ap.parse_args(argv)

    from hiredra.graph.config import load_graph_config
    from hiredra.liveness import JUST_LISTED, BoardCheck
    from hiredra.resume.packet import new_since
    from hiredra.scoring.score import load_weights
    from hiredra.sourcing.config import load_run_config
    from hiredra.sourcing.http import HttpClient
    from hiredra.sourcing.provider import FetchContext
    from hiredra.storage import connect, init_db

    run = load_run_config(Path(__file__).resolve().parents[1] / "config" / "scoring.yml")
    conn = connect(args.db)
    http = HttpClient(run.http)  # the crawl's own per-site limits
    boards = BoardCheck(FetchContext(http=http), trust=JUST_LISTED)
    try:
        init_db(conn)
        apply_line = load_weights(load_graph_config()).apply_line
        jobs = earlier_jobs(conn, apply_line, new_since(conn))
        print(f"{len(jobs)} job(s) in Earlier have a company board to look on", flush=True)
        n = check(conn, boards, jobs, at_once=platform_turns(run.belt))
        print(f"CHECKED {len(jobs)}: {n['closed']} closed and taken off, {n['open']} open, "
              f"{n['unclear']} could not be looked up")  # fmt: skip
        return 0
    finally:
        http.close()
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
