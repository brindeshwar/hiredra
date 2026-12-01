# Demo: an invented profile to a ranked list

`scripts/demo_m1.py` runs the built part of Hiredra on real, public job postings for a person
who does not exist. It shows each stage doing its job, and the last screen is a ranked list with
one job's score taken apart term by term.

Nothing personal is used. The profile is invented, the postings are fetched live from public
company boards, and the weights are placeholders.

The same run is drawn twice: as the animation at the top of the README
([demo-animation.svg](demo-animation.svg)), and as a page that builds up as you scroll
([brindeshwar.github.io/hiredra](https://brindeshwar.github.io/hiredra/), source in `site/index.html`).

## Run it

```bash
docker compose up -d            # Postgres + pgvector (see the README)
uv sync --group embed           # the local embedding model's libraries
uv run python scripts/demo_m1.py
```

It needs a free `GEMINI_API_KEY` or `NVIDIA_API_KEY` in `.env` (see `.env.example`); add
`--provider nvidia` to extract with NVIDIA's model. A run takes about 8 minutes on a laptop CPU, the
first one longer while the embedding model downloads.

Other options:
- `--from STEP` starts at a later step; the earlier steps' work is saved.
- `--reset` starts from an empty demo database.
- `--limit N` caps extraction at N jobs. Each job is one LLM request.

## What it uses

| Input | What it is |
|---|---|
| `tests/fixtures/demo_profile.md` | An invented recent graduate: Python back ends and small LLM apps. The Skills section uses the same strict format as a real profile: Strong, Working, Familiar. |
| `scripts/demo/companies.yml` | 20 public Greenhouse, Lever and Ashby boards. Job text is fetched at run time and never committed. |
| `scripts/demo/run.yml` | The sourcing run: those boards only. JobSpy is off (`jobspy.sites: []`), so the demo never searches LinkedIn or Indeed. |
| `scripts/demo/weights.yml` | **Placeholder weights, not calibrated.** Round numbers set by hand. The real weights come from the owner's blind ratings; these come from no one's. |

The demo writes to its own database, `hiredra_demo`, on the same Postgres server. Every step is
the real pipeline command, run unchanged with `HIREDRA_DATABASE_URL` pointing at that database. The
script refuses to run if the demo URL names the main database.

## The steps

| Step | Command | Model use |
|---|---|---|
| migrate | `python -m hiredra.pg migrate` | none |
| sourcing | `sourcing boards import` + `sourcing run` | none |
| filter | `python -m hiredra.filter`: location, language, seniority, role type, liveness | none |
| extraction | `python -m hiredra.extraction` | LLM reads skills, domain and legitimacy; it gives no scores |
| sync | `python -m hiredra.graph sync` | local embedding model (CPU) |
| overlay | `python -m hiredra.graph overlay`, then `--apply` | none: exact names and recorded aliases only; a near match is only proposed, never applied |
| sync2 | `python -m hiredra.graph sync` | local embedding model (CPU), for the profile skills the jobs never named |
| describe | `python -m hiredra.graph.describe` | LLM writes a short description for each new skill |
| scoring | `python -m hiredra.scoring run` | none: code computes every score |
| list, show | `scoring list`, `scoring show <top job>` | none |

## A run (2026-12-01)

The numbers change from run to run, because the boards are live.

```
funnel: 2018 jobs fetched
    1337  dropped (location)        not in India, and not remote-open to India
     324  dropped (seniority)       asks for more than 0-2 years
     144  dropped (duplicate)
     116  dropped (role_type)       not backend, agent, LLM or data work
       1  dropped (language)
      96  kept -> extraction: 96 jobs, 96 LLM requests
```

- **Graph:** 642 skill nodes were embedded locally. The overlay matched all 19 profile skills: 18 by
  exact name and 1 with hyphens read as spaces.
- **Describe:** it described 347 skills in 10 requests. The rest were merged into a known skill or
  declined.
- **Scoring:** code scored all 96 jobs. 12 cleared the placeholder apply line of 1.25.

The top of the list:

```
promoted jobs: 12
    1.739  cov 0.78  gap 0.16  HUD                  Research Engineer, Benchmarks
    1.520  cov 0.82  gap 0.19  Canonical            Software Engineer - Python and K8s
    1.514  cov 0.57  gap 0.23  Prodigal             Forward Deployed Engineer - AI Agents
    1.440  cov 0.53  gap 0.37  Pramaana Labs        Software Engineer, Product
    ...
```

One job's score, term by term:

```
score 1.739 = domain 1.000 + skills 0.778 + gap -0.039   (bucket agent_llm, coverage 0.78, gap 0.156)
  have (4):
    python        required      nearest python   s 1.000  fit 1.000
    docker        required      nearest docker   s 1.000  fit 1.000
    linux         required      nearest linux    s 1.000  fit 1.000
    aws           good_to_have  nearest aws      s 1.000  fit 1.000
  adjacent (2):
    chatgpt       good_to_have  nearest llm      s 0.754  fit 0.754
    claude code   good_to_have  nearest llm      s 0.621  fit 0.621
  missing (0):
```

How to read it:
- **domain:** the LLM placed the job in the agent/LLM bucket. The weights file maps that bucket to
  1.0.
- **have:** the four skills the profile matches exactly. Each fit is then scaled by the profile's
  level for that skill: Strong 1.0, Working 0.9, Familiar 0.75.
- **adjacent:** two good-to-have skills sit near the profile's `llm` skill. Their cosines, 0.754
  and 0.621, fall between the thresholds ADJ 0.55 and HAVE 0.81, so each fit equals its
  similarity.
  - `llm` is a Working skill, so 0.754 becomes 0.679, just under the coverage bar of 0.68.
  - Neither adjacent skill counts as covered.
- **coverage:** 3 required skills (weight 1 each) plus `aws` (good-to-have, weight 0.5) clear the
  bar. That is 3.5 of 4.5, or 0.778.
- **gap:** every skill short of a full match adds a little: the Working and Familiar levels and the
  two partial matches. Times the gap weight 0.25, it takes 0.039 off.

The model only reads the posting. The bucket, the skill matches, the coverage, the gap and the
order of the list are all computed by code.

## What the demo does not show

- **Calibrated ranking.** The weights are placeholders, so the order of this list says nothing
  about calibration quality. The real weights and how they were chosen are in
  [the weights summary](../calibration/reports/weights-v2-summary.md).
- **Scale.** The real crawl reads about 16,000 boards; the demo reads 20.
- **The later stages.** Tailored résumés, the Apply workspace and the desktop app are not part of
  this demo.
