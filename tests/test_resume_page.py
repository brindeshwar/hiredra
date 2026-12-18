"""Tests for the one-page résumé in the owner's layout: what the .docx holds, and the page-fit trimming."""

from __future__ import annotations

from pathlib import Path

import pytest
from docx import Document
from docx.oxml.ns import qn
from fastapi.testclient import TestClient

from hiredra.api.app import create_app
from hiredra.resume import page
from hiredra.resume.choose import ChosenEntry, ChosenLine, SkillItem, choose, needs_from_features
from hiredra.resume.library import read_library
from hiredra.resume.page import fit_choice, render_choice, trim_step, write_general
from hiredra.resume.pdf import PdfUnavailable
from hiredra.resume.settings import SkillDisplay

PROFILE = Path(__file__).parent / "fixtures" / "profile_v2.md"
DISPLAY = SkillDisplay(categories=("Languages", "Backend"), category={"python": "Languages", "fastapi": "Backend"})
GROUPS = "- level: fresher\n- skill-group-1: Languages: python\n- skill-group-2: Backend: fastapi, postgresql\n"


def _lib(tmp_path, extra: str = ""):
    text = PROFILE.read_text(encoding="utf-8").replace("- level: fresher\n", GROUPS)
    text = text.replace("- type: education\n", "- type: education\n- heading: BTech, Computer Science\n")
    text = text.replace("- type: education\n", "- type: education\n- detail: CGPA 9/10\n")
    path = tmp_path / "profile.md"
    path.write_text(text + extra, encoding="utf-8")
    return read_library(path)


def _choice(lib):
    skills = [{"skill": "fastapi", "nearest": "fastapi", "fit": 1.0, "w": 1.0, "req": "required", "band": "have"}]
    return choose(lib, needs_from_features({"skills": skills, "domain_bucket": "backend"}), DISPLAY)


def _texts(path: Path) -> list[str]:
    return [p.text for p in Document(str(path)).paragraphs if p.text]


def test_the_page_has_the_owners_sections_in_order_and_nothing_else(tmp_path):
    lib = _lib(tmp_path)
    doc = render_choice(_choice(lib), lib, tmp_path / "r.docx", 9.5)
    texts = _texts(doc)
    assert texts[0] == "Ada Example"
    headings = [t for t in texts if t.isupper() and t.isalpha()]
    assert headings == ["EXPERIENCE", "PROJECTS", "SKILLS", "EDUCATION", "CERTIFICATIONS"]
    assert "Acme Labs | Software Engineer\tAug 2026 - Present" in texts  # title for the domain, dates at the right
    assert "BTech, Computer Science | Example University\tAug 2022 - Jul 2026" in texts  # the degree's heading
    assert "CGPA 9/10" in texts
    assert "Example Certificate | Example Org\tNov 2026" in texts


def test_bold_marks_become_bold_runs_and_job_skills_are_bold_in_the_skills_row(tmp_path):
    lib = _lib(tmp_path)
    doc = Document(str(render_choice(_choice(lib), lib, tmp_path / "r.docx")))
    bold = {r.text for p in doc.paragraphs for r in p.runs if r.bold}
    assert "FastAPI" in bold  # bolded in the job line and marked as a job skill in the skills row
    assert not any("**" in p.text for p in doc.paragraphs)
    row = next(p for p in doc.paragraphs if p.text.startswith("Backend\t"))
    assert row.paragraph_format.first_line_indent < 0  # a hanging indent under the label


def test_links_are_real_hyperlinks_and_the_layout_is_word_2013(tmp_path):
    lib = _lib(tmp_path)
    doc = Document(str(render_choice(_choice(lib), lib, tmp_path / "r.docx")))
    targets = {r.target_ref for r in doc.part.rels.values() if "hyperlink" in r.reltype}
    assert "https://github.com/ada-example" in targets
    modes = [s.get(qn("w:val")) for s in doc.settings.element.iter(qn("w:compatSetting"))
             if s.get(qn("w:name")) == "compatibilityMode"]  # fmt: skip
    assert modes == ["15"]


def _line(point: str, slot: str, score: float, matched: list[str]) -> ChosenLine:
    return ChosenLine(point, slot, point, score, matched)


def _project(lib, name: str, lines: list[ChosenLine], score: float, order: str = "") -> ChosenEntry:
    entry = next(e for e in lib.entries if e.name == name)
    if order:
        entry.fields["order"] = order
    else:
        entry.fields.pop("order", None)
    return ChosenEntry(entry, "", lines, score)


def test_trimming_cuts_a_repeated_skill_before_the_only_proof_of_one(tmp_path):
    lib = _lib(tmp_path)
    c = _choice(lib)
    c.projects = [
        _project(lib, "Pipeline", [_line("p1", "scope", 1, ["python"]), _line("p2", "core", 1, ["python"]),
                                   _line("p3", "proof", 1, ["python"]), _line("p4", "engineering", 1, ["sql"])], 2, "1"),
    ]  # fmt: skip
    assert trim_step(c) == "Pipeline / p2"  # p2 and p3 only repeat Python; p4 is the only proof of SQL
    assert trim_step(c) == "Pipeline / p3"  # nothing else can go, so an ordered project goes down to two
    assert [x.point for x in c.projects[0].lines] == ["p1", "p4"]
    assert trim_step(c) is None  # the scope line is never cut


def test_a_project_goes_only_when_every_line_that_can_go_is_gone_and_never_one_with_an_order(tmp_path):
    lib = _lib(tmp_path)
    c = _choice(lib)
    pipeline = _project(lib, "Pipeline", [_line("p1", "scope", 1, ["python"]), _line("p2", "core", 1, ["x"]),
                                          _line("p3", "proof", 2, ["y"]), _line("p4", "core", 3, ["z"])], 3, "1")  # fmt: skip
    two = lambda n: [_line(f"{n}1", "scope", 1, [n]), _line(f"{n}2", "core", 1, [f"{n}x"])]  # noqa: E731
    paper = ChosenEntry(lib.entries[0], "", two("a"), 0.0)
    paper.entry.fields["achievement"] = "A Paper on Queues | Preprint | Oct 2026"
    weak, busy = ChosenEntry(lib.entries[1], "", two("w"), 0.5), ChosenEntry(lib.entries[2], "", two("b"), 2.0)
    c.projects = [pipeline, paper, busy, weak]
    c.skills = [("Backend", [SkillItem("docker", "Docker", "job-nice", (f"{weak.entry.name} / w2",))])]
    assert [trim_step(c) for _ in range(3)] == ["Pipeline / p2", "Pipeline / p3", weak.entry.name]
    assert c.skills == []  # its evidence went with it
    assert trim_step(c) == busy.entry.name and trim_step(c) is None  # two stay
    assert c.projects == [pipeline, paper]
    c.projects = [busy, pipeline, paper]
    assert trim_step(c) == paper.entry.name and c.achievements == [paper.entry]  # it becomes the line, never nothing
    assert c.projects == [busy, pipeline]


def test_a_paper_that_is_not_a_project_is_one_line_above_the_certificates(tmp_path):
    lib = _lib(tmp_path)
    c = _choice(lib)
    paper = next(e for e in lib.entries if e.name == "Pipeline")
    paper.fields |= {"achievement": "A Paper on Queues | Preprint | Oct 2026", "links": "example.org/paper"}
    c.achievements = [paper]
    path = render_choice(c, lib, tmp_path / "r.docx")
    texts = _texts(path)
    at = texts.index("ACHIEVEMENTS")
    assert texts[at + 1 :] == ["A Paper on Queues | Preprint\tOct 2026", "Example Certificate | Example Org\tNov 2026"]
    assert "CERTIFICATIONS" not in texts
    assert "https://example.org/paper" in {
        r.target_ref for r in Document(str(path)).part.rels.values() if r.is_external
    }


def test_fit_tries_ten_then_nine_and_a_half_then_trims(tmp_path):
    lib = _lib(tmp_path)
    sizes: list[float] = []
    pages = iter([2, 2, 2, 1, 1])

    def measure(docx: Path) -> tuple[Path, int]:
        sizes.append(float(Document(str(docx)).styles["Normal"].font.size.pt))
        return docx, next(pages)

    c = _choice(lib)
    c.projects[0].lines.append(_line("extra", "core", 0.0, ["python"]))
    c.projects[0].lines.append(_line("extra2", "proof", 0.0, ["python"]))
    c.projects[0].lines.append(_line("extra3", "engineering", 0.0, ["python"]))
    fit = fit_choice(c, lib, tmp_path, measure=measure)
    assert sizes[:2] == [10.0, 9.5] and fit.size == 9.5 and fit.pages == 1
    assert len(fit.dropped) == 2 and fit.choice is not c  # the caller's choice is left as it was


def test_without_a_pdf_converter_the_docx_is_still_written(tmp_path):
    lib = _lib(tmp_path)

    def measure(docx: Path) -> tuple[Path, int]:
        raise PdfUnavailable("no converter")

    fit = fit_choice(_choice(lib), lib, tmp_path, measure=measure)
    assert fit.docx.exists() and fit.pages is None and fit.pdf is None


def _converter(monkeypatch, pages=1, error=None):
    def to_pdf(docx):
        if error:
            raise error
        return docx.with_suffix(".pdf")

    monkeypatch.setattr(page, "to_pdf", to_pdf)
    monkeypatch.setattr(page, "page_count", lambda pdf: pages)


def test_the_general_resume_is_made_as_for_a_job_that_asks_for_the_core_skills(tmp_path, monkeypatch):
    _converter(monkeypatch)
    lib = _lib(tmp_path)
    made = write_general(lib, DISPLAY, tmp_path / "out")
    assert (made.docx.name, made.pages, made.size) == ("resume.docx", 1, 10.0)
    texts = _texts(made.docx)
    assert [t for t in texts if t.isupper() and t.isalpha()][:3] == ["EXPERIENCE", "PROJECTS", "SKILLS"]
    assert any(t.startswith("Acme Labs | ") and " / " not in t for t in texts)  # one title
    paragraphs = Document(str(made.docx)).paragraphs
    assert "FastAPI" in {r.text for p in paragraphs for r in p.runs if r.bold}
    row = next(p for p in paragraphs if p.text.startswith("Languages"))
    assert [r.text for r in row.runs if r.bold] == ["Languages"]  # every skill was "asked for": none stands out
    held = [p.fields["line"] for e in lib.entries for p in e.points if p.fields.get("print") == "no"]
    assert held and not any(x.replace("**", "") in "\n".join(texts) for x in held)


def test_the_bullet_is_the_body_fonts_own(tmp_path):
    lib = _lib(tmp_path)
    numbering = Document(str(render_choice(_choice(lib), lib, tmp_path / "r.docx"))).part.numbering_part.element.xml
    assert "•" in numbering and "\uf0b7" not in numbering


def test_without_a_converter_no_older_pdf_stays(tmp_path, monkeypatch):
    _converter(monkeypatch, error=PdfUnavailable("no converter"))
    (tmp_path / "resume.pdf").write_bytes(b"old")
    made = write_general(_lib(tmp_path), DISPLAY, tmp_path)
    assert made.pdf is None and made.docx.exists() and not (tmp_path / "resume.pdf").exists()


@pytest.mark.parametrize(("error", "status"), [(None, 200), (PermissionError("open in Word"), 409)])
def test_the_api_exports_and_says_when_the_last_export_is_open(tmp_path, monkeypatch, error, status):
    _converter(monkeypatch, error=error)
    _lib(tmp_path)
    app = create_app(token="t" * 32, profile_path=tmp_path / "profile.md", exports_dir=tmp_path / "exports")
    client = TestClient(app)
    assert client.post("/profile/export").status_code == 401
    r = client.post("/profile/export", headers={"Authorization": "Bearer " + "t" * 32})
    assert r.status_code == status
    body = r.json()
    assert "close it" in body["detail"] if error else body == {"files": ["resume.docx", "resume.pdf"], "pages": 1}
