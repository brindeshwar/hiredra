"""Tests for the Step 7 rating sheet (hiredra/scoring/rate.py, plan unit S7.1)."""

from __future__ import annotations

import csv
import json

import pytest

from hiredra.scoring import rate
from hiredra.storage import connect, init_db, set_extraction, set_score, set_status, upsert_job

FEATURE_KEYS = (
    "score_features",
    "coverage",
    "gap_distance",
    "score_terms",
    "nearest",
    "fit ",
    "band",
    "score_at_sampling",
)


@pytest.fixture()
def conn(pg_url):
    c = connect(pg_url)
    init_db(c)
    for i in range(60):  # 50 clean + 10 on the review list
        jid = f"greenhouse:{i}"
        upsert_job(c, {"job_id": jid, "url": f"https://x/{i}", "title": f"Engineer {i}", "company": "Acme",
                       "source": "greenhouse", "description": f"Build things.\nJob {i}."})  # fmt: skip
        set_extraction(c, jid, skills=[{"name": "python", "requirement": "required"},
                                       {"name": "aws", "requirement": "good_to_have"}],
                       domain_bucket="backend", legitimacy="legitimate", extraction_confidence="high")  # fmt: skip
        set_score(c, jid, score=round(i * 0.0371, 4), features={"coverage": 0.5, "gap_distance": 0.1},
                  review_reason=["suspect"] if i >= 50 else None, score_version="v", embed_tag="t", skills_hash="h",
                  profile_hash="p")  # fmt: skip
        set_status(c, jid, "scored")
    yield c
    c.close()


def test_sample_is_stratified_split_and_excludes_the_review_list(conn):
    picks = rate.sample(conn)
    assert len(picks) == 30
    assert sum(p["split"] == "tune" for p in picks) == 20 and sum(p["split"] == "holdout" for p in picks) == 10
    assert all(int(p["job_id"].split(":")[1]) < 50 for p in picks)  # never a review-list job
    pool = sorted(range(50), key=lambda i: round(i * 0.0371, 4))
    for d in range(10):  # 3 per decile: 2 tune + 1 holdout
        stratum = {f"greenhouse:{i}" for i in pool[d * 5 : (d + 1) * 5]}
        mine = [p for p in picks if p["job_id"] in stratum]
        assert len(mine) == 3 and sorted(p["split"] for p in mine) == ["holdout", "tune", "tune"]
    assert [p["sitting"] for p in picks] == [1] * 15 + [2] * 15


def test_sample_is_deterministic_and_each_sitting_spans_the_score_range(conn):
    a, b = rate.sample(conn), rate.sample(conn)
    assert a == b
    pool = sorted(range(50), key=lambda i: round(i * 0.0371, 4))
    decile = {f"greenhouse:{i}": n // 5 for n, i in enumerate(pool)}
    order = [decile[p["job_id"]] for p in a]
    assert order != sorted(order)  # not drawn decile by decile
    for sitting in (1, 2):  # each sitting sees low and high scores alike
        mine = [decile[p["job_id"]] for p in a if p["sitting"] == sitting]
        assert min(mine) <= 2 and max(mine) >= 7


def test_sample_refuses_a_pool_that_is_too_small(conn):
    conn.execute("UPDATE jobs SET review_reason = '{suspect}' WHERE external_id::int >= 20")
    with pytest.raises(rate.SheetError):
        rate.sample(conn)


def test_the_sheet_is_blind(conn):
    picks = rate.sample(conn)
    sheet = rate.render_sheet(conn, picks)
    for key in FEATURE_KEYS:
        assert key not in sheet
    for p in picks:  # no score value appears either
        assert (
            f"{p['score_at_sampling']:.4f}" not in sheet
            and str(p["score_at_sampling"]) not in sheet
            or p["score_at_sampling"] == 0
        )
    assert sheet.count("- [ ] apply\n- [ ] maybe\n- [ ] skip\n") == 30  # task-list lines: tickable in a preview
    assert "aws, python" in sheet  # skills alphabetical
    descriptions = rate.render_descriptions(conn, picks)
    for key in FEATURE_KEYS:  # the companion file is blind too
        assert key not in descriptions


def test_descriptions_live_in_a_linked_companion_file(conn, tmp_path):
    sheet, key = tmp_path / "s.md", tmp_path / "k.json"
    rate.write_sample(conn, sheet=sheet, key=key)
    text = sheet.read_text("utf-8")
    descriptions = (tmp_path / rate.DESCRIPTIONS_PATH.name).read_text("utf-8")
    assert "<details>" not in text and "Build things." not in text  # nothing folded: editor and preview stay in step
    for n in range(1, 31):  # each job links to its own section, which holds that job's description
        assert f"](job_ratings_descriptions.md#j{n:02d})" in text
        section = descriptions.split(f"## J{n:02d}\n", 1)[1].split("\n## J", 1)[0]
        title = text.split(f"### J{n:02d}. ", 1)[1].split("\n", 1)[0]
        assert f"**{title}** at Acme" in section and "Build things." in section and "](s.md)" in section


def _tick(sheet: str, n: int, rating: str, reason: str) -> str:
    """Rate block J<n> the way the owner would."""
    head = f"### J{n:02d}."
    a = sheet.index(head)
    b = sheet.index("job_id:", a)
    block = sheet[a:b].replace(f"- [ ] {rating}", f"- [x] {rating}").replace("Reason: ", f"Reason: {reason}")
    return sheet[:a] + block + sheet[b:]


def test_ingest_appends_ticked_jobs_and_skips_the_rest(conn, tmp_path):
    sheet, key, out = tmp_path / "s.md", tmp_path / "k.json", tmp_path / "r.csv"
    rate.write_sample(conn, sheet=sheet, key=key)
    text = _tick(sheet.read_text("utf-8"), 1, "apply", "agent work, fresher friendly")
    text = _tick(text, 2, "skip", "needs 5 years")
    sheet.write_text(text, "utf-8")

    assert rate.ingest(sheet=sheet, key=key, ratings=out) == (2, 0)
    rows = list(csv.DictReader(out.open(encoding="utf-8")))
    assert [r["rating"] for r in rows] == ["apply", "skip"]
    assert rows[0]["reason"] == "agent work, fresher friendly"
    assert set(rows[0]) == set(rate.CSV_FIELDS) and rows[0]["split"] in ("tune", "holdout")

    assert rate.ingest(sheet=sheet, key=key, ratings=out) == (0, 2)  # re-ingest adds nothing


def test_a_changed_rating_is_a_new_row_and_the_latest_wins(conn, tmp_path):
    sheet, key, out = tmp_path / "s.md", tmp_path / "k.json", tmp_path / "r.csv"
    rate.write_sample(conn, sheet=sheet, key=key)
    base = sheet.read_text("utf-8")
    sheet.write_text(_tick(base, 1, "maybe", "unsure"), "utf-8")
    rate.ingest(sheet=sheet, key=key, ratings=out)
    sheet.write_text(_tick(base, 1, "apply", "on reflection, yes"), "utf-8")
    assert rate.ingest(sheet=sheet, key=key, ratings=out) == (1, 0)
    assert [r["rating"] for r in csv.DictReader(out.open(encoding="utf-8"))] == ["maybe", "apply"]


@pytest.mark.parametrize(
    ("ticks", "reason", "problem"),
    [
        (("apply", "maybe"), "two boxes", "exactly one"),
        (("apply",), "", "reason is required"),
        ((), "a reason but no tick", "exactly one"),
    ],
)
def test_a_badly_filled_job_is_refused_with_its_label(conn, ticks, reason, problem):
    sheet = rate.render_sheet(conn, rate.sample(conn))
    a = sheet.index("### J03.")
    b = sheet.index("job_id:", a)
    block = sheet[a:b]
    for t in ticks:
        block = block.replace(f"- [ ] {t}", f"- [x] {t}")
    block = block.replace("Reason: ", f"Reason: {reason}")
    with pytest.raises(rate.SheetError, match=f"J03: .*{problem}"):
        rate.parse_sheet(sheet[:a] + block + sheet[b:])


def test_sample_refuses_to_overwrite_an_existing_sheet(conn, tmp_path):
    sheet, key = tmp_path / "s.md", tmp_path / "k.json"
    rate.write_sample(conn, sheet=sheet, key=key)
    with pytest.raises(rate.SheetError, match="already exists"):
        rate.write_sample(conn, sheet=sheet, key=key)
    assert rate.write_sample(conn, sheet=sheet, key=key, force=True) == 30


def test_an_uppercase_x_counts_as_a_tick(conn):
    sheet = _tick(rate.render_sheet(conn, rate.sample(conn)), 1, "maybe", "fine")
    assert [r[1] for r in rate.parse_sheet(sheet.replace("- [x] maybe", "- [X] maybe"))] == ["maybe"]


def test_add_tied_draws_from_the_jobs_sharing_the_top_score(conn, tmp_path):
    sheet, key = tmp_path / "s.md", tmp_path / "k.json"
    rate.write_sample(conn, sheet=sheet, key=key)
    first = set(json.loads(key.read_text("utf-8"))["jobs"])
    top = conn.execute("SELECT max(score) FROM jobs WHERE status = 'scored'").fetchone()[0]
    tied = [f"greenhouse:t{i}" for i in range(20)]
    for jid in tied:
        upsert_job(conn, {"job_id": jid, "url": jid, "title": "AI Engineer", "company": "Acme", "source": "greenhouse",
                          "description": "x"})  # fmt: skip
        set_extraction(conn, jid, skills=[{"name": "python", "requirement": "required"}], domain_bucket="agent_llm",
                       legitimacy="legitimate", extraction_confidence="high")  # fmt: skip
        set_score(conn, jid, score=top + 1, features={"coverage": 1.0, "gap_distance": 0.0}, review_reason=None,
                  score_version="v", embed_tag="t", skills_hash="h", profile_hash="p")  # fmt: skip
        set_status(conn, jid, "scored")
    assert rate.write_addition(conn, sheet=sheet, key=key, tied=True) == 3
    meta = json.loads(key.read_text("utf-8"))
    added = {j: v for j, v in meta["jobs"].items() if j not in first}
    assert len(added) == 15 and set(added) <= set(tied)
    assert sorted(v["split"] for v in added.values()).count("holdout") == 5
    assert meta["sitting3"]["sampler_version"] == rate.TIED_SAMPLER_VERSION
    with pytest.raises(rate.SheetError, match="share the top score"):  # 5 tied jobs are left unrated
        rate.write_addition(conn, sheet=sheet, key=key, tied=True)


def test_add_appends_a_new_sitting_of_unrated_jobs(conn, tmp_path):
    sheet, key, out = tmp_path / "s.md", tmp_path / "k.json", tmp_path / "r.csv"
    rate.write_sample(conn, sheet=sheet, key=key)
    first = set(json.loads(key.read_text("utf-8"))["jobs"])
    assert rate.write_addition(conn, sheet=sheet, key=key) == 3
    meta = json.loads(key.read_text("utf-8"))
    added = {j: v for j, v in meta["jobs"].items() if j not in first}
    assert len(added) == 15 and all(v["sitting"] == 3 for v in added.values())
    assert sorted(v["split"] for v in added.values()).count("holdout") == 5  # 2 tune + 1 holdout per stratum
    assert meta["sitting3"]["sampler_version"] == rate.ADD_SAMPLER_VERSION
    text = sheet.read_text("utf-8")
    assert "## Sitting 3" in text and "### J31." in text and "### J45." in text and "### J46." not in text
    assert "## J31\n" in (tmp_path / rate.DESCRIPTIONS_PATH.name).read_text("utf-8")
    sheet.write_text(_tick(text, 31, "apply", "good fit"), "utf-8")
    assert rate.ingest(sheet=sheet, key=key, ratings=out) == (1, 0)
    row = next(csv.DictReader(out.open(encoding="utf-8")))
    assert row["sitting"] == "3" and row["sampler_version"] == rate.ADD_SAMPLER_VERSION
