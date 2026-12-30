"""The settings file, the Roles page and the Experience page (#86, #90, #91): no file changes nothing, picked roles
set the title check, the searches and the field weights, a level sets the experience check, a hand list wins until it
is reset, and a bad value is named."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from hiredra import settings
from hiredra.filter import load_filter_config, passes_role_type, passes_seniority_gate
from hiredra.graph.config import load_graph_config
from hiredra.scoring.score import load_weights
from hiredra.sourcing.config import load_run_config

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "config" / "scoring.wide.yml"


def write(text: str) -> None:
    settings.path().write_text(text, encoding="utf-8")


def test_no_file_is_the_starting_lists():
    assert not settings.path().exists()
    config = load_filter_config()
    assert config.roles == () and "ai engineer" in config.allow
    assert settings.in_use(settings.load_roles()) == dict.fromkeys(settings.BY_HAND, ("start", None))
    js = load_run_config(RUN).jobspy
    assert js.default_query.hours_old == 336 and js.linkedin_query and js.linkedin_query.hours_old == 168


def test_a_file_with_the_starting_lists_by_hand_changes_nothing():
    before = (
        repr(load_filter_config()),
        repr(load_run_config(RUN).jobspy),
        load_weights(load_graph_config()).score_version,
    )
    filters = yaml.safe_load((ROOT / "config" / "filters.yml").read_text(encoding="utf-8"))
    weights = yaml.safe_load((ROOT / "config" / "weights.yml").read_text(encoding="utf-8"))
    jobspy = yaml.safe_load(RUN.read_text(encoding="utf-8"))["jobspy"]
    r = settings.Roles(
        picked=("AI Engineer",),
        by_hand={
            "indeed": jobspy["default_query"]["search_terms"],
            "linkedin": jobspy["linkedin_query"]["search_terms"],
            "titles": {
                "keep": filters["allow"],
                "drop": filters["block"],
                "off_field": filters["off_bucket"],
                "off_field_unless": filters["off_bucket_exempt"],
            },
            "fields": weights["domain_fit"],
        },
    )
    settings.write_roles(r)
    assert settings.load_roles() == r
    after = (
        repr(load_filter_config()),
        repr(load_run_config(RUN).jobspy),
        load_weights(load_graph_config()).score_version,
    )
    assert after == before


def test_picked_roles_set_the_title_check():
    write("roles:\n  picked: [AI Engineer]\n  also: [Machine Learning Engineer]\n")
    config = load_filter_config()
    assert config.roles == ("AI Engineer", "Machine Learning Engineer")
    assert passes_role_type("Senior AI Engineer, Platform", config).keep
    assert passes_role_type("ML Engineer II", config).keep
    assert passes_role_type("AI Engineer-GenAI Platforms", config).keep  # no library role, but names a picked one
    assert passes_role_type("Machine Learning Engineering Intern", config).keep  # names the field (#91)
    dropped = passes_role_type("Sales Engineer", config)
    assert not dropped.keep and dropped.reason == "role 'Sales Engineer' not picked"
    assert passes_role_type("Head of Growth", config).reason == "names no picked role"


def test_picked_roles_set_the_searches_and_the_fields():
    also = settings.ticked_by_default("AI Engineer")
    assert "Machine Learning Engineer" in also and not any("full stack" in n.lower() for n in also)
    r = settings.Roles(picked=("AI Engineer",), also=tuple(also), posted={"indeed": 10, "linkedin": 3})
    out = settings.worked_out(r)
    assert out is not None
    assert out["indeed"][0] == "AI Engineer" and len(out["indeed"]) == 8 and out["linkedin"] == out["indeed"][:4]
    # AI Engineer alone gives today's config/weights.yml.
    assert out["fields"] == {
        "agent_llm": 1.0,
        "backend": 0.5,
        "data": 0.5,
        "ml": 0.5,
        "generic_swe": 0.25,
        "other": 0.0,
    }
    settings.write_roles(r)
    js = load_run_config(RUN).jobspy
    assert js.default_query.search_terms == tuple(out["indeed"]) and js.default_query.hours_old == 240
    assert js.linkedin_query and js.linkedin_query.hours_old == 72
    # A picked backend role counts its field fully, and the score stamp moves so jobs are scored again.
    start = load_weights(load_graph_config()).score_version
    settings.write_roles(replace(r, picked=("AI Engineer", "Backend Engineer")))
    weights = load_weights(load_graph_config())
    assert weights.domain_fit["backend"] == 1.0 and weights.score_version != start


def test_a_hand_list_wins_until_it_is_reset():
    write("roles:\n  picked: [AI Engineer]\n  by_hand:\n    linkedin: [LLM Engineer]\n")
    use = settings.in_use(settings.load_roles())
    assert use["linkedin"] == ("hand", ["LLM Engineer"]) and use["indeed"][0] == "roles"
    assert load_run_config(RUN).jobspy.linkedin_query.search_terms == ("LLM Engineer",)  # type: ignore[union-attr]


def test_other_sections_are_kept_and_bad_values_are_named():
    write("look: dark\nroles:\n  picked: [AI Engineer]\n")
    settings.write_roles(settings.Roles(picked=("Data Engineer",)))
    data = settings.read()
    assert data["look"] == "dark" and data["roles"]["picked"] == ["Data Engineer"]
    for text, named in [
        ("roles:\n  picked: AI Engineer\n", "roles.picked"),
        ("roles:\n  posted_within_days: {indeed: 90}\n", "roles.posted_within_days.indeed"),
        ("roles:\n  by_hand:\n    fields: {agent_llm: 1}\n", "roles.by_hand.fields"),
        ("roles:\n  pciked: []\n", "pciked"),
    ]:
        write(text)
        with pytest.raises(settings.SettingsError, match=named.replace(".", r"\.")):
            settings.load_roles()


def test_the_roles_routes(pg_url):
    from fastapi.testclient import TestClient

    from hiredra.api.app import create_app
    from hiredra.api.runs import Runs

    auth = {"Authorization": "Bearer " + "t" * 32}
    client = TestClient(create_app(token="t" * 32, db_url=pg_url, runs=Runs({}), packets_dir=settings.path().parent))
    v = client.get("/settings/roles", headers=auth).json()
    assert v["picked"] == [] and v["sets"]["indeed"]["from"] == "start"
    assert client.get("/library/roles", params={"q": "ai eng"}, headers=auth).json()[0]["name"] == "AI Engineer"
    body = {"picked": ["AI Engineer"], "also": [], "posted": {"indeed": 14, "linkedin": 7}, "by_hand": {}}
    v = client.post("/settings/roles", json=body, headers=auth).json()
    ticked = [r["name"] for r in v["related"] if r["ticked"]]
    assert "Generative AI Engineer" in ticked and "Full Stack AI Engineer" not in ticked
    assert v["sets"]["titles"] == {"from": "roles", "value": None}
    v = client.post(
        "/settings/roles", json={**body, "also": ticked, "by_hand": {"indeed": ["LLM Engineer"]}}, headers=auth
    ).json()
    assert v["sets"]["indeed"] == {"from": "hand", "value": ["LLM Engineer"]}
    v = client.post("/settings/roles/reset", json={"what": "indeed"}, headers=auth).json()
    assert v["sets"]["indeed"]["from"] == "roles"
    bad = client.post("/settings/roles", json={**body, "posted": {"indeed": 0, "linkedin": 7}}, headers=auth)
    assert bad.status_code == 422 and "posted_within_days.indeed" in bad.json()["detail"]
    client.app.state.runs.stop_all()  # type: ignore[attr-defined]


def test_a_file_with_the_starting_experience_lists_by_hand_changes_nothing():
    before = repr(load_filter_config())
    f = yaml.safe_load((ROOT / "config" / "filters.yml").read_text(encoding="utf-8"))
    e = settings.Experience(
        level="0-2",
        by_hand={
            "years": f["max_years"],
            "title_words": f["senior_title_terms"],
            "opening_words": f["heading_senior_terms"],
            "numbers_from": f["senior_title_level"],
            "phrases": f["anti_signal_phrases"],
            "phrases_needed": 1,
        },
    )
    settings.write_experience(e)
    assert settings.load_experience() == e
    assert repr(load_filter_config()) == before


def test_a_level_sets_the_experience_check():
    settings.write_experience(settings.Experience(level="0-2"))
    c = load_filter_config()
    assert c.max_years == 2 and c.senior_title_level == 3 and c.phrases_needed == 2
    assert {"senior", "lead", "manager", "director", "iii", "iv"} <= set(c.senior_title_terms)
    assert not {"associate", "specialist", "ii", "intern"} & set(c.senior_title_terms)
    assert passes_seniority_gate("Associate Software Engineer", "", c).keep
    assert passes_seniority_gate("Software Engineer II", "1-2 years of experience", c).keep
    assert not passes_seniority_gate("Software Engineer III", "", c).keep
    assert not passes_seniority_gate("Lead Data Engineer", "", c).keep
    one = "You will provide technical leadership."
    assert passes_seniority_gate("Data Engineer", one, c).keep  # one senior phrase is not enough
    two = one + " Experience leading teams of engineers."
    dropped = passes_seniority_gate("Data Engineer", two, c)
    assert not dropped.keep and dropped.reason and dropped.reason.startswith("anti-signal phrases")
    assert passes_seniority_gate("Data Science Intern", "", c).keep
    settings.write_experience(settings.Experience(level="0-2", internships=False))
    assert not passes_seniority_gate("Data Science Intern", "", load_filter_config()).keep
    settings.write_experience(settings.Experience(level="2-5"))
    c = load_filter_config()
    assert c.max_years == 5 and c.senior_title_level is None
    assert passes_seniority_gate("Senior Backend Engineer", "4 years of experience", c).keep
    assert not passes_seniority_gate("Staff Engineer", "", c).keep
    settings.write_experience(settings.Experience(level="8+"))
    c = load_filter_config()
    assert c.max_years is None and c.senior_title_terms == () and c.anti_signal_phrases == ()
    assert passes_seniority_gate("Director of Engineering", "15+ years", c).keep


def test_an_experience_hand_list_wins_and_bad_values_are_named():
    write("experience:\n  level: 0-2\n  by_hand:\n    years: 3\n")
    use = settings.experience_in_use(settings.load_experience())
    assert use["years"] == ("hand", 3) and use["title_words"][0] == "level"
    assert load_filter_config().max_years == 3
    settings.write_roles(settings.Roles(picked=("AI Engineer",)))
    assert list(settings.read()) == ["roles", "experience"]
    for text, named in [
        ("experience:\n  level: junior\n", "experience.level"),
        ("experience:\n  internships: yes please\n", "experience.internships"),
        ("experience:\n  by_hand:\n    numbers_from: 7\n", "experience.by_hand.numbers_from"),
        ("experience:\n  by_hand:\n    phrases_needed: 0\n", "experience.by_hand.phrases_needed"),
        ("experience:\n  levle: 0-2\n", "levle"),
    ]:
        write(text)
        with pytest.raises(settings.SettingsError, match=named.replace(".", r"\.")):
            settings.load_experience()


def test_the_experience_routes(pg_url):
    from fastapi.testclient import TestClient

    from hiredra.api.app import create_app
    from hiredra.api.runs import Runs

    auth = {"Authorization": "Bearer " + "t" * 32}
    client = TestClient(create_app(token="t" * 32, db_url=pg_url, runs=Runs({}), packets_dir=settings.path().parent))
    v = client.get("/settings/experience", headers=auth).json()
    assert v["level"] is None and v["sets"]["years"] == {"from": "start", "value": 2}
    v = client.post(
        "/settings/experience", json={"level": "0-2", "internships": True, "by_hand": {}}, headers=auth
    ).json()
    assert v["sets"]["years"] == {"from": "level", "value": 2} and v["sets"]["phrases_needed"]["value"] == 2
    body = {"level": "0-2", "internships": True, "by_hand": {"phrases_needed": 3}}
    v = client.post("/settings/experience", json=body, headers=auth).json()
    assert v["sets"]["phrases_needed"] == {"from": "hand", "value": 3}
    v = client.post("/settings/experience/reset", json={"what": "phrases_needed"}, headers=auth).json()
    assert v["sets"]["phrases_needed"]["from"] == "level"
    bad = client.post("/settings/experience", json={"level": "junior", "internships": True}, headers=auth)
    assert bad.status_code == 422 and "experience.level" in bad.json()["detail"]
    client.app.state.runs.stop_all()  # type: ignore[attr-defined]
