"""Tests for the Re-score button: what the app is told, the question it asks first, and the run itself."""

from __future__ import annotations

import zlib

import numpy as np
import pytest
from fastapi.testclient import TestClient

from hiredra import rescore
from hiredra.api.app import create_app
from hiredra.graph.config import load_graph_config
from hiredra.graph.index import save_vectors
from hiredra.profile import parse_skills
from hiredra.storage import add_market_skill, connect, get_job, init_db, resolve_alias
from tests.test_graph_clean import _job
from tests.test_overlay import _profile

AUTH = {"Authorization": "Bearer " + "t" * 32}
KNOWN = "large language models"


def _vector(name: str, dims: int) -> np.ndarray:
    """A fixed direction per name; "llms" has the one of the skill the graph knows."""
    v = np.zeros(dims, dtype=np.float32)
    v[zlib.crc32((KNOWN if name == "llms" else name).encode()) % dims] = 1.0
    return v


@pytest.fixture()
def world(pg_url, tmp_path, monkeypatch):
    cfg = load_graph_config()
    embed = lambda names: np.asarray([_vector(n, cfg.dimensions) for n in names])  # noqa: E731
    monkeypatch.setattr("hiredra.graph.embedder.build_embedder", lambda cfg_, **kw: embed)
    conn = connect(pg_url)
    init_db(conn)
    for name in ("python", KNOWN):
        add_market_skill(conn, name)
        save_vectors(conn, [name], np.asarray([_vector(name, cfg.dimensions)]), cfg.embed_tag)
    job = _job(conn, 1, [("python", "required"), (KNOWN, "required")])
    conn.execute("UPDATE jobs SET status = 'scored', score = 0.5, score_skills_hash = 'old' WHERE job_key = %s", (job,))
    profile = _profile(tmp_path, strong="python", working="llms", familiar="rust")
    links, overlay = tmp_path / "links.json", tmp_path / "overlay.json"
    files = [
        "--db",
        pg_url,
        "--profile",
        str(profile),
        "--links-path",
        str(links),
        "--overlay-path",
        str(overlay),
    ]
    api = TestClient(
        create_app(token="t" * 32, db_url=pg_url, profile_path=profile, links_path=links, overlay_path=overlay)
    )
    yield conn, job, profile, api, lambda: rescore.main(files)
    conn.close()


def _needed(api) -> dict:
    return api.get("/profile/rescore", headers=AUTH).json()


@pytest.mark.parametrize("same", [True, False])
def test_it_asks_about_a_close_skill_first_then_scores_with_the_answer(world, same):
    conn, job, profile, api, run = world
    assert _needed(api) == {"needed": True, "jobs": 1, "links": []}
    assert run() == rescore.ASK
    assert _needed(api)["links"] == [{"token": "llms", "node": KNOWN}]
    assert conn.execute("SELECT count(*) FROM skill_vocab WHERE mine").fetchone()[0] == 0  # nothing was changed
    assert get_job(conn, job)["score"] == 0.5

    assert api.post("/profile/links", json={"same": {"nope": True}}, headers=AUTH).status_code == 404
    assert api.post("/profile/links", json={"same": {"llms": same}}, headers=AUTH).json() == {"ok": True}
    assert run() == 0  # the matching runs again: the answer is kept
    assert _needed(api) == {"needed": False, "jobs": 0, "links": []}
    assert (resolve_alias(conn, "llms") == KNOWN) is same
    row = conn.execute("SELECT score, score_skills_hash FROM jobs WHERE job_key = %s", (job,)).fetchone()
    assert row[0] != 0.5 and row[1] == parse_skills(profile).skills_hash
    assert run() == 0 and not _needed(api)["links"]  # never asked twice


def test_a_changed_skill_makes_the_scores_old_again_and_a_failed_step_stops_the_run(world, monkeypatch, capsys):
    conn, job, profile, api, run = world
    _profile(profile.parent, strong="python", working="docker", familiar="rust")
    assert run() == 0 and not _needed(api)["needed"]
    _profile(profile.parent, strong="python, docker", working="sql", familiar="rust")
    assert _needed(api) == {"needed": True, "jobs": 1, "links": []}
    monkeypatch.setattr(rescore, "scoring", lambda argv: 4)
    capsys.readouterr()
    assert run() == 4 and "DONE" not in capsys.readouterr().out
    assert _needed(api)["needed"]  # the skills are in the graph, the scores are still old
    assert api.get("/profile/rescore").status_code == 401 and api.post("/profile/links", json={}).status_code == 401
