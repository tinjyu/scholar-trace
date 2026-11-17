"""Read-only access to rollout reports (reports/*.json) and the annotated cases.

Report names are validated against a strict whitelist before any file is
opened, so request parameters can never escape the reports directory.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Optional

from django.conf import settings

REPORT_NAME = re.compile(r"^rollout_\d{8}_\d{6}$")
CASE_ID = re.compile(r"^case\d{2}$")
SECRET_ENV = ("SCHOLAR_TRACE_LLM_API_KEY",)


def reports_dir() -> Path:
    return Path(getattr(settings, "SCHOLAR_TRACE_REPORTS_DIR", settings.BASE_DIR / "reports"))


def cases_dir() -> Path:
    return Path(getattr(settings, "SCHOLAR_TRACE_CASES_DIR", settings.BASE_DIR / "tests" / "cases"))


def redact(text: str) -> str:
    """Remove the configured API key from text read from or written to reports."""
    for name in SECRET_ENV:
        secret = os.environ.get(name, "").strip()
        if len(secret) >= 8:
            text = text.replace(secret, "***")
    return text


def valid_report_name(name: str) -> bool:
    return bool(name) and bool(REPORT_NAME.match(name))


def report_path(name: str) -> Optional[Path]:
    if not valid_report_name(name):
        return None
    path = reports_dir() / f"{name}.json"
    return path if path.is_file() else None


_report_cache: dict[str, tuple[tuple, Optional[dict]]] = {}


def load_report(name: str) -> Optional[dict]:
    """Parsed report, cached by file mtime/size (and the secret used for redaction).

    Callers must treat the result as read-only.
    """
    path = report_path(name)
    if path is None:
        return None
    try:
        stat = path.stat()
    except OSError:
        return None
    key = (stat.st_mtime_ns, stat.st_size, tuple(os.environ.get(n, "") for n in SECRET_ENV))
    cached = _report_cache.get(str(path))
    if cached and cached[0] == key:
        return cached[1]
    try:
        data = json.loads(redact(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        data = None
    data = data if isinstance(data, dict) else None
    _report_cache[str(path)] = (key, data)
    return data


def report_names() -> list[str]:
    directory = reports_dir()
    if not directory.is_dir():
        return []
    names = [p.stem for p in directory.glob("rollout_*.json") if valid_report_name(p.stem)]
    return sorted(names, reverse=True)  # the timestamp in the name sorts by time


def _ratio(ok: int, total: int) -> str:
    return f"{ok}/{total}" + (f"（{ok / total:.0%}）" if total else "")


def matrix(report: dict) -> dict:
    """Case rows x run columns of PASS/FAIL cells."""
    meta = report.get("meta", {})
    repeat = int(meta.get("repeat") or 1)
    by_case: dict[str, dict[int, dict]] = {}
    for r in report.get("results", []):
        by_case.setdefault(r.get("case_id", "?"), {})[int(r.get("run", 0))] = r
    case_ids = list(meta.get("cases") or sorted(by_case))
    rows = []
    for cid in case_ids:
        runs = by_case.get(cid, {})
        cells = [{"run": i, "passed": runs[i].get("passed") if i in runs else None}
                 for i in range(1, repeat + 1)]
        rows.append({"case_id": cid, "cells": cells,
                     "passed": sum(1 for c in cells if c["passed"]), "runs": len(runs)})
    return {"runs": list(range(1, repeat + 1)), "rows": rows}


def summary_row(name: str, report: dict) -> dict:
    meta = report.get("meta", {})
    summary = report.get("summary", {})
    return {
        "name": name,
        "started_at": meta.get("started_at", ""),
        "mock": bool(meta.get("mock")),
        "model": meta.get("model", ""),
        "repeat": meta.get("repeat", ""),
        "concurrency": meta.get("concurrency", ""),
        "passed": summary.get("passed", 0),
        "runs": summary.get("runs", 0),
        "matrix": matrix(report),
    }


def list_reports() -> list[dict]:
    rows = []
    for name in report_names():
        report = load_report(name)
        if report is None:
            rows.append({"name": name, "broken": True})
        else:
            rows.append(summary_row(name, report))
    return rows


def metric_rows(summary: dict) -> list[tuple[str, str]]:
    """Same metrics as the Markdown report of scripts/run_cases.py."""
    m = summary.get("metrics", {})
    get = lambda key: int(m.get(key, 0))  # noqa: E731
    runs = int(summary.get("runs", 0))
    analysed = runs - int(summary.get("invalid_analysis", 0))
    flow = summary.get("flow_checks", {})
    return [
        ("总通过", _ratio(int(summary.get("passed", 0)), runs)),
        ("分析通过校验的运行", _ratio(analysed, runs)),
        ("活动数符合 activity_count", _ratio(get("count_ok"), analysed)),
        ("期望活动被对齐", _ratio(get("found"), get("expected"))),
        ("漏项 / 多拆", f"{get('missing')} / {get('extra')}"),
        ("work_type 正确（漏项算错）", _ratio(get("work_type_ok"), get("expected"))),
        ("mapping_status 正确（漏项算错）", _ratio(get("mapping_status_ok"), get("expected"))),
        ("必中条款命中", _ratio(get("required_hit"), get("required_total"))),
        ("错引数（其中 forbidden）", f"{get('wrong_citations')}（{get('forbidden_citations')}）"),
        ("条款匹配准确率（无漏引且无错引 / 已对齐）", _ratio(get("rule_ok"), get("found"))),
        ("流程断言（确认后 + review_steps）",
         _ratio(int(flow.get("ok", 0)), int(flow.get("total", 0)))),
    ]


def sorted_checks(result: dict) -> list[dict]:
    """Failed checks first, original order otherwise."""
    checks = list(result.get("checks", []))
    return [c for c in checks if not c.get("ok")] + [c for c in checks if c.get("ok")]


def find_result(report: dict, case_id: str, run: int) -> Optional[dict]:
    for r in report.get("results", []):
        if r.get("case_id") == case_id and int(r.get("run", 0)) == run:
            return r
    return None


def _pretty_json(text: str) -> str:
    try:
        return json.dumps(json.loads(text), ensure_ascii=False, indent=2)
    except (TypeError, ValueError):
        return text


def raw_outputs(result: dict) -> list[str]:
    return [_pretty_json(t) for t in result.get("raw_outputs", [])]


def review_texts(activity: dict) -> list[str]:
    return [i["text"] if isinstance(i, dict) else str(i) for i in activity.get("review_items") or []]


def activity_views(result: dict) -> list[dict]:
    aligned_to: dict[int, str] = {}
    for exp_index, actual in (result.get("alignment") or {}).items():
        for j in actual:
            aligned_to[int(j)] = exp_index
    views = []
    for j, a in enumerate(result.get("activities", [])):
        views.append({**a, "index": j, "review_texts": review_texts(a),
                      "aligned_to": aligned_to.get(j)})
    return views


# --- History across reports ------------------------------------------------------


def readable_reports() -> list[tuple[str, dict]]:
    """(name, report) for every readable report, newest first."""
    out = []
    for name in report_names():
        report = load_report(name)
        if report is not None:
            out.append((name, report))
    return out


def results_by_case(report: dict) -> dict[str, list[dict]]:
    by_case: dict[str, list[dict]] = {}
    for r in report.get("results", []):
        by_case.setdefault(str(r.get("case_id")), []).append(r)
    for runs in by_case.values():
        runs.sort(key=lambda r: int(r.get("run", 0)))
    return by_case


def case_outcome(runs: list[dict]) -> dict:
    """Pass count of one case in one report; ``focus`` is the first failed run, else run 1."""
    passed = sum(1 for r in runs if r.get("passed"))
    focus = next((r for r in runs if not r.get("passed")), runs[0] if runs else None)
    return {"passed": passed, "total": len(runs), "ok": bool(runs) and passed == len(runs),
            "focus": focus, "focus_run": int(focus.get("run", 0)) if focus else 0}


def report_info(name: str, report: dict) -> dict:
    meta = report.get("meta", {})
    summary = report.get("summary", {})
    return {"name": name, "started_at": meta.get("started_at", "") or name,
            "model": meta.get("model", ""), "mock": bool(meta.get("mock")),
            "passed": int(summary.get("passed", 0)), "runs": int(summary.get("runs", 0)),
            "repeat": meta.get("repeat", ""), "concurrency": meta.get("concurrency", "")}


# --- Cases ---------------------------------------------------------------------


def load_cases() -> list[dict]:
    cases = []
    for path in sorted(cases_dir().glob("case*.json")):
        try:
            case = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        case.setdefault("id", path.stem.split("_")[0])
        cases.append(case)
    return cases


def cases_by_id() -> dict[str, dict]:
    return {c["id"]: c for c in load_cases()}


def case_view(case: Optional[dict]) -> Optional[dict]:
    if case is None:
        return None
    return {**case, "expected_json": json.dumps(
        {k: case.get(k) for k in ("expected", "confirmation", "expected_after_confirm",
                                  "review_steps") if k in case},
        ensure_ascii=False, indent=2)}


def pretty(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2)
