"""The résumé in the owner's one-page layout, from a ``Choice`` (résumé maker v2), fitted to one page.

The layout is the owner's approved résumé (2026-12-12): US Letter, 0.5 in side and 0.45 in top and bottom margins,
Arial; a centred 18 pt name and one 9.5 pt contact line with clickable profile links; EXPERIENCE, PROJECTS, SKILLS,
EDUCATION and CERTIFICATIONS under ruled headings, in that order, with no summary; "Company | Title" with bold dates
at the right edge and an italic headline; a project as a clickable bold heading and "| stack"; justified bullets;
a skills row as a bold label with a hanging indent. One column, no tables, text boxes or images (ATS-safe).
``**term**`` in any text is bold type. Every printed word comes from the profile, so there is no personal data here.

Page fit (``fit_choice``): 10 pt, then 9.5 pt; still over a page, ``trim_step`` takes out the piece that costs the
job least, one at a time, at 9.5 pt. It never edits a line: a line is printed whole or left out.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
from docx.opc.constants import RELATIONSHIP_TYPE
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor, Twips
from docx.styles.style import ParagraphStyle

from hiredra.resume.choose import _BOLD, MIN_PROJECT_LINES, Choice, ChosenEntry, ChosenLine, SkillItem
from hiredra.resume.library import Entry, Library
from hiredra.resume.pdf import PdfUnavailable, page_count, to_pdf
from hiredra.resume.settings import SkillDisplay
from hiredra.resume.skills import build_skills
from hiredra.resume.source import all_titles
from hiredra.resume.word import clean

SIZES = (10.0, 9.5)  # body type, largest first (rule C2)
FONT = "Arial"
NAME_PT = 18.0
CONTACT_PT = 9.5
GAP = 1.2  # points after a bullet, an entry line or a skills row
SKILL_INDENT = Inches(1.45)
_LINK_BLUE = RGBColor(0x05, 0x63, 0xC1)


def _href(link: str) -> str:
    return link if link.startswith(("http://", "https://")) else f"https://{link}"


def _first_sentence(text: str) -> str:
    return text.split(". ")[0].rstrip(".") + "." if text else ""


class _Page:
    def __init__(self, size: float):
        self.size = size
        self.doc = Document()
        s = self.doc.sections[0]
        s.page_width, s.page_height = Inches(8.5), Inches(11)
        s.left_margin = s.right_margin = Inches(0.5)
        s.top_margin = s.bottom_margin = Inches(0.45)
        self.width = Inches(8.5 - 2 * 0.5)
        normal = cast(ParagraphStyle, self.doc.styles["Normal"])
        normal.font.name, normal.font.size = FONT, Pt(size)
        normal.element.rPr.rFonts.set(qn("w:eastAsia"), FONT)
        for setting in self.doc.settings.element.iter(qn("w:compatSetting")):  # Word 2013+ layout, as the owner's file
            if setting.get(qn("w:name")) == "compatibilityMode":
                setting.set(qn("w:val"), "15")

    def para(self, align=WD_ALIGN_PARAGRAPH.JUSTIFY, *, before: float = 0, after: float = 0, style: str | None = None):
        p = self.doc.add_paragraph(style=style)
        p.alignment = align
        f = p.paragraph_format
        f.space_before, f.space_after, f.line_spacing = Pt(before), Pt(after), 1.0
        return p

    def run(self, p, text: str, *, bold: bool = False, italic: bool = False, pt: float | None = None):
        r = p.add_run(text)
        r.bold, r.italic = bold or None, italic or None
        r.font.name, r.font.size = FONT, Pt(pt or self.size)
        return r

    def rich(self, p, text: str, *, pt: float | None = None) -> None:
        """``text`` with ``**term**`` as bold type."""
        text, pos = clean(text), 0
        for m in _BOLD.finditer(text):
            self.run(p, text[pos : m.start()], pt=pt)
            self.run(p, m.group(1), bold=True, pt=pt)
            pos = m.end()
        self.run(p, text[pos:], pt=pt)

    def link(self, p, text: str, url: str, *, bold: bool = False, pt: float | None = None) -> None:
        rel = self.doc.part.relate_to(_href(url), RELATIONSHIP_TYPE.HYPERLINK, is_external=True)
        h = OxmlElement("w:hyperlink")
        h.set(qn("r:id"), rel)
        r = self.run(p, clean(text), bold=bold, pt=pt)
        r.font.underline, r.font.color.rgb = True, _LINK_BLUE
        p._p.remove(r._r)
        h.append(r._r)
        p._p.append(h)

    def heading(self, title: str) -> None:
        p = self.para(WD_ALIGN_PARAGRAPH.LEFT, before=8, after=3)
        self.run(p, title, bold=True, pt=self.size + 1)
        border, bottom = OxmlElement("w:pBdr"), OxmlElement("w:bottom")
        for k, v in (("w:val", "single"), ("w:sz", "6"), ("w:space", "1"), ("w:color", "000000")):
            bottom.set(qn(k), v)
        border.append(bottom)
        p._p.get_or_add_pPr().append(border)
        p.paragraph_format.keep_with_next = True

    def dated(self, *, before: float = 0, after: float = GAP):
        """A line whose dates sit at the right edge: a right tab stop, not a table. Call ``end(dates)`` last."""
        p = self.para(WD_ALIGN_PARAGRAPH.LEFT, before=before, after=after)
        p.paragraph_format.tab_stops.add_tab_stop(self.width, WD_TAB_ALIGNMENT.RIGHT)
        return p

    def end(self, p, dates: str) -> None:
        if dates:
            self.run(p, "\t" + dates, bold=True)

    def bullet(self, text: str) -> None:
        p = self.para(after=GAP, style="List Bullet")
        p.paragraph_format.left_indent, p.paragraph_format.first_line_indent = Twips(250), Twips(-180)
        self.rich(p, text)

    def skills(self, label: str, text: str) -> None:
        p = self.para(after=GAP)
        f = p.paragraph_format
        f.left_indent, f.first_line_indent = SKILL_INDENT, -SKILL_INDENT
        f.tab_stops.add_tab_stop(SKILL_INDENT, WD_TAB_ALIGNMENT.LEFT)
        self.run(p, label, bold=True)
        self.run(p, "\t")
        self.rich(p, text)


def _dates(e: Entry, key: str = "dates") -> str:
    return e.fields.get(key, "").replace("present", "Present")


def _header(w: _Page, lib: Library) -> None:
    h = lib.header
    w.run(w.para(WD_ALIGN_PARAGRAPH.CENTER), h.get("name", ""), bold=True, pt=NAME_PT)
    p = w.para(WD_ALIGN_PARAGRAPH.CENTER)
    parts = [(h[k], None) for k in ("city", "phone", "email") if h.get(k)]
    parts += [(h[k], h[k]) for k in ("linkedin", "github", "portfolio") if h.get(k)]
    for i, (text, url) in enumerate(parts):
        if i:
            w.run(p, " | ", pt=CONTACT_PT)
        if url:
            w.link(p, text.removeprefix("https://").removeprefix("www."), url, pt=CONTACT_PT)
        else:
            w.run(p, text, pt=CONTACT_PT)


def project_heading(e: Entry) -> str:
    return e.fields.get("heading") or f"{e.name}: {e.fields.get('tagline', '')}".rstrip(": ")


def render_choice(choice: Choice, lib: Library, path: Path | str, size: float = SIZES[0]) -> Path:
    """Write the chosen résumé as a .docx at body size ``size``."""
    w = _Page(size)
    _header(w, lib)
    if choice.jobs:
        w.heading("EXPERIENCE")
        for c in choice.jobs:
            p = w.dated(before=3)
            w.run(p, c.entry.name, bold=True)
            w.run(p, f" | {c.title}" if c.title else "")
            w.end(p, _dates(c.entry))
            headline = c.entry.fields.get("headline") or _first_sentence(c.entry.fields.get("about", ""))
            if headline:
                w.run(w.para(after=GAP), clean(headline), italic=True)
            for x in c.lines:
                w.bullet(x.text)
    if choice.projects:
        w.heading("PROJECTS")
        for c in choice.projects:
            p = w.para(WD_ALIGN_PARAGRAPH.LEFT, before=3, after=GAP)
            links = [x.strip() for x in c.entry.fields.get("links", "").split(",") if x.strip()]
            if links:
                w.link(p, project_heading(c.entry), links[0], bold=True)
            else:
                w.run(p, clean(project_heading(c.entry)), bold=True)
            if stack := c.entry.fields.get("stack"):
                w.run(p, f" | {stack}")
            p.paragraph_format.keep_with_next = True
            for x in c.lines:
                w.bullet(x.text)
    if choice.skills:
        w.heading("SKILLS")
        for label, items in choice.skills:
            w.skills(label, ", ".join(f"**{i.text}**" if "job" in i.source else i.text for i in items))
    education = lib.of_type("education")
    if education:
        w.heading("EDUCATION")
        for e in education:
            p = w.dated()
            w.run(p, clean(e.fields.get("heading") or e.name), bold=True)
            w.run(p, f" | {e.fields['school']}")
            w.end(p, _dates(e))
            if detail := e.fields.get("detail"):
                w.run(w.para(), clean(detail))
    certs = lib.of_type("certification")
    if certs:
        w.heading("CERTIFICATIONS")
        groups: dict[tuple[str, str], list[Entry]] = {}
        for e in certs:  # certifications from one issuer on one date share a line
            groups.setdefault((e.fields["issuer"], e.fields["date"]), []).append(e)
        for (issuer, date), entries in groups.items():
            p = w.dated()
            for i, e in enumerate(entries):
                w.run(p, " | " if i else "")
                if link := e.fields.get("link"):
                    w.link(p, e.name, link, bold=True)
                else:
                    w.run(p, e.name, bold=True)
            w.run(p, f" | {issuer}")
            w.end(p, date)
    name = lib.header.get("name", "")
    w.doc.core_properties.title, w.doc.core_properties.author = f"{name} Resume".strip(), name
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    w.doc.save(str(path))
    return path


def write_profile(lib: Library, display: SkillDisplay, out_dir: Path | str, *, name: str = "profile") -> PageFit:
    """The whole profile as ``<name>.docx`` and its PDF, for no job in particular: every job, project and research entry
    that has an approved line, with all its approved lines, and every Strong or Working skill. The facts, the notes, the
    lines that are not printed and the Familiar skills never appear. It takes the pages it needs, in the smaller type if
    that saves one."""

    def whole(e: Entry, title: str = "") -> ChosenEntry:
        lines = [ChosenLine(p.id, p.slot, _BOLD.sub(r"\1", p.line), 0.0, []) for p in e.lines]
        return ChosenEntry(e, title, lines, 0.0)

    projects = sorted(lib.of_type("project", "research"), key=lambda e: int(e.fields.get("order", "99")))
    choice = Choice(
        jobs=[whole(e, all_titles(e.fields["titles"])) for e in lib.of_type("job") if e.lines],
        projects=[whole(e) for e in projects if e.lines],
        skills=[
            (g.category, [SkillItem("", text, "core") for text in g.items])
            for g in build_skills(lib.skills, (), display, per_category=len(lib.skills.tokens()))
        ],
    )
    docx = Path(out_dir) / f"{name}.docx"
    docx.with_suffix(".pdf").unlink(missing_ok=True)  # if no new PDF can be made, an older profile's must not stay

    def made(size: float) -> PageFit:
        render_choice(choice, lib, docx, size)
        try:
            pdf, pages = _measure(docx)
        except PdfUnavailable:
            return PageFit(choice, docx, None, None, size)
        return PageFit(choice, docx, pdf, pages, size)

    normal = made(SIZES[0])
    if not normal.pages or normal.pages == 1:
        return normal
    smaller = made(SIZES[1])
    return smaller if smaller.pages and smaller.pages < normal.pages else made(SIZES[0])


def _ordered(c: ChosenEntry) -> bool:
    return bool(c.entry.fields.get("order"))


def _unique(choice: Choice, line: ChosenLine) -> int:
    """How many of the line's job skills no other printed line shows: what the page loses without it."""
    others = {k for c in [*choice.jobs, *choice.projects] for x in c.lines if x is not line for k in x.matched}
    return len(set(line.matched) - others)


def _prune_skills(choice: Choice) -> None:
    """An added skill whose evidence lines are all gone leaves the skills section."""
    printed = {f"{c.entry.name} / {x.point}" for c in [*choice.jobs, *choice.projects] for x in c.lines}
    rows = [
        (label, [i for i in items if not i.evidence or printed & set(i.evidence)]) for label, items in choice.skills
    ]
    choice.skills = [(label, items) for label, items in rows if items]


def trim_step(choice: Choice) -> str | None:
    """Take out the one piece that costs the job least; what went (``"Entry"`` or ``"Entry / point"``), or None
    when nothing more can go. In this order:
    1. a fourth project or more shrinks to two lines and then goes, from the bottom;
    2. a project without an order that adds no job skill to the page goes, lowest first (two projects stay);
    3. one line: from a project without an order that keeps two, or one with an order that keeps three; a line
       whose job skills other lines also show before the only proof of a skill, then the lower score, then the
       lower project;
    4. the lowest project without an order goes (two projects stay);
    5. a project with an order loses lines down to two."""
    projects = choice.projects
    free = [c for c in reversed(projects) if not _ordered(c)]

    def cut(pool: list[tuple[int, ChosenEntry, int]]) -> str | None:
        lines = [((_unique(choice, x) > 0, x.score, rank), x, c)
                 for rank, c, least in pool if len(c.lines) > least
                 for x in c.lines if x.slot != "scope"]  # fmt: skip
        if not lines:
            return None
        _, x, c = min(lines, key=lambda t: t[0])
        c.lines.remove(x)
        return f"{c.entry.name} / {x.point}"

    def drop(c: ChosenEntry) -> str:
        projects.remove(c)
        choice.left_out.insert(0, c.entry.name)
        return c.entry.name

    if len(projects) > 3 and free:
        gone = cut([(0, free[0], MIN_PROJECT_LINES)]) or drop(free[0])
    elif (idle := [c for c in free if c.score <= 0]) and len(projects) > 2:
        gone = drop(idle[0])
    else:
        bottom_up = list(enumerate(reversed(projects)))  # rank 0: the lowest project
        gone = (
            cut([(r, c, 3 if _ordered(c) else MIN_PROJECT_LINES) for r, c in bottom_up])
            or (drop(free[0]) if free and len(projects) > 2 else None)
            or cut([(r, c, MIN_PROJECT_LINES) for r, c in bottom_up if _ordered(c)])
        )
    if gone:
        _prune_skills(choice)
    return gone


@dataclass
class PageFit:
    choice: Choice  # what was printed, after trimming
    docx: Path
    pdf: Path | None
    pages: int | None  # None: no PDF converter on this machine, so the page count is unknown
    size: float
    dropped: list[str] = field(default_factory=list)


def _measure(docx: Path) -> tuple[Path, int]:
    pdf = to_pdf(docx)
    return pdf, page_count(pdf)


def fit_choice(
    choice: Choice,
    lib: Library,
    out_dir: Path | str,
    *,
    name: str = "resume",
    measure: Callable[[Path], tuple[Path, int]] = _measure,
) -> PageFit:
    """Write ``<name>.docx`` and its PDF into ``out_dir``, fitted to one page. ``choice`` is not changed."""
    choice = copy.deepcopy(choice)
    docx = Path(out_dir) / f"{name}.docx"
    dropped: list[str] = []
    size, pdf, pages = SIZES[0], None, 0

    def render(size: float) -> tuple[Path, int]:
        return measure(render_choice(choice, lib, docx, size))

    try:
        for size in SIZES:
            pdf, pages = render(size)
            if pages <= 1:
                break
        while pages > 1 and (gone := trim_step(choice)):
            dropped.append(gone)
            pdf, pages = render(size)
        # After trimming, a project showing more lines prints higher; projects with an order stay first.
        order = sorted(choice.projects, key=lambda c: (not _ordered(c), 0 if _ordered(c) else -len(c.lines)))
        if order != choice.projects:
            choice.projects = order
            pdf, pages = render(size)
    except PdfUnavailable:
        return PageFit(choice, docx, None, None, size, dropped)
    return PageFit(choice, docx, pdf, pages, size, dropped)
