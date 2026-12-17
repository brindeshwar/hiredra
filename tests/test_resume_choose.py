"""Tests for choosing a résumé's lines and skills per job (code only): which lines, the bold, and the skills."""

from __future__ import annotations

from pathlib import Path

import pytest

from hiredra.profile import ProfileError
from hiredra.resume.choose import _covered, choose, choose_project, embolden, needs_from_features
from hiredra.resume.library import read_library
from hiredra.resume.settings import SkillDisplay

PROFILE = Path(__file__).parent / "fixtures" / "profile_v2.md"

GROUPS = """- level: fresher
- skill-group-1: Languages: python
- skill-group-2: Backend: fastapi, postgresql
"""

MORE_PROJECTS = """
### Search Tool
- type: project
- tagline: Example search tool

#### search-scope
- what: Built a search tool
- how: FastAPI
- skills: fastapi
- status: done
- slot: scope
- angle: skills
- line: Built a search tool with a FastAPI backend for 40 users.

#### search-vectors
- what: Added vector search
- how: Embeddings in PostgreSQL
- skills: embeddings, postgresql
- status: done
- slot: core
- angle: search
- line: Added vector search over embeddings stored in PostgreSQL, answering in 80 ms.

#### search-docker
- what: Packaged it
- how: Docker
- skills: docker
- status: done
- slot: core
- angle: infra
- line: Packaged the tool as one Docker image that starts in 3 seconds.

### Side Thing
- type: project
- tagline: Unrelated
- dates: Jan 2026 - Feb 2026

#### side-scope
- what: Made a thing
- how: Python
- skills: python
- status: done
- slot: scope
- angle: impact
- line: Made a small Python tool that renames 2,000 files.
"""

DISPLAY = SkillDisplay(
    categories=("Languages", "Backend", "Other"),
    category={"python": "Languages", "fastapi": "Backend", "postgresql": "Backend", "docker": "Backend"},
    name={"fastapi": "FastAPI", "postgresql": "PostgreSQL", "embeddings": "Embeddings", "docker": "Docker"},
)


def _profile(tmp_path) -> Path:
    text = PROFILE.read_text(encoding="utf-8").replace("- level: fresher\n", GROUPS)
    text = text.replace("## Evidence", MORE_PROJECTS.lstrip("\n") + "\n## Evidence")
    path = tmp_path / "profile.md"
    path.write_text(text, encoding="utf-8")
    return path


def _skill(skill, nearest=None, *, fit=1.0, req=True, band="have"):
    return {"skill": skill, "nearest": nearest or skill, "fit": fit, "w": 1.0 if req else 0.5,
            "req": "required" if req else "good_to_have", "band": band}  # fmt: skip


def _needs(*skills, domain="backend", text=""):
    return needs_from_features({"skills": list(skills), "domain_bucket": domain}, title="Job", description=text)


def test_core_skill_groups_are_read_and_only_claimable_skills_are_allowed(tmp_path):
    lib = read_library(_profile(tmp_path))
    assert lib.skill_groups == [("Languages", ["python"]), ("Backend", ["fastapi", "postgresql"])]
    bad = tmp_path / "bad.md"
    bad.write_text(_profile(tmp_path).read_text(encoding="utf-8").replace("Languages: python", "Languages: rust"))
    with pytest.raises(ProfileError, match="'rust' is not a Strong or Working skill"):
        read_library(bad)


def test_jobs_keep_their_fixed_lines_under_the_title_for_the_domain(tmp_path):
    lib = read_library(_profile(tmp_path))
    c = choose(lib, _needs(_skill("python"), domain="backend"), DISPLAY)
    (job,) = c.jobs
    assert job.title == "Software Engineer" and [x.point for x in job.lines] == ["search-service"]
    assert choose(lib, _needs(domain="other"), DISPLAY).jobs[0].title == "AI Engineer"
    assert choose(lib, _needs(domain="data"), DISPLAY).jobs[0].title == "Software Engineer"  # first as fallback


def test_projects_with_order_lead_then_the_best_match(tmp_path):
    lib = read_library(_profile(tmp_path))
    c = choose(lib, _needs(_skill("fastapi"), _skill("embeddings")), DISPLAY, max_projects=2)
    assert [p.entry.name for p in c.projects] == ["Pipeline", "Search Tool"]
    assert c.left_out == ["Side Thing"]


def test_inside_a_project_scope_first_then_the_best_variant_per_slot(tmp_path):
    lib = read_library(_profile(tmp_path))
    search = next(
        p for p in choose(lib, _needs(_skill("embeddings")), DISPLAY).projects if p.entry.name == "Search Tool"
    )
    assert [(x.slot, x.point) for x in search.lines] == [("scope", "search-scope"), ("core", "search-vectors")]
    search = next(p for p in choose(lib, _needs(_skill("docker")), DISPLAY).projects if p.entry.name == "Search Tool")
    assert [x.point for x in search.lines] == ["search-scope", "search-docker"]
    tool = next(e for e in lib.of_type("project") if e.name == "Search Tool")
    nothing = choose_project(tool, _needs(_skill("go", "python", fit=0.0, band="gap")), DISPLAY)
    assert [x.point for x in nothing.lines] == ["search-scope"]  # a slot with no match is left out


def test_bold_is_at_most_two_terms_and_old_bold_is_replaced():
    needs = _needs(_skill("fastapi"), _skill("postgresql"), _skill("python", req=False))
    line = "Built a **search** service in Python with FastAPI on PostgreSQL."
    assert (
        embolden(line, list(needs.skills), DISPLAY)
        == "Built a search service in Python with **FastAPI** on **PostgreSQL**."
    )
    used = {"fastapi"}
    assert (
        embolden(line, list(needs.skills), DISPLAY, used)
        == "Built a search service in **Python** with FastAPI on **PostgreSQL**."
    )


def test_skills_core_always_job_matches_first_and_never_a_skill_the_owner_lacks(tmp_path):
    lib = read_library(_profile(tmp_path))
    needs = _needs(
        _skill("postgresql"),  # core: moved to the front
        _skill("docker", req=False),  # Working, not core: added to the group of its category
        _skill("kubernetes", "docker", fit=0.6, band="adjacent"),  # close, but the owner lacks it: never printed
        _skill("rust"),  # Familiar: never printed
        text="We use PostgreSQL daily.",
    )
    groups = {g: [(i.text, i.source) for i in items] for g, items in choose(lib, needs, DISPLAY).skills}
    assert groups["Languages"] == [("python", "core")]
    assert groups["Backend"] == [("PostgreSQL", "core+job-required"), ("Docker", "job-nice"), ("FastAPI", "core")]
    assert not any(t.lower() in ("kubernetes", "rust") for items in groups.values() for t, _ in items)


def test_core_skills_keep_the_owner_spelling_and_an_added_one_takes_a_distinctive_posting_spelling(tmp_path):
    lib = read_library(_profile(tmp_path))
    plain = SkillDisplay(categories=DISPLAY.categories, category=DISPLAY.category, name={"fastapi": "FastAPI"})
    needs = _needs(_skill("postgresql"), _skill("embeddings"), text="POSTGRESQL and EMBEDDINGS daily")
    backend = [i.text for i in dict(choose(lib, needs, plain).skills)["Backend"]]
    assert backend == ["postgresql", "EMBEDDINGS", "FastAPI"]  # core keeps the owner's spelling, not the posting's
    needs = _needs(_skill("postgresql"), _skill("embeddings"), text="Embeddings are used daily")
    assert "embeddings" in [i.text for i in dict(choose(lib, needs, plain).skills)["Backend"]]  # a first word only


def test_an_added_skill_needs_a_printed_line_that_shows_it(tmp_path):
    lib = read_library(_profile(tmp_path))
    # Docker is claimable, but the Docker line loses its slot to the PostgreSQL line: nothing on the page shows it.
    needs = _needs(_skill("postgresql"), _skill("docker", req=False))
    assert "docker" not in [i.token for _, items in choose(lib, needs, DISPLAY).skills for i in items]
    needs = _needs(_skill("docker"))
    (docker,) = [i for _, items in choose(lib, needs, DISPLAY).skills for i in items if i.token == "docker"]
    assert docker.evidence == ("Search Tool / search-docker",)


def test_an_added_skill_must_fit_the_lines_the_core_group_takes(tmp_path):
    lib = read_library(_profile(tmp_path))
    needs = _needs(_skill("docker"))
    backend = dict(choose(lib, needs, DISPLAY).skills)["Backend"]  # "FastAPI, PostgreSQL" is 19 characters
    assert [i.token for i in backend] == ["docker", "fastapi", "postgresql"]
    backend = dict(choose(lib, needs, DISPLAY, line_chars=20).skills)["Backend"]
    assert [i.token for i in backend] == ["fastapi", "postgresql"]  # Docker would wrap to a second line


def test_an_added_skill_is_left_out_when_a_printed_one_already_covers_it():
    labels = {"machine learning"}
    printed = ["Vector Databases", "GitHub Actions", "LLM Evaluation", "AI Agents"]
    for text in ("Vector search", "GitHub", "LLMs", "Machine Learning"):
        assert _covered(text, labels, printed), text
    for text in ("AI Safety", "pytest", "Relational Databases"):
        assert not _covered(text, labels, printed), text


def test_a_project_ranks_by_the_job_skills_it_adds_to_the_page(tmp_path):
    retell = """
### Retell
- type: project
- tagline: The job again

#### retell-scope
- what: Rebuilt the job's service
- how: FastAPI
- skills: python, fastapi
- status: done
- slot: scope
- angle: skills
- line: Rebuilt a Python service with FastAPI for practice.

#### retell-core
- what: Added tests
- how: pytest
- skills: python, fastapi
- status: done
- slot: core
- angle: tests
- line: Tested the FastAPI service with 50 Python tests.
"""
    path = tmp_path / "p3.md"
    path.write_text(_profile(tmp_path).read_text(encoding="utf-8").replace("## Evidence", retell + "\n## Evidence"))
    lib = read_library(path)
    embeddings = _skill("embeddings")
    embeddings["w"] = 0.3  # far below Python + FastAPI, but the job entry already shows those two
    c = choose(lib, _needs(_skill("python"), _skill("fastapi"), embeddings), DISPLAY, max_projects=2)
    assert [p.entry.name for p in c.projects] == ["Pipeline", "Search Tool"]
    assert c.left_out[0] == "Retell"


def test_a_project_that_would_print_one_line_is_left_out(tmp_path):
    lib = read_library(_profile(tmp_path))
    c = choose(lib, _needs(_skill("python")), DISPLAY)
    assert [p.entry.name for p in c.projects] == ["Pipeline"]  # one line, but it has an order: always printed
    assert set(c.left_out) == {"Search Tool", "Side Thing"}


def test_a_later_slot_prefers_the_variant_that_adds_a_skill_not_yet_shown(tmp_path):
    lib = read_library(_profile(tmp_path))
    path = tmp_path / "p2.md"  # the Docker line also names FastAPI, which the scope line already shows
    path.write_text(
        _profile(tmp_path).read_text(encoding="utf-8").replace("- skills: docker", "- skills: docker, fastapi")
    )
    lib = read_library(path)
    embeddings = _skill("embeddings")
    embeddings["w"] = 0.6
    c = choose(lib, _needs(_skill("fastapi"), embeddings), DISPLAY)
    search = next(p for p in c.projects if p.entry.name == "Search Tool")
    assert [x.point for x in search.lines] == ["search-scope", "search-vectors"]  # 0.6 new beats 1.0 repeated


def test_a_project_with_an_order_fills_up_to_two_lines_from_its_unmatched_slots(tmp_path):
    extra = """#### pipe-alerts
- what: Added alerts
- how: Docker
- skills: docker
- status: done
- slot: proof
- angle: ops
- line: Added alerts to the pipeline, running in one Docker container.

#### pipe-tests
- what: Tested it
- how: pytest
- skills: docker
- status: done
- slot: engineering
- angle: tests
- line: Tested the pipeline with 40 checks in a Docker container.

#### next-step"""
    path = tmp_path / "p4.md"
    path.write_text(_profile(tmp_path).read_text(encoding="utf-8").replace("#### next-step", extra, 1))
    lib = read_library(path)
    pipeline = choose(lib, _needs(_skill("python")), DISPLAY).projects[0]
    assert [x.point for x in pipeline.lines] == ["scope-line", "pipe-alerts"]  # first unmatched slot fills
    pipeline = choose(lib, _needs(_skill("python"), _skill("docker")), DISPLAY).projects[0]
    assert [x.point for x in pipeline.lines] == ["scope-line", "pipe-alerts", "pipe-tests"]  # both match
