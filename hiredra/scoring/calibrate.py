"""Step 7 weight calibration (plan unit S7.3): fit the weights to the owner's 30 job ratings.

    python -m hiredra.scoring calibrate                       # dry run: report only, nothing written
    python -m hiredra.scoring calibrate --have 1.0 --adj 0.615  # the same, under other match thresholds
    python -m hiredra.scoring calibrate --start design        # the choice rule starts from the owner's design
    python -m hiredra.scoring calibrate --write               # freeze config/weights.yml and write the reports

* Metric (D3): pairwise rank agreement ``A = (concordant + 0.5 * tied) / pairs with different ratings``, rating
  order apply > maybe > skip. A tie is a pair the score cannot tell apart.
* Grid (D15): w_domain x w_gap x cover_bar x good-to-have factor x the backend, data/ml and generic_swe steps
  (6,300), times the formula options gap_scope x gap_per_skill x level_factor (12): 75,600 combinations with
  ``w_skills`` fixed at 1.0. ``agent_llm`` = 1 and ``other`` = 0 stay fixed.
* Choice rule: among the combinations within 0.01 of the best TUNE agreement, the one that changes the fewest
  knobs from the start. Twenty jobs cannot tell near-equal combinations apart, so the smallest move wins. The
  start is the current config (``--start current``) or the owner's 2026-09-07 design (``--start design``: the
  gap over every skill short of a full match, switched on at the smallest grid weight), because a rule that
  starts from w_gap 0 keeps choosing w_gap 0 whenever the ratings cannot tell the two apart.
* Ties: for the current and the chosen combination, how many clean scored jobs share a score (at the top,
  above the apply line, the largest group). The ratings cannot see ties among unrated jobs; this can.
* Apply line (D13): the score that best separates tune ``apply`` from tune ``skip`` (balanced accuracy; ``maybe``
  left out); ties go to the higher line. A quality floor, never a cap on count.
* Holdout: agreement on the held-back jobs, computed once for the chosen combination, with a bootstrap 90%
  interval over jobs.

Every score is computed by ``hiredra.scoring.score.score_job`` itself, from the per-skill similarities stored in
each job's ``score_features``: no embedding, no model call. Rated jobs the filters have since dropped are left
out: they never reach the scorer.
"""

from __future__ import annotations

import csv
import itertools
import json
import random
import re
from collections import Counter
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path

from hiredra.scoring.rate import CALIBRATION_DIR, RATINGS_PATH
from hiredra.scoring.score import DEFAULT_WEIGHTS_PATH, LEVELS, Weights, score_job, skill_fit

RANK = {"skip": 0, "maybe": 1, "apply": 2}
NEAR_BEST = 0.01
BOOTSTRAP_DRAWS = 2000
BOOTSTRAP_SEED = 20261126
_EPS = 1e-6

GRID_W_DOMAIN = (0.0, 0.25, 0.5, 0.75, 1.0, 1.5, 2.0)
GRID_W_GAP = (0.0, 0.25, 0.5, 0.75, 1.0)
GRID_X = (0.2, 0.4, 0.6)
GRID_BACKEND = (0.5, 0.75, 1.0)
GRID_DATA_ML = (0.25, 0.5)
GRID_GENERIC = (0.0, 0.25)
GRID_GAP_SCOPE = ("below_bar", "short_of_full")
GRID_GAP_PER_SKILL = (False, True)
#: (production, built-with, learned) = Strong / Working / Familiar: off, mild, strong.
GRID_LEVELS = ((1.0, 1.0, 1.0), (1.0, 0.9, 0.75), (1.0, 0.8, 0.6))
STARTS = ("current", "design")

REPORT_PATH = CALIBRATION_DIR / "step7-report.md"
SNAPSHOT_PATH = CALIBRATION_DIR / "step7-snapshot.json"
SUMMARY_PATH = Path(__file__).resolve().parents[2] / "calibration" / "reports" / "step7-summary.md"


class CalibrationError(ValueError):
    """The ratings cannot support a calibration as they stand."""


@dataclass(frozen=True)
class RatedJob:
    job_id: str
    split: str
    rating: str
    reason: str
    bucket: str | None
    skills: tuple[tuple[float, str], ...]  # (similarity, requirement) per extracted skill
    levels: tuple[str | None, ...] = ()  # per skill, the profile level of the owner skill it matched


@dataclass(frozen=True)
class Combo:
    w_domain: float
    w_gap: float
    cover_bar: float
    x: float
    backend: float
    data_ml: float
    generic: float
    gap_scope: str = "below_bar"
    gap_per_skill: bool = False
    levels: tuple[float, float, float] = (1.0, 1.0, 1.0)

    def weights(self, base: Weights) -> Weights:
        domain = {**base.domain_fit, "backend": self.backend, "data": self.data_ml, "ml": self.data_ml,
                  "generic_swe": self.generic}  # fmt: skip
        return replace(base, w_domain=self.w_domain, w_gap=self.w_gap, cover_bar=self.cover_bar,
                       good_to_have_factor=self.x, domain_fit=domain, gap_scope=self.gap_scope,
                       gap_per_skill=self.gap_per_skill, level_factor=dict(zip(LEVELS, self.levels, strict=True)))  # fmt: skip


# ─────────────────────────────────────────────────────────────────────────────
# the metric, the fit, the grid, the choice
# ─────────────────────────────────────────────────────────────────────────────
def agreement(scores: list[float], ratings: list[str], rank: dict[str, int] = RANK) -> tuple[float | None, int]:
    """(A, number of pairs with different ratings). A is None when no pair differs. ``rank`` orders the ratings
    (Apply, Maybe, Pass here; stars in ``hiredra.scoring.learn``)."""
    good = pairs = 0.0
    for i, j in itertools.combinations(range(len(scores)), 2):
        dr = rank[ratings[i]] - rank[ratings[j]]
        if dr == 0:
            continue
        pairs += 1
        ds = scores[i] - scores[j]
        if abs(ds) <= _EPS:
            good += 0.5
        elif (ds > 0) == (dr > 0):
            good += 1
    return (good / pairs if pairs else None), int(pairs)


def fit(similarity: float, have: float, adj: float) -> float:
    """The per-skill fit (hiredra.graph.fit): 1 from ``have``, the similarity itself from ``adj``, else 0."""
    if similarity >= have - _EPS:
        return 1.0
    if similarity >= adj - _EPS:
        return similarity
    return 0.0


def cover_bars(adj: float, have: float) -> tuple[float, ...]:
    """Five evenly spaced values strictly inside (adj, have); the middle one is the default midpoint."""
    return tuple(round(adj + (have - adj) * k / 6, 6) for k in range(1, 6))


def grid(adj: float, have: float) -> list[Combo]:
    return [Combo(*c) for c in itertools.product(GRID_W_DOMAIN, GRID_W_GAP, cover_bars(adj, have), GRID_X,
                                                  GRID_BACKEND, GRID_DATA_ML, GRID_GENERIC, GRID_GAP_SCOPE,
                                                  GRID_GAP_PER_SKILL, GRID_LEVELS)]  # fmt: skip


def default_combo(base: Weights) -> Combo:
    d = base.domain_fit
    return Combo(base.w_domain, base.w_gap, base.cover_bar, base.good_to_have_factor, d["backend"], d["data"],
                 d["generic_swe"], base.gap_scope, base.gap_per_skill,
                 tuple(base.level_factor[lvl] for lvl in LEVELS))  # fmt: skip


def design_combo(start: Combo) -> Combo:
    """The owner's 2026-09-07 structure on top of ``start``: the gap counts every skill short of a full match,
    as a plain Euclidean sum, and is switched on (the smallest non-zero grid weight if it was off)."""
    w_gap = start.w_gap if start.w_gap > _EPS else min(g for g in GRID_W_GAP if g > 0)
    return replace(start, gap_scope="short_of_full", gap_per_skill=False, w_gap=w_gap)


def _differs(a, b) -> bool:
    if isinstance(a, tuple):
        return any(_differs(x, y) for x, y in zip(a, b, strict=True))
    if isinstance(a, (str, bool)):
        return a != b
    return abs(a - b) > _EPS


def changed_knobs(combo: Combo, default: Combo) -> int:
    return sum(_differs(a, b) for a, b in zip(vars(combo).values(), vars(default).values(), strict=True))


def score_all(jobs: list[RatedJob], combo: Combo, base: Weights, have: float, adj: float) -> list[float]:
    w = combo.weights(base)
    out = []
    for j in jobs:
        levels = j.levels or (None,) * len(j.skills)
        pairs = [(skill_fit(fit(s, have, adj), lvl, w), req) for (s, req), lvl in zip(j.skills, levels, strict=True)]
        out.append(score_job(pairs, j.bucket, w).score)
    return out


@dataclass(frozen=True)
class Ties:
    jobs: int
    at_top: int  # jobs sharing the highest score
    promoted: int  # at or above the apply line
    promoted_sharing: int  # promoted jobs whose score another promoted job also has
    largest: int  # the biggest group of promoted jobs with one score
    distinct_top500: int  # different scores among the 500 best


def ties(scores: list[float], line: float | None) -> Ties:
    rounded = [round(s, 6) for s in scores]
    top = max(rounded, default=0.0)
    promoted = [s for s in rounded if line is not None and s >= line - _EPS]
    groups = Counter(promoted)
    return Ties(len(rounded), rounded.count(top), len(promoted), sum(n for n in groups.values() if n > 1),
                max(groups.values(), default=0), len(set(sorted(rounded, reverse=True)[:500])))  # fmt: skip


def choose(results: list[tuple[Combo, float]], default: Combo) -> tuple[Combo, float]:
    """Within NEAR_BEST of the best agreement: fewest changed knobs, then higher agreement, then grid order."""
    best = max(a for _, a in results)
    near = [(i, c, a) for i, (c, a) in enumerate(results) if a >= best - NEAR_BEST - _EPS]
    _, combo, a = min(near, key=lambda t: (changed_knobs(t[1], default), -t[2], t[0]))
    return combo, a


def apply_line(scores: list[float], ratings: list[str]) -> tuple[float | None, float | None]:
    """(line, balanced accuracy): the apply-job score that best splits apply from skip. None without both."""
    applies = [s for s, r in zip(scores, ratings, strict=True) if r == "apply"]
    skips = [s for s, r in zip(scores, ratings, strict=True) if r == "skip"]
    if not applies or not skips:
        return None, None
    best: tuple[float, float] | None = None
    for line in sorted(set(applies)):
        tpr = sum(s >= line - _EPS for s in applies) / len(applies)
        tnr = sum(s < line - _EPS for s in skips) / len(skips)
        bacc = (tpr + tnr) / 2
        if best is None or bacc >= best[1] - _EPS:  # ascending lines: a tie goes to the higher one
            best = (line, bacc)
    return best


def bootstrap(scores: list[float], ratings: list[str], *, draws: int = BOOTSTRAP_DRAWS,
              seed: int = BOOTSTRAP_SEED) -> tuple[float, float] | None:  # fmt: skip
    """5th and 95th percentile of A over job resamples (resamples with no differing pair are skipped)."""
    rng = random.Random(seed)
    n, values = len(scores), []
    for _ in range(draws):
        idx = [rng.randrange(n) for _ in range(n)]
        a, _ = agreement([scores[i] for i in idx], [ratings[i] for i in idx])
        if a is not None:
            values.append(a)
    if not values:
        return None
    values.sort()
    return values[int(0.05 * (len(values) - 1))], values[int(0.95 * (len(values) - 1))]


# ─────────────────────────────────────────────────────────────────────────────
# data
# ─────────────────────────────────────────────────────────────────────────────
def mine_levels(conn) -> dict[str, str]:
    """The owner skills' profile levels, by graph name (the ``nearest`` stored per skill)."""
    return {r["name"]: r["level"] for r in conn.execute("SELECT name, level FROM skill_vocab WHERE mine")}


def _rated_job(jid: str, split: str, rating: str, reason: str, features: dict, levels: dict[str, str]) -> RatedJob:
    rows = features["skills"]
    return RatedJob(jid, split, rating, reason, features["domain_bucket"],
                    tuple((float(s["s"]), s["req"]) for s in rows),
                    tuple(levels.get(s.get("nearest")) for s in rows))  # fmt: skip


def load_pool(conn) -> list[RatedJob]:
    """Every clean scored job (not on the review list), unrated, for the tie counts."""
    levels = mine_levels(conn)
    rows = conn.execute(
        "SELECT job_key, score_features FROM jobs WHERE status = 'scored' AND review_reason IS NULL "
        "AND score_features IS NOT NULL ORDER BY job_key"
    ).fetchall()
    return [_rated_job(r["job_key"], "pool", "", "", r["score_features"], levels) for r in rows]


def load_rated(conn, ratings_path: Path = RATINGS_PATH) -> tuple[list[RatedJob], list[str]]:
    """The latest rating per job, joined to its stored features. Returns (usable jobs, left-out notes)."""
    latest: dict[str, dict] = {}
    with ratings_path.open(encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            latest[row["job_id"]] = row  # later rows win
    jobs, left_out = [], []
    levels = mine_levels(conn)
    for jid, row in latest.items():
        rec = conn.execute(
            "SELECT status, status_detail, score_features FROM jobs WHERE job_key = %s", (jid,)
        ).fetchone()
        if rec is None or rec["score_features"] is None:
            left_out.append(f"{jid}: no stored score")
            continue
        if rec["status"] == "dropped":
            left_out.append(f"{jid} ({row['split']}, {row['rating']}): dropped, {rec['status_detail']}")
            continue
        jobs.append(_rated_job(jid, row["split"], row["rating"], row["reason"], rec["score_features"], levels))
    return jobs, left_out


# ─────────────────────────────────────────────────────────────────────────────
# the run
# ─────────────────────────────────────────────────────────────────────────────
@dataclass
class Calibration:
    have: float
    adj: float
    tune: list[RatedJob]
    holdout: list[RatedJob]
    left_out: list[str]
    default: Combo
    default_tune_a: float
    default_holdout_a: float | None
    chosen: Combo
    tune_a: float
    best_tune_a: float
    near_best: int
    tune_pairs: int
    holdout_a: float | None
    holdout_pairs: int
    holdout_interval: tuple[float, float] | None
    apply_line: float | None
    apply_bacc: float | None
    tune_scores: list[float]
    holdout_scores: list[float]
    start: str = "current"
    default_ties: Ties | None = None
    chosen_ties: Ties | None = None


def calibrate(jobs: list[RatedJob], base: Weights, have: float, adj: float, left_out: list[str] | None = None,
              *, start: str = "current", pool: list[RatedJob] | None = None) -> Calibration:  # fmt: skip
    tune = [j for j in jobs if j.split == "tune"]
    holdout = [j for j in jobs if j.split == "holdout"]
    t_ratings, h_ratings = [j.rating for j in tune], [j.rating for j in holdout]
    if agreement([0.0] * len(holdout), h_ratings)[1] == 0 or agreement([0.0] * len(tune), t_ratings)[1] == 0:
        raise CalibrationError("tune or holdout has no pair of jobs with different ratings; add ratings first")

    if start not in STARTS:
        raise CalibrationError(f"start must be one of {list(STARTS)}, got {start!r}")
    default = default_combo(base)
    if all(abs(default.cover_bar - b) > _EPS for b in cover_bars(adj, have)):  # off this grid: use the midpoint
        default = replace(default, cover_bar=cover_bars(adj, have)[2])
    if start == "design":
        default = design_combo(default)
    results = [(c, agreement(score_all(tune, c, base, have, adj), t_ratings)[0]) for c in grid(adj, have)]
    chosen, tune_a = choose(results, default)
    best = max(a for _, a in results)

    t_scores = score_all(tune, chosen, base, have, adj)
    h_scores = score_all(holdout, chosen, base, have, adj)
    line, bacc = apply_line(t_scores, t_ratings)
    h_a, h_pairs = agreement(h_scores, h_ratings)
    current = default_combo(base)
    current_line = base.apply_line if base.apply_line is not None else apply_line(
        score_all(tune, current, base, have, adj), t_ratings)[0]  # fmt: skip
    default_ties = ties(score_all(pool, current, base, have, adj), current_line) if pool else None
    chosen_ties = ties(score_all(pool, chosen, base, have, adj), line) if pool else None
    return Calibration(
        have=have, adj=adj, tune=tune, holdout=holdout, left_out=left_out or [], default=default,
        default_tune_a=agreement(score_all(tune, default, base, have, adj), t_ratings)[0],
        default_holdout_a=agreement(score_all(holdout, default, base, have, adj), h_ratings)[0],
        chosen=chosen, tune_a=tune_a, best_tune_a=best,
        near_best=sum(a >= best - NEAR_BEST - _EPS for _, a in results),
        tune_pairs=agreement(t_scores, t_ratings)[1], holdout_a=h_a, holdout_pairs=h_pairs,
        holdout_interval=bootstrap(h_scores, h_ratings), apply_line=line, apply_bacc=bacc,
        tune_scores=t_scores, holdout_scores=h_scores, start=start, default_ties=default_ties,
        chosen_ties=chosen_ties,
    )  # fmt: skip


def _combo_text(c: Combo) -> str:
    return (f"w_domain {c.w_domain}, w_gap {c.w_gap}, cover_bar {c.cover_bar:.3f}, good-to-have {c.x}, "
            f"backend {c.backend}, data/ml {c.data_ml}, generic_swe {c.generic}, gap_scope {c.gap_scope}, "
            f"gap_per_skill {str(c.gap_per_skill).lower()}, levels {'/'.join(map(str, c.levels))}")  # fmt: skip


def _ties_text(t: Ties) -> str:
    return (
        f"{t.at_top} at the top score; {t.promoted_sharing} of {t.promoted} promoted share a score "
        f"(largest group {t.largest}); {t.distinct_top500} different scores in the top 500"
    )


def summary(cal: Calibration) -> str:
    """Counts and numbers only: safe to print, and the body of the public summary."""
    iv = cal.holdout_interval
    lines = [
        f"match thresholds: full credit from {cal.have}, partial from {cal.adj}",
        f"rated jobs used: {len(cal.tune)} tune + {len(cal.holdout)} holdout ({len(cal.left_out)} left out: dropped by the filters since)",
        f"grid: {len(grid(cal.adj, cal.have))} combinations",
        f"start ({cal.start}): {_combo_text(cal.default)}",
        f"start:            tune A {cal.default_tune_a:.3f}, holdout A {cal.default_holdout_a:.3f}",
        f"best tune A {cal.best_tune_a:.3f}; {cal.near_best} combinations within {NEAR_BEST}",
        f"chosen ({changed_knobs(cal.chosen, cal.default)} knobs changed): {_combo_text(cal.chosen)}",
        f"chosen:           tune A {cal.tune_a:.3f} ({cal.tune_pairs} pairs), "
        f"holdout A {cal.holdout_a:.3f} ({cal.holdout_pairs} pairs), 90% interval "
        + (f"{iv[0]:.2f}-{iv[1]:.2f}" if iv else "n/a"),
        f"apply line: {cal.apply_line:.3f} (balanced accuracy on tune apply vs skip {cal.apply_bacc:.2f})"
        if cal.apply_line is not None else "apply line: none (tune needs both apply and skip ratings)",
    ]  # fmt: skip
    if cal.default_ties and cal.chosen_ties:
        lines += [f"ties over {cal.chosen_ties.jobs} clean scored jobs, current weights: {_ties_text(cal.default_ties)}",
                  f"ties over {cal.chosen_ties.jobs} clean scored jobs, chosen:          {_ties_text(cal.chosen_ties)}"]  # fmt: skip
    return "\n".join(lines)


def private_report(cal: Calibration) -> str:
    """Per-job detail for the owner: ratings, reasons, scores and where the score disagrees. Never committed."""
    out = ["# Step 7 calibration report (private)", "", "```", summary(cal), "```", ""]
    for name, jobs, scores in (("Tune", cal.tune, cal.tune_scores), ("Holdout", cal.holdout, cal.holdout_scores)):
        out += [f"## {name}", "", "| score | rating | above line | job | your reason |", "|---|---|---|---|---|"]
        for j, s in sorted(zip(jobs, scores, strict=True), key=lambda t: -t[1]):
            above = "" if cal.apply_line is None else ("yes" if s >= cal.apply_line - _EPS else "no")
            out.append(f"| {s:.3f} | {j.rating} | {above} | `{j.job_id}` | {j.reason.replace('|', '/')} |")
        out.append("")
    if cal.left_out:
        out += ["## Left out", "", *[f"- {x}" for x in cal.left_out], ""]
    return "\n".join(out)


def write_weights(cal: Calibration, path: Path = DEFAULT_WEIGHTS_PATH, *, today: date | None = None) -> str:
    """Freeze the chosen values into ``config/weights.yml``, keeping its comments. Returns the calibration id. The
    star lines become null (the apply line alone): this older rule knows Apply, Maybe and Pass, not stars (#94)."""
    cid = f"step7-{(today or date.today()).isoformat()}"
    c = cal.chosen
    text = path.read_text(encoding="utf-8")
    subs = {
        "calibration_id": cid,
        "domain_fit": (f"{{agent_llm: 1.0, backend: {c.backend}, data: {c.data_ml}, ml: {c.data_ml}, "
                       f"generic_swe: {c.generic}, other: 0.0}}"),
        "w_domain": c.w_domain,
        "w_gap": c.w_gap,
        "cover_bar": round(c.cover_bar, 6),
        "good_to_have_factor": c.x,
        "gap_scope": c.gap_scope,
        "gap_per_skill": str(c.gap_per_skill).lower(),
        "level_factor": "{" + ", ".join(f"{lvl}: {v}" for lvl, v in zip(LEVELS, c.levels, strict=True)) + "}",
        "apply_line": round(cal.apply_line, 6) if cal.apply_line is not None else "null",
        "star_lines": "null",
    }  # fmt: skip
    for key, value in subs.items():
        text, n = re.subn(rf"^{key}:[^\n#]*?(\s*#.*)?$", lambda m, k=key, v=value: f"{k}: {v}{m.group(1) or ''}",
                          text, count=1, flags=re.M)  # fmt: skip
        if n != 1:
            raise CalibrationError(f"{path}: no '{key}:' line to update")
    path.write_text(text, encoding="utf-8")
    return cid


def write_reports(cal: Calibration, cid: str) -> None:
    REPORT_PATH.write_text(private_report(cal), encoding="utf-8")
    SUMMARY_PATH.parent.mkdir(parents=True, exist_ok=True)
    SUMMARY_PATH.write_text(
        f"# Step 7 weight calibration: {cid}\n\nOwner-rated jobs only; no job text or employer names.\n\n```\n"
        f"{summary(cal)}\n```\n",
        encoding="utf-8",
    )
    SNAPSHOT_PATH.write_text(
        json.dumps(
            {"calibration_id": cid, "have": cal.have, "adj": cal.adj, "chosen": vars(cal.chosen),
             "holdout_a": cal.holdout_a, "apply_line": cal.apply_line,
             "holdout": [{"rating": j.rating, "bucket": j.bucket, "skills": j.skills} for j in cal.holdout]},
            indent=1,
        ),
        encoding="utf-8",
    )  # fmt: skip
