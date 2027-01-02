"""The routes of the Settings pages (#86, #90, #91, #92): Roles, Experience and Location so far.

- ``GET /settings/roles``: the picked roles, the related ones with their ticks, the "posted within" days, and what
  they set, each list marked as worked out from the roles, changed by hand, or the starting list.
- ``POST /settings/roles``: save the page. A role picked now ticks its related roles (``settings.ticked_by_default``);
  a related role no picked role leads to any more is dropped.
- ``POST /settings/roles/reset``: take a hand-changed list out, so the roles set it again.
- A save or reset that changes the Main fields (#95) while ratings belong to them is a switch of field (#94): nothing
  is saved, and the answer is ``{"switch": {"from": [...], "to": [...]}}`` for the warning. Sent again with
  ``switch_ok``, it is saved; the new Main fields start from the starting numbers, and the old ratings stay.
- ``GET /library/roles?q=``: the search box.
- ``GET /settings/experience``, ``POST /settings/experience``, ``POST /settings/experience/reset``: the same for the
  Experience page (the level, internships, and the lists the level sets).
- ``GET /settings/location``, ``POST /settings/location``: the Location page (remote, hybrid, on-site and their
  places; English only; the country Indeed and LinkedIn search in). With no section, today's rule is shown: India.
- ``GET /library/places?q=``: the place search, countries first, then cities as "Bengaluru, India".
- ``GET /settings/resume``, ``POST /settings/resume`` (#93): the limits the résumé obeys (projects, résumés per run,
  the days an Indeed or LinkedIn job counts) and the words it avoids, each kind with its tick and words. Ticks the
  user leaves as the answers set them are saved as "set by the answers", so they follow a later answer.
- ``GET /library/wording?q=``: the search for a library word to avoid.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from fastapi import Depends, FastAPI, HTTPException, Query
from pydantic import BaseModel

from hiredra import settings

CONFIG = Path(__file__).resolve().parents[2] / "config"


class RolesBody(BaseModel):
    picked: list[str]
    also: list[str]
    posted: dict[str, int]
    by_hand: dict[str, Any] = {}
    switch_ok: bool = False


class Reset(BaseModel):
    what: str  # one of settings.BY_HAND (or settings.EXPERIENCE_HAND), or "all"
    switch_ok: bool = False


class ExperienceBody(BaseModel):
    level: str | None
    internships: bool = True
    by_hand: dict[str, Any] = {}


class Kind(BaseModel):
    use: bool = True
    worldwide: bool = True
    countries: list[str] = []
    places: list[str] = []


class ResumeBody(BaseModel):
    projects: int
    resumes_per_run: int
    days: int
    avoid: dict[str, bool]
    removed: list[str] = []
    added: list[str] = []
    own: list[str] = []
    added_fields: list[str] = []


class LocationBody(BaseModel):
    remote: Kind
    hybrid: Kind
    onsite: Kind
    english_only: bool = True
    search_in: str | None = None


def _start() -> dict[str, Any]:
    """The starting lists in ``config/``, shown when no role is picked."""
    jobspy = (yaml.safe_load((CONFIG / "scoring.wide.yml").read_text(encoding="utf-8")) or {}).get("jobspy") or {}
    filters = yaml.safe_load((CONFIG / "filters.yml").read_text(encoding="utf-8")) or {}
    return {
        "indeed": list((jobspy.get("default_query") or {}).get("search_terms") or []),
        "linkedin": list((jobspy.get("linkedin_query") or {}).get("search_terms") or []),
        "titles": {
            "keep": list(filters.get("allow") or []),
            "drop": list(filters.get("block") or []),
            "off_field": list(filters.get("off_bucket") or []),
            "off_field_unless": list(filters.get("off_bucket_exempt") or []),
        },
        "fields": settings.start_field_levels(),
    }


def view(r: settings.Roles) -> dict[str, Any]:
    from hiredra.library import load

    lib = load()
    picked = [{"name": n, "field": f} for n, f, _ in lib.roles_info(list(r.picked))]
    known = {p["name"] for p in picked}
    picked += [{"name": n, "field": None} for n in r.picked if n not in known]
    rel = settings.related(r.picked)
    shown = {n for n, _, _ in rel}
    related = [{"name": n, "field": f, "ticked": n in r.also} for n, f, _ in rel]
    related += [{"name": n, "field": None, "ticked": True} for n in r.also if n not in shown]
    start = _start()
    sets = {}
    for key, (source, value) in settings.in_use(r).items():
        sets[key] = {"from": source, "value": start[key] if source == "start" else value}
    return {
        "picked": picked,
        "related": related,
        "posted": r.posted,
        "sets": sets,
        "fields": settings.FIELD_NAMES,
        "field_levels": list(settings.FIELD_LEVELS),
        "field_most": settings.FIELD_MOST,
        "caps": settings.SEARCH_CAP,
    }


def switch(conn, before: settings.Roles, after: settings.Roles) -> dict[str, Any] | None:
    """The switch of field a change makes, or None: the Main fields change while ratings belong to them."""
    from hiredra.scoring import learn

    old, new = learn.field_key(before), learn.field_key(after)
    if old == new or not learn.ratings_under(conn, old):
        return None
    names = settings.FIELD_NAMES
    return {"switch": {"from": [names[f] for f in old.split("+")], "to": [names[f] for f in new.split("+")]}}


def _experience_start() -> dict[str, Any]:
    """The starting lists in ``config/filters.yml``, shown when no level is picked."""
    filters = yaml.safe_load((CONFIG / "filters.yml").read_text(encoding="utf-8")) or {}
    return {
        "years": int(filters.get("max_years", 2)),
        "title_words": list(filters.get("senior_title_terms") or []),
        "opening_words": list(filters.get("heading_senior_terms") or []),
        "numbers_from": filters.get("senior_title_level"),
        "phrases": list(filters.get("anti_signal_phrases") or []),
        "phrases_needed": 1,
    }


def experience_view(e: settings.Experience) -> dict[str, Any]:
    start = _experience_start()
    sets = {}
    for key, (source, value) in settings.experience_in_use(e).items():
        sets[key] = {"from": source, "value": start[key] if source == "start" else value}
    return {
        "level": e.level,
        "internships": e.internships,
        "levels": list(settings.LEVELS),
        "internship_levels": list(settings.INTERNSHIP_LEVELS),
        "sets": sets,
    }


def location_view(loc: settings.Location) -> dict[str, Any]:
    from hiredra.sourcing.config import indeed_has

    if not loc.given:  # today's rule, "India", as the page's answers
        filters = yaml.safe_load((CONFIG / "filters.yml").read_text(encoding="utf-8")) or {}
        english = bool((filters.get("language") or {}).get("english_only", True))
        loc = settings.Location(worldwide=False, countries=("India",), hybrid_places=("India",),
                                onsite_places=("India",), english_only=english, search_in="India")  # fmt: skip
    return {
        "remote": {"use": loc.remote, "worldwide": loc.worldwide, "countries": list(loc.countries)},
        "hybrid": {"use": loc.hybrid, "places": list(loc.hybrid_places)},
        "onsite": {"use": loc.onsite, "places": list(loc.onsite_places)},
        "english_only": loc.english_only,
        "search_in": loc.search_country(),
        "search_options": [{"name": c, "indeed": indeed_has(c)} for c in loc.all_countries()],
    }


def resume_view(data: dict[str, Any]) -> dict[str, Any]:
    from hiredra.resume.settings import load_resume_config
    from hiredra.resume.words import KIND_NAMES, REFUSED_KINDS

    r, e = settings.resume(data), settings.experience(data)
    if not r.given:  # today's limits, from config/resume.yml
        cfg = load_resume_config(settings_file=False)
        r = settings.Resume(projects=cfg.max_projects, resumes_per_run=cfg.first_page, days=cfg.unchecked_days)
    use = settings.resume_words(r, e, settings.roles(data))
    set_by = {"seniority": "experience", "fields": "roles"}
    in_use = next(w for k, _, w in use["groups"] if k == "fields")
    examples: dict[str, list[str]] = {"fields": (in_use or settings.field_words(settings.roles(data)))[:3]}
    for w, k in settings.wording():
        if len(examples.setdefault(k, [])) < 3 and w.strip():
            examples[k].append(w.strip())
    return {
        "given": r.given,
        "projects": r.projects,
        "resumes_per_run": r.resumes_per_run,
        "days": r.days,
        "limits": {k: list(v) for k, v in settings.RESUME_LIMITS.items()},
        "groups": [
            {
                "kind": k,
                "name": KIND_NAMES[k],
                "ticked": t,
                "words": w,
                "examples": examples.get(k, []),
                "refused": k in REFUSED_KINDS,
                "set_by": set_by.get(k),
                "answers_tick": settings.avoid_ticks(e)[k],
            }
            for k, t, w in use["groups"]
        ],
        "by_answers": r.avoid is None,
        "removed": list(r.removed),
        "added": list(r.added),
        "own": list(r.own),
        "added_fields": list(r.added_fields),
    }


def add_settings(app: FastAPI, *, auth, db) -> None:
    from hiredra.api.file_page import add_file_page
    from hiredra.api.score_page import add_score_page

    add_score_page(app, auth=auth, db=db)
    add_file_page(app, auth=auth, db=db)

    def current() -> settings.Roles:
        try:
            return settings.load_roles()
        except settings.SettingsError as exc:
            raise HTTPException(status_code=409, detail=f"The settings file has a mistake: {exc}") from exc

    @app.get("/settings/roles", dependencies=[Depends(auth)])
    def get_roles():
        return view(current())

    @app.post("/settings/roles", dependencies=[Depends(auth)])
    def put_roles(body: RolesBody, conn=Depends(db)):
        before = current()
        also = [a for a in body.also if a not in body.picked]
        for name in body.picked:
            if name not in before.picked:
                also += [n for n in settings.ticked_by_default(name) if n not in also and n not in body.picked]
        if body.picked:
            leads = {n for n, _, _ in settings.related(tuple(body.picked))}
            also = [a for a in also if a in leads]
        else:
            also = []
        raw = {
            "roles": {
                "picked": body.picked,
                "also": also,
                "posted_within_days": body.posted,
                "by_hand": body.by_hand,
            }
        }
        try:
            r = settings.roles(raw)
        except settings.SettingsError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if not body.switch_ok and (warn := switch(conn, before, r)):
            return warn
        settings.write_roles(r)
        return view(r)

    @app.post("/settings/roles/reset", dependencies=[Depends(auth)])
    def reset(body: Reset, conn=Depends(db)):
        before = current()
        if body.what != "all" and body.what not in settings.BY_HAND:
            raise HTTPException(status_code=422, detail=f"unknown list {body.what}")
        hand = {} if body.what == "all" else {k: v for k, v in before.by_hand.items() if k != body.what}
        r = settings.Roles(picked=before.picked, also=before.also, posted=before.posted, by_hand=hand)
        if not body.switch_ok and (warn := switch(conn, before, r)):
            return warn
        settings.write_roles(r)
        return view(r)

    def current_experience() -> settings.Experience:
        try:
            return settings.load_experience()
        except settings.SettingsError as exc:
            raise HTTPException(status_code=409, detail=f"The settings file has a mistake: {exc}") from exc

    @app.get("/settings/experience", dependencies=[Depends(auth)])
    def get_experience():
        return experience_view(current_experience())

    @app.post("/settings/experience", dependencies=[Depends(auth)])
    def save_experience(body: ExperienceBody):
        current_experience()
        raw = {"experience": {"level": body.level, "internships": body.internships, "by_hand": body.by_hand}}
        try:
            e = settings.experience(raw)
        except settings.SettingsError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        settings.write_experience(e)
        return experience_view(e)

    @app.post("/settings/experience/reset", dependencies=[Depends(auth)])
    def reset_experience(body: Reset):
        e = current_experience()
        if body.what != "all" and body.what not in settings.EXPERIENCE_HAND:
            raise HTTPException(status_code=422, detail=f"unknown list {body.what}")
        hand = {} if body.what == "all" else {k: v for k, v in e.by_hand.items() if k != body.what}
        e = settings.Experience(level=e.level, internships=e.internships, by_hand=hand)
        settings.write_experience(e)
        return experience_view(e)

    def current_location() -> settings.Location:
        try:
            return settings.load_location()
        except settings.SettingsError as exc:
            raise HTTPException(status_code=409, detail=f"The settings file has a mistake: {exc}") from exc

    @app.get("/settings/location", dependencies=[Depends(auth)])
    def get_location():
        return location_view(current_location())

    @app.post("/settings/location", dependencies=[Depends(auth)])
    def save_location(body: LocationBody):
        current_location()
        raw = {
            "location": {
                "remote": {
                    "use": body.remote.use,
                    "worldwide": body.remote.worldwide,
                    "countries": body.remote.countries,
                },
                "hybrid": {"use": body.hybrid.use, "places": body.hybrid.places},
                "onsite": {"use": body.onsite.use, "places": body.onsite.places},
                "english_only": body.english_only,
                "search_in": body.search_in,
            }
        }
        try:
            loc = settings.location(raw)
        except settings.SettingsError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        settings.write_location(loc)
        return location_view(loc)

    def current_data() -> dict[str, Any]:
        try:
            data = settings.read()
            for check in (settings.resume, settings.experience, settings.roles):
                check(data)
            return data
        except settings.SettingsError as exc:
            raise HTTPException(status_code=409, detail=f"The settings file has a mistake: {exc}") from exc

    @app.get("/settings/resume", dependencies=[Depends(auth)])
    def get_resume():
        return resume_view(current_data())

    @app.post("/settings/resume", dependencies=[Depends(auth)])
    def save_resume(body: ResumeBody):
        data = current_data()
        avoid = None if body.avoid == settings.avoid_ticks(settings.experience(data)) else body.avoid
        raw = {"resume": {"projects": body.projects, "resumes_per_run": body.resumes_per_run, "days": body.days,
                          "avoid": avoid, "removed": body.removed, "added": body.added, "own": body.own,
                          "added_fields": body.added_fields}}  # fmt: skip
        try:
            r = settings.resume(raw)
        except settings.SettingsError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        settings.write_resume(r)
        return resume_view(settings.read())

    @app.get("/library/wording", dependencies=[Depends(auth)])
    def search_wording(q: str = Query("", max_length=80), limit: int = Query(8, ge=1, le=20)):
        from hiredra.library import load

        return [{"name": n, "kind": k} for n, k, _, _ in load().search("wording", q, limit)]

    @app.get("/library/places", dependencies=[Depends(auth)])
    def search_places(
        q: str = Query("", max_length=80), limit: int = Query(8, ge=1, le=20), countries_only: bool = False
    ):
        from hiredra.library import load

        lib = load()
        rank = {"start": 1, "word": 2, "typo": 3}
        typed = q.strip().lower()
        found = [
            (n.lower() != typed, rank.get(how, 3), 0, {"name": n, "kind": "country"})
            for n, _, _, how in lib.search("countries", q, limit)
        ]
        if not countries_only:
            for n, code, _, how in lib.search("places", q, limit):
                if country := settings.country_name(code):
                    found.append((n.lower() != typed, rank.get(how, 3), 1, {"name": f"{n}, {country}", "kind": "city"}))
        # The best match first: the exact name, then the start of a name, a word in it, a near spelling; a country
        # before a city that matches as well ("ind": India, then Indore; "pune": Pune before Puerto Rico).
        return [f for *_, f in sorted(found, key=lambda t: t[:3])][:limit]

    @app.get("/library/roles", dependencies=[Depends(auth)])
    def search_roles(q: str = Query("", max_length=80), limit: int = Query(8, ge=1, le=20)):
        from hiredra.library import load

        return [{"name": n, "field": f, "jobs": c} for n, f, c, _ in load().search("roles", q, limit)]
