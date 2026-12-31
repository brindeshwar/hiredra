"""Tests for piece 2: the skills section, the claim gate, tailoring with its repair path, the cover letter and the
packet. A fake caller stands in for the model: no network."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from pydantic import ValidationError

from hiredra.models import Model
from hiredra.quota import DailyQuotaExceeded, HTTPProviderSpent
from hiredra.resume import build as build_mod
from hiredra.resume import cover, packet, tailor
from hiredra.resume import page as page_mod
from hiredra.resume.__main__ import main as resume_main
from hiredra.resume.claims import Gate, numbers, singular
from hiredra.resume.library import read_library
from hiredra.resume.llm import Caller
from hiredra.resume.settings import ResumeConfig, SkillDisplay, load_resume_config, load_skill_display
from hiredra.resume.skills import build_skills
from hiredra.resume.source import read_profile
from hiredra.storage import add_alias, artifacts_for, connect, get_job, init_db, touch_skill_vocab

PROFILE = Path(__file__).parent / "fixtures" / "profile_resume.md"
MODEL = Model("test", "openai", "some/model", url="https://api.example.com/v1")
CFG = ResumeConfig(max_projects=2)
DISPLAY = SkillDisplay(
    categories=("Languages", "Backend", "Infra & Tools"),
    category={"python": "Languages", "fastapi": "Backend", "sql": "Languages"},
    name={"python": "Python", "fastapi": "FastAPI", "sql": "SQL", "llm-integration": "LLM integration"},
    fallback=(("Infra & Tools", ()),),
    hide=frozenset({"docker"}),
)
ACME = "Acme Labs (Acme Pvt Ltd) — Backend Intern, May 2025 - Aug 2025"
PIPELINE = "Pipeline — job matching system"


def _profile():
    return read_profile(PROFILE)


def _gate(profile, extra=()):
    vocab = {"python", "fastapi", "docker", "sql", "rust", "kubernetes", "mcp", "mcp server", "llm integration", *extra}
    return Gate(profile, vocab, aliases={"mcp server": "mcp"}, banned=("full-stack",))


class FakeCaller:
    """Answers from a script: a list of answers per stage, used in order; records every call."""

    def __init__(self, **answers):
        self.answers = {k: list(v) for k, v in answers.items()}
        self.model = MODEL
        self.calls = 0
        self.prompts = []

    def call(self, prompt, schema, *, stage, job_id=None):
        self.calls += 1
        self.prompts.append((stage, prompt))
        queue = self.answers.get(stage) or [None]
        return queue.pop(0) if len(queue) > 1 else queue[0]


def _cv(summary="Backend intern who built **FastAPI** search services.", acme=None, pipeline=None):
    return tailor.TailoredCv.model_construct(
        summary=summary,
        experience=[tailor.ExperienceOut.model_construct(ref=ACME, bullets=acme or ["Built a **FastAPI** search service"])],
        projects=[tailor.ProjectOut.model_construct(ref="Pipeline", tagline="Job matcher", tech="Python",
                                                    bullets=pipeline or ["Sources jobs and scores them"])],
    )  # fmt: skip


JOB = {"job_id": "greenhouse:1", "title": "Backend Engineer", "company": "Initech.com", "description": "We use Python.",
       "skills": [{"name": "sql"}, {"name": "python"}]}  # fmt: skip


# ── the skills section ────────────────────────────────────────────────────────
def test_skills_are_claimable_only_grouped_job_first_and_hidden_ones_left_out():
    groups = build_skills(_profile().skills, ["sql", "python"], DISPLAY)
    got = {g.category: g.items for g in groups}
    assert got["Languages"] == ["Python", "SQL"]  # the job's skills first, both Strong/Working
    assert got["Backend"] == ["FastAPI"]
    assert "rust" not in str(got) and "docker" not in str(got)  # Familiar never; hidden never
    assert [g.category for g in groups] == ["Languages", "Backend", "Infra & Tools"]


def test_the_shipped_display_config_loads():
    display, cfg = load_skill_display(private=None), load_resume_config()  # the public table alone, as in CI
    assert display.categories[0] == "Languages" and display.category_of("langchain") == "AI / LLM"
    assert display.category_of("some-new-agent-tool") == "AI / LLM" and "full-stack" in cfg.banned_phrases


def test_the_private_display_file_adds_to_and_overrides_the_public_one(tmp_path):
    public = tmp_path / "public.yml"
    public.write_text(
        "categories: [Languages, Backend]\n"
        "category: {python: Languages, x: Languages}\n"
        "name: {python: Python}\n"
        "hide: [a]\n"
        "fallback: []\n",
        encoding="utf-8",
    )
    private = tmp_path / "private.yml"
    private.write_text(
        "category: {x: Backend, rare-skill: Backend}\nname: {rare-skill: Rare Skill}\nhide: [b]\n", encoding="utf-8"
    )
    d = load_skill_display(public, private)
    assert d.category == {"python": "Languages", "x": "Backend", "rare-skill": "Backend"}  # private wins on x
    assert d.display("rare-skill") == "Rare Skill" and d.hide == {"a", "b"}
    assert load_skill_display(public, tmp_path / "missing.yml").category == {"python": "Languages", "x": "Languages"}
    private.write_text("categories: [Other]\n", encoding="utf-8")
    with pytest.raises(ValueError, match="only"):
        load_skill_display(public, private)  # the private file can't redefine the categories
    private.write_text("category: {y: Nowhere}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="unknown"):
        load_skill_display(public, private)  # nor point at a category the public table doesn't have


# ── the claim gate ────────────────────────────────────────────────────────────
def test_numbers_and_plurals():
    assert numbers("cut cost by ~20% over 116,712 jobs, 50x faster, F1 0.795") == {
        "20%",
        "116712",
        "50x",
        "0.795",
    }  # "F1" is a name
    assert singular("mcp servers") == "mcp server" and singular("class") == "class"


def test_the_gate_passes_the_profiles_own_facts_and_broad_phrases():
    p = _profile()
    g = _gate(p, extra={"search service", "search"})
    assert g.check("b", "Built a **FastAPI** search service and cut cost by 20%", ACME) == []
    assert g.check("s", "Engineer who built search services in Python.") == []
    assert g.check("s", "Shipped MCP servers.", context="") == [
        {"rule": "unsupported_skill", "where": "s", "detail": "mcp"}
    ]  # MCP is not one of this profile's skills


def test_the_gate_fails_new_numbers_unsupported_familiar_banned_and_bad_refs():
    p = _profile()
    g = _gate(p)
    rules = lambda hits: [(h["rule"], h["detail"]) for h in hits]  # noqa: E731
    assert rules(g.check("b", "Cut cost by 35%", ACME)) == [("new_number", "35%")]
    assert rules(g.check("b", "Deployed with Kubernetes", ACME)) == [("unsupported_skill", "kubernetes")]
    assert rules(g.check("s", "Strong in Rust.")) == [("unsupported_skill", "rust")]  # Familiar: never in a summary
    assert rules(g.check("s", "A full-stack engineer.")) == [("banned_phrase", "full-stack")]
    assert rules(g.check("b", "x", "No such heading")) == [("bad_ref", "No such heading")]


def test_the_gate_lets_a_letter_name_the_job_and_company():
    g = _gate(_profile(), extra={"initech"})
    assert g.check("p", "I am applying to Initech.", context="Backend Engineer Initech.com") == []
    assert g.check("p", "I am applying to Initech.") != []


# ── tailoring ─────────────────────────────────────────────────────────────────
def test_tailoring_places_model_text_on_profile_facts():
    p = _profile()
    caller = FakeCaller(tailor=[_cv()])
    t = tailor.tailor(JOB, p, p.candidate, _gate(p), caller, DISPLAY, CFG)
    assert t.claims["pass"] and t.flags == [] and caller.calls == 1
    acme = next(e for e in t.payload.experience if e.company.startswith("Acme"))
    assert (acme.role, acme.dates, acme.about) == (
        "Backend Intern",
        "May 2025 - Aug 2025",
        "Acme builds meeting tools.",
    )
    assert acme.bullets == ["Built a **FastAPI** search service"]
    beta = next(e for e in t.payload.experience if e.company == "Beta Corp")
    assert beta.bullets == ["Built the SDK core"]  # the model skipped it: the profile's own words
    assert [pr.name for pr in t.payload.projects] == ["Pipeline"] and t.payload.projects[0].url.endswith("pipeline")


def test_a_failing_answer_is_retried_once_then_repaired_from_the_profile():
    p = _profile()
    bad = _cv(summary="A full-stack Kubernetes expert with 99 years.", acme=["Ran Kubernetes for 35% savings"])
    caller = FakeCaller(tailor=[bad, bad])
    t = tailor.tailor(JOB, p, p.candidate, _gate(p), caller, DISPLAY, CFG)
    assert caller.calls == 2 and "YOUR LAST ANSWER BROKE THESE RULES" in caller.prompts[1][1]
    assert t.flags == ["critic_unresolved"] and t.claims["pass"] and t.claims["fixed"]
    assert t.payload.summary == ""  # a failing summary is dropped, never printed
    acme = next(e for e in t.payload.experience if e.company.startswith("Acme"))
    assert acme.bullets[0] == "Built a FastAPI service for search"  # the profile's own bullet


def test_no_answer_twice_falls_back_to_the_profile():
    p = _profile()
    caller = FakeCaller(tailor=[None])
    t = tailor.tailor(JOB, p, p.candidate, _gate(p), caller, DISPLAY, CFG)
    assert caller.calls == 2 and "model_gave_nothing" in t.flags
    assert t.payload.projects and t.payload.experience[0].bullets


def test_refs_are_matched_by_entry_name_and_the_schema_refuses_empty_answers():
    p = _profile()
    assert tailor.resolve_ref("Pipeline", p) == PIPELINE
    assert tailor.resolve_ref("acme labs (acme pvt ltd) - backend intern", p) == ACME
    assert tailor.resolve_ref("Nowhere Inc", p) is None
    try:
        tailor.TailoredCv.model_validate({"summary": "x" * 50, "experience": [], "projects": []})
        raise AssertionError("empty lists must be refused")
    except ValidationError:
        pass


# ── the cover letter ──────────────────────────────────────────────────────────
def test_the_cover_letter_is_checked_and_falls_back_to_plain_words():
    p = _profile()
    cv = tailor.tailor(JOB, p, p.candidate, _gate(p), FakeCaller(tailor=[_cv()]), DISPLAY, CFG)
    good = cover.CoverOut.model_construct(paragraphs=["I am applying for the Backend Engineer role at Initech." * 2,
                                                      "At Acme I built a FastAPI service for search." * 2,
                                                      "Thank you for your time and consideration." * 2])  # fmt: skip
    letter, claims, flags = cover.write_letter(JOB, p, cv.payload, _gate(p), FakeCaller(cover=[good]), CFG)
    assert claims["pass"] and flags == [] and len(letter.paragraphs) == 3 and letter.company == "Initech.com"
    bad = cover.CoverOut.model_construct(paragraphs=["I led Kubernetes migrations at Initech." * 3] * 3)
    letter, claims, flags = cover.write_letter(JOB, p, cv.payload, _gate(p), FakeCaller(cover=[bad, bad]), CFG)
    assert flags == ["critic_unresolved"] and claims["pass"] and "Kubernetes" not in " ".join(letter.paragraphs)
    try:
        cover.CoverOut.model_validate({"paragraphs": [".", ".", "."]})
        raise AssertionError("one-character paragraphs must be refused")
    except ValidationError:
        pass


def test_the_letter_avoids_the_resume_pages_words():
    """#93: a warned word sends the letter back once; a refused one is a claim problem; "full stack" is allowed for a
    full-stack job that is mostly backend."""
    from hiredra.resume.words import Avoid

    p = _profile()
    cv = tailor.tailor(JOB, p, p.candidate, _gate(p), FakeCaller(tailor=[_cv()]), DISPLAY, CFG)
    avoid = Avoid(refuse=(("full stack", "fields"), ("led a team", "seniority")), warn=(("leveraged", "buzzword"),),
                  by_job=True, frontend=frozenset({"react", "css"}))  # fmt: skip
    gate = replace(_gate(p), avoid=avoid)

    def letter(first):
        return cover.CoverOut.model_construct(paragraphs=[first, "At Acme I built a FastAPI service for search." * 2,
                                                          "Thank you for your time and consideration." * 2])  # fmt: skip

    plain = letter("I am applying for the Backend Engineer role at Initech." * 2)
    buzz = letter("I leveraged Python for the Backend Engineer role at Initech." * 2)
    out, claims, flags = cover.write_letter(JOB, p, cv.payload, gate, FakeCaller(cover=[buzz, plain]), CFG)
    assert flags == [] and claims["warnings"] == [] and "leveraged" not in " ".join(out.paragraphs)
    out, claims, flags = cover.write_letter(JOB, p, cv.payload, gate, FakeCaller(cover=[buzz, buzz]), CFG)
    assert flags == ["avoid_words"] and claims["pass"] and claims["warnings"][0]["detail"] == "leveraged"
    assert "leveraged" in out.paragraphs[0]  # flagged, not replaced: a style word is the owner's call
    full = letter("I would bring full stack work to the Backend Engineer role at Initech." * 2)
    _, claims, flags = cover.write_letter(JOB, p, cv.payload, gate, FakeCaller(cover=[full, full]), CFG)
    assert flags == ["critic_unresolved"] and claims["fixed"][0]["rule"] == "refused_word"
    _, claims, flags = cover.write_letter(JOB, p, cv.payload, gate, FakeCaller(cover=[full]), CFG, ("full stack",))
    assert flags == [] and claims["pass"]
    assert avoid.full_stack_ok("Full-Stack Engineer", ["python", "postgresql", "react", "kafka"])  # 25% front end
    assert not avoid.full_stack_ok("Full Stack Engineer", ["python", "react", "css"])  # 67%
    assert not avoid.full_stack_ok("Backend Engineer", ["python"])  # not a full-stack job
    assert not Avoid.today(["full stack"]).full_stack_ok("Full Stack Engineer", ["python"])  # today: never


# ── the caller ────────────────────────────────────────────────────────────────
def test_the_caller_paces_retries_passing_failures_and_logs_every_call(pg_url):
    import httpx

    conn = connect(pg_url)
    init_db(conn)
    state = {"n": 0}

    class Chain:
        def invoke(self, prompt):
            state["n"] += 1
            if state["n"] == 1:
                raise httpx.ConnectError("reset")
            return cover.CoverOut.model_construct(paragraphs=["x"])

    waits = []
    c = Caller(conn, MODEL, chain_factory=lambda schema: Chain(), sleep=waits.append, clock=lambda: 0.0)
    assert c.call("hi", cover.CoverOut, stage="cover").paragraphs == ["x"]
    rows = conn.execute("SELECT ok, error_class FROM llm_calls ORDER BY id").fetchall()
    assert [(r["ok"], r["error_class"]) for r in rows] == [(False, "transient"), (True, None)] and waits

    class Spent:
        def invoke(self, prompt):
            raise HTTPProviderSpent("no credit left")

    meter = MODEL.meter(conn)
    with pytest.raises(DailyQuotaExceeded):  # what every caller stops on, whichever service said it
        Caller(conn, MODEL, chain_factory=lambda schema: Spent(), usage=meter).call("hi", cover.CoverOut, stage="cover")
    assert meter.exhausted()
    conn.close()


# ── the packet ────────────────────────────────────────────────────────────────
LIBRARY = Path(__file__).parent / "fixtures" / "profile_v2.md"
FEATURES = {"domain_bucket": "backend", "skills": [
    {"skill": "fastapi", "nearest": "fastapi", "fit": 1.0, "w": 1.0, "req": "required", "band": "have"},
    {"skill": "python", "nearest": "python", "fit": 1.0, "w": 0.4, "req": "good_to_have", "band": "have"},
]}  # fmt: skip


def _scored_job(conn, key="greenhouse:1"):
    import json

    from tests.test_graph_clean import _job

    job_id = _job(conn, int(key.split(":")[1]), [("python", "required"), ("sql", "good_to_have")])
    conn.execute("UPDATE jobs SET status = 'scored', score = 1.5, score_features = %s::jsonb WHERE job_key = %s",
                 (json.dumps(FEATURES), job_id))  # fmt: skip
    return job_id


def test_a_packet_writes_its_files_records_artifacts_and_tailors_the_job(pg_url, tmp_path, monkeypatch):
    conn = connect(pg_url)
    init_db(conn)
    job_id = _scored_job(conn)
    for n in ("python", "fastapi"):
        touch_skill_vocab(conn, n)
    add_alias(conn, "py", "python")

    def no_converter(docx):
        raise build_mod.PdfUnavailable("no converter")

    monkeypatch.setattr(build_mod, "to_pdf", no_converter)
    monkeypatch.setattr(page_mod, "to_pdf", no_converter)
    monkeypatch.setattr(packet, "_REPO_ROOT", tmp_path)
    p = _profile()
    gate = packet.build_gate(conn, p)
    letter = cover.CoverOut.model_construct(paragraphs=["I am applying for this role and would like to talk." * 2] * 3)
    caller = FakeCaller(cover=[letter])
    assert packet.candidates(conn, 1.0, 14) == [job_id]
    r = packet.build_packet(conn, job_id, profile=p, library=read_library(LIBRARY),
                            gate=gate, caller=caller, display=DISPLAY, cfg=CFG, out_root=tmp_path / "packets")  # fmt: skip
    files = sorted(x.name for x in r.folder.iterdir())
    assert (
        files == ["choice.json", "claims.json", "cover.docx", "cv.docx", "letter.json", "payload.json"]
        and "no_pdf" in r.flags
    )
    assert r.calls == 1 and [stage for stage, _ in caller.prompts] == ["cover"]  # the résumé needs no model call
    assert "**FastAPI**" in (r.folder / "payload.json").read_text(encoding="utf-8")  # the approved line, bolded
    assert get_job(conn, job_id)["status"] == "tailored"
    kinds = {a["kind"] for a in artifacts_for(conn, job_id)}
    assert kinds == {"cv_docx", "cover_docx", "choice", "payload", "claims"}
    assert packet.candidates(conn, 1.0, 14) == []  # a job with a packet is not picked again
    conn.close()


def test_cli_packets_dry_run_makes_no_model_call(pg_url, capsys):
    conn = connect(pg_url)
    init_db(conn)
    job_id = _scored_job(conn)
    conn.close()
    assert resume_main(["packets", "--top", "3", "--dry-run", "--db", pg_url, "--profile", str(PROFILE)]) == 0
    assert f"would look up, then build: {job_id}" in capsys.readouterr().out


class FakeBoards:
    """What each job's board says, by job; ``asked`` records who was looked up."""

    def __init__(self, **states):
        self.states, self.asked = {f"greenhouse:{k[1:]}": v for k, v in states.items()}, []

    def state(self, job):
        self.asked.append(job["job_id"])
        return self.states.get(job["job_id"], "open")

    def close(self):
        pass


def _jobs(conn, n):
    """``n`` scored jobs on a board, the best first."""
    keys = [_scored_job(conn, f"greenhouse:{i}") for i in range(1, n + 1)]
    for i, key in enumerate(keys):
        conn.execute("UPDATE jobs SET score = %s WHERE job_key = %s", (2 - i / 10, key))
    return keys


def test_candidates_are_open_promoted_jobs_best_first(pg_url):
    conn = connect(pg_url)
    init_db(conn)
    best, closed, below, released, review, stale, stale_released = keys = _jobs(conn, 7)
    board = conn.execute("INSERT INTO boards (company_id, provider, board, provenance) SELECT company_id, 'greenhouse', 'x', 'curated' "
                         "FROM jobs LIMIT 1 RETURNING id").fetchone()[0]  # fmt: skip
    conn.execute("UPDATE jobs SET board_id = %s WHERE job_key = ANY(%s)", (board, keys[:5]))
    conn.execute("UPDATE jobs SET closed_at = now() WHERE job_key = %s", (closed,))
    conn.execute("UPDATE jobs SET score = 0.5 WHERE job_key = ANY(%s)", ([below, released],))
    conn.execute("UPDATE jobs SET released_at = now() WHERE job_key = ANY(%s)", ([released, stale_released],))
    conn.execute("UPDATE jobs SET review_reason = ARRAY['suspect'] WHERE job_key = %s", (review,))
    conn.execute("UPDATE jobs SET last_seen_at = now() - interval '15 days'")  # only the last two have no board
    assert packet.candidates(conn, 1.0, 14) == [best, stale_released, released]
    assert packet.candidates(conn, 1.0, 16) == [best, stale, stale_released, released]
    assert packet.candidates(conn, None, 16) == [stale_released, released]  # no apply line yet: only released ones
    conn.close()


def test_each_job_is_looked_up_just_before_its_packet(pg_url):
    conn = connect(pg_url)
    init_db(conn)
    gone, unclear, old, closed, fine, never_asked = keys = _jobs(conn, 6)
    conn.execute("UPDATE jobs SET last_seen_at = '2026-01-05' WHERE job_key = %s", (old,))
    conn.execute("UPDATE jobs SET closed_at = now() WHERE job_key = %s", (closed,))
    boards, said = FakeBoards(_1="gone", _2="unclear", _3="unclear", _4="unclear"), []
    todo = packet.open_jobs(conn, keys, boards, 14, say=said.append)
    first, second = next(todo), next(todo)
    assert first[0] == unclear and first[1].startswith("not checked (last seen ") and second == (fine, None)
    assert boards.asked == [gone, unclear, old, closed, fine]  # nothing is looked up ahead of its turn
    job = get_job(conn, gone)
    assert (job["status"], job["status_detail"]) == ("dropped", "liveness: gone")
    assert [get_job(conn, k)["status"] for k in (old, closed, never_asked)] == ["scored"] * 3
    assert len(said) == 3 and "05 Jan 2026" in said[1]

    def labels(**kw):
        return list(packet.open_jobs(conn, [old], boards, 14, say=said.append, **kw))

    assert labels() == [] and labels(asked=True) == [(old, "not checked (last seen 05 Jan 2026)")]
    conn.execute("UPDATE jobs SET released_at = now() WHERE job_key = %s", (old,))
    assert len(labels()) == 1  # releasing a job asks for its packet
    conn.close()


def _fake_build(monkeypatch, tmp_path, built, broken=()):
    def build(conn, job_id, *, label, **_):
        if job_id in broken:
            raise ValueError("no good")
        built.append((job_id, label))
        conn.execute("UPDATE jobs SET status = 'tailored' WHERE job_key = %s", (job_id,))
        return packet.PacketResult(job_id, tmp_path, 1, [label] if label else [])

    monkeypatch.setattr(packet, "build_packet", build)


def test_packets_carry_the_label_and_one_that_fails_does_not_stop_the_rest(pg_url, tmp_path, monkeypatch, capsys):
    from hiredra import liveness

    conn = connect(pg_url)
    init_db(conn)
    keys = _jobs(conn, 4)
    monkeypatch.setattr(liveness, "BoardCheck", lambda **kw: FakeBoards(_2="unclear"))
    built = []
    _fake_build(monkeypatch, tmp_path, built, broken=keys[:1])
    assert resume_main(["packets", "--top", "3", "--db", pg_url, "--profile", str(LIBRARY)]) == 1
    assert [k for k, _ in built] == [keys[1], keys[2]] and built[0][1].startswith("not checked")
    assert f"{keys[0]}: NOT MADE: ValueError: no good" in capsys.readouterr().out
    conn.close()


def test_a_run_makes_packets_for_the_best_new_jobs_only(pg_url, tmp_path, monkeypatch, capsys):
    from hiredra import liveness
    from hiredra.resume import settings
    from hiredra.storage import set_status

    conn = connect(pg_url)
    init_db(conn)
    old, done, gone, third, fourth, fifth, below = keys = _jobs(conn, 7)
    args = ["packets", "--new", "--db", pg_url, "--profile", str(LIBRARY)]
    assert resume_main(args) == 0 and "no run from the app yet" in capsys.readouterr().out
    conn.execute("INSERT INTO runs (run_id, kind, started_at) VALUES ('W1', 'whole', now() - interval '1 hour')")
    for key in keys[1:]:  # scored for the first time since that run began
        conn.execute("UPDATE jobs SET status = 'extracted' WHERE job_key = %s", (key,))
        set_status(conn, key, "scored")
    conn.execute("UPDATE jobs SET status = 'tailored' WHERE job_key = %s", (done,))
    conn.execute("UPDATE jobs SET score = 0.2 WHERE job_key = %s", (below,))
    since = packet.new_since(conn)
    assert since is not None
    assert packet.new_jobs(conn, 1.0, since) == [
        (done, True),
        (gone, False),
        (third, False),
        (fourth, False),
        (fifth, False),
    ]
    monkeypatch.setattr(settings, "load_resume_config", lambda: replace(CFG, first_page=3))
    monkeypatch.setattr(liveness, "BoardCheck", lambda **kw: FakeBoards(_3="gone"))
    built = []
    _fake_build(monkeypatch, tmp_path, built)
    assert resume_main(args) == 0  # a page of 3: one has its packet, the closed one's place goes to the next best
    assert [k for k, _ in built] == [third, fourth] and get_job(conn, old)["status"] == "scored"
    assert resume_main(args) == 0 and len(built) == 2  # the page is full
    conn.close()
