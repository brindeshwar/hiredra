"""The whole run from one button (decision #82): the rounds, stopping, going on, and what the app is shown."""

from __future__ import annotations

import time

import pytest

from hiredra.api.runs import Runs
from hiredra.api.whole import ROUND, WholeRun
from hiredra.storage import connect, init_db


@pytest.fixture()
def conn(pg_url):
    c = connect(pg_url)
    init_db(c)
    yield c
    c.close()


@pytest.fixture()
def make(pg_url, conn, tmp_path):
    """``make(find=code, ...)``: a run whose stages write their name to a list; code replaces a stage's own."""
    made = []
    said = tmp_path / "said.txt"

    def note(name):
        return f"import sys; open(r'{said}', 'a').write(' '.join(['{name}', *sys.argv[1:]]) + chr(10))"

    def build(every_s=60.0, **code):
        stages = {s: ["-c", note(s) + "\n" + code.get(s, "")] for s in ("find", *ROUND, "audit")}
        run = WholeRun(Runs(stages), pg_url, every_s=every_s)
        made.append(run)
        return run

    yield build, lambda: said.read_text().split("\n")[:-1] if said.exists() else []
    for run in made:
        run.stop()


def _until(what, seconds=30.0):
    end = time.monotonic() + seconds
    while not what():
        assert time.monotonic() < end, "waited too long"
        time.sleep(0.05)


def test_a_round_follows_the_search_and_the_audit_ends_it(make, conn):
    build, said = make
    run = build()
    assert run.view(conn, 1.0) == {"state": "never"}
    run.start()
    with pytest.raises(RuntimeError, match="already going"):
        run.start()
    _until(lambda: not run.running)
    assert said() == ["find", *ROUND, "audit"]
    view = run.view(conn, 1.0)
    assert (view["state"], view["rounds"], view["problems"], view["good"]) == ("done", 1, {}, 0)
    assert conn.execute("SELECT status FROM runs WHERE kind = 'whole'").fetchone()[0] == "ok"
    run.start()  # pressed again: a run of its own
    _until(lambda: not run.running)
    assert conn.execute("SELECT count(*) FROM runs WHERE kind = 'whole'").fetchone()[0] == 2


def test_rounds_come_while_the_search_still_goes(make, conn, tmp_path):
    build, said = make
    enough = tmp_path / "enough"
    search = f"import time, os\nwhile not os.path.exists(r'{enough}'): time.sleep(0.05)\nopen(r'{enough}x', 'w')"
    run = build(every_s=0.1, find=search)
    run.start()
    _until(lambda: run.view(conn, 1.0)["rounds"] >= 2)
    view = run.view(conn, 1.0)
    assert view["state"] == "running" and view["searching"] and not (tmp_path / "enoughx").exists()
    enough.touch()
    _until(lambda: not run.running)
    order = said()
    assert order[0] == "find" and order[-1] == "audit" and order.count("filter") >= 3  # the last round came after it
    assert order[1:-1] == [*ROUND] * (len(order[1:-1]) // len(ROUND))


def test_a_stage_that_fails_is_told_and_forgotten_once_it_works(make, conn, tmp_path):
    build, said = make
    flag = tmp_path / "failed-once"
    once = f"import os\nif not os.path.exists(r'{flag}'): open(r'{flag}', 'w'); print('m STOPPED (net): x'); print('n=0'); sys.exit(2)"
    hold = f"import time, os\nwhile not os.path.exists(r'{flag}'): time.sleep(0.05)\ntime.sleep(1)"
    run = build(every_s=0.1, find=hold, extraction=once, audit="sys.exit(1)")
    run.start()
    _until(lambda: "extraction" in run.view(conn, 1.0).get("problems", {}))
    assert run.view(conn, 1.0)["problems"]["extraction"] == "m STOPPED (net): x"  # its reason, not its last line
    _until(lambda: not run.running)
    view = run.view(conn, 1.0)
    assert view["state"] == "done" and view["problems"] == {"audit": "exit code 1"}
    assert said()[2:4] == ["extraction", "sync"]  # the round went on
    assert conn.execute("SELECT status FROM runs WHERE kind = 'whole'").fetchone()[0] == "partial"


def test_stop_ends_the_processes_and_the_next_start_goes_on(make, conn, tmp_path):
    build, said = make
    beat = tmp_path / "beat"
    run = build(find=f"import time\nwhile True: open(r'{beat}', 'a').write('x'); time.sleep(0.05)")
    run.start()
    _until(beat.exists)
    run.stop()
    size = beat.stat().st_size
    time.sleep(0.5)
    assert not run.running and beat.stat().st_size == size  # the program itself is gone, not only its starter
    view = run.view(conn, 1.0)
    assert view["state"] == "stopped" and view["goes_on"] and said() == ["find"]

    conn.execute("INSERT INTO runs (run_id, kind, started_at) VALUES ('S', 'scoring', now())")  # what a search writes
    again = build()  # the app was opened again
    again.start()
    _until(lambda: not again.running)
    assert "find --resume" in said() and again.view(conn, 1.0)["state"] == "done"
    assert conn.execute("SELECT count(*) FROM runs WHERE kind = 'whole'").fetchone()[0] == 1


def test_a_stop_before_the_search_began_never_goes_on_with_an_older_search(make, conn):
    build, said = make
    conn.execute("INSERT INTO runs (run_id, kind, started_at) VALUES ('OLD', 'scoring', now() - interval '2 days')")
    run = build(find="import time; time.sleep(60)")
    run.start()
    _until(lambda: said() == ["find"])
    run.stop()
    again = build()
    again.start()
    _until(lambda: not again.running)
    assert said().count("find") == 2 and "find --resume" not in said()


def test_a_stop_after_the_search_never_searches_again(make, conn):
    build, said = make
    run = build(scoring="import time; time.sleep(60)")
    run.start()
    _until(lambda: "scoring" in said())
    _until(lambda: run.view(conn, 1.0)["step"] == "scoring")
    assert not run.view(conn, 1.0)["searching"]  # the search has ended; the app says what is done now
    run.stop()
    again = build()
    again.start()
    _until(lambda: not again.running)
    assert said().count("find") == 1 and said()[-7:] == [*ROUND, "audit"]


def test_an_old_unfinished_run_is_left_and_a_new_one_begins(make, conn):
    build, said = make
    conn.execute("INSERT INTO runs (run_id, kind, started_at) VALUES ('OLD', 'whole', now() - interval '21 hours')")
    run = build()
    assert run.view(conn, 1.0)["state"] == "stopped" and not run.view(conn, 1.0)["goes_on"]
    run.start()
    _until(lambda: not run.running)
    assert said()[0] == "find"
    assert dict(conn.execute("SELECT run_id = 'OLD', status FROM runs WHERE kind = 'whole'").fetchall()) == {
        True: "failed", False: "ok"}  # fmt: skip


def test_the_search_tells_how_far_it_is(make, conn):
    build, _ = make
    run = build(find="import time; time.sleep(60)")
    run.start()
    assert run.view(conn, 1.0)["seconds_left"] is None  # nothing to go by yet
    conn.execute(
        "INSERT INTO runs (run_id, kind, started_at, detail) VALUES ('S', 'scoring', now(), "
        '\'{"companies_done": [], "progress": {"done": 3, "total": 9, "reading": ["Acme"], "seconds_left": 600}}\')'
    )
    view = run.view(conn, 1.0)
    assert view["search"]["reading"] == ["Acme"] and view["seconds_left"] == 600


def test_the_box_shows_what_a_real_search_saves(make, conn, pg_url):
    from hiredra.sourcing.http import HttpClient, HttpConfig
    from hiredra.sourcing.orchestrator import run as search
    from hiredra.sourcing.provider import CompanyEntry, FetchContext
    from hiredra.sourcing.runstore import PgRunStore
    from tests.test_orchestrator import BeltConfig, FakeJobSpySource, FakeProvider, Pacing, RecordingSink, _config

    build, _ = make
    whole = build(find="import time; time.sleep(60)")
    whole.start()
    seen: list[dict] = []

    class Looks(PgRunStore):
        def checkpoint(self, run_id, **kw):
            super().checkpoint(run_id, **kw)
            seen.append(whole.view(conn, 1.0))

    store, ctx = connect(pg_url), FetchContext(http=HttpClient(HttpConfig()))
    try:
        search(
            _config(pacing=Pacing(workers=2), belt=BeltConfig()),
            companies=[CompanyEntry(name=n, provider="p", extra={"last_seconds": 400}) for n in ("Acme", "Globex")],
            sink_factory=lambda r: RecordingSink(), run_store=Looks(store), ctx=ctx, registry=(FakeProvider("p"),),
            jobspy_source=FakeJobSpySource(),
        )  # fmt: skip
    finally:
        ctx.http.close()
        store.close()
    said = [v["search"] for v in seen if v["search"]]
    assert said and said[-1]["total"] == 2 and said[-1]["done"] == 2
    assert set(said[0]["reading"]) <= {"Acme", "Globex", "Indeed and LinkedIn"} and said[0]["seconds_left"] == 400


def test_the_app_starts_stops_and_reads_it(make, pg_url, conn, tmp_path):
    from fastapi.testclient import TestClient

    from hiredra.api.app import create_app

    build, said = make
    stages = build(find="import time; time.sleep(60)").runs.stages
    head = {"Authorization": "Bearer " + "t" * 32}
    with TestClient(create_app(token="t" * 32, db_url=pg_url, runs=Runs(stages), packets_dir=tmp_path)) as client:
        assert client.get("/run").status_code == 401
        assert client.get("/run", headers=head).json() == {"state": "never"}
        assert client.post("/runs/new-packets", headers=head).status_code == 404  # the run's own
        assert client.post("/run", headers=head).json() == {"ok": True}
        assert client.post("/run", headers=head).status_code == 409
        assert client.post("/runs/filter", headers=head).status_code == 409  # one stage beside the run
        assert client.get("/run", headers=head).json()["state"] == "running"
        assert client.post("/run/stop", headers=head).json() == {"ok": True}
        assert client.get("/run", headers=head).json()["state"] == "stopped"
        client.post("/run", headers=head)
        _until(lambda: len(said()) >= 2)
        whole = client.app.state.whole  # type: ignore[attr-defined]
    assert not whole.running  # the app quit
