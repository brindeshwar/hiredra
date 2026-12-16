"""Tests for the version 2 profile reader: what it returns, and that each broken rule is refused with its line."""

from __future__ import annotations

from pathlib import Path

import pytest

from hiredra.profile import ProfileError
from hiredra.resume.__main__ import main as resume_main
from hiredra.resume.library import names_skill, read_library

PROFILE = Path(__file__).parent / "fixtures" / "profile_v2.md"


def test_it_reads_entries_points_and_printable_lines():
    lib = read_library(PROFILE)
    assert lib.header["name"] == "Ada Example" and lib.guidance == {"level": "fresher"}
    assert lib.never_claim == ["Production users"]
    assert lib.skills.tiers["working"] == ("docker", "embeddings")
    (job,) = lib.of_type("job")
    assert [p.id for p in job.points] == ["search-service", "old-service"]
    assert [p.id for p in job.lines] == ["search-service"]  # print: no keeps the other one out
    assert job.lines[0].pinned and job.lines[0].skills == ("python", "fastapi")
    (project,) = lib.of_type("project", "research")
    assert [(p.id, p.slot, p.angle) for p in project.lines] == [("scope-line", "scope", "impact")]


@pytest.mark.parametrize(
    ("old", "new", "why"),
    [
        ("# Profile", "# My profile", "must start with '# Profile'"),
        ("## Evidence", "## Hobbies", "unknown section 'Hobbies'"),
        ("## Evidence", "## Projects", "section 'Projects' appears twice"),
        ("- city: Example City", "- town: Example City", "unknown key 'town'"),
        ("- email: ada@example.com\n", "", "'email' is missing"),
        ("- type: job", "- type: gig", "type 'gig' is not one of"),
        ("- type: job", "- type: project", "belongs under '## Projects'"),
        ("- issuer: Example Org\n", "", "'issuer' is missing"),
        ("- dates: Aug 2026 - present", "- dates: Aug 2026-now", "must look like"),
        ("- order: 1", "- order: first", "is not a number"),
        ("#### old-service", "#### search-service", "point 'search-service' appears twice"),
        ("- how: FastAPI on PostgreSQL\n", "", "'how' is missing"),
        ("- slot: scope\n", "", "'slot' is missing"),
        ("- slot: scope", "- slot: intro", "slot 'intro' is not one of"),
        ("- angle: impact", "- angle:", "key 'angle' has no value"),
        ("- angle: impact", "- angle: impact\n- angle: data", "key 'angle' appears twice"),
        ("- angle: impact", "- angle: impact\nfree text", "unexpected line: 'free text'"),
        ("- skills: python, fastapi", "- skills: python, go", "skill 'go' is not in the Skills section"),
        ("- status: planned", "- status: planned\n- how: x\n- slot: core\n- angle: data\n- line: Adds alerts.",
         "a planned point can't have a printed line"),
        ("for a trusted partner", "behind a Rust gateway", "names 'rust', a Familiar skill"),
        ("docker, embeddings", "docker,, embeddings", "empty token"),
    ],
)  # fmt: skip
def test_each_broken_rule_is_refused(tmp_path, old, new, why):
    text = PROFILE.read_text(encoding="utf-8")
    assert old in text
    broken = tmp_path / "p.md"
    broken.write_text(text.replace(old, new, 1), encoding="utf-8")
    with pytest.raises(ProfileError, match="line ") as exc:
        read_library(broken)
    assert why in str(exc.value)


def test_a_skill_is_matched_as_a_whole_word():
    assert names_skill("keeps UUID v7 ids", "uuid-v7") and names_skill("the **Rust** gateway", "rust")
    assert not names_skill("trusted", "rust") and not names_skill("plain C++ code", "c")


def test_the_check_command_reports_the_bank_or_the_problems(tmp_path, capsys):
    assert resume_main(["check", "--profile", str(PROFILE)]) == 0
    assert "Pipeline: 1 printable line(s) (scope 1)" in capsys.readouterr().out
    broken = tmp_path / "p.md"
    broken.write_text(PROFILE.read_text(encoding="utf-8").replace("- type: job", "- type: gig"), encoding="utf-8")
    assert resume_main(["check", "--profile", str(broken)]) == 1
    assert "type 'gig'" in capsys.readouterr().out
