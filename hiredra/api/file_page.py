"""The Settings file page (#94, #95, pictures 46 and 47): the settings file shown, a copy of it or of the score file
saved, and either loaded back.

- ``GET /settings/file``: the settings file's text ("" when nothing is set yet).
- ``GET /settings/score-file``: the score file (``hiredra.scoring.score_file``).
- ``POST /settings/upload``: ``{kind, text}``. The text must be the kind chosen; anything wrong is named and nothing
  changes. A settings file that changes the Main fields while ratings belong to them answers with the switch warning
  (``settings_page.switch``) until it is sent again with ``switch_ok``.
"""

from __future__ import annotations

import json
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel

from hiredra import settings
from hiredra.scoring import score_file

NOTHING = "Nothing was changed."


class Upload(BaseModel):
    kind: Literal["settings", "score"]
    text: str
    switch_ok: bool = False


def _json(text: str):
    try:
        return json.loads(text)
    except ValueError:
        return None


def add_file_page(app: FastAPI, *, auth, db) -> None:
    from hiredra.api.settings_page import switch

    @app.get("/settings/file", dependencies=[Depends(auth)])
    def get_file():
        return {"text": settings.text()}

    @app.get("/settings/score-file", dependencies=[Depends(auth)])
    def get_score_file(conn=Depends(db)):
        return score_file.export(conn)

    @app.post("/settings/upload", dependencies=[Depends(auth)])
    def upload(body: Upload, conn=Depends(db)):
        if body.kind == "score":
            data = _json(body.text)
            try:
                got = score_file.load(conn, data)
            except score_file.NotAScoreFile as exc:
                why = "This is not a score file." if str(exc) == "not a score file" else f"This is {exc}."
                raise HTTPException(
                    status_code=422, detail=f"{why} Choose a file saved as Score file. {NOTHING}"
                ) from exc
            here = f" {got['here']} were here already." if got["here"] else ""
            left = f" {got['without_job']} could not come in: their jobs are not here." if got["without_job"] else ""
            return {"ok": True, "message": f"Score file loaded: {got['added']} ratings added.{here}{left}"}
        data = _json(body.text)
        if isinstance(data, dict) and data.get("kind") == score_file.KIND:
            raise HTTPException(
                status_code=422, detail=f"This is a score file. Choose Score file to load it. {NOTHING}"
            )
        try:
            new = settings.roles(settings.check_text(body.text))
            old = settings.load_roles()
        except settings.SettingsError as exc:
            raise HTTPException(status_code=422, detail=f"This settings file has a mistake: {exc}. {NOTHING}") from exc
        if not body.switch_ok and (warn := switch(conn, old, new)):
            return warn
        settings.write_text(body.text)
        return {"ok": True, "message": "Settings file loaded."}
