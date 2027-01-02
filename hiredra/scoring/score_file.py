"""The score file (#94, #95): the user's star ratings with their jobs, and the numbers learned from them, as JSON.

It is an export, never the live state (the database is). Saving writes every rating with the job's key, title,
company, field and skills and its stored score features, the latest learned numbers and the latest star lines for
each set of Main fields. Loading adds the ratings that are not here yet (a job this computer never fetched comes with
its copy, migration 0015), sets the hand lines the file had in Manual, and learns the numbers again from the ratings:
the weights in the file are shown, never read back, so no weight can be written by hand.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime
from typing import Any

from psycopg.types.json import Jsonb

from hiredra.graph.config import load_graph_config
from hiredra.scoring import learn
from hiredra.scoring.score import load_weights

KIND = "hiredra-score"
VERSION = 1


class NotAScoreFile(ValueError):
    """The text is not a score file this app can read; the message says why."""


def _num(x: float | None) -> float | None:
    return None if x is None or math.isinf(x) else x


def export(conn) -> dict[str, Any]:
    rows = conn.execute(
        "SELECT r.field_key, r.stars, r.source, r.rated_at, coalesce(j.job_key, r.job_key) AS job_key, "
        "coalesce(j.title, r.title) AS title, coalesce(j.company, r.company) AS company, "
        "coalesce(j.score_features, r.features) AS features FROM ratings r LEFT JOIN jobs j ON j.id = r.job_id "
        "ORDER BY r.id"
    ).fetchall()
    ratings = []
    for r in rows:
        f = r["features"] or {}
        ratings.append({
            "field_key": r["field_key"],
            "stars": r["stars"],
            "source": r["source"],
            "rated_at": r["rated_at"].isoformat(),
            "job_key": r["job_key"],
            "title": r["title"],
            "company": r["company"],
            "field": f.get("domain_bucket"),
            "skills": [s["skill"] for s in f.get("skills", []) if s.get("skill")],
            "features": r["features"],
        })  # fmt: skip
    learned = [
        {
            "field_key": r["field_key"],
            "ratings": r["ratings"],
            "w_domain": r["w_domain"],
            "w_gap": r["w_gap"],
            "cover_bar": r["cover_bar"],
            "nice_to_have": r["nice_to_have"],
            "lines": [_num(r[k]) for k in ("line_1_2", "line_2_3", "line_3_4", "line_4_5")],
            "agreement": r["agreement"],
            "learned_at": r["learned_at"].isoformat(),
        }
        for r in conn.execute("SELECT DISTINCT ON (field_key) * FROM score_learning ORDER BY field_key, id DESC")
    ]
    lines = [
        {
            "field_key": r["field_key"],
            "manual": r["manual"],
            "lines": [r[k] for k in ("line_1_2", "line_2_3", "line_3_4", "line_4_5")] if r["manual"] else None,
        }
        for r in conn.execute("SELECT DISTINCT ON (field_key) * FROM score_lines ORDER BY field_key, id DESC")
    ]
    return {"kind": KIND, "version": VERSION, "saved_at": datetime.now(UTC).isoformat(), "ratings": ratings,
            "learned": learned, "lines": lines}  # fmt: skip


def _check(data: Any) -> None:
    if not isinstance(data, dict) or data.get("kind") != KIND:
        raise NotAScoreFile("not a score file")
    if data.get("version") != VERSION:
        raise NotAScoreFile(f"a score file of version {data.get('version')}; this app reads version {VERSION}")
    if not isinstance(data.get("ratings"), list) or not isinstance(data.get("lines", []), list):
        raise NotAScoreFile("a score file with a broken list of ratings")
    for r in data["ratings"]:
        ok = (
            isinstance(r, dict)
            and isinstance(r.get("field_key"), str)
            and r.get("stars") in (1, 2, 3, 4, 5)
            and r.get("source") in ("imported", "first_form", "form")
            and isinstance(r.get("job_key"), str)
            and isinstance(r.get("rated_at"), str)
            and (r.get("features") is None or isinstance(r["features"], dict))
        )
        if not ok:
            raise NotAScoreFile("a score file with a broken rating")
    for x in data.get("lines", []):
        if not isinstance(x, dict) or not isinstance(x.get("field_key"), str) or not isinstance(x.get("manual"), bool):
            raise NotAScoreFile("a score file with broken star lines")
        if x["manual"] and not (isinstance(x.get("lines"), list) and len(x["lines"]) == 4):
            raise NotAScoreFile("a score file with broken star lines")


def load(conn, data: Any) -> dict[str, int]:
    """Add the file's ratings and hand lines, then learn the numbers again for each set of fields it has. One
    transaction: a file that fails anywhere changes nothing. Returns how many ratings were added, were here already,
    and could not come in (a job that is not here and has no copy in the file)."""
    _check(data)
    g = load_graph_config()
    base = load_weights(g)
    added = same = without = 0
    with conn.transaction():
        for r in data["ratings"]:
            job = conn.execute("SELECT id FROM jobs WHERE job_key = %s", (r["job_key"],)).fetchone()
            job_id = job["id"] if job else None
            if job_id is None and r.get("features") is None:
                without += 1
                continue
            here = conn.execute(
                "SELECT 1 FROM ratings r LEFT JOIN jobs j ON j.id = r.job_id WHERE r.field_key = %s AND r.stars = %s "
                "AND r.rated_at = %s AND coalesce(j.job_key, r.job_key) = %s",
                (r["field_key"], r["stars"], r["rated_at"], r["job_key"]),
            ).fetchone()
            if here:
                same += 1
                continue
            conn.execute(
                "INSERT INTO ratings (job_id, stars, source, field_key, rated_at, job_key, title, company, features) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (job_id, r["stars"], r["source"], r["field_key"], r["rated_at"], r["job_key"], r.get("title"),
                 r.get("company"), None if r.get("features") is None else Jsonb(r["features"])),
            )  # fmt: skip
            added += 1
        for x in data.get("lines", []):
            lines = tuple(x["lines"]) if x["manual"] else None
            if lines != learn.hand_lines(conn, x["field_key"]):
                try:
                    learn.set_lines(conn, x["field_key"], lines)  # type: ignore[arg-type]
                except ValueError as exc:
                    raise NotAScoreFile("a score file with star lines that go down") from exc
        for key in sorted({r["field_key"] for r in data["ratings"]}):
            learn.learn_now(conn, key, base, g)
    return {"added": added, "here": same, "without_job": without}
