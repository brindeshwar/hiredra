# Hiredra

[![CI](https://github.com/brindeshwar/hiredra/actions/workflows/ci.yml/badge.svg)](https://github.com/brindeshwar/hiredra/actions/workflows/ci.yml)

**One system, many agents.** Hiredra takes a job seeker from "no jobs" to a ranked list of jobs worth
applying to, and later to tailored applications waiting for their approval. It sources jobs widely,
filters them without spending a single LLM token, has an LLM read each survivor's skills, and scores the
fit with deterministic code against a bounded skill graph.

> **Nothing auto-submits or auto-sends.** Hiredra prepares; a human reviews and clicks Submit.
> No code path clicks Submit, Send or Apply, or posts anything to a third party.

<a href="https://brindeshwar.github.io/hiredra/"><img src="architecture/demo-animation.svg" width="100%"
alt="One run of the demo: the filters keep 96 of 2,018 public postings, code matches 1,651 skills to an invented profile, and 12 jobs clear the apply line"></a>

One real run of the demo, with an invented profile and placeholder weights. **[Follow it step by step](https://brindeshwar.github.io/hiredra/)**, or run it yourself ([demo.md](architecture/demo.md)).

## The pipeline

```
Source       CODE      16,400 job boards on 28 platforms (Workday, Greenhouse, Lever, Ashby, Oracle,
                       Eightfold, Phenom, SmartRecruiters, ...) plus JobSpy; dedup across sources   [built]
Filter       CODE      location -> language -> seniority (reads the job text too) -> role type  [built]
Extract      LLM       skills, required vs nice-to-have, domain, legitimacy: schema-forced JSON    [built]
Graph        CODE      a skill graph bounded to the owner's skills + skills seen in real jobs      [built]
Score        CODE      domain fit + skill coverage - gap distance, ranked                          [built]
Calibrate    CODE      thresholds by an F1 sweep; weights from blind ratings of real jobs        [built]
Tailor       AGENT     CV + cover letter that may only claim what the profile states        [in progress]
Autofill     AGENT     fills forms from verified facts, pauses, never clicks Submit         [in progress]
Human gate             batches of 10 in a desktop app, submitted by the human               [in progress]
Track        CODE      outcomes, per-channel yield, a learning loop the human approves           [planned]
```

## Numbers

From the crawl of 7-8 November 2026:


- **1,079,946** postings listed on **13,820** boards in one crawl; **143,459** new.
- Of the **121,909** new postings that aren't copies of another, **23,354** pass the location filter,
  **838** the role-type filter and **137** the seniority gate. Those reach the LLM, so it reads about
  0.1% of what is fetched.

As of 28 November 2026:

- **5,156** skills in the graph, each described in one line and embedded locally (Qwen3-Embedding-0.6B
  on the CPU).
- Skill-match thresholds calibrated on **174** hand-labelled skill pairs (87 tune, 87 holdout).
- Score weights chosen from **49** blind ratings of real jobs (30 November): six versions of the gap
  and fit rules were compared by cross-validation, and the chosen one agrees with the ratings on
  **0.719** of job pairs it was not tuned on, below the 0.85 target; see
  [the weights summary](calibration/reports/weights-v2-summary.md).
- **2,446** tests; CI runs them twice (without and with Postgres), plus a full-history secret scan.

## The six hard rules

1. **Nothing auto-submits or auto-sends.** The system prepares; the human commits.
2. **Free by default.** Free-tier LLMs (Gemini, an NVIDIA-hosted fallback), public ATS APIs and a local embedding
   model. You may use almost any other model with your own key. No paid data tools or people-finders.
3. **The LLM reads, code decides.** The LLM extracts and normalises text. Every number, score, threshold
   and ranking is computed by deterministic code.
4. **Every claim must be interview-defensible.** Nothing is invented; the tailoring agents may only assert
   facts from the owner's own profile.
5. **No secrets in code or git.** Keys live in `.env`; no plaintext password anywhere.
6. **A human gate before every irreversible or external action.**

## How it reads the web

- Only public job-board APIs and pages, as an identified client
  (`Hiredra/0.1 (+https://github.com/brindeshwar)`). robots.txt is respected; sites whose terms forbid
  scraping are left out; no bot-bypass, proxies or browser fingerprinting.
- The crawl runs on a **conveyor belt**: every board is a task, or many 50-request chunks for a big one,
  laid out before the run. A free worker takes the first task the rules allow. Each platform that limits
  across its tenants (Workday, Eightfold, Phenom) is held to 60% of the rate it was measured to refuse at,
  with at most 2 requests at once on any host. A refusal puts the task back on the belt for later in the
  run, and one writer thread does every database write. See [ARCHITECTURE.md](architecture/ARCHITECTURE.md).

## Quickstart (the built stages)

Requires Python 3.12, [uv](https://docs.astral.sh/uv/) and Docker.

```bash
uv sync                                   # add --group embed for the local embedding model
cp .env.example .env                      # set HIREDRA_PG_PASSWORD, GEMINI_API_KEY (free tier)
docker compose up -d                      # Postgres 17 + pgvector, on localhost only
python -m hiredra.sourcing boards import config/companies.yml
python -m hiredra.sourcing crawl          # the boards that are due
python -m hiredra.filter                  # location, role type, seniority, liveness
python -m hiredra.extraction              # skills per job (paced to the free tier)
python -m hiredra.graph sync              # new skills into the graph
python -m hiredra.graph.describe          # describe new skills, fold in other names for known ones
python -m hiredra.scoring run
python -m hiredra.graph audit             # health checks: a WARNING names the step to run
python -m hiredra.scoring list            # the ranked list
```

The order, cadence and locks, and what to do when a step stops: [RUNBOOK.md](architecture/RUNBOOK.md).

To see the stages work end to end without anyone's data, run the demo: an invented profile, about 20
public boards and placeholder weights, in a database of its own ([demo.md](architecture/demo.md)).

## End to end

One command runs every stage in order and stops at the first one that fails:

```bash
python -m hiredra.e2e --top 10
```

filter -> extraction -> graph sync -> graph describe -> scoring -> graph audit -> tailored packets (resume and cover
letter, Word + PDF) -> read the application forms and prepare the answers -> queue a batch of up to 10. `--skip STAGE`
leaves a stage out. The last step leaves a batch for you in the desktop app's Batches and Apply screens.

Nothing is ever submitted or sent. The form filler (`python -m hiredra.autofill fill --fixture three_page`) clicks only
Next / Continue, refuses every submit-like control and stops on the last page; in this build it runs on local test
forms only.

## Desktop app

`app/` is an Electron + React desktop app over the same pipeline. It starts the Python service itself
(`python -m hiredra.api`, local only, with a fresh token each launch). Its Run button does the whole run in rounds, so the
first jobs are listed while the search still reads; it also shows the jobs, the tailored packets, the batches and the
Apply screen, and keeps your profile. It prepares; you submit.

```bash
cd app
npm install
npm run dev        # or: npm run build && npm start
```

Run the tests with `uv run pytest -q`. Set `HIREDRA_TEST_DATABASE_URL` to run the database tests too.

## Credits

Hiredra reuses ideas and code from open-source projects, each credited with its licence in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md): career-ops, OpenJobs, freehire, open-jobs,
ats-scrapers, GeoNames and Qwen3-Embedding among them.

## License

MIT, see [LICENSE](LICENSE).
