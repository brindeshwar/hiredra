"""The Score numbers page (#94, pictures 44 and 45): what the ratings set, the star lines in Auto or Manual, and the
star levels whose jobs get a résumé by themselves.

- ``GET /settings/score``: the ratings learned from and how many more until the next learning; Auto or Manual; each
  star level with the score it starts at, its jobs today, whether it has ratings yet, and whether its jobs get a
  résumé; the four weights, read-only (no weight is set by hand). The first time, the old rating sheet comes in
  (Apply 5, Maybe 3, Pass 1) and the numbers are learned from it.
- ``POST /settings/score``: Auto, or Manual with the lines the user set (the score 2, 3, 4 and 5 stars start at); and
  the lowest star level that gets a résumé (2 to 5: a 1-star job is not offered for applying).
"""

from __future__ import annotations

from typing import Literal

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel

from hiredra import settings
from hiredra.graph.config import load_graph_config
from hiredra.scoring import learn
from hiredra.scoring.score import load_weights


class ScoreBody(BaseModel):
    mode: Literal["auto", "manual"]
    lines: list[float] | None = None  # Manual: where 2, 3, 4 and 5 stars start
    resume_from: int


def _finite(x: float) -> float | None:
    return x if abs(x) != float("inf") else None


def score_view(conn) -> dict:
    g = load_graph_config()
    base = load_weights(g)
    key = learn.field_key()
    learn.bring_in(conn, key, base, g)
    learned = learn.learned_numbers(conn, base, g, key)
    hand = learn.hand_lines(conn, key)
    lines = hand or learned.star_lines
    jobs, _ = learn.load(conn, key)
    rated = {int(j.rating) for j in jobs}
    scores = [
        r["score"]
        for r in conn.execute("SELECT score FROM jobs WHERE status = 'scored' AND review_reason IS NULL").fetchall()
    ]
    per = learn.per_star(scores, lines)
    resume_from = settings.load_resume_from()
    return {
        "fields": [settings.FIELD_NAMES[f] for f in key.split("+")],
        "ratings": len(jobs),
        "next_in": max(learn.next_in(conn, key), 1),
        "mode": "manual" if hand else "auto",
        "levels": [
            {
                "stars": n,
                "from": None if n == 1 else _finite(lines[n - 2]),
                "below": _finite(lines[0]) if n == 1 else None,
                "jobs": per[n - 1],
                "rated": n in rated,
                "resume": n >= resume_from,
            }
            for n in (5, 4, 3, 2, 1)
        ],
        "learned_lines": [_finite(x) for x in learned.star_lines],
        "hand_lines": [_finite(x) for x in (learn.last_hand_lines(conn, key) or ())],
        "resume_from": resume_from,
        "weights": {
            "field": learned.w_domain,
            "missing_skill": learned.w_gap,
            "covered_from": learned.cover_bar,
            "nice_to_have": learned.good_to_have_factor,
        },
    }


def add_score_page(app: FastAPI, *, auth, db) -> None:
    @app.get("/settings/score", dependencies=[Depends(auth)])
    def get_score(conn=Depends(db)):
        try:
            return score_view(conn)
        except settings.SettingsError as exc:
            raise HTTPException(status_code=409, detail=f"The settings file has a mistake: {exc}") from exc

    @app.post("/settings/score", dependencies=[Depends(auth)])
    def save_score(body: ScoreBody, conn=Depends(db)):
        if body.resume_from not in settings.RESUME_FROM:
            raise HTTPException(status_code=422, detail="Résumés can start at 2, 3, 4 or 5 stars.")
        key = learn.field_key()
        if body.mode == "manual":
            if body.lines is None or len(body.lines) != 4:
                raise HTTPException(status_code=422, detail="Give the score each of 2, 3, 4 and 5 stars starts at.")
            try:
                learn.set_lines(conn, key, (body.lines[0], body.lines[1], body.lines[2], body.lines[3]))
            except ValueError as exc:
                raise HTTPException(
                    status_code=422, detail="Each star level must start at or above the one under it."
                ) from exc
        elif learn.hand_lines(conn, key) is not None:
            learn.set_lines(conn, key, None)
        if body.resume_from != settings.load_resume_from():
            settings.write_resume_from(body.resume_from)
        return score_view(conn)
