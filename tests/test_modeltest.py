"""Tests for hiredra.modeltest: the samples are sound, and the verdict follows what the model got right. No network."""

from __future__ import annotations

import pytest
import yaml

from hiredra import modeltest
from hiredra.extraction import ExtractionResult, load_extraction_config, preprocess
from hiredra.models import Model, ModelError
from hiredra.quota import HTTPProviderRefused, HTTPProviderSpent, HTTPProviderTransient

SAMPLES = yaml.safe_load(modeltest.SAMPLES.read_text(encoding="utf-8"))
MODEL = Model("mine", "openai", "maker/m", url="https://api.example.com/v1", key="MY_KEY", requests_per_minute=10**6)


def _answer(sample: dict, skills: list[tuple[str, str]] | None = None) -> ExtractionResult:
    """The sample's own right answer, in the model's answer format (``skills`` replaces its skills)."""
    if skills is None:
        skills = [(e.split("|")[0].strip(), k) for k in ("required", "good_to_have") for e in sample[k]]
    pick = lambda key, other: other if sample[key] == "any" else sample[key].split("|")[0].strip()  # noqa: E731
    return ExtractionResult(
        skills=[{"name": n, "requirement": k} for n, k in skills],
        domain_bucket=pick("domain", "other"),
        legitimacy=pick("legitimacy", "legitimate"),
        extraction_confidence=pick("confidence", "low"),
    )


class _Chain:
    def __init__(self, *answers):
        self.answers = list(answers)

    def invoke(self, prompt):
        item = self.answers.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _test(monkeypatch, *answers) -> tuple[int, str]:
    said: list[str] = []
    monkeypatch.setattr(modeltest, "make_chain", lambda model, schema: _Chain(*answers))
    monkeypatch.setattr(modeltest.time, "sleep", lambda s: None)
    return modeltest.test_model(MODEL, say=said.append), "\n".join(said)


def test_the_right_answers_pass_the_guards_and_give_full_marks(monkeypatch):
    """Every expected skill is really in its ad: a perfect model must be able to get all of them."""
    code, said = _test(monkeypatch, *(_answer(s) for s in SAMPLES))
    assert code == 0 and "RESULT: mine works" in said and "with limits" not in said and "LOW" not in said
    wanted = sum(len(s["required"]) + len(s["good_to_have"]) for s in SAMPLES)
    assert f"found {wanted} of {wanted} skills" in said and "0 of " in said


def test_the_samples_are_long_enough_to_be_read():
    config = load_extraction_config()
    for s in SAMPLES:
        assert len(preprocess(s["text"], s["company"], config)[0]) >= config.min_description_chars, s["title"]


def test_a_model_that_misses_and_invents_is_not_good_enough(monkeypatch):
    half = [_answer(s, [(e.split("|")[0].strip(), "required") for e in s["required"][::2]]) for s in SAMPLES]
    code, said = _test(monkeypatch, *half)
    assert code == 2 and "LOW: found" in said and "RESULT: mine not good enough" in said


def test_one_lost_answer_is_a_limit_not_a_failure(monkeypatch):
    code, said = _test(monkeypatch, *(_answer(s) for s in SAMPLES[:-1]), None)
    assert code == 0 and "empty answer" in said and "RESULT: mine works, with limits" in said


@pytest.mark.parametrize(
    ("error", "code", "why"),
    [
        (ModelError("MY_KEY is not set"), 1, "NOT ENOUGH INFORMATION: MY_KEY is not set"),
        (HTTPProviderRefused("x", 401), 2, "did not accept the key in MY_KEY"),
        (HTTPProviderRefused("x account abc", 404), 2, "does not know 'maker/m'"),
        (HTTPProviderSpent("x"), 2, "used up"),
        (HTTPProviderRefused("too long", 400), 2, "refused the request: too long"),
    ],
)
def test_a_model_that_cannot_be_used_says_what_to_check(monkeypatch, error, code, why):
    got, said = _test(monkeypatch, error)
    assert got == code and why in said and "account abc" not in said


def test_passing_trouble_is_tried_again_but_a_test_always_ends(monkeypatch):
    busy = HTTPProviderTransient("busy")
    code, _ = _test(monkeypatch, busy, busy, *(_answer(s) for s in SAMPLES))
    assert code == 0
    code, said = _test(monkeypatch, *[busy] * (modeltest.RETRIES + 1))
    assert code == 2 and "try again later" in said
