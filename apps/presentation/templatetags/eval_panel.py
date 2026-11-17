"""Display helpers for the evaluation panel templates."""

from __future__ import annotations

from datetime import datetime

from django import template

from .. import evals

register = template.Library()


@register.filter
def get_item(mapping, key):
    try:
        return mapping.get(key, "")
    except AttributeError:
        return ""


@register.simple_tag
def progress_grid(job) -> dict:
    """Case × run grid for the progress page; finished cells carry PASS/FAIL."""
    done = {(r["case_id"], int(r["run"])): r for r in job.get("results", [])}
    titles = {c["id"]: c.get("title", "") for c in evals.load_cases()}
    runs = list(range(1, int(job.get("repeat") or 1) + 1))
    rows = []
    for cid in job.get("cases", []):
        cells = []
        for i in runs:
            r = done.get((cid, i))
            cells.append({"run": i, "passed": None if r is None else bool(r["passed"])})
        rows.append({"case_id": cid, "title": titles.get(cid, ""), "cells": cells})
    total = int(job.get("total") or 0)
    pct = int(job.get("done", 0)) * 100 / total if total else 0
    try:
        elapsed = max(0, int((datetime.now() - datetime.strptime(job.get("started_at", ""), "%Y-%m-%d %H:%M:%S")).total_seconds()))
    except (TypeError, ValueError):
        elapsed = 0
    return {"rows": rows, "runs": runs, "width": f"{pct:.1f}", "pct": round(pct), "elapsed": elapsed,
            "failed": int(job.get("done", 0)) - int(job.get("passed", 0)),
            "results": list(reversed(job.get("results", [])))}
