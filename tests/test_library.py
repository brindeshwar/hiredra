"""The library and its search (#88, #89): the Rust module, called the way the app calls it, on the built folder."""

import json
from pathlib import Path

import hiredra_library
import pytest

from hiredra import library, skilltag

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def lib():
    return library.load()


def test_every_kind_is_there(lib):
    assert lib.kinds() == ["countries", "places", "roles", "wording"]
    for kind in ("levels", "phrases", "wording"):
        lib.scan(kind, "")  # scanned kinds exist too


def test_roles_start_with_what_is_typed_then_the_common_ones(lib):
    hits = lib.search("roles", "ai eng", 5)
    assert hits[0][0] == "AI Engineer" and hits[0][1] == "agent_llm" and hits[0][3] == "start"
    assert all(h[3] != "typo" for h in hits)


def test_other_spellings_and_typos_find_roles(lib):
    assert lib.search("roles", "ml engineer", 3)[0][0] == "Machine Learning Engineer"
    assert lib.search("roles", "back-end eng", 3)[0][0] == "Backend Engineer"
    typo = lib.search("roles", "machnie learning", 3)
    assert typo[0][0].startswith("Machine Learning") and typo[0][3] == "typo"


def test_places_and_countries(lib):
    assert lib.search("places", "bangalore", 3)[0][:2] == ("Bengaluru", "IN")
    assert lib.search("countries", "ind", 3)[0][:2] == ("India", "IN")


def test_related_roles_come_from_shared_skills(lib):
    related = dict(lib.related("AI Engineer", 30))
    assert "Machine Learning Engineer" in related or "AI Machine Learning Engineer" in related
    assert all(0.3 <= s <= 1 for s in related.values())
    assert "Mechanical Engineer" not in related
    assert lib.related("No Such Role") == []


def test_level_words_carry_the_years_their_jobs_ask(lib):
    found = dict(lib.scan("levels", "Senior Staff Engineer, reports to the Director"))
    assert set(found) == {"senior", "staff", "director"}
    assert float(found["director"]) > float(found["staff"]) > float(found["senior"])


def test_senior_phrases_match_whole_words_only(lib):
    assert lib.scan("phrases", "Technical Leadership.") == [("technical leadership", "8")]
    # The longest phrase wins where phrases overlap.
    assert lib.scan("phrases", "You will provide technical leadership.") == [("provide technical leadership", "8")]
    assert lib.scan("phrases", "technical leadershipping") == []


def test_wording_kinds(lib):
    kinds = {
        k for _, k in lib.scan("wording", "Passionate engineer, responsible for leveraging synergy, managed a team")
    }
    assert {"self_praise", "vague", "buzzword", "seniority"} <= kinds


def test_rust_tagger_matches_freehire_cases():
    tagger = hiredra_library.Tagger(ROOT / "hiredra" / "skill_dict.json")
    cases = json.loads((ROOT / "tests" / "fixtures" / "freehire_skilltag_cases.json").read_text(encoding="utf-8"))
    for case in cases:
        assert (
            tagger.parse(case["text"], case["category"])
            == case["tags"]
            == skilltag.parse(case["text"], case["category"])
        )


def test_a_broken_file_names_its_line(tmp_path):
    (tmp_path / "roles.tsv").write_text("name\tgroup\tcount\nAI Engineer\tagent_llm\tmany\n", encoding="utf-8")
    with pytest.raises(OSError, match=r"roles\.tsv, line 2: count is not a whole number"):
        hiredra_library.Library(tmp_path)
