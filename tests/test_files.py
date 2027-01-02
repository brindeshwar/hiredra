"""The settings file and the score file (#94, #95): shown, saved, loaded back; a wrong file changes nothing; a score
file brings its jobs with it, and the numbers are learned again from the ratings, never read from the file."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from hiredra import settings
from hiredra.api.app import create_app
from hiredra.api.runs import Runs
from hiredra.scoring import learn
from hiredra.storage import connect, init_db, set_status, upsert_job

AUTH = {"Authorization": "Bearer " + "t" * 32}


def _client(pg_url, tmp_path) -> TestClient:
    return TestClient(create_app(token="t" * 32, db_url=pg_url, runs=Runs({}), packets_dir=tmp_path))


def _job(conn, n: int, sims: list[float]) -> int:
    key = f"greenhouse:{n}"
    upsert_job(conn, {"job_id": key, "url": f"https://x/{n}", "title": f"Engineer {n}", "company": "Acme",
                      "source": "greenhouse", "description": "text"})  # fmt: skip
    set_status(conn, key, "scored")
    feats = {"v": 1, "domain_bucket": "agent_llm",
             "skills": [{"skill": f"s{i}", "s": s, "req": "required", "nearest": None} for i, s in enumerate(sims)]}  # fmt: skip
    conn.execute("UPDATE jobs SET score_features = %s WHERE job_key = %s", (Jsonb(feats), key))
    return conn.execute("SELECT id FROM jobs WHERE job_key = %s", (key,)).fetchone()["id"]


def test_the_settings_file_is_shown_checked_and_loaded_as_it_is(pg_url, tmp_path):
    client = _client(pg_url, tmp_path)
    assert client.get("/settings/file", headers=AUTH).json() == {"text": ""}
    settings.write_roles(settings.Roles(picked=("AI Engineer",)))
    shown = client.get("/settings/file", headers=AUTH).json()["text"]
    assert "AI Engineer" in shown
    mine = "# my copy\nroles:\n  picked: [Data Engineer]\nscore:\n  resume_from: 3\n"
    got = client.post("/settings/upload", json={"kind": "settings", "text": mine}, headers=AUTH).json()
    assert got == {"ok": True, "message": "Settings file loaded."}
    assert settings.text() == mine and settings.load_resume_from() == 3  # written as it is, its comment kept
    for bad, says in [
        ("roles:\n  picked: AI Engineer\n", "roles.picked"),
        ("look: dark\n", "unknown section look"),
        ("- a list\n", "none of the sections"),
        (json.dumps({"kind": "hiredra-score", "version": 1, "ratings": []}), "This is a score file"),
    ]:
        r = client.post("/settings/upload", json={"kind": "settings", "text": bad}, headers=AUTH)
        assert r.status_code == 422 and says in r.json()["detail"] and "Nothing was changed." in r.json()["detail"]
        assert settings.text() == mine
    client.app.state.runs.stop_all()  # type: ignore[attr-defined]


def test_a_settings_file_that_changes_the_main_fields_warns_first(pg_url, tmp_path):
    client = _client(pg_url, tmp_path)
    conn = connect(pg_url)
    init_db(conn)
    settings.write_roles(settings.Roles(picked=("AI Engineer",)))
    learn.rate(conn, _job(conn, 1, [1.0, 0.9, 0.8]), 5, "form", "agent_llm")
    backend = "roles:\n  picked: [AI Engineer]\n  by_hand:\n    fields: {backend: main, agent_llm: low}\n"
    warn = client.post("/settings/upload", json={"kind": "settings", "text": backend}, headers=AUTH).json()
    assert warn == {"switch": {"from": ["AI agents and LLMs"], "to": ["Backend"]}}
    assert "backend" not in settings.text()
    ok = client.post("/settings/upload", json={"kind": "settings", "text": backend, "switch_ok": True}, headers=AUTH)
    assert ok.json()["ok"] and settings.text() == backend
    conn.close()
    client.app.state.runs.stop_all()  # type: ignore[attr-defined]


def test_the_score_file_moves_ratings_and_lines_and_the_numbers_are_learned_again(pg_url, tmp_path):
    client = _client(pg_url, tmp_path)
    conn = connect(pg_url)
    init_db(conn)
    ids = [_job(conn, n, [1.0 - n / 15] * 4) for n in range(12)]
    for i, job_id in enumerate(ids):
        learn.rate(conn, job_id, 5 if i < 4 else 3 if i < 8 else 1, "form", "agent_llm")
    learn.set_lines(conn, "agent_llm", (1.0, 1.1, 1.2, 1.3))
    saved = client.get("/settings/score-file", headers=AUTH).json()
    assert saved["kind"] == "hiredra-score" and saved["version"] == 1 and len(saved["ratings"]) == 12
    first = saved["ratings"][0]
    assert (
        first["title"] == "Engineer 0" and first["field"] == "agent_llm" and first["skills"] == ["s0", "s1", "s2", "s3"]
    )
    assert saved["lines"] == [{"field_key": "agent_llm", "manual": True, "lines": [1.0, 1.1, 1.2, 1.3]}]

    # Loaded on a computer that has none of these jobs: every rating comes in with its copy, and can teach.
    conn.execute("DELETE FROM score_lines")
    conn.execute("DELETE FROM jobs")  # the ratings go with them
    assert conn.execute("SELECT count(*) AS n FROM ratings").fetchone()["n"] == 0
    saved["learned"] = [{**x, "w_gap": 9.0} for x in saved["learned"]]  # a weight written by hand is never read
    text = json.dumps(saved)
    got = client.post("/settings/upload", json={"kind": "score", "text": text}, headers=AUTH).json()
    assert got == {"ok": True, "message": "Score file loaded: 12 ratings added."}
    jobs, _ = learn.load(conn, "agent_llm")
    assert len(jobs) == 12
    row = conn.execute("SELECT w_gap FROM score_learning ORDER BY id DESC LIMIT 1").fetchone()
    assert row["w_gap"] != 9.0  # learned from the ratings
    assert learn.hand_lines(conn, "agent_llm") == (1.0, 1.1, 1.2, 1.3)
    again = client.post("/settings/upload", json={"kind": "score", "text": text}, headers=AUTH).json()
    assert again["message"] == "Score file loaded: 0 ratings added. 12 were here already."
    for bad, says in [
        ("roles:\n  picked: [AI Engineer]\n", "This is not a score file."),
        (json.dumps({**saved, "version": 2}), "a score file of version 2"),
        (json.dumps({**saved, "ratings": [{"stars": 9}]}), "a score file with a broken rating"),
    ]:
        r = client.post("/settings/upload", json={"kind": "score", "text": bad}, headers=AUTH)
        assert r.status_code == 422 and says in r.json()["detail"] and "Nothing was changed." in r.json()["detail"]
    assert conn.execute("SELECT count(*) AS n FROM ratings").fetchone()["n"] == 12
    conn.close()
    client.app.state.runs.stop_all()  # type: ignore[attr-defined]
