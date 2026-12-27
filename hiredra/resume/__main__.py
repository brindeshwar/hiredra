"""The résumé step's command line.

    python -m hiredra.resume check [--profile FILE]      # check the profile and list its résumé lines
    python -m hiredra.resume choose --job JOB_KEY        # the lines and skills code picks for one scored job
    python -m hiredra.resume choose --job KEY --out DIR --render  # ... and the résumé in the owner's layout
    python -m hiredra.resume sample [--out DIR]          # a résumé straight from the profile, no model call
    python -m hiredra.resume render PAYLOAD.json         # render a payload file (the contract in payload.py)
    python -m hiredra.resume packets --top N [--dry-run] # packets for the N best scored jobs
    python -m hiredra.resume packets --new               # the best jobs of the latest run from the app (#82)
    python -m hiredra.resume packets --job JOB_KEY       # one job
    python -m hiredra.resume packets --wanted            # the jobs opened in the app that wait for theirs (#84)

Every résumé is an editable ``cv.docx`` plus a ``cv.pdf`` fitted to one page. Output goes under ``data/packets/``
(git-ignored): a résumé is personal data. In ``packets`` the résumé is chosen by code from the profile's approved lines
and only the cover letter calls the model in ``config/resume.yml`` (NVIDIA while the system is
being built); it takes the ``llm`` run lock and never submits anything.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Iterable
from pathlib import Path

from hiredra.profile import DEFAULT_PROFILE_PATH, ProfileError
from hiredra.resume.build import write_cv
from hiredra.resume.library import SLOTS, read_library
from hiredra.resume.payload import CvPayload
from hiredra.resume.source import baseline_payload, profile_text, read_profile

_REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT = _REPO_ROOT / "data" / "packets"


def _check(path: str) -> int:
    try:
        lib = read_library(path)
    except ProfileError as exc:
        print(exc)
        return 1
    for e in lib.of_type("job", "project", "research"):
        slots = [f"{s} {n}" for s in SLOTS if (n := sum(p.slot == s for p in e.lines))]
        print(f"{e.name}: {len(e.lines)} printable line(s)" + (f" ({', '.join(slots)})" if slots else ""))
    return 0


def _choose(args) -> int:
    import json

    from hiredra.resume.choose import choose, needs_from_features
    from hiredra.resume.settings import load_skill_display
    from hiredra.storage import connect

    try:
        lib = read_library(args.profile)
    except ProfileError as exc:
        print(exc)
        return 1
    conn = connect(args.db)
    try:
        row = conn.execute(
            "SELECT title, company, description, score_features FROM jobs WHERE job_key = %s", (args.job,)
        ).fetchone()
    finally:
        conn.close()
    if row is None or not row[3]:
        print(f"{args.job}: no such job, or it is not scored")
        return 1
    title, company, description, features = row
    needs = needs_from_features(features, title=title, description=description or "")
    choice = choose(lib, needs, load_skill_display(), max_projects=args.projects)
    print(f"{title} at {company} (domain {needs.domain or '?'}, {len(needs.skills)} job skills)")
    for heading, group in (("EXPERIENCE", choice.jobs), ("PROJECTS", choice.projects)):
        print(heading)
        for c in group:
            print(f"  {c.entry.name}" + (f" | {c.title}" if c.title else "") + f"  (match {c.score:.2f})")
            for x in c.lines:
                print(f"    [{x.slot or '-'} {x.score:.2f}] {x.text}")
    if choice.left_out:
        print(f"  left out: {', '.join(choice.left_out)}")
    print("SKILLS")
    for label, items in choice.skills:
        print(f"  {label}: {', '.join(i.text + ('*' if i.source != 'core' else '') for i in items)}")
    print("  (* = moved or added for this job)")
    if args.out:
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        fit = {}
        if args.render:
            from hiredra.resume.page import fit_choice

            done = fit_choice(choice, lib, out)
            choice = done.choice
            fit = {"fit": {"size": done.size, "pages": done.pages}, "dropped_to_fit": done.dropped}
            pages = "unknown pages (no PDF converter)" if done.pages is None else f"{done.pages} page(s)"
            print(f"wrote {done.docx}: {pages} at {done.size:g} pt; dropped to fit: {done.dropped or 'nothing'}")
        data = {"job": args.job, "title": title, "company": company, "domain": needs.domain, **choice.to_dict(), **fit}
        (out / "choice.json").write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        print(f"wrote {out / 'choice.json'}")
    return 0


def _packets(args) -> int:
    from itertools import islice

    from hiredra.graph.config import load_graph_config
    from hiredra.liveness import JUST_LISTED, BoardCheck
    from hiredra.lock import LockHeld, RunLock
    from hiredra.models import load_models
    from hiredra.quota import DailyQuotaExceeded
    from hiredra.resume import packet
    from hiredra.resume.llm import Caller
    from hiredra.resume.pdf import word_kept_open
    from hiredra.resume.settings import load_resume_config, load_skill_display
    from hiredra.scoring.score import load_weights
    from hiredra.storage import add_note, connect, init_db

    cfg, display = load_resume_config(), load_skill_display()
    conn = connect(args.db)
    boards = BoardCheck(trust=JUST_LISTED)
    try:
        init_db(conn)
        top = 1 if args.job else args.top or sys.maxsize
        if args.job:
            jobs: Iterable[str] = [args.job]
        elif args.wanted:
            jobs = []  # only the jobs waiting on the list
        else:
            apply_line = load_weights(load_graph_config()).apply_line
            if args.new:
                since = packet.new_since(conn)
                if since is None:
                    print("there was no run from the app yet: only the jobs waiting for theirs", flush=True)
                jobs = [] if since is None else packet.first_page(conn, apply_line, since, cfg.first_page)
            else:
                jobs = packet.candidates(conn, apply_line, cfg.unchecked_days)
        if jobs == [] and not packet.wanted_open(conn):
            print("NOTHING MADE: no job waits for a résumé and letter")
            return 0
        asked: set[str] = set()
        if (
            not args.job and not args.dry_run
        ):  # a job the owner opens in the app is made next, whatever else this run makes (#84)
            jobs = packet.wanted_first(conn, jobs, asked)
        model = load_models().writing
        usage = model.meter(conn)
        print(f"{model.name} {model.model}; today: {usage.summary()}", flush=True)
        if args.dry_run:
            for job_id in islice(jobs, top):
                print(f"  would look up, then build: {job_id}")
            return 0
        try:
            library = read_library(args.profile)
        except (ProfileError, FileNotFoundError) as exc:
            print(f"NOT RUN: the résumé profile could not be read: {exc}")
            return 1
        profile = profile_text(library)
        gate = packet.build_gate(conn, profile)
        caller = Caller(conn, model, usage=usage)
        built = flagged = failed = 0
        with RunLock("llm", what="resume packets", kind="model", url=args.db), word_kept_open():
            rebuild = args.rebuild and bool(args.job)
            todo = ((j, None) for j in jobs) if rebuild else packet.open_jobs(
                conn, jobs, boards, cfg.unchecked_days, asked=True if args.job else asked)  # fmt: skip
            for job_id, label in islice(todo, top):
                try:
                    r = packet.build_packet(conn, job_id, profile=profile, library=library, gate=gate,
                                            caller=caller, display=display, cfg=cfg, out_root=Path(args.out),
                                            rebuild=rebuild, label=label)  # fmt: skip
                except DailyQuotaExceeded as exc:
                    print(f"STOPPED (daily budget): {str(exc).splitlines()[0]}")
                    break
                except Exception as exc:  # noqa: BLE001 -- one job's trouble must not keep the others from theirs
                    if args.job:
                        raise
                    failed += 1
                    add_note(conn, job_id, f"packet: not made: {type(exc).__name__}")
                    print(f"  {job_id}: NOT MADE: {type(exc).__name__}: {(str(exc).splitlines() or [''])[0][:200]}")
                    continue
                built += 1
                flagged += bool(r.flags)
                print(f"  {job_id}: {r.pages or '?'} page(s), {r.calls} call(s)"
                      + (f", flags: {', '.join(r.flags)}" if r.flags else ""), flush=True)  # fmt: skip
            close = getattr(jobs, "close", None)
            if close:
                close()  # the last job taken from the waiting list leaves it
        print(f"built {built} packet(s), {flagged} flagged, {failed} not made; files under {args.out}")
        return 1 if failed else 0
    except LockHeld as exc:
        print(f"NOT RUN: {exc}")
        return 4
    finally:
        boards.close()
        conn.close()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m hiredra.resume", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="command", required=True)
    c = sub.add_parser("check", help="check the profile and list its résumé lines")
    c.add_argument("--profile", default=str(DEFAULT_PROFILE_PATH))
    ch = sub.add_parser("choose", help="the lines and skills code picks for one scored job (no model call)")
    ch.add_argument("--job", required=True)
    ch.add_argument("--profile", default=str(DEFAULT_PROFILE_PATH))
    ch.add_argument("--projects", type=int, default=4, help="at most this many projects (default 4)")
    ch.add_argument("--out", default=None, help="also write choice.json into this folder")
    ch.add_argument("--render", action="store_true", help="with --out: also resume.docx and .pdf, fitted to a page")
    ch.add_argument("--db", default=None, help="database URL (default: HIREDRA_DATABASE_URL)")
    s = sub.add_parser("sample", help="a résumé straight from the profile (no model call)")
    r = sub.add_parser("render", help="render a payload JSON file")
    r.add_argument("payload")
    k = sub.add_parser("packets", help="packets for scored jobs: résumé chosen by code, cover letter by the model")
    pick = k.add_mutually_exclusive_group(required=True)
    pick.add_argument("--top", type=int, help="the N best open jobs at or above the apply line, or released")
    pick.add_argument("--new", action="store_true", help="the best jobs of the latest run from the app")
    pick.add_argument("--job", help="one job key")
    pick.add_argument(
        "--wanted", action="store_true", help="only the jobs waiting because the owner opened them in the app"
    )
    k.add_argument("--dry-run", action="store_true", help="list the jobs; no model call")
    k.add_argument("--rebuild", action="store_true", help="with --job: remake the packet of a tailored job")
    k.add_argument("--db", default=None, help="database URL (default: HIREDRA_DATABASE_URL)")
    for p in (s, r, k):
        p.add_argument("--out", default=None)
        p.add_argument("--profile", default=str(DEFAULT_PROFILE_PATH))
    args = ap.parse_args(argv)

    if args.command == "check":
        return _check(args.profile)
    if args.command == "choose":
        return _choose(args)
    if args.command == "packets":
        args.out = args.out or str(DEFAULT_OUT)
        return _packets(args)
    if args.command == "sample":
        profile = read_profile(args.profile)
        payload = baseline_payload(profile)
        out = Path(args.out or DEFAULT_OUT / "_sample")
    else:
        payload = CvPayload.model_validate_json(Path(args.payload).read_text(encoding="utf-8"))
        out = Path(args.out or DEFAULT_OUT / Path(args.payload).stem)
    result = write_cv(payload, out)
    pages = "unknown (no PDF converter)" if result.pages is None else result.pages
    print(f"wrote {result.docx}")
    print(f"  pdf: {result.pdf or 'not made'}; pages: {pages}; body {result.layout.body_pt} pt; "
          f"bullets left out to fit: {result.dropped}")  # fmt: skip
    if result.note:
        print(f"  note: {result.note}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
