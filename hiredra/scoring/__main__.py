"""CLI for the scoring run and its views (plan unit S6.2).

    python -m hiredra.scoring run                  # score extracted jobs + re-score stale ones (holds the graph lock)
    python -m hiredra.scoring list [--top N]       # the promoted jobs (above the apply line, or released)
    python -m hiredra.scoring list --all           # every scored job, below the line too (D13)
    python -m hiredra.scoring review               # the review list (suspect / likely_ghost / low_confidence / few_skills)
    python -m hiredra.scoring show <job_id>        # the full feature breakdown
    python -m hiredra.scoring release <job_id>     # the owner's override: promote it (review list or below the line)
    python -m hiredra.scoring reject <job_id>      # drop it with detail "review: rejected"
    python -m hiredra.scoring status               # stamps in use, stale counts, the profile export
    python -m hiredra.scoring rate --sample        # Step 7: write the blind rating sheet (30 jobs)
    python -m hiredra.scoring rate --ingest        # Step 7: read the ticked sheet into job_ratings.csv
    python -m hiredra.scoring rate --add           # Step 7: append a further sitting of 15 unrated jobs
    python -m hiredra.scoring rate --add --tied    # the same, from the jobs tied at the top score
    python -m hiredra.scoring calibrate [--write]  # Step 7: fit the weights to the ratings (dry run unless --write)
    python -m hiredra.scoring calibrate --start design  # the same, the choice rule starting from the owner's design
    python -m hiredra.scoring learn [--write]      # the numbers the star ratings set (#94; dry run unless --write)

Exit codes: 0 ok, 1 config or input error, 2 stopped (a precondition, or the model failed), 4 lock held.
"""

from __future__ import annotations

import argparse
import sys

from hiredra.graph.config import DEFAULT_CONFIG_PATH, load_graph_config
from hiredra.graph.lock import RunLock
from hiredra.graph.overlay import DEFAULT_OVERLAY_PATH
from hiredra.lock import LockHeld
from hiredra.profile import DEFAULT_PROFILE_PATH, ProfileError, parse_skills
from hiredra.scoring import calibrate as scal
from hiredra.scoring import learn as slearn
from hiredra.scoring import rate as srate
from hiredra.scoring import run as sr
from hiredra.scoring.score import DEFAULT_WEIGHTS_PATH, load_weights
from hiredra.storage import connect, get_job, init_db, release_job, set_status

for _stream in (sys.stdout, sys.stderr):  # titles carry any Unicode; a cp1252 console must not crash
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(errors="replace")


def _log(msg: str) -> None:
    print(msg, flush=True)


def _row(r: dict) -> str:
    f = r["score_features"] or {}
    flags = " ".join(r["review_reason"] or ())
    released = " RELEASED" if r["released_at"] else ""
    return (
        f"{r['score']:7.3f}  cov {f.get('coverage', 0):.2f}  gap {f.get('gap_distance', 0):.2f}  "
        f"{r['job_id']:<28} {r['company'][:20]:<20} {r['title'][:52]}{released}{'  [' + flags + ']' if flags else ''}"
    )


def _cmd_run(conn, args, graph_cfg, weights) -> int:
    try:
        profile = parse_skills(args.profile)
    except (OSError, ProfileError) as exc:
        _log(f"NOT RUN: {exc}")
        return 1
    try:
        with RunLock(what="scoring run", url=args.db):
            sr.check_preconditions(conn, graph_cfg, profile, args.overlay_path)

            def embedder():
                from hiredra.graph.descriptions import embedding_descriptions
                from hiredra.graph.embedder import build_embedder

                return build_embedder(graph_cfg, descriptions=embedding_descriptions(conn, graph_cfg))

            stats = sr.run_scoring(conn, graph_cfg, weights, profile, embedder, force=args.force)
    except LockHeld as exc:
        _log(f"NOT RUN: {exc}")
        return 4
    except sr.PreconditionError as exc:
        _log(f"NOT RUN: {exc}")
        return 2
    _log(
        f"scoring {weights.score_version}: selected={stats.selected} scored={stats.scored} rescored={stats.rescored} "
        f"embedded_misses={stats.embedded}"
    )
    waiting = sr.waiting_for_descriptions(conn)
    if waiting:
        _log(
            f"  {waiting} extracted job(s) wait for their skills to be described: run `python -m hiredra.graph.describe`"
        )
    if stats.embedded:
        _log("  hint: run `python -m hiredra.graph sync` after each extraction day, so scoring needs no embeddings")
    if stats.stopped:
        _log(f"STOPPED ({stats.stopped}): {stats.stop_detail} -- finished rows are kept")
        return 2
    if weights.apply_line is None:
        _log("  note: apply_line is not set yet (Step 7) -- nothing is promoted until it is, except released jobs")
    return 0


def _cmd_list(conn, args, graph_cfg, weights) -> int:
    rows = sr.all_scored(conn) if args.all else sr.promoted(conn, weights)
    if args.top:
        rows = rows[: args.top]
    title = "every scored job (D13: below the line too)" if args.all else "promoted jobs"
    _log(f"{title}: {len(rows)}")
    for r in rows:
        _log("  " + _row(r))
    return 0


def _cmd_review(conn, args, graph_cfg, weights) -> int:
    rows = sr.review_list(conn)
    _log(f"review list: {len(rows)} (release or reject each one)")
    for r in rows:
        _log("  " + _row(r))
    return 0


def _cmd_show(conn, args, graph_cfg, weights) -> int:
    job = get_job(conn, args.job_id)
    if job is None or not job["score_features"]:
        _log(f"no scored job {args.job_id!r}")
        return 1
    f = job["score_features"]
    _log(f"{job['title']} -- {job['company']}  [{job['status']}]")
    _log(f"  {job['url']}")
    _log(
        f"  score {job['score']:.3f} = domain {f['score_terms']['domain']:.3f} + skills {f['score_terms']['skills']:.3f}"
        f" + gap {f['score_terms']['gap']:.3f}   (bucket {f['domain_bucket']}, coverage {f['coverage']:.2f},"
        f" gap {f['gap_distance']:.3f})"
    )
    if f["review_reason"]:
        _log(f"  review: {', '.join(f['review_reason'])}")
    for band in ("have", "adjacent", "missing"):
        rows = [s for s in f["skills"] if s["band"] == band]
        _log(f"  {band} ({len(rows)}):")
        for s in rows:
            _log(
                f"    {s['skill']:<32} {s['req']:<13} nearest {s['nearest'] or '-':<28} s {s['s']:.3f}  fit {s['fit']:.3f}"
            )
    _log(f"  stamps: {job['score_version']} | {job['score_embed_tag']} | skills {job['score_skills_hash'][:12]}")
    return 0


def _cmd_release(conn, args, graph_cfg, weights) -> int:
    try:
        release_job(conn, args.job_id)
    except (KeyError, ValueError) as exc:
        _log(f"NOT RELEASED: {exc}")
        return 1
    _log(f"released {args.job_id}: it is promoted now, whatever its score or review reason")
    return 0


def _cmd_reject(conn, args, graph_cfg, weights) -> int:
    job = get_job(conn, args.job_id)
    if job is None or job["status"] != "scored":
        _log(f"NOT REJECTED: {args.job_id!r} is not a scored job")
        return 1
    set_status(conn, args.job_id, "dropped", detail="review: rejected")
    _log(f"rejected {args.job_id} (dropped, detail 'review: rejected')")
    return 0


def _cmd_status(conn, args, graph_cfg, weights) -> int:
    _log(f"current: score_version {weights.score_version} | embed_tag {graph_cfg.embed_tag}")
    try:
        profile = parse_skills(args.profile)
        _log(f"profile: updated {profile.last_updated or '(missing!)'} | file sha256 {profile.file_hash[:16]}")
        for w in profile.warnings:
            _log(f"  warning: {w}")
        skills_hash = profile.skills_hash
    except (OSError, ProfileError) as exc:
        _log(f"profile: cannot read it ({str(exc).splitlines()[0]})")
        skills_hash = None
    rows = conn.execute(
        "SELECT score_version, score_embed_tag, score_skills_hash, COUNT(*) AS n FROM jobs WHERE status = 'scored' "
        "GROUP BY 1, 2, 3 ORDER BY n DESC"
    ).fetchall()
    _log("scored rows by stamp:")
    if not rows:
        _log("  (none yet)")
    for r in rows:
        stale = (
            r["score_version"] != weights.score_version
            or r["score_embed_tag"] != graph_cfg.embed_tag
            or r["score_skills_hash"] != skills_hash
        )
        _log(
            f"  {r['n']:>6}  {r['score_version']} | {r['score_embed_tag']} | {str(r['score_skills_hash'])[:12]}{'  STALE' if stale else ''}"
        )
    _log("extraction stamps in use:")
    for r in conn.execute(
        "SELECT extraction_version, COUNT(*) AS n FROM jobs WHERE status IN ('extracted', 'scored') GROUP BY 1 ORDER BY n DESC"
    ):
        _log(f"  {r['n']:>6}  {r['extraction_version'] or '(no stamp)'}")
    return 0


def _cmd_rate(conn, args, graph_cfg, weights) -> int:
    try:
        if args.sample:
            n = srate.write_sample(conn, force=args.force)
            _log(f"wrote {srate.SHEET_PATH} ({n} jobs, two sittings); tick one box and write a reason per job")
        elif args.add:
            sitting = srate.write_addition(conn, tied=args.tied)
            what = "jobs tied at the top score" if args.tied else "jobs across the score range"
            _log(f"appended sitting {sitting} ({srate.SITTING_SIZE} {what}) to {srate.SHEET_PATH}")
        else:
            new, same = srate.ingest()
            _log(f"saved {new} rating(s) to {srate.RATINGS_PATH} ({same} unchanged)")
    except (srate.SheetError, OSError) as exc:
        _log(f"rate: {exc}")
        return 1
    return 0


def _cmd_calibrate(conn, args, graph_cfg, weights) -> int:
    have = graph_cfg.have if args.have is None else args.have
    adj = graph_cfg.adj if args.adj is None else args.adj
    if args.write and (have, adj) != (graph_cfg.have, graph_cfg.adj):
        _log("calibrate: --write uses config/graph.yml's thresholds; change them there first, then calibrate")
        return 1
    try:
        jobs, left_out = scal.load_rated(conn)
        cal = scal.calibrate(jobs, weights, have, adj, left_out, start=args.start, pool=scal.load_pool(conn))
    except (OSError, scal.CalibrationError) as exc:
        _log(f"calibrate: {exc}")
        return 1
    _log(scal.summary(cal))
    if args.write:
        cid = scal.write_weights(cal, args.weights)
        scal.write_reports(cal, cid)
        _log(f"froze {args.weights} as {cid}; reports: {scal.REPORT_PATH}, {scal.SUMMARY_PATH}")
        _log("next: python -m hiredra.scoring run   (every job re-scores under the new score_version, 0 API)")
    else:
        scal.REPORT_PATH.write_text(scal.private_report(cal), encoding="utf-8")
        _log(f"dry run: nothing frozen. Per-job detail: {scal.REPORT_PATH}")
    return 0


def _cmd_learn(conn, args, graph_cfg, weights) -> int:
    """``weights`` are the starting numbers (config/weights.yml): the learning starts from them."""
    if args.write:
        return _learn(conn, args, graph_cfg, weights)
    with conn.transaction(force_rollback=True):  # the dry run may import the sheet to read it; none of it stays
        return _learn(conn, args, graph_cfg, weights)


def _learn(conn, args, graph_cfg, weights) -> int:
    key = slearn.field_key()
    added = slearn.import_sheet(conn, key)
    if added:
        _log(f"imported {added} rating(s) from {scal.RATINGS_PATH} as stars (Apply 5, Maybe 3, Pass 1), fields {key}")
    jobs, left_out = slearn.load(conn, key)
    if not jobs:
        _log(f"learn: no rated job can teach under the fields {key}; the starting numbers stay in use")
        return 0
    got = slearn.learn(jobs, weights, graph_cfg)
    now = slearn.in_use(conn, weights, graph_cfg, key)
    have = [int(j.rating) for j in jobs]
    _log(f"fields {key}: {len(jobs)} rated job(s) can teach, {len(left_out)} cannot; per star 1..5: "
         f"{[have.count(n) for n in range(1, 6)]}")  # fmt: skip
    rows = [("field weight", now.w_domain, got.w_domain), ("missing-skill weight", now.w_gap, got.w_gap),
            ("covered from", now.cover_bar, got.cover_bar), ("nice-to-have", now.good_to_have_factor, got.nice_to_have)]  # fmt: skip
    for name, a, b in rows:
        _log(f"  {name:22} in use {a:.6f}   learned {b:.6f}{'' if abs(a - b) < 1e-9 else '   CHANGED'}")
    _log(f"  star lines 1|2 2|3 3|4 4|5   in use {list(now.star_lines)}   learned {list(got.lines)}")
    _log(f"  agreement {got.agreement}")
    combo = scal.Combo(got.w_domain, got.w_gap, got.cover_bar, got.nice_to_have, weights.domain_fit["backend"],
                       weights.domain_fit["data"], weights.domain_fit["generic_swe"], weights.gap_scope,
                       weights.gap_per_skill, tuple(weights.level_factor[lv] for lv in ("production", "built-with", "learned")))  # fmt: skip
    pool = scal.score_all(scal.load_pool(conn), combo, weights, graph_cfg.have, graph_cfg.adj)
    _log(f"  clean scored jobs per star 1..5: {slearn.per_star(pool, got.lines)}")
    if args.write:
        slearn.save(conn, key, got)
        new = slearn.in_use(conn, weights, graph_cfg, key)
        same = new.score_version == now.score_version
        _log(
            f"saved; score_version {new.score_version}"
            + ("" if same else " (changed: run `python -m hiredra.scoring run`)")
        )
    else:
        _log("dry run: nothing saved (--write to save)")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m hiredra.scoring", description=__doc__.split("\n\n")[0])
    ap.add_argument("--db", default=None, help="database URL (default: HIREDRA_DATABASE_URL)")
    ap.add_argument("--graph-config", default=str(DEFAULT_CONFIG_PATH))
    ap.add_argument("--weights", default=str(DEFAULT_WEIGHTS_PATH))
    ap.add_argument("--profile", default=str(DEFAULT_PROFILE_PATH))
    ap.add_argument("--overlay-path", default=str(DEFAULT_OVERLAY_PATH))
    sub = ap.add_subparsers(dest="command", required=True)
    run_p = sub.add_parser("run")
    run_p.add_argument("--force", action="store_true", help="re-score every scored job (after graph merges; 0 API)")
    lst = sub.add_parser("list")
    lst.add_argument("--top", type=int, default=None)
    lst.add_argument("--all", action="store_true")
    sub.add_parser("review")
    for name in ("show", "release", "reject"):
        sub.add_parser(name).add_argument("job_id")
    sub.add_parser("status")
    rate_p = sub.add_parser("rate", help="Step 7: the blind rating sheet")
    mode = rate_p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--sample", action="store_true", help="draw 30 jobs and write the sheet")
    mode.add_argument("--ingest", action="store_true", help="save the ticked ratings")
    mode.add_argument("--add", action="store_true", help="append a further sitting of 15 unrated jobs")
    rate_p.add_argument("--force", action="store_true", help="with --sample: replace an existing sheet")
    rate_p.add_argument("--tied", action="store_true", help="with --add: draw from the jobs tied at the top score")
    cal_p = sub.add_parser("calibrate", help="Step 7: fit the weights to the owner's ratings")
    cal_p.add_argument("--write", action="store_true", help="freeze config/weights.yml and write the reports")
    cal_p.add_argument("--have", type=float, default=None, help="what-if: full-credit threshold (dry run only)")
    cal_p.add_argument("--adj", type=float, default=None, help="what-if: partial-credit threshold (dry run only)")
    cal_p.add_argument("--start", choices=scal.STARTS, default="current",
                       help="where the choice rule starts: the current weights, or the owner's design (gap on)")  # fmt: skip
    learn_p = sub.add_parser("learn", help="the numbers the star ratings set (#94)")
    learn_p.add_argument("--write", action="store_true", help="save them; every score uses them from then on")
    args = ap.parse_args(argv)

    try:
        graph_cfg = load_graph_config(args.graph_config)
        weights = load_weights(graph_cfg, args.weights)
    except (OSError, ValueError) as exc:
        _log(f"config error: {exc}")
        return 1
    handlers = {
        "run": _cmd_run,
        "list": _cmd_list,
        "review": _cmd_review,
        "show": _cmd_show,
        "release": _cmd_release,
        "reject": _cmd_reject,
        "status": _cmd_status,
        "rate": _cmd_rate,
        "calibrate": _cmd_calibrate,
        "learn": _cmd_learn,
    }
    conn = connect(args.db)
    try:
        init_db(conn)
        if args.command not in ("calibrate", "learn", "rate"):  # these start from the numbers in the file
            weights = slearn.in_use(conn, weights, graph_cfg)
        return handlers[args.command](conn, args, graph_cfg, weights)
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
