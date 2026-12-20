"""Tests for hiredra.models: the settings, the call any OpenAI-style service can answer, and the reading step handing
over from one model to the next. No network: a mock HTTP transport stands in for every service, and conftest blanks
the real keys."""

from __future__ import annotations

import json
import random

import httpx
import pytest
from pydantic import ValidationError

from hiredra import extraction, models
from hiredra.models import Model, ModelError, OpenAIChain, load_models
from hiredra.quota import (
    HTTPProviderRefused,
    HTTPProviderSpent,
    HTTPProviderTransient,
    classify_failure,
    jittered_wait,
)
from hiredra.storage import connect, get_job, init_db, set_status, upsert_job

MODEL = Model("some", "openai", "maker/test-model", url="https://api.example.com/v1/", extra={"thinking": False})
GOOD = {
    "skills": [{"name": "python", "requirement": "required"}],
    "domain_bucket": "backend",
    "legitimacy": "legitimate",
    "extraction_confidence": "high",
}


def _chain(handler, model=MODEL) -> tuple[OpenAIChain, list[dict]]:
    """The chain, and every request body the service received. ``handler(body) -> httpx.Response``."""
    seen: list[dict] = []

    def record(request: httpx.Request) -> httpx.Response:
        assert request.url == "https://api.example.com/v1/chat/completions"
        seen.append(json.loads(request.content))
        return handler(seen[-1])

    client = httpx.Client(transport=httpx.MockTransport(record), headers={"Authorization": "Bearer test-key"})
    return OpenAIChain(model, extraction.ExtractionResult, client=client), seen


def _says(content: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


def _answers(content: str):
    return lambda body: _says(content)


def _fails(status: int, text: str = "nope", headers: dict | None = None):
    return lambda body: httpx.Response(status, text=text, headers=headers or {})


# ── the settings ────────────────────────────────────────────────────────────
def test_the_shipped_models_load_and_are_used_as_the_owner_decided():
    m = load_models()
    assert [x.name for x in m.reading] == ["gemini", "nvidia"] and m.writing.name == "nvidia"


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("models: {a: {api: other, model: x}}", "a: api must be one of gemini, openai"),
        ("models: {a: {api: openai, url: 'https://x/v1'}}", "a: model is missing"),
        ("models: {a: {api: openai, model: x}}", "a: url is missing"),
        ("models: {a: {api: gemini, model: x}}", "a: key is missing"),
        ("models: {a: {api: openai, model: x, url: 'http://x/v1', rpm: 3}}", "a: unknown setting.s. rpm"),
        ("models: {a: {api: openai, model: x, url: 'http://x/v1'}}\nreading: [b]\nwriting: a", "no model named 'b'"),
        ("models: {a: {api: openai, model: x, url: 'http://x/v1'}}\nreading: [a]", "one under writing"),
    ],
)
def test_wrong_settings_say_what_to_change(tmp_path, text, why):
    (tmp_path / "m.yml").write_text(text, encoding="utf-8")
    with pytest.raises(ModelError, match=why):
        load_models(tmp_path / "m.yml")


def test_a_missing_key_names_its_variable_and_a_local_model_needs_none():
    with pytest.raises(ModelError, match="NVIDIA_API_KEY is not set"):
        models.make_chain(load_models().get("nvidia"), extraction.ExtractionResult)  # conftest blanks the real key
    local = models.make_chain(Model("l", "openai", "m", url="http://127.0.0.1:1/v1"), extraction.ExtractionResult)
    assert "authorization" not in local._client.headers


# ── the request ─────────────────────────────────────────────────────────────
def test_the_request_forces_the_schema_and_carries_the_models_own_options():
    chain, seen = _chain(_answers(json.dumps(GOOD)))
    chain.invoke("read this")
    body = seen[0]
    assert body["model"] == "maker/test-model" and body["temperature"] == 0 and body["thinking"] is False
    assert body["response_format"]["json_schema"]["schema"] == extraction.ExtractionResult.model_json_schema()
    assert body["messages"] == [{"role": "user", "content": "read this"}]


def test_what_a_service_refuses_is_changed_once_and_remembered():
    def picky(body):
        for option in ("max_tokens", "temperature", "thinking"):
            if option in body:
                return httpx.Response(400, text=f"Unsupported parameter: '{option}'")
        if body.get("response_format", {}).get("type") == "json_schema":
            return httpx.Response(422, text="response_format is not supported by this model")
        return _says(json.dumps(GOOD))

    chain, seen = _chain(picky)
    assert chain.invoke("read this").domain_bucket == "backend"
    last = seen[-1]
    assert last["max_completion_tokens"] == MODEL.max_tokens and last["response_format"] == {"type": "json_object"}
    assert "It must follow this JSON schema" in last["messages"][0]["content"]
    asked = len(seen)
    chain.invoke("and this")
    assert len(seen) == asked + 1  # the second call is right at once


def test_a_service_that_ignores_the_schema_is_asked_in_the_prompt():
    def ignores(body):
        return _says(json.dumps(GOOD) if "JSON schema" in body["messages"][0]["content"] else "Python and SQL!")

    chain, _ = _chain(ignores)
    assert chain.invoke("x").skills[0].name == "python" and chain.format == "json_object"


def test_a_request_refused_in_every_form_shows_the_first_reason():
    chain, seen = _chain(_fails(400, "this model's context is too short"))
    with pytest.raises(HTTPProviderRefused, match="context is too short"):
        chain.invoke("x")
    assert len(seen) == len(OpenAIChain.FORMATS)


# ── answers ─────────────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    "content",
    [
        json.dumps(GOOD),
        "<think>let me see</think>" + json.dumps(GOOD),
        "Here you go:\n```json\n" + json.dumps(GOOD) + "\n```",
    ],
    ids=["plain", "think-tag", "fenced"],
)
def test_a_good_answer_parses(content):
    chain, _ = _chain(_answers(content))
    result = chain.invoke("x")
    assert result.domain_bucket == "backend" and result.skills[0].name == "python"


def test_an_answer_cut_off_at_the_limit_gets_more_room_twice_at_most():
    def cut(text, room):
        def handler(body):
            if body["max_tokens"] >= room:
                return _says(json.dumps(GOOD))
            return httpx.Response(200, json={"choices": [{"message": {"content": text}, "finish_reason": "length"}]})

        return handler

    for text in ('{"skills": [{"na', "<think>hmm"):
        chain, seen = _chain(cut(text, 4 * MODEL.max_tokens))
        assert chain.invoke("x").domain_bucket == "backend" and len(seen) == 3
    chain, seen = _chain(cut("", 10**9))
    assert chain.invoke("x") is None and len(seen) == 3


def test_an_empty_answer_is_none():
    chain, _ = _chain(_answers("<think>only thoughts</think>"))
    assert chain.invoke("x") is None


def test_a_wrong_shape_is_a_validation_error():
    chain, _ = _chain(_answers(json.dumps({"skills": [], "domain_bucket": "frontend"})))
    with pytest.raises(ValidationError):
        chain.invoke("x")


# ── failures map onto the shared classes ───────────────────────────────────
@pytest.mark.parametrize("status", [408, 429, 500, 503])
def test_passing_trouble_is_transient_and_carries_retry_after(status):
    chain, _ = _chain(_fails(status, headers={"retry-after": "7"}))
    with pytest.raises(HTTPProviderTransient) as info:
        chain.invoke("x")
    assert classify_failure(info.value) == "transient" and info.value.retry_after == 7.0


@pytest.mark.parametrize(
    ("status", "text", "headers", "spent"),
    [
        (402, "Insufficient credits", {}, True),
        (429, '{"error": {"code": "insufficient_quota"}}', {}, True),
        (429, "Rate limit reached: requests per day", {"retry-after": "3600"}, True),
        (429, "Rate limit reached: requests per day", {"retry-after": "20"}, False),  # a short wait is a short wait
        (429, "Too many requests", {}, False),
    ],
)
def test_a_used_up_day_or_account_hands_over_instead_of_waiting(status, text, headers, spent):
    chain, _ = _chain(_fails(status, text, headers))
    with pytest.raises(HTTPProviderSpent if spent else HTTPProviderTransient) as info:
        chain.invoke("x")
    assert classify_failure(info.value) == ("daily_quota" if spent else "transient")


@pytest.mark.parametrize("status", [301, 400, 401, 403, 404, 422])
def test_a_refusal_is_an_api_error(status):
    chain, _ = _chain(_fails(status))
    with pytest.raises(HTTPProviderRefused) as info:
        chain.invoke("x")
    assert classify_failure(info.value) == "api_error"


def test_an_address_that_is_not_a_model_says_so():
    chain, _ = _chain(lambda body: httpx.Response(200, text="<html>Welcome</html>"))
    with pytest.raises(HTTPProviderRefused, match="did not answer like a model"):
        chain.invoke("x")


def test_a_timeout_is_transient_and_never_shows_the_key():
    def handler(body):
        raise httpx.ReadTimeout("slow")

    chain, _ = _chain(handler)
    with pytest.raises(HTTPProviderTransient) as info:
        chain.invoke("x")
    assert classify_failure(info.value) == "transient" and "test-key" not in str(info.value)


# ── the owner's retry rule ──────────────────────────────────────────────────
class _State:
    def __init__(self, attempt, exc):
        self.attempt_number = attempt
        self.outcome = type("O", (), {"exception": lambda self_: exc})()


@pytest.mark.parametrize(("attempt", "base"), [(1, 1.0), (2, 2.0), (3, 4.0), (4, 8.0)])
def test_jittered_wait_doubles_with_jitter(attempt, base):
    exc = HTTPProviderTransient("x")
    assert jittered_wait(_State(attempt, exc), rng=lambda: 0.0) == base
    assert jittered_wait(_State(attempt, exc), rng=lambda: 0.999) == pytest.approx(base * 1.999)
    waits = {jittered_wait(_State(attempt, exc), rng=random.Random(seed).random) for seed in range(20)}
    assert len(waits) > 1 and all(base <= w < 2 * base for w in waits)  # jitter spreads retries apart


def test_jittered_wait_honours_the_servers_delay():
    exc = HTTPProviderTransient("x", retry_after=30)
    assert jittered_wait(_State(1, exc), rng=lambda: 0.5) == 31.5
    assert jittered_wait(_State(1, HTTPProviderTransient("x", retry_after=500)), rng=lambda: 0.0) == 120.0


# ── the reading step: one model hands over to the next ──────────────────────
#: The owner's jobs were read under these stamps. A refactor that changes them would mark every job to be read again.
STAMPS = ["gemini-3.5-flash-lite:1fba2e86", "nvidia/nemotron-3.5-super-vl-120b-a12b:1fba2e86"]


class _Reads:
    def invoke(self, prompt):
        return extraction.ExtractionResult(**GOOD)


def _db(pg_url, n):
    conn = connect(pg_url)
    init_db(conn)
    for i in range(n):
        upsert_job(conn, {"job_id": f"greenhouse:j{i}", "url": f"u://{i}", "title": "Engineer", "company": "Acme",
                          "source": "greenhouse", "description": "We write Python services daily. " * 10})  # fmt: skip
        set_status(conn, f"greenhouse:j{i}", "filtered")
    return conn


def _chains(monkeypatch, **by_name):
    """``make_chain`` answers with these; a model not named here must not be used."""
    monkeypatch.setattr(extraction, "make_chain", lambda model, schema: by_name[model.name])
    monkeypatch.setattr(extraction._Pacer, "wait", lambda self: None)


def test_the_next_model_takes_over_when_a_day_is_used_up(monkeypatch, capsys, pg_url):
    conn = _db(pg_url, 3)
    load_models().get("gemini").meter(conn).record(449)  # one request left today
    _chains(monkeypatch, gemini=_Reads(), nvidia=_Reads())
    assert extraction.main(["--db", pg_url]) == 0
    out = capsys.readouterr().out
    assert "gemini STOPPED (daily_quota)" in out and "nvidia: seen=2 extracted=2" in out
    stamps = [get_job(conn, f"greenhouse:j{i}")["extraction_version"] for i in range(3)]
    assert stamps == [STAMPS[0], STAMPS[1], STAMPS[1]]
    assert extraction.current_stamps(extraction.load_extraction_config())[:2] == STAMPS
    conn.close()


def test_a_chosen_model_is_the_only_one_used_and_has_its_own_meter(monkeypatch, capsys, pg_url):
    conn = _db(pg_url, 2)
    _chains(monkeypatch, nvidia=_Reads())
    assert extraction.main(["--db", pg_url, "--model", "nvidia"]) == 0
    assert "nvidia: seen=2 extracted=2" in capsys.readouterr().out
    meters = conn.execute("SELECT provider, model, calls FROM api_usage").fetchall()
    assert meters == [("nvidia", "nemotron-3.5-super-vl-120b-a12b", 2)]
    assert extraction.main(["--db", pg_url, "--model", "nobody"]) == 1
    conn.close()


def test_a_refusal_does_not_hand_over(monkeypatch, capsys, pg_url):
    class Refused:
        def invoke(self, prompt):
            raise HTTPProviderRefused("key not valid")

    _db(pg_url, 2).close()
    _chains(monkeypatch, gemini=Refused())
    assert extraction.main(["--db", pg_url]) == 2
    out = capsys.readouterr().out
    assert "gemini STOPPED (api_error)" in out and "nvidia:" not in out


def test_a_model_without_its_key_is_left_out(monkeypatch, capsys, pg_url):
    real = models.make_chain
    _db(pg_url, 1).close()
    monkeypatch.setattr(extraction, "make_chain", lambda m, s: _Reads() if m.name == "nvidia" else real(m, s))
    assert extraction.main(["--db", pg_url]) == 0  # only the second model has a key
    out = capsys.readouterr().out
    assert "gemini NOT RUN: GEMINI_API_KEY is not set" in out and "nvidia: seen=1 extracted=1" in out
    monkeypatch.setattr(extraction, "make_chain", real)
    assert extraction.main(["--db", pg_url]) == 1  # no key at all: say so


def test_a_job_read_by_any_listed_model_is_current(pg_url):
    conn = _db(pg_url, 3)
    for i, stamp in enumerate([*STAMPS, "old:stamp"]):
        set_status(conn, f"greenhouse:j{i}", "extracted")
        conn.execute("UPDATE jobs SET extraction_version = %s WHERE job_key = %s", (stamp, f"greenhouse:j{i}"))
    assert list(extraction.stale_jobs(conn, extraction.load_extraction_config())) == ["old:stamp"]
    conn.close()
