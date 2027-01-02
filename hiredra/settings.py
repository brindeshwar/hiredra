"""The user's settings (#86, #90, #91, #92, #93): one file, ``data/settings.yml``, in the order of the Settings pages.

**Roles.** The user picks roles from the library; code works out the rest:
- **the title check:** a title that is a library role is kept when that role was picked; a title that is no
  library role is kept when it names a picked one (``rust/library/src/titles.rs``);
- **the searches** on Indeed (up to 8) and LinkedIn (up to 4): the picked roles first, then the ticked related
  roles with the most jobs, the same budget as the measured ``config/scoring*.yml`` (M0.2);
- **how much each field counts** (#95), as a level: the picked roles' fields Main (the first two; a third is High),
  the ticked related roles' fields Medium, software in general at least Low; a field not listed, and Other, counts
  nothing (for AI Engineer alone it gives today's ``config/weights.yml``). The user changes the levels: at least one
  Main, at most two Main and two High. The Main fields are the ones ratings belong to: changing them is a switch of
  field (#94).

**Experience.** The user picks one of five levels; code works out from the library's level words and senior phrases
(each with the median years its jobs ask, ``library/levels.tsv`` and ``phrases.tsv``):
- **the years:** a job asking more than the top of the level drops (none for 8+);
- **title words** (also read in the description's opening line): a word drops when its jobs ask, as a median, 3 or
  more years past the top of the level; the level numbers II, III, IV by the same rule ("Engineer III" and up at 0-2);
- **senior phrases** by the same rule, a job dropping when it says 2 or more of them;
- **internships** (Student and 0-2 only): unticked, intern and internship titles drop.

**Location** (#92). The user's places are used as given, nothing is worked out: remote (worldwide, or open to chosen
countries), hybrid and on-site, each on or off with its places (countries, or cities from the library); only jobs in
English; the one country Indeed and LinkedIn search in. The places also set the country boards (Amazon, Apple,
Himalayas, YC, ``hiredra/sourcing/country_boards.py``).

**Résumé** (#93). The limits the résumé obeys (projects, résumés per run, the days an Indeed or LinkedIn job counts)
and the words it avoids: each library kind ticked or not (the answers tick all but Filler, and overstated seniority
only up to 2-5), with words taken off, library words added, and the user's own words. The fields none of the roles
name come from the off-field title words. What the words do is in ``hiredra/resume/words.py``.

Every worked-out list can be changed by hand (``by_hand``), and a hand list is used instead until it is taken out.
With no file, or no section in it, the starting lists in ``config/`` are used, so nothing changes for a user who has
not set anything. The run reads the file when it starts.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent

FIELDS = ("agent_llm", "backend", "data", "ml", "generic_swe", "other")
FIELD_NAMES = {
    "agent_llm": "AI agents and LLMs",
    "backend": "Backend",
    "data": "Data",
    "ml": "Machine learning",
    "generic_swe": "Software in general",
    "other": "Other",
}
SEARCH_CAP = {"indeed": 8, "linkedin": 4}
POSTED_DEFAULT = {"indeed": 14, "linkedin": 7}
FIELD_LEVELS = ("main", "high", "medium", "low")
FIELD_STEP = {"main": 1.0, "high": 0.75, "medium": 0.5, "low": 0.25}  # how much a job in the field counts
FIELD_MOST = {"main": 2, "high": 2}
TITLE_LISTS = ("keep", "drop", "off_field", "off_field_unless")
BY_HAND = ("indeed", "linkedin", "titles", "fields")

LEVELS = ("student", "0-2", "2-5", "5-8", "8+")
LEVEL_TOP = {"student": 0, "0-2": 2, "2-5": 5, "5-8": 8, "8+": None}  # the most years a job may ask
INTERNSHIP_LEVELS = ("student", "0-2")
ABOVE = 3  # a word or phrase drops when its jobs ask, as a median, this many years past the top of the level
PHRASES_NEEDED = 2
NUMBERS = {2: "ii", 3: "iii", 4: "iv"}
INTERN_WORDS = ("intern", "internship")
EXPERIENCE_HAND = ("years", "title_words", "opening_words", "numbers_from", "phrases", "phrases_needed")
KINDS = ("remote", "hybrid", "onsite")

HEADER = (
    "# Hiredra settings, in the order of the Settings pages. Change them in the app, or here.\n"
    "# by_hand holds lists you changed yourself; each is used instead of what your answers set.\n"
)


class SettingsError(ValueError):
    """A bad value in the settings file; the message names it."""


def path() -> Path:
    """``HIREDRA_SETTINGS`` when set (tests, a trial copy), else ``data/settings.yml``."""
    return Path(os.environ.get("HIREDRA_SETTINGS") or ROOT / "data" / "settings.yml")


@dataclass(frozen=True)
class Roles:
    picked: tuple[str, ...] = ()
    also: tuple[str, ...] = ()  # related roles ticked
    posted: dict[str, int] = field(default_factory=lambda: dict(POSTED_DEFAULT))
    by_hand: dict[str, Any] = field(default_factory=dict)

    @property
    def wanted(self) -> tuple[str, ...]:
        return self.picked + tuple(r for r in self.also if r not in self.picked)


def read(p: Path | None = None) -> dict[str, Any]:
    p = p or path()
    if not p.exists():
        return {}
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        raise SettingsError(f"{p.name}: {e}") from None
    if not isinstance(data, dict):
        raise SettingsError(f"{p.name}: the top level must be a list of sections")
    return data


def _names(value: Any, where: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise SettingsError(f"{where} must be a list of names")
    out: list[str] = []
    for v in value:
        if v.strip() not in out:
            out.append(v.strip())
    return tuple(out)


def _fields(value: Any, where: str) -> dict[str, str]:
    """A level for each field listed (#95). A file written before the levels gives a number for every field; each
    number is read as its level (0: not listed)."""
    if not isinstance(value, dict):
        raise SettingsError(f"{where} must give a level for each field listed")
    if set(value) == set(FIELDS) and all(
        isinstance(v, (int, float)) and not isinstance(v, bool) for v in value.values()
    ):
        by_step = {s: lvl for lvl, s in FIELD_STEP.items()}
        if any(float(v) not in by_step and float(v) != 0 for v in value.values()):
            raise SettingsError(f"{where}: each number must be 1, 0.75, 0.5, 0.25 or 0")
        value = {k: by_step[float(v)] for k, v in value.items() if float(v) != 0}
    out: dict[str, str] = {}
    for k, v in value.items():
        if k not in FIELDS or k == "other":
            raise SettingsError(f"{where}: {k} is not a field that can be listed")
        if v not in FIELD_LEVELS:
            raise SettingsError(f"{where}.{k} must be one of {', '.join(FIELD_LEVELS)}")
        out[k] = v
    problem = field_level_problem(out)
    if problem:
        raise SettingsError(f"{where}: {problem}")
    return {k: out[k] for k in FIELDS if k in out}


def field_level_problem(levels: dict[str, str]) -> str | None:
    """What breaks the limits (at least one Main, at most two Main and two High), or None."""
    count = {lvl: sum(v == lvl for v in levels.values()) for lvl in FIELD_LEVELS}
    if count["main"] == 0:
        return "keep one field as Main"
    for lvl, most in FIELD_MOST.items():
        if count[lvl] > most:
            return f"at most {most} fields can be {lvl.capitalize()}"
    return None


def field_steps(levels: dict[str, str]) -> dict[str, float]:
    """How much a job in each field counts: its level's step, 0 for a field not listed."""
    return {k: FIELD_STEP[levels[k]] if k in levels else 0.0 for k in FIELDS}


def start_field_levels() -> dict[str, str]:
    """The levels of the starting table in ``config/weights.yml``."""
    table = (yaml.safe_load((ROOT / "config" / "weights.yml").read_text(encoding="utf-8")) or {})["domain_fit"]
    return _fields({k: float(table[k]) for k in FIELDS}, "config/weights.yml domain_fit")


def main_fields(r: Roles) -> tuple[str, ...]:
    """The fields set as Main, in the order of ``FIELDS``: the ones ratings belong to (#95)."""
    _, levels = in_use(r)["fields"]
    levels = start_field_levels() if levels is None else levels
    return tuple(k for k in FIELDS if levels.get(k) == "main")


def roles(data: dict[str, Any]) -> Roles:
    """The Roles section, checked; an absent section is no roles."""
    raw = data.get("roles")
    if raw is None:
        return Roles()
    if not isinstance(raw, dict):
        raise SettingsError("roles must be a section")
    unknown = set(raw) - {"picked", "also", "posted_within_days", "by_hand"}
    if unknown:
        raise SettingsError(f"roles: unknown {', '.join(sorted(unknown))}")
    posted = dict(POSTED_DEFAULT)
    for site, days in (raw.get("posted_within_days") or {}).items():
        if site not in POSTED_DEFAULT:
            raise SettingsError(f"roles.posted_within_days: unknown site {site}")
        if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 60:
            raise SettingsError(f"roles.posted_within_days.{site} must be a whole number of days from 1 to 60")
        posted[site] = days
    hand_raw = raw.get("by_hand") or {}
    if not isinstance(hand_raw, dict):
        raise SettingsError("roles.by_hand must be a section")
    unknown = set(hand_raw) - set(BY_HAND)
    if unknown:
        raise SettingsError(f"roles.by_hand: unknown {', '.join(sorted(unknown))}")
    hand: dict[str, Any] = {}
    for site in ("indeed", "linkedin"):
        if site in hand_raw:
            hand[site] = list(_names(hand_raw[site], f"roles.by_hand.{site}"))
    if "titles" in hand_raw:
        t = hand_raw["titles"]
        if not isinstance(t, dict) or set(t) - set(TITLE_LISTS):
            raise SettingsError(f"roles.by_hand.titles takes only {', '.join(TITLE_LISTS)}")
        hand["titles"] = {k: list(_names(t.get(k), f"roles.by_hand.titles.{k}")) for k in TITLE_LISTS}
    if "fields" in hand_raw:
        hand["fields"] = _fields(hand_raw["fields"], "roles.by_hand.fields")
    return Roles(
        picked=_names(raw.get("picked"), "roles.picked"),
        also=_names(raw.get("also"), "roles.also"),
        posted=posted,
        by_hand=hand,
    )


def load_roles() -> Roles:
    return roles(read())


def write_roles(r: Roles, p: Path | None = None) -> None:
    """Save the Roles section, keeping every other section of the file as it is."""
    section: dict[str, Any] = {"picked": list(r.picked), "also": list(r.also), "posted_within_days": dict(r.posted)}
    if r.by_hand:
        section["by_hand"] = r.by_hand
    _write_section("roles", section, p)


@dataclass(frozen=True)
class Experience:
    level: str | None = None  # None: no level picked, the starting lists are used
    internships: bool = True
    by_hand: dict[str, Any] = field(default_factory=dict)


def _whole(v: Any, where: str, lo: int, hi: int, none_ok: bool = False) -> int | None:
    if v is None and none_ok:
        return None
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise SettingsError(f"{where} must be a whole number from {lo} to {hi}" + (", or empty" if none_ok else ""))
    return v


def experience(data: dict[str, Any]) -> Experience:
    """The Experience section, checked; an absent section is no level."""
    raw = data.get("experience")
    if raw is None:
        return Experience()
    if not isinstance(raw, dict):
        raise SettingsError("experience must be a section")
    unknown = set(raw) - {"level", "internships", "by_hand"}
    if unknown:
        raise SettingsError(f"experience: unknown {', '.join(sorted(unknown))}")
    level = raw.get("level")
    if level is not None and level not in LEVELS:
        raise SettingsError(f"experience.level must be one of {', '.join(LEVELS)}")
    internships = raw.get("internships", True)
    if not isinstance(internships, bool):
        raise SettingsError("experience.internships must be true or false")
    hand_raw = raw.get("by_hand") or {}
    if not isinstance(hand_raw, dict):
        raise SettingsError("experience.by_hand must be a section")
    unknown = set(hand_raw) - set(EXPERIENCE_HAND)
    if unknown:
        raise SettingsError(f"experience.by_hand: unknown {', '.join(sorted(unknown))}")
    hand: dict[str, Any] = {}
    w = "experience.by_hand."
    if "years" in hand_raw:
        hand["years"] = _whole(hand_raw["years"], w + "years", 0, 40, none_ok=True)
    for k in ("title_words", "opening_words", "phrases"):
        if k in hand_raw:
            hand[k] = list(_names(hand_raw[k], w + k))
    if "numbers_from" in hand_raw:
        hand["numbers_from"] = _whole(hand_raw["numbers_from"], w + "numbers_from", 2, 4, none_ok=True)
    if "phrases_needed" in hand_raw:
        hand["phrases_needed"] = _whole(hand_raw["phrases_needed"], w + "phrases_needed", 1, 5)
    return Experience(level=level, internships=internships, by_hand=hand)


def load_experience() -> Experience:
    return experience(read())


def _write_section(name: str, section: dict[str, Any], p: Path | None) -> None:
    """Save one section, keeping every other section of the file as it is, in page order."""
    p = p or path()
    data = read(p)
    data[name] = section
    order = ("roles", "experience", "location", "resume", "score")
    data = {k: data[k] for k in (*order, *(k for k in data if k not in order)) if k in data}
    p.parent.mkdir(parents=True, exist_ok=True)
    text = HEADER + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=120)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(p)


def write_experience(e: Experience, p: Path | None = None) -> None:
    section: dict[str, Any] = {"level": e.level, "internships": e.internships}
    if e.by_hand:
        section["by_hand"] = e.by_hand
    _write_section("experience", section, p)


@dataclass(frozen=True)
class Location:
    """The Location section. ``given`` is False when the file has none: the starting rule ("India") is used."""

    given: bool = False
    remote: bool = True
    worldwide: bool = True  # False: open to ``countries`` only
    countries: tuple[str, ...] = ()  # country names, for a remote job
    hybrid: bool = True
    hybrid_places: tuple[str, ...] = ()  # "India" or "Bengaluru, India"
    onsite: bool = True
    onsite_places: tuple[str, ...] = ()
    english_only: bool = True
    search_in: str | None = None  # the country Indeed and LinkedIn search in; None: the first of the places

    def place_countries(self) -> tuple[str, ...]:
        """The country names of the hybrid and on-site places that are on, in order, each once."""
        out: list[str] = []
        for on, places in ((self.hybrid, self.hybrid_places), (self.onsite, self.onsite_places)):
            for p in places if on else ():
                c = p.rsplit(", ", 1)[-1]
                if c not in out:
                    out.append(c)
        return tuple(out)

    def all_countries(self) -> tuple[str, ...]:
        """Every country the places name: the remote ones (when remote is on and not worldwide), then the rest."""
        remote = self.countries if self.remote and not self.worldwide else ()
        return tuple(dict.fromkeys(remote + self.place_countries()))

    def search_country(self) -> str | None:
        if self.search_in and self.search_in in self.all_countries():
            return self.search_in
        return next(iter(self.all_countries()), None)


def _library_rows(kind: str) -> list[dict[str, str]]:
    import csv

    from hiredra.library import LIBRARY_DIR

    with open(LIBRARY_DIR / f"{kind}.tsv", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f, delimiter="\t"))


_COUNTRY_CODES: dict[str, str] = {}
_CITIES: set[tuple[str, str]] = set()


def country_code(name: str) -> str | None:
    """The two-letter code of a library country name ("India" -> "IN")."""
    if not _COUNTRY_CODES:
        _COUNTRY_CODES.update({r["name"]: r["group"] for r in _library_rows("countries")})
    return _COUNTRY_CODES.get(name)


def country_name(code: str) -> str | None:
    """The library name of a two-letter code ("IN" -> "India")."""
    country_code("")
    return next((n for n, c in _COUNTRY_CODES.items() if c == code), None)


def _is_city(name: str, code: str) -> bool:
    if not _CITIES:
        _CITIES.update((r["name"], r["group"]) for r in _library_rows("places"))
    return (name, code) in _CITIES


def _bool(v: Any, where: str) -> bool:
    if not isinstance(v, bool):
        raise SettingsError(f"{where} must be true or false")
    return v


def _places(value: Any, where: str) -> tuple[str, ...]:
    """Countries ("India") or cities ("Bengaluru, India") the library knows."""
    out = _names(value, where)
    for p in out:
        city, _, country = p.rpartition(", ")
        code = country_code(country)
        if code is None or (city and not _is_city(city, code)):
            raise SettingsError(f"{where}: {p!r} is not a country or a city of the library")
    return out


def location(data: dict[str, Any]) -> Location:
    """The Location section, checked; an absent section is the starting rule."""
    raw = data.get("location")
    if raw is None:
        return Location()
    if not isinstance(raw, dict):
        raise SettingsError("location must be a section")
    unknown = set(raw) - {*KINDS, "english_only", "search_in"}
    if unknown:
        raise SettingsError(f"location: unknown {', '.join(sorted(unknown))}")
    kinds: dict[str, dict[str, Any]] = {}
    for k in KINDS:
        part = raw.get(k) or {}
        if not isinstance(part, dict):
            raise SettingsError(f"location.{k} must be a section")
        allowed = {"use", "worldwide", "countries"} if k == "remote" else {"use", "places"}
        if set(part) - allowed:
            raise SettingsError(f"location.{k}: unknown {', '.join(sorted(set(part) - allowed))}")
        kinds[k] = part
    countries = _places(kinds["remote"].get("countries"), "location.remote.countries")
    if any(", " in c for c in countries):
        raise SettingsError("location.remote.countries takes countries, not cities")
    search_in = raw.get("search_in")
    if search_in is not None and (not isinstance(search_in, str) or country_code(search_in) is None):
        raise SettingsError("location.search_in must be a country of the library")
    return Location(
        given=True,
        remote=_bool(kinds["remote"].get("use", True), "location.remote.use"),
        worldwide=_bool(kinds["remote"].get("worldwide", True), "location.remote.worldwide"),
        countries=countries,
        hybrid=_bool(kinds["hybrid"].get("use", True), "location.hybrid.use"),
        hybrid_places=_places(kinds["hybrid"].get("places"), "location.hybrid.places"),
        onsite=_bool(kinds["onsite"].get("use", True), "location.onsite.use"),
        onsite_places=_places(kinds["onsite"].get("places"), "location.onsite.places"),
        english_only=_bool(raw.get("english_only", True), "location.english_only"),
        search_in=search_in,
    )


def load_location() -> Location:
    return location(read())


def write_location(loc: Location, p: Path | None = None) -> None:
    section: dict[str, Any] = {
        "remote": {"use": loc.remote, "worldwide": loc.worldwide, "countries": list(loc.countries)},
        "hybrid": {"use": loc.hybrid, "places": list(loc.hybrid_places)},
        "onsite": {"use": loc.onsite, "places": list(loc.onsite_places)},
        "english_only": loc.english_only,
        "search_in": loc.search_in,
    }
    _write_section("location", section, p)


def location_countries() -> tuple[str, ...]:
    """The country names the country boards read: the places', or India when none is set (the starting rule)."""
    loc = load_location()
    return loc.all_countries() if loc.given else ("India",)


# ── Résumé (#93) ────────────────────────────────────────────────────────────

RESUME_LIMITS = {"projects": (1, 6), "resumes_per_run": (1, 100), "days": (1, 60)}
AVOID_KINDS = ("vague", "buzzword", "self_praise", "seniority", "filler", "fields")
SENIOR_LEVELS = ("5-8", "8+")  # overstated seniority starts unticked here
FULL_STACK_WORDS = ("full stack",)


@dataclass(frozen=True)
class Resume:
    """The Résumé section. ``given`` is False when the file has none: today's limits and checks are used."""

    given: bool = False
    projects: int = 4
    resumes_per_run: int = 25
    days: int = 14
    avoid: dict[str, bool] | None = None  # None: the ticks follow the experience and roles answers
    removed: tuple[str, ...] = ()  # library words taken off their kind
    added: tuple[str, ...] = ()  # library words put on, with their kind's force, also when the kind is unticked
    own: tuple[str, ...] = ()  # the user's own words: they warn
    added_fields: tuple[str, ...] = ()  # fields the user added (a library role or any word): always refused


def resume(data: dict[str, Any]) -> Resume:
    raw = data.get("resume")
    if raw is None:
        return Resume()
    if not isinstance(raw, dict):
        raise SettingsError("resume must be a section")
    unknown = set(raw) - {*RESUME_LIMITS, "avoid", "removed", "added", "own", "added_fields"}
    if unknown:
        raise SettingsError(f"resume: unknown {', '.join(sorted(unknown))}")
    limits = {k: _whole(raw.get(k, getattr(Resume, k)), f"resume.{k}", lo, hi) for k, (lo, hi) in RESUME_LIMITS.items()}
    avoid = raw.get("avoid")
    if avoid is not None:
        if not isinstance(avoid, dict) or set(avoid) != set(AVOID_KINDS):
            raise SettingsError(f"resume.avoid must give each of {', '.join(AVOID_KINDS)}")
        avoid = {k: _bool(avoid[k], f"resume.avoid.{k}") for k in AVOID_KINDS}
    known = {w.casefold() for w, _ in wording()}
    added = _names(raw.get("added"), "resume.added")
    if bad := [w for w in added if w.casefold() not in known]:
        raise SettingsError(f"resume.added: {bad[0]!r} is not a library word; put it under own")
    return Resume(
        given=True,
        avoid=avoid,
        removed=_names(raw.get("removed"), "resume.removed"),
        added=added,
        own=_names(raw.get("own"), "resume.own"),
        added_fields=_names(raw.get("added_fields"), "resume.added_fields"),
        **{k: int(v) for k, v in limits.items() if v is not None},
    )


def load_resume() -> Resume:
    return resume(read())


def write_resume(r: Resume, p: Path | None = None) -> None:
    section: dict[str, Any] = {"projects": r.projects, "resumes_per_run": r.resumes_per_run, "days": r.days}
    if r.avoid is not None:
        section["avoid"] = dict(r.avoid)
    for k in ("removed", "added", "own", "added_fields"):
        if getattr(r, k):
            section[k] = list(getattr(r, k))
    _write_section("resume", section, p)


def wording() -> list[tuple[str, str]]:
    """(word, kind) from the library's ``wording.tsv``, in its order."""
    return [(r["name"], r["group"]) for r in _library_rows("wording")]


def field_words(r: Roles) -> list[str]:
    """The software fields none of the user's roles name: the off-field title words (``config/filters.yml``, or the
    hand list of the Roles page) and "full stack", less any a wanted role's name holds."""
    from hiredra.filter import load_filter_config

    hand = r.by_hand.get("titles")
    base = list(hand["off_field"]) if hand else list(load_filter_config().off_bucket)

    def fold(s: str) -> str:
        return " ".join(s.lower().replace("-", " ").split())

    names = [f" {fold(n)} " for n in r.wanted]
    out: list[str] = []
    for w in [*FULL_STACK_WORDS, *base]:
        f = fold(w)
        if f not in {fold(o) for o in out} and not any(f" {f} " in n or f" {f.replace(' ', '')} " in n for n in names):
            out.append(w)
    return out


def avoid_ticks(e: Experience) -> dict[str, bool]:
    """What the answers tick (#93): every kind but Filler; overstated seniority not at 5-8 and 8+."""
    return {k: k != "filler" and not (k == "seniority" and e.level in SENIOR_LEVELS) for k in AVOID_KINDS}


def resume_words(r: Resume, e: Experience, roles_: Roles) -> dict[str, Any]:
    """Each kind's tick and the words in use, after the user's removals and additions (an unticked kind keeps only
    the words added to it), and the own words. ``groups``: (kind, ticked, words)."""
    ticks = r.avoid if r.avoid is not None else avoid_ticks(e)
    removed = {w.casefold() for w in r.removed}
    added = {w.casefold() for w in (*r.added, *r.added_fields)}
    kinds: dict[str, list[str]] = {k: [] for k in AVOID_KINDS}
    for w, k in wording():
        if k in kinds and w.strip() and w.strip() not in kinds[k]:
            kinds[k].append(w.strip())
    kinds["fields"] = field_words(roles_)
    kinds["fields"] += [w for w in r.added_fields if w.casefold() not in {f.casefold() for f in kinds["fields"]}]
    groups = []
    for k in AVOID_KINDS:
        words = [w for w in kinds[k] if w.casefold() not in removed]
        if not ticks[k]:
            words = [w for w in words if w.casefold() in added]
        groups.append((k, ticks[k], words))
    return {"groups": groups, "own": list(r.own), "ticks": ticks}


def _library_list(kind: str) -> list[tuple[str, float]]:
    """(name, median years) from ``library/<kind>.tsv``, the ones the most jobs use first."""
    import csv

    from hiredra.library import LIBRARY_DIR

    with open(LIBRARY_DIR / f"{kind}.tsv", encoding="utf-8", newline="") as f:
        rows = sorted(csv.DictReader(f, delimiter="\t"), key=lambda r: -int(r["count"]))
    return [(r["name"], float(r["group"])) for r in rows]


def experience_worked_out(e: Experience) -> dict[str, Any] | None:
    """What the level sets, or None when no level is picked."""
    if e.level is None:
        return None
    top = LEVEL_TOP[e.level]
    if top is None:
        return {
            "years": None,
            "title_words": [],
            "opening_words": [],
            "numbers_from": None,
            "phrases": [],
            "phrases_needed": PHRASES_NEEDED,
        }
    levels = _library_list("levels")
    median = dict(levels)
    words = [n for n, g in levels if g >= top + ABOVE and n not in NUMBERS.values()]
    if e.level in INTERNSHIP_LEVELS and not e.internships:
        words += [w for w in INTERN_WORDS if w not in words]
    numbers = [n for n, w in NUMBERS.items() if median.get(w, 0) >= top + ABOVE]
    return {
        "years": top,
        "title_words": words,
        "opening_words": list(words),
        "numbers_from": min(numbers) if numbers else None,
        "phrases": [n for n, g in _library_list("phrases") if g >= top + ABOVE],
        "phrases_needed": PHRASES_NEEDED,
    }


def experience_in_use(e: Experience) -> dict[str, Any]:
    """Each list the experience check uses, with where it comes from: ``hand``, ``level``, or ``start``."""
    auto = experience_worked_out(e)
    out: dict[str, Any] = {}
    for key in EXPERIENCE_HAND:
        if key in e.by_hand:
            out[key] = ("hand", e.by_hand[key])
        elif auto is not None:
            out[key] = ("level", auto[key])
        else:
            out[key] = ("start", None)
    return out


# ── what the roles set ──────────────────────────────────────────────────────


def _lib():
    from hiredra.library import load

    return load()


def related(picked: tuple[str, ...]) -> list[tuple[str, str, float]]:
    """The roles related to any picked one, best first: (name, field, how alike)."""
    lib = _lib()
    best: dict[str, float] = {}
    for p in picked:
        for name, score in lib.related(p, 50):
            if name not in picked and score > best.get(name, -1.0):
                best[name] = score
    order = sorted(best, key=lambda n: -best[n])
    fields = {n: f for n, f, _ in lib.roles_info(order)}
    return [(n, fields.get(n, "other"), round(best[n], 3)) for n in order]


def ticked_by_default(name: str) -> list[str]:
    """The related roles ticked when ``name`` is picked: all of them, but a full stack role only for a full stack
    pick (#86)."""
    full = "full stack" in name.lower()
    return [n for n, _, _ in related((name,)) if full or "full stack" not in n.lower()]


def worked_out(r: Roles) -> dict[str, Any] | None:
    """What the picked roles set, or None when no role is picked."""
    if not r.picked:
        return None
    lib = _lib()
    info = {n: (f, c) for n, f, c in lib.roles_info(list(r.wanted))}
    also = sorted((n for n in r.wanted if n not in r.picked), key=lambda n: -info.get(n, ("", 0))[1])
    searches = list(r.picked) + also
    listed = [f for f in FIELDS if f != "other"]
    levels: dict[str, str] = {}
    for n in also:
        f = info.get(n, ("", 0))[0]
        if f in listed:
            levels[f] = "medium"
    levels.setdefault("generic_swe", "low")
    top = [f for f in dict.fromkeys(info.get(n, ("", 0))[0] for n in r.picked) if f in listed] or ["generic_swe"]
    for i, f in enumerate(top):
        levels[f] = "main" if i < FIELD_MOST["main"] else "high" if i < sum(FIELD_MOST.values()) else "medium"
    fields = {k: levels[k] for k in FIELDS if k in levels}
    return {
        "indeed": searches[: SEARCH_CAP["indeed"]],
        "linkedin": searches[: SEARCH_CAP["linkedin"]],
        "titles": None,  # the title check is by role, not by words
        "fields": fields,
    }


def in_use(r: Roles) -> dict[str, Any]:
    """Each list the run uses, with where it comes from: ``hand``, ``roles``, or ``start`` (value None: the
    starting list in ``config/`` is used)."""
    auto = worked_out(r)
    out: dict[str, Any] = {}
    for key in BY_HAND:
        if key in r.by_hand:
            out[key] = ("hand", r.by_hand[key])
        elif auto is not None:
            out[key] = ("roles", auto[key])
        else:
            out[key] = ("start", None)
    return out


# ─────────────────────────────────────────────────────────────────────────────
# Score numbers (#94): only the star levels that get a résumé by themselves. The weights and the star lines are in
# the database (they are learned; a score file exports them).
# ─────────────────────────────────────────────────────────────────────────────
RESUME_FROM = (2, 3, 4, 5)  # 1-star jobs are not offered for applying
RESUME_FROM_DEFAULT = 4


def resume_from(data: dict[str, Any]) -> int:
    """The lowest star level whose jobs get a résumé by themselves; every level above it does too."""
    raw = data.get("score") or {}
    if not isinstance(raw, dict) or set(raw) - {"resume_from"}:
        raise SettingsError("score takes only resume_from")
    n = raw.get("resume_from", RESUME_FROM_DEFAULT)
    if isinstance(n, bool) or n not in RESUME_FROM:
        raise SettingsError("score.resume_from must be 2, 3, 4 or 5 stars")
    return n


def load_resume_from() -> int:
    return resume_from(read())


def write_resume_from(n: int, p: Path | None = None) -> None:
    resume_from({"score": {"resume_from": n}})
    _write_section("score", {"resume_from": n}, p)


# ─────────────────────────────────────────────────────────────────────────────
# The whole file (#94, the Settings file page): shown, saved as a copy, and loaded back.
# ─────────────────────────────────────────────────────────────────────────────
SECTIONS = ("roles", "experience", "location", "resume", "score")


def text() -> str:
    """The file as it is, or "" when nothing is set yet."""
    p = path()
    return p.read_text(encoding="utf-8") if p.exists() else ""


def check_text(t: str) -> dict[str, Any]:
    """The file's sections, each checked as its page checks it. A SettingsError names what is wrong."""
    try:
        data = yaml.safe_load(t)
    except yaml.YAMLError as e:
        raise SettingsError(f"it cannot be read: {e}") from None
    if not isinstance(data, dict) or not data:
        raise SettingsError("it has none of the sections")
    unknown = set(data) - set(SECTIONS)
    if unknown:
        raise SettingsError(f"unknown section {', '.join(sorted(unknown))}")
    roles(data)
    experience(data)
    location(data)
    resume(data)
    resume_from(data)
    return data


def write_text(t: str) -> None:
    """Save a whole file the user loaded, as it is (its comments kept), once it checks."""
    check_text(t)
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(t, encoding="utf-8")
    tmp.replace(p)
