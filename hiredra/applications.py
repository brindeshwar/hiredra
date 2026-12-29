"""Applications after the owner applied (decision #85): their state, the steps of the tracker, what needs the owner, and
the updates the owner enters by hand. Code works everything out from the updates, in the order they were entered; no
model reads anything here, and nothing is sent anywhere.

An application is a job the owner marked applied (status ``applied``, or ``outcome`` once something happened). A job
the owner skipped is listed with them under Closed, where it can be brought back (#84).

Every change keeps ``jobs.outcome`` in step with the state (``reply``, ``interview``, ``offer``, ``hired``,
``rejected``, ``silence``, ``withdrew``), so the learning data of docs/scoring.md §7 fills as the owner applies.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

from hiredra.autofill.batch import SKIPPED
from hiredra.storage import add_note, record_outcome, set_status

KINDS = ("replied", "interview", "passed", "offer", "hired", "rejected", "no_answer", "withdrew", "note")
ENDS = ("hired", "rejected", "no_answer", "withdrew")
OUTCOME = {"waiting": None, "replied": "reply", "interview": "interview", "offer": "offer", "hired": "hired",
           "rejected": "rejected", "no_answer": "silence", "withdrew": "withdrew"}  # fmt: skip
LABEL = {"waiting": "Waiting", "replied": "Replied", "offer": "Offer", "hired": "Hired", "rejected": "Rejected",
         "no_answer": "No answer", "withdrew": "Withdrew", "skipped": "Skipped"}  # fmt: skip
#: what the owner is asked about, and after how many days
NO_ANSWER_DAYS, INTERVIEW_DAYS = 21, 7
#: an application that ended stays in Active this long, or until the next run starts
STAYS = timedelta(hours=24)
NEEDS = {
    "no_answer": ("No answer for 21 days or more", "Mark no answer, or keep waiting"),
    "interview": ("Interview: how did it go?", "No update for 7 days"),
    "offer": ("Offer waiting for your answer", ""),
}
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}")
_LINKEDIN = re.compile(r"(?:https?://)?(?:[a-z]{2,3}\.)?linkedin\.com/in/[\w%-]+/?", re.IGNORECASE)


@dataclass
class Round:
    number: int
    day: date
    detail: str | None
    passed: bool = False


@dataclass
class State:
    stage: str = "waiting"  # waiting | replied | interview | offer | hired | rejected | no_answer | withdrew
    replied: date | None = None
    rounds: list[Round] = field(default_factory=list)
    offer: date | None = None
    ended: tuple[str, date] | None = None  # (kind, day)
    ended_at: datetime | None = None  # when the end was entered
    last_day: date | None = None  # the latest day of any update but a note

    @property
    def label(self) -> str:
        if self.stage == "interview":
            return f"Interview, round {len(self.rounds)}"
        return LABEL[self.stage]


def state(updates: list[dict]) -> State:
    """The state from the updates, in the order they were entered. An update after an end opens the application again
    (marked no answer, then they replied)."""
    st = State()
    for u in updates:
        kind, day = u["kind"], u["on_day"]
        if kind == "note":
            continue
        st.last_day = max(st.last_day, day) if st.last_day else day
        if kind in ENDS:
            st.ended, st.ended_at = (kind, day), u.get("at")
            if kind == "hired":
                st.offer = st.offer or day
            continue
        st.ended = st.ended_at = None
        if kind == "replied":
            st.replied = st.replied or day
        elif kind == "interview":
            st.rounds.append(Round(len(st.rounds) + 1, day, u.get("detail")))
        elif kind == "passed" and st.rounds:
            st.rounds[-1].passed = True
        elif kind == "offer":
            st.offer = day
    if st.ended:
        st.stage = st.ended[0]
    elif st.offer:
        st.stage = "offer"
    elif st.rounds:
        st.stage = "interview"
    elif st.replied:
        st.stage = "replied"
    return st


def tracker(applied: date, st: State) -> list[dict]:
    """The steps left to right: ``done`` (with its day when known), ``current`` (the step the application is at),
    ``next``, ``ended`` (where it stopped) and ``off`` (after an end)."""
    steps = [{"label": "Applied", "day": applied}, {"label": "Replied", "day": st.replied}]
    steps += [{"label": f"Round {r.number}", "day": r.day} for r in st.rounds] or [{"label": "Interview", "day": None}]
    steps += [
        {"label": "Offer", "day": st.offer},
        {"label": "Hired", "day": st.ended[1] if st.ended and st.stage == "hired" else None},
    ]
    reached = {"waiting": 0, "replied": 1, "offer": len(steps) - 2, "hired": len(steps) - 1}.get(st.stage)
    if reached is None:  # an interview, or an end after whatever was reached last
        reached = 1 + len(st.rounds) if st.rounds else (1 if st.replied else 0)
        if st.offer:
            reached = len(steps) - 2
    for i, s in enumerate(steps):
        s["state"] = "done" if i < reached else "current" if i == reached else "next"
    if st.stage == "hired":
        steps[-1]["state"] = "done"
    elif st.ended:
        kind, day = st.ended
        steps[reached]["state"] = "done"
        rest = [{**s, "state": "off", "day": None} for s in steps[reached + 1 :] if s["label"] != "Interview"]
        steps = [*steps[: reached + 1], {"label": LABEL[kind], "day": day, "state": "ended"}, *rest]
    return steps


def needs(st: State, applied: date, today: date) -> dict | None:
    """What the owner is asked about this application, if anything: its reason, the line on its row and its kind."""
    since = (today - max(applied, st.last_day or applied)).days
    if st.stage == "waiting" and since >= NO_ANSWER_DAYS:
        return {"kind": "no_answer", "line": f"No answer for {since} days"}
    if st.stage == "interview" and not st.rounds[-1].passed and since >= INTERVIEW_DAYS:
        return {"kind": "interview", "line": "Interview: how did it go?"}
    if st.stage == "offer":
        return {"kind": "offer", "line": "Offer waiting for your answer"}
    return None


def _day(at: datetime | None) -> date:
    return (at or datetime.now(UTC)).astimezone().date()


def _rows(conn, where: str = "", params: tuple = ()) -> list[dict]:
    rows = conn.execute(
        "SELECT j.id, j.job_key, j.title, j.company, j.location, j.status, j.status_detail, j.status_changed_at, "
        "       a.at AS applied_at, a.detail AS applied_detail "
        "FROM jobs j LEFT JOIN LATERAL (SELECT e.at, e.detail FROM job_events e WHERE e.job_id = j.id "
        "     AND e.kind = 'status' AND e.to_status = 'applied' AND e.from_status IS DISTINCT FROM 'outcome' ORDER BY e.at DESC, e.id DESC LIMIT 1) a ON true "
        "WHERE (j.status IN ('applied', 'outcome') OR (j.status = 'dropped' AND j.status_detail LIKE %s))" + where,
        (f"{SKIPPED}%", *params),
    ).fetchall()
    return [dict(r) for r in rows]


def _updates(conn, ids: list[int]) -> dict[int, list[dict]]:
    out: dict[int, list[dict]] = {i: [] for i in ids}
    for r in conn.execute(
        "SELECT id, job_id, kind, detail, on_day, at FROM application_updates WHERE job_id = ANY(%s) ORDER BY id",
        (ids,),
    ):
        out[r["job_id"]].append(dict(r))
    return out


def _item(row: dict, updates: list[dict], today: date, last_run: datetime | None) -> dict:
    now = datetime.now(UTC)
    if row["status"] == "dropped":
        reason = row["status_detail"][len(SKIPPED) :].lstrip(": ").strip()
        return {"job_id": row["job_key"], "title": row["title"], "company": row["company"], "location": row["location"],
                "stage": "skipped", "label": "Skipped", "reason": reason or None, "applied": None,
                "day": _day(row["status_changed_at"]), "needs": None, "tabs": ["closed"]}  # fmt: skip
    st = state(updates)
    applied = _day(row["applied_at"] or row["status_changed_at"])
    ended = st.ended is not None
    recent = (
        ended and st.ended_at is not None and now - st.ended_at < STAYS and (last_run is None or last_run < st.ended_at)
    )
    tabs = (["active"] if not ended or recent else []) + (
        ["waiting"] if st.stage in ("waiting", "replied") else ["interviews"] if st.stage in ("interview", "offer") else []
    ) + (["closed"] if ended else [])  # fmt: skip
    return {"job_id": row["job_key"], "title": row["title"], "company": row["company"], "location": row["location"],
            "stage": st.stage, "label": st.label, "reason": None, "applied": applied, "day": applied,
            "needs": needs(st, applied, today), "tabs": tabs}  # fmt: skip


def _last_run(conn) -> datetime | None:
    row = conn.execute("SELECT max(started_at) FROM runs WHERE kind = 'whole'").fetchone()
    return row[0] if row else None


def home(conn, today: date | None = None) -> dict:
    """Every application and skipped job, the summary counts and the "Needs you" rows, for the Home page."""
    today = today or date.today()
    rows = _rows(conn)
    ups = _updates(conn, [r["id"] for r in rows])
    last_run = _last_run(conn)
    items = [_item(r, ups[r["id"]], today, last_run) for r in rows]
    items.sort(key=lambda i: (i["day"], i["job_id"]), reverse=True)
    stage = lambda *s: sum(1 for i in items if i["stage"] in s)  # noqa: E731
    summary = {"open": stage("waiting", "replied", "interview", "offer"), "waiting": stage("waiting", "replied"),
               "interviews": stage("interview"), "offer": stage("offer"),
               "closed": sum(1 for i in items if "closed" in i["tabs"])}  # fmt: skip
    asked = [
        {"kind": k, "count": n, "title": NEEDS[k][0], "hint": NEEDS[k][1]}
        for k in NEEDS
        if (n := sum(1 for i in items if i["needs"] and i["needs"]["kind"] == k))
    ]
    return {"summary": summary, "needs": asked, "items": items, "last_run": last_run}


def _one(conn, job_key: str) -> tuple[dict, list[dict]]:
    rows = _rows(conn, " AND j.job_key = %s", (job_key,))
    if not rows:
        raise KeyError(job_key)
    return rows[0], _updates(conn, [rows[0]["id"]])[rows[0]["id"]]


def posting_contacts(text: str | None) -> list[str]:
    """E-mail addresses and LinkedIn profiles the posting itself names, in order, without repeats."""
    found = [m.group(0).rstrip("/.") for m in (*_EMAIL.finditer(text or ""), *_LINKEDIN.finditer(text or ""))]
    seen: dict[str, str] = {}
    for f in found:
        seen.setdefault(f.lower(), f)
    return list(seen.values())[:5]


def _timeline(row: dict, st: State, updates: list[dict], applied: date) -> list[dict]:
    """The application's history, newest first; ``last`` marks the one update that can be taken back."""
    said = (row["applied_detail"] or "").removeprefix("confirmed:").strip()
    out = [{"id": None, "day": applied, "text": f'Applied: "{said}"' if said else "Applied", "result": None}]
    rounds = iter(st.rounds)
    text = {"replied": "They replied", "offer": "Got an offer", "hired": "Hired", "rejected": "Rejected",
            "no_answer": "No answer", "withdrew": "You withdrew"}  # fmt: skip
    for u in updates:
        if u["kind"] in ("note", "passed"):
            continue
        if u["kind"] == "interview":
            r = next(rounds)
            words = f"Round {r.number}: {r.detail}" if r.detail else f"Round {r.number}"
            out.append(
                {"id": u["id"], "day": u["on_day"], "text": words, "result": "passed" if r.passed else "waiting"}
            )
        else:
            out.append({"id": u["id"], "day": u["on_day"], "text": text[u["kind"]], "result": None})
    return out[::-1]


def panel(conn, job_key: str, today: date | None = None) -> dict:
    """One application for its panel: the tracker, the history, the notes and the contacts."""
    row, updates = _one(conn, job_key)
    if row["status"] == "dropped":
        raise ValueError("a skipped job has no application to show")
    today = today or date.today()
    st = state(updates)
    applied = _day(row["applied_at"] or row["status_changed_at"])
    desc = conn.execute("SELECT description FROM jobs WHERE id = %s", (row["id"],)).fetchone()[0]
    contacts = conn.execute(
        "SELECT id, name, about, link FROM application_contacts WHERE job_id = %s ORDER BY id", (row["id"],)
    ).fetchall()
    last = next((u["id"] for u in reversed(updates) if u["kind"] != "note"), None)
    return {
        **_item(row, updates, today, _last_run(conn)),
        "tracker": tracker(applied, st),
        "can_pass": st.stage == "interview" and not st.rounds[-1].passed,
        "history": _timeline(row, st, updates, applied),
        "last_update": last,
        "notes": [{"day": u["on_day"], "text": u["detail"]} for u in reversed(updates) if u["kind"] == "note"],
        "contacts": [dict(c) for c in contacts],
        "from_posting": posting_contacts(desc),
    }


def _sync(conn, job_key: str) -> None:
    """``jobs.outcome`` and the status follow the state: ``outcome`` once something happened, else ``applied``."""
    row, updates = _one(conn, job_key)
    want = OUTCOME[state(updates).stage]
    current = conn.execute("SELECT outcome FROM jobs WHERE id = %s", (row["id"],)).fetchone()[0]
    if want != current:
        if want:
            record_outcome(conn, job_key, want)
        else:
            conn.execute("UPDATE jobs SET outcome = NULL, outcome_at = NULL, outcome_detail = NULL WHERE id = %s",
                         (row["id"],))  # fmt: skip
            add_note(conn, job_key, "outcome: taken back")
    status = "outcome" if want else "applied"
    if row["status"] != status:
        set_status(conn, job_key, status, detail="application update")


def add_update(conn, job_key: str, kind: str, detail: str = "", on_day: date | None = None) -> dict:
    """Record what the owner says happened. ValueError when it does not fit the application."""
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {KINDS}")
    row, updates = _one(conn, job_key)
    if row["status"] == "dropped":
        raise ValueError("only an application takes updates: this job was skipped")
    words = " ".join(detail.split())[:300] or None
    if kind == "note" and not words:
        raise ValueError("a note needs its text")
    st = state(updates)
    if kind == "passed" and not (st.stage == "interview" and not st.rounds[-1].passed):
        raise ValueError("there is no round waiting for its result")
    with conn.transaction():
        conn.execute(
            "INSERT INTO application_updates (job_id, kind, detail, on_day) VALUES (%s, %s, %s, %s)",
            (row["id"], kind, words, on_day or date.today()),
        )
        if kind != "note":
            _sync(conn, job_key)
    return panel(conn, job_key)


def take_back(conn, job_key: str, update_id: int) -> dict:
    """Remove the latest update but a note, entered by mistake. ValueError for any other."""
    row, updates = _one(conn, job_key)
    last = next((u["id"] for u in reversed(updates) if u["kind"] != "note"), None)
    if last is None or last != update_id:
        raise ValueError("only the latest update can be taken back")
    with conn.transaction():
        conn.execute("DELETE FROM application_updates WHERE id = %s AND job_id = %s", (update_id, row["id"]))
        _sync(conn, job_key)
    return panel(conn, job_key)


def save_contact(conn, job_key: str, name: str, about: str = "", link: str = "", contact_id: int | None = None) -> dict:
    """Add a contact, or change the one with ``contact_id``."""
    row, _ = _one(conn, job_key)
    name = " ".join(name.split())[:120]
    if not name:
        raise ValueError("a contact needs a name")
    about_, link_ = " ".join(about.split())[:200] or None, link.strip()[:300] or None
    if contact_id is None:
        conn.execute(
            "INSERT INTO application_contacts (job_id, name, about, link) VALUES (%s, %s, %s, %s)",
            (row["id"], name, about_, link_),
        )
    elif not conn.execute(
        "UPDATE application_contacts SET name = %s, about = %s, link = %s WHERE id = %s AND job_id = %s RETURNING id",
        (name, about_, link_, contact_id, row["id"]),
    ).fetchone():
        raise KeyError(f"no contact {contact_id}")
    return panel(conn, job_key)
