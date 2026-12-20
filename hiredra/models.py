"""The AI models Hiredra calls, and the one way to call them (``config/models.yml``).

Every stage that needs a model asks ``make_chain(model, schema)`` for an object with one method: ``invoke(prompt)``
returns an instance of the caller's Pydantic schema, or ``None`` for an empty answer. Which service answers is a
setting:

* ``api: gemini``: Google's API through LangChain.
* ``api: openai``: any service with an OpenAI-style ``/chat/completions`` address, over plain HTTP. Services differ in
  what they accept, so the first call finds out and the rest reuse it: the answer is forced to the schema where that is
  supported, else to JSON, else only asked for in the prompt; an option a service refuses by name is renamed or left
  out; an answer cut off at the length limit gets more room. Whatever it supports, the answer is checked against the schema here.

Failures come back in the shared classes of ``hiredra.quota``: passing trouble (retried by the caller), a spent day or
empty account (the next model takes over), or a refusal (the run stops). A key is never logged or put in a message.

    python -m hiredra.models list
    python -m hiredra.models test NAME      # can this model do the work? (hiredra/modeltest.py)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

import httpx
import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, ValidationError

from hiredra.quota import DailyUsage, HTTPProviderRefused, HTTPProviderSpent, HTTPProviderTransient

_REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PATH = _REPO_ROOT / "config" / "models.yml"
APIS = ("gemini", "openai")

_THINK_RE = re.compile(r"<think>.*?</think>", re.S)
_OBJECT_RE = re.compile(r"\{.*\}", re.S)
#: A 429 that waiting a minute won't fix. A service that names a short wait means a short wait, whatever it says.
_SPENT_RE = re.compile(r"insufficient_quota|insufficient (credit|balance|fund)|billing|per[ _-]?day|daily", re.I)
_LONG_WAIT_S = 600.0


class ModelError(ValueError):
    """The settings can't be used; the message says what to change."""


@dataclass(frozen=True)
class Model:
    name: str  # the name in config/models.yml, and of its daily meter
    api: str
    model: str
    url: str = ""
    key: str | None = None
    requests_per_minute: int = 20
    requests_per_day: int = 10000
    count_errors: bool = False
    describe_per_day: int | None = None
    describe_reserve: int = 0
    timeout_seconds: float = 180.0
    max_tokens: int = 8192
    extra: dict = field(default_factory=dict)

    def secret(self) -> str | None:
        """The key from the environment or ``.env``; None for a model that needs none."""
        if self.key is None:
            return None
        load_dotenv(_REPO_ROOT / ".env")
        value = os.environ.get(self.key, "").strip()
        if not value:
            raise ModelError(f"{self.key} is not set: add the key for {self.name} to .env")
        return value

    def meter(self, conn) -> DailyUsage:
        """Today's request count for this model, shared by every stage that uses it."""
        return DailyUsage(
            self.requests_per_day, conn, self.name, self.model.split("/", 1)[-1], count_errors=self.count_errors
        )


@dataclass(frozen=True)
class Models:
    all: dict[str, Model]
    reading: tuple[Model, ...]
    writing: Model

    def get(self, name: str) -> Model:
        if name not in self.all:
            raise ModelError(f"no model named {name!r} in config/models.yml (it has: {', '.join(self.all)})")
        return self.all[name]


def _model(name: str, data: dict) -> Model:
    known = {f.name for f in fields(Model)} - {"name"}
    if unknown := set(data) - known:
        raise ModelError(f"{name}: unknown setting(s) {', '.join(sorted(unknown))}")
    if data.get("api") not in APIS:
        raise ModelError(f"{name}: api must be one of {', '.join(APIS)}")
    if not data.get("model"):
        raise ModelError(f"{name}: model is missing (the model's exact name at the service)")
    if data["api"] == "openai" and not str(data.get("url") or "").startswith(("https://", "http://")):
        raise ModelError(f"{name}: url is missing (the service's address, such as https://api.example.com/v1)")
    if data["api"] == "gemini" and not data.get("key"):
        raise ModelError(f"{name}: key is missing (the name of the variable in .env, such as GEMINI_API_KEY)")
    return Model(name=name, **data)


def load_models(path: Path | str = DEFAULT_PATH) -> Models:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    if unknown := set(data) - {"models", "reading", "writing"}:
        raise ModelError(f"config/models.yml: unknown setting(s) {', '.join(sorted(unknown))}")
    every = {str(k): _model(str(k), dict(v or {})) for k, v in (data.get("models") or {}).items()}
    found = Models(every, (), None)  # type: ignore[arg-type]
    reading = tuple(found.get(str(n)) for n in data.get("reading") or ())
    if not reading or not data.get("writing"):
        raise ModelError("config/models.yml: name at least one model under reading, and one under writing")
    return Models(every, reading, found.get(str(data["writing"])))


# ─────────────────────────────────────────────────────────────────────────────
# the calls
# ─────────────────────────────────────────────────────────────────────────────
class OpenAIChain:
    """``invoke(prompt) -> schema instance | None`` against one model with an OpenAI-style address."""

    FORMATS = ("json_schema", "json_object", "prompt")

    def __init__(self, model: Model, schema: type[BaseModel], *, client: httpx.Client | None = None):
        self.model, self.schema = model, schema
        self.url = model.url.rstrip("/") + "/chat/completions"
        self.format = self.FORMATS[0]
        self._options: dict = {"temperature": 0, "max_tokens": model.max_tokens, **model.extra}
        self._answered = False
        if client is None:
            secret = model.secret()
            auth = {"Authorization": f"Bearer {secret}"} if secret else {}
            client = httpx.Client(timeout=model.timeout_seconds, headers={"Accept": "application/json", **auth})
        self._client = client

    def body(self, prompt: str) -> dict:
        schema = self.schema.model_json_schema()
        body = {"model": self.model.model, **self._options}
        if self.format == "json_schema":
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": self.schema.__name__, "schema": schema},
            }
        else:
            prompt += (
                "\n\nAnswer with one JSON object and nothing else. It must follow this JSON schema:\n"
                + json.dumps(schema)
            )
            if self.format == "json_object":
                body["response_format"] = {"type": "json_object"}
        return body | {"messages": [{"role": "user", "content": prompt}]}

    def _easier_format(self) -> bool:
        i = self.FORMATS.index(self.format)
        if i + 1 == len(self.FORMATS):
            return False
        self.format = self.FORMATS[i + 1]
        return True

    def _adapt(self, why: str) -> bool:
        """The service refused the request itself: change what it names, else ask for the answer in an easier way."""
        if "max_tokens" in why and "max_tokens" in self._options:
            self._options["max_completion_tokens"] = self._options.pop("max_tokens")
            return True
        for name in ("temperature", *self.model.extra):
            if name in why and name in self._options:
                del self._options[name]
                return True
        return self._easier_format()

    def invoke(self, prompt: str) -> BaseModel | None:
        refusal: HTTPProviderRefused | None = None
        while True:
            response = self._post(prompt)
            code, who = response.status_code, f"{self.model.name} {self.model.model}"
            if code in (400, 422):
                refusal = refusal or HTTPProviderRefused(f"{who}: HTTP {code}: {response.text[:200]}", code)
                if not self._answered and self._adapt(response.text):
                    continue
                raise refusal
            if code == 402 or (code == 429 and _spent(response)):
                raise HTTPProviderSpent(f"{who}: HTTP {code}: {response.text[:200]}")
            if code in (408, 429) or code >= 500:
                raise HTTPProviderTransient(f"{who}: HTTP {code}", retry_after=_retry_after(response))
            if code >= 300:
                raise HTTPProviderRefused(f"{who}: HTTP {code}: {response.text[:200]}", code)
            try:
                answer = self._parse(response)
            except ValidationError:
                if self._cut_off(response):
                    continue
                # A service may take "follow this schema" and ignore it: until one answer was right, ask another way
                if not self._answered and self._easier_format():
                    continue
                raise
            if answer is None and self._cut_off(response):
                continue
            self._answered = self._answered or answer is not None
            return answer

    def _cut_off(self, response: httpx.Response) -> bool:
        """The answer ended at our length limit (a model that thinks first can use it all): allow more, twice at most."""
        if response.json()["choices"][0].get("finish_reason") != "length":
            return False
        name = "max_tokens" if "max_tokens" in self._options else "max_completion_tokens"
        if self._options[name] >= 4 * self.model.max_tokens:
            return False
        self._options[name] *= 2
        return True

    def _post(self, prompt: str) -> httpx.Response:
        try:
            return self._client.post(self.url, json=self.body(prompt))
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise HTTPProviderTransient(
                f"{self.model.name} {self.model.model}: {type(exc).__name__} (no response)"
            ) from exc

    def _parse(self, response: httpx.Response) -> BaseModel | None:
        try:
            choices = response.json().get("choices") or [{}]
        except (json.JSONDecodeError, AttributeError) as exc:
            raise HTTPProviderRefused(
                f"{self.model.name}: the address did not answer like a model: {self.url}"
            ) from exc
        content = _THINK_RE.sub("", (choices[0].get("message") or {}).get("content") or "").strip()
        if not content:
            return None
        match = _OBJECT_RE.search(content)
        return self.schema.model_validate_json(match.group(0) if match else content)


def _retry_after(response: httpx.Response) -> float | None:
    try:
        return float(response.headers.get("retry-after", ""))
    except ValueError:
        return None


def _spent(response: httpx.Response) -> bool:
    wait = _retry_after(response)
    return bool(_SPENT_RE.search(response.text)) and (wait is None or wait >= _LONG_WAIT_S)


def gemini_chain(model: Model, schema: type[BaseModel]) -> Any:
    from langchain_google_genai import ChatGoogleGenerativeAI

    llm = ChatGoogleGenerativeAI(model=model.model, google_api_key=model.secret(), reasoning_effort="minimal")
    return llm.with_structured_output(schema)


def make_chain(model: Model, schema: type[BaseModel]) -> Any:
    """The object that asks ``model`` for an answer in the shape of ``schema``. ModelError when its key is missing."""
    return gemini_chain(model, schema) if model.api == "gemini" else OpenAIChain(model, schema)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m hiredra.models", description="The AI models Hiredra calls.")
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="the models in config/models.yml and what each is used for")
    test = sub.add_parser("test", help="check a model: is the information enough, does it answer, is it good enough")
    test.add_argument("name")
    args = ap.parse_args(argv)
    try:
        models = load_models()
    except (ModelError, OSError, yaml.YAMLError) as err:
        print(f"config error: {err}", file=sys.stderr)
        return 1
    if args.command == "list":
        for m in models.all.values():
            uses = [f"reading {models.reading.index(m) + 1}"] if m in models.reading else []
            uses += ["writing"] if m == models.writing else []
            try:
                m.secret()
                key = "key set" if m.key else "no key needed"
            except ModelError:
                key = "key MISSING"
            print(f"{m.name}: {m.model} ({m.api}), {key}, used for: {', '.join(uses) or 'nothing'}")
        return 0
    from hiredra.modeltest import test_model

    try:
        return test_model(models.get(args.name))
    except ModelError as err:
        print(f"NOT ENOUGH INFORMATION: {err}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
