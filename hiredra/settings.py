"""The user's settings (#86, #90): one file, ``data/settings.yml``, in the order of the Settings pages.

Only the Roles page is here so far. The user picks roles from the library; code works out the rest:
- **the title check:** a title that is a library role is kept when that role was picked; a title that is no
  library role is kept when it names a picked one (``rust/library/src/titles.rs``);
- **the searches** on Indeed (up to 8) and LinkedIn (up to 4): the picked roles first, then the ticked related
  roles with the most jobs, the same budget as the measured ``config/scoring*.yml`` (M0.2);
- **how much each field counts:** the picked roles' fields fully, the ticked related roles' fields half, software in
  general at least a little, anything else not at all (picture 34; for AI Engineer alone it gives today's
  ``config/weights.yml``).

Every worked-out list can be changed by hand (``by_hand``), and a hand list is used instead until it is taken out.
With no file, or no roles in it, the starting lists in ``config/`` are used, so nothing changes for a user who has
not set anything. The run reads the file when it starts.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent

FIELDS = ("agent_llm", "backend", "data", "ml", "generic_swe", "other")
FIELD_NAMES = {
    "agent_llm": "AI agents and LLMs",
    "backend": "Backend",
    "data": "Data",
    "ml": "Machine learning",
    "generic_swe": "Software in general",
    "other": "Other",
}
SEARCH_CAP = {"indeed": 8, "linkedin": 4}
POSTED_DEFAULT = {"indeed": 14, "linkedin": 7}
TITLE_LISTS = ("keep", "drop", "off_field", "off_field_unless")
BY_HAND = ("indeed", "linkedin", "titles", "fields")

HEADER = (
    "# Hiredra settings, in the order of the Settings pages. Change them in the app, or here.\n"
    "# roles.by_hand holds lists you changed yourself; each is used instead of what your roles set.\n"
)


class SettingsError(ValueError):
    """A bad value in the settings file; the message names it."""


def path() -> Path:
    """``HIREDRA_SETTINGS`` when set (tests, a trial copy), else ``data/settings.yml``."""
    return Path(os.environ.get("HIREDRA_SETTINGS") or ROOT / "data" / "settings.yml")


@dataclass(frozen=True)
class Roles:
    picked: tuple[str, ...] = ()
    also: tuple[str, ...] = ()  # related roles ticked
    posted: dict[str, int] = field(default_factory=lambda: dict(POSTED_DEFAULT))
    by_hand: dict[str, Any] = field(default_factory=dict)

    @property
    def wanted(self) -> tuple[str, ...]:
        return self.picked + tuple(r for r in self.also if r not in self.picked)


def read(p: Path | None = None) -> dict[str, Any]:
    p = p or path()
    if not p.exists():
        return {}
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        raise SettingsError(f"{p.name}: {e}") from None
    if not isinstance(data, dict):
        raise SettingsError(f"{p.name}: the top level must be a list of sections")
    return data


def _names(value: Any, where: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise SettingsError(f"{where} must be a list of names")
    out: list[str] = []
    for v in value:
        if v.strip() not in out:
            out.append(v.strip())
    return tuple(out)


def _fields(value: Any, where: str) -> dict[str, float]:
    if not isinstance(value, dict) or set(value) != set(FIELDS):
        raise SettingsError(f"{where} must give each of {', '.join(FIELDS)}")
    out = {}
    for k in FIELDS:
        v = value[k]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 1:
            raise SettingsError(f"{where}.{k} must be a number from 0 to 1")
        out[k] = float(v)
    return out


def roles(data: dict[str, Any]) -> Roles:
    """The Roles section, checked; an absent section is no roles."""
    raw = data.get("roles")
    if raw is None:
        return Roles()
    if not isinstance(raw, dict):
        raise SettingsError("roles must be a section")
    unknown = set(raw) - {"picked", "also", "posted_within_days", "by_hand"}
    if unknown:
        raise SettingsError(f"roles: unknown {', '.join(sorted(unknown))}")
    posted = dict(POSTED_DEFAULT)
    for site, days in (raw.get("posted_within_days") or {}).items():
        if site not in POSTED_DEFAULT:
            raise SettingsError(f"roles.posted_within_days: unknown site {site}")
        if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 60:
            raise SettingsError(f"roles.posted_within_days.{site} must be a whole number of days from 1 to 60")
        posted[site] = days
    hand_raw = raw.get("by_hand") or {}
    if not isinstance(hand_raw, dict):
        raise SettingsError("roles.by_hand must be a section")
    unknown = set(hand_raw) - set(BY_HAND)
    if unknown:
        raise SettingsError(f"roles.by_hand: unknown {', '.join(sorted(unknown))}")
    hand: dict[str, Any] = {}
    for site in ("indeed", "linkedin"):
        if site in hand_raw:
            hand[site] = list(_names(hand_raw[site], f"roles.by_hand.{site}"))
    if "titles" in hand_raw:
        t = hand_raw["titles"]
        if not isinstance(t, dict) or set(t) - set(TITLE_LISTS):
            raise SettingsError(f"roles.by_hand.titles takes only {', '.join(TITLE_LISTS)}")
        hand["titles"] = {k: list(_names(t.get(k), f"roles.by_hand.titles.{k}")) for k in TITLE_LISTS}
    if "fields" in hand_raw:
        hand["fields"] = _fields(hand_raw["fields"], "roles.by_hand.fields")
    return Roles(
        picked=_names(raw.get("picked"), "roles.picked"),
        also=_names(raw.get("also"), "roles.also"),
        posted=posted,
        by_hand=hand,
    )


def load_roles() -> Roles:
    return roles(read())


def write_roles(r: Roles, p: Path | None = None) -> None:
    """Save the Roles section, keeping every other section of the file as it is."""
    p = p or path()
    data = read(p)
    section: dict[str, Any] = {"picked": list(r.picked), "also": list(r.also), "posted_within_days": dict(r.posted)}
    if r.by_hand:
        section["by_hand"] = r.by_hand
    data = {"roles": section, **{k: v for k, v in data.items() if k != "roles"}}
    p.parent.mkdir(parents=True, exist_ok=True)
    text = HEADER + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=120)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(p)


# ── what the roles set ──────────────────────────────────────────────────────


def _lib():
    from hiredra.library import load

    return load()


def related(picked: tuple[str, ...]) -> list[tuple[str, str, float]]:
    """The roles related to any picked one, best first: (name, field, how alike)."""
    lib = _lib()
    best: dict[str, float] = {}
    for p in picked:
        for name, score in lib.related(p, 50):
            if name not in picked and score > best.get(name, -1.0):
                best[name] = score
    order = sorted(best, key=lambda n: -best[n])
    fields = {n: f for n, f, _ in lib.roles_info(order)}
    return [(n, fields.get(n, "other"), round(best[n], 3)) for n in order]


def ticked_by_default(name: str) -> list[str]:
    """The related roles ticked when ``name`` is picked: all of them, but a full stack role only for a full stack
    pick (#86)."""
    full = "full stack" in name.lower()
    return [n for n, _, _ in related((name,)) if full or "full stack" not in n.lower()]


def worked_out(r: Roles) -> dict[str, Any] | None:
    """What the picked roles set, or None when no role is picked."""
    if not r.picked:
        return None
    lib = _lib()
    info = {n: (f, c) for n, f, c in lib.roles_info(list(r.wanted))}
    also = sorted((n for n in r.wanted if n not in r.picked), key=lambda n: -info.get(n, ("", 0))[1])
    searches = list(r.picked) + also
    fields = dict.fromkeys(FIELDS, 0.0)
    for n in also:
        f = info.get(n, ("", 0))[0]
        if f in fields and f != "other":
            fields[f] = 0.5
    fields["generic_swe"] = max(fields["generic_swe"], 0.25)
    for n in r.picked:
        f = info.get(n, ("", 0))[0]
        if f in fields:
            fields[f] = 1.0
    return {
        "indeed": searches[: SEARCH_CAP["indeed"]],
        "linkedin": searches[: SEARCH_CAP["linkedin"]],
        "titles": None,  # the title check is by role, not by words
        "fields": fields,
    }


def in_use(r: Roles) -> dict[str, Any]:
    """Each list the run uses, with where it comes from: ``hand``, ``roles``, or ``start`` (value None: the
    starting list in ``config/`` is used)."""
    auto = worked_out(r)
    out: dict[str, Any] = {}
    for key in BY_HAND:
        if key in r.by_hand:
            out[key] = ("hand", r.by_hand[key])
        elif auto is not None:
            out[key] = ("roles", auto[key])
        else:
            out[key] = ("start", None)
    return out
