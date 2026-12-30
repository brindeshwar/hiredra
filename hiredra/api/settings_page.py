"""The routes of the Settings pages (#86, #90, #91, #92): Roles, Experience and Location so far.

- ``GET /settings/roles``: the picked roles, the related ones with their ticks, the "posted within" days, and what
  they set, each list marked as worked out from the roles, changed by hand, or the starting list.
- ``POST /settings/roles``: save the page. A role picked now ticks its related roles (``settings.ticked_by_default``);
  a related role no picked role leads to any more is dropped.
- ``POST /settings/roles/reset``: take a hand-changed list out, so the roles set it again.
- ``GET /library/roles?q=``: the search box.
- ``GET /settings/experience``, ``POST /settings/experience``, ``POST /settings/experience/reset``: the same for the
  Experience page (the level, internships, and the lists the level sets).
- ``GET /settings/location``, ``POST /settings/location``: the Location page (remote, hybrid, on-site and their
  places; English only; the country Indeed and LinkedIn search in). With no section, today's rule is shown: India.
- ``GET /library/places?q=``: the place search, countries first, then cities as "Bengaluru, India".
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


class Reset(BaseModel):
    what: str  # one of settings.BY_HAND (or settings.EXPERIENCE_HAND), or "all"


class ExperienceBody(BaseModel):
    level: str | None
    internships: bool = True
    by_hand: dict[str, Any] = {}


class Kind(BaseModel):
    use: bool = True
    worldwide: bool = True
    countries: list[str] = []
    places: list[str] = []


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
    weights = yaml.safe_load((CONFIG / "weights.yml").read_text(encoding="utf-8")) or {}
    return {
        "indeed": list((jobspy.get("default_query") or {}).get("search_terms") or []),
        "linkedin": list((jobspy.get("linkedin_query") or {}).get("search_terms") or []),
        "titles": {
            "keep": list(filters.get("allow") or []),
            "drop": list(filters.get("block") or []),
            "off_field": list(filters.get("off_bucket") or []),
            "off_field_unless": list(filters.get("off_bucket_exempt") or []),
        },
        "fields": {k: float(v) for k, v in (weights.get("domain_fit") or {}).items()},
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
        "caps": settings.SEARCH_CAP,
    }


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


def add_settings(app: FastAPI, *, auth) -> None:
    def current() -> settings.Roles:
        try:
            return settings.load_roles()
        except settings.SettingsError as exc:
            raise HTTPException(status_code=409, detail=f"The settings file has a mistake: {exc}") from exc

    @app.get("/settings/roles", dependencies=[Depends(auth)])
    def get_roles():
        return view(current())

    @app.post("/settings/roles", dependencies=[Depends(auth)])
    def put_roles(body: RolesBody):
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
        settings.write_roles(r)
        return view(r)

    @app.post("/settings/roles/reset", dependencies=[Depends(auth)])
    def reset(body: Reset):
        r = current()
        if body.what != "all" and body.what not in settings.BY_HAND:
            raise HTTPException(status_code=422, detail=f"unknown list {body.what}")
        hand = {} if body.what == "all" else {k: v for k, v in r.by_hand.items() if k != body.what}
        r = settings.Roles(picked=r.picked, also=r.also, posted=r.posted, by_hand=hand)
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
