"""Evaluation panel: browse rollout reports and the annotated cases."""

from __future__ import annotations

from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_http_methods

from . import eval_runner, evals


def _int(value, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def evals_page(request, errors=None, form=None):
    cases = evals.load_cases()
    llm_problem = eval_runner.llm_problem()
    if form is None:
        form = {"cases": [c["id"] for c in cases], "repeat": 1, "concurrency": 4,
                "mock": bool(llm_problem)}
    return render(request, "presentation/evals.html", {
        "reports": evals.list_reports(),
        "cases": cases,
        "case_titles": {c["id"]: c.get("title", "") for c in cases},
        "llm_problem": llm_problem, "job": eval_runner.status(), "form": form,
        "errors": errors or [], "max_repeat": eval_runner.MAX_REPEAT,
        "max_concurrency": eval_runner.MAX_CONCURRENCY,
    })


@require_http_methods(["GET", "POST"])
def run_page(request):
    """GET: progress of the current/last evaluation. POST: start a new one."""
    if request.method == "POST":
        form = {"cases": request.POST.getlist("cases"),
                "repeat": _int(request.POST.get("repeat"), 0),
                "concurrency": _int(request.POST.get("concurrency"), 0),
                "mock": request.POST.get("mode") == "mock"}
        try:
            eval_runner.start(form["cases"], form["repeat"], form["mock"], form["concurrency"])
        except eval_runner.EvalError as exc:
            response = evals_page(request, errors=[str(exc)], form=form)
            response.status_code = 400
            return response
        return redirect("ui-eval-progress")
    return render(request, "presentation/eval_progress.html", {"job": eval_runner.status()})


@require_GET
def run_status(request):
    return JsonResponse({"job": eval_runner.status()})


def _report_or_404(name: str) -> dict:
    report = evals.load_report(name)
    if report is None:
        raise Http404("报告不存在")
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


def result_page(request, name, case_id, run):
    report = _report_or_404(name)
    if not evals.CASE_ID.match(case_id):
        raise Http404("case 不存在")
    result = evals.find_result(report, case_id, run)
    if result is None:
        raise Http404("运行不存在")
    checks = evals.sorted_checks(result)
    return render(request, "presentation/eval_run.html", {
        "name": name, "meta": report.get("meta", {}), "result": result,
        "case": evals.case_view(evals.cases_by_id().get(case_id)),
        "checks": checks, "failed_count": sum(1 for c in checks if not c.get("ok")),
        "passed_count": sum(1 for c in checks if c.get("ok")),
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
