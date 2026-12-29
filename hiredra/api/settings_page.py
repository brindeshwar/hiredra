"""The routes of the Settings pages (#86, #90). Only Roles so far.

- ``GET /settings/roles``: the picked roles, the related ones with their ticks, the "posted within" days, and what
  they set, each list marked as worked out from the roles, changed by hand, or the starting list.
- ``POST /settings/roles``: save the page. A role picked now ticks its related roles (``settings.ticked_by_default``);
  a related role no picked role leads to any more is dropped.
- ``POST /settings/roles/reset``: take a hand-changed list out, so the roles set it again.
- ``GET /library/roles?q=``: the search box.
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
    what: str  # one of settings.BY_HAND, or "all"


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

    @app.get("/library/roles", dependencies=[Depends(auth)])
    def search_roles(q: str = Query("", max_length=80), limit: int = Query(8, ge=1, le=20)):
        from hiredra.library import load

        return [{"name": n, "field": f, "jobs": c} for n, f, c, _ in load().search("roles", q, limit)]
