"""Tests for the résumé core: the payload contract, the profile reader, the Word renderer and the page fit."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from docx import Document
from pydantic import ValidationError

from hiredra.resume import build, pdf
from hiredra.resume.__main__ import main as resume_main
from hiredra.resume.claims import Gate
from hiredra.resume.payload import Candidate, CoverLetter, CvPayload, Experience, Project
from hiredra.resume.source import baseline_payload, format_dates, read_profile
from hiredra.resume.word import Layout, clean, render_cover, render_cv

PROFILE = Path(__file__).parent / "fixtures" / "profile_resume.md"


def _payload() -> CvPayload:
    return baseline_payload(read_profile(PROFILE))


def _bullets(payload: CvPayload) -> int:
    return sum(len(e.bullets) for e in [*payload.experience, *payload.projects])


def test_the_payload_refuses_unknown_keys():
    with pytest.raises(ValidationError):
        CvPayload.model_validate({"candidate": {"name": "A"}, "hobbies": ["x"]})
    with pytest.raises(ValidationError):
        Experience.model_validate({"company": "A", "role": "B", "salary": "1"})
    assert Project(name="x").bullets == []


def test_the_profile_text_is_the_strict_profile_with_approved_lines_only():
    p = read_profile(PROFILE)
    c = p.candidate
    assert (c.name, c.email, c.location) == ("Ada Example", "ada@example.com", "Example City")
    assert (c.github, c.linkedin) == ("github.com/ada-example", "linkedin.com/in/ada-example")
    beta, acme = p.section("experience")  # the profile's order: newest first
    assert acme.heading == "Acme Labs (Acme Pvt Ltd) — Backend Intern, May 2025 - Aug 2025"
    assert acme.bullets == ["Built a FastAPI service for search", "Cut cost by 20%", "Deployed with Docker"]
    assert acme.stack == "Python, FastAPI, Docker" and acme.intro.startswith("Acme builds meeting tools.")
    assert beta.role == "AI Engineer / Software Engineer" and format_dates(beta.dates) == "Aug 2026 - Present"
    assert beta.bullets == ["Built the SDK core"]  # the line marked "print: no" is not there
    assert [(e.name, e.url) for e in p.section("projects")] == [  # by order; one without an approved line is left out
        ("Pipeline", "github.com/ada-example/pipeline"), ("Overlay", "github.com/ada-example/overlay"),
    ]  # fmt: skip
    assert p.guidance == ["level: fresher"]
    assert p.rules == ["Never claim: Production users", "Framing: Backend engineering"]
    assert p.education[0].model_dump() == {
        "title": "B.Tech Computer Science", "org": "Example University", "location": "", "year": "2026",
        "description": "CGPA 8.0.",
    }  # fmt: skip


def test_unprinted_facts_never_count_as_a_source_for_a_claim():
    gate = Gate(read_profile(PROFILE), {"python"})
    assert gate.check("a", "Built the SDK core, CGPA 8.0") == []
    for hidden in ("Served 999 users", "Handled 777 things"):
        assert [h["rule"] for h in gate.check("a", hidden)] == ["new_number"]


def test_the_baseline_uses_only_the_owners_words_and_claimable_skills():
    payload = _payload()
    assert [e.company for e in payload.experience] == ["Beta Corp", "Acme Labs (Acme Pvt Ltd)"]  # newest first
    assert payload.experience[0].role == "AI Engineer"
    assert payload.projects[0].name == "Pipeline"  # the flagship leads
    listed = {i for g in payload.skills for i in g.items}
    assert listed == {"python", "fastapi", "llm integration", "docker", "sql"}  # Familiar ("rust") is never listed


def test_the_word_file_is_single_column_with_bold_terms_and_no_dashes(tmp_path):
    payload = _payload()
    payload.summary = "Backend engineer — built **FastAPI** services."
    doc = Document(str(render_cv(payload, tmp_path / "cv.docx")))
    text = "\n".join(p.text for p in doc.paragraphs)
    assert doc.tables == [] and "—" not in text and "**" not in text
    assert "EXPERIENCE" in text and "Ada Example" in text and "Aug 2026 - Present" in text
    headings = [p.text for p in doc.paragraphs if p._p.xpath("./w:pPr/w:pBdr")]  # the ruled lines
    assert headings == ["SUMMARY", "TECHNICAL SKILLS", "EXPERIENCE", "PROJECTS", "EDUCATION"]  # the example's order
    assert "Beta Corp | AI Engineer" in text and "Pipeline: Job matching system" in text
    links = [r.target_ref for r in doc.part.rels.values() if "hyperlink" in r.reltype]
    assert "https://github.com/ada-example/pipeline" in links and "https://linkedin.com/in/ada-example" in links
    summary = next(p for p in doc.paragraphs if p.text.startswith("Backend engineer"))
    assert [r.text for r in summary.runs if r.bold] == ["FastAPI"]
    assert {r.font.name for p in doc.paragraphs for r in p.runs if r.text.strip()} == {"Arial"}
    assert "SUMMARY" in text and "PROJECTS" in text
    payload.summary, payload.projects = "", []
    again = "\n".join(p.text for p in Document(str(render_cv(payload, tmp_path / "cv2.docx"))).paragraphs)
    assert "SUMMARY" not in again and "PROJECTS" not in again  # empty sections are left out


def test_clean_and_the_layout_steps():
    assert clean("a — b  – c") == "a, b - c"
    steps = [Layout()]
    while (nxt := steps[-1].tighter()) is not None:
        steps.append(nxt)
    assert [x.section_gap for x in steps[:3]] == [11.0, 5.5, 0.0]  # the blank lines go before any type shrinks
    assert steps[2].body_pt == 9.5 and steps[-1].body_pt == 8.5 and len(steps) == 5


def test_the_cover_letter_renders(tmp_path):
    letter = CoverLetter(candidate=Candidate(name="Ada"), company="Acme", role="Engineer", paragraphs=["One.", "Two."])
    text = "\n".join(p.text for p in Document(str(render_cover(letter, tmp_path / "c.docx"))).paragraphs)
    assert "Re: Engineer" in text and "Dear Hiring Team," in text and text.strip().endswith("Ada")


def _fake_pdf(monkeypatch, pages_for):
    """Stand in for the converter: the page count is a function of the layout and the number of bullets."""
    seen = {}

    def render(payload, path, layout=None):
        seen["layout"], seen["bullets"] = layout, _bullets(payload)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_bytes(b"docx")
        return Path(path)

    monkeypatch.setattr(build, "render_cv", render)
    monkeypatch.setattr(build, "to_pdf", lambda docx: Path(docx).with_suffix(".pdf"))
    monkeypatch.setattr(build, "page_count", lambda pdf: pages_for(seen["layout"], seen["bullets"]))


def test_page_fit_tightens_the_layout_before_it_drops_a_bullet(tmp_path, monkeypatch):
    _fake_pdf(monkeypatch, lambda layout, bullets: 1 if layout.body_pt <= 9.0 else 2)
    result = build.write_cv(_payload(), tmp_path)
    assert (result.pages, result.layout.body_pt, result.layout.section_gap, result.dropped) == (1, 9.0, 0.0, 0)


def test_page_fit_drops_whole_bullets_only_when_the_layout_is_at_its_smallest(tmp_path, monkeypatch):
    payload = _payload()
    total = _bullets(payload)
    _fake_pdf(monkeypatch, lambda layout, bullets: 1 if layout.body_pt <= 8.5 and bullets <= total - 2 else 2)
    result = build.write_cv(payload, tmp_path)
    assert (result.pages, result.dropped, result.note) == (1, 2, "")
    assert _bullets(payload) == total  # the caller's copy is intact


def test_page_fit_reports_when_it_cannot_fit_and_when_there_is_no_converter(tmp_path, monkeypatch):
    _fake_pdf(monkeypatch, lambda layout, bullets: 2)
    result = build.write_cv(_payload(), tmp_path)
    assert result.pages == 2 and "still 2 pages" in result.note

    def no_converter(docx):
        raise build.PdfUnavailable("no converter")

    monkeypatch.setattr(build, "to_pdf", no_converter)
    result = build.write_cv(_payload(), tmp_path)
    assert result.pdf is None and result.pages is None and "no converter" in result.note


def test_cli_sample_and_render_write_the_files(tmp_path, monkeypatch, capsys):
    def no_converter(docx):
        raise build.PdfUnavailable("no converter")

    monkeypatch.setattr(build, "to_pdf", no_converter)
    assert resume_main(["sample", "--profile", str(PROFILE), "--out", str(tmp_path)]) == 0
    assert (tmp_path / "cv.docx").exists() and "pages: unknown" in capsys.readouterr().out
    payload = tmp_path / "p.json"
    payload.write_text(_payload().model_dump_json(), encoding="utf-8")
    assert resume_main(["render", str(payload), "--out", str(tmp_path / "r")]) == 0
    assert (tmp_path / "r" / "cv.docx").exists()


def test_word_is_started_once_and_closed_at_the_end(tmp_path, monkeypatch):
    started = []

    class FakeWord:
        alive = True

        def __init__(self):
            started.append(self)
            self.closed = False

        def convert(self, src, dst, timeout):
            if src.name == "bad.docx":
                raise OSError("the file is damaged")
            dst.write_bytes(b"%PDF")

        def close(self):
            self.closed = True

    monkeypatch.setattr(pdf, "_Word", FakeWord)
    monkeypatch.setattr(pdf, "converter", lambda: "word")
    with pdf.word_kept_open():
        assert pdf.to_pdf(tmp_path / "a.docx").exists() and pdf.to_pdf(tmp_path / "b.docx").exists()
        with pytest.raises(pdf.PdfUnavailable, match="the file is damaged"):
            pdf.to_pdf(tmp_path / "bad.docx")
        assert len(started) == 1 and not started[0].closed
    assert started[0].closed
    pdf.to_pdf(tmp_path / "c.docx")  # outside: a Word of its own, closed at once
    assert len(started) == 2 and started[1].closed


def test_a_word_that_answers_with_an_error_or_stops_is_told(monkeypatch):
    def word(code):
        monkeypatch.setattr(pdf, "_WORD_LOOP", code)
        monkeypatch.setattr(
            pdf.subprocess, "Popen", lambda cmd, **kw: real([sys.executable, "-u", "-c", cmd[-1]], **kw)
        )
        return pdf._Word()

    real = pdf.subprocess.Popen
    good = word("import sys\nfor line in sys.stdin: print('error no file' if 'x' in line else 'ok')")
    good.convert(Path("a"), Path("b"), 20)
    with pytest.raises(OSError, match="no file"):
        good.convert(Path("x"), Path("b"), 20)
    good.close()
    assert not good.alive
    with pytest.raises(OSError, match="Word stopped: no licence"):
        word("import sys; sys.stdin.readline(); print('no licence')").convert(Path("a"), Path("b"), 20)
