"""Expected-vs-actual view of one evaluation run, for the run detail page.

The expected side comes from ``case_describe``; every expected point carries
the names of the grading checks that decide it, so the actual side is marked
✓/✗ straight from the checks stored in the report (never re-graded here).
"""

from __future__ import annotations

import re
from typing import Optional

from . import case_describe as cd
from .evals import review_texts


def _judge(checks: list[dict], patterns: list[str]) -> dict:
    """``state``: True (all matching checks passed), False (one failed), None (no check)."""
    hits = [c for c in checks if c.get("name") != "traceback"
            and any(re.search(p, str(c.get("name", ""))) for p in patterns)]
    if not hits:
        return {"state": None, "details": []}
    failed = [c for c in hits if not c.get("ok")]
    return {"state": not failed,
            "details": [cd.humanize(c.get("detail")) for c in failed if c.get("detail")]}


def _with_state(point: dict, checks: list[dict]) -> dict:
    return {**point, **_judge(checks, point["checks"])} if point.get("checks") else \
        {**point, "state": None, "details": []}


def _rule_kind(rule_id: str, spec: dict) -> str:
    if rule_id in (spec.get("forbidden_rule_ids") or []):
        return "forbidden"
    if rule_id in (spec.get("required_rule_ids") or []):
        return "required"
    if rule_id in (spec.get("acceptable_rule_ids") or []):
        return "acceptable"
    return "other"


def _actual_activity(index: int, activity: dict, spec: Optional[dict]) -> dict:
    rules = []
    for rid in activity.get("matched_rule_ids") or []:
        kind = _rule_kind(rid, spec) if spec is not None else "other"
        rules.append({"title": cd.rule_title(rid), "kind": kind,
                      "bad": spec is not None and kind in ("forbidden", "other")})
    return {
        "index": index, "number": index + 1,
        "summary": cd.hans(activity.get("work_summary", "")),
        "work_type": cd.work_type_label(activity.get("work_type")),
        "mapping_status": activity.get("mapping_status", ""),
        "mapping_status_label": cd.mapping_status_label(activity.get("mapping_status")),
        "rules": rules,
        "reason": cd.hans(activity.get("reason", "")),
        "scope": cd.hans(activity.get("suggested_scope", "")),
        "review_texts": [cd.hans(t) for t in review_texts(activity)],
    }


def _record_view(record: dict) -> dict:
    progress = record.get("review_progress") or {}
    return {
        "summary": cd.hans(record.get("work_summary", "")),
        "work_type": cd.work_type_label(record.get("work_type")),
        "mapping_status": record.get("mapping_status", ""),
        "mapping_status_label": cd.mapping_status_label(record.get("mapping_status")),
        "scope": cd.hans(record.get("adopted_scope", "")),
        "extent": cd.extent_label(record.get("adoption_extent")),
        "rules": [cd.hans(r.get("title") or r.get("rule_id", "")) for r in record.get("rules") or []],
        "note": cd.hans(record.get("note", "")),
        "review_status": progress.get("status", ""),
        "review_status_label": cd.review_status_label(progress.get("status")),
        "checked": progress.get("checked", 0), "total": progress.get("total", 0),
    }


def compare(case: Optional[dict], result: dict) -> Optional[dict]:
    desc = cd.describe_case(case)
    if desc is None:
        return None
    checks = list(result.get("checks") or [])
    model = list(result.get("activities") or [])
    alignment = {str(k): [int(j) for j in v] for k, v in (result.get("alignment") or {}).items()}
    specs = (case.get("expected") or {}).get("activities") or []
    analysed = any(c.get("name") == "analysis.valid" and c.get("ok") for c in checks)

    rows = []
    for exp in desc["expected"]["activities"]:
        i = exp["index"]
        spec = specs[i] if i < len(specs) else {}
        found = _judge(checks, exp["found_checks"])
        rows.append({
            "expected": {**exp, "points": [_with_state(p, checks) for p in exp["points"]]},
            "found": found,
            "actual": [_actual_activity(j, model[j], spec) for j in alignment.get(str(i), [])
                       if 0 <= j < len(model)],
        })
    used = {j for js in alignment.values() for j in js}
    extra = [_actual_activity(j, a, None) for j, a in enumerate(model) if j not in used]

    confirm_ran = any(c.get("name") == "confirm.saved" and c.get("ok") for c in checks)
    steps = []
    for step in desc["steps"]:
        judged = _with_state(step, checks)
        if judged["state"] is None:
            judged["status_text"] = ("已执行" if not step.get("graded") else "未判分") \
                if confirm_ran and not result.get("error") else "未执行"
        steps.append(judged)

    return {
        "desc": desc,
        "analysed": analysed,
        "count": _with_state(desc["expected"]["count"], checks),
        "actual_count": len(model),
        "rows": rows, "extra": extra,
        "adopts": [{**a, **_judge(checks, a["checks"])} for a in desc["confirmation"]["adopts"]],
        "after": [_with_state(p, checks) for p in desc["after_confirm"]["points"]],
        "confirm_ran": confirm_ran,
        "records": [_record_view(r) for r in result.get("records") or []],
        "steps": steps,
    }
