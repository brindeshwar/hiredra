# Runbook: running the pipeline

How to run Hiredra's stages, in what order, how often, and what to do when one stops. Every command
here is a real entry point on `main`; the daily pass in section 1 is the one run on 2026-11-28/29.

Run the commands from the repo root with the virtual environment active (`.venv\Scripts\Activate.ps1`
in PowerShell), or put `uv run` in front of each one.

## 0. Before a run

1. Start Docker Desktop, then the database: `docker compose up -d` (Postgres 17 + pgvector, localhost
   only; the password is in `.env`).
2. Check the schema is current: `python -m hiredra.pg status`. If a migration is pending, back up first
   (section 5), then `python -m hiredra.pg migrate`.

## 1. One pipeline run, in order

**In the app: the Run button** (Run screen). It does all the steps below in rounds (`hiredra/api/whole.py`): while the
crawl goes on, about every 15 minutes the postings saved so far go through steps 2 to 6 and the best 25 new jobs get their
packets (`python -m hiredra.resume packets --new`); one more round and the audit follow the crawl's end. Stop, or closing the app,
keeps everything finished, and Run goes on from there when the run is less than 20 hours old. A stage that fails is
named in the box and tried again in the next round. The rest of this section is the same run by hand.

| # | Command | What it does | Lock | Cost |
|---|---|---|---|---|
| 1 | `python -m hiredra.sourcing crawl` | Reads every board that is due (section 2) on the conveyor belt of tasks; saves new and re-seen postings | `sourcing` | No LLM. About 2.5 h when every board is due (16,604 boards, 2026-11-28/29) |
| 2 | `python -m hiredra.filter` | Location, language, seniority and role-type gates on the new postings, then the liveness check for aggregator jobs | none | No LLM. Minutes |
| 3 | `python -m hiredra.extraction` | Skills, domain and legitimacy for each surviving job | `llm` | Gemini flash-lite up to 450 requests a day, then NVIDIA's model automatically |
| 4 | `python -m hiredra.graph sync` | Adds the new skill names to the graph and embeds them locally | `graph` | No API. CPU |
| 5 | `python -m hiredra.graph.describe` | A one-line description for each new skill, and the "same skill as an existing one?" check | `llm` | At most 60 flash-lite requests a day, then NVIDIA's model |
| 6 | `python -m hiredra.scoring run` | Scores every job whose skills are all described; re-scores a job when the weights, the embedding model or the profile's skills changed | `graph` | No API |
| 7 | `python -m hiredra.graph audit` | Read-only health checks; a WARNING names the step to run | none | No API |

**Why this order:**
- **Steps 1 and 2:** the filter only judges postings the crawl has saved.
- **Steps 3 and 4:** sync embeds the skill names extraction found.
- **Steps 4 and 5:** describe needs the index current; it refuses to run ("NOT RUN: the index is not
  current") until sync has run. Generated descriptions are stored but not embedded
  (`embedding.description_sources` in `config/graph.yml`), so no second sync is needed.
- **Steps 5 and 6:** a job waits unscored until all its skills are described.

If describe reports merges ("merges changed some jobs' skills"), run `python -m hiredra.scoring run --force`
once: it re-scores every scored job against the merged skills (no API).

**Then look at the result:**

| Command | Shows |
|---|---|
| `python -m hiredra.scoring status` | The live score version, embedding tag and profile, and the counts |
| `python -m hiredra.scoring list [--top N]` | The ranked list (promoted jobs; `--all` for every scored job) |
| `python -m hiredra.scoring review` | The review list: suspect or likely-ghost postings, low extraction confidence, too few skills |
| `python -m hiredra.scoring show <job_id>` | One job's score, term by term, with each skill's match |
| `python -m hiredra.scoring release <job_id>` | Promotes a job below the apply line or on the review list (the owner's call) |
| `python -m hiredra.scoring reject <job_id>` | Drops a scored job ("review: rejected") |

## 2. Cadence

**The cadence is the user's choice** (the person using the app; decision OD21):
- In the desktop app, the user runs the whole pass (steps 1 to 7) with one button. A schedule set in the app is
  planned. Scheduling lives in the app, never in an operating-system scheduled task (decision #43).
- A suggested rhythm: once a day when the machine is on, and at least once a week.

**Why daily works:** the crawl reads only the boards that are due.
- Each board has its own cadence:
  - daily for a board with an India- or remote-eligible posting in its recent crawls;
  - weekly for the rest (about 5,300 daily and 12,200 weekly boards).
- A daily crawl therefore reads only the due part (about 4,200 boards on a typical day).
- A crawl after a long gap reads everything that came due meanwhile.

**Budget:**
- Extraction and describe share the flash-lite meter (450 requests a day, 90% of the free 500). It resets
  at midnight Pacific time; the step's message gives the local time.
- Once it is spent, both go on with NVIDIA's model on its own meter (10,000 accepted requests a day). A
  daily run therefore drains the day's new jobs.
- On a 429, a 5xx or a network error, the LLM steps keep retrying with backoff (1, 2, 4, 8 s, capped at
  120 s). Only a daily budget stops them.

## 3. Locks

Each lock is a Postgres advisory lock held on a connection of its own. The server releases it the moment
that connection ends, so a crash or a killed process never leaves a stale lock and there is nothing to
clean up.

| Lock | Held by |
|---|---|
| `sourcing` | `sourcing crawl` |
| `llm` | `extraction`, `graph.describe` (both spend the flash-lite meter) |
| `graph` | `graph sync`, `graph consistency`, `graph harvest` (not a dry run), `graph clean --apply`, `graph merges --apply`, `graph overlay`, `graph calibrate` (not `--suggest`), `scoring run` (the freeze rule: the graph can't change during a scoring run) |

**When a lock is taken:**
- The second command prints who holds it (pid, what, since) and stops without doing anything. It exits
  with code 4; `sourcing crawl` exits with 1.
- **Wait for the holder to finish. Never force it.**

**Not covered by any lock:**
- `filter` takes no lock, and `sourcing run` (a named run config) doesn't take the `sourcing` lock.
- Run `filter` after the crawl has finished, and don't start two of either at once.
- Commands that hold different locks don't block each other. The pass above still runs them one after
  another; running stages side by side hasn't been exercised.

## 4. When a step stops

| What you see | What to do |
|---|---|
| The crawl stopped part-way (closed window, reboot) | `python -m hiredra.sourcing crawl --resume`: the boards finished so far are saved |
| Extraction or describe stopped on a daily budget | Nothing: what is done is saved; the next run continues (with NVIDIA's model if Gemini's day is spent) |
| describe: "NOT RUN: the index is not current" | Run `python -m hiredra.graph sync`, then describe again |
| A step printed that a lock is held | Wait for the other run to finish, then start the step again |
| `graph audit` printed a WARNING | Run the step the warning names |
| The crawl log shows `HTTP 429 ... cooling down` | Nothing: that board or platform rests and the crawl goes on. A refusal is never bypassed |

## 5. Backups

`uv run python scripts/backup_private.py [--with-db]` copies the hand-made, git-ignored files into the private
folder set as `HIREDRA_BACKUP_DIR` in `.env`:
- the profile;
- the calibration data;
- the reviewed skill merges;
- the run logs.

`.env` is never copied.

With `--with-db` it also dumps the database and checks the dump by restoring it into a scratch database
and comparing every table's row count. It keeps the newest 8 dated folders.

**When to run it:**
- **Weekly:** `--with-db`.
- **Always first, with `--with-db`:**
  - before a migration;
  - before any step that deletes or rewrites rows in bulk (a re-gate, `graph clean --apply`,
    `graph merges --apply`).

## 6. Occasional steps (not part of the daily pass)

| When | Command |
|---|---|
| The owner changed the profile (`data/profile/profile.md`) | **Re-score now** on the app's Profile screen, or `python -m hiredra.rescore`: matches the skills, puts them in the graph, embeds new ones and re-scores. It stops and asks when a skill may be one the graph already knows; in the app, answer and it goes on. Without the app: `python -m hiredra.graph overlay`, approve the links, `overlay --apply`, `python -m hiredra.graph sync`, `python -m hiredra.scoring run` |
| New merges to review | `python -m hiredra.graph merges` (a dry run that writes the plan), then the owner reviews it, then `python -m hiredra.graph merges --apply`, then `python -m hiredra.scoring run --force` |
| Board list changes | `python -m hiredra.sourcing boards ...` (see `--help`) |
| Rebuilding the library (roles, related roles, level words, senior phrases, résumé wording, places) | `cargo run --release --features build --bin build-library --manifest-path rust/Cargo.toml` from the repo root: reads the jobs (nothing changes in the database) and the downloaded lists in `data/library/sources/`, writes `library/*.tsv`, about 80 s. Worth running after runs that read many new jobs; the files go in a PR like any change |
| Learning the score numbers from star ratings | `python -m hiredra.scoring learn` shows what the ratings set beside the numbers in use (nothing saved); `learn --write` saves them. The first time, the old rating sheet comes in as stars (in the app: when Settings, Score numbers first opens). The formula stays as it is: only four weights and the star lines move. In the app the star lines can also be set by hand (Manual), and the star levels that get a résumé are ticked there |
| Re-calibrating weights | `python -m hiredra.scoring calibrate`: deliberate, dry run first; never part of a routine run |

## 7. Later stages

The résumé and cover letter, the Apply workspace and the desktop app are on `main` since 2026-12-03 (a first,
functional version; see `BUILD_REPORT.md`). The packets are part of the app's run; the cover letters are still being reworked.
- **Packets:** `python -m hiredra.resume packets --top N`. It takes the `llm` lock, so it never overlaps extraction or
  describe; run it after them.
  It takes open jobs at or above the apply line, or released by the owner, best first, and looks each one up on its
  company's board just before its packet is made: a closed one is dropped. A job that can't be looked up (Indeed,
  LinkedIn, a board that refuses) must have been seen in the last 14 days, and its packet says "not checked".
  `packets --new` takes the best 25 jobs of the latest run from the app (`first_page` in `config/resume.yml`).
  `packets --wanted` makes only the packets of jobs opened on the Run screen (and the 5 after one opened in New);
  every packet run takes those first (the `packet_wants` table).
- **Check if still open:** `python -m hiredra.runlist check` looks every job in the Run screen's Earlier list up on its
  company board and takes the closed ones off; Indeed and LinkedIn postings have no board to look on. GET only. It reads
  16 boards at once, each platform within the crawl's share of its limit; a board gets 2 minutes and the check stops
  starting new ones after 5, and their jobs count as could not be looked up, never as closed. 640 jobs on 336 boards
  took 6 minutes (2026-12-28).
- **Form answers:** `python -m hiredra.autofill scan --tailored`, also under the `llm` lock, then
  `python -m hiredra.autofill batch` to queue up to 10 for review. Nothing is ever submitted.
- **Everything in order:** `python -m hiredra.e2e` runs every stage and stops at the first that fails (a held lock
  stops it with exit code 4).
- **The desktop app's Run screen** has the Run button for everything (section 1), the New and Earlier lists and the opened
  job (résumé, letter, form answers, Mark applied, Skip). Its Advanced part has a button for each step, under the same
  locks, and the jobs the checks held back. Home tracks each application after you mark it applied.
