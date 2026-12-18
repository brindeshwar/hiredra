"""Bring the job scores up to date after the owner changed skills in the profile: the app's Re-score button (#72).

    python -m hiredra.rescore

It runs the commands the RUNBOOK lists for a changed profile, in order: match the profile's skills to the graph, put them
in, embed the new ones, score. No model is called but the local embedding model. When a skill is close to one the graph
knows, it stops before changing anything and exits with 3: the owner says in the app whether they are the same (#52), and
the next run goes on. Every step is safe to repeat, so a run that stopped halfway is finished by running it again.

Exit codes: 0 done, 3 waiting for the owner's answer, else the code of the command that stopped (4: lock held).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from hiredra.graph import overlay as ov
from hiredra.graph.__main__ import main as graph
from hiredra.profile import DEFAULT_PROFILE_PATH, parse_skills
from hiredra.scoring.__main__ import main as scoring

ASK = 3


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m hiredra.rescore", description="Re-score every job with the profile's current skills."
    )
    ap.add_argument("--db", default=None, help="database URL (default: HIREDRA_DATABASE_URL)")
    ap.add_argument("--profile", type=Path, default=DEFAULT_PROFILE_PATH)
    ap.add_argument("--links-path", type=Path, default=ov.DEFAULT_LINKS_PATH)
    ap.add_argument("--overlay-path", type=Path, default=ov.DEFAULT_OVERLAY_PATH)
    args = ap.parse_args(argv)
    db = ["--db", args.db] if args.db else []
    files = ["--profile", str(args.profile), "--overlay-path", str(args.overlay_path)]
    overlay = [*db, "overlay", *files, "--links-path", str(args.links_path)]

    print("STEP 1 of 4: matching your skills", flush=True)
    if code := graph(overlay):
        return code
    if waiting := ov.waiting_links(parse_skills(args.profile), args.links_path):
        print(f"WAITING: {len(waiting)} skill(s) may be one the graph already knows; nothing was changed", flush=True)
        return ASK
    for step, run, command in (
        ("STEP 2 of 4: updating your skills", graph, [*overlay, "--apply"]),
        ("STEP 3 of 4: preparing new skills", graph, [*db, "sync"]),
        ("STEP 4 of 4: scoring the jobs", scoring, [*db, *files, "run"]),
    ):
        print(step, flush=True)
        if code := run(command):
            return code
    print("DONE: every job score uses your current skills", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
