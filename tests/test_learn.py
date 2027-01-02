"""The score numbers that learn from star ratings (decision #94): the star lines, the locked grid, the sheet import,
every 10 ratings, and the numbers in use."""

from __future__ import annotations

import math

from psycopg.types.json import Jsonb

from hiredra.graph.config import load_graph_config
from hiredra.scoring import calibrate as cal
from hiredra.scoring import learn
from hiredra.scoring.score import load_weights, stars
from hiredra.storage import connect, init_db, set_status, upsert_job

INF = math.inf


def test_a_job_has_one_star_plus_one_per_line_it_reaches():
    lines = (1.0, 1.0, 1.3, 1.3)
    assert [stars(s, lines) for s in (0.2, 1.0, 1.2, 1.3, 1.9)] == [1, 3, 3, 5, 5]
    assert stars(5.0, (-INF, -INF, -INF, INF)) == 4


def test_a_level_nobody_rated_is_empty():
    # Rated 5, 3 and 1: the 4-star and 2-star levels are empty, their lines equal their neighbours'.
    scores = [1.5, 1.4, 1.2, 1.1, 0.5, 0.4]
    rated = [5, 5, 3, 3, 1, 1]
    assert learn.star_lines(scores, rated) == (1.1, 1.1, 1.4, 1.4)


def test_no_line_below_the_lowest_rated_level_or_above_the_highest():
    lines = learn.star_lines([1.2, 0.9], [4, 3])
    assert lines[0] == lines[1] == -INF and lines[3] == INF
    assert [stars(s, lines) for s in (0.1, 1.5)] == [3, 4]


def test_lines_are_cut_to_six_decimals_and_never_go_down():
    lines = learn.star_lines([1.3269684119, 1.2, 0.9], [5, 3, 1])
    assert lines[3] == 1.326968
    assert all(b >= a for a, b in zip(lines, lines[1:], strict=False))


def _weights():
    return load_weights(load_graph_config())


def test_the_locked_grid_moves_only_the_four_numbers_and_never_to_zero():
    g, base = load_graph_config(), _weights()
    start = cal.default_combo(base)
    grid = learn.locked_grid(start, g.adj, g.have)
    assert grid and all(c.w_domain > 0 and c.w_gap > 0 for c in grid)
    fixed = {(c.backend, c.data_ml, c.generic, c.gap_scope, c.gap_per_skill, c.levels) for c in grid}
    assert fixed == {(start.backend, start.data_ml, start.generic, start.gap_scope, start.gap_per_skill, start.levels)}
    assert start in grid  # the numbers in use can always be kept


def _job(n: int, bucket: str, skills: list[float], rating: str) -> cal.RatedJob:
    return cal.RatedJob(f"j{n}", "all", rating, "", bucket, tuple((s, "required") for s in skills), ())


def test_learning_keeps_the_starting_numbers_when_they_order_the_ratings_best():
    jobs = [_job(1, "agent_llm", [1.0, 1.0, 0.9], "5"), _job(2, "backend", [1.0, 0.7, 0.6], "3"),
            _job(3, "other", [0.5, 0.4, 0.3], "1")]  # fmt: skip
    got = learn.learn(jobs, _weights(), load_graph_config())
    base = _weights()
    assert (got.w_domain, got.w_gap, got.cover_bar, got.nice_to_have) == (
        base.w_domain, base.w_gap, base.cover_bar, base.good_to_have_factor)  # fmt: skip
    assert got.agreement == 1.0 and got.ratings == 3
    assert got.lines[0] == got.lines[1] and got.lines[2] == got.lines[3]


def test_with_one_star_level_the_numbers_stay():
    got = learn.learn(
        [_job(1, "agent_llm", [1.0], "4"), _job(2, "backend", [0.6], "4")], _weights(), load_graph_config()
    )
    assert got.agreement is None and got.w_domain == _weights().w_domain
    assert got.lines == (-INF, -INF, -INF, INF)


# ─────────────────────────────────────────────────────────────────────────────
# in the database
# ─────────────────────────────────────────────────────────────────────────────
def _scored(conn, n: int, bucket: str, sims: list[float], status: str = "scored") -> str:
    key = f"greenhouse:{n}"
    upsert_job(conn, {"job_id": key, "url": f"https://x/{n}", "title": f"Engineer {n}", "company": "Acme",
                      "source": "greenhouse", "description": "text"})  # fmt: skip
    set_status(conn, key, status)
    feats = {"v": 1, "domain_bucket": bucket, "skills": [{"s": s, "req": "required", "nearest": None} for s in sims]}
    conn.execute("UPDATE jobs SET score_features = %s WHERE job_key = %s", (Jsonb(feats), key))
    conn.commit()
    return key


def _sheet(tmp_path, rows: list[tuple[str, str]]):
    p = tmp_path / "job_ratings.csv"
    lines = ["job_id,split,rating,reason,sitting,sampled_at,seed,sampler_version,score_at_sampling"]
    lines += [f"{k},tune,{r},why,1,2026-10-28T16:06:26+00:00,1,s,0" for k, r in rows]
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p


def test_the_sheet_comes_in_once_as_stars_and_a_dropped_job_cannot_teach(pg_url, tmp_path):
    conn = connect(pg_url)
    init_db(conn)
    a = _scored(conn, 1, "agent_llm", [1.0, 1.0, 0.9])
    b = _scored(conn, 2, "backend", [1.0, 0.7, 0.6])
    c = _scored(conn, 3, "other", [0.5, 0.4], status="dropped")
    sheet = _sheet(tmp_path, [(a, "maybe"), (b, "skip"), (c, "skip"), (a, "apply"), ("lever:gone", "apply")])
    assert learn.import_sheet(conn, "agent_llm+backend", sheet) == 3  # a's latest row wins; the unknown job is skipped
    assert learn.import_sheet(conn, "agent_llm+backend", sheet) == 0
    got = {r["stars"] for r in conn.execute("SELECT stars FROM ratings").fetchall()}
    assert got == {5, 1}
    jobs, left = learn.load(conn, "agent_llm+backend")
    assert sorted((j.job_id, j.rating) for j in jobs) == [(a, "5"), (b, "1")] and len(left) == 1
    assert learn.load(conn, "data") == ([], [])  # ratings belong to the fields they were given under
    conn.close()


def test_every_ten_ratings_the_numbers_are_learned_and_then_in_use(pg_url):
    conn = connect(pg_url)
    init_db(conn)
    g, base = load_graph_config(), _weights()
    assert learn.in_use(conn, base, g, "k") == base  # nothing learned: the file's numbers
    keys = [_scored(conn, n, "agent_llm" if n < 5 else "other", [1.0 - n / 20] * 3) for n in range(10)]
    ids = {r["job_key"]: r["id"] for r in conn.execute("SELECT id, job_key FROM jobs").fetchall()}
    for i, k in enumerate(keys[:9]):
        learn.rate(conn, ids[k], 5 if i < 3 else 3 if i < 6 else 1, "form", "k")
    assert not learn.due(conn, "k")
    learn.rate(conn, ids[keys[9]], 1, "form", "k")
    assert learn.due(conn, "k")
    got = learn.learn_now(conn, "k", base, g)
    assert got is not None and not learn.due(conn, "k")
    now = learn.in_use(conn, base, g, "k")
    assert now.star_lines == got.lines and now.apply_line == got.lines[3]
    assert (now.w_domain, now.w_gap) == (got.w_domain, got.w_gap)
    unchanged = (got.w_domain, got.w_gap, got.cover_bar, got.nice_to_have, got.lines[3]) == (
        base.w_domain, base.w_gap, base.cover_bar, base.good_to_have_factor, base.apply_line)  # fmt: skip
    assert (now.score_version == base.score_version) == unchanged  # the stamp follows the numbers, not the row
    conn.close()


def test_the_dry_run_saves_nothing_and_write_saves_the_numbers(pg_url, tmp_path, monkeypatch):
    from hiredra.scoring.__main__ import main

    conn = connect(pg_url)
    init_db(conn)
    keys = [_scored(conn, n, "agent_llm" if n < 2 else "other", [1.0 - n / 10] * 3) for n in range(4)]
    monkeypatch.setattr(cal, "RATINGS_PATH", _sheet(tmp_path, [(keys[0], "apply")]))  # the dry run reads it too
    ids = {r["job_key"]: r["id"] for r in conn.execute("SELECT id, job_key FROM jobs").fetchall()}
    for k, n in zip(keys, (5, 5, 1, 1), strict=True):
        learn.rate(conn, ids[k], n, "form", learn.field_key())
    assert main(["--db", pg_url, "learn"]) == 0
    assert conn.execute("SELECT count(*) AS n FROM score_learning").fetchone()["n"] == 0
    assert conn.execute("SELECT count(*) AS n FROM ratings").fetchone()["n"] == 4
    assert conn.execute("SELECT 1 FROM ratings WHERE source = 'imported'").fetchone() is None
    assert main(["--db", pg_url, "learn", "--write"]) == 0
    assert conn.execute("SELECT count(*) AS n FROM score_learning").fetchone()["n"] == 1
    assert conn.execute("SELECT count(*) AS n FROM ratings WHERE source = 'imported'").fetchone()["n"] == 1
    conn.close()


def test_manual_lines_change_the_stars_but_not_the_stamp_and_auto_brings_the_learned_back(pg_url):
    from hiredra import settings

    conn = connect(pg_url)
    init_db(conn)
    g, base = load_graph_config(), _weights()
    key = learn.field_key()
    assert learn.hand_lines(conn, key) is None
    learn.set_lines(conn, key, (1.0, 1.1, 1.2, 1.4))
    now = learn.in_use(conn, base, g, key)
    assert now.star_lines == (1.0, 1.1, 1.2, 1.4) and now.score_version == base.score_version
    assert now.apply_line == base.apply_line  # hand lines change no score
    assert learn.resume_line(conn, now) == 1.2  # 4 and 5 stars get a résumé by default
    settings.write_resume_from(3)
    assert learn.resume_line(conn, now) == 1.1
    learn.set_lines(conn, key, None)
    assert learn.in_use(conn, base, g, key).star_lines == base.star_lines
    assert learn.last_hand_lines(conn, key) == (1.0, 1.1, 1.2, 1.4)  # Manual starts from them again
    try:
        learn.set_lines(conn, key, (1.2, 1.1, 1.2, 1.4))
    except ValueError:
        pass
    else:
        raise AssertionError("lines that go down must be refused")
    conn.close()


def test_the_score_numbers_page(pg_url, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from hiredra import settings
    from hiredra.api.app import create_app
    from hiredra.api.runs import Runs

    conn = connect(pg_url)
    init_db(conn)
    keys = [_scored(conn, n, "agent_llm", [1.0 - n / 20] * 3) for n in range(12)]
    conn.execute("UPDATE jobs SET score = 2.0 - id * 0.05, review_reason = NULL")
    monkeypatch.setattr(cal, "RATINGS_PATH", _sheet(tmp_path, [(k, "apply" if i < 4 else "maybe" if i < 8 else "skip")
                                                               for i, k in enumerate(keys)]))  # fmt: skip
    auth = {"Authorization": "Bearer " + "t" * 32}
    client = TestClient(create_app(token="t" * 32, db_url=pg_url, runs=Runs({}), packets_dir=tmp_path))
    v = client.get("/settings/score", headers=auth).json()
    assert v["ratings"] == 12 and v["next_in"] == 10 and v["mode"] == "auto"  # the sheet came in and was learned
    assert conn.execute("SELECT count(*) AS n FROM score_learning").fetchone()["n"] == 1
    assert [lv["stars"] for lv in v["levels"]] == [5, 4, 3, 2, 1] and sum(lv["jobs"] for lv in v["levels"]) == 12
    assert {lv["stars"] for lv in v["levels"] if lv["rated"]} == {5, 3, 1}
    assert [lv["resume"] for lv in v["levels"]] == [True, True, False, False, False]
    assert client.get("/settings/score", headers=auth).json()["ratings"] == 12  # the sheet comes in once
    manual = {"mode": "manual", "lines": [1.0, 1.2, 1.5, 1.8], "resume_from": 3}
    v = client.post("/settings/score", json=manual, headers=auth).json()
    assert v["mode"] == "manual" and [lv["from"] for lv in v["levels"][:4]] == [1.8, 1.5, 1.2, 1.0]
    assert v["resume_from"] == 3 and settings.load_resume_from() == 3
    bad = client.post("/settings/score", json={**manual, "lines": [1.5, 1.2, 1.5, 1.8]}, headers=auth)
    assert bad.status_code == 422
    v = client.post("/settings/score", json={"mode": "auto", "resume_from": 4}, headers=auth).json()
    assert v["mode"] == "auto" and v["hand_lines"] == [1.0, 1.2, 1.5, 1.8]
    job = client.get(f"/jobs/{keys[0]}", headers=auth).json()
    assert job["stars"] == stars(job["score"], learn.weights_in_use(conn).star_lines)
    conn.close()
    client.app.state.runs.stop_all()  # type: ignore[attr-defined]
