"""Tests for changing the profile from the app: the check, the owner's approval of lines, saving, history, restore."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from hiredra.api.app import create_app
from hiredra.profile import ProfileError, parse_skills
from hiredra.resume import edit, prompts
from hiredra.resume.edit import Edit, check, digest, save
from hiredra.resume.library import Point, read_library
from hiredra.resume.line_rules import check_line

FIXTURE = Path(__file__).parent / "fixtures" / "profile_v2.md"
LINE = "Built a Python exporter that moves 250 tables into PostgreSQL every night so analysts start the day with fresh data."
NEW = f"""### Exporter
- type: project
- tagline: Nightly table exporter

#### nightly
- what: Built a nightly exporter
- proof: 250 tables moved every night
- how: Python and PostgreSQL
- skills: python, postgresql
- status: done
- slot: scope
- angle: impact
- line: {LINE}
"""


@pytest.fixture()
def profile(tmp_path) -> Path:
    p = tmp_path / "profile.md"
    p.write_bytes(FIXTURE.read_bytes().replace(b"\r\n", b"\n"))
    return p


def _save(path: Path, e: Edit, **kw):
    return save(e, base=digest(path.read_bytes()), path=path, today=date(2026, 12, 18), **kw)


def _entry(path: Path, name: str):
    return next((e for e in read_library(path).entries if e.name == name), None)


def _text(path: Path, section: str, name: str) -> str:
    found = next(s for s in edit.view(path)["sections"] if s["section"] == section)
    return next(e["text"] for e in found["entries"] if e["name"] == name)


def test_an_approved_line_is_printable_and_the_rest_of_the_file_is_untouched(profile):
    before = profile.read_text(encoding="utf-8")
    checked, version = _save(profile, Edit("Projects", NEW, approve=frozenset({"nightly"})))
    assert version and checked.problems == [] and not checked.skills_changed
    assert [p.line for p in _entry(profile, "Exporter").lines] == [LINE]
    after = profile.read_text(encoding="utf-8")
    assert after.replace("\n" + NEW, "", 1) == before.replace("- updated: 2026-12-12", "- updated: 2026-12-18")


def test_an_unapproved_line_is_kept_but_can_never_be_printed(profile):
    checked, _ = _save(profile, Edit("Projects", NEW))
    assert [(x.point, x.fresh) for x in checked.lines] == [("nightly", True)]
    entry = _entry(profile, "Exporter")
    assert entry.lines == [] and entry.points[0].fields["line"] == LINE
    # taking "print: no" out by hand in the editor still needs the approval
    text = _text(profile, "Projects", "Exporter").replace("- print: no\n", "").replace("\n- print: no", "")
    again, _ = _save(profile, Edit("Projects", text, "Exporter"))
    assert _entry(profile, "Exporter").lines == []
    # later it only needs the approval: no row is taken out by hand
    held = _text(profile, "Projects", "Exporter")
    assert "- print: no" in held
    _save(profile, Edit("Projects", held, "Exporter", approve=frozenset({"nightly"})))
    assert [p.line for p in _entry(profile, "Exporter").lines] == [LINE]
    # and leaving it out of the set takes it off again, the facts kept
    _save(profile, Edit("Projects", _text(profile, "Projects", "Exporter"), "Exporter", approve=frozenset()))
    assert _entry(profile, "Exporter").lines == [] and _entry(profile, "Exporter").points[0].fields["line"] == LINE


def test_a_held_line_that_may_not_be_claimed_stays_held(profile):
    text, before = _text(profile, "Experience", "Acme Labs"), profile.read_bytes()
    lines = check(before, Edit("Experience", text, "Acme Labs")).lines
    assert [(x.point, x.printed) for x in lines] == [("search-service", True), ("old-service", False)]
    checked, version = _save(profile, Edit("Experience", text, "Acme Labs", approve=frozenset({"old-service"})))
    assert version is None and any("a Familiar skill" in p["why"] for p in checked.problems)


def test_print_yes_does_not_get_past_the_approval(profile):
    _save(profile, Edit("Projects", NEW.replace("- slot: scope", "- print: yes\n- slot: scope")))
    assert _entry(profile, "Exporter").lines == []


def test_a_line_whose_facts_changed_is_checked_again_and_an_untouched_one_is_not(profile):
    text = _text(profile, "Projects", "Pipeline")  # its "5 million" was never in its facts
    renamed = Edit(
        "Projects", text.replace("### Pipeline", "### Loader"), "Pipeline", approve=frozenset({"scope-line"})
    )
    checked = check(profile.read_bytes(), renamed)
    assert checked.blocked == [] and checked.result and not checked.lines[0].fresh
    new_facts = text.replace("- what: Built a pipeline", "- what: Built a data pipeline")
    checked, _ = _save(profile, Edit("Projects", new_facts, "Pipeline"))
    assert "the number 5 is not in" in checked.blocked[0] and _entry(profile, "Pipeline").lines == []


SECOND = """
#### alerts
- what: Added alerts
- proof: 3 people get them
- how: Python
- skills: python
- status: done
- slot: core
- angle: backend
"""
MERGED = "Built a Python exporter that moves 250 tables into PostgreSQL every night and alerts 3 people when a table is late."


def _with_two_points(profile) -> str:
    """Save "nightly" with its line; return the answer that adds "alerts" and one line telling both."""
    _save(profile, Edit("Projects", NEW, approve=frozenset({"nightly"})))
    return _text(profile, "Projects", "Exporter").replace(LINE, f"{MERGED}\n- covers: alerts") + "\n" + SECOND


def test_a_rewritten_line_tells_several_points(profile):
    answer = _with_two_points(profile)
    seen = check(profile.read_bytes(), Edit("Projects", answer, "Exporter"))
    assert seen.old_lines == [{"point": "nightly", "line": LINE}]
    assert [(x.line, x.covers, x.fresh, x.problems) for x in seen.lines] == [(MERGED, ("alerts",), True, [])]
    assert seen.uncovered == [] and seen.changes == [{"where": "alerts", "before": "", "after": "Added alerts (done)"}]
    untold = check(profile.read_bytes(), Edit("Projects", answer.replace("- covers: alerts\n", ""), "Exporter"))
    assert untold.uncovered == ["alerts"] and "the number 3 is not in" in untold.blocked[0]
    _save(profile, Edit("Projects", answer, "Exporter", approve=frozenset({"nightly"})))
    assert [p.line for p in _entry(profile, "Exporter").lines] == [MERGED]
    bad = check(profile.read_bytes(), Edit("Projects", answer.replace("covers: alerts", "covers: nope"), "Exporter"))
    assert "covers 'nope', which is not another point" in bad.problems[0]["why"]


def test_keeping_the_old_lines_still_saves_the_new_facts(profile):
    answer = _with_two_points(profile).replace("moved every night", "moved every night for 2 shops")
    checked, _ = _save(profile, Edit("Projects", answer, "Exporter", keep_old=True))
    entry = _entry(profile, "Exporter")
    assert checked.blocked == [] and [p.line for p in entry.lines] == [LINE]
    assert [p.id for p in entry.points] == ["nightly", "alerts"] and not entry.points[0].covers
    assert "for 2 shops" in entry.points[0].fields["proof"]
    # an answer that left out the point of a printed line can't take the line away
    only_new = "\n".join(answer.split("\n\n")[0].split("\n")) + "\n" + SECOND + "- line: " + LINE
    _save(profile, Edit("Projects", only_new, "Exporter", keep_old=True))
    entry = _entry(profile, "Exporter")
    assert {p.id for p in entry.points} == {"nightly", "alerts"} and [p.id for p in entry.lines] == ["nightly"]


def test_a_set_over_the_limit_is_refused(profile):
    answer = NEW.replace("- tagline", "- max-lines: 1\n- tagline") + SECOND + f"- line: {LINE.replace('250 ', '')}\n"
    both = frozenset({"nightly", "alerts"})
    checked, version = _save(profile, Edit("Projects", answer, approve=both))
    assert (
        version is None and "2 lines, and the limit is 1" in checked.blocked[0] and _entry(profile, "Exporter") is None
    )
    _save(profile, Edit("Projects", answer, approve=frozenset({"alerts"})))
    assert [p.id for p in _entry(profile, "Exporter").lines] == ["alerts"]
    raw = profile.read_bytes()
    assert "max-lines 'x' is not a number" in str(check(raw, Edit("Projects", answer.replace("x-lines: 1", "x-lines: x"), "Exporter")).problems)  # fmt: skip
    assert {e.name: e.max_lines for e in read_library(profile).entries if e.type in ("job", "project")} == {
        "Acme Labs": 4, "Pipeline": 5, "Exporter": 1}  # fmt: skip


@pytest.mark.parametrize(
    ("old", "new", "line", "why"),
    [
        ("### Exporter", "Here is your entry:\n### Exporter", 1, "must start with '### Name'"),
        ("- status: done", "- state: done", 5, "unknown key 'state'"),
        ("#### nightly", "## Skills\n#### nightly", 5, "only one entry at a time"),
        ("- tagline: Nightly table exporter\n", "", 1, "'tagline' is missing"),
        ("every night so", "every night with Rust so", 5, "a Familiar skill"),
    ],
)
def test_a_bad_answer_is_refused_by_line_and_nothing_is_written(profile, old, new, line, why):
    before = profile.read_bytes()
    text = NEW.replace(old, new)
    checked, version = _save(profile, Edit("Projects", text, approve=frozenset({"nightly"})))
    assert version is None and checked.result is None
    assert any(p["line"] == line and why in p["why"] for p in checked.problems), checked.problems
    assert profile.read_bytes() == before and edit.history(profile) == []


def test_a_code_fence_around_the_answer_is_removed(profile):
    checked = check(profile.read_bytes(), Edit("Projects", f"```markdown\n{NEW}```\n"))
    assert checked.result and checked.text.startswith("### Exporter") and "```" not in checked.text


def test_a_new_skill_waits_for_a_level_or_is_dropped(profile):
    text = NEW.replace("python, postgresql", "python, airflow, spark")
    waiting = check(profile.read_bytes(), Edit("Projects", text))
    assert waiting.new_skills == ["airflow", "spark"] and waiting.result is None and waiting.problems == []
    checked, _ = _save(
        profile, Edit("Projects", text, skills={"airflow": "working", "spark": "drop", "kafka": "strong"})
    )
    lib = read_library(profile)
    assert checked.skills_changed and lib.skills.tiers["working"] == ("docker", "embeddings", "airflow")
    assert "kafka" not in lib.skills.tiers["strong"]  # a level for a skill nobody used changes nothing
    assert _entry(profile, "Exporter").points[0].skills == ("python", "airflow")
    bad = check(profile.read_bytes(), Edit("Projects", NEW, skills={"a, b": "strong"}))
    assert bad.result is None and "not a skill name" in bad.problems[0]["why"]


def test_sections_without_entries_removal_and_where_a_new_entry_goes(profile):
    _save(profile, Edit("Never claim", "- Production users\n- Sole author"))
    assert read_library(profile).never_claim == ["Production users", "Sole author"]
    refused = check(profile.read_bytes(), Edit("Guidance", "- level: fresher\n## Skills"))
    assert refused.problems[0]["line"] == 2
    job = "### Beta Corp\n- type: job\n- titles: AI Engineer\n- dates: Dec 2026 - present"
    _save(profile, Edit("Experience", job))
    assert [e.name for e in read_library(profile).of_type("job")] == ["Beta Corp", "Acme Labs"]  # newest first
    original = profile.read_bytes()
    _save(profile, Edit("Projects", NEW))
    _save(profile, Edit("Projects", "", "Exporter"))
    assert profile.read_bytes() == original
    assert check(original, Edit("Projects", "")).problems and check(original, Edit("Skills", "")).problems


def test_the_changes_are_told_in_plain_words(profile):
    def told(section, text, name=None, **kw):
        checked = check(profile.read_bytes(), Edit(section, text, name, **kw))
        return [(c["where"], c["before"], c["after"]) for c in checked.changes]

    yes = frozenset({"nightly"})
    added = [("Exporter", "", "1 point, 1 approved line"), ("nightly", "", "Built a nightly exporter (done)")]
    assert told("Projects", NEW, approve=yes) == added
    _save(profile, Edit("Projects", NEW))
    held = _text(profile, "Projects", "Exporter")
    assert told("Projects", held, "Exporter") == []
    put_back = check(profile.read_bytes(), Edit("Projects", held, "Exporter", approve=yes))
    assert put_back.changes == [] and put_back.view()["changed"]  # lines are shown on their own, not as a change
    text = held.replace("### Exporter", "### Loader").replace("python, postgresql", "python, airflow")
    assert told("Projects", text, "Exporter", skills={"airflow": "working"}) == [
        ("name", "Exporter", "Loader"),
        ("nightly, skills", "python, postgresql", "python, airflow"),
        ("skill airflow", "", "working"),
    ]
    assert told("Projects", "", "Exporter") == [("Exporter", "1 point, 0 approved lines", "")]
    assert told("Never claim", "- Production users\n- Sole author") == [("", "", "- Sole author")]
    skills = next(s["text"] for s in edit.view(profile)["sections"] if s["section"] == "Skills")
    assert told("Skills", skills.replace("docker, ", "")) == [("skill docker", "working", "")]


def test_a_note_says_when_a_resume_would_leave_the_entry_off(profile):
    raw, both = (
        profile.read_bytes(),
        NEW + "\n" + NEW.split("\n\n")[1].replace("nightly", "daily").replace("scope", "core"),
    )
    note = lambda text, *approve: check(raw, Edit("Projects", text, approve=frozenset(approve))).notes  # noqa: E731
    assert "This one has 1" in note(both, "nightly")[0] and note(both, "nightly", "daily") == []
    assert (
        note(NEW.replace("- tagline", "- order: 2\n- tagline"), "nightly") == []
    )  # a fixed position is always printed
    job = "### Beta Corp\n- type: job\n- titles: AI Engineer\n- dates: Dec 2026 - present"
    assert "this job is left off" in check(raw, Edit("Experience", job)).notes[0]
    shown = check(raw, Edit("Projects", both))  # nothing chosen yet: the note is about the lines the screen shows
    assert [x.printed for x in shown.lines] == [True, True] and shown.notes == []


@pytest.mark.parametrize("kind", prompts.KINDS)
def test_the_example_in_each_prompt_is_an_answer_the_check_accepts(profile, kind):
    text = prompts.prompt(kind, parse_skills(profile))
    section = prompts.KINDS[kind]
    answer = text[text.index("```") : text.rindex("```") + 3]
    points = re.findall(r"^#### (.+)$", answer, re.MULTILINE)
    checked = check(
        profile.read_bytes(),
        Edit(
            section,
            answer,
            skills={"sql": "working"},
            approve=frozenset(re.findall(r"^#### (\S+)\n(?:- .*\n)*?- line:", answer, re.MULTILINE)),
        ),
    )
    assert checked.result and checked.notes == [] and checked.uncovered == [] and checked.blocked == []
    assert len(points) == (3 if points else 0) and len(checked.lines) == (2 if points else 0)
    assert all(x.warnings == [] for x in checked.lines), checked.lines
    assert "{" not in text and "ada@example.com" not in text and "Ada Example" not in text
    if points:  # the owner's own skill names, the Familiar ones apart
        claimable, familiar = text.split("never in a line:")
        assert "python, fastapi, postgresql, docker, embeddings" in claimable and "rust, uuid-v7" in familiar


def test_the_update_prompt_holds_the_facts_and_keeps_the_lines_apart(profile):
    """With the lines inside the entry a model sends them back as they are and merges nothing."""
    _save(profile, Edit("Projects", NEW + "- pin: yes\n" + SECOND, approve=frozenset({"nightly"})))
    now = _text(profile, "Projects", "Exporter")
    text = prompts.prompt("project", parse_skills(profile), **edit.for_update("Projects", "Exporter", profile))
    assert "to at most 5 points" in text and "so that at most 5 lines tell the work of all the points" in text
    assert "at most 4 points" in prompts.prompt("job", parse_skills(profile))
    assert text.endswith(f"```\n{now.replace(f'- line: {LINE}' + chr(10), '')}\n```\n") and "pin: yes" in text
    assert f'- nightly: "{LINE}"' in text and "tells these points: alerts." in text
    assert "Update its entry in my profile" in text and "Write its entry" not in text
    assert "Keep every point" in text and "{" not in text and "ada@example.com" not in text
    # the facts sent back with the same line change nothing
    answer = text[text.rindex("```\n###") :].replace("- pin: yes", f"- pin: yes\n- line: {LINE}")
    same = check(profile.read_bytes(), Edit("Projects", answer, "Exporter"))
    assert same.result and same.changes == [] and not same.lines[0].fresh
    plain = prompts.prompt("certification", parse_skills(profile), "### Some Badge\n- type: certification", 5)
    assert plain.endswith("```\n### Some Badge\n- type: certification\n```\n") and "printed today" not in plain


def test_an_answer_that_brings_nothing_new_says_so(profile):
    """An earlier answer pasted again looks like a new one, except that it holds no fact and no line of its own."""
    answer = _with_two_points(profile) + f"- line: {LINE.replace('250 ', '')}\n- print: no\n"
    _save(profile, Edit("Projects", answer, "Exporter", approve=frozenset({"nightly"})))
    saved, raw = _text(profile, "Projects", "Exporter"), profile.read_bytes()
    nothing = lambda text, **kw: any(
        "no new fact" in n for n in check(raw, Edit("Projects", text, "Exporter", **kw)).notes
    )  # noqa: E731
    again = saved.replace("\n- print: no", "")
    assert nothing(again) and not nothing(saved) and not nothing(saved, approve=frozenset({"alerts"}))
    assert not nothing(again.replace("3 people", "4 people")) and not nothing(
        again.replace("every night and", "daily and")
    )
    assert not nothing(again.replace("- covers: alerts\n", ""))
    dropped = saved.replace(f"\n- line: {LINE.replace('250 ', '')}\n- print: no", "")
    assert any("drops the unprinted ones kept for: alerts" in n for n in check(raw, Edit("Projects", dropped, "Exporter")).notes)  # fmt: skip


def test_a_finished_line_that_tells_unfinished_work_is_pointed_out(profile):
    answer = _with_two_points(profile)
    warned = lambda text: check(profile.read_bytes(), Edit("Projects", text, "Exporter")).lines[0].warnings  # noqa: E731
    open_work = answer[: answer.rindex("- status: done")] + "- status: in progress\n- slot: core\n- angle: backend\n"
    assert warned(answer) == [] and "also tells unfinished work (alerts)" in warned(open_work)[0]


def test_an_update_that_loses_a_point_says_so(profile):
    second = NEW.split("\n\n")[1].replace("nightly", "daily").replace("scope", "core")
    _save(profile, Edit("Projects", NEW + "\n" + second))
    assert "removes 1 point: daily." in check(profile.read_bytes(), Edit("Projects", NEW, "Exporter")).notes[0]


def test_history_and_an_exact_restore(profile):
    original = profile.read_bytes()
    _, version = _save(profile, Edit("Projects", NEW))
    changed = profile.read_bytes()
    assert [h["version"] for h in edit.history(profile)] == [version]
    assert edit.restore(version, base=digest(changed), path=profile) is False
    assert profile.read_bytes() == original  # byte for byte
    newest = edit.history(profile)[0]["version"]
    assert (profile.parent / "history" / f"{newest}.md").read_bytes() == changed  # and the restore can be undone
    (profile.parent / "history" / "notes.md").write_bytes(original)  # a file the app did not make
    for bad in ("nope", "notes", "../profile", "20260101T000000-000000", f"{version}\n", f"../history/{version}"):
        with pytest.raises(KeyError):
            edit.restore(bad, base=digest(original), path=profile)
    (profile.parent / "history" / f"{version}.md").write_text("# Profile\nbroken", encoding="utf-8")
    with pytest.raises(ProfileError):
        edit.restore(version, base=digest(original), path=profile)
    assert profile.read_bytes() == original


def test_a_file_changed_meanwhile_is_not_overwritten_and_no_change_writes_nothing(profile):
    stale = digest(profile.read_bytes())
    _save(profile, Edit("Projects", NEW))
    now = profile.read_bytes()
    with pytest.raises(edit.StaleProfile):
        save(Edit("Projects", "", "Exporter"), base=stale, path=profile)
    _, version = _save(profile, Edit("Projects", _text(profile, "Projects", "Exporter"), "Exporter"))
    assert version is None and profile.read_bytes() == now and len(edit.history(profile)) == 1


def test_the_line_rules():
    def rules(line, proof="250 tables and 21,054,159 rows", banned=("full-stack",)):
        return check_line(Point("p", 1, {"line": line, "what": "x", "proof": proof, "how": "y"}), banned)

    assert rules(LINE) == ([], [])
    assert rules(LINE.replace("250 tables", "**250** tables and 21 million rows"))[0] == []
    assert "30%" in rules(LINE.replace("250", "30%"))[0][0]
    assert "never be claimed" in rules(LINE.replace("Python", "full-stack"))[0][0]
    text = " ".join(rules("I leveraged a robust tool — it passed 250 tests, fixed bugs, and ran")[1])
    for part in ("words", "dash", "pronoun", "overused", "count of tests", "failure", "comma"):
        assert part in text


def test_the_api_checks_saves_and_restores(profile):
    auth = {"Authorization": "Bearer " + "t" * 32}
    client = TestClient(create_app(token="t" * 32, profile_path=profile))
    assert client.get("/profile").status_code == 401 and client.post("/profile/save", json={}).status_code == 401
    seen = client.get("/profile", headers=auth).json()
    assert [s["section"] for s in seen["sections"]][:4] == ["", "Guidance", "Never claim", "Skills"]
    body = {"section": "Projects", "text": NEW, "approve": ["nightly"], "base": seen["hash"]}
    before = profile.read_bytes()
    checked = client.post("/profile/check", json=body, headers=auth).json()
    assert (
        checked["ok"]
        and checked["lines"][0]["printed"]
        and checked["max_lines"] == 5
        and "+### Exporter" in checked["diff"]
    )
    assert "result" not in checked and profile.read_bytes() == before
    saved = client.post("/profile/save", json=body, headers=auth).json()
    assert saved["saved"] and client.post("/profile/save", json=body, headers=auth).status_code == 409
    assert "### Table Exporter" in client.get("/profile/prompt/project", headers=auth).json()["text"]
    assert client.get("/profile/prompt/nope", headers=auth).status_code == 422
    update = client.get("/profile/prompt/project", params={"name": "Exporter"}, headers=auth).json()["text"]
    assert "### Exporter" in update and "### Table Exporter" in update
    assert client.get("/profile/prompt/project", params={"name": "Nope"}, headers=auth).status_code == 404
    assert client.get("/profile/history", headers=auth).json()[0]["version"] == saved["version"]
    body = {"version": saved["version"], "base": client.get("/profile", headers=auth).json()["hash"]}
    assert client.post("/profile/restore", json=body, headers=auth).json() == {"ok": True, "skills_changed": False}
    assert profile.read_bytes() == before
    missing = {"section": "Projects", "name": "Nope", "text": "### Nope"}
    assert client.post("/profile/check", json=missing, headers=auth).status_code == 404
    profile.write_text("# Profile\n", encoding="utf-8")
    assert client.get("/profile", headers=auth).status_code == 422
