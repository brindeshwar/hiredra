"""Postgres storage layer for Hiredra (build sub-slice 2a.1; moved from SQLite in plan unit DB3).

Single source of truth for jobs, their pipeline status, the scoring ledger, and
outcomes. Every later stage reads and updates rows here; cross-run dedup and
status tracking work against it. The schema is ``migrations/*.sql`` (applied by
``hiredra.pg.migrate``; ``init_db`` is that call).

This module is persistence only -- no sourcing, filtering, or scoring logic. The
one exception is that ``upsert_job`` stamps a new job's derived identity columns
(company, countries, content hash, role fingerprint), so every write path keeps
them consistent.

Conventions
-----------
* ``connect()`` returns an AUTOCOMMIT connection: each statement commits on its
  own, and every multi-statement write here runs in ``conn.transaction()``.
  Never ``with conn:`` -- in psycopg that CLOSES the connection.
* Rows read by position or by column name (``Row``), as ``sqlite3.Row`` did.
* A job is addressed by its readable key ``job_key`` (``source:external_id``,
  e.g. ``greenhouse:105736``); every job dict carries it as ``job_id``, the name
  every caller already uses. The bigint ``id`` stays inside this module.
* Timestamps are ``timestamptz``. ``_now()`` returns an ISO-8601 UTC string
  (tests monkeypatch it); reads return aware ``datetime`` values.
* ``years_required`` is ``None`` when unknown and ``0`` only for an explicitly
  zero-experience role. The two are never conflated.
* A re-sight (``upsert_job`` on an existing ``job_id``) bumps ``last_seen_at``
  and appends a ``seen`` event. It never regresses ``status`` and never clobbers
  ``score`` / ``score_features`` / ``outcome*``; Job content columns are written
  once, on first insert.
"""

from __future__ import annotations

import secrets
import struct
import time
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, LiteralString, SupportsIndex, cast, overload

import psycopg
from psycopg.rows import RowMaker
from psycopg.types.json import Jsonb

from hiredra import pg
from hiredra.location import parse as parse_location
from hiredra.sourcing.identity import company_slug as company_key
from hiredra.sourcing.identity import content_hash, role_fingerprint

# data/ at the repo root (this file lives at hiredra/storage/db.py): calibration files, logs, the archived SQLite files.
_REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR: Path = _REPO_ROOT / "data"

#: run statuses (see schema `runs.status`).
RUN_STATUSES: tuple[str, ...] = ("running", "ok", "partial", "failed")

#: Ordered pipeline statuses plus the off-path ``dropped`` (funnel exit — kept in
#: the DB so cross-run dedup never re-processes it).
STATUSES: tuple[str, ...] = (
    "fetched",
    "filtered",
    "extracted",
    "scored",
    "tailored",
    "queued",
    "applied",
    "outcome",
    "dropped",
)

#: Documented outcome vocabulary (docs/scoring.md §7). NOT enforced by the DB —
#: the learning loop (v2) may extend it.
OUTCOMES: tuple[str, ...] = (
    "silence",
    "rejected",
    "reply",
    "interview",
    "offer",
    "hired",
)

#: skill_vocab vocabularies (schema CHECKs).
SKILL_LEVELS: tuple[str, ...] = ("production", "built-with", "learned", "interview-ready")
SKILL_SOURCES: tuple[str, ...] = ("market", "jd", "profile")

#: Job-object columns written by ``upsert_job`` (docs/sourcing.md §2). Written
#: once, on first insert; a re-sight does not overwrite them.
_JOB_COLUMNS: tuple[str, ...] = (
    "url",
    "title",
    "company",
    "description",
    "years_required",
    "source",
    "location",
    "date_posted",
    "job_type",
    "salary",
    "apply_url",
    "is_remote",
    "work_mode",
    "employment_type",
    "salary_min",
    "salary_max",
    "salary_currency",
    "salary_period",
)

_REQUIRED_JOB_FIELDS = ("url", "title", "company", "source")
_NEW_JOB_COLUMNS: tuple[str, ...] = (
    *_JOB_COLUMNS, "external_id", "company_id", "countries", "content_hash", "role_fingerprint", "duplicate_of",
    "status_changed_at", "first_seen_at", "last_seen_at", "updated_at", "first_seen_run",
)  # fmt: skip
_INSERT_BATCH = 500  # new jobs saved in one transaction

# Every job column a caller reads, plus the board's slug and tag and the
# skills list, in the shapes the SQLite rows had them: ``job_id`` is the key, ``skills`` is None until extraction
# ran and then a list of {name, requirement, source} in order: the LLM's skills, then the dictionary's (0005).
_JOB_SELECT = """
SELECT j.job_key AS job_id, j.id, j.source, j.external_id, j.url, j.apply_url, j.title, j.company, j.location,
       j.countries, j.is_remote, j.work_mode, j.date_posted, j.job_type, j.employment_type, j.salary,
       j.salary_min, j.salary_max, j.salary_currency, j.salary_period,
       j.description, j.content_hash, j.role_fingerprint, j.duplicate_of, j.years_required,
       j.status, j.status_detail, j.status_changed_at,
       j.domain_bucket, j.legitimacy, j.extraction_confidence, j.extraction_version, j.dictionary_version,
       CASE WHEN j.extraction_confidence IS NULL THEN NULL ELSE COALESCE(
           (SELECT json_agg(json_build_object('name', s.skill, 'requirement', s.requirement, 'source', s.source)
                            ORDER BY s.position)
              FROM job_skills s WHERE s.job_id = j.id), '[]'::json) END AS skills,
       j.score, j.score_features, j.review_reason, j.released_at, j.scored_at, j.score_version, j.score_embed_tag,
       j.score_skills_hash, j.score_profile_hash, j.outcome, j.outcome_at, j.outcome_detail,
       j.first_seen_run, j.first_seen_at, j.last_seen_at, j.closed_at, j.updated_at,
       j.board_id, j.company_id, b.board AS company_slug, b.list_tag
  FROM jobs j LEFT JOIN boards b ON b.id = j.board_id
"""


def _now() -> str:
    """Current UTC time as an ISO-8601 string, second precision.

    Tests monkeypatch this module attribute to get a deterministic clock.
    """
    return datetime.now(UTC).isoformat(timespec="seconds")


def new_run_id() -> str:
    """``<YYYYMMDDThhmmssZ>-<4hex>`` derived from ``_now()``.

    Compact basic-format ISO (no colons → filename/URL safe), explicit ``Z``,
    lexicographically sortable by start time, plus a random suffix so same-second
    starts don't collide. Deterministic under a monkeypatched ``_now`` except the
    hex.
    """
    compact = _now().replace("-", "").replace(":", "").replace("+0000", "Z").replace("+00:00", "Z")
    return f"{compact}-{secrets.token_hex(2)}"


# ─────────────────────────────────────────────────────────────────────────────
# connection / setup
# ─────────────────────────────────────────────────────────────────────────────
class Row(tuple):
    """A result row readable by position (``row[0]``) and by column name (``row["status"]``), and convertible
    with ``dict(row)`` -- what ``sqlite3.Row`` gave every caller."""

    _index: dict[str, int]

    def __new__(cls, values: Sequence[Any], index: dict[str, int]) -> Row:
        row = super().__new__(cls, values)
        row._index = index
        return row

    @overload
    def __getitem__(self, key: str | SupportsIndex) -> Any: ...
    @overload
    def __getitem__(self, key: slice) -> tuple[Any, ...]: ...
    def __getitem__(self, key: str | SupportsIndex | slice) -> Any:  # pyright: ignore[reportIncompatibleMethodOverride]
        return super().__getitem__(self._index[key] if isinstance(key, str) else key)

    def keys(self) -> list[str]:
        return list(self._index)


#: A connection whose rows are ``Row`` -- what ``connect`` returns and every function here takes.
type Conn = psycopg.Connection[Row]


def _row_factory(cursor: Any) -> RowMaker[Row]:
    index: dict[str, int] = {c.name: i for i, c in enumerate(cursor.description or ())}
    return lambda values: Row(values, index)


def connect(url: str | None = None) -> Conn:
    """Open an autocommit connection to ``url`` (default: ``HIREDRA_DATABASE_URL``)."""
    # psycopg's stubs type connect() by its class default (tuple rows); the row factory makes them Rows.
    return cast(Conn, psycopg.connect(url or pg.database_url(), autocommit=True, row_factory=_row_factory))


def _one(row: Row | None) -> Row:
    """The row a query always returns (an aggregate, ``INSERT ... RETURNING``, a job ``_id`` just found)."""
    if row is None:
        raise LookupError("the query returned no row")
    return row


def _q(text: str) -> LiteralString:
    """A query assembled in this module from constants and checked column names, never from outside input.
    psycopg's type asks for a ``LiteralString``, which an f-string is not."""
    return cast(LiteralString, text)


def init_db(conn: Conn) -> None:
    """Apply every pending migration (``hiredra.pg.migrate``) -- idempotent."""
    pg.migrate(conn)


def _id(conn: Conn, job_id: str) -> int:
    """The bigint id behind ``job_id`` (a ``job_key``). ``KeyError`` if unknown."""
    row = conn.execute("SELECT id FROM jobs WHERE job_key = %s", (job_id,)).fetchone()
    if row is None:
        raise KeyError(f"no job with job_id {job_id!r}")
    return row[0]


# ─────────────────────────────────────────────────────────────────────────────
# writes
# ─────────────────────────────────────────────────────────────────────────────
def _company_id(conn: Conn, name: str) -> int | None:
    """The company ``name`` belongs to (D2.4): by its key, else a recorded alias, else a company whose key differs
    only by hyphens ("Together AI" -> ``togetherai``; the new spelling is then recorded as an alias). Only a name
    none of these reach makes a new company."""
    key = company_key(name)
    if not key:
        return None
    lookups: tuple[tuple[bool, LiteralString, str], ...] = (
        (False, "SELECT id FROM companies WHERE slug = %s", key),
        (False, "SELECT company_id FROM company_slug_aliases WHERE alias = %s", key),
        (True, "SELECT id FROM companies WHERE replace(slug, '-', '') = %s ORDER BY id LIMIT 1", key.replace("-", "")),
    )
    for by_fold, sql, arg in lookups:
        row = conn.execute(sql, (arg,)).fetchone()
        if row is not None:
            if by_fold:  # found by the squashed spelling: remember this one
                conn.execute(
                    "INSERT INTO company_slug_aliases (alias, company_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                    (key, row[0]),
                )
            return row[0]
    conn.execute("INSERT INTO companies (slug, name) VALUES (%s, %s) ON CONFLICT (slug) DO NOTHING", (key, name))
    return _one(conn.execute("SELECT id FROM companies WHERE slug = %s", (key,)).fetchone())[0]


def job_stored(conn: Conn, job_id: str) -> bool:
    """Is ``job_id`` (``source:raw_id``) in the store? A hydrating provider asks before fetching a detail (D3.4)."""
    return conn.execute("SELECT 1 FROM jobs WHERE job_key = %s", (job_id,)).fetchone() is not None


def jobs_stored(conn: Conn, job_ids: Sequence[str]) -> set[str]:
    """Which of ``job_ids`` are in the store, asked once for a whole listing (the belt, once a board is listed)."""
    found: set[str] = set()
    ids = list(job_ids)
    for at in range(0, len(ids), 10_000):
        found.update(
            r[0] for r in conn.execute("SELECT job_key FROM jobs WHERE job_key = ANY(%s)", (ids[at : at + 10_000],))
        )
    return found


def mark_duplicate(conn: Conn, job_id: str, *, of: str) -> bool:
    """D6.4: ``job_id`` (an aggregator's copy, stored first) is a copy of ``of`` (the company's own posting): hidden
    behind it, a note event says so. A job already pointing at a canonical copy is left alone. True if marked."""
    row = conn.execute(
        "UPDATE jobs SET duplicate_of = (SELECT id FROM jobs WHERE job_key = %s), updated_at = %s"
        " WHERE job_key = %s AND duplicate_of IS NULL AND job_key <> %s RETURNING id",
        (of, _now(), job_id, of),
    ).fetchone()
    if row is None:
        return False
    _add_event(conn, row[0], "note", detail=f"duplicate: the company's own posting is {of}")
    return True


def record_alias(conn: Conn, name: str, company_id: int) -> bool:
    """Record ``name`` as another spelling of ``company_id`` (build slice 2.6), unless that spelling already reaches
    a company: then the two are one employer under two rows, a merge for the owner, not an alias. True if
    recorded (or already there)."""
    key = company_key(name)
    if not key:
        return False
    for sql in (
        "SELECT id FROM companies WHERE slug = %s",
        "SELECT company_id FROM company_slug_aliases WHERE alias = %s",
        "SELECT id FROM companies WHERE replace(slug, '-', '') = replace(%s, '-', '') ORDER BY id LIMIT 1",
    ):
        row = conn.execute(sql, (key,)).fetchone()
        if row is not None:
            return row[0] == company_id
    conn.execute("INSERT INTO company_slug_aliases (alias, company_id) VALUES (%s, %s)", (key, company_id))
    return True


def upsert_job(
    conn: Conn,
    job: Mapping[str, Any],
    *,
    first_seen_run: str | None = None,
) -> str:
    """Insert a new job, or re-sight an existing one. Returns the ``job_id``.

    ``job_id`` is ``source:raw_id`` (it becomes ``job_key``); it falls back to
    ``source:url`` when absent. ``url``, ``title``, ``company`` and ``source`` are
    required. ``years_required``, if given, must be an ``int`` (``0`` is valid;
    unknown is ``None``).

    New row: every Job column written, ``first_seen_run`` set (if given),
    ``status`` defaults to ``fetched``, ``first_seen_at``/``last_seen_at``/
    ``updated_at`` set, the company linked (created if new), the countries,
    content hash and role fingerprint computed, a ``seen`` event appended.

    Existing row (matched by ``job_id``): only ``last_seen_at``/``updated_at``
    are bumped and a ``seen`` event appended. Status, the scoring ledger, the
    outcome fields, and the Job content columns are all left untouched — a flaky
    re-fetch must never corrupt a good row or move a job backwards through the
    funnel. One exception: a job liveness dropped as ``liveness: gone`` that is
    listed again is reopened to ``filtered`` (the only status liveness drops
    from) -- a take-down and repost under the same id (2026-10-27).
    """
    job_id = _checked_job_id(job)
    now = _now()
    reopen = False
    with conn.transaction():
        row = conn.execute("SELECT id, status, status_detail FROM jobs WHERE job_key = %s", (job_id,)).fetchone()
        if row is None:
            countries, fingerprint = _role_of(job)
            # D6.3: a role already stored and open (a copy per city, a repost) -> this copy points at it
            canonical = conn.execute(
                "SELECT id FROM jobs WHERE role_fingerprint = %s AND closed_at IS NULL AND duplicate_of IS NULL"
                " ORDER BY id LIMIT 1",
                (fingerprint,),
            ).fetchone()
            values = _new_job_values(
                job, job_id, _company_id(conn, job["company"]), countries, fingerprint,
                canonical[0] if canonical else None, first_seen_run, now,
            )  # fmt: skip
            try:
                with conn.transaction():
                    new_id = _one(
                        conn.execute(
                            _q(
                                f"INSERT INTO jobs ({', '.join(_NEW_JOB_COLUMNS)})"
                                f" VALUES ({', '.join('%s' for _ in _NEW_JOB_COLUMNS)}) RETURNING id"
                            ),
                            values,
                        ).fetchone()
                    )[0]
            except psycopg.errors.UniqueViolation as err:
                raise ValueError(
                    f"url {job.get('url')!r} is already stored under a different "
                    f"job_id (dedup should have merged these upstream)"
                ) from err
            _add_event(conn, new_id, "seen", detail="first sighting", at=now)
        else:
            _touch(conn, row[0], detail="re-sighted", now=now)
            reopen = row[1] == "dropped" and (row[2] or "").startswith("liveness: gone")

    if reopen:
        set_status(conn, job_id, "filtered", detail="reopened: listed again after liveness: gone")
    return job_id


def upsert_jobs(
    conn: Conn,
    jobs: Sequence[Mapping[str, Any]],
    *,
    first_seen_run: str | None = None,
) -> int:
    """``upsert_job`` for a whole board: its new jobs saved in batches, one commit each, not a commit and ten round
    trips per job (crawl 5, 2026-11-08: saves queued up behind the run's one writer). Returns how many were new.

    A re-sighted job (or a job repeated in ``jobs``) goes through ``upsert_job``: the crawl has already taken those
    out, so they are rare. Every job is checked before the first is written."""
    checked = [(_checked_job_id(job), job) for job in jobs]
    stored = jobs_stored(conn, [job_id for job_id, _ in checked])
    fresh: dict[str, Mapping[str, Any]] = {}
    again: list[Mapping[str, Any]] = []
    for job_id, job in checked:
        if job_id in stored or job_id in fresh:
            again.append(job)
        else:
            fresh[job_id] = job
    items = list(fresh.items())
    for at in range(0, len(items), _INSERT_BATCH):
        chunk = items[at : at + _INSERT_BATCH]
        try:
            with conn.transaction():
                _insert_jobs(conn, chunk, first_seen_run)
        except psycopg.errors.UniqueViolation:  # a url stored under another id: one by one keeps those before it
            for _, job in chunk:
                upsert_job(conn, job, first_seen_run=first_seen_run)
    for job in again:
        upsert_job(conn, job, first_seen_run=first_seen_run)
    return len(fresh)


def _insert_jobs(conn: Conn, jobs: list[tuple[str, Mapping[str, Any]]], first_seen_run: str | None) -> None:
    """One batch of jobs known to be new, inside the caller's transaction. Each id is taken first, so a copy of a role
    earlier in the same batch (a copy per city, D6.3) can point at it without waiting for the insert."""
    now = _now()
    ids = [r[0] for r in conn.execute(
        "SELECT nextval(pg_get_serial_sequence('jobs', 'id')) FROM generate_series(1, %s)", (len(jobs),)
    )]  # fmt: skip
    companies = {name: _company_id(conn, name) for name in {str(job["company"]) for _, job in jobs}}
    roles = [_role_of(job) for _, job in jobs]
    canonical: dict[str, int] = {
        r[0]: r[1]
        for r in conn.execute(
            "SELECT DISTINCT ON (role_fingerprint) role_fingerprint, id FROM jobs WHERE role_fingerprint = ANY(%s)"
            " AND closed_at IS NULL AND duplicate_of IS NULL ORDER BY role_fingerprint, id",
            (list({fingerprint for _, fingerprint in roles}),),
        )
    }
    rows = []
    for new_id, (job_id, job), (countries, fingerprint) in zip(ids, jobs, roles, strict=True):
        root = canonical.setdefault(fingerprint, new_id)
        rows.append([
            new_id,
            *_new_job_values(job, job_id, companies[str(job["company"])], countries, fingerprint,
                             None if root == new_id else root, first_seen_run, now),
        ])  # fmt: skip
    cols = ("id", *_NEW_JOB_COLUMNS)
    with conn.cursor() as cur:
        cur.executemany(
            _q(
                f"INSERT INTO jobs ({', '.join(cols)}) OVERRIDING SYSTEM VALUE VALUES ({', '.join('%s' for _ in cols)})"
            ),
            rows,
        )
    conn.execute(
        "INSERT INTO job_events (job_id, kind, detail, at) SELECT id, 'seen', 'first sighting', %s::timestamptz"
        " FROM unnest(%s::bigint[]) AS id",
        (now, ids),
    )


def _checked_job_id(job: Mapping[str, Any]) -> str:
    """The job's ``job_id`` once its required fields are known good; raises on a job the store must not take."""
    for field in _REQUIRED_JOB_FIELDS:
        if not job.get(field):
            raise ValueError(f"job {job.get('job_id') or job.get('url')!r} is missing required field {field!r}")
    source = str(job["source"])
    job_id = str(job.get("job_id") or f"{source}:{job['url']}")
    if not job_id.startswith(source + ":"):
        raise ValueError(f"job_id {job_id!r} must start with its source {source!r} and ':' (D1.5)")
    yr = job.get("years_required")
    if yr is not None and not isinstance(yr, int):
        raise TypeError("years_required must be an int or None (0 = explicitly zero-experience role; unknown = None)")
    return job_id


def _role_of(job: Mapping[str, Any]) -> tuple[list[str], str]:
    """A new job's countries and the fingerprint of its role."""
    title = job["title"]
    countries = sorted(parse_location(job.get("location") or "", "", title)["countries"])
    return countries, role_fingerprint(company_key(job["company"]), title, job.get("description"), countries)


def _new_job_values(
    job: Mapping[str, Any],
    job_id: str,
    company_id: int | None,
    countries: list[str],
    fingerprint: str,
    canonical: int | None,
    first_seen_run: str | None,
    now: str,
) -> list[Any]:
    """A new job's values, in the order of ``_NEW_JOB_COLUMNS``."""
    values = [job.get(c) for c in _JOB_COLUMNS]
    if values[_JOB_COLUMNS.index("is_remote")] is not None:  # a 0/1 from an older caller is a bool
        values[_JOB_COLUMNS.index("is_remote")] = bool(values[_JOB_COLUMNS.index("is_remote")])
    return [
        *values, job_id[len(str(job["source"])) + 1 :], company_id, countries,
        content_hash(job["title"], job["company"], job.get("location"), job.get("description")),
        fingerprint, canonical, now, now, now, now, first_seen_run,
    ]  # fmt: skip


def fill_provenance(
    conn: Conn,
    job_ids: Iterable[str],
    *,
    company_slug: str | None,
    list_tag: str | None,
    provenance: str = "orphan",
    sources: Collection[str] | None = None,
) -> None:
    """Put each ATS job on its board (``provider`` = the job's source, ``board`` = ``company_slug``), where the
    job has no board yet. A board new to the store is created with ``provenance`` (the company list it came
    from) and ``list_tag``; an existing board's tag is filled only if it has none. JobSpy jobs get no board.

    ``sources``: only jobs of these sources are filed -- the board just read's own. A stored copy from another
    source that the crawl matched (the same role on the company's other board, or on a feed) belongs to its own
    board; filing it here made a board of that source under this slug (crawl 1, 2026-11-05: 35 boards such as
    "eightfold: albemarle.wd5.myworkdayjobs.com/external" and "himalayas: remoteok.com", none with a job).

    Never overwrites a stored value: the first sighting's provenance wins, so a later fetch
    from a differently tagged list can't rewrite history. Changes no other job column.
    """
    job_ids = list(job_ids)
    if company_slug is None or not job_ids:
        return
    with conn.transaction():
        for source in {r[0] for r in _sources(conn, job_ids)}:
            if source.startswith("jobspy-") or (sources is not None and source not in sources):
                continue
            conn.execute(
                "INSERT INTO boards (provider, board, status, provenance, list_tag) VALUES (%s, %s, 'active', %s, %s) "
                "ON CONFLICT (provider, lower(board), region) DO UPDATE SET list_tag = COALESCE(boards.list_tag, "
                "excluded.list_tag)",
                (source, company_slug, provenance, list_tag),
            )
            conn.execute(
                "UPDATE jobs SET board_id = (SELECT id FROM boards WHERE provider = %s AND lower(board) = lower(%s) "
                "AND region = '') WHERE job_key = ANY(%s) AND source = %s AND board_id IS NULL",
                (source, company_slug, job_ids, source),
            )


def load_boards(conn: Conn, provenances: Sequence[str], *, due_only: bool = False) -> list[Row]:
    """The boards a run crawls (decision D2.1): status pending or active, of the given provenances (``("all",)``
    = every provenance), each with its company's display name. Ordered by provider, then board, so a run and its
    ``--resume`` walk the same list. ``due_only`` (``crawl``, D5.1): only boards whose ``next_due_at`` has come and
    that are not resting after repeated failures (D5.2). ``last_ms``: the board's last crawl time, the belt's guide to
    its place (longest first)."""
    if not provenances:
        return []
    sql = (
        "SELECT b.id, b.provider, b.board, b.careers_url, b.provenance, b.list_tag, c.name, lc.duration_ms AS last_ms "
        "FROM boards b LEFT JOIN companies c ON c.id = b.company_id "
        "LEFT JOIN (SELECT DISTINCT ON (board_id) board_id, duration_ms FROM board_crawls"
        " ORDER BY board_id, started_at DESC) lc ON lc.board_id = b.id "
        "WHERE b.status IN ('pending', 'active')"
    )
    if due_only:
        sql += (
            " AND b.next_due_at <= now() AND NOT EXISTS (SELECT 1 FROM board_health h"
            " WHERE h.board_id = b.id AND h.cooldown_until > now())"
        )
    params: tuple = ()
    if tuple(provenances) != ("all",):
        sql += " AND b.provenance = ANY(%s)"
        params = (list(provenances),)
    return conn.execute(sql + " ORDER BY b.provider, lower(b.board), b.region", params).fetchall()


def import_board(
    conn: Conn,
    *,
    provider: str,
    board: str,
    name: str | None,
    provenance: str,
    source_name: str,
    list_tag: str | None = None,
    careers_url: str | None = None,
    enabled: bool = True,
    alias: bool = False,
) -> str:
    """Write one company-list entry into ``boards`` (``boards import``). With ``alias``, a known board filed under
    another spelling gets ``name`` recorded as an alias of its company (``record_alias``): for discovery whose
    match was checked (slices 2.4-2.6), never for a list taken on trust. ``name`` is ``None`` for a feed of many
    employers' jobs (a remote board): the board has no company, each job names its own. Returns what happened:

    ``new``        not stored yet: added as ``pending`` (D5.5), with its company.
    ``known``      already stored: only blank fields are filled; provenance and status never change (the first
                   sighting wins, as in ``fill_provenance``).
    ``re-enabled`` stored, retired earlier because the list disabled it, and enabled again: back to ``pending``.
    ``retired``    ``enabled: false`` in the list: the board is retired with that reason and is no longer crawled.
    ``skipped``    disabled and never stored: nothing to do.
    """
    row = conn.execute(
        "SELECT id, status, status_reason, company_id FROM boards "
        "WHERE provider = %s AND lower(board) = lower(%s) AND region = ''",
        (provider, board),
    ).fetchone()
    reason = f"disabled in {source_name}"
    if not enabled:
        if row is None:
            return "skipped"
        conn.execute("UPDATE boards SET status = 'retired', status_reason = %s WHERE id = %s", (reason, row["id"]))
        return "retired"
    if row is None:
        conn.execute(
            "INSERT INTO boards (provider, board, company_id, careers_url, status, provenance, list_tag) "
            "VALUES (%s, %s, %s, %s, 'pending', %s, %s)",
            (provider, board, _company_id(conn, name) if name else None, careers_url, provenance, list_tag),
        )
        return "new"
    # A known board keeps its company. Only a board without one looks the list's name up: looking it up anyway
    # would mint a company row nothing points at for every spelling the list differs on ("1910" vs "1910 Genetics").
    company_id = row["company_id"]
    if company_id is None and name:
        company_id = _company_id(conn, name)
    conn.execute(
        "UPDATE boards SET company_id = %s, careers_url = COALESCE(careers_url, %s), "
        "list_tag = COALESCE(list_tag, %s) WHERE id = %s",
        (company_id, careers_url, list_tag, row["id"]),
    )
    if alias and name and company_id is not None:
        record_alias(conn, name, company_id)
    if row["status"] == "retired" and row["status_reason"] == reason:
        conn.execute("UPDATE boards SET status = 'pending', status_reason = NULL WHERE id = %s", (row["id"],))
        return "re-enabled"
    return "known"


def _sources(conn: Conn, job_ids: list[str]) -> list[Row]:
    return conn.execute("SELECT DISTINCT source FROM jobs WHERE job_key = ANY(%s)", (job_ids,)).fetchall()


def set_status(
    conn: Conn,
    job_id: str,
    to_status: str,
    detail: str | None = None,
) -> None:
    """Move a job to ``to_status`` and append a ``status`` event.

    This is the deliberate stage-transition API; callers own the state machine.
    (The automatic no-regression guard is on ``upsert_job``, not here.)
    """
    if to_status not in STATUSES:
        raise ValueError(f"unknown status {to_status!r}; must be one of {STATUSES}")

    now = _now()
    with conn.transaction():
        row = conn.execute("SELECT id, status FROM jobs WHERE job_key = %s FOR UPDATE", (job_id,)).fetchone()
        if row is None:
            raise KeyError(f"no job with job_id {job_id!r}")
        conn.execute(
            "UPDATE jobs SET status = %s, status_detail = %s, status_changed_at = %s, updated_at = %s WHERE id = %s",
            (to_status, detail, now, now, row["id"]),
        )
        _add_event(conn, row["id"], "status", from_status=row["status"], to_status=to_status, detail=detail, at=now)


def set_score(
    conn: Conn,
    job_id: str,
    *,
    score: float,
    features: Mapping[str, Any],
    review_reason: Sequence[str] | None,
    score_version: str,
    embed_tag: str,
    skills_hash: str,
    profile_hash: str,
) -> None:
    """Store one scoring result and its four reproducibility stamps (v6). Not a status change:
    the caller moves ``extracted`` -> ``scored`` with ``set_status``."""
    now = _now()
    cur = conn.execute(
        "UPDATE jobs SET score = %s, score_features = %s, review_reason = %s, scored_at = %s, score_version = %s, "
        "score_embed_tag = %s, score_skills_hash = %s, score_profile_hash = %s, updated_at = %s WHERE job_key = %s",
        (score, Jsonb(dict(features)), list(review_reason) if review_reason is not None else None, now,
         score_version, embed_tag, skills_hash, profile_hash, now, job_id),
    )  # fmt: skip
    if cur.rowcount != 1:
        raise KeyError(f"no job with job_id {job_id!r}")


def release_job(conn: Conn, job_id: str) -> None:
    """The owner's override (D13): promote a scored job out of the review list and/or from below
    the apply line. Only a ``scored`` job can be released; a note event records it."""
    now = _now()
    with conn.transaction():
        row = conn.execute("SELECT id, status FROM jobs WHERE job_key = %s FOR UPDATE", (job_id,)).fetchone()
        if row is None:
            raise KeyError(f"no job with job_id {job_id!r}")
        if row["status"] != "scored":
            raise ValueError(f"job {job_id!r} is {row['status']!r}; only a scored job can be released")
        conn.execute("UPDATE jobs SET released_at = %s, updated_at = %s WHERE id = %s", (now, now, row["id"]))
        _add_event(conn, row["id"], "note", detail="scoring: released by the owner", at=now)


def set_years_required(conn: Conn, job_id: str, years: int | None) -> None:
    """Store the filter funnel's extracted years-required feature.

    Not a status change and not an event — ``years_required`` is a stored
    feature (docs/scoring.md §1), written once by the seniority gate regardless
    of whether the gate then keeps or drops the job.
    """
    cur = conn.execute(
        "UPDATE jobs SET years_required = %s, updated_at = %s WHERE job_key = %s", (years, _now(), job_id)
    )
    if cur.rowcount != 1:
        raise KeyError(f"no job with job_id {job_id!r}")


def set_extraction(
    conn: Conn,
    job_id: str,
    *,
    skills: Sequence[Mapping[str, str]],
    domain_bucket: str | None,
    legitimacy: str | None,
    extraction_confidence: str,
    extraction_version: str | None = None,
) -> None:
    """Store Step 3's skill-extraction output.

    Not a status change and not an event — same convention as
    ``set_years_required``: a stored feature, written once per job regardless
    of what the caller does with ``status`` next. ``skills`` is a list of
    ``{name, requirement}``, already vocab-canonicalized by the caller (this
    function does not touch the vocabulary); it replaces the job's
    ``job_skills`` rows in order, a name repeated in one list kept once (its
    first occurrence). ``domain_bucket``/``legitimacy`` are ``None`` on a
    too-thin-to-call skip; ``skills``/``extraction_confidence`` are always given
    (``[]`` / ``"low"`` for a skip). ``extraction_version`` (v5) stamps which
    model + prompt + schema produced it; the extraction stage always passes it.
    """
    with conn.transaction():
        jid = _id(conn, job_id)
        conn.execute(
            "UPDATE jobs SET domain_bucket = %s, legitimacy = %s, extraction_confidence = %s, "
            "extraction_version = %s, updated_at = %s WHERE id = %s",
            (domain_bucket, legitimacy, extraction_confidence, extraction_version, _now(), jid),
        )
        _replace_skills(conn, jid, skills)


def _replace_skills(conn: Conn, jid: int, skills: Sequence[Mapping[str, str]]) -> None:
    conn.execute("DELETE FROM job_skills WHERE job_id = %s", (jid,))
    _insert_skills(conn, jid, skills, 0)


def _insert_skills(conn: Conn, jid: int, skills: Sequence[Mapping[str, str]], start: int) -> None:
    """Append ``skills`` from position ``start``; a name repeated (or already stored) is kept once."""
    rows, names = [], set()
    for item in skills:
        if item["name"] not in names:
            rows.append((jid, item["name"], item["requirement"], item.get("source", "llm"), start + len(names)))
            names.add(item["name"])
    if rows:
        conn.cursor().executemany(
            "INSERT INTO job_skills (job_id, skill, requirement, source, position) VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (job_id, skill) DO NOTHING",
            rows,
        )


def set_dictionary_skills(conn: Conn, job_id: str, names: Sequence[str], version: str) -> None:
    """Replace a job's dictionary-found skills (D10.3) with ``names``, as good_to_have after the LLM's own, and
    stamp ``dictionary_version``. The LLM's rows are not touched; a name the LLM already listed is skipped."""
    with conn.transaction():
        jid = _id(conn, job_id)
        conn.execute("DELETE FROM job_skills WHERE job_id = %s AND source = 'dictionary'", (jid,))
        start = _one(
            conn.execute(
                "SELECT COALESCE(MAX(position) + 1, 0) AS n FROM job_skills WHERE job_id = %s", (jid,)
            ).fetchone()
        )["n"]
        _insert_skills(
            conn, jid, [{"name": n, "requirement": "good_to_have", "source": "dictionary"} for n in names], start
        )
        conn.execute("UPDATE jobs SET dictionary_version = %s WHERE id = %s", (version, jid))


def set_skills(conn: Conn, job_id: str, skills: Sequence[Mapping[str, str]], **columns: Any) -> None:
    """Rewrite a job's skills list (and any extraction ``columns`` given) without touching the rest -- for the
    re-canonicalization pass that rewrites spellings after a vocabulary merge."""
    allowed = {"extraction_confidence", "extraction_version"}
    if set(columns) - allowed:
        raise ValueError(f"set_skills only updates {sorted(allowed)}")
    with conn.transaction():
        jid = _id(conn, job_id)
        for col, value in columns.items():
            conn.execute(_q(f"UPDATE jobs SET {col} = %s WHERE id = %s"), (value, jid))  # col: checked above
        _replace_skills(conn, jid, skills)


def record_outcome(
    conn: Conn,
    job_id: str,
    outcome: str,
    detail: str | None = None,
    at: str | None = None,
) -> None:
    """Record a post-application outcome and append an ``outcome`` event.

    Does not change ``status`` — when a job moves to the ``outcome`` stage is
    the tracking slice's decision (build step 11). ``outcome`` is free text; the
    ``OUTCOMES`` tuple is the documented vocabulary, not a DB constraint.
    """
    now = _now()
    with conn.transaction():
        jid = _id(conn, job_id)
        conn.execute(
            "UPDATE jobs SET outcome = %s, outcome_at = %s, outcome_detail = %s, updated_at = %s WHERE id = %s",
            (outcome, at or now, detail, now, jid),
        )
        _add_event(conn, jid, "outcome", detail=f"{outcome}: {detail}" if detail else outcome, at=now)


def add_note(conn: Conn, job_id: str, text: str) -> None:
    """Append a free-text ``note`` event. Changes no column."""
    _add_event(conn, _id(conn, job_id), "note", detail=text, at=_now())


def touch_job(conn: Conn, job_id: str, *, run_id: str | None = None) -> None:
    """Record a re-sighting (dedup's cross-run match).

    Bumps ``last_seen_at``/``updated_at`` and appends a ``seen`` event. Does not
    change ``status``, ``first_seen_run``, or any Job column. Raises ``KeyError``
    if unknown. ``run_id`` (when given) is noted in the event detail.
    """
    now = _now()
    detail = "re-sighted (dedup match)" + (f" [{run_id}]" if run_id else "")
    with conn.transaction():
        _touch(conn, _id(conn, job_id), detail=detail, now=now)


def touch_jobs(conn: Conn, job_ids: Sequence[str], *, run_id: str | None = None) -> int:
    """``touch_job`` for a whole board's re-sighted jobs in two statements, not four round trips each (crawl 3,
    2026-11-07: 741,900 re-sightings a crawl, one by one, kept the run's one writer busy for most of an hour). Each
    job still gets its ``seen`` event, noting ``reopened`` when it had been closed. Returns how many were touched;
    an id not in the store is skipped."""
    ids = list(dict.fromkeys(job_ids))
    if not ids:
        return 0
    now = _now()
    detail = "re-sighted (dedup match)" + (f" [{run_id}]" if run_id else "")
    touched = 0
    for at in range(0, len(ids), 5_000):
        with conn.transaction():
            rows = conn.execute(
                "WITH old AS (SELECT id, closed_at IS NOT NULL AS was_closed FROM jobs WHERE job_key = ANY(%s)"
                " FOR UPDATE), upd AS (UPDATE jobs j SET last_seen_at = %s, updated_at = %s, closed_at = NULL"
                " FROM old WHERE j.id = old.id RETURNING j.id)"
                " INSERT INTO job_events (job_id, kind, detail, at)"
                " SELECT id, 'seen', CASE WHEN was_closed THEN %s ELSE %s END, %s FROM old RETURNING job_id",
                (ids[at : at + 5_000], now, now, f"{detail}; reopened", detail, now),
            ).fetchall()
            touched += len(rows)
    return touched


def _touch(conn: Conn, jid: int, *, detail: str, now: str) -> None:
    """A sighting: ``last_seen_at`` moves, and a job closed earlier (D5.3) is open again -- listed, so offered."""
    was_closed = _one(conn.execute("SELECT closed_at IS NOT NULL FROM jobs WHERE id = %s", (jid,)).fetchone())[0]
    conn.execute("UPDATE jobs SET last_seen_at = %s, updated_at = %s, closed_at = NULL WHERE id = %s", (now, now, jid))
    _add_event(conn, jid, "seen", detail=f"{detail}; reopened" if was_closed else detail, at=now)


def _add_event(
    conn: Conn,
    jid: int,
    kind: str,
    *,
    from_status: str | None = None,
    to_status: str | None = None,
    detail: str | None = None,
    at: str | None = None,
) -> None:
    conn.execute(
        "INSERT INTO job_events (job_id, kind, from_status, to_status, detail, at) VALUES (%s, %s, %s, %s, %s, %s)",
        (jid, kind, from_status, to_status, detail, at or _now()),
    )


# ─────────────────────────────────────────────────────────────────────────────
# reads
# ─────────────────────────────────────────────────────────────────────────────
def get_job(conn: Conn, job_id: str) -> dict | None:
    row = conn.execute(_JOB_SELECT + " WHERE j.job_key = %s", (job_id,)).fetchone()
    return dict(row) if row is not None else None


def job_exists(conn: Conn, job_id: str) -> bool:
    """True if ``job_id`` is already stored — the cross-run dedup check (§8)."""
    return conn.execute("SELECT 1 FROM jobs WHERE job_key = %s", (job_id,)).fetchone() is not None


def select_jobs(conn: Conn, where: str = "", params: Sequence[Any] = (), order: str = "") -> list[dict]:
    """Job dicts (``get_job``'s shape) for a ``where`` clause over the alias ``j`` (jobs) / ``b`` (boards).
    ``where`` and ``order`` are SQL written in code, never outside input; values always go in ``params``."""
    sql = _JOB_SELECT + (f" WHERE {where}" if where else "") + (f" ORDER BY {order}" if order else "")
    return [dict(r) for r in conn.execute(_q(sql), params)]


def iter_jobs(
    conn: Conn,
    *,
    status: str | None = None,
    source: str | None = None,
) -> Iterator[dict]:
    """Yield job rows (oldest first), optionally filtered by status and/or source."""
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("j.status = %s")
        params.append(status)
    if source is not None:
        clauses.append("j.source = %s")
        params.append(source)
    yield from select_jobs(conn, " AND ".join(clauses), params, "j.first_seen_at, j.job_key")


def next_jobs(conn: Conn, *, status: str, after_id: int, limit: int) -> list[dict]:
    """The next ``limit`` jobs of ``status`` past ``after_id``, in id order: for a queue too large to hold in memory."""
    return select_jobs(conn, "j.status = %s AND j.id > %s", (status, after_id), f"j.id LIMIT {int(limit)}")


def get_events(conn: Conn, job_id: str) -> list[dict]:
    """All events for a job, oldest first."""
    cur = conn.execute(
        "SELECT e.id, j.job_key AS job_id, e.kind, e.from_status, e.to_status, e.detail, e.at "
        "FROM job_events e JOIN jobs j ON j.id = e.job_id WHERE j.job_key = %s ORDER BY e.id",
        (job_id,),
    )
    return [dict(r) for r in cur]


def status_counts(conn: Conn) -> dict[str, int]:
    """``{status: count}`` over every known status — the dashboard funnel snapshot."""
    counts = dict.fromkeys(STATUSES, 0)
    for row in conn.execute("SELECT status, COUNT(*) AS n FROM jobs GROUP BY status"):
        counts[row["status"]] = row["n"]
    return counts


# ─────────────────────────────────────────────────────────────────────────────
# runs (v2) — the orchestrator's run bookkeeping. See docs/sourcing.md §9-10.
# ─────────────────────────────────────────────────────────────────────────────
def open_run(conn: Conn, run_id: str, *, kind: str, config_name: str | None) -> str:
    """Insert the ``running`` row. Returns ``started_at`` (the caller often wants it)."""
    if kind != "scoring":  # the schema also allows 'backfill' (old rows) and 'crawl' (the sourcing unit)
        raise ValueError(f"unknown run kind {kind!r}")
    now = _now()
    conn.execute(
        "INSERT INTO runs (run_id, kind, config_name, started_at, status) VALUES (%s, %s, %s, %s, 'running')",
        (run_id, kind, config_name, now),
    )
    return now


def checkpoint_run(conn: Conn, run_id: str, *, detail: str) -> None:
    """Update only ``detail`` (the JSON progress blob) — a mid-run checkpoint."""
    conn.execute("UPDATE runs SET detail = %s::jsonb WHERE run_id = %s", (detail, run_id))


def finish_run(
    conn: Conn,
    run_id: str,
    *,
    status: str,
    fetched: int = 0,
    collapsed_in_run: int = 0,
    matched_in_store: int = 0,
    persisted_new: int = 0,
    touched: int = 0,
    detail: str | None = None,
) -> None:
    if status not in RUN_STATUSES or status == "running":
        raise ValueError(f"cannot finish a run with status {status!r}")
    conn.execute(
        "UPDATE runs SET finished_at = %s, status = %s, fetched = %s, "
        "collapsed_in_run = %s, matched_in_store = %s, persisted_new = %s, "
        "touched = %s, detail = COALESCE(%s::jsonb, detail) WHERE run_id = %s",
        (_now(), status, fetched, collapsed_in_run, matched_in_store, persisted_new, touched, detail, run_id),
    )


def unfinished_run(conn: Conn, kind: str, config_name: str | None) -> dict | None:
    """Most recent ``running`` row for this (kind, config_name) — for ``--resume``."""
    row = conn.execute(
        "SELECT * FROM runs WHERE kind = %s AND config_name IS NOT DISTINCT FROM %s "
        "AND finished_at IS NULL ORDER BY started_at DESC LIMIT 1",
        (kind, config_name),
    ).fetchone()
    return dict(row) if row is not None else None


def sweep_stale_runs(conn: Conn, kind: str, config_name: str | None) -> int:
    """Mark still-``running`` rows for this (kind, config_name) as ``failed``.

    Called ONLY on a fresh (non-``--resume``) start, before ``open_run``. Scoped
    to the same operation so one config's start never fails another config's unfinished run.
    Assumes at most one live run per (kind, config_name) — true for the manual
    single-user CLI; add a lock/heartbeat if concurrent same-config runs appear.
    Returns the count swept.
    """
    cur = conn.execute(
        "UPDATE runs SET status = 'failed', finished_at = %s "
        "WHERE kind = %s AND config_name IS NOT DISTINCT FROM %s AND finished_at IS NULL",
        (_now(), kind, config_name),
    )
    return cur.rowcount


def list_runs(conn: Conn, *, limit: int = 20) -> list[dict]:
    cur = conn.execute("SELECT * FROM runs ORDER BY started_at DESC LIMIT %s", (limit,))
    return [dict(r) for r in cur]


# ─────────────────────────────────────────────────────────────────────────────
# cooldowns (v2, migration 0002) — cross-process durability for CooldownRegistry
# (docs §5). Kept until the sourcing unit's board_health replaces it.
# ─────────────────────────────────────────────────────────────────────────────
def load_cooldowns(conn: Conn) -> dict[str, float]:
    """``{key: until}`` (epoch seconds) for cooldowns that haven't expired."""
    now = time.time()
    return {r["key"]: r["until"] for r in conn.execute("SELECT key, until FROM cooldowns") if r["until"] > now}


def save_cooldown(conn: Conn, key: str, until: float, reason: str | None = None) -> None:
    """Write-through from ``CooldownRegistry.on_trip``. Extends, never shortens.

    NOTE: main thread only. The fetch workers (D4.1) queue their trips and the
    orchestrator writes them here; a worker thread must NOT call this directly.
    The single-connection / main-thread rule is load-bearing.
    """
    conn.execute(
        "INSERT INTO cooldowns (key, until, tripped_at, reason) VALUES (%s, %s, %s, %s) "
        "ON CONFLICT (key) DO UPDATE SET until = GREATEST(cooldowns.until, excluded.until), "
        "tripped_at = excluded.tripped_at, reason = excluded.reason",
        (key, until, _now(), reason),
    )


#: A job still unlisted this long after a complete crawl of its board is closed (D5.3): a listing that misses a job
#: once (a flaky page, a re-post) does not close it.
CLOSE_AFTER = "48 hours"


def record_board_run(conn: Conn, run_id: str, result: Any) -> int:
    """One board's crawl (build step 5): its ``board_crawls`` row (D5.4: ``ok`` for a crawl that saw the whole
    listing, ``partial`` for one that saw part of it, the reason in ``error``), its status (D5.5: ``pending`` becomes
    ``active`` on a clean crawl, a board that answers 404 is ``retired`` with the reason), and, after a crawl that
    saw the whole listing, its open jobs unlisted for ``CLOSE_AFTER`` soft-closed (D5.3: ``closed_at``, a note
    event; never deleted, reopened when listed again). Then the board's health (D5.2), cadence (D2.3) and next
    due time (D5.1). Returns how many jobs it closed."""
    closed = 0
    now = _now()
    with conn.transaction():
        if result.status == "ok":
            conn.execute(
                "UPDATE boards SET status = 'active', status_reason = NULL WHERE id = %s AND status = 'pending'",
                (result.board_id,),
            )
        elif result.status == "gone":
            conn.execute(
                "UPDATE boards SET status = 'retired', status_reason = %s WHERE id = %s AND status IN ('pending', 'active')",
                (f"gone: the board answered 404 ({now[:10]})", result.board_id),
            )
        if result.status == "ok" and result.complete:
            ids = [r[0] for r in conn.execute(
                "UPDATE jobs SET closed_at = %s, updated_at = %s WHERE board_id = %s AND closed_at IS NULL"
                f" AND last_seen_at < %s::timestamptz - interval '{CLOSE_AFTER}' RETURNING id",
                (now, now, result.board_id, now),
            ).fetchall()]  # fmt: skip
            for jid in ids:
                _add_event(conn, jid, "note", detail=f"closed: unlisted {CLOSE_AFTER} after a complete crawl", at=now)
            closed = len(ids)
        status = {"ok": "ok" if result.complete else "partial", "gone": "gone", "blocked": "blocked"}.get(
            result.status, "failed"
        )
        seconds = result.seconds or 0.0
        eligible = getattr(result, "eligible", 0)
        conn.execute(
            "INSERT INTO board_crawls (run_id, board_id, started_at, duration_ms, status, fetched, new, closed,"
            " eligible, error) VALUES (%s, %s, %s::timestamptz - make_interval(secs => %s), %s, %s, %s, %s, %s, %s, %s)"
            " ON CONFLICT (run_id, board_id) DO UPDATE SET started_at = excluded.started_at,"
            " duration_ms = excluded.duration_ms, status = excluded.status, fetched = excluded.fetched,"
            " new = excluded.new, closed = excluded.closed, eligible = excluded.eligible, error = excluded.error",
            (run_id, result.board_id, now, seconds, round(seconds * 1000), status, result.jobs, result.new, closed,
             eligible, result.detail),
        )  # fmt: skip
        _board_health(conn, result.board_id, status, result.jobs, result.detail, now)
        if status in ("ok", "partial"):
            _board_cadence(conn, result.board_id, eligible, now)
        _board_due(conn, run_id, result.board_id, now)
    return closed


#: D5.2 (freehire's rule): a board's crawl failing 3 times in a row rests it 6 h, doubling each further failure; one
#: clean crawl heals it. Never permanent. At most a week (2026-11-07, was a day): a board that refuses every time
#: (Cloudflare 403s, a login page) is then tried weekly, not daily -- 6 h, 12 h, 1 d, 2 d, 4 d, 7 d.
REST_AFTER_FAILURES = 3
REST_BASE_HOURS = 6
REST_MAX_HOURS = 7 * 24
#: D2.3 (b): a board whose last ``SLOW_AFTER_CRAWLS`` crawls listed no India/remote-eligible posting is crawled
#: weekly; one eligible posting brings it back to daily. 3 is Hiredra's choice: the plan leaves N open.
SLOW_AFTER_CRAWLS = 3
#: How long after a crawl a board is due again, a little under the cadence so a daily trigger never just misses it.
_DUE_AFTER = {"daily": "20 hours", "weekly": "6 days 20 hours"}


def _board_health(conn: Conn, board_id: int, status: str, jobs: int, error: str | None, now: str) -> None:
    if status in ("ok", "partial"):
        conn.execute(
            "INSERT INTO board_health (board_id, consecutive_failures, cooldown_until, last_success_at, last_yield_at)"
            " VALUES (%s, 0, NULL, %s, CASE WHEN %s > 0 THEN %s::timestamptz END)"
            " ON CONFLICT (board_id) DO UPDATE SET consecutive_failures = 0, cooldown_until = NULL,"
            " last_success_at = excluded.last_success_at,"
            " last_yield_at = COALESCE(excluded.last_yield_at, board_health.last_yield_at)",
            (board_id, now, jobs, now),
        )
    elif status in ("failed", "blocked"):
        failures = _one(
            conn.execute(
                "INSERT INTO board_health (board_id, consecutive_failures, last_failure_at, last_error)"
                " VALUES (%s, 1, %s, %s) ON CONFLICT (board_id) DO UPDATE SET"
                " consecutive_failures = board_health.consecutive_failures + 1,"
                " last_failure_at = excluded.last_failure_at, last_error = excluded.last_error"
                " RETURNING consecutive_failures",
                (board_id, now, error),
            ).fetchone()
        )[0]
        if failures >= REST_AFTER_FAILURES:
            hours = min(REST_BASE_HOURS * 2 ** (failures - REST_AFTER_FAILURES), REST_MAX_HOURS)
            conn.execute(
                "UPDATE board_health SET cooldown_until = %s::timestamptz + make_interval(hours => %s)"
                " WHERE board_id = %s",
                (now, hours, board_id),
            )


def _board_cadence(conn: Conn, board_id: int, eligible: int, now: str) -> None:
    if eligible:
        conn.execute("UPDATE boards SET cadence = 'daily', last_eligible_at = %s WHERE id = %s", (now, board_id))
        return
    recent = conn.execute(
        "SELECT eligible FROM board_crawls WHERE board_id = %s AND status IN ('ok', 'partial')"
        " ORDER BY started_at DESC LIMIT %s",
        (board_id, SLOW_AFTER_CRAWLS),
    ).fetchall()
    if len(recent) == SLOW_AFTER_CRAWLS and not any(r[0] for r in recent):
        conn.execute("UPDATE boards SET cadence = 'weekly' WHERE id = %s", (board_id,))


def _board_due(conn: Conn, run_id: str, board_id: int, now: str) -> None:
    """The board's next crawl: its cadence after this one, or later while it rests (D5.1, D5.2). Counted from the
    RUN's start, not the board's own crawl, so a run's boards fall due together the next day and the next run finds
    them all due at once (crawl 2's fell due over 6 hours)."""
    conn.execute(
        "UPDATE boards b SET next_due_at = GREATEST("
        " COALESCE((SELECT started_at FROM runs WHERE run_id = %s), %s::timestamptz)"
        " + (CASE b.cadence WHEN 'weekly' THEN %s ELSE %s END)::interval,"
        " COALESCE((SELECT h.cooldown_until FROM board_health h WHERE h.board_id = b.id), '-infinity'))"
        " WHERE b.id = %s",
        (run_id, now, _DUE_AFTER["weekly"], _DUE_AFTER["daily"], board_id),
    )


def clear_cooldown(conn: Conn, key: str | None = None) -> None:
    """Drop one cooldown, or all of them (manual override)."""
    if key is None:
        conn.execute("DELETE FROM cooldowns")
    else:
        conn.execute("DELETE FROM cooldowns WHERE key = %s", (key,))


# ─────────────────────────────────────────────────────────────────────────────
# skill_vocab (v3) — the growing canonical skill vocabulary (build step 3,
# see hiredra/vocab.py for the resolve logic that calls these).
# ─────────────────────────────────────────────────────────────────────────────
def touch_skill_vocab(conn: Conn, name: str) -> None:
    """Record a sighting of ``name``: insert it (``seen_count=1``) if new,
    else bump ``seen_count``. ``name`` is stored exactly as given — callers
    normalize case/whitespace before calling, this function does no folding.
    """
    conn.execute(
        "INSERT INTO skill_vocab (name, first_seen_at, seen_count) VALUES (%s, %s, 1) "
        "ON CONFLICT (name) DO UPDATE SET seen_count = skill_vocab.seen_count + 1",
        (name, _now()),
    )


# Vectors cross this boundary as opaque little-endian float32 ``bytes`` (hiredra.graph.index owns the codec), so
# the graph code is unchanged by the move; Postgres stores them as pgvector ``vector`` (float4 too: exact).
_VOCAB_SELECT = (
    "SELECT name, description, first_seen_at, seen_count, vector::real[] AS vector, embed_tag, mine, level, source, "
    "edges, description_source, embed_input FROM skill_vocab"
)


def _vocab_row(row: Row) -> dict:
    d = dict(row)
    if d["vector"] is not None:
        d["vector"] = struct.pack(f"<{len(d['vector'])}f", *d["vector"])
    return d


def _vector_text(blob: bytes) -> str:
    return "[" + ",".join(repr(x) for x in struct.unpack(f"<{len(blob) // 4}f", blob)) + "]"


def get_skill_vocab(conn: Conn, name: str) -> dict | None:
    """Exact lookup by canonical name (case-sensitive — fold before calling)."""
    row = conn.execute(_VOCAB_SELECT + " WHERE name = %s", (name,)).fetchone()
    return _vocab_row(row) if row is not None else None


# ─────────────────────────────────────────────────────────────────────────────
# skill graph nodes + aliases (v4) — build step 4. Persistence only: the Skill
# object, the vector codec and the embed/merge policy live in hiredra.graph.
# ─────────────────────────────────────────────────────────────────────────────
def add_market_skill(conn: Conn, name: str) -> bool:
    """Insert ``name`` as a ``source='market'`` node (``seen_count=0``: it has
    never been seen in one of OUR jobs). Insert-or-ignore: an existing node is
    left untouched (its ``seen_count``/``source`` are not bumped or rewritten),
    and a name that is already a merged alias is skipped -- a string is a node
    or an alias, never both. Returns True only if a new row was inserted.
    ``name`` is stored exactly as given (fold before calling).
    """
    with conn.transaction():
        if conn.execute("SELECT 1 FROM skill_alias WHERE alias = %s", (name,)).fetchone():
            return False
        cur = conn.execute(
            "INSERT INTO skill_vocab (name, first_seen_at, seen_count, source) "
            "VALUES (%s, %s, 0, 'market') ON CONFLICT (name) DO NOTHING",
            (name, _now()),
        )
        return cur.rowcount == 1


def resolve_alias(conn: Conn, name: str) -> str | None:
    """The canonical node ``name`` was merged into, or None if it isn't an alias."""
    row = conn.execute("SELECT canonical FROM skill_alias WHERE alias = %s", (name,)).fetchone()
    return row["canonical"] if row is not None else None


def add_alias(conn: Conn, alias: str, canonical: str) -> None:
    """Record that ``alias`` is another spelling of the existing node ``canonical``.

    Raises ``ValueError`` if ``canonical`` is not a node, if ``alias`` is itself a
    node (merge it with ``merge_skill`` instead -- that is what keeps seen_count
    and existing aliases from being lost), or if ``alias`` is already an alias of
    a DIFFERENT node (silently retargeting an alias would rewrite history).
    Re-adding an identical alias is a no-op.
    """
    if alias == canonical:
        raise ValueError(f"alias {alias!r} cannot point at itself")
    with conn.transaction():
        if conn.execute("SELECT 1 FROM skill_vocab WHERE name = %s", (canonical,)).fetchone() is None:
            raise ValueError(f"canonical skill {canonical!r} does not exist")
        if conn.execute("SELECT 1 FROM skill_vocab WHERE name = %s", (alias,)).fetchone() is not None:
            raise ValueError(f"{alias!r} is a canonical skill, not an alias -- use merge_skill")
        existing = resolve_alias(conn, alias)
        if existing is not None:
            if existing != canonical:
                raise ValueError(f"alias {alias!r} already points at {existing!r}, not {canonical!r}")
            return
        conn.execute(
            "INSERT INTO skill_alias (alias, canonical, created_at) VALUES (%s, %s, %s)", (alias, canonical, _now())
        )


def merge_skill(conn: Conn, dup: str, canonical: str) -> None:
    """Fold node ``dup`` into node ``canonical`` (one transaction).

    ``canonical`` gains ``dup``'s ``seen_count`` and the earlier ``first_seen_at``;
    any aliases that pointed at ``dup`` are re-pointed at ``canonical`` (aliases
    stay one hop, never a chain); ``dup`` is deleted and recorded as an alias of
    ``canonical``. ``dup``'s vector is dropped -- the surviving node's is kept.
    Which node survives is the caller's decision (this is mechanism, not policy).

    A ``mine`` node is never absorbed (``ValueError``): the owner's capability is
    edited in the master profile, not silently folded away. ``job_skills`` still
    stores whatever spelling extraction wrote; ``resolve_alias`` maps it back.
    """
    if dup == canonical:
        raise ValueError("cannot merge a skill into itself")
    with conn.transaction():
        d = conn.execute("SELECT * FROM skill_vocab WHERE name = %s FOR UPDATE", (dup,)).fetchone()
        c = conn.execute("SELECT * FROM skill_vocab WHERE name = %s FOR UPDATE", (canonical,)).fetchone()
        if d is None or c is None:
            missing = dup if d is None else canonical
            raise ValueError(f"skill {missing!r} does not exist")
        if d["mine"]:
            raise ValueError(f"{dup!r} is a 'mine' skill and is never merged away")
        conn.execute(
            "UPDATE skill_vocab SET seen_count = seen_count + %s, first_seen_at = LEAST(first_seen_at, %s) "
            "WHERE name = %s",
            (d["seen_count"], d["first_seen_at"], canonical),
        )
        # The alias rows are moved before the node goes: skill_alias.canonical cascades on delete.
        conn.execute("UPDATE skill_alias SET canonical = %s WHERE canonical = %s", (canonical, dup))
        conn.execute("DELETE FROM skill_vocab WHERE name = %s", (dup,))
        conn.execute(
            "INSERT INTO skill_alias (alias, canonical, created_at) VALUES (%s, %s, %s)", (dup, canonical, _now())
        )


def rename_skill(conn: Conn, old: str, new: str) -> None:
    """Rename node ``old`` to the unused name ``new``, keeping its counts and flags; its aliases follow it and
    ``old`` becomes an alias. The vector is cleared (the name is part of the embedding input)."""
    with conn.transaction():
        if conn.execute("SELECT 1 FROM skill_vocab WHERE name = %s", (old,)).fetchone() is None:
            raise ValueError(f"skill {old!r} does not exist")
        conn.execute("DELETE FROM skill_alias WHERE alias = %s AND canonical = %s", (new, old))  # it is old itself
        if conn.execute(
            "SELECT 1 FROM skill_vocab WHERE name = %s UNION SELECT 1 FROM skill_alias WHERE alias = %s", (new, new)
        ).fetchone():
            raise ValueError(f"{new!r} is already a skill or an alias")
        conn.execute(  # a copy under the new name first: the aliases' foreign key needs it to exist
            "INSERT INTO skill_vocab (name, description, first_seen_at, seen_count, mine, level, source, edges) "
            "SELECT %s, description, first_seen_at, seen_count, mine, level, source, edges FROM skill_vocab "
            "WHERE name = %s",
            (new, old),
        )
        conn.execute("UPDATE skill_alias SET canonical = %s WHERE canonical = %s", (new, old))
        conn.execute("DELETE FROM skill_vocab WHERE name = %s", (old,))
        conn.execute("INSERT INTO skill_alias (alias, canonical, created_at) VALUES (%s, %s, %s)", (old, new, _now()))


def remove_skill(conn: Conn, name: str) -> None:
    """Delete node ``name`` and every alias pointing at it (the skill-name cleanup: a compound split into its
    parts, or junk). The caller rewrites the jobs that list it first; ``job_skills`` has no foreign key. A ``mine``
    node is never removed (``ValueError``)."""
    with conn.transaction():
        row = conn.execute("SELECT mine FROM skill_vocab WHERE name = %s FOR UPDATE", (name,)).fetchone()
        if row is None:
            raise ValueError(f"skill {name!r} does not exist")
        if row["mine"]:
            raise ValueError(f"{name!r} is a 'mine' skill and is never removed")
        conn.execute("DELETE FROM skill_alias WHERE canonical = %s", (name,))
        conn.execute("DELETE FROM skill_vocab WHERE name = %s", (name,))


def add_artifact(
    conn: Conn,
    job_id: str,
    kind: str,
    path: str,
    sha256: str,
    *,
    model: str | None = None,
    prompt_version: str | None = None,
) -> None:
    """Record a file written for ``job_id`` (a packet's resume, cover letter, payload, claim report...)."""
    conn.execute(
        "INSERT INTO artifacts (job_id, kind, path, sha256, model, prompt_version) VALUES (%s, %s, %s, %s, %s, %s)",
        (_id(conn, job_id), kind, path, sha256, model, prompt_version),
    )


def artifacts_for(conn: Conn, job_id: str) -> list[dict]:
    """The job's artifacts, newest first per kind."""
    rows = conn.execute(
        "SELECT kind, path, sha256, model, prompt_version, created_at, used_at FROM artifacts "
        "WHERE job_id = (SELECT id FROM jobs WHERE job_key = %s) ORDER BY kind, created_at DESC, id DESC",
        (job_id,),
    )
    return [dict(r) for r in rows]


def record_llm_call(
    conn: Conn,
    *,
    model: str,
    stage: str,
    job_id: str | None,
    ok: bool,
    error_class: str | None = None,
    in_chars: int | None = None,
    out_chars: int | None = None,
    latency_ms: int | None = None,
) -> None:
    """One model call's outcome and sizes (never its text)."""
    conn.execute(
        "INSERT INTO llm_calls (model, stage, job_id, ok, error_class, in_chars, out_chars, latency_ms) "
        "VALUES (%s, %s, (SELECT id FROM jobs WHERE job_key = %s), %s, %s, %s, %s, %s)",
        (model, stage, job_id, ok, error_class, in_chars, out_chars, latency_ms),
    )


def iter_skill_vocab(conn: Conn) -> list[dict]:
    """Every node as a plain dict (all columns incl. ``vector`` bytes), by name."""
    return [_vocab_row(r) for r in conn.execute(_VOCAB_SELECT + " ORDER BY name")]


def apply_profile_overlay(
    conn: Conn,
    *,
    mine: Mapping[str, str],
    new_nodes: Mapping[str, str],
    aliases: Iterable[tuple[str, str]],
) -> None:
    """Rebuild the ``mine`` flags from the master profile, in ONE transaction (PF1).

    Every node first loses ``mine``/``level`` (the graph is rebuilt from the profile file, the
    source-of-truth rule). Then each existing node in ``mine`` ({name: level}) gets them back,
    each name in ``new_nodes`` ({name: level}) is created as a ``source='profile'`` node, and
    each ``(alias, canonical)`` is recorded. Before committing, the alias invariant is
    re-checked (no string is both a node and an alias; no alias points at another alias); any
    violation rolls the whole overlay back. ``ValueError`` if a ``mine`` name is not a node or
    a new name already exists.
    """
    now = _now()
    with conn.transaction():
        conn.execute("UPDATE skill_vocab SET mine = false, level = NULL WHERE mine OR level IS NOT NULL")
        for name, level in mine.items():
            cur = conn.execute("UPDATE skill_vocab SET mine = true, level = %s WHERE name = %s", (level, name))
            if cur.rowcount != 1:
                raise ValueError(f"profile overlay: {name!r} is not a node")
        for name, level in new_nodes.items():
            if conn.execute("SELECT 1 FROM skill_vocab WHERE name = %s", (name,)).fetchone():
                raise ValueError(f"profile overlay: new node {name!r} already exists")
            conn.execute(
                "INSERT INTO skill_vocab (name, first_seen_at, seen_count, source, mine, level) "
                "VALUES (%s, %s, 0, 'profile', true, %s)",
                (name, now, level),
            )
        for alias, canonical in aliases:
            existing = conn.execute("SELECT canonical FROM skill_alias WHERE alias = %s", (alias,)).fetchone()
            if existing is not None:
                if existing["canonical"] != canonical:
                    raise ValueError(f"profile overlay: alias {alias!r} already points at {existing['canonical']!r}")
                continue
            if conn.execute("SELECT 1 FROM skill_vocab WHERE name = %s", (canonical,)).fetchone() is None:
                raise ValueError(
                    f"profile overlay broke the alias invariant: node+alias [], chains [], dangling [{alias!r}]"
                )
            conn.execute(
                "INSERT INTO skill_alias (alias, canonical, created_at) VALUES (%s, %s, %s)", (alias, canonical, now)
            )
        both = conn.execute("SELECT alias FROM skill_alias WHERE alias IN (SELECT name FROM skill_vocab)").fetchall()
        chains = conn.execute(
            "SELECT alias FROM skill_alias WHERE canonical IN (SELECT alias FROM skill_alias)"
        ).fetchall()
        if both or chains:
            raise ValueError(
                "profile overlay broke the alias invariant: "
                f"node+alias {[r[0] for r in both]}, chains {[r[0] for r in chains]}, dangling []"
            )


def list_skill_aliases(conn: Conn) -> dict[str, list[str]]:
    """``{canonical: [aliases…]}`` (aliases sorted), only for nodes that have any."""
    out: dict[str, list[str]] = {}
    for r in conn.execute("SELECT canonical, alias FROM skill_alias ORDER BY canonical, alias"):
        out.setdefault(r["canonical"], []).append(r["alias"])
    return out


def _input_stale(row: Row | Mapping[str, Any], inputs: Mapping[str, str] | None) -> bool:
    """The vector was made from another text than the node's input today (``inputs``: name -> expected input)."""
    return inputs is not None and row["embed_input"] != inputs.get(row["name"], row["name"])


def skills_needing_embedding(
    conn: Conn,
    embed_tag: str,
    limit: int | None = None,
    weights: Mapping[str, int] | None = None,
    inputs: Mapping[str, str] | None = None,
) -> list[str]:
    """Nodes with no vector yet, one made under a different ``embed_tag``, or (with ``inputs``, name -> today's
    embedding input) one made from a different text -- a changed description. This IS the resumable work queue
    for an index build: a chunk's vectors commit before the next chunk starts, so re-running just continues.
    Highest-value first -- ``mine`` nodes, then the most-sighted in OUR jobs,
    then (if ``weights`` is given, e.g. market document frequency) the most
    common, then by name -- so an interrupted build has embedded what scoring
    is most likely to need.
    """
    rows = [
        r
        for r in conn.execute(
            "SELECT name, mine, seen_count, embed_input, (vector IS NULL OR embed_tag IS DISTINCT FROM %s) AS old "
            "FROM skill_vocab",
            (embed_tag,),
        ).fetchall()
        if r["old"] or _input_stale(r, inputs)
    ]
    w = weights or {}
    rows.sort(key=lambda r: (-r["mine"], -r["seen_count"], -w.get(r["name"], 0), r["name"]))
    names = [r["name"] for r in rows]
    return names if limit is None else names[:limit]


def skill_index_status(conn: Conn, embed_tag: str, inputs: Mapping[str, str] | None = None) -> dict[str, int]:
    """Counts describing the embedded index against the live ``embed_tag``:
    ``total`` nodes, ``current`` (vector under this tag), ``stale`` (a vector
    under another tag, or with ``inputs`` made from another text), ``unembedded`` (no vector), plus
    ``market``/``jd``/``profile`` node counts and ``aliases``."""
    row = conn.execute(
        "SELECT COUNT(*) AS total, "
        "COUNT(*) FILTER (WHERE vector IS NOT NULL AND embed_tag IS NOT DISTINCT FROM %s) AS current, "
        "COUNT(*) FILTER (WHERE vector IS NOT NULL AND embed_tag IS DISTINCT FROM %s) AS stale, "
        "COUNT(*) FILTER (WHERE vector IS NULL) AS unembedded, "
        "COUNT(*) FILTER (WHERE source = 'market') AS market, COUNT(*) FILTER (WHERE source = 'jd') AS jd, "
        "COUNT(*) FILTER (WHERE source = 'profile') AS profile FROM skill_vocab",
        (embed_tag, embed_tag),
    ).fetchone()
    row = _one(row)
    out = {k: int(row[k] or 0) for k in row.keys()}  # noqa: SIM118 -- a Row is a tuple: `in row` would test its values
    if inputs is not None:
        moved = sum(
            _input_stale(r, inputs)
            for r in conn.execute(
                "SELECT name, embed_input FROM skill_vocab WHERE vector IS NOT NULL AND embed_tag IS NOT DISTINCT FROM %s",
                (embed_tag,),
            )
        )
        out["current"] -= moved
        out["stale"] += moved
    out["aliases"] = _one(conn.execute("SELECT COUNT(*) FROM skill_alias").fetchone())[0]
    return out


def invalidate_skill_vectors(conn: Conn) -> int:
    """Drop EVERY stored vector and its tag, so the whole index re-enters the
    embedding queue. Used when the canary shows the provider changed weights
    under an unchanged model id: those vectors are no longer comparable to
    anything embedded from now on. Returns the number of rows cleared."""
    cur = conn.execute(
        "UPDATE skill_vocab SET vector = NULL, embed_tag = NULL, embed_input = NULL WHERE vector IS NOT NULL"
    )
    return cur.rowcount


def set_skill_vectors(conn: Conn, items: Sequence[tuple], embed_tag: str) -> None:
    """Write ``(name, vector_blob)`` or ``(name, vector_blob, input_text)`` items and stamp them with ``embed_tag``
    (and the exact text embedded, ``embed_input``; the bare name when not given), all in ONE transaction: a chunk
    lands whole or not at all. An unknown ``name`` raises ``KeyError`` and rolls the whole batch back -- vectors
    are never silently dropped."""
    with conn.transaction():
        for name, blob, *rest in items:
            cur = conn.execute(
                "UPDATE skill_vocab SET vector = %s::vector, embed_tag = %s, embed_input = %s WHERE name = %s",
                (_vector_text(blob), embed_tag, rest[0] if rest else name, name),
            )
            if cur.rowcount != 1:
                raise KeyError(f"no skill_vocab row named {name!r}")
