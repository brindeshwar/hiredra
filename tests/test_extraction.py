"""Tests for hiredra.extraction (build step 3: skill-extraction agent).

No live network/API key anywhere here -- a fake chain stands in for the
LangChain structured-output chain, same style as tests/test_liveness.py's
_FakeLivenessProvider. The live smoke test (real Gemini call) is a separate,
manually-run script (scripts/smoke_test_extraction.py).
"""

from __future__ import annotations

import pytest

from hiredra import extraction
from hiredra.models import Model, load_models
from hiredra.storage import (
    connect,
    get_events,
    get_job,
    get_skill_vocab,
    init_db,
    set_extraction,
    set_status,
    upsert_job,
)

GEMINI = Model("gemini", "gemini", "gemini-3.5-flash-lite", key="GEMINI_API_KEY", requests_per_minute=15,
               requests_per_day=450, count_errors=True)  # fmt: skip
CONFIG = extraction.ExtractionConfig(
    min_description_chars=200,
    boilerplate_footers={"Acme": "FOOTER: equal opportunity employer etc."},
)


def _job(**overrides):
    job = {
        "job_id": overrides.pop("job_id", "greenhouse:j1"),
        "url": overrides.pop("url", "https://example.com/j1"),
        "title": "Backend Engineer",
        "company": "Acme",
        "description": "We build APIs with FastAPI and Python on a small backend team. " * 8,
        "source": "greenhouse",
    }
    job.update(overrides)
    return job


def _llm_skills(row):
    """The LLM's skills of a stored job, without the dictionary's (tested on their own below)."""
    return [{"name": s["name"], "requirement": s["requirement"]} for s in row["skills"] if s["source"] == "llm"]


def _filtered_job(conn, **overrides):
    job = _job(**overrides)
    upsert_job(conn, job)
    from hiredra.storage import set_status

    set_status(conn, job["job_id"], "filtered")
    return job["job_id"]


class _FakeChain:
    """Mirrors tests/test_liveness.py's fake-provider shape."""

    def __init__(self, result=None, error=None):
        self._result = result
        self._error = error
        self.calls = 0

    def invoke(self, prompt):
        self.calls += 1
        if self._error is not None:
            raise self._error
        return self._result


def _result(**overrides):
    base = dict(
        skills=[
            extraction.SkillItem(name="FastAPI", requirement="required"),
            extraction.SkillItem(name="python", requirement="good_to_have"),
        ],
        domain_bucket="backend",
        legitimacy="legitimate",
        extraction_confidence="high",
    )
    base.update(overrides)
    return extraction.ExtractionResult(**base)


# --- preprocessing: what is stripped (the boilerplate footer, a leading "About <Company>" paragraph) ----
@pytest.mark.parametrize(
    ("text", "company", "clean", "note_has"),
    [
        pytest.param(
            "Real JD content here.\n\nFOOTER: equal opportunity employer etc.",
            "Acme",
            "Real JD content here.",
            "boilerplate footer",
            id="boilerplate_footer_exact_match",
        ),
        # Stripe/OpenAI's real shape: "About X" as its own bare header line, then the mission text as a separate
        # paragraph -- both get consumed.
        pytest.param(
            "About Stripe\n\nStripe is a financial infrastructure platform for "
            "businesses and does many things.\n\nWhat you'll do\n\nBuild things.",
            "Stripe",
            "What you'll do\n\nBuild things.",
            "About Stripe",
            id="about_paragraph_bare_header_plus_mission_paragraph",
        ),
        # "About X" with real content in the SAME paragraph (no bare header line) -- only that one paragraph is
        # consumed.
        pytest.param(
            "About Acme is a great place to build things.\n\nWhat you'll do\n\nBuild things.",
            "Acme",
            "What you'll do\n\nBuild things.",
            "About Acme",
            id="about_paragraph_single_paragraph_shape",
        ),
    ],
)
def test_preprocess_strips(text, company, clean, note_has):
    got, log = extraction.preprocess(text, company, CONFIG)
    assert got == clean
    assert any(note_has in note for note in log)


# --- preprocessing: what is left alone ----------------------------------------------------------------
@pytest.mark.parametrize(
    ("text", "company"),
    [
        # the footer text is close but not byte-identical -- must not strip.
        pytest.param(
            "Real JD content here.\n\nFOOTER: equal opportunity employer, etc.", "Acme", id="footer_near_miss"
        ),
        pytest.param(
            "Real JD content here.\n\nFOOTER: equal opportunity employer etc.",
            "SomeOtherCo",
            id="footer_no_entry_for_company_is_a_noop",
        ),
        # "About" mentioned later in the text must survive untouched.
        pytest.param(
            "What you'll do\n\nBuild things. Learn more about Stripe on our site.",
            "Stripe",
            id="about_paragraph_only_the_leading_one",
        ),
        pytest.param(
            "About Stripe is a company with no blank line anywhere in this JD",
            "Stripe",
            id="about_paragraph_no_blank_line_leaves_text_alone",
        ),
    ],
)
def test_preprocess_leaves_alone(text, company):
    assert extraction.preprocess(text, company, CONFIG) == (text, [])


# --- preprocessing: markdown unescape + blank-line collapse -----------------
@pytest.mark.parametrize(
    ("text", "clean"),
    [
        # the verified characterization set: \- \. \( \) \* \#
        pytest.param(
            "open\\-weight LLMs \\(on\\-premise\\)\\. Rated \\#1\\.",
            "open-weight LLMs (on-premise). Rated #1.",
            id="unescape_markdown_punctuation",
        ),
        pytest.param("A bullet\n\n\n\n\nAnother bullet", "A bullet\n\nAnother bullet", id="collapse_blank_lines"),
    ],
)
def test_preprocess_normalises(text, clean):
    assert extraction.preprocess(text, "Acme", CONFIG)[0] == clean


def test_preprocess_strips_are_independent_and_composable():
    text = (
        "About Acme\n\nWe build things.\n\nRequirements\n\nPython\\-based work.\n\n\n\n"
        "FOOTER: equal opportunity employer etc."
    )
    clean, log = extraction.preprocess(text, "Acme", CONFIG)
    assert clean == "Requirements\n\nPython-based work."
    assert len(log) == 2


# --- run_extraction: skip-thin gate ------------------------------------------
def test_run_extraction_skips_a_too_thin_body_without_calling_the_model(pg_url):
    conn = connect(pg_url)
    init_db(conn)
    job_id = _filtered_job(conn, description="too short")
    chain = _FakeChain(result=_result())

    stats = extraction.run_extraction(conn, CONFIG, chain=chain, model=GEMINI)

    assert chain.calls == 0
    assert stats.skipped_thin == 1 and stats.extracted == 0
    row = get_job(conn, job_id)
    assert row["status"] == "extracted"
    assert row["extraction_confidence"] == "low"
    assert row["domain_bucket"] is None and row["legitimacy"] is None
    assert row["skills"] == []
    notes = [e["detail"] for e in get_events(conn, job_id) if e["kind"] == "note"]
    assert "extraction: skipped-thin" in notes
    conn.close()


def test_run_extraction_skip_threshold_is_measured_post_preprocessing(pg_url):
    # Real content alone is under 200 chars; only the (stripped) footer
    # pushes the RAW length over 200. The skip check must fire on the
    # post-strip length, not the raw one.
    real_content = "Short real bit. " * 10  # 170 chars, under the threshold
    footer = CONFIG.boilerplate_footers["Acme"]
    text = f"{real_content}\n\n{footer}"
    assert len(real_content) < 200 <= len(text)  # confirms the raw-vs-post-strip gap this test needs

    conn = connect(pg_url)
    init_db(conn)
    job_id = _filtered_job(conn, description=text, company="Acme")
    chain = _FakeChain(result=_result())

    extraction.run_extraction(conn, CONFIG, chain=chain, model=GEMINI)

    assert chain.calls == 0
    assert get_job(conn, job_id)["extraction_confidence"] == "low"
    conn.close()


# --- run_extraction: normal call path ----------------------------------------
def test_run_extraction_writes_all_four_fields_and_advances_status(pg_url):
    conn = connect(pg_url)
    init_db(conn)
    job_id = _filtered_job(conn)
    chain = _FakeChain(result=_result())

    stats = extraction.run_extraction(conn, CONFIG, chain=chain, model=GEMINI)

    assert chain.calls == 1
    assert stats.extracted == 1
    row = get_job(conn, job_id)
    assert row["status"] == "extracted"
    assert row["domain_bucket"] == "backend"
    assert row["legitimacy"] == "legitimate"
    assert row["extraction_confidence"] == "high"
    assert _llm_skills(row) == [
        {"name": "fastapi", "requirement": "required"},
        {"name": "python", "requirement": "good_to_have"},
    ]
    conn.close()


def test_run_extraction_canonicalizes_skill_names_through_the_vocab(pg_url):
    conn = connect(pg_url)
    init_db(conn)
    job_id = _filtered_job(conn)
    chain = _FakeChain(
        result=_result(
            skills=[
                extraction.SkillItem(name="  FastAPI  ", requirement="required"),
            ]
        )
    )

    extraction.run_extraction(conn, CONFIG, chain=chain, model=GEMINI)

    assert get_skill_vocab(conn, "fastapi") is not None
    assert _llm_skills(get_job(conn, job_id)) == [{"name": "fastapi", "requirement": "required"}]
    conn.close()


def test_run_extraction_never_calls_the_model_for_already_extracted_jobs(pg_url):
    conn = connect(pg_url)
    init_db(conn)
    _filtered_job(conn)
    chain = _FakeChain(result=_result())
    extraction.run_extraction(conn, CONFIG, chain=chain, model=GEMINI)  # first pass: extracts it

    stats2 = extraction.run_extraction(conn, CONFIG, chain=chain, model=GEMINI)  # resumed pass

    assert stats2.seen == 0  # nothing left at status='filtered'
    assert chain.calls == 1  # not called again
    conn.close()


# --- run_extraction: failure classes (M0.1) -----------------------------------
# Each test proves one row of run_extraction's failure table.
import httpx  # noqa: E402
import pytest  # noqa: E402
from google.genai.errors import ClientError, ServerError  # noqa: E402
from langchain_core.exceptions import OutputParserException  # noqa: E402

from hiredra.lock import RunLock  # noqa: E402
from hiredra.quota import DailyUsage  # noqa: E402

_PER_MINUTE = "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"
_PER_DAY = "GenerateRequestsPerDayPerProjectPerModel-FreeTier"


def _wrapped(cause: BaseException) -> Exception:
    """How langchain-google-genai surfaces an SDK error: wrapped, cause chained."""
    try:
        raise RuntimeError("Error calling model") from cause
    except RuntimeError as e:
        return e


def _quota_429(quota_id: str, retry_delay: str = "20s") -> Exception:
    details = [
        {
            "@type": "type.googleapis.com/google.rpc.QuotaFailure",
            "violations": [{"quotaId": quota_id, "quotaValue": "500"}],
        },
        {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": retry_delay},
    ]
    return _wrapped(ClientError(429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "details": details}}))


class _ScriptChain:
    """Answers from a script, one item per call: a result, ``None``, or an exception to raise.
    Once the script runs out it keeps answering with a good result."""

    def __init__(self, *script):
        self.script = list(script)
        self.calls = 0

    def invoke(self, prompt):
        self.calls += 1
        item = self.script.pop(0) if self.script else _result()
        if isinstance(item, BaseException):
            raise item
        return item


@pytest.fixture()
def db(pg_url):
    c = connect(pg_url)
    init_db(c)
    yield c
    c.close()


def _usage(conn, budget=450):
    return DailyUsage(budget, conn, "gemini", GEMINI.model)


def _run(conn, chain, **kw):
    kw.setdefault("sleep", lambda s: None)
    return extraction.run_extraction(conn, CONFIG, chain=chain, model=GEMINI, **kw)


def _status(conn, job_id):
    return get_job(conn, job_id)["status"]


def _notes(conn, job_id):
    return [e["detail"] for e in get_events(conn, job_id) if e["kind"] == "note"]


def test_unknown_error_is_reraised_and_the_job_stays_filtered(db):
    job_id = _filtered_job(db)
    with pytest.raises(RuntimeError, match="boom"):
        _run(db, _ScriptChain(RuntimeError("boom")))
    assert _status(db, job_id) == "filtered"


def test_finished_jobs_stay_saved_when_a_bug_is_raised(db):
    first = _filtered_job(db, job_id="greenhouse:a", url="u://a")
    second = _filtered_job(db, job_id="greenhouse:b", url="u://b")
    with pytest.raises(KeyError):
        _run(db, _ScriptChain(_result(), KeyError("bug")))
    assert _status(db, first) == "extracted" and _status(db, second) == "filtered"


def test_googles_daily_quota_stops_the_run_marks_the_counter_and_is_not_retried(db, tmp_path):
    a = _filtered_job(db, job_id="greenhouse:a", url="u://a")
    b = _filtered_job(db, job_id="greenhouse:b", url="u://b")
    usage = _usage(db)
    chain = _ScriptChain(_quota_429(_PER_DAY, retry_delay="41000s"))

    stats = _run(db, chain, usage=usage)

    assert stats.stopped == "daily_quota" and chain.calls == 1
    assert usage.exhausted() and usage.used() == 1  # the attempt is counted even though Google refused it
    assert _status(db, a) == "filtered" and _status(db, b) == "filtered"


def test_our_own_budget_stops_before_the_call(db, tmp_path):
    a = _filtered_job(db, job_id="greenhouse:a", url="u://a")
    b = _filtered_job(db, job_id="greenhouse:b", url="u://b")
    usage = _usage(db, budget=1)
    chain = _ScriptChain()

    stats = _run(db, chain, usage=usage)

    assert stats.stopped == "daily_quota" and stats.extracted == 1
    assert chain.calls == 1  # the second job never reached Google
    assert usage.used() == 1 and not usage.exhausted()  # our cap, not Google's: nothing marked
    assert _status(db, a) == "extracted" and _status(db, b) == "filtered"


def test_a_spent_budget_means_zero_calls(db, tmp_path):
    _filtered_job(db)
    usage = _usage(db)
    usage.mark_exhausted("earlier today")
    chain = _ScriptChain()

    stats = _run(db, chain, usage=usage)

    assert stats.stopped == "daily_quota" and stats.seen == 0 and chain.calls == 0


def test_a_per_minute_429_is_retried_then_succeeds(db, tmp_path):
    job_id = _filtered_job(db)
    usage = _usage(db)
    slept: list[float] = []
    chain = _ScriptChain(_quota_429(_PER_MINUTE))

    stats = _run(db, chain, usage=usage, sleep=slept.append)

    assert stats.extracted == 1 and chain.calls == 2
    assert any(21.0 <= s < 22.0 for s in slept)  # the server's 20s retryDelay + 1s margin + up to 1s jitter
    assert usage.used() == 2  # both attempts are counted, the rejected one too
    assert _status(db, job_id) == "extracted"


@pytest.mark.parametrize(
    "error",
    [
        _quota_429(_PER_MINUTE),
        _wrapped(ServerError(503, {"error": {"message": "unavailable"}})),
        _wrapped(httpx.ConnectError("connection reset")),
    ],
    ids=["429-per-minute", "503", "network"],
)
def test_transient_trouble_is_retried_until_it_clears(db, error):
    # the owner's rule: keep trying, never stop on a passing failure
    job_id = _filtered_job(db)
    chain = _ScriptChain(*[error] * 9)

    stats = _run(db, chain)

    assert stats.stopped is None and stats.extracted == 1 and chain.calls == 10
    assert _status(db, job_id) == "extracted"


def test_retrying_stops_only_at_the_daily_budget(db):
    job_id = _filtered_job(db)
    error = _wrapped(httpx.ConnectError("connection reset"))
    chain = _ScriptChain(*[error] * 50)

    stats = _run(db, chain, usage=_usage(db, budget=6))

    assert stats.stopped == "daily_quota" and chain.calls == 6  # every attempt is counted against the day
    assert _status(db, job_id) == "filtered"


@pytest.mark.parametrize("code", [400, 401, 403, 404])
def test_an_api_error_stops_at_once(db, code):
    _filtered_job(db, job_id="greenhouse:a", url="u://a")
    _filtered_job(db, job_id="greenhouse:b", url="u://b")
    chain = _ScriptChain(_wrapped(ClientError(code, {"error": {"message": "no"}})))

    stats = _run(db, chain)

    assert stats.stopped == "api_error" and chain.calls == 1 and stats.seen == 1


@pytest.mark.parametrize(
    "bad",
    [None, OutputParserException("not JSON"), "validation"],
    ids=["None", "unparsable", "validation"],
)
def test_a_schema_error_is_noted_and_the_run_goes_on(db, tmp_path, bad):
    if bad == "validation":
        try:
            extraction.ExtractionResult(
                skills=[], domain_bucket="nope", legitimacy="legitimate", extraction_confidence="high"
            )
        except Exception as err:  # pydantic.ValidationError
            bad = err
    a = _filtered_job(db, job_id="greenhouse:a", url="u://a")
    b = _filtered_job(db, job_id="greenhouse:b", url="u://b")
    usage = _usage(db)

    stats = _run(db, _ScriptChain(bad), usage=usage)

    assert stats.schema_failed == 1 and stats.extracted == 1 and stats.stopped is None
    assert _status(db, a) == "filtered" and _status(db, b) == "extracted"
    assert any(n.startswith("extraction: schema error (") for n in _notes(db, a))
    assert usage.used() == 2  # Google answered both times, so both count


def test_three_schema_errors_in_a_row_stop_the_run(db):
    ids = [_filtered_job(db, job_id=f"greenhouse:j{i}", url=f"u://{i}") for i in range(4)]
    chain = _ScriptChain(None, None, None)

    stats = _run(db, chain)

    assert stats.stopped == "schema_error" and stats.schema_failed == 3
    assert chain.calls == 3 and _status(db, ids[3]) == "filtered"  # the 4th job was never sent


def test_a_success_resets_the_schema_error_streak(db):
    for i in range(5):
        _filtered_job(db, job_id=f"greenhouse:j{i}", url=f"u://{i}")
    stats = _run(db, _ScriptChain(None, None, _result(), None, None))
    assert stats.stopped is None and stats.schema_failed == 4 and stats.extracted == 1


def test_limit_caps_the_jobs_processed(db):
    for i in range(3):
        _filtered_job(db, job_id=f"greenhouse:j{i}", url=f"u://{i}")
    chain = _ScriptChain()
    stats = _run(db, chain, limit=2)
    assert stats.seen == 2 and chain.calls == 2


# --- the extraction stamp ------------------------------------------------------
def test_every_written_job_carries_the_stamp(db):
    called = _filtered_job(db, job_id="greenhouse:a", url="u://a")
    thin = _filtered_job(db, job_id="greenhouse:b", url="u://b", description="too short")
    _run(db, _ScriptChain())
    stamp = extraction.extraction_version(CONFIG, GEMINI.model)
    assert stamp.startswith("gemini-3.5-flash-lite:") and len(stamp.split(":")[1]) == 8
    assert get_job(db, called)["extraction_version"] == stamp
    assert get_job(db, thin)["extraction_version"] == stamp


def test_changing_the_prompt_changes_the_stamp_and_stale_lists_exactly_those_jobs(db, monkeypatch):
    old = _filtered_job(db, job_id="greenhouse:old", url="u://old")
    _run(db, _ScriptChain())
    old_stamp = extraction.extraction_version(CONFIG, GEMINI.model)
    assert extraction.stale_jobs(db, CONFIG) == {}

    monkeypatch.setattr(extraction, "_PROMPT_PREFIX", extraction._PROMPT_PREFIX + "Be brief.\n")
    assert extraction.extraction_version(CONFIG, GEMINI.model) != old_stamp
    new = _filtered_job(db, job_id="greenhouse:new", url="u://new")
    _run(db, _ScriptChain())

    groups = extraction.stale_jobs(db, CONFIG)
    assert list(groups) == [old_stamp]
    assert [j["job_id"] for j in groups[old_stamp]] == [old]
    assert new not in {j["job_id"] for jobs in groups.values() for j in jobs}


def test_changing_the_schema_changes_the_stamp(monkeypatch):
    before = extraction.extraction_version(None, GEMINI.model)
    monkeypatch.setattr(extraction.ExtractionResult, "model_json_schema", classmethod(lambda cls: {"changed": True}))
    assert extraction.extraction_version(None, GEMINI.model) != before


# --- config + CLI ----------------------------------------------------------------
def test_the_shipped_config_gives_a_450_budget():
    assert extraction.load_models().get("gemini").requests_per_day == 450


def _cli_paths(tmp_path, pg_url):
    path = pg_url
    conn = connect(path)
    init_db(conn)
    _filtered_job(conn)
    conn.close()
    return [
        "--db",
        str(path),
    ]


def test_cli_ok_run_prints_the_final_line(tmp_path, monkeypatch, capsys, pg_url):
    monkeypatch.setattr(extraction, "make_chain", lambda model, schema: _ScriptChain())
    monkeypatch.setattr(extraction._Pacer, "wait", lambda self: None)
    assert extraction.main(_cli_paths(tmp_path, pg_url)) == 0
    out = capsys.readouterr().out.strip().splitlines()[-1]
    assert out == "gemini: seen=1 extracted=1 skipped_thin=0 schema_failed=0 stopped=none used_today=1/450"


def test_cli_stop_exits_2_with_the_reason(tmp_path, monkeypatch, capsys, pg_url):
    error = _wrapped(ClientError(403, {"error": {"message": "API key not valid"}}))
    monkeypatch.setattr(extraction, "make_chain", lambda model, schema: _ScriptChain(error))
    assert extraction.main(_cli_paths(tmp_path, pg_url)) == 2
    out = capsys.readouterr().out
    assert "STOPPED (api_error)" in out and "stopped=api_error" in out


def test_cli_a_spent_budget_exits_2_without_building_a_chain(tmp_path, monkeypatch, capsys, pg_url):
    args = _cli_paths(tmp_path, pg_url)
    c = connect(pg_url)
    DailyUsage(450, c, "gemini", GEMINI.model).mark_exhausted("earlier")
    c.close()

    def no_chain(**kw):
        raise AssertionError("a chain was built")

    monkeypatch.setattr(extraction, "make_chain", no_chain)
    assert extraction.main([*args, "--model", "gemini"]) == 2
    assert "NOT RUN" in capsys.readouterr().out


def test_cli_second_process_gets_exit_4(tmp_path, monkeypatch, capsys, pg_url):
    args = _cli_paths(tmp_path, pg_url)
    monkeypatch.setattr(extraction, "make_chain", lambda model, schema: _ScriptChain())
    with RunLock("llm", what="tailoring", url=pg_url):
        assert extraction.main(args) == 4
    out = capsys.readouterr().out
    assert "NOT RUN: another model run is in progress" in out and "tailoring" in out


def test_cli_missing_key_is_a_config_error(tmp_path, monkeypatch, pg_url):
    assert extraction.main(_cli_paths(tmp_path, pg_url)) == 1


def test_cli_stale_lists_without_any_call(tmp_path, monkeypatch, capsys, pg_url):
    args = _cli_paths(tmp_path, pg_url)
    monkeypatch.setattr(extraction, "make_chain", lambda model, schema: _ScriptChain())
    monkeypatch.setattr(extraction._Pacer, "wait", lambda self: None)
    extraction.main(args)
    monkeypatch.setattr(extraction, "_PROMPT_PREFIX", "a new prompt\n")
    monkeypatch.setattr(extraction, "make_chain", lambda model, schema: pytest.fail("no call expected"))
    assert extraction.main([*args, "--stale"]) == 0
    out = capsys.readouterr().out
    assert "stale: 1" in out and "j1  Acme -- Backend Engineer" in out


# --- guards: code enforces what the model is not trusted with (rule 3) ------------------------
import dataclasses  # noqa: E402

GUARDED = extraction.ExtractionConfig(
    min_description_chars=200,
    max_skills=3,
    max_skill_words=4,
    generic_skills=frozenset({"testing", "ai", "backend"}),
    skill_synonyms={"gcp": ("google cloud",), "nodejs": ("node.js",)},
)
_JD = (
    "We ship Python services on Google Cloud with Node.js tooling, REST APIs and pipelines for data. "
    "You write tests, care about testing, know some Go and C, and enjoy good AI work."
)


def _items(*names, req="required"):
    return [extraction.SkillItem(name=n, requirement=req) for n in names]


@pytest.mark.parametrize(
    ("name", "grounded"),
    [
        ("python", True),
        ("gcp", True),  # synonym: Google Cloud
        ("nodejs", True),  # synonym, and compact form of node.js
        ("rest api", True),  # prefix: "apis"
        ("data pipelines", True),  # every word present
        ("go", True),
        ("c", True),
        ("kafka", False),
        ("pytorch", False),
        ("cobol", False),
        ("data warehouse", False),  # every word must be present, not just "data"
    ],
)
def test_is_grounded(name, grounded):
    jd = f" {extraction._norm(_JD)} "
    assert extraction.is_grounded(name, jd, GUARDED.skill_synonyms) is grounded


def test_short_names_need_a_whole_word():
    jd = f" {extraction._norm('a good cat in a cave')} "
    assert not extraction.is_grounded("go", jd, {}) and not extraction.is_grounded("c", jd, {})


def test_apply_guards_drops_each_kind_and_caps_required_first():
    skills = (
        _items("kafka", "testing", "building reliable large scale distributed systems", "python")
        + _items("go", req="good_to_have")
        + _items("gcp", "rest api")
    )
    kept, dropped = extraction.apply_guards(skills, _JD, GUARDED)
    assert [i.name for i in kept] == ["python", "gcp", "rest api"]  # required first, cap 3
    assert dropped == {
        "ungrounded": ["kafka"],
        "generic": ["testing"],
        "too long": ["building reliable large scale distributed systems"],
        "over cap": ["go"],
    }


def test_guards_run_inside_extraction_and_are_noted(db):
    job_id = _filtered_job(db, description=_JD * 2)
    result = _result(skills=_items("python", "kafka", "ai"))
    extraction.run_extraction(db, GUARDED, chain=_ScriptChain(result), sleep=lambda s: None, model=GEMINI)
    row = get_job(db, job_id)
    assert [s["name"] for s in _llm_skills(row)] == ["python"]
    assert row["extraction_confidence"] == "high"
    assert any("guards dropped ungrounded: kafka; generic: ai" in n for n in _notes(db, job_id))
    assert row["extraction_version"] == extraction.extraction_version(GUARDED, GEMINI.model)


def test_no_surviving_skill_means_low_confidence(db):
    job_id = _filtered_job(db, description=_JD * 2)
    extraction.run_extraction(
        db, GUARDED, chain=_ScriptChain(_result(skills=_items("kafka"))), sleep=lambda s: None, model=GEMINI
    )
    row = get_job(db, job_id)
    assert _llm_skills(row) == [] and row["extraction_confidence"] == "low"


def test_guard_settings_are_part_of_the_stamp():
    base = extraction.extraction_version(GUARDED, GEMINI.model)
    assert base != extraction.extraction_version(None, GEMINI.model)  # unguarded differs
    for change in (
        {"max_skills": 4},
        {"max_skill_words": 3},
        {"generic_skills": frozenset({"testing"})},
        {"skill_synonyms": {"gcp": ("gcloud",)}},
    ):
        assert extraction.extraction_version(dataclasses.replace(GUARDED, **change), GEMINI.model) != base, change


def test_the_shipped_guard_config_loads():
    cfg = extraction.load_extraction_config()
    assert cfg.max_skills == 25 and "ai" in cfg.generic_skills and "google cloud" in cfg.skill_synonyms["gcp"]


def test_reguard_filters_only_unguarded_extracted_jobs(db):
    unguarded = extraction.extraction_version(None, GEMINI.model)
    a = _filtered_job(db, job_id="greenhouse:a", url="u://a", description=_JD * 2)
    b = _filtered_job(db, job_id="greenhouse:b", url="u://b", description=_JD * 2)
    for jid, stamp in ((a, unguarded), (b, "older:prompt")):
        set_extraction(db, jid, skills=[{"name": "kafka", "requirement": "required"},
                                        {"name": "python", "requirement": "required"}],
                       domain_bucket=None, legitimacy=None, extraction_confidence="high",
                       extraction_version=stamp)  # fmt: skip
        set_status(db, jid, "extracted")

    counts = extraction.reguard_jobs(db, GUARDED)

    assert counts == {"jobs": 1, "skills_dropped": 1, "now_low_confidence": 0}
    row = get_job(db, a)
    assert [s["name"] for s in row["skills"]] == ["python"]
    assert row["extraction_version"] == extraction.extraction_version(GUARDED, GEMINI.model)
    assert get_job(db, b)["extraction_version"] == "older:prompt"  # a different prompt: re-extract, not reguard
    assert extraction.reguard_jobs(db, GUARDED)["jobs"] == 0  # idempotent


def test_cli_reguard(tmp_path, capsys, pg_url):
    args = _cli_paths(tmp_path, pg_url)
    assert extraction.main([*args, "--reguard"]) == 0
    assert "reguard: 0 job(s) re-checked" in capsys.readouterr().out


def test_the_wait_doubles_from_1_second_with_jitter_up_to_2_minutes(db):
    # the owner's retry rule: 1, 2, 4, 8 s and on, each with up to the same again of random jitter
    _filtered_job(db)
    error = _wrapped(httpx.ConnectError("connection reset"))
    waits: list[float] = []

    _run(db, _ScriptChain(*[error] * 9), sleep=waits.append)

    retry_waits = [w for w in waits if w >= 1.0]
    assert len(retry_waits) == 9
    for wait, base in zip(retry_waits, (1, 2, 4, 8, 16, 32, 64, 128, 256), strict=True):
        assert min(base, 120) <= wait <= min(2 * base, 120)


def test_a_meter_that_counts_only_accepted_requests_keeps_trying_past_its_budget_of_errors(db):
    # NVIDIA (owner, 2026-11-11): a request counts once it is accepted, not when it fails
    job_id = _filtered_job(db)
    error = _wrapped(httpx.ConnectError("connection reset"))
    usage = DailyUsage(3, db, "nvidia", "some-model", count_errors=False)

    stats = _run(db, _ScriptChain(*[error] * 8), usage=usage)

    assert stats.stopped is None and _status(db, job_id) == "extracted"
    assert usage.used() == 1  # eight failures, one accepted request


def test_the_nvidia_guard_is_10000_a_day_and_counts_only_accepted_requests():
    nvidia = load_models().get("nvidia")
    assert nvidia.requests_per_day == 10000 and nvidia.count_errors is False
