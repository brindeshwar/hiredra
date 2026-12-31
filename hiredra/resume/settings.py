"""``config/resume.yml`` and ``config/skill_display.yml`` (plus the private ``data/skill_display.yml`` on top), read
once per run."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path

import yaml

_REPO_ROOT = Path(__file__).resolve().parents[2]
RESUME_CONFIG = _REPO_ROOT / "config" / "resume.yml"
SKILL_DISPLAY = _REPO_ROOT / "config" / "skill_display.yml"
#: The owner's own rarer skill tokens (git-ignored): read on top of the public table, so the repo never lists them.
SKILL_DISPLAY_PRIVATE = _REPO_ROOT / "data" / "skill_display.yml"
_PRIVATE_KEYS = {"category", "name", "hide"}


@dataclass(frozen=True)
class ResumeConfig:
    max_jd_chars: int = 6000
    max_projects: int = 4
    max_bullets_per_experience: int = 5
    max_bullets_per_project: int = 3
    max_skills_per_category: int = 12
    banned_phrases: tuple[str, ...] = ()
    first_page: int = 25
    unchecked_days: int = 14
    full_stack_line: float = 0.3  # a full-stack job under this share of front-end skills may say "full stack" (#93)
    frontend_skills: tuple[str, ...] = ()


@dataclass(frozen=True)
class SkillDisplay:
    categories: tuple[str, ...]
    category: dict[str, str] = field(default_factory=dict)
    name: dict[str, str] = field(default_factory=dict)
    fallback: tuple[tuple[str, tuple[str, ...]], ...] = ()
    hide: frozenset[str] = frozenset()  # tokens never printed in the skills section

    def category_of(self, token: str) -> str:
        if token in self.category:
            return self.category[token]
        for cat, words in self.fallback:
            if not words or any(w in token for w in words):
                return cat
        return self.categories[-1]

    def display(self, token: str) -> str:
        return self.name.get(token, token.replace("-", " "))


def load_resume_config(path: Path | str = RESUME_CONFIG, *, settings_file: bool = True) -> ResumeConfig:
    """``config/resume.yml``, with the settings file's Résumé limits on top (``settings_file=False``: the file alone)."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    known = set(ResumeConfig.__dataclass_fields__)
    unknown = set(data) - known
    if unknown:
        raise ValueError(f"{Path(path).name}: unknown key(s) {sorted(unknown)}")
    for key in ("banned_phrases", "frontend_skills"):
        if key in data:
            data[key] = tuple(str(x) for x in data[key] or ())
    cfg = ResumeConfig(**data)
    if settings_file:
        from hiredra import settings

        r = settings.load_resume()
        if r.given:  # the Résumé page's limits (#93)
            cfg = replace(cfg, max_projects=r.projects, first_page=r.resumes_per_run, unchecked_days=r.days)
    return cfg


def load_skill_display(
    path: Path | str = SKILL_DISPLAY, private: Path | str | None = SKILL_DISPLAY_PRIVATE
) -> SkillDisplay:
    """The public table, with the private file's ``category`` / ``name`` / ``hide`` entries added on top (a private
    entry replaces a public one). No private file is fine: the public table alone (CI, a fresh clone)."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    extra = {}
    if private is not None and Path(private).exists():
        extra = yaml.safe_load(Path(private).read_text(encoding="utf-8")) or {}
        unknown = set(extra) - _PRIVATE_KEYS
        if unknown:
            raise ValueError(
                f"{Path(private).name}: only {sorted(_PRIVATE_KEYS)} may be set here, got {sorted(unknown)}"
            )
    cats = tuple(data.get("categories") or ())
    category = {str(k): str(v) for k, v in {**(data.get("category") or {}), **(extra.get("category") or {})}.items()}
    bad = {v for v in category.values() if v not in cats} | {
        r["category"] for r in data.get("fallback") or () if r["category"] not in cats
    }
    if not cats or bad:
        raise ValueError(f"{Path(path).name}: categories missing or unknown: {sorted(bad)}")
    return SkillDisplay(
        categories=cats,
        category=category,
        name={str(k): str(v) for k, v in {**(data.get("name") or {}), **(extra.get("name") or {})}.items()},
        fallback=tuple((r["category"], tuple(r.get("words") or ())) for r in data.get("fallback") or ()),
        hide=frozenset(str(x) for x in [*(data.get("hide") or ()), *(extra.get("hide") or ())]),
    )
