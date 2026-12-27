"""The Run page and the opened job (decisions #82, #83, #84): New and Earlier, the jobs waiting for a packet, the owner's
decisions, why a job fits, "Check if still open", and the routes the app calls."""

from __future__ import annotations

import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from hiredra import runlist, why
from hiredra.api.app import create_app
from hiredra.api.runs import Runs
from hiredra.autofill import batch
from hiredra.resume import packet
from hiredra.resume.__main__ import main as resume_main
from hiredra.storage import connect, get_events, get_job, init_db, set_status
from tests.test_resume_tailoring import LIBRARY, FakeBoards, _fake_build, _jobs

TOKEN = "t" * 32
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def _run_began(conn, *new):
    """A run from the Run button began an hour ago, and ``new`` were first scored after it."""
    conn.execute("INSERT INTO runs (run_id, kind, started_at) VALUES ('W1', 'whole', now() - interval '1 hour')")
    for key in new:
        conn.execute("UPDATE jobs SET status = 'extracted' WHERE job_key = %s", (key,))
        set_status(conn, key, "scored")
    return packet.new_since(conn)


@pytest.fixture()
def conn(pg_url):
    c = connect(pg_url)
    init_db(c)
    yield c
    c.close()


def keys_of(got):
    return [j["job_id"] for j in got["items"]]


def test_new_is_what_the_latest_run_scored_and_earlier_the_rest(conn):
    old, older, new1, new2, below = keys = _jobs(conn, 5)
    conn.execute("UPDATE jobs SET score = 0.2 WHERE job_key = %s", (below,))
    assert runlist.page(conn, "new", 1.0, None)["total"] == 0  # no run yet: everything is Earlier
    assert keys_of(runlist.page(conn, "earlier", 1.0, None)) == keys[:4]
    since = _run_began(conn, new1, new2, below)
    conn.execute("UPDATE jobs SET status = 'tailored' WHERE job_key = %s", (new2,))
    conn.execute("UPDATE jobs SET first_seen_at = now() - interval '5 days' WHERE job_key = %s", (older,))
    new = runlist.page(conn, "new", 1.0, since)
    assert keys_of(new) == [new1, new2] and [j["ready"] for j in new["items"]] == [False, True]
    assert keys_of(runlist.page(conn, "earlier", 1.0, since)) == [old, older]
    assert keys_of(runlist.page(conn, "earlier", 1.0, since, found="3d")) == [old]  # found 5 days ago
    assert keys_of(runlist.page(conn, "earlier", 1.0, since, found="7d")) == [old, older]
    set_status(conn, new1, "applied")  # decided: off both lists
    assert keys_of(runlist.page(conn, "new", 1.0, since)) == [new2]
    two = runlist.page(conn, "earlier", 1.0, since, size=1, number=1)
    assert two["total"] == 2 and keys_of(two) == [older]
    with pytest.raises(ValueError):
        runlist.page(conn, "earlier", 1.0, since, found="1y")


def test_the_next_five_in_new_without_a_package_are_made_ahead(conn):
    earlier, *new = _jobs(conn, 9)
    since = _run_began(conn, *new)
    conn.execute("UPDATE jobs SET status = 'tailored' WHERE job_key = %s", (new[2],))
    assert runlist.ahead_of(conn, new[0], 1.0, since) == [new[1], *new[3:7]]
    assert runlist.ahead_of(conn, new[6], 1.0, since) == [new[7]]
    conn.execute("UPDATE jobs SET last_seen_at = now() - interval '20 days' WHERE job_key = %s", (new[4],))
    assert runlist.ahead_of(conn, new[0], 1.0, since) == [new[1], new[3], *new[5:8]]  # not seen for weeks: left out
    assert runlist.ahead_of(conn, earlier, 1.0, since) == []  # in Earlier only the job opened gets one


def test_a_job_opened_waits_before_the_ones_ahead(conn):
    a, b, c = _jobs(conn, 3)
    assert packet.want(conn, [b, c], ahead=True) == 2
    packet.want(conn, [a])
    packet.want(conn, [c])  # opened after it waited as one ahead: it moves up
    assert packet.take_wanted(conn) == (a, True)
    assert packet.take_wanted(conn) == (c, True)
    assert packet.take_wanted(conn) == (b, False)
    assert packet.take_wanted(conn) is None and not packet.wanted_open(conn)
    conn.execute("UPDATE packet_wants SET taken_at = now() - interval '20 minutes' WHERE job_id = "
                 "(SELECT id FROM jobs WHERE job_key = %s)", (c,))  # fmt: skip
    assert packet.wanted_open(conn) and packet.take_wanted(conn) == (c, True)  # its process died: taken again
    conn.execute("DELETE FROM packet_wants")
    packet.want(conn, [c, b], ahead=True)
    assert packet.take_wanted(conn) == (b, False)  # ahead: best score first, whatever order they were asked in
    conn.execute("DELETE FROM packet_wants")
    packet.want(conn, [b], ahead=True)
    asked: set[str] = set()
    jobs = packet.wanted_first(conn, iter([a]), asked)
    assert next(jobs) == b and asked == set()  # made ahead: not asked for by name

    def waiting():
        return {r[0] for r in conn.execute("SELECT j.job_key FROM packet_wants w JOIN jobs j ON j.id = w.job_id")}

    assert waiting() == {b}  # still on the list while it is made: the app keeps its loading sign
    packet.want(conn, [c])
    assert next(jobs) == c and waiting() == {c} and asked == {c}
    jobs.close()  # the run ends: the last one taken leaves the list
    assert waiting() == set()


def test_a_packet_run_makes_the_opened_job_first(pg_url, conn, tmp_path, monkeypatch):
    from hiredra import liveness

    first, second, opened = _jobs(conn, 3)
    monkeypatch.setattr(liveness, "BoardCheck", lambda **kw: FakeBoards())
    built = []
    _fake_build(monkeypatch, tmp_path, built)
    args = ["packets", "--wanted", "--db", pg_url, "--profile", str(LIBRARY)]
    assert resume_main(args) == 0 and built == []  # nothing waits
    packet.want(conn, [opened])
    assert resume_main(["packets", "--top", "2", "--db", pg_url, "--profile", str(LIBRARY)]) == 0
    assert [k for k, _ in built] == [opened, first]


def test_applied_and_skipped_need_no_batch_and_a_skip_can_be_undone(conn):
    scored, tailored, queued = _jobs(conn, 3)
    conn.execute("UPDATE jobs SET status = 'tailored' WHERE job_key = %s", (tailored,))
    conn.execute("INSERT INTO artifacts (job_id, kind, path, sha256) SELECT id, 'cv_docx', 'x', 'x' FROM jobs WHERE job_key = %s",
                 (tailored,))  # fmt: skip
    with pytest.raises(ValueError, match="short note"):
        batch.decide(conn, scored, "applied", "  ")
    assert batch.decide(conn, scored, "applied", "got the email")["status"] == "applied"
    assert batch.decide(conn, tailored, "skipped", reason="  wants  Go ")["status"] == "dropped"
    assert get_job(conn, tailored)["status_detail"] == "gate: skipped: wants Go"
    assert batch.bring_back(conn, tailored) == {"job_id": tailored, "status": "tailored"}
    with pytest.raises(ValueError, match="only a skipped job"):
        batch.bring_back(conn, scored)
    with pytest.raises(ValueError, match="put it in a batch"):
        batch.decide(conn, queued, "not_yet")  # the batch decisions still need a batch


def test_why_it_fits_says_it_in_plain_lines():
    job = {
        "score_features": {"domain_bucket": "agent_llm", "skills": [
            {"skill": "python", "req": "required", "nearest": "python", "band": "have"},
            {"skill": "fastapi", "req": "required", "nearest": "fastapi", "band": "have"},
            {"skill": "kubernetes", "req": "required", "nearest": "docker", "band": "adjacent"},
            {"skill": "go", "req": "good_to_have", "nearest": "rust", "band": "missing"},
        ]},
        "years_required": 2,
    }  # fmt: skip
    steps = {"agent_llm": 1.0, "backend": 0.5, "other": 0.0}
    assert why.reasons(job, steps)["lines"] == [
        "In your field: AI agents and LLMs",
        "You have 2 of the 4 skills",
        "Close: kubernetes (you have docker)",
        "Missing: go (nice to have)",
        "Asks 2 years",
    ]
    assert why.field_line("backend", steps) == "Near your field: backend"
    assert why.field_line("other", steps) == "Not your field: outside software"
    assert why.reasons({"score_features": None, "years_required": 0}, steps)["lines"] == ["Asks no experience"]


class ManyBoards:
    """Boards by job, read with a pause, counting how many of each platform are read at the same moment."""

    def __init__(self, states, platform_of, pause=0.15):
        self.states, self.platform_of, self.pause = states, platform_of, pause
        self.now, self.most, self.lock, self.skipped = {}, {}, threading.Lock(), []

    def board(self, job):
        if job["job_id"] not in self.platform_of:
            return "no board"
        name = self.platform_of[job["job_id"]]
        return f"{name}:{job['job_id']}", type("P", (), {"name": name})(), None

    def read(self, key, provider, entry, within=None):
        with self.lock:
            self.now[provider.name] = self.now.get(provider.name, 0) + 1
            self.most[provider.name] = max(self.most.get(provider.name, 0), self.now[provider.name])
        time.sleep(self.pause)
        with self.lock:
            self.now[provider.name] -= 1

    def skip(self, key):
        self.skipped.append(key)

    def state(self, job):
        found = self.board(job)
        if isinstance(found, str):
            return found
        return "unclear" if found[0] in self.skipped else self.states.get(job["job_id"], "open")


def test_check_takes_the_closed_jobs_off_and_keeps_the_unclear_ones(conn):
    gone, fine, unclear, indeed = keys = _jobs(conn, 4)
    boards = ManyBoards({gone: "gone", unclear: "unclear"}, {gone: "workday", fine: "workday", unclear: "lever"})
    lines = []
    got = runlist.check(conn, boards, keys, say=lambda s, **_: lines.append(s))
    assert got == {"open": 1, "closed": 1, "unclear": 2} and lines == ["checked 4 of 4"]  # no board: unclear
    assert [get_job(conn, k)["status"] for k in keys] == ["dropped", "scored", "scored", "scored"]


def test_a_board_still_waiting_when_time_is_up_is_not_read(conn):
    keys = _jobs(conn, 4)
    boards = ManyBoards({}, dict.fromkeys(keys, "workday"), pause=0.2)
    got = runlist.check(conn, boards, keys, say=lambda *_, **__: None, at_once={"workday": 1}, start_by=0.3)
    assert len(boards.skipped) == 2 and got == {"open": 2, "closed": 0, "unclear": 2}  # never read, never closed


def test_one_board_that_fails_never_stops_the_check(conn):
    broken, fine = keys = _jobs(conn, 2)
    boards = ManyBoards({}, {broken: "workday", fine: "lever"}, pause=0)
    real = boards.read

    def read(key, provider, entry, within=None):
        if provider.name == "workday":
            raise RuntimeError("unexpected")
        real(key, provider, entry)

    boards.read = read
    assert runlist.check(conn, boards, keys, say=lambda *_, **__: None) == {"open": 1, "closed": 0, "unclear": 1}


def test_check_reads_many_sites_at_once_within_each_platforms_share(conn):
    keys = _jobs(conn, 12)
    platform_of = {k: ("workday" if i < 6 else "lever") for i, k in enumerate(keys)}
    boards = ManyBoards({}, platform_of)
    t0 = time.time()
    got = runlist.check(conn, boards, keys, say=lambda *_, **__: None, workers=16, at_once={"workday": 2})
    took = time.time() - t0
    assert got["open"] == 12
    assert boards.most == {"workday": 2, "lever": 2}  # lever not named: 2
    assert took < 12 * 0.15 / 2  # one at a time would take 1.8 s


def test_each_platform_gets_the_belts_share_of_its_at_once():
    from hiredra.sourcing.config import load_run_config

    turns = runlist.platform_turns(load_run_config("config/scoring.yml").belt)
    # 6/s at 2 requests a second a board; 2.2/s and 0.6/s at the one a second Eightfold and Phenom keep
    assert turns == {"workday": 3, "eightfold": 2, "phenom": 1}


# ── the routes ──────────────────────────────────────────────────────────────────────────────────


@pytest.fixture()
def api(pg_url, tmp_path, conn):
    stages = {"wanted-packets": ["-c", "print('made')"], "open-check": ["-c", "print('CHECKED 0')"]}
    client = TestClient(create_app(token=TOKEN, db_url=pg_url, runs=Runs(stages), packets_dir=tmp_path))
    yield client, tmp_path
    client.app.state.runs.stop_all()


def _wait(client, stage):
    for _ in range(100):
        runs = [r for r in client.app.state.runs.all() if r.stage == stage]
        if runs and runs[0].state != "running":
            return runs[0]
        time.sleep(0.05)
    raise AssertionError(f"{stage} did not finish")


def test_opening_a_job_puts_it_and_the_next_ones_on_the_waiting_list(api, conn):
    client, _ = api
    earlier, *new = _jobs(conn, 4)
    _run_began(conn, *new)
    got = client.get("/run/jobs?section=new", headers=AUTH).json()
    assert [j["job_id"] for j in got["items"]] == new and got["making"] is False
    r = client.post(f"/jobs/{new[0]}/open", headers=AUTH).json()
    assert r == {"making": True, "ahead": 2, "problem": None}
    waiting = {row[0]: row[1] for row in conn.execute(
        "SELECT j.job_key, w.ahead FROM packet_wants w JOIN jobs j ON j.id = w.job_id")}  # fmt: skip
    assert waiting == {new[0]: False, new[1]: True, new[2]: True}
    assert _wait(client, "wanted-packets").state == "ok"
    assert client.post(f"/jobs/{earlier}/open", headers=AUTH).json()["ahead"] == 0
    assert client.get("/run/jobs?section=later", headers=AUTH).status_code == 400


def test_the_owner_decides_and_can_undo_a_skip(api, conn):
    client, _ = api
    job, other = _jobs(conn, 2)
    r = client.post(f"/jobs/{job}/decide", json={"decision": "skipped", "reason": "too far"}, headers=AUTH)
    assert r.status_code == 200 and get_job(conn, job)["status"] == "dropped"
    assert client.post(f"/jobs/{job}/back", headers=AUTH).json()["status"] == "scored"
    assert client.post(f"/jobs/{other}/decide", json={"decision": "applied"}, headers=AUTH).status_code == 409
    assert client.post(f"/jobs/{other}/decide", json={"decision": "deferred"}, headers=AUTH).status_code == 400
    assert client.post("/jobs/nope:1/decide", json={"decision": "skipped"}, headers=AUTH).status_code == 404


def test_why_lines_letter_and_a_wrong_line(api, conn, monkeypatch):
    from hiredra.resume import build

    client, root = api
    (job,) = _jobs(conn, 1)
    assert client.get(f"/jobs/{job}/why", headers=AUTH).json()["lines"][:2] == [
        "Near your field: backend", "You have 2 of the 2 skills"]  # fmt: skip
    folder = root / packet.folder_name(job)
    folder.mkdir()
    assert client.get(f"/packets/{job}/letter", headers=AUTH).status_code == 404
    assert client.get(f"/packets/{job}/thumbnail", headers=AUTH).status_code == 404
    letter = {
        "candidate": {"name": "A Person"},
        "company": "Acme",
        "role": "AI Engineer",
        "paragraphs": ["One.", "Two."],
    }
    (folder / "letter.json").write_text(json.dumps(letter), encoding="utf-8")
    choice = {"jobs": [{"name": "Acme", "lines": [{"point": "p1", "text": "Built **FastAPI** services"}]}]}
    (folder / "choice.json").write_text(json.dumps(choice), encoding="utf-8")
    got = client.get(f"/packets/{job}/letter", headers=AUTH).json()
    assert got["text"] == "One.\n\nTwo." and got["edited"] is False and got["name"] == "A Person"
    written = []
    monkeypatch.setattr(build, "write_cover", lambda letter, out: written.append(letter) or build.Rendered(
        out / "cover.docx", None, None, build.Layout(), note="no converter"))  # fmt: skip
    r = client.post(f"/packets/{job}/letter", json={"text": "My own words.\n\n  Second   one. \n\n"}, headers=AUTH)
    assert r.json() == {"ok": True, "pdf": False, "note": "no converter"}
    assert written[0].paragraphs == ["My own words.", "Second one."]
    assert client.get(f"/packets/{job}/letter", headers=AUTH).json()["edited"] is True
    assert client.post(f"/packets/{job}/letter", json={"text": " \n "}, headers=AUTH).status_code == 400
    lines = client.get(f"/packets/{job}/lines", headers=AUTH).json()
    assert lines == [{"entry": "Acme", "point": "p1", "text": "Built FastAPI services"}]
    assert client.post(f"/jobs/{job}/wrong-line", json=lines[0], headers=AUTH).json() == {"ok": True}
    notes = [e["detail"] for e in get_events(conn, job) if e["kind"] == "note"]
    assert "wrong line: Acme: p1: Built FastAPI services" in notes and "packet: letter edited by the owner" in notes


def test_the_open_check_runs_on_its_own_and_not_during_the_run(api):
    client, _ = api
    r = client.post("/run/check", headers=AUTH)
    assert r.status_code == 200 and r.json()["stage"] == "open-check"
    assert _wait(client, "open-check").state == "ok"
    assert client.get("/run/check", headers=AUTH).json()["log"] == ["CHECKED 0"]
    client.app.state.whole._thread = type("Alive", (), {"is_alive": lambda self: True})()
    assert client.post("/run/check", headers=AUTH).status_code == 409
    client.app.state.whole._thread = None


def test_a_failing_packet_process_is_not_started_again_and_again(pg_url, tmp_path, conn):
    fails = {"wanted-packets": ["-c", "import sys; print('NOT RUN: the profile could not be read'); sys.exit(1)"]}
    client = TestClient(create_app(token=TOKEN, db_url=pg_url, runs=Runs(fails), packets_dir=tmp_path))
    try:
        (job,) = _jobs(conn, 1)
        assert client.post(f"/jobs/{job}/open", headers=AUTH).json()["making"] is True
        _wait(client, "wanted-packets")
        got = client.get("/run/jobs?section=earlier", headers=AUTH).json()
        assert got["making"] is False and got["problem"] == "NOT RUN: the profile could not be read"
        assert len(client.app.state.runs.all()) == 1  # not started again by the page asking
        client.post(f"/jobs/{job}/open", headers=AUTH)  # opening a job tries again
        assert len(client.app.state.runs.all()) == 2
    finally:
        client.app.state.runs.stop_all()
