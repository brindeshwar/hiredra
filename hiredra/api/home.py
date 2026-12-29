"""The routes of Home and the opened application (decision #85). The owner enters every update by hand; nothing here
sends or submits anything.

- ``GET /home``: the summary, the "Needs you" rows and every application, with the tabs each belongs to.
- ``GET /applications/{key}``: one application for its panel.
- ``POST /applications/{key}/update``: what happened (they replied, a round, an offer, an end, a note).
- ``POST /applications/{key}/take-back``: remove the latest update, entered by mistake.
- ``POST /applications/{key}/contacts``: add or change a contact.
"""

from __future__ import annotations

from datetime import date

from fastapi import Depends, FastAPI, HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel

from hiredra import applications


class Update(BaseModel):
    kind: str
    detail: str = ""
    day: date | None = None


class TakeBack(BaseModel):
    id: int


class Contact(BaseModel):
    name: str
    about: str = ""
    link: str = ""
    id: int | None = None


def add_home(app: FastAPI, *, auth, db) -> None:
    def answer(do):
        try:
            return jsonable_encoder(do())
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="no such application") from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/home", dependencies=[Depends(auth)])
    def home(conn=Depends(db)):
        return jsonable_encoder(applications.home(conn))

    @app.post("/applications/{job_key:path}/update", dependencies=[Depends(auth)])
    def update(job_key: str, body: Update, conn=Depends(db)):
        return answer(lambda: applications.add_update(conn, job_key, body.kind, body.detail, body.day))

    @app.post("/applications/{job_key:path}/take-back", dependencies=[Depends(auth)])
    def take_back(job_key: str, body: TakeBack, conn=Depends(db)):
        return answer(lambda: applications.take_back(conn, job_key, body.id))

    @app.post("/applications/{job_key:path}/contacts", dependencies=[Depends(auth)])
    def contact(job_key: str, body: Contact, conn=Depends(db)):
        return answer(lambda: applications.save_contact(conn, job_key, body.name, body.about, body.link, body.id))

    @app.get("/applications/{job_key:path}", dependencies=[Depends(auth)])
    def one(job_key: str, conn=Depends(db)):
        return answer(lambda: applications.panel(conn, job_key))
