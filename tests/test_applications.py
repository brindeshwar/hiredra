"""Applications after the owner applied (decision #85): the state from the updates, the tracker, what needs the owner,
the tabs, the learning data in ``jobs.outcome``, and the routes of Home."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from hiredra import applications as apps
from hiredra.api.app import create_app
from hiredra.api.runs import Runs
from hiredra.autofill import batch
from hiredra.storage import connect, get_job, init_db, set_status, upsert_job

TOKEN = "t" * 32
AUTH = {"Authorization": f"Bearer {TOKEN}"}
D = date(2026, 12, 1)


def ups(*kinds):
    """Updates as entered, a day apart from ``D``; a kind may carry its detail as ``interview:system design``."""
    out = []
    for i, k in enumerate(kinds):
        kind, _, detail = k.partition(":")
        out.append(
            {"id": i + 1, "kind": kind, "detail": detail or None, "on_day": D + timedelta(days=i + 1), "at": None}
        )
    return out


def test_the_state_follows_the_updates_in_the_order_entered():
    assert apps.state([]).label == "Waiting"
    assert apps.state(ups("replied")).label == "Replied"
    st = apps.state(ups("replied", "interview:recruiter call", "passed", "interview", "note:read up"))
    assert st.label == "Interview, round 2" and [r.passed for r in st.rounds] == [True, False]
    assert st.rounds[0].detail == "recruiter call"
    assert apps.state(ups("interview", "offer")).label == "Offer"
    assert apps.state(ups("interview", "rejected")).label == "Rejected"
    assert apps.state(ups("no_answer", "replied")).label == "Replied"  # an update after an end opens it again
    assert apps.state(ups("offer", "hired")).stage == "hired"


def marks(steps):
    return [(s["label"], s["state"]) for s in steps]


def test_the_tracker_ticks_what_is_done_rings_the_current_step_and_crosses_an_end():
    assert marks(apps.tracker(D, apps.state([]))) == [
        ("Applied", "current"), ("Replied", "next"), ("Interview", "next"), ("Offer", "next"), ("Hired", "next")]  # fmt: skip
    two = apps.tracker(D, apps.state(ups("replied", "interview", "passed", "interview")))
    assert marks(two) == [("Applied", "done"), ("Replied", "done"), ("Round 1", "done"), ("Round 2", "current"),
                          ("Offer", "next"), ("Hired", "next")]  # fmt: skip
    ended = apps.tracker(D, apps.state(ups("replied", "interview", "rejected")))
    assert marks(ended) == [("Applied", "done"), ("Replied", "done"), ("Round 1", "done"), ("Rejected", "ended"),
                            ("Offer", "off"), ("Hired", "off")]  # fmt: skip
    assert ended[3]["day"] == D + timedelta(days=3)
    silent = apps.tracker(D, apps.state(ups("no_answer")))
    assert marks(silent)[:2] == [("Applied", "done"), ("No answer", "ended")]
    hired = apps.tracker(D, apps.state(ups("interview", "offer", "hired")))
    assert all(s["state"] == "done" for s in hired)
    straight = apps.tracker(D, apps.state(ups("interview")))  # a round without a reply first: the reply was implied
    assert straight[1] == {"label": "Replied", "day": None, "state": "done"}


def test_the_owner_is_asked_after_21_days_without_an_answer_7_after_an_interview_and_about_an_offer():
    assert apps.needs(apps.state([]), D, D + timedelta(days=20)) is None
    assert apps.needs(apps.state([]), D, D + timedelta(days=23)) == {
        "kind": "no_answer",
        "line": "No answer for 23 days",
    }
    rounds = apps.state(ups("interview"))  # the round was on D + 1
    assert apps.needs(rounds, D, D + timedelta(days=7)) is None
    assert (apps.needs(rounds, D, D + timedelta(days=8)) or {}).get("kind") == "interview"
    assert apps.needs(apps.state(ups("interview", "passed")), D, D + timedelta(days=30)) is None
    assert (apps.needs(apps.state(ups("offer")), D, D) or {}).get("kind") == "offer"
    assert apps.needs(apps.state(ups("rejected")), D, D + timedelta(days=60)) is None


def test_contacts_the_posting_names():
    text = "Write to Jane.Doe@acme.io or hr@acme.co.in. See linkedin.com/in/jane-doe/ and jane.doe@acme.io again."
    assert apps.posting_contacts(text) == ["Jane.Doe@acme.io", "hr@acme.co.in", "linkedin.com/in/jane-doe"]
    assert apps.posting_contacts(None) == []


@pytest.fixture()
def conn(pg_url):
    c = connect(pg_url)
    init_db(c)
    yield c
    c.close()


def _job(conn, n: int, status: str = "scored") -> str:
    key = f"greenhouse:{n}"
    upsert_job(conn, {"job_id": key, "url": f"https://x/{n}", "title": f"Engineer {n}", "company": "Acme",
                      "source": "greenhouse", "description": "Questions to hr@acme.io"})  # fmt: skip
    set_status(conn, key, status)
    return key


def job(conn, key: str) -> dict:
    got = get_job(conn, key)
    assert got is not None
    return got


def _applied(conn, n: int, days_ago: int = 0) -> str:
    key = _job(conn, n)
    batch.decide(conn, key, "applied", "thank-you page")
    conn.execute(
        "UPDATE job_events SET at = now() - make_interval(days => %s) WHERE to_status = 'applied' "
        "AND job_id = (SELECT id FROM jobs WHERE job_key = %s)",
        (days_ago, key),
    )
    return key


def test_updates_fill_the_learning_data_and_can_be_taken_back(conn):
    key = _applied(conn, 1, days_ago=4)
    first_day = apps.panel(conn, key)["applied"]
    got = apps.add_update(conn, key, "replied")
    assert got["label"] == "Replied" and job(conn, key)["status"] == "outcome"
    assert job(conn, key)["outcome"] == "reply"
    with pytest.raises(ValueError, match="no round"):
        apps.add_update(conn, key, "passed")
    got = apps.add_update(conn, key, "interview", "system design, 45 min", date(2026, 12, 22))
    assert got["label"] == "Interview, round 1" and got["can_pass"]
    assert got["history"][0] == {"id": got["last_update"], "day": date(2026, 12, 22),
                                 "text": "Round 1: system design, 45 min", "result": "waiting"}  # fmt: skip
    assert got["history"][-1]["text"] == 'Applied: "thank-you page"'
    apps.add_update(conn, key, "note", "  read up on their   product ")
    got = apps.add_update(conn, key, "no_answer")
    assert job(conn, key)["outcome"] == "silence" and got["notes"][0]["text"] == "read up on their product"
    with pytest.raises(ValueError, match="latest"):
        apps.take_back(conn, key, got["history"][1]["id"])  # the round: not the latest
    got = apps.take_back(conn, key, got["last_update"])
    assert got["label"] == "Interview, round 1" and job(conn, key)["outcome"] == "interview"
    for _ in range(2):
        got = apps.take_back(conn, key, got["last_update"])
    assert got["label"] == "Waiting" and job(conn, key)["status"] == "applied" and job(conn, key)["outcome"] is None
    assert got["applied"] == first_day and got["history"][-1]["text"] == 'Applied: "thank-you page"'  # not the way back
    assert got["notes"] and got["from_posting"] == ["hr@acme.io"]
    with pytest.raises(ValueError, match="text"):
        apps.add_update(conn, key, "note", "   ")
    with pytest.raises(ValueError):
        apps.add_update(conn, key, "lunch")


def test_home_counts_tabs_needs_and_skipped_jobs(conn):
    waiting = _applied(conn, 1, days_ago=25)
    talking = _applied(conn, 2, days_ago=3)
    apps.add_update(conn, talking, "interview")
    offer = _applied(conn, 3)
    apps.add_update(conn, offer, "offer")
    gone = _applied(conn, 4)
    apps.add_update(conn, gone, "rejected")
    skipped = _job(conn, 5)
    batch.decide(conn, skipped, "skipped", reason="too far")
    _job(conn, 6)  # only scored: not on Home
    h = apps.home(conn)
    by = {i["job_id"]: i for i in h["items"]}
    assert set(by) == {waiting, talking, offer, gone, skipped}
    assert h["summary"] == {"open": 3, "waiting": 1, "interviews": 1, "offer": 1, "closed": 2}
    assert by[waiting]["needs"] == {"kind": "no_answer", "line": "No answer for 25 days"}
    assert by[waiting]["tabs"] == ["active", "waiting"] and by[talking]["tabs"] == ["active", "interviews"]
    assert by[offer]["tabs"] == ["active", "interviews"]
    assert by[gone]["tabs"] == ["active", "closed"]  # ended under 24 hours ago, and no run since
    s = by[skipped]
    assert (s["label"], s["reason"], s["tabs"], s["needs"]) == ("Skipped", "too far", ["closed"], None)
    assert [(n["kind"], n["count"]) for n in h["needs"]] == [("no_answer", 1), ("offer", 1)]
    conn.execute("INSERT INTO runs (run_id, kind, started_at) VALUES ('W1', 'whole', %s)", (datetime.now(UTC),))
    assert {i["job_id"]: i for i in apps.home(conn)["items"]}[gone]["tabs"] == ["closed"]  # a run started since
    with pytest.raises(ValueError, match="skipped"):
        apps.add_update(conn, skipped, "replied")
    with pytest.raises(KeyError):
        apps.panel(conn, "greenhouse:6")


@pytest.fixture()
def api(pg_url, tmp_path):
    c = connect(pg_url)
    init_db(c)
    client = TestClient(create_app(token=TOKEN, db_url=pg_url, runs=Runs({}), packets_dir=tmp_path))
    yield client, c
    c.close()


def test_the_routes_of_home(api):
    client, c = api
    key = _applied(c, 1)
    assert client.get("/home").status_code == 401
    assert [i["job_id"] for i in client.get("/home", headers=AUTH).json()["items"]] == [key]
    r = client.post(f"/applications/{key}/update", json={"kind": "interview", "detail": "recruiter call",
                                                          "day": "2026-12-17"}, headers=AUTH)  # fmt: skip
    assert r.status_code == 200 and r.json()["label"] == "Interview, round 1"
    assert client.post(f"/applications/{key}/update", json={"kind": "lunch"}, headers=AUTH).status_code == 409
    r = client.post(f"/applications/{key}/contacts", json={"name": "Priya", "about": "recruiter"}, headers=AUTH)
    cid = r.json()["contacts"][0]["id"]
    r = client.post(f"/applications/{key}/contacts", json={"id": cid, "name": "Priya S.", "link": "x"}, headers=AUTH)
    assert r.json()["contacts"] == [{"id": cid, "name": "Priya S.", "about": None, "link": "x"}]
    last = client.get(f"/applications/{key}", headers=AUTH).json()["last_update"]
    assert client.post(f"/applications/{key}/take-back", json={"id": last}, headers=AUTH).json()["label"] == "Waiting"
    assert client.get("/applications/greenhouse:404", headers=AUTH).status_code == 404
