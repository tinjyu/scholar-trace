"""Run the annotated cases in tests/cases end to end and grade the results.

Each case goes through the real pipeline: create project -> LLM analysis
(apps.extraction.llm) -> validation -> DraftBatch -> confirmation through
apps.storage.service -> review steps -> export. The outcome is compared with
the case's ``expected`` block and every check is reported.

Usage:

    source ~/.config/scholar_trace/env.sh          # LLM settings (real runs)
    .venv/bin/python scripts/run_cases.py --repeat 3 --concurrency 4
    .venv/bin/python scripts/run_cases.py --mock    # fixed outputs, offline
    .venv/bin/python scripts/run_cases.py --case case03 --case case07

The script uses its own database (``--db``, default ``scholar_trace_c``) and
clears the business tables there before every run. It refuses to run against
the default ``scholar_trace`` database. Reports are written to
``reports/rollout_<timestamp>.md`` and ``.json``.
"""

from __future__ import annotations

import argparse
import itertools
import json
import os
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

ROOT = Path(__file__).resolve().parent.parent
CASES_DIR = ROOT / "tests" / "cases"
MOCK_DIR = ROOT / "tests" / "fixtures" / "rollout"
REPORTS_DIR = ROOT / "reports"
DEFAULT_DB = "scholar_trace_c"
PROTECTED_DBS = {"scholar_trace"}

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


# --- Text matching (pure, no Django) ----------------------------------------

# Cases mix simplified and traditional Chinese while the model answers in the
# language of the request; fold the common characters before substring tests.
_T2S = str.maketrans(
    "邏輯釋懂運測機製強禮誌證書頭聽覺認讓補斷屬減齊態確準規範禁違許允擬稿錄鍵義讀嚴謹慎獨創輔助參劃問題構節紀帶個戶腦據實驗譯譜潤節獻對譯據計寫檢驗實題讀標註範圍說確認採論與為這個們從於後裡發現點樣處應該並將當選擇總結擴數統庫資訊術語識別錄審閱關聯網絡圖頁碼務設評價較複雜類項條權責專業構會議參獻證測試據腳劃長學習師課報告稿譯詞錯誤傳輸讓幫稱歸納摘覽準確單獨屬換據經歷變動斷細節線檔歐處理寫這",
    "逻辑释懂运测机制强礼志证书头听觉认让补断属减齐态确准规范禁违许允拟稿录键义读严谨慎独创辅助参划问题构节纪带个户脑据实验译谱润节献对译据计写检验实题读标注范围说确认采论与为这个们从于后里发现点样处应该并将当选择总结扩数统库资讯术语识别录审阅关联网络图页码务设评价较复杂类项条权责专业构会议参献证测试据脚划长学习师课报告稿译词错误传输让帮称归纳摘览准确单独属换据经历变动断细节线档欧处理写这",
)


def normalize(text: str) -> str:
    return "".join((text or "").translate(_T2S).lower().split())


def contains_any(text: str, keywords) -> list[str]:
    haystack = normalize(text)
    return [k for k in keywords if normalize(k) and normalize(k) in haystack]


def _review_texts(activity: dict) -> list[str]:
    items = []
    for item in activity.get("review_items", []) or []:
        items.append(item["text"] if isinstance(item, dict) else str(item))
    return items


def align_text(activity: dict) -> str:
    """Text searched by ``match_hint``: work_summary, suggested_scope, reason."""
    return " ".join([activity.get("work_summary", ""), activity.get("suggested_scope", ""),
                     activity.get("reason", "")])


def mention_text(activity: dict) -> str:
    """Text searched by ``must_mention``: reason and review item texts."""
    return " ".join([activity.get("reason", ""), *_review_texts(activity)])


def match_score(expected: dict, activity: dict) -> float:
    """Number of distinct hints found; work_type agreement breaks ties only."""
    score = float(len(set(contains_any(align_text(activity), expected.get("match_hint", [])))))
    if score and activity.get("work_type") in expected.get("work_type", []):
        score += 0.1
    return score


def _max_assignment(scores: list[list[float]]) -> list[Optional[int]]:
    """One-to-one assignment maximising the total score (DP over used columns)."""
    n_e = len(scores)
    n_a = len(scores[0]) if scores else 0
    if n_a > 16:  # far beyond realistic sizes; fall back to greedy
        best: list[Optional[int]] = [None] * n_e
        used = set()
        for score, i, j in sorted(((scores[i][j], i, j) for i in range(n_e)
                                   for j in range(n_a)), reverse=True):
            if best[i] is None and j not in used and score > 0:
                best[i] = j
                used.add(j)
        return best

    memo: dict[tuple[int, int], tuple[float, tuple]] = {}

    def solve(i: int, mask: int) -> tuple[float, tuple]:
        if i == n_e:
            return 0.0, ()
        key = (i, mask)
        if key not in memo:
            total, rest = solve(i + 1, mask)
            choice: tuple[float, tuple] = (total, (None, *rest))
            for j in range(n_a):
                if not mask & (1 << j) and scores[i][j] > 0:
                    total, rest = solve(i + 1, mask | (1 << j))
                    if total + scores[i][j] > choice[0]:
                        choice = (total + scores[i][j], (j, *rest))
            memo[key] = choice
        return memo[key]

    return list(solve(0, 0)[1])


def align(expected: list[dict], actual: list[dict]) -> dict[int, list[int]]:
    """Map expected index -> actual indices (tests/cases/README.md「對齊」).

    One-to-one maximum assignment on hint scores; zero-score pairs are not
    matched. Leftover actual activities are attached to the best-scoring
    expected entry that has ``allow_split``.
    """
    scores = [[match_score(e, a) for a in actual] for e in expected]
    mapping: dict[int, list[int]] = {
        i: [j] for i, j in enumerate(_max_assignment(scores)) if j is not None}
    used = {j for js in mapping.values() for j in js}
    for j in range(len(actual)):
        if j in used:
            continue
        candidates = [(scores[i][j], i) for i, e in enumerate(expected)
                      if e.get("allow_split") and i in mapping and scores[i][j] > 0]
        if candidates:
            mapping[max(candidates)[1]].append(j)
    for js in mapping.values():
        js.sort()
    return mapping


# --- Grading -----------------------------------------------------------------


@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""


@dataclass
class Grade:
    checks: list[Check] = field(default_factory=list)

    def add(self, name: str, ok: bool, detail: str = "") -> bool:
        self.checks.append(Check(name, bool(ok), detail))
        return bool(ok)

    @property
    def passed(self) -> bool:
        return all(c.ok for c in self.checks)

    def failures(self) -> list[Check]:
        return [c for c in self.checks if not c.ok]


def _in_range(value: int, spec) -> bool:
    if isinstance(spec, dict):
        return spec.get("min", value) <= value <= spec.get("max", value)
    return value == spec


def _as_list(spec) -> list:
    return list(spec) if isinstance(spec, (list, tuple)) else [spec]


def grade_analysis(case: dict, activities: list[dict], grade: Grade) -> dict[int, list[int]]:
    """Grade extracted activities (plain dicts). Returns the alignment."""
    expected = case["expected"]
    count = expected.get("activity_count")
    if count is not None:
        grade.add("activity_count", _in_range(len(activities), count),
                  f"得到 {len(activities)} 項，期望 {count}")

    mapping = align(expected["activities"], activities)
    for i, exp in enumerate(expected["activities"]):
        label = f"activity[{i}]"
        if i not in mapping:
            hints = "、".join(exp.get("match_hint", [])[:5])
            grade.add(f"{label}.found", False, f"漏項：找不到對應活動（提示詞：{hints}）")
            for name in ("work_type", "mapping_status", "rules"):
                grade.add(f"{label}.{name}", False, "漏項")
            continue
        members = [activities[j] for j in mapping[i]]
        summaries = " / ".join(m.get("work_summary", "") for m in members)
        grade.add(f"{label}.found", True, f"對應實際活動 {mapping[i]}：{summaries}")

        allowed = set(exp.get("required_rule_ids", [])) | set(exp.get("acceptable_rule_ids", []))
        forbidden = set(exp.get("forbidden_rule_ids", []))
        cited_union: set[str] = set()
        any_matched = False
        for m, j in zip(members, mapping[i]):
            tag = f"{label}->{j}"
            grade.add(f"{tag}.work_type", m.get("work_type") in exp.get("work_type", []),
                      f"{m.get('work_type')}，期望 {exp.get('work_type')}")
            grade.add(f"{tag}.mapping_status",
                      m.get("mapping_status") in exp.get("mapping_status", []),
                      f"{m.get('mapping_status')}，期望 {exp.get('mapping_status')}")
            cited = m.get("matched_rule_ids", []) or []
            cited_union.update(cited)
            any_matched = any_matched or m.get("mapping_status") == "matched"
            bad_forbidden = [r for r in cited if r in forbidden]
            bad_other = [r for r in cited if r not in allowed and r not in forbidden]
            grade.add(f"{tag}.forbidden_rules", not bad_forbidden,
                      f"錯引禁止條款 {bad_forbidden}" if bad_forbidden else "")
            grade.add(f"{tag}.wrong_rules", not bad_other,
                      f"錯引（不在 required∪acceptable）{bad_other}" if bad_other else "")

        # README: required rules are only checked when the model said matched.
        if any_matched:
            missing = [r for r in exp.get("required_rule_ids", []) if r not in cited_union]
            grade.add(f"{label}.required_rules", not missing,
                      f"漏引必中條款 {missing}，實際引用 {sorted(cited_union)}" if missing
                      else f"引用 {sorted(cited_union)}")

        text = " ".join(mention_text(m) for m in members)
        for g, group in enumerate(exp.get("must_mention", [])):
            hits = contains_any(text, group)
            grade.add(f"{label}.must_mention[{g}]", bool(hits),
                      f"命中 {hits}" if hits else f"缺少提醒：理由/核查項未提及任一 {group}")

    used = {j for js in mapping.values() for j in js}
    extra = [j for j in range(len(activities)) if j not in used]
    if extra:
        names = "；".join(activities[j].get("work_summary", "") for j in extra)
        grade.add("unaligned_activities", True, f"多拆 {len(extra)} 項（不確認）：{names}")
    return mapping


METRIC_KEYS = ("expected", "found", "missing", "extra", "count_ok", "work_type_ok",
               "mapping_status_ok", "required_total", "required_hit", "wrong_citations",
               "forbidden_citations", "rule_ok")


def analysis_metrics(case: dict, activities: list[dict], mapping: dict[int, list[int]]) -> dict:
    """Per-run counts behind the summary metrics in tests/cases/README.md."""
    expected = case["expected"]
    m = dict.fromkeys(METRIC_KEYS, 0)
    m["expected"] = len(expected["activities"])
    count = expected.get("activity_count")
    m["count_ok"] = int(count is None or _in_range(len(activities), count))
    used = {j for js in mapping.values() for j in js}
    m["extra"] = len([j for j in range(len(activities)) if j not in used])
    for i, exp in enumerate(expected["activities"]):
        if i not in mapping:
            m["missing"] += 1
            continue
        m["found"] += 1
        members = [activities[j] for j in mapping[i]]
        m["work_type_ok"] += all(a.get("work_type") in exp.get("work_type", []) for a in members)
        m["mapping_status_ok"] += all(a.get("mapping_status") in exp.get("mapping_status", [])
                                      for a in members)
        allowed = set(exp.get("required_rule_ids", [])) | set(exp.get("acceptable_rule_ids", []))
        forbidden = set(exp.get("forbidden_rule_ids", []))
        cited = [r for a in members for r in (a.get("matched_rule_ids") or [])]
        wrong = [r for r in cited if r not in allowed]
        m["wrong_citations"] += len(wrong)
        m["forbidden_citations"] += len([r for r in wrong if r in forbidden])
        missing_required = []
        if any(a.get("mapping_status") == "matched" for a in members):
            required = exp.get("required_rule_ids", [])
            missing_required = [r for r in required if r not in cited]
            m["required_total"] += len(required)
            m["required_hit"] += len(required) - len(missing_required)
        m["rule_ok"] += int(not wrong and not missing_required)
    return m


# --- Pipeline (Django) -------------------------------------------------------


Complete = Callable[[list[dict]], str]


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


class Transcript:
    """Ordered steps of one run, replayed as a chat log by the report page.

    Each step is ``{"step", "role", "kind", "content", "data", "ok",
    "check_names", "ts"}`` (tests/cases/README.md「transcript」). Checks added
    to the grade while a step is open belong to that step: ``check_names``
    lists them and ``ok`` is their conjunction (``None`` without checks).
    """

    def __init__(self, grade: "Grade"):
        self.grade = grade
        self.steps: list[dict] = []
        self._open: Optional[tuple[dict, int]] = None

    def add(self, role: str, kind: str, content: str, data: Any = None, *,
            ok: Optional[bool] = None, collect: bool = False) -> dict:
        """Append a step; with ``collect`` it owns the checks graded until the next step."""
        self.close()
        step = {"step": len(self.steps) + 1, "role": role, "kind": kind,
                "content": content, "data": data, "ok": ok, "check_names": [], "ts": _now()}
        self.steps.append(step)
        if collect:
            self._open = (step, len(self.grade.checks))
        return step

    def close(self) -> None:
        if self._open is None:
            return
        step, start = self._open
        self._open = None
        checks = self.grade.checks[start:]
        if not checks:
            return
        names = list(dict.fromkeys(c.name for c in checks))
        step["check_names"] = step["check_names"] + [n for n in names
                                                     if n not in step["check_names"]]
        own = all(c.ok for c in checks)
        step["ok"] = own if step["ok"] is None else (step["ok"] and own)

    def llm_event(self, event: dict) -> None:
        """``on_event`` hook for apps.extraction.llm.analyze."""
        from apps.extraction.validator import AnalysisError, extract_json_object

        kind = event["type"]
        if kind == "message":
            if event["role"] == "system":
                self.add("system", "prompt", event["content"])
            else:
                data = ({"correction": True, "attempt": event["attempt"]}
                        if event.get("correction") else None)
                self.add("user", "request", event["content"], data)
        elif kind == "response":
            try:
                parsed = extract_json_object(event["content"])
            except AnalysisError:
                parsed = None
            self.add("assistant", "response", event["content"], parsed, collect=True)
        elif kind == "validation":
            errors = event.get("errors") or []
            if event["ok"]:
                content = f"第 {event['attempt']} 次输出通过校验"
            else:
                content = f"第 {event['attempt']} 次输出未通过校验：" + "；".join(
                    f"{'.'.join(str(p) for p in e.get('loc', [])) or '(root)'}：{e.get('msg')}"
                    for e in errors)
            self.add("validator", "validation", content,
                     {"attempt": event["attempt"], "ok": event["ok"], "errors": errors},
                     ok=bool(event["ok"]))

    def reopen_last(self, kind: str) -> None:
        """Attach the checks graded next to the latest step of ``kind``."""
        self.close()
        for step in reversed(self.steps):
            if step["kind"] == kind:
                self._open = (step, len(self.grade.checks))
                return


@dataclass
class RunResult:
    case_id: str
    run: int
    passed: bool = False
    checks: list[dict] = field(default_factory=list)
    raw_outputs: list[str] = field(default_factory=list)
    validation_errors: list = field(default_factory=list)
    activities: list[dict] = field(default_factory=list)
    alignment: dict = field(default_factory=dict)
    metrics: dict = field(default_factory=dict)
    records: list[dict] = field(default_factory=list)
    exports: dict = field(default_factory=dict)
    transcript: list[dict] = field(default_factory=list)
    error: str = ""
    seconds: float = 0.0


def _records_by_id(project_id) -> dict[str, Any]:
    from apps.storage import service as storage

    return {str(r.id): r for r in storage.list_records(project_id)}


def _fresh(record_id):
    from apps.storage import service as storage

    return storage.get_record_detail(record_id)


def _status(record) -> str:
    from apps.storage import service as storage

    return storage.review_progress(record)["status"]


def run_case(case: dict, complete: Complete, *, model_name: str = "", run: int = 0) -> RunResult:
    from apps.contracts import Confirmation, ConfirmedActivity, ProjectInput
    from apps.extraction import llm
    from apps.extraction.rules import load_catalog
    from apps.extraction.service import build_draft, store
    from apps.storage import service as storage

    started = time.monotonic()
    result = RunResult(case_id=case["id"], run=run)
    grade = Grade()
    transcript = Transcript(grade)
    result.transcript = transcript.steps
    phase = "response"  # transcript kind for an unexpected exception
    try:
        catalog = load_catalog()
        refs = catalog.refs()
        spec = case["project"]
        project = storage.create_project(ProjectInput(
            name=f"{spec['name']} [{case['id']}#{run}]",
            project_type=spec.get("project_type", "other"),
            description=spec.get("description", ""),
            requirements=spec.get("requirements", ""),
        ))

        # 1. Analysis and validation (llm.analyze retries once on errors).
        outcome = llm.analyze(project, catalog, case["request"], case.get("context", ""),
                              complete=complete, model_name=model_name,
                              on_event=transcript.llm_event)
        result.raw_outputs = outcome.raw_outputs
        result.validation_errors = outcome.errors
        transcript.reopen_last("validation")
        if not grade.add("analysis.valid", outcome.analysis is not None,
                         f"{outcome.attempts} 次嘗試" + (f"，錯誤 {outcome.errors[-1]}"
                                                       if outcome.errors else "")):
            return _finish(result, grade, started, transcript)
        if outcome.attempts > 1:
            grade.add("analysis.first_attempt_valid", True,
                      f"首次輸出未通過校驗，重試後通過：{outcome.errors[0]}")

        draft = store.put(build_draft(project, outcome.analysis, catalog,
                                      agent_name="run_cases", model_name=model_name,
                                      request_text=case["request"]))
        result.activities = [a.model_dump(mode="json", exclude={"rules"}) for a in draft.activities]

        # 2. Grade the extraction.
        transcript.reopen_last("response")
        mapping = grade_analysis(case, result.activities, grade)
        result.alignment = {str(k): v for k, v in mapping.items()}
        result.metrics = analysis_metrics(case, result.activities, mapping)

        # 3. Confirmation.
        conf = case.get("confirmation", {})
        groups: list[list[str]] = []  # adopt entry -> record ids
        choices = []
        for n, entry in enumerate(conf.get("adopt", [])):
            exp_index = entry["activity"]
            ids = [str(draft.activities[j].id) for j in mapping.get(exp_index, [])]
            groups.append(ids)
            for activity_id in ids:
                choices.append(ConfirmedActivity(
                    activity_id=activity_id,
                    adoption_extent=entry.get("adoption_extent", "full"),
                    adopted_scope=entry.get("adopted_scope"),
                    **(entry.get("overrides") or {}),
                ))
        missing = [e["activity"] for e, ids in zip(conf.get("adopt", []), groups) if not ids]
        phase = "confirm"
        transcript.add("sim_user", "confirm",
                       _confirm_text(draft, conf, groups, mapping, missing),
                       _confirm_data(draft, conf, groups, mapping, missing), collect=True)
        if missing:
            grade.add("confirm.adopt", False,
                      f"採用的期望活動 {missing} 漏項，無法確認；後續步驟不執行")
            return _finish(result, grade, started, transcript)
        phase = "records"
        records_step = transcript.add("app", "records", "", None, collect=True)
        try:
            storage.confirm_draft(draft, Confirmation(
                operation_id=draft.operation_id, project_id=project.id, activities=choices,
            ), refs)
            store.mark_confirmed(draft.operation_id, [c.activity_id for c in choices])
            grade.add("confirm.saved", True, f"確認 {len(choices)} 項")
        except storage.ServiceError as exc:
            records_step["content"] = f"入库失败：{exc.message}"
            records_step["data"] = {"error": exc.code, "errors": exc.errors}
            grade.add("confirm.saved", False, f"{exc.message} {exc.errors}")
            return _finish(result, grade, started, transcript)

        # Record indices follow adopt order; split activities take consecutive slots.
        order = [rid for ids in groups for rid in ids]
        records = _records_by_id(project.id)
        summaries = [_record_summary(n, records[rid]) for n, rid in enumerate(order)
                     if rid in records]
        records_step["content"] = f"已入库 {len(records)} 条记录：" + "；".join(
            f"记录 {s['index'] + 1}「{s['work_summary']}」（{s['review_status']}，"
            f"核查项 {s['review_items']} 个）" for s in summaries)
        records_step["data"] = {"record_count": len(records), "records": summaries}
        after = case.get("expected_after_confirm", {})
        if "record_count" in after:
            grade.add("after_confirm.record_count", _in_range(len(records), after["record_count"]),
                      f"{len(records)} 筆，期望 {after['record_count']}")
        rejected_ids = {str(draft.activities[j].id) for idx in conf.get("reject", [])
                        for j in mapping.get(idx, [])}
        unadopted = {str(a.id) for a in draft.activities} - set(order)
        leaked = sorted(unadopted & set(records))
        grade.add("after_confirm.unadopted_not_saved", not leaked,
                  f"未採用的活動入庫了：{leaked}" if leaked else
                  f"拒絕 {len(rejected_ids)} 項、未採用 {len(unadopted)} 項均未入庫")
        if "review_status" in after:
            allowed = _as_list(after["review_status"])
            statuses = {rid: _status(r) for rid, r in records.items()}
            bad = {k: v for k, v in statuses.items() if v not in allowed}
            grade.add("after_confirm.review_status", not bad,
                      f"{sorted(set(statuses.values()))}，期望 {allowed}")
            checked = sum(storage.review_progress(r)["checked"] for r in records.values())
            grade.add("after_confirm.nothing_checked", checked == 0,
                      f"確認後已有 {checked} 項被勾選" if checked else "")
        for n, (entry, ids) in enumerate(zip(conf.get("adopt", []), groups)):
            for rid in ids:
                record = records.get(rid)
                if record is None:
                    grade.add(f"after_confirm.adopt[{n}].saved", False, f"記錄 {rid} 不存在")
                    continue
                ok = (record.adopted_scope == entry.get("adopted_scope", record.adopted_scope)
                      and record.adoption_extent == entry.get("adoption_extent", "full"))
                grade.add(f"after_confirm.adopt[{n}].scope", ok,
                          f"{record.adoption_extent}：{record.adopted_scope}")
        adopt_by_activity = {e["activity"]: n for n, e in enumerate(conf.get("adopt", []))}
        for spec_rec in after.get("records", []):
            n = adopt_by_activity.get(spec_rec["activity"])
            ids = groups[n] if n is not None else []
            label = f"after_confirm.records[activity={spec_rec['activity']}]"
            if not ids:
                grade.add(label, False, "沒有對應記錄")
                continue
            for rid in ids:
                record = records.get(rid)
                if record is None:
                    grade.add(label, False, f"記錄 {rid} 不存在")
                    continue
                rule_ids = [r.rule_id for r in record.rules.all()]
                problems = []
                for key in ("work_type", "mapping_status"):
                    if key in spec_rec and getattr(record, key) != spec_rec[key]:
                        problems.append(f"{key}={getattr(record, key)}，期望 {spec_rec[key]}")
                lacking = [r for r in spec_rec.get("rule_ids_include", []) if r not in rule_ids]
                if lacking:
                    problems.append(f"缺少條款 {lacking}（實際 {rule_ids}）")
                if "rule_count" in spec_rec and len(rule_ids) != spec_rec["rule_count"]:
                    problems.append(f"條款數 {len(rule_ids)}，期望 {spec_rec['rule_count']}")
                grade.add(label, not problems, "；".join(problems))

        # 4. Review steps.
        phase = "review"
        for s, step in enumerate(case.get("review_steps", [])):
            _run_step(s, step, order, project.id, refs, grade, result, transcript)

        result.records = [storage.serialize_record(_fresh(rid))
                          for rid in _records_by_id(project.id)]
        return _finish(result, grade, started, transcript)
    except Exception as exc:  # report and keep going with other cases
        result.error = "".join(traceback.format_exception_only(type(exc), exc)).strip()
        transcript.add("app", phase, f"运行异常：{result.error}", None, collect=True)
        grade.add("runner.exception", False, result.error)
        result.checks.append({"name": "traceback", "ok": False,
                              "detail": traceback.format_exc(limit=6)})
        return _finish(result, grade, started, transcript)


def _pick_items(items: list, which) -> list:
    """``"all"`` or positions; a missing position falls back to the p-th item."""
    if which == "all":
        return list(items)
    by_position = {item.position: item for item in items}
    picked = []
    for p in which:
        if p in by_position:
            picked.append(by_position[p])
        elif 0 <= p < len(items):
            picked.append(items[p])
    return picked


def _confirm_data(draft, conf: dict, groups: list[list[str]], mapping: dict,
                  missing: list[int]) -> dict:
    """Structured confirmation choices; activity indices are 0-based draft positions."""
    index = {str(a.id): j for j, a in enumerate(draft.activities)}
    adopt = []
    for entry, ids in zip(conf.get("adopt", []), groups):
        for rid in ids:
            adopt.append({
                "activity_index": index[rid], "activity_id": rid,
                "expected_activity": entry["activity"],
                "adoption_extent": entry.get("adoption_extent", "full"),
                "adopted_scope": entry.get("adopted_scope"),
                "overrides": entry.get("overrides") or {},
            })
    adopted = {a["activity_index"] for a in adopt}
    rejected = sorted({j for i in conf.get("reject", []) for j in mapping.get(i, [])} - adopted)
    not_adopted = [j for j in range(len(draft.activities)) if j not in adopted]
    return {"adopt": adopt, "reject": rejected, "not_adopted": not_adopted,
            "missing_expected": missing}


def _confirm_text(draft, conf: dict, groups: list[list[str]], mapping: dict,
                  missing: list[int]) -> str:
    from apps.contracts import ADOPTION_EXTENT_LABELS

    data = _confirm_data(draft, conf, groups, mapping, missing)
    if missing:
        return (f"无法确认：要采用的期望活动 {missing} 在分析结果中找不到对应项"
                f"（共 {len(draft.activities)} 项）")
    parts = []
    for a in data["adopt"]:
        extent = ADOPTION_EXTENT_LABELS.get(a["adoption_extent"], a["adoption_extent"])
        detail = extent + (f"，范围『{a['adopted_scope']}』" if a["adopted_scope"] else "")
        if a["overrides"]:
            detail += "，修改 " + "、".join(f"{k}={v}" for k, v in a["overrides"].items())
        parts.append(f"采用第 {a['activity_index'] + 1} 项（{detail}）")
    if data["not_adopted"]:
        parts.append("不采用" + "、".join(f"第 {j + 1} 项" for j in data["not_adopted"]))
    return "，".join(parts) if parts else "不采用任何一项"


def _record_summary(n: int, record) -> dict:
    from apps.storage import service as storage

    progress = storage.review_progress(record)
    return {
        "index": n, "id": str(record.id), "work_summary": record.work_summary,
        "work_type": record.work_type, "mapping_status": record.mapping_status,
        "adoption_extent": record.adoption_extent, "adopted_scope": record.adopted_scope,
        "rule_ids": [r.rule_id for r in record.rules.all()],
        "review_status": progress["status"], "review_items": progress["total"],
        "review_checked": progress["checked"],
    }


def _record_state(order: list[str], rid: str) -> dict:
    from apps.storage import service as storage

    record = _fresh(rid)
    progress = storage.review_progress(record)
    return {"index": order.index(rid) if rid in order else None, "id": rid,
            "version": record.version, "review_status": progress["status"],
            "review_checked": progress["checked"], "review_items": progress["total"]}


def _state_text(states: list[dict]) -> str:
    return "；".join(
        f"记录 {'?' if s['index'] is None else s['index'] + 1}：{s['review_status']}"
        f"（{s['review_checked']}/{s['review_items']}）" for s in states) or "没有记录"


def _step_text(step: dict) -> str:
    """One-line description of a review step as the simulated user's action."""
    def target(index):
        return "所有记录" if index == "all" else f"第 {index + 1} 条记录" \
            if isinstance(index, int) else f"记录 {index}"

    if "export" in step:
        return f"导出项目使用说明（{step['export']}）"
    if "patch_record" in step:
        fields = "，".join(f"{k} 改为「{v}」" for k, v in step.get("fields", {}).items())
        return f"修改{target(step['patch_record'])}：{fields}"
    if "check" in step or "uncheck" in step:
        verb = "勾选" if "check" in step else "取消勾选"
        which = step["check"] if "check" in step else step["uncheck"]
        items = "全部核查项" if which == "all" else "核查项 " + "、".join(
            str(p + 1) for p in which)
        return f"{verb}{target(step.get('record'))}的{items}"
    if "expect_status" in step:
        return f"查看{target(step['record']) if 'record' in step else '全部记录'}的核查状态"
    return f"不支持的操作：{json.dumps(step, ensure_ascii=False)}"


def _run_step(s: int, step: dict, order: list[str], project_id, refs, grade: Grade,
              result: RunResult, transcript: Optional[Transcript] = None) -> None:
    from apps.contracts import RecordPatch, ReviewItemPatch
    from apps.storage import service as storage

    label = f"review_steps[{s}]"
    transcript = transcript or Transcript(grade)
    transcript.add("sim_user", "review", _step_text(step), {"review_step": s, **step})
    reply = transcript.add("app", "export" if "export" in step else "review", "",
                           {"review_step": s}, collect=True)

    def record_id(index) -> str:
        if index is None or not 0 <= index < len(order):
            raise LookupError(f"記錄 {index} 不存在（共 {len(order)} 筆）")
        return order[index]

    try:
        if "export" in step:
            fmt = step["export"]
            text = storage.export_project(project_id, fmt)
            result.exports[f"{s}:{fmt}"] = text
            missing = [t for t in step.get("expect_contains", []) if t not in text]
            reply["content"] = text
            reply["data"].update(format=fmt, expect_contains=step.get("expect_contains", []),
                                 missing=missing)
            grade.add(f"{label}.export_{fmt}", not missing,
                      f"導出內容缺少 {missing}" if missing else "")
        elif "patch_record" in step:
            rid = record_id(step["patch_record"])
            before = _record_state(order, rid)
            storage.update_record(rid, RecordPatch(expected_version=_fresh(rid).version,
                                                   **step["fields"]), refs)
            after = _record_state(order, rid)
            reply["content"] = (f"已更新记录 {after['index'] + 1}（版本 {before['version']} → "
                                f"{after['version']}），核查状态 {before['review_status']} → "
                                f"{after['review_status']}（{after['review_checked']}/"
                                f"{after['review_items']}）")
            reply["data"].update(before=before, after=after, fields=step["fields"])
            if "expect_status" in step:
                _expect_status(label, step["expect_status"], [_fresh(rid)], grade)
            else:
                grade.add(f"{label}.patch", True)
        elif "check" in step or "uncheck" in step:
            checked = "check" in step
            # "record": "all" applies the step to every confirmed record, so
            # cases that allow the model to split an activity stay gradable.
            if step.get("record") == "all":
                if not order:
                    raise LookupError("沒有記錄可勾選")
                rids = list(order)
            else:
                rids = [record_id(step.get("record"))]
            changed, notes = [], []
            for rid in rids:
                items = sorted(_fresh(rid).review_items.all(),
                               key=lambda i: (i.position, str(i.id)))
                if not items:
                    notes.append(f"记录 {order.index(rid) + 1} 没有核查项，跳过")
                    grade.add(f"{label}.skipped", True, "記錄沒有核查項，跳過勾選")
                    continue
                for item in _pick_items(items, step["check"] if checked else step["uncheck"]):
                    storage.update_review_item(rid, item.id, ReviewItemPatch(
                        expected_version=_fresh(rid).version, checked=checked))
                    changed.append({"record_index": order.index(rid), "position": item.position,
                                    "text": item.text, "checked": checked})
            states = [_record_state(order, rid) for rid in rids]
            verb = "勾选" if checked else "取消勾选"
            reply["content"] = "；".join(
                [f"已{verb} {len(changed)} 个核查项", *notes]) + "。当前状态：" + _state_text(states)
            reply["data"].update(items=changed, records=states)
        elif "expect_status" in step:
            if "record" in step:
                rids = [record_id(step["record"])]
                records = [_fresh(rids[0])]
            else:
                records = list(storage.list_records(project_id))
                rids = [str(r.id) for r in records]
            states = [_record_state(order, rid) for rid in rids]
            reply["content"] = "核查状态：" + _state_text(states)
            reply["data"].update(records=states, expect_status=step["expect_status"])
            _expect_status(label, step["expect_status"], records, grade)
        else:
            reply["content"] = "不支持的操作"
            grade.add(f"{label}.unsupported", False, f"不支援的步驟：{step}")
    except LookupError as exc:
        reply["content"] = f"操作失败：{exc}"
        grade.add(label, False, str(exc))
    except storage.ServiceError as exc:
        reply["content"] = f"操作失败：{exc.code}: {exc.message}"
        reply["data"].update(error=exc.code, errors=exc.errors)
        grade.add(label, False, f"{exc.code}: {exc.message} {exc.errors}")
    transcript.close()


def _expect_status(label, expected, records, grade: Grade) -> None:
    """Every record must have the expected status.

    README: when ``in_progress`` is expected after checking one item but the
    record has a single review item, ``completed`` is accepted and noted.
    """
    from apps.storage import service as storage

    allowed = _as_list(expected)
    problems, notes = [], []
    for record in records:
        progress = storage.review_progress(record)
        status = progress["status"]
        if status in allowed:
            continue
        if "in_progress" in allowed and status == "completed" and progress["total"] == 1:
            notes.append(f"記錄只有 1 個核查項，in_progress 改按 completed 判")
            continue
        problems.append(f"{status}（{progress['checked']}/{progress['total']}）")
    if not records:
        problems.append("沒有記錄")
    detail = "；".join(problems) + f"，期望 {expected}" if problems else "；".join(notes)
    grade.add(f"{label}.status", not problems, detail)


def _finish(result: RunResult, grade: Grade, started: float,
            transcript: Optional[Transcript] = None) -> RunResult:
    if transcript is not None:
        transcript.close()  # the open step owns the checks graded last
    result.checks = [asdict(c) for c in grade.checks] + [
        c for c in result.checks if c.get("name") == "traceback"]
    result.passed = grade.passed and not result.error
    result.seconds = round(time.monotonic() - started, 2)
    return result


# --- Model backends ----------------------------------------------------------


def mock_complete(case_id: str) -> Complete:
    path = MOCK_DIR / f"{case_id}.json"
    text = path.read_text(encoding="utf-8")

    def complete(messages):
        return text

    return complete


def llm_complete() -> tuple[Complete, str]:
    from apps.extraction.llm import LLMClient

    client = LLMClient()
    return client.complete, client.model


# --- Database and orchestration ---------------------------------------------


def setup_django(db_name: str) -> None:
    if db_name in PROTECTED_DBS:
        raise SystemExit(f"拒絕使用默認資料庫 {db_name}；請用獨立資料庫。")
    os.environ["POSTGRES_DB"] = db_name
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    import django

    django.setup()
    from django.conf import settings
    from django.core.management import call_command

    actual = settings.DATABASES["default"]["NAME"]
    if actual != db_name or actual in PROTECTED_DBS:
        raise SystemExit(f"資料庫設定不符：{actual}")
    call_command("migrate", verbosity=0)


def clear_business_tables() -> None:
    from django.conf import settings
    from django.db import transaction

    from apps.storage.models import Project, RecordRule, ReviewItem, UsageRecord

    if settings.DATABASES["default"]["NAME"] in PROTECTED_DBS:
        raise SystemExit("拒絕清空默認資料庫")
    with transaction.atomic():
        ReviewItem.objects.all().delete()
        RecordRule.objects.all().delete()
        UsageRecord.objects.all().delete()
        Project.objects.all().delete()


def load_cases(selected: Optional[list[str]] = None, directory: Path = CASES_DIR) -> list[dict]:
    cases = []
    for path in sorted(directory.glob("case*.json")):
        case = json.loads(path.read_text(encoding="utf-8"))
        case.setdefault("id", path.stem)
        if selected and not any(case["id"] == s or path.stem.startswith(s) for s in selected):
            continue
        cases.append(case)
    return cases


def run_all(cases: list[dict], *, repeat: int = 1, mock: bool = False,
            concurrency: int = 1, progress: bool = True) -> list[RunResult]:
    from django.db import connections

    complete: Optional[Complete] = None
    if mock:
        model_name = "mock"
    else:
        complete, model_name = llm_complete()

    def job(case, run):
        try:
            fn = mock_complete(case["id"]) if mock else complete
            result = run_case(case, fn, model_name=model_name, run=run)
        finally:
            connections.close_all()
        if progress:
            mark = "PASS" if result.passed else "FAIL"
            print(f"{case['id']}#{run} {mark} ({result.seconds}s)", flush=True)
        return result

    jobs = [(case, run) for run in range(1, repeat + 1) for case in cases]
    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        results = list(pool.map(lambda args: job(*args), jobs))
    return sorted(results, key=lambda r: (r.case_id, r.run))


# --- Reports -----------------------------------------------------------------


def summarize(results: list[RunResult]) -> dict:
    by_case: dict[str, list[RunResult]] = {}
    for r in results:
        by_case.setdefault(r.case_id, []).append(r)
    totals = dict.fromkeys(METRIC_KEYS, 0)
    for r in results:
        for key in METRIC_KEYS:
            totals[key] += r.metrics.get(key, 0)
    analysed = [r for r in results if r.metrics]
    flow = [c for r in results for c in r.checks
            if c["name"].startswith(("after_confirm", "review_steps", "confirm"))]
    return {
        "runs": len(results),
        "passed": sum(r.passed for r in results),
        "per_case": {cid: {"passed": sum(r.passed for r in rs), "runs": len(rs)}
                     for cid, rs in sorted(by_case.items())},
        "invalid_analysis": len(results) - len(analysed),
        "metrics": totals,
        "flow_checks": {"ok": sum(c["ok"] for c in flow), "total": len(flow)},
    }


def _ratio(ok: int, total: int) -> str:
    return f"{ok}/{total}" + (f"（{ok / total:.0%}）" if total else "")


def render_markdown(results: list[RunResult], meta: dict, cases: list[dict]) -> str:
    summary = summarize(results)
    titles = {c["id"]: c.get("title", "") for c in cases}
    repeat = meta["repeat"]
    lines = [
        f"# ScholarTrace rollout {meta['started_at']}",
        "",
        f"- 模式：{'mock（固定輸出）' if meta['mock'] else '真實模型'}；模型：{meta['model']}",
        f"- 資料庫：{meta['db']}；重複：{repeat}；並發：{meta['concurrency']}",
        f"- 總通過：{summary['passed']}/{summary['runs']}",
        "",
        "## 每個 case",
        "",
        "| case | 標題 | " + " | ".join(f"#{i}" for i in range(1, repeat + 1)) + " | 通過率 |",
        "| --- | --- | " + " | ".join("---" for _ in range(repeat)) + " | --- |",
    ]
    by_case: dict[str, dict[int, RunResult]] = {}
    for r in results:
        by_case.setdefault(r.case_id, {})[r.run] = r
    for cid, runs in sorted(by_case.items()):
        cells = [("PASS" if runs[i].passed else "FAIL") if i in runs else "-"
                 for i in range(1, repeat + 1)]
        stats = summary["per_case"][cid]
        lines.append(f"| {cid} | {titles.get(cid, '')} | " + " | ".join(cells)
                     + f" | {stats['passed']}/{stats['runs']} |")
    m = summary["metrics"]
    analysed = summary["runs"] - summary["invalid_analysis"]
    lines += ["", "## 匯總指標", "", "| 指標 | 數值 |", "| --- | --- |",
              f"| 分析通過校驗的運行 | {_ratio(analysed, summary['runs'])} |",
              f"| 活動數符合 activity_count | {_ratio(m['count_ok'], analysed)} |",
              f"| 期望活動被對齊 | {_ratio(m['found'], m['expected'])} |",
              f"| 漏項 / 多拆 | {m['missing']} / {m['extra']} |",
              f"| work_type 正確（漏項算錯） | {_ratio(m['work_type_ok'], m['expected'])} |",
              f"| mapping_status 正確（漏項算錯） | {_ratio(m['mapping_status_ok'], m['expected'])} |",
              f"| 必中條款命中 | {_ratio(m['required_hit'], m['required_total'])} |",
              f"| 錯引數（其中 forbidden） | {m['wrong_citations']}（{m['forbidden_citations']}） |",
              f"| 條款匹配準確率（無漏引且無錯引 / 已對齊） | {_ratio(m['rule_ok'], m['found'])} |",
              f"| 流程斷言（確認後 + review_steps） | "
              f"{_ratio(summary['flow_checks']['ok'], summary['flow_checks']['total'])} |"]

    lines += ["", "## 失敗原因", ""]
    failures = [r for r in results if not r.passed]
    if not failures:
        lines.append("全部通過。")
    for r in failures:
        lines.append(f"### {r.case_id}#{r.run}")
        lines.append("")
        for c in r.checks:
            if not c["ok"] and c["name"] != "traceback":
                lines.append(f"- `{c['name']}`：{c['detail']}")
        lines.append("")
        for i, a in enumerate(r.activities):
            rules = ",".join(a.get("matched_rule_ids", [])) or "-"
            lines.append(f"  - 實際[{i}] {a['work_type']}/{a['mapping_status']} [{rules}] "
                         f"{a['work_summary']}")
        lines.append("")
    return "\n".join(lines) + "\n"


def redact_secrets(text: str) -> str:
    """Keep the API key and base URL out of reports (including transcripts),
    even if an error message echoes them."""
    for name in ("SCHOLAR_TRACE_LLM_API_KEY", "SCHOLAR_TRACE_LLM_BASE_URL"):
        secret = os.environ.get(name, "").strip()
        for value in (secret, secret.rstrip("/")):
            if len(value) >= 8:
                text = text.replace(value, "***")
    return text


def write_reports(results: list[RunResult], meta: dict, cases: list[dict],
                  directory: Path = REPORTS_DIR) -> tuple[Path, Path]:
    directory.mkdir(parents=True, exist_ok=True)
    stamp = meta["started_at"].replace(":", "").replace("-", "").replace(" ", "_")
    md_path = directory / f"rollout_{stamp}.md"
    json_path = directory / f"rollout_{stamp}.json"
    md_path.write_text(redact_secrets(render_markdown(results, meta, cases)), encoding="utf-8")
    json_path.write_text(redact_secrets(json.dumps({
        "meta": meta, "summary": summarize(results),
        "results": [asdict(r) for r in results],
    }, ensure_ascii=False, indent=2)), encoding="utf-8")
    return md_path, json_path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--case", action="append", help="case id or file prefix; repeatable")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--mock", action="store_true", help="use tests/fixtures/rollout outputs")
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--db", default=DEFAULT_DB)
    parser.add_argument("--reports-dir", default=str(REPORTS_DIR))
    args = parser.parse_args(argv)

    setup_django(args.db)
    cases = load_cases(args.case)
    if not cases:
        print("沒有找到 case", file=sys.stderr)
        return 2
    clear_business_tables()
    started = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    model = "mock" if args.mock else os.environ.get("SCHOLAR_TRACE_LLM_MODEL", "")
    results = run_all(cases, repeat=args.repeat, mock=args.mock, concurrency=args.concurrency)
    meta = {"started_at": started, "mock": args.mock, "model": model, "db": args.db,
            "repeat": args.repeat, "concurrency": args.concurrency,
            "cases": [c["id"] for c in cases]}
    md_path, json_path = write_reports(results, meta, cases, Path(args.reports_dir))
    summary = summarize(results)
    print(f"通過 {summary['passed']}/{summary['runs']}；報告：{md_path}，{json_path}")
    return 0 if summary["passed"] == summary["runs"] else 1


if __name__ == "__main__":
    sys.exit(main())
