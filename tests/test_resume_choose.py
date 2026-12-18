"""Tests for choosing a résumé's lines and skills per job (code only): which lines, the bold, and the skills."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from hiredra.profile import ProfileError
from hiredra.resume.choose import _same, _title, choose, choose_general, choose_project, embolden, needs_from_features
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


def test_a_project_with_an_order_is_always_printed_but_after_one_that_fits_the_job(tmp_path):
    lib = read_library(_profile(tmp_path))
    c = choose(lib, _needs(_skill("fastapi"), _skill("embeddings")), DISPLAY, max_projects=2)
    assert [p.entry.name for p in c.projects] == ["Search Tool", "Pipeline"]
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


def test_an_added_skill_is_left_out_only_when_it_is_already_printed_under_another_spelling():
    assert _same("RAG", "Retrieval-Augmented Generation (RAG)")
    assert _same("LLMs", "LLM")
    assert _same("Vector databases", "Vector Databases")
    for a, b in (("LLMs", "LLM Evaluation"), ("GitHub", "GitHub Actions"), ("Vector search", "Vector Databases")):
        assert not _same(a, b), (a, b)


def test_a_required_skill_may_take_one_more_line_a_nice_one_none(tmp_path):
    lib = read_library(_profile(tmp_path))
    backend = dict(choose(lib, _needs(_skill("docker")), DISPLAY, line_chars=20).skills)["Backend"]
    assert [i.token for i in backend] == ["docker", "fastapi", "postgresql"]  # required: a second line is fine
    nice = _needs(_skill("docker", req=False))
    backend = dict(choose(lib, nice, DISPLAY, line_chars=20).skills)["Backend"]
    assert [i.token for i in backend] == ["fastapi", "postgresql"]


def test_skills_the_job_asks_for_are_bold_in_the_skills_section(tmp_path):
    lib = read_library(_profile(tmp_path))
    items = {
        i["token"]: i["bold"]
        for g in choose(lib, _needs(_skill("postgresql", req=False), _skill("docker")), DISPLAY).to_dict()["skills"]
        for i in g["items"]
    }
    assert items == {"python": False, "postgresql": True, "docker": True, "fastapi": False}


def test_each_skill_is_bold_once_on_the_page_and_rarer_skills_first(tmp_path):
    lib = read_library(_profile(tmp_path))
    c = choose(lib, _needs(_skill("python"), _skill("fastapi"), _skill("docker")), DISPLAY)
    bold = [b for e in [*c.jobs, *c.projects] for x in e.lines for b in re.findall(r"\*\*(.+?)\*\*", x.text)]
    assert len(bold) == len({b.lower() for b in bold})  # nothing bold twice on the page
    assert "Docker" in bold


def test_bold_may_use_the_lines_own_wording_for_a_matched_skill():
    needs = _needs(_skill("vector databases", "vector-databases"))
    line = "Served answers from MongoDB vector search on AWS."
    words = ("vector-search", "mongodb")
    assert embolden(line, list(needs.skills), DISPLAY, words=words) == (
        "Served answers from MongoDB **vector search** on AWS."
    )
    assert embolden(line, list(needs.skills), DISPLAY) == line  # without the line's tokens: no match


def test_a_tier_is_main_or_side(tmp_path):
    path = tmp_path / "p5.md"
    text = _profile(tmp_path).read_text(encoding="utf-8")
    path.write_text(text.replace("- tagline: Example search tool\n", "- tagline: Example search tool\n- tier: side\n"))
    lib = read_library(path)
    assert [e.tier for e in lib.entries if e.name == "Search Tool"] == ["side"]
    bad = tmp_path / "bad.md"
    bad.write_text(text.replace("- tagline: Example search tool\n", "- tagline: Example search tool\n- tier: big\n"))
    with pytest.raises(ProfileError, match="tier 'big' must be one of main, side"):
        read_library(bad)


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
    assert [p.entry.name for p in c.projects] == ["Search Tool", "Pipeline"]
    assert c.left_out[0] == "Retell"


def test_a_project_with_one_line_is_left_out_unless_it_has_an_order(tmp_path):
    lib = read_library(_profile(tmp_path))
    c = choose(lib, _needs(_skill("python")), DISPLAY)
    assert [p.entry.name for p in c.projects] == ["Pipeline", "Search Tool"]  # neither fits: the closest fill up to two
    assert len(c.projects[1].lines) == 2 and c.left_out == ["Side Thing"]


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


def test_the_first_project_fills_up_to_three_lines_from_its_unmatched_slots(tmp_path):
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
    assert [x.point for x in pipeline.lines] == ["scope-line", "pipe-alerts", "pipe-tests"]  # in slot order
    pipeline = choose(lib, _needs(_skill("python"), _skill("docker")), DISPLAY).projects[0]
    assert [x.point for x in pipeline.lines] == ["scope-line", "pipe-alerts", "pipe-tests"]  # both match


def test_an_added_name_of_several_words_is_title_case_like_the_core_rows():
    assert _title("Machine learning") == "Machine Learning"
    assert _title("vector search") == "Vector Search"
    assert _title("pytest") == "pytest"  # one word: as written
    assert _title("Hugging Face Transformers") == "Hugging Face Transformers"


PAPER = "A Paper on Queues | Preprint | Oct 2026"


def _projects(tmp_path, made: dict[str, tuple[str, str]], paper: tuple[str, str] = ("airflow", "airflow")):
    """Pipeline (order 1), one project per name with a scope and a core line on its two skills, and a paper."""
    text = _profile(tmp_path).read_text(encoding="utf-8")
    head, _, tail = text.partition("## Projects\n")
    pipeline = tail[tail.index("### Pipeline") :]
    pipeline = pipeline[: next(i for i in (pipeline.find("\n### ", 5), pipeline.find("\n## ")) if i > 0)]
    known = text[text.index("## Skills") : text.index("## Education")]
    tokens = {x for two in (*made.values(), paper) for x in two}
    if missing := [t for t in sorted(tokens) if t not in known]:
        head = head.replace("docker, embeddings", "docker, embeddings, " + ", ".join(missing), 1)
    point = (
        "#### {n}-{slot}\n- what: Built it\n- how: Code\n- skills: python, {skill}\n- status: done\n- slot: {slot}\n"
        "- angle: x\n- line: Built {n} as its {slot} part.\n"
    )
    entries = []
    for name, skills in {**made, "Paper": paper}.items():
        extra = f"- achievement: {PAPER}\n" if name == "Paper" else ""
        points = [point.format(n=name.lower(), slot=x, skill=k) for x, k in zip(("scope", "core"), skills, strict=True)]
        entries.append(f"### {name}\n- type: project\n- tagline: {name} tool\n{extra}\n" + "\n".join(points))
    path = tmp_path / "projects.md"
    rest = tail[tail.index("\n## ") :]
    path.write_text(f"{head}## Projects\n\n{pipeline}\n\n" + "\n".join(entries) + rest, encoding="utf-8")
    return read_library(path)


THREE = {"Aa": ("docker", "fastapi"), "Bb": ("embeddings", "docker"), "Cc": ("embeddings", "fastapi")}


def _printed(lib, *skills: str, **kw) -> tuple[list[str], list[str]]:
    c = choose(lib, _needs(*map(_skill, skills)), DISPLAY, **kw)
    return [p.entry.name for p in c.projects], [e.name for e in c.achievements]


def test_the_projects_are_the_ones_that_fit_this_job_and_the_paper_fills_a_gap(tmp_path):
    lib = _projects(tmp_path, THREE)
    # every project fits: the paper is one line under ACHIEVEMENTS
    projects, line = _printed(lib, "docker", "fastapi", "embeddings")
    assert set(projects[:3]) == set(THREE) and projects[3:] == ["Pipeline"] and line == ["Paper"]
    # one fits: it leads, the one with an order is second, and the paper is printed in full
    assert _printed(lib, "docker", "fastapi") == (["Aa", "Pipeline", "Paper"], [])
    # none fits: the closest one makes two
    assert _printed(lib, "embeddings") == (["Pipeline", "Bb", "Paper"], [])


def test_python_alone_does_not_make_a_project_fit(tmp_path):
    lib = _projects(tmp_path, THREE)
    assert _printed(lib, "python") == (["Pipeline", "Aa", "Paper"], [])
    assert _printed(lib, "python", "docker")[0][0] == "Pipeline"  # one skill besides Python is not enough either


def test_a_paper_that_fits_the_job_itself_is_a_project_however_many_others_fit(tmp_path):
    lib = _projects(tmp_path, THREE, paper=("docker", "embeddings"))
    projects, line = _printed(lib, "docker", "fastapi", "embeddings")
    assert len(projects) == 4 and {"Paper", "Pipeline"} <= set(projects) and line == []


def test_an_achievement_is_written_as_title_detail_and_date(tmp_path):
    lib = _projects(tmp_path, THREE)
    assert next(e for e in lib.entries if e.name == "Paper").achievement == (
        "A Paper on Queues",
        "Preprint",
        "Oct 2026",
    )
    path = tmp_path / "projects.md"
    path.write_text(path.read_text(encoding="utf-8").replace(PAPER, "A Paper on Queues"), encoding="utf-8")
    with pytest.raises(ProfileError, match="achievement must look like"):
        read_library(path)


def test_the_resume_for_no_job_prints_four_projects_each_from_its_start_with_the_core_skills_in_bold(tmp_path):
    lib = _projects(tmp_path, THREE)
    lib.guidance["skill-group-1"] = "Tools: docker, python"
    c = choose_general(lib, DISPLAY)
    assert [p.entry.name for p in c.projects] == ["Pipeline", "Aa", "Bb", "Paper"] and c.achievements == []
    assert all([x.slot for x in p.lines] == ["scope", "core"] for p in c.projects[1:])
    assert all(i.source == "core" for _, items in c.skills for i in items)
    assert any("**" in x.text for p in [*c.jobs, *c.projects] for x in p.lines)


def test_of_two_projects_that_fit_a_main_one_goes_before_a_side_one(tmp_path):
    lib = _projects(tmp_path, THREE)
    asked = ("docker", "fastapi", "embeddings")
    assert _printed(lib, *asked)[0][0] == "Bb"
    next(e for e in lib.entries if e.name == "Bb").fields["tier"] = "side"
    assert _printed(lib, *asked)[0][0] == "Aa"
