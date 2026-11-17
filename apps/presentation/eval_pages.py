"""Evaluation panel: browse rollout reports and the annotated cases."""

from __future__ import annotations

from typing import Optional

from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_http_methods

from . import eval_runner, eval_story, evals
from .case_describe import describe_case


def _int(value, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


TREND_LENGTH = 10


def _case_index() -> tuple[list[dict], dict[str, dict], dict[str, dict]]:
    cases = evals.load_cases()
    descs = {c["id"]: describe_case(c) for c in cases}
    return cases, {c["id"]: c for c in cases}, descs


def _headline(reports: list[tuple[str, dict]]) -> Optional[tuple[str, dict]]:
    """Newest real-model report, else the newest report."""
    return next(((n, r) for n, r in reports if not r.get("meta", {}).get("mock")),
                reports[0] if reports else None)


def _previous(reports: list[tuple[str, dict]], name: str) -> Optional[tuple[str, dict]]:
    """The next older report of the same mode (real model / mock) that covers the same cases."""
    names = [n for n, _ in reports]
    if name not in names:
        return None
    report = dict(reports)[name]
    mock = bool(report.get("meta", {}).get("mock"))
    cases = set(evals.results_by_case(report))
    return next(((n, r) for n, r in reports[names.index(name) + 1:]
                 if bool(r.get("meta", {}).get("mock")) == mock
                 and cases <= set(evals.results_by_case(r))), None)


def _delta(report: dict, previous: Optional[dict], descs: dict) -> Optional[dict]:
    """Pass-count change and which cases newly failed / got fixed."""
    if previous is None:
        return None
    now, before = evals.results_by_case(report), evals.results_by_case(previous)
    titles = {cid: (d or {}).get("title", cid) for cid, d in descs.items()}
    new_fail, fixed = [], []
    for cid in now:
        if cid not in before:
            continue
        a, b = evals.case_outcome(now[cid]), evals.case_outcome(before[cid])
        if b["ok"] and not a["ok"]:
            new_fail.append({"id": cid, "title": titles.get(cid, cid)})
        elif a["ok"] and not b["ok"]:
            fixed.append({"id": cid, "title": titles.get(cid, cid)})
    info, prev = evals.report_info("", report), evals.report_info("", previous)
    same_size = info["runs"] == prev["runs"]
    diff = info["passed"] - prev["passed"]
    rate = (round(info["passed"] * 100 / info["runs"]) if info["runs"] else 0) - \
        (round(prev["passed"] * 100 / prev["runs"]) if prev["runs"] else 0)
    return {"diff": diff if same_size else None, "rate_diff": None if same_size else rate,
            "new_fail": new_fail, "fixed": fixed, "previous": prev["started_at"]}


def _case_rows(reports, cases, descs) -> list[dict]:
    real = [(n, r) for n, r in reports if not r.get("meta", {}).get("mock")]
    rows = []
    for case in cases:
        cid = case["id"]
        pool = [(n, r) for n, r in real if cid in evals.results_by_case(r)] or \
            [(n, r) for n, r in reports if cid in evals.results_by_case(r)]
        trend = []
        for n, r in reversed(pool[:TREND_LENGTH]):
            o = evals.case_outcome(evals.results_by_case(r)[cid])
            trend.append({"name": n, "started_at": r.get("meta", {}).get("started_at", n),
                          "passed": o["passed"], "total": o["total"], "run": o["focus_run"],
                          "state": "pass" if o["ok"] else ("partial" if o["passed"] else "fail")})
        latest = None
        if pool:
            n, r = pool[0]
            o = evals.case_outcome(evals.results_by_case(r)[cid])
            latest = {**o, "name": n, "info": evals.report_info(n, r),
                      "reason": "" if o["ok"] else eval_story.first_failure(o["focus"], descs[cid])}
        rows.append({"id": cid, "desc": descs[cid], "latest": latest, "trend": trend})
    return rows


def _history_rows(reports, descs) -> list[dict]:
    rows = []
    for n, r in reports:
        prev = _previous(reports, n)
        rows.append({**evals.report_info(n, r), "delta": _delta(r, prev[1] if prev else None, descs)})
    return rows


def evals_page(request, errors=None, form=None):
    cases, _, descs = _case_index()
    llm_problem = eval_runner.llm_problem()
    if form is None:
        form = {"cases": [c["id"] for c in cases], "repeat": 1, "concurrency": 4,
                "mock": bool(llm_problem)}
    reports = evals.readable_reports()
    head = _headline(reports)
    overview = None
    if head:
        prev = _previous(reports, head[0])
        overview = {**evals.report_info(*head), "delta": _delta(head[1], prev[1] if prev else None, descs)}
    tab = "history" if request.GET.get("tab") == "history" else "cases"
    broken = [n for n in evals.report_names() if n not in dict(reports)]
    return render(request, "presentation/evals.html", {
        "tab": tab, "overview": overview,
        "case_rows": _case_rows(reports, cases, descs),
        "history": _history_rows(reports, descs), "broken_reports": broken,
        "cases": [{**c, "short": descs[c["id"]]["title"]} for c in cases],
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
    cases, by_id, descs = _case_index()
    reports = evals.readable_reports()
    prev = _previous(reports, name)
    rows = []
    for cid, runs in sorted(evals.results_by_case(report).items()):
        o = evals.case_outcome(runs)
        desc = descs.get(cid)
        rows.append({
            "id": cid, "title": desc["title"] if desc else cid, **o,
            "runs": [{"run": int(r.get("run", 0)), "passed": bool(r.get("passed")),
                      "seconds": r.get("seconds")} for r in runs],
            "reason": "" if o["ok"] else eval_story.first_failure(o["focus"], desc),
        })
    rows.sort(key=lambda r: (r["ok"], r["id"]))
    return render(request, "presentation/eval_report.html", {
        "name": name, "info": evals.report_info(name, report), "meta": report.get("meta", {}),
        "delta": _delta(report, prev[1] if prev else None, descs), "previous": prev[0] if prev else None,
        "rows": rows, "metrics": evals.metric_rows(report.get("summary", {})),
    })


def _trace_context(name: str, report: dict, result: dict, case: Optional[dict]) -> dict:
    desc = describe_case(case)
    turns = eval_story.transcript(case, result)
    checks = evals.sorted_checks(result)
    failed = [c for c in checks if not c.get("ok")]
    return {
        "name": name, "info": evals.report_info(name, report), "meta": report.get("meta", {}),
        "result": result, "case": case, "desc": desc, "turns": turns,
        "first_fail": eval_story.first_failed_turn(turns),
        "failures": eval_story.failures(result, desc),
        "checks": checks, "failed_count": len(failed), "passed_count": len(checks) - len(failed),
        "raw_outputs": evals.raw_outputs(result),
        "activities": evals.activity_views(result),
        "records": result.get("records", []),
        "exports": sorted((result.get("exports") or {}).items()),
        "check_labels": {c.get("name"): eval_story.explain(c, desc) for c in failed},
    }


def trace_page(request, name, case_id, run):
    report = _report_or_404(name)
    if not evals.CASE_ID.match(case_id):
        raise Http404("测例不存在")
    result = evals.find_result(report, case_id, run)
    if result is None:
        raise Http404("运行不存在")
    context = _trace_context(name, report, result, evals.cases_by_id().get(case_id))
    context["share_url"] = request.build_absolute_uri()
    return render(request, "presentation/eval_run.html", context)


def result_page(request, name, case_id, run):
    """Old run URL (/ui/evals/reports/<name>/<case>/<n>/)."""
    report = _report_or_404(name)
    if not evals.CASE_ID.match(case_id) or evals.find_result(report, case_id, run) is None:
        raise Http404("运行不存在")
    return redirect("ui-eval-run", name=name, case_id=case_id, run=run, permanent=True)


def cases_page(request):
    """Old case list; the cases now live on the evaluation home page."""
    return redirect("ui-evals", permanent=True)


def case_page(request, case_id):
    if not evals.CASE_ID.match(case_id):
        raise Http404("测例不存在")
    case = evals.cases_by_id().get(case_id)
    if case is None:
        raise Http404("测例不存在")
    desc = describe_case(case)
    runs = []
    for n, r in evals.readable_reports():
        for result in evals.results_by_case(r).get(case_id, []):
            runs.append({"name": n, "run": int(result.get("run", 0)), "result": result,
                         "info": evals.report_info(n, r), "passed": bool(result.get("passed")),
                         "seconds": result.get("seconds"),
                         "reason": "" if result.get("passed") else eval_story.first_failure(result, desc)})
    selected = None
    want = request.GET.get("run", "")
    if want:
        selected = next((x for x in runs if f"{x['name']}.{x['run']}" == want), None)
    if selected is None and runs:
        selected = next((x for x in runs if not x["info"]["mock"]), runs[0])
    context = {"case": case, "desc": desc, "runs": runs, "selected": selected,
               "case_json": evals.pretty(case)}
    if selected:
        report = evals.load_report(selected["name"])
        context["trace"] = _trace_context(selected["name"], report, selected["result"], case)
    return render(request, "presentation/eval_case.html", context)
