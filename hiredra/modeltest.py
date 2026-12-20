"""Can this model do the work? ``python -m hiredra.models test NAME``.

Three questions, in order, each answered in plain words:

1. Is the information enough? The settings are complete and the key is there.
2. Does it answer? One real request: a wrong key, name or address says so here.
3. Is it good enough? It reads the invented job ads in ``model_samples.yml`` through the real prompt, the real answer
   format and the real guards, and code compares each answer with the right one. No model judges another.

The verdict follows fixed limits (``LIMITS``), set from the two models the owner's scores were built on.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

import yaml
from pydantic import ValidationError

from hiredra.extraction import (
    ExtractionConfig,
    ExtractionResult,
    _build_prompt,
    _norm,
    apply_guards,
    load_extraction_config,
    preprocess,
)
from hiredra.models import Model, ModelError, make_chain
from hiredra.quota import classify_failure

SAMPLES = Path(__file__).with_name("model_samples.yml")
RETRIES = 2
MAX_WAIT_S = 90.0  # a model that needs longer for one ad would need hours for a search; a test must end
#: What each share must reach: to work, and to work with limits. Under the second, the scores would be wrong too often.
LIMITS = {
    "answered": (1.0, 0.85),
    "found": (0.90, 0.80),
    "right": (0.90, 0.80),
    "required": (0.90, 0.75),
    "labels": (0.90, 0.75),
}


@dataclass
class Tally:
    jobs: int = 0
    answered: int = 0
    wanted: int = 0  # skills the ads ask for
    found: int = 0  # of those, named by the model
    listed: int = 0  # skills kept after the guards
    wrong: list[str] = field(default_factory=list)  # kept, but not in the ad's right answer
    missed: list[str] = field(default_factory=list)
    labels: int = 0  # domain, legitimacy and confidence answers that can be right or wrong
    labels_right: int = 0
    must: int = 0  # found skills whose required / good to have is right
    seconds: list[float] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _names(entry: str) -> set[str]:
    return {_norm(x) for x in str(entry).split("|")}


def judge(sample: dict, result: ExtractionResult, config: ExtractionConfig, tally: Tally) -> None:
    """Compare one answer with the sample's right one, after the same guards a real job gets."""
    text, _ = preprocess(sample["text"], sample["company"], config)
    kept, _ = apply_guards(result.skills, text, config)
    named = {_norm(s.name): s.requirement for s in kept}
    right: set[str] = set().union(*(_names(x) for x in sample["fine"]))
    for kind in ("required", "good_to_have"):
        for entry in sample[kind]:
            names = _names(entry)
            right |= names
            tally.wanted += 1
            hit = names & set(named)
            if hit:
                tally.found += 1
                tally.must += any(named[n] == kind for n in hit)
            else:
                tally.missed.append(str(entry).split("|")[0].strip())
    tally.listed += len(named)
    tally.wrong += [n for n in named if n not in right]
    for key, given in (("domain", result.domain_bucket), ("legitimacy", result.legitimacy),
                       ("confidence", result.extraction_confidence)):  # fmt: skip
        if sample[key] != "any":
            tally.labels += 1
            tally.labels_right += given in {x.strip() for x in sample[key].split("|")}


def ask(chain, prompt: str, sleep: Callable[[float], None] = time.sleep) -> ExtractionResult | None:
    """One answer; passing trouble is tried again a few times only: a test must end."""
    for attempt in range(RETRIES + 1):
        try:
            return chain.invoke(prompt)
        except Exception as exc:
            if classify_failure(exc) != "transient" or attempt == RETRIES:
                raise
            sleep(2.0**attempt)
    return None


def run(model: Model, chain, samples: list[dict], config: ExtractionConfig, *,
        clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
        say: Callable[[str], None] = lambda _m: None) -> Tally:  # fmt: skip
    tally, gap = Tally(), 60.0 / model.requests_per_minute
    for sample in samples:
        tally.jobs += 1
        text, _ = preprocess(sample["text"], sample["company"], config)
        started = clock()
        try:
            result = ask(chain, _build_prompt(text), sleep)
        except ValidationError as exc:
            result = None
            tally.errors.append(f"{sample['title']}: not in the asked format ({exc.errors()[0]['msg'][:80]})")
        else:
            if result is None:
                tally.errors.append(f"{sample['title']}: empty answer")
        took = clock() - started
        tally.seconds.append(took)
        if result is not None:
            tally.answered += 1
            judge(sample, result, config, tally)
        say(f"  {sample['title']}: {'answered' if result else 'no usable answer'} in {took:.1f} s")
        if took < gap:
            sleep(gap - took)
    return tally


def _why(exc: Exception, model: Model) -> str:
    """A failure in the user's words: what to check, never the service's raw text alone."""
    kind, status = classify_failure(exc), getattr(exc, "status", None) or getattr(exc.__cause__, "code", None)
    if status in (401, 403):
        return f"the service did not accept the key in {model.key or 'no key was given'}"
    if status == 404:
        return (
            f"the service does not know {model.model!r}, or your account may not use it: check the name and the address"
        )
    if kind == "daily_quota":
        return "today's free requests or the account's credit are used up"
    if kind == "transient":
        return "the service is too busy or did not answer in time: try again later"
    return f"the service refused the request: {str(exc).splitlines()[0][:200]}"


def verdict(t: Tally) -> tuple[str, list[str]]:
    """``works``, ``works, with limits`` or ``not good enough``, and every reason."""
    shares = {
        "answered": t.answered / t.jobs,
        "found": t.found / t.wanted,
        "right": 1 - len(t.wrong) / max(1, t.listed),
        "required": t.must / max(1, t.found),
        "labels": t.labels_right / max(1, t.labels),
    }
    said = {
        "answered": f"usable answers for {t.answered} of {t.jobs} job ads",
        "found": f"found {t.found} of {t.wanted} skills" + (f" (missed {', '.join(t.missed[:6])})" if t.missed else ""),
        "right": f"{len(t.wrong)} of {t.listed} listed skills were wrong" + (f" ({', '.join(t.wrong[:6])})" if t.wrong else ""),
        "required": f"told required from nice to have for {t.must} of {t.found}",
        "labels": f"{t.labels_right} of {t.labels} labels right (kind of job, real or not, clear or not)",
    }  # fmt: skip
    worst = "works"
    for name, share in shares.items():
        good, enough = LIMITS[name]
        if share < enough:
            worst = "not good enough"
        elif share < good and worst == "works":
            worst = "works, with limits"
    return worst, [("" if shares[n] >= LIMITS[n][0] else "LOW: ") + said[n] for n in shares]


def test_model(model: Model, say: Callable[[str], None] = print) -> int:
    """Says what was found; 0 when the model can be used, 1 when information is missing, 2 when it can't be used."""
    samples = yaml.safe_load(SAMPLES.read_text(encoding="utf-8"))
    say(f"testing {model.name} ({model.model}) on {len(samples)} invented job ads")
    try:
        chain = make_chain(replace(model, timeout_seconds=min(model.timeout_seconds, MAX_WAIT_S)), ExtractionResult)
        tally = run(model, chain, samples, load_extraction_config(), say=say)
    except ModelError as exc:
        say(f"NOT ENOUGH INFORMATION: {exc}")
        return 1
    except Exception as exc:
        if classify_failure(exc) is None:
            raise
        say(f"DOES NOT WORK: {_why(exc, model)}")
        return 2
    result, reasons = verdict(tally)
    for line in (*tally.errors, *reasons):
        say(f"  {line}")
    each = max(sum(tally.seconds) / len(tally.seconds), 60.0 / model.requests_per_minute)
    say(f"  about {each:.0f} seconds a job: 100 jobs in about {max(1, round(each * 100 / 60))} minutes")
    say(f"RESULT: {model.name} {result}")
    return 2 if result == "not good enough" else 0
