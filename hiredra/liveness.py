"""Sub-slice 2b: liveness recheck (build step 2b, docs/scoring.md sec 1).

The fourth and last 2b filter stage. Runs as a separate pass, after
``hiredra.filter.run_funnel``, over status='filtered' -- not folded into
run_funnel's per-job loop, since it needs to see the whole survivor set to
group jobs by board before fetching (one fetch per company, not one per
job). It's also the only 2b stage with a network cost, hence last and
separate: run_funnel itself stays pure CPU.

ATS-sourced jobs are grouped by board (via each provider's own public
``board_url`` -- the same resolver already used to fetch, so an EU Lever
host or any other provider-specific quirk is handled for free, not
re-derived here). The stored ``company_slug`` (v5) is passed in when present,
so a board whose job URLs live on the company's own domain still resolves;
without it the job URL alone is used. Each group is re-fetched once; a job absent from the
fresh listing, or a whole board that 404s, is dropped (``status='dropped'``,
``detail='liveness: gone'`` -- reusing the orchestrator's existing 'gone'
vocabulary for a confirmed removal, no new ``jobs.status`` value). JobSpy-
sourced jobs have no board to re-list -- deliberately NOT fetched directly
(that would mean scraping Indeed/LinkedIn postings one by one, reopening a
boundary this project has held since Path 3 was built); they're kept and
flagged ``add_note(..., "liveness: unchecked")`` instead, same convention
the location stage uses for a kept-by-default job. Anything ambiguous (a
block, a timeout, a non-404 error, a listing with no jobs at all, a listing
that is only part of the board) also keeps the job unchanged -- an inconclusive
recheck is never evidence of death.

The résumé step asks the same question for one job at a time, just before its
résumé is made (``BoardCheck``, hiredra/resume/packet.py).

A 'gone' drop is not final: if a later sourcing run lists the job again (a
take-down and repost under the same id, seen once in 77 drops), the storage
layer reopens it to 'filtered' (``upsert_job``).
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

from hiredra.sourcing.http import FetchError, HttpClient, HttpConfig, HTTPError
from hiredra.sourcing.provider import CompanyEntry, FetchContext, Provider
from hiredra.sourcing.registry import REGISTRY
from hiredra.storage import add_note, iter_jobs, set_status

GONE = "liveness: gone"  # the drop reason; a job listed again later is reopened (``upsert_job``)
#: A job its board listed this recently is open: the board is not read again (in the rounds of #82 the search is
#: reading the same boards at that moment, and a board may be asked by one reader at a time).
JUST_LISTED = timedelta(hours=6)


@dataclass
class LivenessStats:
    checked: int = 0  # every status='filtered' job examined
    boards_checked: int = 0  # distinct company boards re-fetched (ATS jobs only)
    live: int = 0  # confirmed still in the board's current listing
    gone: int = 0  # dropped: absent from a fresh listing, or the whole board 404'd
    unchecked: int = 0  # no board mechanism for this job (JobSpy, or an unresolvable board) -- kept, noted
    ambiguous: int = 0  # board recheck inconclusive (blocked/timeout/other error) -- kept, unchanged


class TimeLimit(FetchError):
    """A board took longer than the check allows: it counts as unclear, never as closed."""


class _Deadline:
    """The HTTP client for one board read, refusing any request after ``until``; everything else passes through."""

    def __init__(self, http: HttpClient, until: float) -> None:
        self._http, self._until = http, until

    def __getattr__(self, name: str):
        thing = getattr(self._http, name)
        if not callable(thing):
            return thing

        def call(*args, **kwargs):
            if time.monotonic() > self._until:
                raise TimeLimit("the board took longer than the check allows")
            return thing(*args, **kwargs)

        return call


class BoardCheck:
    """Is a stored job still listed on its company's board? Each board is read once, however many jobs ask.

    The listing alone answers that. Every posting counts as stored, so a board that needs one request per job for its
    details spends none here and no posting is left out behind the detail budget, where it would read as gone
    (2026-11-10). ``trust``: a job listed within this time is open without a read."""

    def __init__(self, ctx: FetchContext | None = None, registry: Sequence[Provider] = REGISTRY, *,
                 trust: timedelta | None = None) -> None:  # fmt: skip
        self._listed_since = datetime.now(UTC) - trust if trust else None
        self._own_http = HttpClient(HttpConfig()) if ctx is None else None
        base = ctx or FetchContext(http=self._own_http)  # type: ignore[arg-type]
        self._ctx = replace(base, seen=lambda job_id: True)
        self._providers = {p.name: p for p in registry}
        # board -> the job ids it lists and whether that was all of them; None: the read was inconclusive
        self._boards: dict[str, tuple[set[str], bool] | None] = {}

    @property
    def boards_read(self) -> int:
        return len(self._boards)

    def board(self, job: dict) -> tuple[str, Provider, CompanyEntry] | str:
        """The board to read for ``job`` (its key, and what reads it), or the state when nothing needs reading:
        ``no board``, or ``open`` for a job listed within ``trust``. Lets a caller read many boards at once."""
        provider = self._providers.get(job["source"])
        slug = job.get("company_slug")
        if provider is None or not (job["url"] or slug):
            return "no board"
        entry = CompanyEntry(
            name=job["company"],
            careers_url=job["url"],  # still passed with a slug: it carries the EU Lever host
            provider=provider.name,
            extra={"slug": slug} if slug else {},
        )
        board_url = provider.board_url(entry)  # reuse: the same resolver fetch() already used
        if board_url is None:
            return "no board"
        if self._listed_since and job["last_seen_at"] >= self._listed_since:
            return "open"
        return f"{provider.name}:{board_url}", provider, entry

    def read(self, key: str, provider: Provider, entry: CompanyEntry, *, within: float | None = None) -> None:
        """Read a board once. Safe from several threads: the HTTP client keeps each site's own limits. ``within``:
        seconds the read may take; a longer one stops at its next request and counts as unclear."""
        if key not in self._boards:
            ctx = (
                None
                if within is None
                else replace(self._ctx, http=_Deadline(self._ctx.http, time.monotonic() + within))
            )
            listing = self._read(provider, entry, ctx)
            self._boards[key] = listing

    def skip(self, key: str) -> None:
        """Leave a board unread: its jobs count as unclear."""
        self._boards.setdefault(key, None)

    def state(self, job: dict) -> str:
        """``open``; ``gone``; ``unclear`` (a block, an error, an empty or partial listing: never evidence of death);
        ``no board`` (Indeed and LinkedIn postings, and a board that can't be resolved)."""
        found = self.board(job)
        if isinstance(found, str):
            return found
        key, provider, entry = found
        self.read(key, provider, entry)
        listing = self._boards[key]
        if listing is None:
            return "unclear"
        ids, whole = listing
        if job["job_id"] in ids:
            return "open"
        return "gone" if whole else "unclear"

    def _read(
        self, provider: Provider, entry: CompanyEntry, ctx: FetchContext | None = None
    ) -> tuple[set[str], bool] | None:
        partial: list[str] = []
        try:
            jobs = provider.fetch(entry, replace(ctx or self._ctx, incomplete=partial.append))
        except HTTPError as err:
            return (set(), True) if err.status == 404 else None  # 404: the whole board is gone
        except Exception:  # noqa: BLE001 -- Blocked/other FetchError/anything unexpected: never a drop signal
            return None
        if not jobs:
            # A listing with nothing on it proves nothing: a board whose feed broke reads the same as one that
            # emptied, and calling everything on it gone would drop a whole live board at once (freehire's
            # boardReachedPostings guard, internal/ingest/pipeline, MIT).
            return None
        return {j.job_id for j in jobs}, getattr(provider, "full_listing", True) and not partial

    def close(self) -> None:
        if self._own_http is not None:
            self._own_http.close()


def check_liveness(conn, ctx: FetchContext | None = None, registry: Sequence[Provider] = REGISTRY, *,
                   trust: timedelta | None = None) -> LivenessStats:  # fmt: skip
    """Re-verify every 'filtered' job is still live, one fetch per board (``trust``: see ``BoardCheck``)."""
    stats = LivenessStats()
    boards = BoardCheck(ctx, registry, trust=trust)
    try:
        for job in list(iter_jobs(conn, status="filtered")):
            stats.checked += 1
            state = boards.state(job)
            if state == "open":
                stats.live += 1
            elif state == "gone":
                set_status(conn, job["job_id"], "dropped", detail=GONE)
                stats.gone += 1
            elif state == "unclear":
                stats.ambiguous += 1
            else:
                add_note(conn, job["job_id"], "liveness: unchecked")
                stats.unchecked += 1
    finally:
        boards.close()
    stats.boards_checked = boards.boards_read
    return stats
