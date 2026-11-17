"""Display helpers for the evaluation panel templates.

The views pass formatted metric strings; the dashboard also needs the raw
counts (for progress bars and stat cards) and, per matrix cell, the failed
checks (shown on hover). Both are derived here from the whitelisted report.
"""

from __future__ import annotations

from datetime import datetime

from django import template

from .. import evals

register = template.Library()


def _ratio(label: str, ok: int, total: int, icon: str = "", foot: str = "") -> dict:
    pct = round(ok * 100 / total) if total else None
    return {"label": label, "ok": ok, "total": total, "pct": pct, "icon": icon, "foot": foot,
            "width": f"{ok * 100 / total:.1f}" if total else "0",
            "status": "completed" if total and ok == total else ("in_progress" if total else "")}


def _fail_text(check: dict) -> str:
    detail = str(check.get("detail") or "")
    first = detail.splitlines()[0] if detail else ""
    if len(first) > 220:
        first = first[:220] + "…"
    return f"{check.get('name')}: {first}" if first else str(check.get("name"))


@register.simple_tag
def eval_dashboard(name: str) -> dict:
    """Stats, metric bars and a matrix whose cells carry their failure reasons."""
    report = evals.load_report(name) or {}
    meta = report.get("meta", {})
    summary = report.get("summary", {})
    m = {k: int(v or 0) for k, v in (summary.get("metrics") or {}).items()}
    runs = int(summary.get("runs", 0))
    passed = int(summary.get("passed", 0))
    analysed = runs - int(summary.get("invalid_analysis", 0))
    flow = summary.get("flow_checks", {})
    expected, found = m.get("expected", 0), m.get("found", 0)

    status_miss = expected - m.get("mapping_status_ok", 0)
    stats = [
        _ratio("总通过", passed, runs, "check-circle", f"{runs - passed} 次失败" if runs - passed else "全部通过"),
        _ratio("分析通过校验", analysed, runs, "shield", f"{analysed} / {runs} 次运行"),
        _ratio("条款匹配准确率", m.get("rule_ok", 0), found, "layers",
               f"{m.get('rule_ok', 0)} / {found} 已对齐活动"),
        _ratio("匹配状态正确", m.get("mapping_status_ok", 0), expected, "alert",
               f"{m.get('mapping_status_ok', 0)} / {expected}" + (f"，{status_miss} 次误判" if status_miss else "")),
    ]
    bars = [
        _ratio("活动数符合 activity_count", m.get("count_ok", 0), analysed),
        _ratio("期望活动被对齐", found, expected),
        _ratio("work_type 正确", m.get("work_type_ok", 0), expected),
        _ratio("mapping_status 正确", m.get("mapping_status_ok", 0), expected),
        _ratio("必中条款命中", m.get("required_hit", 0), m.get("required_total", 0)),
        _ratio("流程断言", int(flow.get("ok", 0)), int(flow.get("total", 0))),
    ]
    counts = {"missing": m.get("missing", 0), "extra": m.get("extra", 0),
              "wrong": m.get("wrong_citations", 0), "forbidden": m.get("forbidden_citations", 0)}

    by_key = {(r.get("case_id"), int(r.get("run", 0))): r for r in report.get("results", [])}
    titles = {c["id"]: c.get("title", "") for c in evals.load_cases()}
    repeat = int(meta.get("repeat") or 1)
    rows = []
    for cid in list(meta.get("cases") or sorted({k[0] for k in by_key})):
        cells, ok, done = [], 0, 0
        for i in range(1, repeat + 1):
            r = by_key.get((cid, i))
            if r is None:
                cells.append({"run": i, "passed": None})
                continue
            done += 1
            ok += bool(r.get("passed"))
            failures = [_fail_text(c) for c in r.get("checks", []) if not c.get("ok")]
            if r.get("error") and not failures:
                failures = [str(r["error"]).splitlines()[-1][:220]]
            cells.append({"run": i, "passed": bool(r.get("passed")), "seconds": r.get("seconds"),
                          "checks": len(r.get("checks", [])), "failures": failures})
        rows.append({"case_id": cid, "title": titles.get(cid, ""), "cells": cells, "passed": ok,
                     "runs": done, "width": f"{ok * 100 / done:.1f}" if done else "0",
                     "status": "completed" if done and ok == done else "in_progress"})
    seconds = [float(r.get("seconds") or 0) for r in report.get("results", [])]
    return {"stats": stats, "bars": bars, "counts": counts, "rows": rows,
            "runs": list(range(1, repeat + 1)),
            "avg_seconds": f"{sum(seconds) / len(seconds):.1f}" if seconds else "-"}


@register.simple_tag
def headline_report(reports):
    """Newest readable real-model report, else the newest readable one."""
    readable = [r for r in reports if not r.get("broken")]
    return next((r for r in readable if not r.get("mock")), readable[0] if readable else None)


@register.filter
def percent(ok, total):
    try:
        return f"{int(ok) * 100 / int(total):.1f}" if int(total) else "0"
    except (TypeError, ValueError):
        return "0"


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
