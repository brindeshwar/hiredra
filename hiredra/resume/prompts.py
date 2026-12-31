"""The prompts the app's Profile screen copies: the owner pastes one into the chat that knows the project or the job
and pastes the answer back (#62, #72). Each asks for one entry in the strict format, with the owner's skill names, so
the answer passes ``hiredra.resume.edit.check`` as it is. A test feeds every example below to that check.

A prompt for a new entry holds only skill names from the profile. A prompt that updates an entry also holds that one
entry, as it is saved. Neither holds the header (name, phone, email) or any other entry.
"""

from __future__ import annotations

from collections.abc import Sequence

from hiredra.profile import ProfileSkills
from hiredra.resume.library import JOB_LINES, PROJECT_LINES

_NEW = "Write its entry for"
_START = """\
You know {subject} from our chats, files and code. {task} my profile, the one file my résumés are built
from. A program reads your answer, so the format must be exact. I approve every résumé line myself.

Answer with ONE code block and nothing else. This invented example shows the exact format:

"""

PROJECT_EXAMPLE = """\
### Table Exporter
- type: project
- tagline: Nightly export of database tables
- status: complete
- links: github.com/example/table-exporter
- stack: Python, PostgreSQL

#### overview
- what: Built a tool that copies an online shop's tables into a reporting database every night
- proof: 250 tables copied every night; reports are ready at 7:00 instead of noon
- how: A Python service that reads from and writes to PostgreSQL
- skills: python, postgresql
- status: done
- slot: scope
- angle: impact
- line: Built a nightly Python export of 250 shop tables into a PostgreSQL reporting database, so daily reports are ready at 7:00 instead of noon.

#### changed-rows
- what: Copied only the rows that changed since the last run
- proof: A run takes 12 minutes instead of 95
- how: Compares a stored checksum per row and writes in batches
- skills: python, sql
- status: done
- slot: core
- angle: data
- covers: restart
- line: Cut each export run from 95 to 12 minutes by writing only the changed rows, in batches that continue where a stopped run ended.

#### restart
- what: Made a stopped run continue from its last finished batch
- how: Saves the number of the last finished batch in PostgreSQL
- skills: python, postgresql
- status: done
"""

JOB_EXAMPLE = """\
### Example Labs
- type: job
- titles: Software Engineer
- dates: Feb 2024 - present
- place: Lisbon, full-time
- team: 6 engineers and a product manager
- headline: Scheduling software for small clinics.
- about: Sells scheduling software to small clinics. My part is the booking service
- stack: Python, FastAPI, PostgreSQL

#### booking-service
- what: Own the booking service, from design to release
- proof: Handles the bookings of 30 clinics
- how: A FastAPI service on PostgreSQL that locks a slot while it is being booked
- skills: python, fastapi, postgresql
- status: done
- line: Own the booking service used by 30 clinics, a FastAPI and PostgreSQL system that locks each slot while a patient is booking it.

#### reminders
- what: Build the reminders patients get before a visit
- proof: Sent 24 hours before each visit
- how: A scheduled Python job that reads the next day's bookings
- skills: python, sql
- status: in progress
- covers: reminder-settings
- line: Building visit reminders in Python that reach patients 24 hours ahead, with a setting for each clinic to choose its own wording.

#### reminder-settings
- what: Let each clinic choose the wording of its reminders
- how: A settings table in PostgreSQL and two FastAPI endpoints
- skills: fastapi, postgresql
- status: done
"""

CERTIFICATION_EXAMPLE = """\
### Example Cloud Practitioner
- type: certification
- issuer: Example Org
- date: Mar 2025
- link: https://www.credly.com/badges/example
"""

_FORMAT = """
FORMAT
- "### " and the name once, then "- key: value" lines. Each value stays on one line, however long.
- Use only the keys in the example. Leave a key out if you don't know its value; never leave it empty.
- No other headings, bold, tables, comments or text.
"""

_POINTS = """
POINTS (the facts; these are never printed)
- Each "#### short-name" is one point: one thing I built or did, with its facts. Use lower case and hyphens, each name once.
- Write a point for every real piece of work, small ones too.
- A point's status is done, in progress or planned. A planned point has no "line".

RESUME LINES (the only sentences that are printed)
- Give a "line" to at most {limit} points. Together these lines must tell all the important work.
- One line can tell several points. Put it on the main one and name the others in "covers", like the example. Name a
  point there only if the line really speaks of it.
- Merge small work into a bigger line. If something must be left out, leave out what matters least.
- In "skills" of a point with a line, list every skill that line shows.
"""

_PROJECT = """\
- The project's "dates" are optional and look like "Feb 2024 - present" or "Feb 2024 - Nov 2024". Its own status is ongoing or complete.
- A résumé prints 2 to 4 of the lines, at most one per slot, chosen for the job it is sent to.
- slot: scope (what the project is and what came of it), core (the hard technical part), proof (how I know it works:
  evaluation, results) or engineering (reliability, data quality). Only a point with a line needs a slot and an angle.
- The scope line is always printed, so on its own it must tell the whole project and its result.
- Write one scope line first, then core, proof and engineering. Two lines in one slot are alternatives with different angles.
- angle: one word for what the line stresses: impact, skills, numbers, llm, ml, nlp, backend, data, evaluation or reliability.
"""

_JOB = """\
- "titles" is my job title. "dates" looks like "Feb 2024 - present" or "Feb 2024 - Nov 2024".
- "headline" is one sentence on the company; it is printed under its name.
- Every line is printed on every résumé, in this order, so no two may be about the same thing.
- The first line tells the whole job: what I build or own, and for whom. Each other line takes one part of it.
- Keep it safe to publish: no secrets, internal code, customer names or unannounced plans.
"""

_TRUTH = """
TRUTH
- Use only what you know from our work together. If you are not sure of something, leave it out. Never guess a number.
- Every number in "line" must also be in the what, proof or how of its point or of a point it covers, written the same way.
- "proof" is a result or a scale: users, data size, speed or cost before and after, accuracy. Never count tests,
  commits or pull requests.
- Never write unfinished work as finished, also when a line covers it.

THE LINE (the sentence on the résumé)
- One sentence, 15 to 30 words: what I did, the result, and how.
- {tense}
- Start every line with a different verb and don't repeat a number in two lines.
- Use plain words, and name the technology where it did the work.
- No I, my or we. No dashes. No comma before the last "and" or "or" of a list.
- None of these: {avoid}.
- Describe what I built, never a bug or a mistake of mine.

SKILLS
- In "skills", use these names exactly as written. A line may name any of them:
{claimable}
- These may be in "skills" but never in a line:
{familiar}
- If the work really used an important skill that is in neither list, add it in lower case with hyphens (like
  message-queues). I decide what to do with it.

Never include a phone number, an email address, a password or a key.
"""

TODAY_AVOID = ("leveraged", "utilized", "spearheaded", "robust", "seamless", "innovative", "cutting-edge",
               "responsible for", "worked on", "helped")  # fmt: skip

_TENSE = {
    "project": 'Start with a past-tense verb. For unfinished work, start with "Building".',
    "job": 'Start with a present-tense verb ("Own", "Build") if I still work there, and a past-tense one if not.',
}

_UPDATE = """
UPDATING MY ENTRY (where these rules differ from the ones above, follow these)
- My entry as it is today is at the end. Send back the whole entry with your changes in it, not only the changes.
- Facts: change only what is out of date, wrong or missing, and add a point for each new piece of work. Copy every other
  fact word for word. Keep every point and its name.
- Lines: write the set again, so that at most {limit} lines tell the work of all the points:
  1. Put all points with finished or ongoing work into at most {limit} groups that belong together, old and new work alike.
  2. For each group write one line on its main point that tells the group's work, and name the group's other points in "covers".
  3. Give no other point a "line". Leave a point out of every group only if it is too small to matter beside the rest.
  Reuse the words of today's lines where they still fit, but don't only repeat them while important work is untold.
- Keep every other key, also the ones the example does not have. Leave "max-lines", "pin", "order", "tier", "achievement" and "note" as they are.

{today}

My entry, without its lines:

```
{entry}
```
"""

_UPDATE_PLAIN = """
My entry as it is today is below. Change only what is out of date or wrong, and send the whole entry back.

```
{entry}
```
"""

KINDS = {"project": "Projects", "job": "Experience", "certification": "Certifications"}  # kind -> its section


def _today(lines: Sequence[tuple[str, str]], untold: Sequence[str]) -> str:
    """Today's lines, apart from the entry: a model that gets them inside it copies them and merges nothing (#73)."""
    out = ["The lines printed today:", *(f'- {point}: "{line}"' for point, line in lines)] if lines else [
        "No line is printed today."]  # fmt: skip
    return "\n".join([*out, *([f"No line printed today tells these points: {', '.join(untold)}."] if untold else [])])


def prompt(
    kind: str,
    skills: ProfileSkills,
    entry: str | None = None,
    limit: int | None = None,
    lines: Sequence[tuple[str, str]] = (),
    untold: Sequence[str] = (),
    avoid: Sequence[str] = (),
) -> str:
    """The prompt for one new entry, or for an update of ``entry``: its text without its lines, at most ``limit`` of
    them, the ``lines`` printed today and the points they leave ``untold`` (``hiredra.resume.edit.for_update``).
    ``avoid``: the Résumé page's words (#93); none gives today's list. Raises ``KeyError`` for a kind that has none."""
    limit = limit or (JOB_LINES if kind == "job" else PROJECT_LINES)
    if entry is not None:
        new = prompt(kind, skills, limit=limit, avoid=avoid).replace(_NEW, "Update its entry in", 1)
        if kind == "certification":
            return new + _UPDATE_PLAIN.format(entry=entry)
        return new + _UPDATE.format(entry=entry, limit=limit, today=_today(lines, untold))
    if kind == "certification":
        rules = '- "date" is the month and year, like "Mar 2025". "link" is the public page that proves it.\n- If you are not sure of something, leave it out. Never guess.\n'  # fmt: skip
        return _block("this certificate of mine", CERTIFICATION_EXAMPLE) + _FORMAT + rules
    subject, example, own = {
        "project": ("this project", PROJECT_EXAMPLE, _PROJECT),
        "job": ("my work at this company", JOB_EXAMPLE, _JOB),
    }[kind]
    truth = _TRUTH.format(
        tense=_TENSE[kind],
        claimable=", ".join([*skills.tiers["strong"], *skills.tiers["working"]]),
        familiar=", ".join(skills.tiers["familiar"]),
        avoid=", ".join(avoid or TODAY_AVOID),
    )
    return _block(subject, example) + _FORMAT + _POINTS.format(limit=limit) + own + truth


def _block(subject: str, example: str) -> str:
    return _START.format(subject=subject, task=_NEW) + f"```\n{example}```\n"
