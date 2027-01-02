"""The settings file and the Roles, Experience and Location pages (#86, #90, #91, #92): no file changes nothing, picked
roles set the title check, the searches and the field weights, a level sets the experience check, a hand list wins
until it is reset, the places set the location check, the search country and the country boards, and a bad value is
named."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from hiredra import settings
from hiredra.filter import load_filter_config, passes_location, passes_role_type, passes_seniority_gate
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
            "fields": settings.start_field_levels(),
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
    # AI Engineer alone gives today's config/weights.yml (#95: Main 1, Medium 0.5, Low 0.25, not listed 0).
    assert out["fields"] == {"agent_llm": "main", "backend": "medium", "data": "medium", "ml": "medium",
                             "generic_swe": "low"}  # fmt: skip
    assert out["fields"] == settings.start_field_levels()
    settings.write_roles(r)
    js = load_run_config(RUN).jobspy
    assert js.default_query.search_terms == tuple(out["indeed"]) and js.default_query.hours_old == 240
    assert js.linkedin_query and js.linkedin_query.hours_old == 72
    # A picked backend role counts its field fully, and the score stamp moves so jobs are scored again.
    start = load_weights(load_graph_config()).score_version
    settings.write_roles(replace(r, picked=("AI Engineer", "Backend Engineer")))
    weights = load_weights(load_graph_config())
    assert weights.domain_fit["backend"] == 1.0 and weights.score_version != start


def test_field_levels_keep_their_limits_and_old_numbers_read_as_levels():
    levels = {"agent_llm": "main", "backend": "high"}
    assert settings.field_steps(levels) == {"agent_llm": 1.0, "backend": 0.75, "data": 0.0, "ml": 0.0,
                                            "generic_swe": 0.0, "other": 0.0}  # fmt: skip
    for bad, says in [
        ({"backend": "high"}, "keep one field as Main"),
        ({"agent_llm": "main", "backend": "main", "data": "main"}, "at most 2 fields can be Main"),
        ({"agent_llm": "main", "backend": "high", "data": "high", "ml": "high"}, "at most 2 fields can be High"),
        ({"agent_llm": "main", "other": "low"}, "other is not a field that can be listed"),
        ({"agent_llm": "top"}, "must be one of main, high, medium, low"),
    ]:
        write(f"roles:\n  by_hand:\n    fields: {bad}\n")
        with pytest.raises(settings.SettingsError, match=says):
            settings.load_roles()
    # A file written before the levels: each number is its level, 0 is not listed.
    write(
        "roles:\n  by_hand:\n    fields: {agent_llm: 1, backend: 0.5, data: 0.5, ml: 0.5, generic_swe: 0.25, other: 0}\n"
    )
    assert settings.load_roles().by_hand["fields"] == settings.start_field_levels()
    assert load_weights(load_graph_config()).score_version == "formula-v5-2026-11-30:4018dd88"  # no job is stale
    write("roles:\n  by_hand:\n    fields: {agent_llm: 1, backend: 0.6, data: 0, ml: 0, generic_swe: 0, other: 0}\n")
    with pytest.raises(settings.SettingsError, match="1, 0.75, 0.5, 0.25 or 0"):
        settings.load_roles()


def test_the_main_fields_are_the_first_two_picked_and_the_key_of_the_ratings():
    from hiredra.scoring import learn

    assert settings.main_fields(settings.Roles()) == ("agent_llm",)  # the starting table
    r = settings.Roles(picked=("AI Engineer", "Backend Engineer", "Data Engineer"))
    levels = settings.in_use(r)["fields"][1]
    assert [k for k, v in levels.items() if v == "main"] == ["agent_llm", "backend"] and levels["data"] == "high"
    assert learn.field_key(r) == "agent_llm+backend"
    hand = settings.Roles(picked=r.picked, by_hand={"fields": {"data": "main", "agent_llm": "low"}})
    assert learn.field_key(hand) == "data"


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
    three = {"agent_llm": "main", "backend": "main", "data": "main"}
    bad = client.post("/settings/roles", json={**body, "by_hand": {"fields": three}}, headers=auth)
    assert bad.status_code == 422 and "at most 2 fields can be Main" in bad.json()["detail"]
    client.app.state.runs.stop_all()  # type: ignore[attr-defined]


def test_a_change_of_the_main_fields_warns_only_when_ratings_belong_to_them(pg_url):
    from fastapi.testclient import TestClient

    from hiredra.api.app import create_app
    from hiredra.api.runs import Runs
    from hiredra.storage import connect, init_db, upsert_job

    auth = {"Authorization": "Bearer " + "t" * 32}
    client = TestClient(create_app(token="t" * 32, db_url=pg_url, runs=Runs({}), packets_dir=settings.path().parent))
    body = {"picked": ["AI Engineer"], "also": [], "posted": {"indeed": 14, "linkedin": 7}, "by_hand": {}}
    client.post("/settings/roles", json=body, headers=auth)
    to_backend = {**body, "by_hand": {"fields": {"backend": "main", "agent_llm": "low"}}}
    v = client.post("/settings/roles", json=to_backend, headers=auth).json()
    assert v["sets"]["fields"]["from"] == "hand"  # no ratings yet: saved, no warning
    client.post("/settings/roles/reset", json={"what": "fields"}, headers=auth)
    conn = connect(pg_url)
    init_db(conn)
    upsert_job(conn, {"job_id": "greenhouse:1", "url": "https://x/1", "title": "AI Engineer", "company": "Acme",
                      "source": "greenhouse", "description": "text"})  # fmt: skip
    conn.execute("INSERT INTO ratings (job_id, stars, source, field_key) SELECT id, 5, 'form', 'agent_llm' FROM jobs")
    warn = client.post("/settings/roles", json=to_backend, headers=auth).json()
    assert warn == {"switch": {"from": ["AI agents and LLMs"], "to": ["Backend"]}}
    assert settings.load_roles().by_hand == {}  # nothing saved
    same_main = {**body, "by_hand": {"fields": {"agent_llm": "main", "data": "high"}}}
    assert "sets" in client.post("/settings/roles", json=same_main, headers=auth).json()  # Main kept: no warning
    v = client.post("/settings/roles", json={**to_backend, "switch_ok": True}, headers=auth).json()
    assert v["sets"]["fields"]["value"] == {"backend": "main", "agent_llm": "low"}
    # Back to what the roles set is a switch too (Backend to AI agents and LLMs), but no rating is under Backend.
    assert "sets" in client.post("/settings/roles/reset", json={"what": "fields"}, headers=auth).json()
    conn.close()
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


OWNER = """location:
  remote: {use: true, worldwide: false, countries: [India]}
  hybrid: {use: true, places: [India]}
  onsite: {use: true, places: [India]}
  english_only: true
  search_in: India
"""


def keeps(title, where, text=""):
    return passes_location(title, where, text, load_filter_config()).keep


def test_india_everywhere_is_todays_location_check_searches_and_boards():
    from hiredra.sourcing import country_boards as cb
    from hiredra.sourcing import discover
    from hiredra.sourcing.providers import ycjobs

    before = (load_filter_config(), load_run_config(RUN).jobspy)
    assert settings.load_location() == settings.Location() and settings.location_countries() == ("India",)
    jobs = [
        ("AI Engineer", w) for w in ("Bangalore", "Remote - US", "Remote", "Berlin", "", "Hybrid - Pune", "Toronto")
    ]
    today = [keeps(t, w) for t, w in jobs]
    write(OWNER)
    config, js = load_filter_config(), load_run_config(RUN).jobspy
    assert config.places is not None and replace(config, places=None) == before[0] and js == before[1]
    assert [keeps(t, w) for t, w in jobs] == today == [True, False, True, False, True, True, False]
    assert cb.boards(cb.countries()) == {"amazon": ["IND"], "apple": ["india-INDC"], "himalayas": ["IN"]}
    assert cb.yc_pages(settings.location_countries()) == ycjobs.PAGES
    assert cb.yc_regions(cb.countries()) == discover.YC_REGIONS


def test_the_places_decide():
    write("""location:
  remote: {use: true, worldwide: true}
  hybrid: {use: true, places: ["Bengaluru, India"]}
  onsite: {use: false, places: [India]}
""")
    assert keeps("AI Engineer", "Remote")  # open anywhere
    assert keeps("AI Engineer", "Remote - India")  # open to a hybrid country (Worldwide, #92)
    assert not keeps("AI Engineer", "Remote - US")  # limited elsewhere
    assert keeps("AI Engineer", "Hybrid - Bangalore, India")  # another spelling of the city
    assert not keeps("AI Engineer", "Hybrid - Pune, India")
    assert keeps("AI Engineer", "Hybrid - Banglore, India")  # a city name the reader cannot place: kept (#58)
    assert not keeps("AI Engineer", "Bengaluru, India")  # says nothing: on-site, and on-site is off
    assert keeps("AI Engineer", "")  # no place at all: kept
    write("""location:
  remote: {use: true, worldwide: false, countries: [Germany]}
  hybrid: {use: false}
  onsite: {use: true, places: [India]}
""")
    assert keeps("AI Engineer", "Remote - Germany") and not keeps("AI Engineer", "Remote - India")
    assert keeps("AI Engineer", "Mumbai, India") and not keeps("AI Engineer", "Hybrid - Mumbai, India")


def test_the_places_set_the_search_country_and_bad_values_are_named():
    write("""location:
  remote: {use: true, worldwide: true}
  onsite: {use: true, places: ["Berlin, Germany", "Bhutan"]}
  search_in: Bhutan
""")
    js = load_run_config(RUN).jobspy
    assert js.sites == ("linkedin",) and js.default_query.location == "Bhutan"  # Indeed has no site for Bhutan
    write("""location:
  remote: {use: true, worldwide: true}
  hybrid: {use: false}
  onsite: {use: false}
""")
    assert load_run_config(RUN).jobspy.sites == ()  # no country: neither is searched
    for text, named in (
        ("location:\n  onsite: {places: [Atlantis]}\n", "location.onsite.places"),
        ('location:\n  remote: {countries: ["Pune, India"]}\n', "location.remote.countries"),
        ("location:\n  hybrid: {use: maybe}\n", "location.hybrid.use"),
        ("location:\n  search_in: Narnia\n", "location.search_in"),
    ):
        write(text)
        with pytest.raises(settings.SettingsError, match=named):
            settings.load_location()


def test_the_country_boards_follow_the_places(pg_url):
    from hiredra.sourcing import country_boards as cb
    from hiredra.storage import db

    conn = db.connect(pg_url)
    db.init_db(conn)
    india, both = [("India", "IN")], [("India", "IN"), ("Germany", "DE")]
    assert cb.sync(conn) == {}  # no Location setting: the boards are left as they are
    assert cb.sync(conn, india) == {"amazon": ["new IND"], "apple": ["new india-INDC"], "himalayas": ["new IN"]}
    assert cb.sync(conn, india) == {}
    assert cb.sync(conn, both)["apple"] == ["new germany-DEU"]
    assert cb.sync(conn, india)["himalayas"] == ["retired DE"]
    assert cb.sync(conn, both)["amazon"] == ["re-enabled DEU"]
    rows = conn.execute("SELECT provider, board, status FROM boards ORDER BY 1, 2").fetchall()
    assert {(r["provider"], r["board"]) for r in rows if r["status"] == "pending"} == {
        ("amazon", "DEU"), ("amazon", "IND"), ("apple", "germany-DEU"), ("apple", "india-INDC"),
        ("himalayas", "DE"), ("himalayas", "IN"),
    }  # fmt: skip
    conn.close()


def test_the_location_routes(pg_url):
    from fastapi.testclient import TestClient

    from hiredra.api.app import create_app
    from hiredra.api.runs import Runs

    auth = {"Authorization": "Bearer " + "t" * 32}
    client = TestClient(create_app(token="t" * 32, db_url=pg_url, runs=Runs({}), packets_dir=settings.path().parent))
    v = client.get("/settings/location", headers=auth).json()
    assert v["onsite"] == {"use": True, "places": ["India"]} and v["search_in"] == "India"
    body = {
        "remote": {"use": True, "worldwide": True},
        "hybrid": {"use": True, "places": ["Bengaluru, India"]},
        "onsite": {"use": True, "places": ["Germany"]},
        "english_only": False,
        "search_in": "Germany",
    }
    v = client.post("/settings/location", json=body, headers=auth).json()
    assert v["search_in"] == "Germany" and v["search_options"] == [
        {"name": "India", "indeed": True},
        {"name": "Germany", "indeed": True},
    ]
    assert settings.load_location().english_only is False
    found = client.get("/library/places?q=bangalore", headers=auth).json()
    assert {"name": "Bengaluru, India", "kind": "city"} in found
    assert client.get("/library/places?q=pune", headers=auth).json()[0] == {"name": "Pune, India", "kind": "city"}
    assert [p["name"] for p in client.get("/library/places?q=ind", headers=auth).json()[:2]] == ["India", "Indonesia"]
    assert client.get("/library/places?q=ger&countries_only=true", headers=auth).json()[0] == {
        "name": "Germany",
        "kind": "country",
    }
    bad = client.post("/settings/location", json={**body, "onsite": {"places": ["Atlantis"]}}, headers=auth)
    assert bad.status_code == 422 and "location.onsite.places" in bad.json()["detail"]
    client.app.state.runs.stop_all()  # type: ignore[attr-defined]


# ── Résumé (#93) ──────────────────────────────────────────────────────────────
def _line(text):
    from hiredra.resume.library import Point
    from hiredra.resume.line_rules import check_line
    from hiredra.resume.words import load_avoid

    return check_line(Point("p", 1, {"line": text, "what": "x", "proof": "", "how": "y"}), avoid=load_avoid())


def test_no_resume_section_keeps_todays_limits_and_checks():
    from hiredra.resume.settings import load_resume_config
    from hiredra.resume.words import load_avoid

    cfg = load_resume_config()
    assert (cfg.max_projects, cfg.first_page, cfg.unchecked_days) == (4, 25, 14)
    avoid = load_avoid()
    assert avoid.weak and [w for w, _ in avoid.refuse] == ["full-stack", "full stack", "fullstack"]
    problems, warnings = _line(
        "Built a full-stack search service in Python for recruiters, leveraged caching to serve results fast"
    )
    assert problems == ["'full-stack' may never be claimed"]
    assert warnings == ["has a weak or overused word: 'leveraged'"]
    assert _line("Led a team that built a search service in Python for recruiters with fast cached results")[0] == []


def test_the_answers_set_the_words_and_the_page_can_change_them():
    write("experience: {level: 0-2}\nroles: {picked: [AI Engineer]}\nresume: {}\n")
    data = settings.read()
    use = settings.resume_words(settings.resume(data), settings.experience(data), settings.roles(data))
    groups = {k: (t, w) for k, t, w in use["groups"]}
    assert {k: t for k, (t, _) in groups.items()} == {
        "vague": True, "buzzword": True, "self_praise": True, "seniority": True, "filler": False, "fields": True}  # fmt: skip
    assert groups["filler"][1] == [] and "led a team" in groups["seniority"][1]
    assert groups["fields"][1][:2] == ["full stack", "frontend"] and "qa" in groups["fields"][1]
    problems, warnings = _line(
        "Led a team that built a search service in Python for recruiters with fast cached results"
    )
    assert problems == ["'led a team' is overstated seniority, which is never claimed"]
    problems, warnings = _line(
        "Built a search service in Python for recruiters and leveraged caching to serve results fast"
    )
    assert problems == [] and warnings == ["has a buzzword: 'leveraged'"]
    assert _line("Built a Full-Stack search service in Python for recruiters with fast cached results today")[0] == [
        "'full stack' is a field you don't work in, which is never claimed"]  # fmt: skip

    write("experience: {level: 8+}\nroles: {picked: [Full Stack Developer]}\n"
          "resume: {removed: [leveraged], added: [very], own: [delve], projects: 3}\n")  # fmt: skip
    data = settings.read()
    use = settings.resume_words(settings.resume(data), settings.experience(data), settings.roles(data))
    groups = {k: (t, w) for k, t, w in use["groups"]}
    assert groups["seniority"][0] is False and groups["seniority"][1] == []  # 8+: not overstated
    assert "full stack" not in groups["fields"][1]  # a picked full-stack role
    assert groups["filler"] == (False, ["very"])  # added with its kind's force while the kind is unticked
    assert "leveraged" not in groups["buzzword"][1]
    problems, warnings = _line(
        "Built a very fast search service in Python for recruiters, then delve into caching for results"
    )
    assert problems == [] and warnings == ["has filler: 'very'", "has one of your words to avoid: 'delve'"]
    from hiredra.resume.settings import load_resume_config

    assert load_resume_config().max_projects == 3

    write("roles: {picked: [AI Engineer]}\nresume: {removed: [qa], added_fields: [DevOps Engineer, embedded]}\n")
    data = settings.read()
    use = settings.resume_words(settings.resume(data), settings.experience(data), settings.roles(data))
    fields = next(w for k, _, w in use["groups"] if k == "fields")
    assert "qa" not in fields and fields[-2:] == ["DevOps Engineer", "embedded"]  # a library role, a typed word
    assert _line("Built embedded firmware tests in Python for recruiters with fast cached search results")[0] == [
        "'embedded' is a field you don't work in, which is never claimed"]  # fmt: skip
    assert _line("Built QA checks for a search service in Python for recruiters with fast cached results")[0] == []

    for text, why in (
        ("resume: {projects: 9}", "resume.projects must be a whole number from 1 to 6"),
        ("resume: {avoid: {vague: true}}", "resume.avoid must give each of"),
        ("resume: {added: [delve]}", "'delve' is not a library word"),
        ("resume: {shout: 1}", "resume: unknown shout"),
    ):
        with pytest.raises(settings.SettingsError, match=why):
            settings.resume(yaml.safe_load(text))


def test_the_resume_routes(pg_url):
    from fastapi.testclient import TestClient

    from hiredra.api.app import create_app
    from hiredra.api.runs import Runs

    write("experience: {level: 2-5}\n")
    auth = {"Authorization": "Bearer " + "t" * 32}
    client = TestClient(create_app(token="t" * 32, db_url=pg_url, runs=Runs({}), packets_dir=settings.path().parent))
    v = client.get("/settings/resume", headers=auth).json()
    assert not v["given"] and (v["projects"], v["resumes_per_run"], v["days"]) == (4, 25, 14) and v["by_answers"]
    seniority = next(g for g in v["groups"] if g["kind"] == "seniority")
    assert seniority["ticked"] and seniority["refused"] and seniority["set_by"] == "experience"
    body = {"projects": 3, "resumes_per_run": 10, "days": 7, "removed": [], "added": [], "own": ["delve"],
            "avoid": {g["kind"]: g["ticked"] for g in v["groups"]}}  # fmt: skip
    v = client.post("/settings/resume", json=body, headers=auth).json()
    assert v["given"] and v["by_answers"] and v["own"] == ["delve"] and v["projects"] == 3
    assert "avoid" not in settings.read()["resume"]  # the answers' ticks: they follow a later answer
    v = client.post("/settings/resume", json={**body, "avoid": {**body["avoid"], "filler": True}}, headers=auth).json()
    assert not v["by_answers"] and next(g for g in v["groups"] if g["kind"] == "filler")["ticked"]
    v = client.post("/settings/resume", json={**body, "added_fields": ["embedded"]}, headers=auth).json()
    assert v["added_fields"] == ["embedded"]
    assert "embedded" in next(g for g in v["groups"] if g["kind"] == "fields")["words"]
    bad = client.post("/settings/resume", json={**body, "days": 0}, headers=auth)
    assert bad.status_code == 422 and "resume.days" in bad.json()["detail"]
    found = client.get("/library/wording?q=lev", headers=auth).json()
    assert found[0] == {"name": "leverage", "kind": "buzzword"}
    client.app.state.runs.stop_all()  # type: ignore[attr-defined]
