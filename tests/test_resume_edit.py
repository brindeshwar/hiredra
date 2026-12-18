"""Tests for changing the profile from the app: the check, the owner's approval of lines, saving, history, restore."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from hiredra.api.app import create_app
from hiredra.profile import ProfileError
from hiredra.resume import edit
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
    assert [(x.point, x.approved) for x in checked.new_lines] == [("nightly", False)]
    entry = _entry(profile, "Exporter")
    assert entry.lines == [] and entry.points[0].fields["line"] == LINE
    # taking "print: no" out by hand in the editor still needs the approval
    text = _text(profile, "Projects", "Exporter").replace("- print: no\n", "").replace("\n- print: no", "")
    again, _ = _save(profile, Edit("Projects", text, "Exporter"))
    assert [x.point for x in again.new_lines] == ["nightly"] and _entry(profile, "Exporter").lines == []
    _save(profile, Edit("Projects", text, "Exporter", approve=frozenset({"nightly"})))
    assert [p.line for p in _entry(profile, "Exporter").lines] == [LINE]


def test_print_yes_does_not_get_past_the_approval(profile):
    _save(profile, Edit("Projects", NEW.replace("- slot: scope", "- print: yes\n- slot: scope")))
    assert _entry(profile, "Exporter").lines == []


def test_a_changed_line_needs_approval_again_and_an_old_one_does_not(profile):
    text = _text(profile, "Projects", "Pipeline")
    same, _ = _save(
        profile, Edit("Projects", text.replace("- what: Built a pipeline", "- what: Built a data pipeline"), "Pipeline")
    )
    assert [x.point for x in same.new_lines] == ["scope-line"]  # its "5 million" was never in its facts
    text = _text(profile, "Projects", "Pipeline")
    renamed = check(profile.read_bytes(), Edit("Projects", text.replace("### Pipeline", "### Loader"), "Pipeline"))
    assert renamed.new_lines == [] and renamed.result


@pytest.mark.parametrize(
    ("old", "new", "line", "why"),
    [
        ("### Exporter", "Here is your entry:\n### Exporter", 1, "must start with '### Name'"),
        ("- status: done", "- state: done", 5, "unknown key 'state'"),
        ("#### nightly", "## Skills\n#### nightly", 5, "only one entry at a time"),
        ("250 tables moved", "many tables moved", 5, "the number 250 is not in this point's"),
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
    assert waiting.new_skills == ["airflow", "spark"] and waiting.result is None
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
    assert checked["ok"] and checked["new_lines"][0]["approved"] and "+### Exporter" in checked["diff"]
    assert "result" not in checked and profile.read_bytes() == before
    saved = client.post("/profile/save", json=body, headers=auth).json()
    assert saved["saved"] and client.post("/profile/save", json=body, headers=auth).status_code == 409
    assert client.get("/profile/history", headers=auth).json()[0]["version"] == saved["version"]
    body = {"version": saved["version"], "base": client.get("/profile", headers=auth).json()["hash"]}
    assert client.post("/profile/restore", json=body, headers=auth).json() == {"ok": True, "skills_changed": False}
    assert profile.read_bytes() == before
    missing = {"section": "Projects", "name": "Nope", "text": "### Nope"}
    assert client.post("/profile/check", json=missing, headers=auth).status_code == 404
    profile.write_text("# Profile\n", encoding="utf-8")
    assert client.get("/profile", headers=auth).status_code == 422
