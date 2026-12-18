"""The prompts the app's Profile screen copies: the owner pastes one into the chat that knows the project or the job
and pastes the answer back (#62, #72). Each asks for one entry in the strict format, with the owner's skill names, so
the answer passes ``hiredra.resume.edit.check`` as it is. A test feeds every example below to that check.

A prompt for a new entry holds only skill names from the profile. A prompt that updates an entry also holds that one
entry, as it is saved. Neither holds the header (name, phone, email) or any other entry.
"""

from __future__ import annotations

from hiredra.profile import ProfileSkills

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
- line: Cut each export run from 95 to 12 minutes by comparing a stored checksum per row and writing only the changed rows in batches.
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

_POINTS = """\
- Each "#### short-name" is one point: one thing I built or did. Use lower case and hyphens, each name once.
- A point's status is done, in progress or planned. A planned point has no "line".
"""

_PROJECT = """\
- "dates" is optional and looks like "Feb 2024 - present" or "Feb 2024 - Nov 2024". The project's own status is ongoing or complete.

POINTS
- Write 5 to 9 points. A résumé prints 2 to 4 of them, at most one per slot, so each must make sense on its own.
- slot: scope (what the project is and what came of it), core (the hard technical part), proof (how I know it works:
  evaluation, results) or engineering (reliability, data quality).
- Write 2 or 3 scope points and 2 or 3 core points with different angles, then 1 or 2 for proof and for engineering.
- angle: one word for what the line stresses: impact, skills, numbers, llm, ml, nlp, backend, data, evaluation or reliability.
"""

_JOB = """\
- "titles" is my job title. "dates" looks like "Feb 2024 - present" or "Feb 2024 - Nov 2024".
- "headline" is one sentence on the company; it is printed under its name.

POINTS
- Write 3 to 5 points, the most important first. Every line is printed on every résumé, in this order, so no two may
  be about the same thing.
- The first point says what I own and for whom.
- Keep it safe to publish: no secrets, internal code, customer names or unannounced plans.
"""

_TRUTH = """
TRUTH
- Use only what you know from our work together. If you are not sure of something, leave it out. Never guess a number.
- Every number in "line" must also be in the same point's what, proof or how, written the same way.
- "proof" is a result or a scale: users, data size, speed or cost before and after, accuracy. Never count tests,
  commits or pull requests.
- Never write unfinished work as finished.

THE LINE (the sentence on the résumé)
- One sentence, 15 to 30 words: what I did, the result, and how.
- {tense}
- Start every line with a different verb and don't repeat a number in two lines.
- Use plain words, and name the technology where it did the work.
- No I, my or we. No dashes. No comma before the last "and" or "or" of a list.
- None of these: leveraged, utilized, spearheaded, robust, seamless, innovative, cutting-edge, responsible for, worked on, helped.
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

_TENSE = {
    "project": 'Start with a past-tense verb. For unfinished work, start with "Building".',
    "job": 'Start with a present-tense verb ("Own", "Build") if I still work there, and a past-tense one if not.',
}

_UPDATE = """
UPDATING MY ENTRY (where these rules differ from the ones above, follow these)
- My entry as it is today is at the end. Send back the whole entry with your changes in it, not only the changes.
- Change only what is out of date, wrong or missing: work finished since, new results, a new point for new work.
- Copy everything else exactly, word for word. Don't reword a line that is still true.
- Keep every point and its name, however many there are, and every key, also the ones the example does not have.
- Leave "print", "pin", "order", "tier" and "note" as they are, and don't add them.
- If you know nothing newer than this, send the entry back unchanged.

```
{entry}
```
"""

KINDS = {"project": "Projects", "job": "Experience", "certification": "Certifications"}  # kind -> its section


def prompt(kind: str, skills: ProfileSkills, entry: str | None = None) -> str:
    """The prompt for one new entry, or for an update of ``entry`` (its text). Raises ``KeyError`` for a kind that has
    none."""
    if entry is not None:
        new = prompt(kind, skills).replace(_NEW, "Update its entry in", 1)
        return new + _UPDATE.format(entry=entry)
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
    )
    return _block(subject, example) + _FORMAT + _POINTS + own + truth


def _block(subject: str, example: str) -> str:
    return _START.format(subject=subject, task=_NEW) + f"```\n{example}```\n"
