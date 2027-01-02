# Hiredra architecture

What exists today: sourcing, the filter funnel, LLM skill extraction, the skill graph, and scoring with
calibrated thresholds and weights; packets (a one-page résumé and a cover letter per job); and the desktop
app that runs it all. Form preparation has a first version; outreach and tracking are designed. The
pipeline is Python; the desktop app is TypeScript (Electron + React) and talks to the pipeline through a
local API.

## Stages and data flow

```
boards table ──> Source ──> jobs (fetched) ──> Filter ──> filtered | dropped
                                                  │
                                                  v
                          Extract (LLM) ──> job_skills, domain, legitimacy (extracted)
                                                  │
skill_vocab (graph) <── Graph sync <──────────────┤
        │                                         v
        └──────────── frozen during ──────> Score (CODE) ──> score + features (scored)
                                                  │
                                                  v
                     ranked list, review list ──> Packets ──> [Autofill -> human gate]   (first version)
```

- **One database** (Postgres 17 + pgvector, local) holds everything: jobs and each job's stage, the
  extracted skills, the skill graph with its vectors, board health, runs, cooldowns and daily API usage.
  Files are for config and exports only, never for state.
- **A job's status machine:** `fetched -> filtered -> extracted -> scored -> tailored -> queued ->
  applied -> outcome`, or `dropped` at any point, with the reason. Every change is a `job_events` row,
  so a job's history can be replayed.

## The run in rounds

One button in the app starts the whole run (`hiredra/api/whole.py`). The search goes on in the background; about every
15 minutes a round takes what it has saved through filter, extract, graph sync, describe, score and packets, each
its own process, so the first jobs are listed while the search still reads. One more round and the graph audit follow
the search. Every stage saves as it goes, so a stop loses nothing and the next start goes on from there.

The Run screen lists what the latest run found (New) and every other good job (Earlier), 25 a page, best first
(`hiredra/runlist.py`). The list never moves by itself. A job opened without its résumé and letter goes on a waiting list
in the database (`packet_wants`), with the next five in New; whichever packet process runs takes those first.

## Source

- **Providers.** One small module per job platform: Workday, Greenhouse, Lever, Ashby, Oracle,
  Eightfold, Phenom, SmartRecruiters, iCIMS and about 20 more. Each returns the same `Job` object. JobSpy
  adds Indeed and LinkedIn searches.
- **Boards.** The `boards` table lists what to crawl. Each board has a cadence: daily, or weekly once it
  has had no India or remote job in 3 crawls. It also has a health record: 3 failures in a row rest it,
  for 6 h doubling to at most a week. One clean crawl heals it.
- **The conveyor belt** (`hiredra/sourcing/belt.py`). Every due board's first task is laid out before
  the run: each platform's boards longest first, the platforms interleaved so each starts at minute 0.
  - Big boards are cut into chunks of at most 50 requests. Workday's 2,000-result cap is split by facet
    slices.
  - A free worker takes the first task the rules allow:
    - a platform below its share is served first;
    - a platform held to a rate has at most `at_once` tasks in flight, and every request waits on its
      one pace, set at 60% of the measured refusal rate;
    - a host has at most its HTTP slots (2 by default).
  - Tasks are kept per host, so a full host is skipped in one step.
- **Errors.**
  - Can wait, and the task goes back on the belt after the server's Retry-After or a cooldown, up to 4
    times: a refusal, a time-out, a 5xx, Workday's weekly maintenance page.
  - Can't be done, and the board fails at once: gone (404), needs a login (401), other 4xx, a bug.
- **One writer.** A writer thread does every database write, in order: jobs, board results, cooldowns,
  progress. The dispatcher only hands out tasks, so it never waits on the database.
- **Dedup.** Within a run, then against every stored job, by exact keys only (no fuzzy matching): the
  URL, then company + role. The second only merges copies from different sources in the same countries:
  a false merge would lose a real job. A company's own posting wins over an aggregator's copy.
- **Closing.** A job not listed for 48 hours after a crawl that saw the whole board is soft-closed. It is
  never deleted, and reopens if listed again.

## Filter (no LLM)

1. **Location:** keep India, or remote with nothing excluding India. Unknown is kept, never guessed.
2. **Language:** a description not in English is dropped.
3. **Seniority:** reads the title and the job text: senior title words and level numbers ("III", "3"),
   years asked for, a senior opening heading, and phrases like "lead a team". Keeps fresher to 2-year
   roles, interns and trainees.
4. **Role type:** keyword and alias sets per role bucket (backend, AI agent, LLM, data).
5. **Liveness:** the board is listed again to confirm the job is still open, or the job is flagged
   "unchecked".

The funnel runs before any LLM call, so the LLM reads about 0.1% of what is fetched.

## Extract (the LLM reads)

- One schema-forced call per surviving job (`gemini-3.5-flash-lite`, free tier) returns its skills
  (required or nice-to-have), its domain bucket and a legitimacy flag. Code then grounds every skill in
  the job's text and drops what isn't there.
- When the day's Gemini budget is spent, the same run continues on an NVIDIA-hosted Nemotron model,
  chosen by a measured comparison of 33 models.
- **Quota model:** a per-minute pace, a daily cap with headroom, counters in the database, and a lock so
  two processes never share the budget unknowingly. A daily-quota stop is expected, not an error.

## Graph (bounded skill graph)

- Nodes are skills: the owner's own (`mine`) plus skills seen in real jobs. It is never a full tech
  ontology.
- **One embedded index:** each node's vector (Qwen3-Embedding-0.6B, run locally) is the vector used for
  similarity. There is no separate vector store.
- **Skill names are cleaned** as they arrive: versions and same-spelling variants become aliases, lists
  are split, junk is dropped. Each skill gets a one-line description.
- **Merges** (synonyms) are proposed by code and approved by the human. Vector similarity alone never
  merges two skills.
- **Freeze rule:** scoring holds the graph lock for its whole run, so the graph can't change mid-run.
  Skills new to the graph are scored by a fresh embedding and added between runs.

## Score (code decides)

```
score = w_domain * domain_fit + w_skills * coverage - w_gap * gap_distance
```

- **Per-skill fit:** a job's skill is matched to its nearest owner skill by cosine similarity `s`. At or
  above `HAVE` it counts fully; between `ADJ` and `HAVE` it counts as `s`; below `ADJ` it doesn't count.
- **Thresholds:** `HAVE` and `ADJ` are calibrated by an F1 sweep over hand-labelled skill pairs, scored
  once on a holdout.
- **Weights:** set from the owner's blind ratings of real jobs (pairwise rank agreement over a
  grid of weight combinations, tested by cross-validation), then frozen. Version 2 is in
  `config/weights.yml`: the gap counts every skill short of a full match, averaged per skill, and
  the owner's skill levels (Strong, Working, Familiar) scale each match. It was chosen from six
  versions of the gap and fit rules; see `calibration/reports/weights-v2-summary.md`. Since then the user's
  star ratings keep four of the numbers up to date (every 10 ratings), with the formula itself locked, and
  sort jobs into 1 to 5 stars.
- **The review gate:** a job flagged suspect or ghost by the legitimacy check, or with too few skills,
  goes to a review list, not the ranked list.
- **The apply line** is a quality floor, not a cap: every job above it is worked through in priority
  order.
- Every score stores its features, so a future model can learn the weights from real outcomes.

## Packets

- **The résumé** is chosen by code from lines the owner approved, word for word, and fitted to one page: an editable Word
  file plus a PDF. No model writes a bullet.
- **The cover letter** is written by a model and may only state facts from the profile; a code claim gate checks it.
- **Which jobs:** the 25 best new jobs of a run, best first. A job found closed on its board never gets one.

## The library (Rust)

The search box and the word lists behind Settings (#88, #89): roles with their field and related roles, level
words, senior phrases, résumé wording, places and countries. The folder `library/` holds plain tab-separated files;
every number in them is counted from the jobs by `rust/library` (`build-library`), and the hand-chosen parts are a
short list of candidate level words, the key words phrases are mined around, and `library/sources/wording.tsv`.

- **Roles:** job titles with level words taken out ("Sr. Back-End Engineer" files under "backend engineer"), kept
  when 20 or more jobs use them, written as most jobs write them. A role's field is the field the model gave its
  jobs (5 or more read), or else the field whose skills are closest.
- **Related roles:** roles alike by the skills their jobs ask for (cosine of idf-weighted skill shares, 0.30 or more),
  the skills found by the dictionary tagger, ported to Rust with identical tags (20,000 jobs compared).
- **Level words and senior phrases:** the median years the jobs that use them ask. A phrase is a senior sign only
  when its jobs ask a median of 7 years or more and twice as many of them ask for more than 5 as jobs in general.
- **Search:** an `fst` index of every word start of every name and spelling; 1 to 3 letter texts are answered from a
  table made at load; typos (a swap is one) through tantivy's Levenshtein automata, only when nothing matches as
  typed. Text scans are one Aho-Corasick pass on whole words. Measured on real data (2026-12-29): 2.7 µs a keystroke
  for roles and 5.2 µs for places, 18.8 µs to check a job text for every level word and senior phrase.
- **Link:** a Python module (`hiredra_library`, PyO3), built by maturin when the environment is synced and loaded in
  the same process; `hiredra/library.py` loads the folder once.

## Settings

The user's choices live in one file, `data/settings.yml` (never committed), in the order of the Settings pages. With
no file the starting lists in `config/` are used. The run reads it when it starts (#86, #90, #91, #92, #93).

- **Roles:** the user picks roles from the library; the related ones are ticked under them. They set the title check
  (a title that is a library role is kept when that role was picked; a title that is no library role, when it names a
  picked one: `rust/library/src/titles.rs`, the same cleaning that builds `roles.tsv`), the Indeed and LinkedIn
  searches (up to 8 and 4, picked roles first) and how much each field counts (picked roles' fields fully, ticked
  related ones half). Any of these lists can be changed by hand; a hand list is used until it is reset. A changed
  field weight changes the score stamp, so every job is scored again.
- **Experience:** one of five levels (Student, 0-2, 2-5, 5-8, 8+ years). A job asking more years than the top of the
  level drops. The library's level words and senior phrases carry the median years their jobs ask; a word or phrase
  drops a job when that median is 3 or more years past the top of the level, a phrase only when the job says 2 or more
  of them (one alone dropped many junior jobs that mention topics like "cloud architecture"). The level numbers follow
  the same rule: at 0-2, "Engineer III" and up drop and II is judged by the years. Internships can be turned off for
  Student and 0-2. Words and phrases are found by one Rust matcher (`rust/library/src/words.rs`), which gives the
  same matches as the earlier Python check. Every list can be changed by hand, as on Roles.
- **Location:** remote, hybrid and on-site, each on or off with its own places (countries, or library cities matched
  under any spelling: Bangalore is Bengaluru). A remote job is kept when it names no place or is open to the chosen
  countries (Worldwide: those of the hybrid and on-site places); a job that does not say how it is worked counts as
  on-site; a job with no place, or a place the reader cannot name, is kept. The places also set the one country
  Indeed and LinkedIn search in, and the country boards (`hiredra/sourcing/country_boards.py`): Amazon, Apple and
  Himalayas get one board per country, added or retired when a crawl starts, and YC reads one page per country. The
  Muse answers with a challenge page and stays on India. With no section, the check is today's "India".
- **Résumé:** the limits the résumé obeys (projects, résumés per run, the days an Indeed or LinkedIn job counts), a
  View panel with the approved lines as they print beside the profile editor, and the words every résumé and cover
  letter avoids, in the library's kinds (vague duties, buzzwords, self-praise, overstated seniority, filler) plus the
  fields none of the user's roles name and their own words. The experience and roles answers set the starting ticks.
  Overstated seniority and field words are refused; the rest warn on a profile line and send a cover letter back once
  to be rewritten. The user may add any field word (a library role or their own) or take one off
  (`hiredra/resume/words.py`). With no
  section, today's checks stay: `banned_phrases` refused, the built-in weak words warned.

## Planned stages

- **Autofill:** reads the form, fills only verified facts, leaves a pause list for the human, and may
  click Next but never Submit.
- **The human gate:** batches of 10 in the desktop app's Apply workspace, reviewed and submitted by
  the human.
- **Outreach:** drafts only, held at a send gate.
- **Track and learn:** outcomes, yield per channel, and a learning loop whose changes the human approves.

## Tool choices, one line each

| Tool | Why |
|---|---|
| Python | One language for the pipeline and every agent. |
| Rust (the library) | The search box and text scans in microseconds; the owner's direction for later parts. |
| Electron + React (desktop app) | One workspace to run and approve everything, with a controllable embedded browser. |
| Postgres + pgvector | One store for state and vectors; real locks and transactions. |
| psycopg 3, hand-written SQL | Small, explicit queries; no ORM to learn or fight. |
| Gemini free tier, NVIDIA fallback | Free structured output, with a measured fallback for quota days. |
| Qwen3-Embedding-0.6B, local | Free, no quota, and no network once cached. |
| httpx + tenacity | One shared client for retries, cooldowns and per-host slots. |
| YAML config | Owner-editable settings, loaded strictly: an unknown key is an error. |
| pytest, ruff, gitleaks in CI | Tests on every PR, with and without Postgres, plus a full-history secret scan. |
