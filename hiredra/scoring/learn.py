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
    """The Main fields, joined: the ratings given under them belong to them (#95)."""
    from hiredra import settings

    return "+".join(settings.main_fields(settings.load_roles() if roles is None else roles))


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
    """The latest rating per job under ``key``, joined to the job's stored skills (or, for a job only a score file
    brought, the copy the rating carries, #94). Returns (jobs, left-out notes): a job dropped since, or with no stored
    score, cannot teach."""
    rows = conn.execute(
        "SELECT DISTINCT ON (coalesce(j.job_key, r.job_key)) coalesce(j.job_key, r.job_key) AS job_key, r.stars, "
        "coalesce(j.status, 'scored') AS status, j.status_detail, coalesce(j.score_features, r.features) AS score_features "
        "FROM ratings r LEFT JOIN jobs j ON j.id = r.job_id WHERE r.field_key = %s "
        "ORDER BY coalesce(j.job_key, r.job_key), r.id DESC",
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
    return next_in(conn, key) <= 0


def bring_in(conn, key: str, base: Weights, graph_cfg: GraphConfig) -> None:
    """The rating sheet's ratings, once, and the numbers learned from them: run when the Score numbers page opens."""
    with conn.transaction():
        if import_sheet(conn, key) and due(conn, key):
            learn_now(conn, key, base, graph_cfg)


def next_in(conn, key: str) -> int:
    """How many more ratings until the numbers are learned again."""
    n = conn.execute("SELECT count(*) AS n FROM ratings WHERE field_key = %s", (key,)).fetchone()["n"]
    last = conn.execute(
        "SELECT ratings FROM score_learning WHERE field_key = %s ORDER BY id DESC LIMIT 1", (key,)
    ).fetchone()
    return EVERY - (n - (last["ratings"] if last else 0))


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
    """``base`` with the latest learned numbers for the current fields (or ``base`` itself if none are learned), and
    the star lines the user moved by hand while Manual is on. Hand lines change no score, so not the stamp: the apply
    line stays the learned 4|5 line."""
    key = field_key() if key is None else key
    w = learned_numbers(conn, base, graph_cfg, key)
    hand = hand_lines(conn, key)
    return w if hand is None else replace(w, star_lines=hand)


def learned_numbers(conn, base: Weights, graph_cfg: GraphConfig, key: str) -> Weights:
    """``base`` with the latest learned numbers and lines for ``key``; ``base`` itself if none are learned."""
    row = conn.execute("SELECT * FROM score_learning WHERE field_key = %s ORDER BY id DESC LIMIT 1", (key,)).fetchone()
    if row is None:
        return base
    lines = _lines(row)
    return renumbered(base, graph_cfg, w_domain=row["w_domain"], w_gap=row["w_gap"], cover_bar=row["cover_bar"],
                      good_to_have_factor=row["nice_to_have"], star_lines=lines, apply_line=lines[3])  # fmt: skip


def _lines(row) -> tuple[float, float, float, float]:
    return row["line_1_2"], row["line_2_3"], row["line_3_4"], row["line_4_5"]


def hand_lines(conn, key: str) -> tuple[float, float, float, float] | None:
    """The lines the user set while Manual is on, or None in Auto."""
    row = conn.execute("SELECT * FROM score_lines WHERE field_key = %s ORDER BY id DESC LIMIT 1", (key,)).fetchone()
    return _lines(row) if row is not None and row["manual"] else None


def last_hand_lines(conn, key: str) -> tuple[float, float, float, float] | None:
    """The lines last set by hand, in Auto too: Manual starts from them again."""
    row = conn.execute(
        "SELECT * FROM score_lines WHERE field_key = %s AND manual ORDER BY id DESC LIMIT 1", (key,)
    ).fetchone()
    return None if row is None else _lines(row)


def set_lines(conn, key: str, lines: tuple[float, float, float, float] | None) -> None:
    """Manual with ``lines``, or back to Auto with None."""
    if lines is not None and (len(lines) != 4 or any(b < a for a, b in itertools.pairwise(lines))):
        raise ValueError("star lines must be 4 numbers that do not go down")
    conn.execute(
        "INSERT INTO score_lines (field_key, manual, line_1_2, line_2_3, line_3_4, line_4_5) VALUES (%s, %s, %s, %s, %s, %s)",
        (key, lines is not None, *(lines or (None,) * 4)),
    )


def ratings_under(conn, key: str) -> int:
    """The jobs rated under ``key`` (a job rated again counts once)."""
    return conn.execute(
        "SELECT count(DISTINCT coalesce(job_id::text, job_key)) AS n FROM ratings WHERE field_key = %s", (key,)
    ).fetchone()["n"]


def weights_in_use(conn) -> Weights:
    """The numbers every score and star uses now."""
    g = load_graph_config()
    return in_use(conn, load_weights(g), g)


def resume_line(conn, w: Weights | None = None) -> float | None:
    """The score from which a job gets its résumé by itself: the line under the lowest star level ticked on the Score
    numbers page (#94; 4 and 5 stars by default). With no apply line yet, None: nothing is promoted."""
    from hiredra import settings

    w = weights_in_use(conn) if w is None else w
    if w.apply_line is None:
        return None
    return w.star_lines[settings.load_resume_from() - 2]


def per_star(scores: list[float], lines: tuple[float, ...]) -> list[int]:
    """How many of ``scores`` have 1, 2, 3, 4 and 5 stars."""
    c = Counter(stars(s, lines) for s in scores)
    return [c[n] for n in range(1, 6)]
