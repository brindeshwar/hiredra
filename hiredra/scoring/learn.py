"""The score numbers that learn from the user's star ratings (decisions #87, #94).

    python -m hiredra.scoring learn            # dry run: what the ratings set, beside the numbers in use
    python -m hiredra.scoring learn --write    # save them; every score uses them from then on

Only ratings teach: applying or passing a job does not. The formula is locked: the learning moves only the field weight
(``w_domain``), the missing-skill weight (``w_gap``), covered-from (``cover_bar``) and nice-to-have
(``good_to_have_factor``), over the calibration grid without its zero weights, and keeps the rest of the numbers in
``config/weights.yml``. Within ``calibrate.NEAR_BEST`` of the best order it keeps the setting that changes the fewest
numbers from the starting ones. Then the four star lines: each line between two star levels that have ratings is the
score that best splits those two levels (balanced accuracy, ``calibrate.apply_line``); a level no one has rated yet is
empty, so its line equals its neighbour's, and there is no line below the lowest rated level or above the highest. Lines
are cut to 6 decimals, as the shipped ones are, so the same ratings give the same score_version.

The first time, the owner's ratings from the rating sheet (``data/calibration/job_ratings.csv``) come in as stars:
Apply 5, Maybe 3, Pass 1. A model never sets a number (rule 3): this is code over the user's own ratings.
"""

from __future__ import annotations

import csv
import itertools
import math
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path

from hiredra.graph.config import GraphConfig, load_graph_config
from hiredra.scoring import calibrate as cal
from hiredra.scoring.score import Weights, load_weights, renumbered, stars

#: Every this many new ratings, the numbers are learned again from all of them (#87).
EVERY = 10
FROM_SHEET = {"apply": 5, "maybe": 3, "skip": 1}
_RANK = {str(n): n for n in range(1, 6)}


@dataclass(frozen=True)
class Learned:
    w_domain: float
    w_gap: float
    cover_bar: float
    nice_to_have: float
    lines: tuple[float, float, float, float]
    ratings: int  # rated jobs learned from
    agreement: float | None


def field_key(roles=None) -> str:
    """The fields of the picked roles, joined: the ratings given under them belong to them."""
    from hiredra import settings

    fields = settings.role_fields(settings.load_roles() if roles is None else roles)
    return "+".join(fields) or "start"


# ─────────────────────────────────────────────────────────────────────────────
# ratings
# ─────────────────────────────────────────────────────────────────────────────
def import_sheet(conn, key: str, path: Path | None = None) -> int:
    """The rating sheet's latest rating per job, as stars, once: nothing happens if any were imported before or the
    file is not there. Returns the number of ratings added."""
    path = cal.RATINGS_PATH if path is None else path
    if not path.exists() or conn.execute("SELECT 1 FROM ratings WHERE source = 'imported' LIMIT 1").fetchone():
        return 0
    latest: dict[str, dict] = {}
    with path.open(encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            latest[row["job_id"]] = row  # later rows win
    added = 0
    for job_key, row in latest.items():
        got = conn.execute("SELECT id FROM jobs WHERE job_key = %s", (job_key,)).fetchone()
        if got is None or row["rating"] not in FROM_SHEET:
            continue
        job_id = got["id"] if isinstance(got, dict) else got[0]
        conn.execute(
            "INSERT INTO ratings (job_id, stars, source, field_key, rated_at) VALUES (%s, %s, 'imported', %s, %s)",
            (job_id, FROM_SHEET[row["rating"]], key, row["sampled_at"] or None),
        )
        added += 1
    return added


def rate(conn, job_id: int, n: int, source: str, key: str) -> None:
    """Save one rating (the forms call this)."""
    conn.execute(
        "INSERT INTO ratings (job_id, stars, source, field_key) VALUES (%s, %s, %s, %s)", (job_id, n, source, key)
    )


def load(conn, key: str) -> tuple[list[cal.RatedJob], list[str]]:
    """The latest rating per job under ``key``, joined to the job's stored skills. Returns (jobs, left-out notes): a
    job dropped since, or with no stored score, cannot teach."""
    rows = conn.execute(
        "SELECT DISTINCT ON (r.job_id) j.job_key, r.stars, j.status, j.status_detail, j.score_features "
        "FROM ratings r JOIN jobs j ON j.id = r.job_id WHERE r.field_key = %s ORDER BY r.job_id, r.id DESC",
        (key,),
    ).fetchall()
    levels = cal.mine_levels(conn)
    jobs, left_out = [], []
    for r in rows:
        if r["score_features"] is None:
            left_out.append(f"{r['job_key']}: no stored score")
        elif r["status"] == "dropped":
            left_out.append(f"{r['job_key']} ({r['stars']} stars): dropped, {r['status_detail']}")
        else:
            jobs.append(cal._rated_job(r["job_key"], "all", str(r["stars"]), "", r["score_features"], levels))
    return jobs, left_out


# ─────────────────────────────────────────────────────────────────────────────
# learning
# ─────────────────────────────────────────────────────────────────────────────
def locked_grid(start: cal.Combo, adj: float, have: float) -> list[cal.Combo]:
    """The settings the learning may pick: the four numbers over the calibration grid, no weight at 0, the rest as
    ``start``."""
    return [
        replace(start, w_domain=a, w_gap=b, cover_bar=c, x=d)
        for a, b, c, d in itertools.product(
            [v for v in cal.GRID_W_DOMAIN if v > 0],
            [v for v in cal.GRID_W_GAP if v > 0],
            cal.cover_bars(adj, have),
            cal.GRID_X,
        )
    ]


def _cut(line: float) -> float:
    return math.floor(line * 1e6) / 1e6


def star_lines(scores: list[float], rated: list[int]) -> tuple[float, float, float, float]:
    """The four lines from rated jobs' scores and their stars (see the module text). With no ratings every line is
    -Infinity; with one rated level, nothing is below or above it."""
    present = sorted(set(rated))
    lines: list[float | None] = [None] * 4
    for lo, hi in itertools.pairwise(present):
        pair = [s for s, n in zip(scores, rated, strict=True) if n in (lo, hi)]
        marks = ["apply" if n == hi else "skip" for n in rated if n in (lo, hi)]
        line, _ = cal.apply_line(pair, marks)
        assert line is not None  # both levels are present
        for k in range(lo, hi):
            lines[k - 1] = _cut(line)
    out, floor = [], -math.inf
    for k, line in enumerate(lines, start=1):
        if line is None:
            line = -math.inf if present and k < present[0] else math.inf if present else -math.inf
        floor = max(floor, line)  # a line never sits below the one under it
        out.append(floor)
    return out[0], out[1], out[2], out[3]


def learn(jobs: list[cal.RatedJob], base: Weights, graph_cfg: GraphConfig) -> Learned:
    """The numbers the ratings set. ``base`` is the starting numbers (``config/weights.yml``)."""
    have, adj = graph_cfg.have, graph_cfg.adj
    start = cal.default_combo(base)
    rated = [j.rating for j in jobs]
    results = [
        (c, cal.agreement(cal.score_all(jobs, c, base, have, adj), rated, _RANK)[0])
        for c in locked_grid(start, adj, have)
    ]
    if results and results[0][1] is not None:  # some pair of jobs has different stars
        chosen, a = cal.choose([(c, x) for c, x in results if x is not None], start)
    else:
        chosen, a = start, None
    scores = cal.score_all(jobs, chosen, base, have, adj)
    lines = star_lines(scores, [int(r) for r in rated])
    return Learned(chosen.w_domain, chosen.w_gap, chosen.cover_bar, chosen.x, lines, len(jobs), a)


def save(conn, key: str, got: Learned) -> None:
    n = conn.execute("SELECT count(*) AS n FROM ratings WHERE field_key = %s", (key,)).fetchone()["n"]
    conn.execute(
        "INSERT INTO score_learning (field_key, ratings, w_domain, w_gap, cover_bar, nice_to_have, line_1_2, line_2_3, "
        "line_3_4, line_4_5, agreement) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (key, n, got.w_domain, got.w_gap, got.cover_bar, got.nice_to_have, *got.lines, got.agreement),
    )


def due(conn, key: str) -> bool:
    """True when there are ``EVERY`` new ratings under ``key`` since the numbers were last learned."""
    n = conn.execute("SELECT count(*) AS n FROM ratings WHERE field_key = %s", (key,)).fetchone()["n"]
    last = conn.execute(
        "SELECT ratings FROM score_learning WHERE field_key = %s ORDER BY id DESC LIMIT 1", (key,)
    ).fetchone()
    return n - (last["ratings"] if last else 0) >= EVERY


def learn_now(conn, key: str, base: Weights, graph_cfg: GraphConfig) -> Learned | None:
    """Learn from every rating under ``key`` and save the numbers. None when no rated job can teach."""
    jobs, _ = load(conn, key)
    if not jobs:
        return None
    got = learn(jobs, base, graph_cfg)
    save(conn, key, got)
    return got


# ─────────────────────────────────────────────────────────────────────────────
# the numbers in use
# ─────────────────────────────────────────────────────────────────────────────
def in_use(conn, base: Weights, graph_cfg: GraphConfig, key: str | None = None) -> Weights:
    """``base`` with the latest learned numbers for the current fields, or ``base`` itself if none are learned."""
    row = conn.execute(
        "SELECT * FROM score_learning WHERE field_key = %s ORDER BY id DESC LIMIT 1",
        (field_key() if key is None else key,),
    ).fetchone()
    if row is None:
        return base
    lines = (row["line_1_2"], row["line_2_3"], row["line_3_4"], row["line_4_5"])
    return renumbered(base, graph_cfg, w_domain=row["w_domain"], w_gap=row["w_gap"], cover_bar=row["cover_bar"],
                      good_to_have_factor=row["nice_to_have"], star_lines=lines, apply_line=lines[3])  # fmt: skip


def weights_in_use(conn) -> Weights:
    """The numbers every score and star uses now."""
    g = load_graph_config()
    return in_use(conn, load_weights(g), g)


def per_star(scores: list[float], lines: tuple[float, ...]) -> list[int]:
    """How many of ``scores`` have 1, 2, 3, 4 and 5 stars."""
    c = Counter(stars(s, lines) for s in scores)
    return [c[n] for n in range(1, 6)]
