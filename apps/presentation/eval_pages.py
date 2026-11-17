"""Evaluation panel: browse rollout reports and the annotated cases."""

from __future__ import annotations

from django.http import Http404
from django.shortcuts import render

from . import evals


def evals_page(request):
    return render(request, "presentation/evals.html", {
        "reports": evals.list_reports(),
        "case_titles": {c["id"]: c.get("title", "") for c in evals.load_cases()},
    })


def _report_or_404(name: str) -> dict:
    report = evals.load_report(name)
    if report is None:
        raise Http404("報告不存在")
    return report


def report_page(request, name):
    report = _report_or_404(name)
    cases = evals.cases_by_id()
    runs = []
    for r in sorted(report.get("results", []), key=lambda r: (r.get("case_id", ""), r.get("run", 0))):
        runs.append({
            "case_id": r.get("case_id"), "run": r.get("run"), "passed": r.get("passed"),
            "seconds": r.get("seconds"), "error": r.get("error", ""),
            "title": cases.get(r.get("case_id"), {}).get("title", ""),
            "failures": [c for c in r.get("checks", []) if not c.get("ok")],
            "check_count": len(r.get("checks", [])),
        })
    return render(request, "presentation/eval_report.html", {
        "name": name, "meta": report.get("meta", {}), "row": evals.summary_row(name, report),
        "metrics": evals.metric_rows(report.get("summary", {})), "runs": runs,
        "case_titles": {cid: c.get("title", "") for cid, c in cases.items()},
    })


def run_page(request, name, case_id, run):
    report = _report_or_404(name)
    if not evals.CASE_ID.match(case_id):
        raise Http404("case 不存在")
    result = evals.find_result(report, case_id, run)
    if result is None:
        raise Http404("運行不存在")
    checks = evals.sorted_checks(result)
    return render(request, "presentation/eval_run.html", {
        "name": name, "meta": report.get("meta", {}), "result": result,
        "case": evals.case_view(evals.cases_by_id().get(case_id)),
        "checks": checks, "failed_count": sum(1 for c in checks if not c.get("ok")),
        "raw_outputs": evals.raw_outputs(result),
        "activities": evals.activity_views(result),
        "validation_errors": evals.pretty(result.get("validation_errors") or []),
        "records": result.get("records", []),
        "exports": sorted((result.get("exports") or {}).items()),
    })


def cases_page(request):
    return render(request, "presentation/eval_cases.html", {
        "cases": [evals.case_view(c) for c in evals.load_cases()],
    })
