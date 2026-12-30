"""Sub-slice 2b: filter funnel (build step 2b, docs/scoring.md sec 1).

Location eligibility, then language, then the seniority gate, then role-type
filter, then liveness. Location runs first -- on a global intake it removes the largest
share, and CLAUDE.md sec 3.5 says filter hard and early. ``run_funnel`` reads
jobs at status='fetched'; survivors of the three text stages advance to
'filtered', failures move to 'dropped' with the killing stage recorded in
status_detail. Code only -- no LLM call anywhere here.

Liveness is a separate pass and a separate module (``hiredra.liveness``), run
after ``run_funnel`` over status='filtered' -- not folded into the per-job
loop above, since it needs to see the whole survivor set to group jobs by
board before fetching (one fetch per company, not one per job). It's also the
only 2b stage with a network cost, hence last and separate: ``run_funnel``
itself stays pure CPU with no sourcing/http imports.

    python -m hiredra.filter [--db <database URL>] [--config config/filters.yml]
"""

from __future__ import annotations

import argparse
import math
import re
import sys
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path

import hiredra_library
import yaml

from hiredra.liveness import JUST_LISTED, check_liveness
from hiredra.location import Places, eligibility, parse, place_eligibility
from hiredra.storage import (
    add_note,
    connect,
    init_db,
    next_jobs,
    set_status,
    set_years_required,
)

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "filters.yml"


@dataclass(frozen=True)
class FilterConfig:
    allow: tuple[str, ...]
    block: tuple[str, ...]
    off_bucket: tuple[str, ...]  # dropped like block, unless an off_bucket_exempt term is also in the title
    off_bucket_exempt: tuple[str, ...]
    senior_title_terms: tuple[str, ...]
    anti_signal_phrases: tuple[str, ...]
    max_years: int | None  # None: no years check (the Experience level 8+)
    location_eligible_for: str
    english_only: bool = True
    heading_senior_terms: tuple[str, ...] = ()
    senior_title_level: int | None = None  # drop "Software Engineer 3" / "SDE - L4" from this level up
    roles: tuple[str, ...] = ()  # the Roles setting (#90): when set, the title check is by role, not by the word lists
    phrases_needed: int = 1  # a job drops when it says this many anti-signal phrases (the Experience setting, #91)
    places: Places | None = None  # the Location setting (#92): when set, used instead of ``location_eligible_for``


def load_filter_config(path: Path | str = DEFAULT_CONFIG_PATH) -> FilterConfig:
    """The filter's lists from ``path``, with the user's settings over them (``hiredra/settings.py``): for Roles the
    title lists changed by hand, or the picked roles; for Experience the lists changed by hand, or what the level
    sets; for Location the user's places. Where none is set, the lists in ``path`` stand."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    location = data.get("location") or {}
    language = data.get("language") or {}
    config = FilterConfig(
        allow=tuple(data.get("allow") or ()),
        block=tuple(data.get("block") or ()),
        off_bucket=tuple(data.get("off_bucket") or ()),
        off_bucket_exempt=tuple(data.get("off_bucket_exempt") or ()),
        senior_title_terms=tuple(data.get("senior_title_terms") or ()),
        anti_signal_phrases=tuple(data.get("anti_signal_phrases") or ()),
        max_years=int(data.get("max_years", 2)),
        location_eligible_for=str(location.get("eligible_for", "India")),
        english_only=bool(language.get("english_only", True)),
        heading_senior_terms=tuple(data.get("heading_senior_terms") or ()),
        senior_title_level=data.get("senior_title_level"),
    )
    from hiredra import settings

    r = settings.load_roles()
    source, titles = settings.in_use(r)["titles"]
    if source == "hand":
        config = replace(
            config,
            allow=tuple(titles["keep"]),
            block=tuple(titles["drop"]),
            off_bucket=tuple(titles["off_field"]),
            off_bucket_exempt=tuple(titles["off_field_unless"]),
        )
    elif source == "roles":
        config = replace(config, roles=r.wanted)
    config = _with_experience(config, settings.experience_in_use(settings.load_experience()))
    loc = settings.load_location()
    if loc.given:
        config = replace(config, places=places_rule(loc), english_only=loc.english_only)
    return config


def places_rule(loc) -> Places:
    """The Location setting as the check reads it (``hiredra.location.Places``)."""
    from hiredra.settings import country_code

    def place(p: str) -> tuple[str | None, str]:
        city, _, country = p.rpartition(", ")
        return (city or None, country_code(country) or "")

    remote_to = loc.place_countries() if loc.worldwide else loc.countries
    return Places(
        remote=loc.remote,
        remote_to=frozenset(c for c in (country_code(n) for n in remote_to) if c),
        hybrid=loc.hybrid,
        hybrid_places=tuple(place(p) for p in loc.hybrid_places),
        onsite=loc.onsite,
        onsite_places=tuple(place(p) for p in loc.onsite_places),
    )


def _with_experience(config: FilterConfig, use: dict) -> FilterConfig:
    """The Experience setting over the lists: each one changed by hand, or set by the level; "start" keeps the file's."""
    from hiredra.settings import NUMBERS

    set_ = {k: v for k, (source, v) in use.items() if source != "start"}
    changes: dict = {}
    if "years" in set_:
        changes["max_years"] = set_["years"]
    if "title_words" in set_:
        changes["senior_title_terms"] = tuple(set_["title_words"])
    if "opening_words" in set_:
        changes["heading_senior_terms"] = tuple(set_["opening_words"])
    if "phrases" in set_:
        changes["anti_signal_phrases"] = tuple(set_["phrases"])
    if "phrases_needed" in set_:
        changes["phrases_needed"] = set_["phrases_needed"]
    if "numbers_from" in set_:
        n = set_["numbers_from"]
        changes["senior_title_level"] = n
        if n is not None:  # "Engineer III" is read as a word, "Engineer 3" as a level number
            terms = changes.get("senior_title_terms", config.senior_title_terms)
            changes["senior_title_terms"] = terms + tuple(w for k, w in NUMBERS.items() if k >= n and w not in terms)
    return replace(config, **changes) if changes else config


def _contains_term(text: str, term: str) -> bool:
    """Whole-phrase, case-insensitive membership.

    Not a bare substring: uses non-word lookaround (not \\b) so a term ending
    in punctuation (e.g. "sr.") still requires a real boundary on both sides.
    This is what keeps "forward deployed engineer" from also matching
    "forward deployed engineering", and "agent" from matching "agentic"
    (which stays its own separate term).
    """
    pattern = r"(?<!\w)" + re.escape(term) + r"(?!\w)"
    return re.search(pattern, text, re.IGNORECASE) is not None


@lru_cache(maxsize=64)
def _words(terms: tuple[str, ...]) -> hiredra_library.Words:
    return hiredra_library.Words(list(terms))


def all_hits(text: str | None, terms: tuple[str, ...]) -> list[str]:
    """Every term in `terms` found in `text` as a whole phrase, case ignored, in list order. Found in Rust (#89,
    #91), with the same result as `_contains_term` on each (compared on every job, 2026-12-30)."""
    return _words(tuple(terms)).hits(text or "") if terms else []


def title_hits(title: str | None, terms: tuple[str, ...]) -> str | None:
    """First term in `terms` that appears in `title` as a whole phrase, else None."""
    hits = all_hits(title, terms)
    return hits[0] if hits else None


# Neutralized before generic senior-term matching so a bare "staff" term
# catches "Staff Engineer" without also catching this generic AI-lab IC title.
_MTS_RE = re.compile(r"\bmember of (?:the )?technical staff\b|\bmts\b", re.IGNORECASE)

# A role word followed by an Arabic level number: "Software Development Engineer 3", "Software Engineer 4",
# "Machine Learning Engineer - L3". Roman "III" / "IV" are senior_title_terms already. Not a year range
# ("Engineer 3-5"), and not a support tier ("Software Engineer - L3 Support").
_TITLE_LEVEL_RE = re.compile(
    r"\b(?:engineer|developer|scientist|analyst|sde|associate|programmer)\s*(?:[-–]\s*)?l?([1-9])(?![\w.+\-–])"
    r"(?!\s+support)",
    re.IGNORECASE,
)


def title_level(title: str | None) -> int | None:
    """The highest Arabic level number a role word carries in ``title``, else None."""
    levels = [int(m.group(1)) for m in _TITLE_LEVEL_RE.finditer(title or "")]
    return max(levels) if levels else None


def has_senior_title_term(title: str | None, terms: tuple[str, ...]) -> str | None:
    """Same as title_hits, but neutralizes "Member of Technical Staff" / "MTS"
    first, so that title's seniority is decided by the years regex and the
    anti-signal phrases, not by the bare "staff" term."""
    working = _MTS_RE.sub(" ", title or "")
    return title_hits(working, terms)


def has_anti_signal_phrase(text: str | None, phrases: tuple[str, ...]) -> str | None:
    """First phrase in `phrases` found in `text`, else None."""
    return title_hits(text, phrases)


@dataclass(frozen=True)
class LocationResult:
    keep: bool
    reason: (
        str | None
    )  # drop reason if not keep; "unknown" if kept with no location signal; None if kept on a definite match
    note: str | None = (
        None  # a job_events note to record regardless of keep/drop (e.g. onsite/hybrid with no stated place)
    )


def passes_location(
    title: str | None, location: str | None, description: str | None, config: FilterConfig
) -> LocationResult:
    """Is this job workable from ``config.places`` (the Location setting), else ``config.location_eligible_for``?

    A job with no location signal at all (``eligibility`` returns ``None``) is
    KEPT, not dropped -- same "never guess" posture as the seniority gate's
    unknown years. Callers can tell the two keep cases apart via `reason`:
    ``"unknown"`` (no signal, kept by default) vs ``None`` (a definite match).

    Every "unknown" keep gets a `job_events` note, so a later consumer (e.g.
    the discovery harvest's confirmed-vs-unknown-only company tagging) can
    tell a definite match from a kept-by-default one without re-deriving the
    decision. A specific unknown shape -- the posting says "Hybrid"/
    "In-Office" (so we know it's NOT remote) but names no city or country at
    all -- gets its own more specific note: the owner wants these retained
    and distinguishable, not lost or silently folded into the ordinary
    "unknown" bucket.
    """
    if config.places is not None:
        ok, reason = place_eligibility(config.places, location, description or "", title or "")
    else:
        ok, reason = eligibility(config.location_eligible_for, location, description or "", title or "")
    note = None
    if ok is None:
        parsed = parse(location or "", description or "", title or "")
        # Checking countries only (not cities too): parse()'s city fallback
        # can catch the arrangement word itself as a fake placeholder "city"
        # (e.g. "In-Office" -> cities=["In-Office"]), which would otherwise
        # hide a genuinely place-less posting from this flag.
        if parsed["remote"] in ("onsite", "hybrid") and not parsed["countries"]:
            note = f"location: {parsed['remote']}, place unknown"
        else:
            note = "location: unknown"
        return LocationResult(True, "unknown", note)
    if ok is False:
        return LocationResult(False, reason)
    return LocationResult(True, None)


# Language: common words of English against those of the European languages seen in the pool (French, German,
# Italian, Spanish, Portuguese). Words that are also English ("a", "as", "per", "die" ...) are left out of the
# foreign list. Chinese, Japanese and Korean are read from the script instead.
_ENGLISH_WORDS = frozenset(
    [
        "the",
        "and",
        "to",
        "of",
        "in",
        "for",
        "with",
        "you",
        "we",
        "our",
        "is",
        "are",
        "on",
        "be",
        "will",
        "your",
        "this",
        "that",
        "or",
        "an",
        "by",
        "at",
        "from",
        "have",
        "it",
        "experience",
        "team",
        "work",
        "skills",
        "ability",
        "years",
        "role",
        "about",
        "who",
        "what",
        "can",
        "including",
        "more",
        "not",
        "all",
        "their",
        "they",
    ]
)
_FOREIGN_WORDS = frozenset(
    [
        "le",
        "la",
        "les",
        "des",
        "du",
        "et",
        "est",
        "une",
        "un",
        "pour",
        "dans",
        "nous",
        "vous",
        "avec",
        "sur",
        "au",
        "aux",
        "par",
        "qui",
        "que",
        "votre",
        "notre",
        "ses",
        "sont",
        "être",
        "der",
        "die",
        "und",
        "das",
        "mit",
        "für",
        "sie",
        "wir",
        "ist",
        "ein",
        "eine",
        "zu",
        "den",
        "von",
        "auf",
        "im",
        "ihre",
        "unsere",
        "bei",
        "auch",
        "oder",
        "nicht",
        "werden",
        "dich",
        "du",
        "il",
        "di",
        "che",
        "con",
        "una",
        "della",
        "del",
        "nel",
        "gli",
        "siamo",
        "sei",
        "sono",
        "alla",
        "delle",
        "el",
        "los",
        "las",
        "para",
        "por",
        "es",
        "su",
        "nuestro",
        "somos",
        "tu",
        "sus",
        "como",
        "os",
        "da",
        "do",
        "das",
        "dos",
        "com",
        "uma",
        "você",
        "são",
        "seu",
        "sua",
    ]
)
_WORD_RE = re.compile(r"[^\W\d_]+")
_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")


def is_english(text: str | None) -> bool | None:
    """Is this description mainly English? None when there is no text to judge (kept, never guessed).

    Mainly Chinese/Japanese/Korean script (over 30% of its letters) is not English. Otherwise it is English
    unless the foreign common words outnumber the English ones: a bilingual posting with as much English is kept,
    and an English posting written as bare bullet lists (few common words of any language) is kept too.
    """
    if not text or not text.strip():
        return None
    letters = sum(ch.isalpha() for ch in text)
    if letters and len(_CJK_RE.findall(text)) / letters > 0.3:
        return False
    words = [w.lower() for w in _WORD_RE.findall(text)]
    english = sum(w in _ENGLISH_WORDS for w in words)
    foreign = sum(w in _FOREIGN_WORDS for w in words)
    return foreign <= english


def senior_heading(description: str | None, terms: tuple[str, ...]) -> str | None:
    """The senior word in the description's opening heading, if that line is a short title naming one level."""
    first = next((ln.strip(" *#_\t") for ln in (description or "").splitlines() if ln.strip(" *#_\t")), "")
    if not first or len(first) > 90 or "/" in first:
        return None
    return title_hits(first, terms)


@dataclass(frozen=True)
class SeniorityResult:
    keep: bool
    years: int | None
    reason: str | None  # None iff keep


# "N years" / "N+ yrs" / "N-M years" -- takes the max of every match, per job. A range counts by its lower
# end ("2-5 years" is open to 2). Decimals are read whole and rounded up: "1.5+ years" -> 2 (it was read as
# "5+ years"), "2.5 years" -> 3, and "5.1-7 years" -> 6 (it was read as "1-7").
# A range may be written with a hyphen, an en dash, an em dash or "to", and its upper end may carry a "+"
# ("0–3 years", "2 to 5 years", "2-12+ years"). Only the hyphen was read before 2026-10-29: the others fell
# back to the upper number alone, so a "Junior ... 0–3 years" posting was dropped as needing 3 (freehire
# comparison, step 7: 414 of the 20,772 location-eligible jobs were dropped this way).
_YEARS_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*\+?\s*(?:(?:-|–|—|to)\s*\d+(?:\.\d+)?\s*\+?\s*)?(?:years?|yrs?)\b",  # \b: not "yearly"
    re.IGNORECASE,
)

# JobSpy (Indeed/LinkedIn) text is markdown-escaped: "4\+ years", "\- mentor". The escapes are
# removed before the gate reads the body, or "4\+ years" never matches (found in M0.5: 25 of 60
# LinkedIn survivors were 3-15-year roles). Same set as hiredra.extraction's preprocess, plus
# '+'; copied, not imported, so the funnel stays free of the LLM stack.
_MD_ESCAPE_RE = re.compile(r"\\([-.()#*_\[\]!+])")


def unescape_markdown(text: str | None) -> str | None:
    return _MD_ESCAPE_RE.sub(r"\1", text) if text else text


# Indian-market boilerplate: "Educational Qualification: 15 years full time
# education" means "has a bachelor's degree," not 15 years of work experience.
# A years match is excluded when "educational qualification" precedes it or
# "full time education" follows it, each within a short window -- checked
# directionally (not one wide window centered on the match) so a genuine
# "N years of experience" match earlier in the same posting (e.g. "Minimum 3
# Year(s) Of Experience Is Required ... Educational Qualification: 15 years
# full time education") isn't also caught by the boilerplate a few dozen
# characters downstream. This is deliberately narrow (two specific phrases),
# not general experience-context anchoring (deferred to calibration).
_EDU_QUALIFICATION_RE = re.compile(r"educational qualification", re.IGNORECASE)
_FULL_TIME_EDUCATION_RE = re.compile(r"full[- ]?time education", re.IGNORECASE)
_EDUCATION_WINDOW = 45


# Years figures that are not a requirement on the candidate (2026-10-26). Taking the max of every
# "N years" let company history decide the gate: "over 20 years of game development expertise" dropped
# a 2027 new-grad role. Compared with freehire's internal/job/jobfacts (MIT), which strips age phrases
# and caps believable experience at 25 (vocab.MaxExperienceYears); company history, business age and
# time spans were added from our own drops (5,163 "requires Ny" drops, 1,502 with no "experience" near the
# deciding figure). Exclusions only REMOVE figures, so the result can only fall: a job can move from
# dropped to kept, never the other way. Anything not excluded counts exactly as before.
_MAX_BELIEVABLE_YEARS = 25
_AGE_AFTER_RE = re.compile(r"^\s*(?:of\s+age|old)\b", re.I)
_AGE_BEFORE_RE = re.compile(r"\b(?:age|aged)\b[^.\n]{0,30}$", re.I)
_SPAN_BEFORE_RE = re.compile(r"(?<!\bat\s)\b(?:past|last|previous|next)\s*$", re.I)  # not "at last 8 years" (typo)
_EXPERIENCE_AFTER_RE = re.compile(r"^\s*(?:of\s+)?(?:[\w-]+\s+){0,3}experience\b", re.I)
_SPAN_AFTER_RE = re.compile(r"^\s*ago\b", re.I)
_BUSINESS_AFTER_RE = re.compile(
    # "in business" only as a finished phrase: "3-7 years in business operations" / "business intelligence" are
    # requirements. Not "of operation"/"of growth" either: candidate phrasing ("2-6 years of operation of ...").
    r"^\s*(?:in\s+business\s*(?:$|[,:)!]|\b(?:and|since|with|for|across)\b)|of\s+(?:history|heritage|legacy)\b)",
    re.I,
)
_HISTORY_LEAD_RE = re.compile(
    r"\b(?:for|over|nearly|almost|more\s+than|spanning|celebrating|since|across)\s+"
    r"(?:(?:over|nearly|almost|more\s+than|the\s+(?:past|last))\s+)?$",
    re.I,
)
_COMPANY_CUE_RE = re.compile(
    r"\b(?:we|we've|we’ve|our|us|company|firm|organi[sz]ation|has\s+been|have\s+been|founded|history|heritage|"
    r"legacy|leader|serving|served|trusted|helped|built|building|delivered|providing|provided)\b",
    re.I,
)
_CANDIDATE_CUE_RE = re.compile(
    r"\b(?:you|your|candidates?|applicants?|required|requirements?|minimum|at\s+least|must|should|need|"
    r"qualifications?)\b",
    re.I,
)
_CLAUSE_BREAK_RE = re.compile(r"[.!?;\n•]")
# Two more from Keka postings (2026-11-01). A company's size listed beside its years is its history even when worded
# "of experience": "With 13+ years of experience, 350+ professionals, and 400+ agency partners" dropped an
# "Associate AI Engineer" asking 1-2 years. And a service agreement's length is no experience: "Agreement Period:
# 3 Years from the date of joining" dropped a "Full Stack Developer (Fresher)".
_SCALE_AFTER_RE = re.compile(
    r"\b\d[\d,]*\+?\s+(?:[\w-]+\s+)?(?:professionals|employees|people|experts|specialists|engineers|developers|"
    r"team\s+members|clients|customers|partners|projects|countries|offices|brands|businesses|companies|agencies)\b",
    re.I,
)
_WITH_LEAD_RE = re.compile(r"\bwith\s+(?:over\s+|nearly\s+|almost\s+|more\s+than\s+)?$", re.I)
_AGREEMENT_BEFORE_RE = re.compile(
    r"\b(?:agreement|bond|lock[- ]?in|service\s+(?:period|commitment)|commitment\s+period|"
    r"contract\s+(?:period|duration|term|length))\b[^.\n]{0,25}$",
    re.I,
)
_JOINING_AFTER_RE = re.compile(r"^\s*(?:from|after|of)\s+(?:the\s+)?(?:date\s+of\s+)?joining\b", re.I)


def _clause_around(text: str, start: int, end: int) -> tuple[str, str]:
    """The clause containing text[start:end], split into (before the match, after it)."""
    left = max((m.end() for m in _CLAUSE_BREAK_RE.finditer(text, 0, start)), default=0)
    nxt = _CLAUSE_BREAK_RE.search(text, end)
    right = nxt.start() if nxt else len(text)
    return text[left:start], text[end:right]


def _not_a_requirement(text: str, m: re.Match) -> bool:
    """Is this "N years" figure about something other than the candidate's experience?"""
    before, after = _clause_around(text, m.start(), m.end())
    clause = before + m.group(0) + after
    company = _HISTORY_LEAD_RE.search(before) or _WITH_LEAD_RE.search(before) or _COMPANY_CUE_RE.search(clause)
    if _SCALE_AFTER_RE.search(after) and company and not _CANDIDATE_CUE_RE.search(clause):
        return True  # "With 13+ years of experience, 350+ professionals, ..."; not "5+ years ... leading 10+ engineers"
    if _EXPERIENCE_AFTER_RE.search(after):
        return False  # otherwise "N years (of relevant) experience" always counts, whatever precedes it
    if _AGREEMENT_BEFORE_RE.search(before) or _JOINING_AFTER_RE.search(after):
        return True  # "Agreement Period: 3 Years from the date of joining", "a service bond of 2 years"
    if _AGE_AFTER_RE.search(after) or _AGE_BEFORE_RE.search(before):
        return True  # "18+ years old", "at least 18 years of age", "Age has to be 18+ years"
    if _SPAN_BEFORE_RE.search(before) or _SPAN_AFTER_RE.search(after):
        return True  # "in the past 25 years", "10 years ago"
    if _BUSINESS_AFTER_RE.search(after):
        return True  # "100 years in business", "50 years of history"
    return bool(
        _HISTORY_LEAD_RE.search(before) and _COMPANY_CUE_RE.search(clause) and not _CANDIDATE_CUE_RE.search(clause)
    )  # "For nearly 20 years, we've built ...", "for over 40 years, X has helped ..."


def extract_max_years(text: str | None) -> int | None:
    """Max of every 'N years'/'N+ yrs' figure in `text` that states the candidate's experience, or None.

    None means unknown -- never a stand-in for zero (docs/repos.md sec 6). Excluded: figures near
    "educational qualification" / "full time education" ("Educational Qualification: 15 years full time
    education" is a bachelor's degree), age phrases, time spans, company history and size, business age, service
    agreements (see ``_not_a_requirement``), and anything above ``_MAX_BELIEVABLE_YEARS``.
    """
    if not text:
        return None
    matches = []
    for m in _YEARS_RE.finditer(text):
        before = text[max(0, m.start() - _EDUCATION_WINDOW) : m.start()]
        after = text[m.end() : m.end() + _EDUCATION_WINDOW]
        if _EDU_QUALIFICATION_RE.search(before) or _FULL_TIME_EDUCATION_RE.search(after):
            continue
        years = math.ceil(float(m.group(1)))
        if years > _MAX_BELIEVABLE_YEARS or _not_a_requirement(text, m):
            continue
        matches.append(years)
    return max(matches) if matches else None


def passes_seniority_gate(title: str | None, description: str | None, config: FilterConfig) -> SeniorityResult:
    """Gate only -- not a score term. `years` is always populated when
    extractable, even when a title term or anti-signal phrase is what
    actually drops the job."""
    description = unescape_markdown(description)
    # A title can state the years itself ("Generative AI Engineer (6-10 Years)") when the description does not.
    found = [y for y in (extract_max_years(description), extract_max_years(title)) if y is not None]
    years = max(found) if found else None

    term = has_senior_title_term(title, config.senior_title_terms)
    if term:
        return SeniorityResult(False, years, f"title term '{term}'")

    level = title_level(title)
    if config.senior_title_level is not None and level is not None and level >= config.senior_title_level:
        return SeniorityResult(False, years, f"title level {level}")

    heading = senior_heading(description, config.heading_senior_terms)
    if heading:
        return SeniorityResult(False, years, f"description heading term '{heading}'")

    # One phrase is enough: any found (as before #91). More: phrases said separately, a phrase inside a longer one counting once.
    if config.phrases_needed == 1:
        phrases = all_hits(description, config.anti_signal_phrases)
    else:
        phrases = _words(config.anti_signal_phrases).distinct(description or "") if config.anti_signal_phrases else []
    if len(phrases) >= config.phrases_needed:
        said = ", ".join(f"'{p}'" for p in phrases[: config.phrases_needed])
        return SeniorityResult(False, years, f"anti-signal phrase{'s' if config.phrases_needed > 1 else ''} {said}")

    if years is not None and config.max_years is not None and years > config.max_years:
        return SeniorityResult(False, years, f"requires {years}y (max {config.max_years})")

    return SeniorityResult(True, years, None)


@dataclass(frozen=True)
class RoleTypeResult:
    keep: bool
    reason: str | None


@lru_cache(maxsize=4)
def _role_match(roles: tuple[str, ...]):
    from hiredra.library import load

    return load().roles(list(roles))


def passes_role_type(title: str | None, config: FilterConfig) -> RoleTypeResult:
    """Title only, no JD-body fallback. With picked roles (``config.roles``), a title that is a library role is kept
    when that role was picked, and a title that is no library role when it names a picked one. Otherwise the word
    lists: BLOCK wins if a title hits both. An OFF-BUCKET term (frontend, QA, ...)
    drops the title too, unless it also names backend or full stack (``off_bucket_exempt``)."""
    if config.roles:
        keep, how, role = _role_match(config.roles).judge(title or "")
        if keep:
            return RoleTypeResult(True, None)
        return RoleTypeResult(False, f"role '{role}' not picked" if how == "not picked" else "names no picked role")
    block_term = title_hits(title, config.block)
    if block_term:
        return RoleTypeResult(False, f"block term '{block_term}'")
    off_term = title_hits(title, config.off_bucket)
    if off_term and not title_hits(title, config.off_bucket_exempt):
        return RoleTypeResult(False, f"off-bucket term '{off_term}'")
    allow_term = title_hits(title, config.allow)
    if allow_term:
        return RoleTypeResult(True, None)
    return RoleTypeResult(False, "no allow term matched")


@dataclass
class FunnelStats:
    seen: int = 0
    dropped_duplicate: int = 0  # another copy of a role already stored (D6.3): never judged twice
    dropped_location: int = 0
    dropped_language: int = 0
    dropped_seniority: int = 0
    dropped_role_type: int = 0
    kept: int = 0
    unknown_location: int = 0  # of `kept` + drops past this stage: how many had no location signal at all
    onsite_unknown_place: int = 0  # subset of unknown_location: "Hybrid"/"In-Office" but no city/country stated


def run_funnel(conn, config: FilterConfig) -> FunnelStats:
    """Read status='fetched', run the text stages, advance/drop.

    A survivor here lands at 'filtered'. Liveness runs separately afterward
    (``check_liveness``) -- it needs to see the whole survivor set to group
    jobs by board before fetching, so it isn't folded into this per-job loop.
    """
    stats = FunnelStats()
    # A batch at a time, past the last id judged: the queue can be over a million jobs and 5 GB of text (2026-11-10).
    last_id = 0
    while jobs := next_jobs(conn, status="fetched", after_id=last_id, limit=COMMIT_EVERY):
        # One transaction per chunk: every commit waits for a disk flush, and a commit per write made the funnel
        # 1.5x slower than SQLite (measured in DB5). A crash loses at most this chunk, which stays 'fetched'.
        with conn.transaction():
            for job in jobs:
                _judge(conn, job, config, stats)
        last_id = jobs[-1]["id"]
    return stats


COMMIT_EVERY = 500


def _judge(conn, job, config: FilterConfig, stats: FunnelStats) -> None:
    """The text stages for one job: advance it to 'filtered' or drop it, counting into ``stats``."""
    stats.seen += 1
    job_id = job["job_id"]

    if job.get("duplicate_of"):  # D6.3: the role's canonical copy is judged; this one never spends a stage
        set_status(conn, job_id, "dropped", detail=f"duplicate: the same role as job {job['duplicate_of']}")
        stats.dropped_duplicate += 1
        return

    location = passes_location(job["title"], job["location"], job["description"], config)
    if location.reason == "unknown":
        stats.unknown_location += 1
    if location.note:
        add_note(conn, job_id, location.note)
        if location.note.endswith("place unknown"):  # the onsite/hybrid sub-case specifically,
            stats.onsite_unknown_place += 1  # not every "location: unknown" note
    if not location.keep:
        set_status(conn, job_id, "dropped", detail=f"location: {location.reason}")
        stats.dropped_location += 1
        return

    if config.english_only and is_english(job["description"]) is False:
        set_status(conn, job_id, "dropped", detail="language: description not in English")
        stats.dropped_language += 1
        return

    seniority = passes_seniority_gate(job["title"], job["description"], config)
    set_years_required(conn, job_id, seniority.years)
    if not seniority.keep:
        set_status(conn, job_id, "dropped", detail=f"seniority: {seniority.reason}")
        stats.dropped_seniority += 1
        return

    role = passes_role_type(job["title"], config)
    if not role.keep:
        set_status(conn, job_id, "dropped", detail=f"role_type: {role.reason}")
        stats.dropped_role_type += 1
        return

    set_status(conn, job_id, "filtered")
    stats.kept += 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m hiredra.filter")
    parser.add_argument("--db", default=None, help="database URL (default: HIREDRA_DATABASE_URL)")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG_PATH))
    args = parser.parse_args(argv)

    config = load_filter_config(args.config)
    conn = connect(args.db)
    try:
        init_db(conn)
        stats = run_funnel(conn, config)
        liveness = check_liveness(conn, trust=JUST_LISTED)
    finally:
        conn.close()

    print(
        f"seen={stats.seen} kept={stats.kept} dropped_duplicate={stats.dropped_duplicate} "
        f"dropped_location={stats.dropped_location} "
        f"dropped_language={stats.dropped_language} "
        f"dropped_seniority={stats.dropped_seniority} "
        f"dropped_role_type={stats.dropped_role_type} "
        f"unknown_location={stats.unknown_location} "
        f"onsite_unknown_place={stats.onsite_unknown_place}"
    )
    print(
        f"liveness: checked={liveness.checked} boards_checked={liveness.boards_checked} "
        f"live={liveness.live} gone={liveness.gone} "
        f"unchecked={liveness.unchecked} ambiguous={liveness.ambiguous}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
