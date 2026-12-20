"""The M1 demo (plan unit G4a): a FAKE person's profile to a ranked list of real, public jobs.

    uv run python scripts/demo_m1.py                 # every step, in order
    uv run python scripts/demo_m1.py --from scoring  # start at a later step (the earlier ones are saved)
    uv run python scripts/demo_m1.py --reset         # drop the demo database first

It runs the real pipeline commands, unchanged, against a SEPARATE database (``hiredra_demo`` on the same
Postgres server, or ``HIREDRA_DEMO_DATABASE_URL``), so the owner's own database, graph and profile are never
read or written. The inputs are all public or invented:

* ``tests/fixtures/demo_profile.md`` -- an invented person's profile (the D11 Skills grammar);
* ``scripts/demo/companies.yml``     -- about 20 public Greenhouse / Lever / Ashby boards, crawled live;
* ``scripts/demo/run.yml``           -- the sourcing run: those boards only, JobSpy off;
* ``scripts/demo/weights.yml``       -- PLACEHOLDER weights, not calibrated on anyone's ratings.

Needs: Postgres running (``docker compose up -d``), the ``embed`` group (``uv sync --group embed``) and a free
``GEMINI_API_KEY`` or ``NVIDIA_API_KEY`` in ``.env``. Spends at most ``--limit`` extraction requests plus a few
skill-description requests. The walk-through is in ``architecture/demo.md``.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from psycopg.conninfo import conninfo_to_dict, make_conninfo

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "scripts" / "demo"
PROFILE = ROOT / "tests" / "fixtures" / "demo_profile.md"
WORK = ROOT / "data" / "demo"  # the overlay's working files (git-ignored, like all of data/)
DEMO_DB_NAME = "hiredra_demo"

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        # line_buffering: the step headers keep their place among the commands' output in a log file
        _stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)


def demo_url() -> str:
    """The demo database's URL: ``HIREDRA_DEMO_DATABASE_URL``, else the main URL with the database renamed.
    Refuses to return the main database's URL."""
    main = os.environ.get("HIREDRA_DATABASE_URL")
    url = os.environ.get("HIREDRA_DEMO_DATABASE_URL")
    if not url:
        if not main:
            sys.exit("HIREDRA_DATABASE_URL is not set (see .env.example)")
        url = make_conninfo(main, dbname=DEMO_DB_NAME)
    if main and conninfo_to_dict(url).get("dbname") == conninfo_to_dict(main).get("dbname"):
        sys.exit("refusing to run: the demo database is the main database")
    return url


def ensure_database(url: str, *, reset: bool) -> None:
    """Create the demo database if it is missing (``--reset``: drop it first). Only ever the demo's database."""
    name = conninfo_to_dict(url)["dbname"]
    admin = make_conninfo(url, dbname="postgres")
    with psycopg.connect(admin, autocommit=True) as conn:
        exists = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone()
        if exists and reset:
            print(f"dropping the demo database {name!r}")
            conn.execute(f'DROP DATABASE "{name}" WITH (FORCE)')
            exists = None
        if not exists:
            print(f"creating the demo database {name!r}")
            conn.execute(f'CREATE DATABASE "{name}"')


def steps(args: argparse.Namespace) -> list[tuple[str, str, list[list[str]]]]:
    """(name, what it shows, the commands). Every command is a real pipeline command, run as-is."""
    profile = ["--profile", str(PROFILE)]
    overlay = ["--links-path", str(WORK / "profile_links.json"), "--overlay-path", str(WORK / "profile_overlay.json")]
    scoring = [*profile, "--weights", str(DEMO / "weights.yml"), "--overlay-path", str(WORK / "profile_overlay.json")]
    return [
        ("migrate", "the schema, in the demo database", [["hiredra.pg", "migrate"]]),
        (
            "sourcing",
            "fetch the public boards (code only, no LLM)",
            [
                ["hiredra.sourcing", "boards", "import", str(DEMO / "companies.yml"), "--provenance", "demo"],
                ["hiredra.sourcing", "run", "--config", str(DEMO / "run.yml")],
            ],
        ),
        ("filter", "the funnel: location, language, seniority, role type (code only)", [["hiredra.filter"]]),
        (
            "extraction",
            "the LLM reads each surviving job: skills, domain, legitimacy (no scores)",
            [["hiredra.extraction", "--limit", str(args.limit), *(["--model", args.model] if args.model else [])]],
        ),
        ("sync", "embed the new skill names locally (Qwen3-Embedding, CPU)", [["hiredra.graph", "sync"]]),
        (
            "overlay",
            "the fake profile's skills become the `mine` nodes (exact names and aliases only)",
            [
                ["hiredra.graph", "overlay", *profile, *overlay],
                ["hiredra.graph", "overlay", "--apply", *profile, *overlay],
            ],
        ),
        ("sync2", "embed the profile skills the jobs never named", [["hiredra.graph", "sync"]]),
        (
            "describe",
            "a short description for each new skill (LLM; part of the embedding input)",
            [["hiredra.graph.describe"]],
        ),
        ("scoring", "code computes every score: domain fit + coverage - gap", [["hiredra.scoring", *scoring, "run"]]),
        ("list", "the ranked list", [["hiredra.scoring", *scoring, "list", "--top", str(args.top)]]),
    ]


def run(cmd: list[str], env: dict[str, str]) -> int:
    print(
        f"\n$ python -m {' '.join(Path(c).relative_to(ROOT).as_posix() if c.startswith(str(ROOT)) else c for c in cmd)}"
    )
    return subprocess.call([sys.executable, "-m", *cmd], cwd=ROOT, env=env)


def funnel(url: str) -> None:
    """Where every fetched job went, by status and the stage that dropped it."""
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            "SELECT status, CASE WHEN status = 'dropped' THEN split_part(coalesce(status_detail, ''), ':', 1) END "
            "AS stage, count(*) FROM jobs GROUP BY 1, 2 ORDER BY 3 DESC"
        ).fetchall()
    total = sum(n for *_, n in rows)
    print(f"\nfunnel: {total} jobs fetched")
    for status, stage, n in rows:
        print(f"  {n:>6}  {status}{' (' + stage + ')' if stage else ''}")


def top_job(url: str) -> str | None:
    with psycopg.connect(url) as conn:
        row = conn.execute(
            "SELECT job_key FROM jobs WHERE status IN ('scored', 'queued') AND review_reason IS NULL "
            "AND score IS NOT NULL ORDER BY score DESC, job_key LIMIT 1"
        ).fetchone()
    return row[0] if row else None


def main() -> int:
    load_dotenv(ROOT / ".env")
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--reset", action="store_true", help="drop and recreate the demo database first")
    ap.add_argument("--limit", type=int, default=150, help="extract at most N jobs (each is one LLM request)")
    ap.add_argument("--top", type=int, default=15, help="rows of the ranked list to show")
    ap.add_argument("--model", default=None, help="one model of config/models.yml (default: its reading list)")
    names = [name for name, _, _ in steps(argparse.Namespace(limit=0, top=0, provider="auto"))]
    ap.add_argument("--from", dest="start", choices=names, default=names[0], help="start at this step")
    args = ap.parse_args()

    url = demo_url()
    ensure_database(url, reset=args.reset)
    WORK.mkdir(parents=True, exist_ok=True)
    env = {
        **os.environ,
        "HIREDRA_DATABASE_URL": url,
        "PYTHONIOENCODING": "utf-8",
        "TQDM_DISABLE": "1",
        "HF_HUB_DISABLE_PROGRESS_BARS": "1",
        "TRANSFORMERS_VERBOSITY": "error",
    }  # no progress bars in the demo

    todo = steps(args)
    todo = todo[[n for n, _, _ in todo].index(args.start) :]
    for name, what, cmds in todo:
        print(f"\n{'=' * 100}\n[{name}] {what}")
        began = time.monotonic()
        for cmd in cmds:
            if (code := run(cmd, env)) != 0:
                print(f"\n[{name}] stopped with exit code {code}; fix it and go on with --from {name}")
                return code
        print(f"[{name}] done in {time.monotonic() - began:.0f} s")
        if name == "filter":
            funnel(url)
    job = top_job(url)
    if job:
        print(f"\n{'=' * 100}\n[show] the top job's score, term by term")
        run([*todo[-1][2][0][:-3], "show", job], env)  # the list step's scoring command, with `show` instead
    print("\nPLACEHOLDER WEIGHTS: this ranking uses scripts/demo/weights.yml, which is not calibrated.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
