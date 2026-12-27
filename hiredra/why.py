"""Why a job fits, in a few plain lines (decision #84), from what scoring saved and the seniority filter read.

No model and no number from a model: the field is the step the owner's weights give the job's domain, the skills are
the bands scoring stored for each (have, close, missing), and the years are the ones the seniority filter found in the
ad. Nothing is added that scoring did not use.
"""

from __future__ import annotations

from collections.abc import Mapping

FIELDS = {
    "agent_llm": "AI agents and LLMs",
    "backend": "backend",
    "data": "data",
    "ml": "machine learning",
    "generic_swe": "general software",
    "other": "outside software",
}


def field_line(bucket: str | None, steps: Mapping[str, float]) -> str | None:
    if not bucket:
        return None
    name = FIELDS.get(bucket, bucket.replace("_", " "))
    step = steps.get(bucket, 0.0)
    if step >= 1.0:
        return f"In your field: {name}"
    if step > 0.0:
        return f"Near your field: {name}"
    return f"Not your field: {name}"


def reasons(job: Mapping, steps: Mapping[str, float]) -> dict:
    """``lines`` to show, best first; ``close`` and ``missing`` name the skills with what of the owner's is near."""
    features = job.get("score_features") or {}
    skills = features.get("skills") or []
    have = [s for s in skills if s.get("band") == "have"]
    close = [s for s in skills if s.get("band") == "adjacent"]
    missing = [s for s in skills if s.get("band") == "missing"]
    lines = []
    if line := field_line(features.get("domain_bucket") or job.get("domain_bucket"), steps):
        lines.append(line)
    if skills:
        lines.append(f"You have {len(have)} of the {len(skills)} skills")

    def name(s: Mapping) -> str:
        return s["skill"] + (" (nice to have)" if s.get("req") == "good_to_have" else "")

    for s in close:
        lines.append(f"Close: {name(s)} (you have {s['nearest']})" if s.get("nearest") else f"Close: {name(s)}")
    if missing:
        lines.append("Missing: " + ", ".join(name(s) for s in missing))
    years = job.get("years_required")
    if years is not None:
        lines.append("Asks no experience" if years == 0 else f"Asks {years} year{'s' if years != 1 else ''}")
    return {"lines": lines, "have": [s["skill"] for s in have]}
