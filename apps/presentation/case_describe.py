"""Plain-language (Simplified Chinese) description of an evaluation case.

``describe_case`` turns a case spec from ``tests/cases/*.json`` into structured
text for the evaluation pages: what goes in (项目、请求、背景) and what is
expected to come out (拆分、类别、条款、确认、入库、核查步骤). The grading rules are
documented in ``tests/cases/README.md``; every documented field is handled here,
unknown fields fall back to a readable "名称：值" line.

Each expected point also carries the names of the grading checks
(``scripts/run_cases.py``) that decide it, so the run page can mark it ✓/✗.

Case files are partly written in Traditional Chinese; every displayed string is
converted with the same OpenCC ``t2s`` converter the page middleware uses.
"""

from __future__ import annotations

import re
from typing import Any, Optional

from apps.contracts import ADOPTION_EXTENT_LABELS, MAPPING_STATUS_LABELS, WORK_TYPE_LABELS

from .script_middleware import converter

PROJECT_TYPE_LABELS = {"coursework": "大作业", "paper": "论文", "thesis": "学位论文", "other": "其他"}
REVIEW_STATUS = {"not_configured": "无核查项", "pending": "待核查", "in_progress": "核查中",
                 "completed": "已完成"}
FIELD_LABELS = {
    "note": "备注", "adopted_scope": "采用范围", "adoption_extent": "采用程度",
    "work_summary": "工作摘要", "work_type": "类别", "mapping_status": "匹配状态",
    "reason": "理由", "matched_rule_ids": "引用条款", "rule_ids": "引用条款",
    "description": "说明", "requirements": "课程或导师要求", "name": "名称",
    "project_type": "项目类别",
}
EXPORT_LABELS = {"markdown": "Markdown", "json": "JSON"}
# Fields edited without resetting the review checklist (tests/cases/README.md).
NON_RESETTING_FIELDS = {"note"}

KNOWN_TOP = {"id", "title", "description", "project", "request", "context", "expected",
             "confirmation", "expected_after_confirm", "review_steps"}
KNOWN_PROJECT = {"name", "project_type", "requirements", "description"}
KNOWN_EXPECTED = {"activity_count", "activities"}
KNOWN_ACTIVITY = {"match_hint", "work_type", "mapping_status", "required_rule_ids",
                  "acceptable_rule_ids", "forbidden_rule_ids", "must_mention", "allow_split"}
KNOWN_CONFIRMATION = {"adopt", "reject"}
KNOWN_ADOPT = {"activity", "adoption_extent", "adopted_scope", "overrides"}
KNOWN_AFTER = {"record_count", "review_status", "records"}
KNOWN_AFTER_RECORD = {"activity", "work_type", "mapping_status", "rule_ids_include", "rule_count"}


def hans(value: Any) -> str:
    text = "" if value is None else str(value)
    return converter("hans").convert(text) if text and not text.isascii() else text


def rule_title(rule_id: str) -> str:
    """Guideline title for a rule id; the id itself when the catalogue has no such rule."""
    try:
        from apps.extraction.rules import load_catalog

        entry = load_catalog().get(rule_id)
    except Exception:  # noqa: BLE001 - a broken rules dir must not break the page
        entry = None
    return hans(entry.rule.title) if entry else str(rule_id)


def rule_titles(rule_ids) -> list[str]:
    return [rule_title(r) for r in _as_list(rule_ids)]


def work_type_label(value) -> str:
    return hans(WORK_TYPE_LABELS.get(value, value))


def mapping_status_label(value) -> str:
    return hans(MAPPING_STATUS_LABELS.get(value, value))


def extent_label(value) -> str:
    return hans(ADOPTION_EXTENT_LABELS.get(value, value))


def review_status_label(value) -> str:
    return REVIEW_STATUS.get(value, hans(value))


def quoted(values, sep: str = "、") -> str:
    return sep.join(f"「{v}」" for v in values)


def either(values) -> str:
    return "或".join(f"「{v}」" for v in values)


def _as_list(value) -> list:
    if value is None:
        return []
    return list(value) if isinstance(value, (list, tuple)) else [value]


def readable(value: Any) -> str:
    """Any JSON value as a short readable string (never JSON syntax)."""
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, dict):
        return "；".join(f"{field_label(k)}：{readable(v)}" for k, v in value.items()) or "无"
    if isinstance(value, (list, tuple)):
        return "、".join(readable(v) for v in value) or "无"
    if value is None or value == "":
        return "无"
    return hans(value)


def field_label(key: str) -> str:
    return FIELD_LABELS.get(key, str(key))


def extra_lines(spec: dict, known: set) -> list[str]:
    """Fields the describer does not know, as "名称：值" lines."""
    if not isinstance(spec, dict):
        return []
    return [f"{field_label(k)}：{readable(v)}" for k, v in spec.items() if k not in known]


def count_text(spec, noun: str) -> str:
    if isinstance(spec, dict):
        lo, hi = spec.get("min"), spec.get("max")
        if lo is not None and hi is not None:
            return f"{lo} {noun}" if lo == hi else f"{lo}–{hi} {noun}"
        if lo is not None:
            return f"至少 {lo} {noun}"
        if hi is not None:
            return f"至多 {hi} {noun}"
        return f"若干{noun.lstrip('项条')}"
    return f"{spec} {noun}"


# --- Activity names --------------------------------------------------------------

_CJK_ONLY = re.compile(r"^[㐀-鿿]+$")


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", text).lower()


def keywords(hints) -> list[str]:
    """match_hint in Simplified, duplicates (spacing / case / script) removed."""
    seen, out = set(), []
    for h in _as_list(hints):
        text = hans(h).strip()
        if text and _norm(text) not in seen:
            seen.add(_norm(text))
            out.append(text)
    return out


def short_name(hints) -> str:
    """A short name from the first two keywords, e.g. 文献 + 对比 → 文献对比.

    A second keyword starting with the same character as the first is taken as a
    synonym (德文 / 德语) and skipped.
    """
    words = keywords(hints)
    if not words:
        return "（未给关键词）"
    first, second = words[0], None
    for w in words[1:]:
        if w[0] != first[0] and not (w in first or first in w):
            second = w
            break
    if second is None:
        return first
    if _CJK_ONLY.match(first) and _CJK_ONLY.match(second):
        return first + second
    return f"{first}、{second}"


# --- Sections ---------------------------------------------------------------------


def _point(text: str, checks: Optional[list[str]] = None, kind: str = "", **extra) -> dict:
    """One expected point; ``checks`` are check-name patterns (regex) that grade it."""
    return {"text": text, "checks": checks or [], "kind": kind, **extra}


def describe_input(case: dict) -> dict:
    project = case.get("project") or {}
    if not isinstance(project, dict):
        project = {}
    ptype = project.get("project_type", "other")
    return {
        "project_name": hans(project.get("name", "")) or "（未命名）",
        "project_type": hans(PROJECT_TYPE_LABELS.get(ptype, ptype)),
        "requirements": hans(project.get("requirements", "")),
        "project_description": hans(project.get("description", "")),
        "request": hans(case.get("request", "")),
        "context": hans(case.get("context", "")),
        "extra": extra_lines(project, KNOWN_PROJECT),
    }


def describe_activity(i: int, exp: dict) -> dict:
    tag = re.escape(f"activity[{i}]")
    per = rf"^{tag}(->\d+)?"  # per aligned model activity, or the whole expectation when missing
    statuses = _as_list(exp.get("mapping_status"))
    required = rule_titles(exp.get("required_rule_ids"))
    acceptable = rule_titles(exp.get("acceptable_rule_ids"))
    forbidden = rule_titles(exp.get("forbidden_rule_ids"))
    only_unmatched = statuses == ["unmatched"]

    points = [_point(f"类别应为{either(work_type_label(w) for w in _as_list(exp.get('work_type')))}"
                     + ("（任一即可）" if len(_as_list(exp.get("work_type"))) > 1 else ""),
                     [per + r"\.work_type$"], "work_type"),
              _point(f"匹配状态应为{either(mapping_status_label(s) for s in statuses)}",
                     [per + r"\.mapping_status$"], "mapping_status")]
    if only_unmatched:
        points.append(_point("不能引用任何条款（指南没有覆盖这项工作）",
                             [per + r"\.(forbidden_rules|wrong_rules)$", rf"^{tag}\.rules$"], "rules"))
    else:
        if required:
            note = "（只在模型判为「已匹配条款」时检查）"
            if "needs_context" in statuses:
                note = "（模型判为「需要背景或人工判断」时不检查）"
            points.append(_point(f"必须引用{quoted(required)}{note}",
                                 [rf"^{tag}\.(required_rules|rules)$"], "required"))
        if forbidden:
            points.append(_point(f"不能引用{quoted(forbidden)}",
                                 [per + r"\.forbidden_rules$"], "forbidden", bad=True))
        points.append(_point("除必须引用和可以引用的条款外，不能再引用别的条款",
                             [per + r"\.wrong_rules$"], "wrong"))
    for g, group in enumerate(_as_list(exp.get("must_mention"))):
        words = keywords(group)
        points.append(_point(f"理由或核查项里要提到{quoted(words, ' / ')}之一",
                             [rf"^{tag}\.must_mention\[{g}\]$"], "mention"))
    for line in extra_lines(exp, KNOWN_ACTIVITY):
        points.append(_point(line, kind="extra"))

    return {
        "index": i, "number": i + 1, "name": short_name(exp.get("match_hint")),
        "keywords": keywords(exp.get("match_hint")),
        "work_types": [work_type_label(w) for w in _as_list(exp.get("work_type"))],
        "statuses": [mapping_status_label(s) for s in statuses],
        "required": required, "acceptable": acceptable, "forbidden": forbidden,
        "allow_split": bool(exp.get("allow_split")),
        "found_checks": [rf"^{tag}\.found$"],
        "points": points,
    }


def describe_expected(case: dict) -> dict:
    expected = case.get("expected") or {}
    if not isinstance(expected, dict):
        expected = {}
    activities = [describe_activity(i, a) for i, a in enumerate(_as_list(expected.get("activities")))
                  if isinstance(a, dict)]
    count = expected.get("activity_count")
    if count is not None:
        text = f"应拆成 {count_text(count, '项工作')}"
    else:
        text = f"应包含下面 {len(activities)} 项工作（总数不限）"
    split = [a["number"] for a in activities if a["allow_split"]]
    if split:
        text += "；" + "、".join(f"第 {n} 项" for n in split) + "允许拆成多条"
    return {"count": _point(text, [r"^activity_count$"], "count"), "activities": activities,
            "extra": extra_lines(expected, KNOWN_EXPECTED)}


def _override_text(overrides: dict) -> str:
    parts = []
    for key, value in overrides.items():
        if key == "work_type":
            parts.append(f"类别改为「{work_type_label(value)}」")
        elif key == "mapping_status":
            parts.append(f"匹配状态改为「{mapping_status_label(value)}」")
        elif key in ("matched_rule_ids", "rule_ids"):
            titles = rule_titles(value)
            parts.append(f"条款改为{quoted(titles)}" if titles else "去掉全部条款")
        elif key == "adoption_extent":
            parts.append(f"采用程度改为「{extent_label(value)}」")
        else:
            parts.append(f"{field_label(key)}改为「{readable(value)}」")
    return "，".join(parts)


def describe_confirmation(case: dict) -> dict:
    conf = case.get("confirmation") or {}
    if not isinstance(conf, dict):
        conf = {}
    names = {a["index"]: a["name"] for a in describe_expected(case)["activities"]}

    def which(i) -> str:
        return f"第 {int(i) + 1} 项「{names[i]}」" if i in names else f"第 {readable(i)} 项"

    adopts, clauses = [], []
    for n, entry in enumerate(_as_list(conf.get("adopt"))):
        if not isinstance(entry, dict):
            continue
        i = entry.get("activity")
        extent = entry.get("adoption_extent", "full")
        detail = extent_label(extent)
        if entry.get("adopted_scope"):
            detail += f"，范围「{hans(entry['adopted_scope'])}」"
        overrides = entry.get("overrides") or {}
        fix = _override_text(overrides) if isinstance(overrides, dict) else readable(overrides)
        extra = "；".join(extra_lines(entry, KNOWN_ADOPT))
        text = f"采用{which(i)}（{detail}）" + (f"，并在确认时更正：{fix}" if fix else "")
        text += f"；{extra}" if extra else ""
        adopts.append({"activity": i, "text": text, "checks": [
            r"^confirm\.(saved|adopt)$", rf"^after_confirm\.adopt\[{n}\]\."]})
        clauses.append(text)
    rejects = _as_list(conf.get("reject"))
    if rejects:
        clauses.append("不采用" + "、".join(which(i) for i in rejects))
    summary = "用户" + ("，".join(clauses) if clauses else "不采用任何一项")
    return {"summary": summary, "adopts": adopts,
            "rejects": [which(i) for i in rejects],
            "note": "模型多拆出的工作一律不采用。",
            "extra": extra_lines(conf, KNOWN_CONFIRMATION)}


def _record_spec_text(spec: dict, names: dict) -> str:
    i = spec.get("activity")
    head = f"第 {int(i) + 1} 项「{names[i]}」的记录" if i in names else f"第 {readable(i)} 项的记录"
    parts = []
    if "work_type" in spec:
        parts.append(f"类别「{work_type_label(spec['work_type'])}」")
    if "mapping_status" in spec:
        parts.append(f"匹配状态「{mapping_status_label(spec['mapping_status'])}」")
    if spec.get("rule_ids_include"):
        parts.append(f"含条款{quoted(rule_titles(spec['rule_ids_include']))}")
    if "rule_count" in spec:
        parts.append("不含任何条款" if spec["rule_count"] == 0 else f"共 {spec['rule_count']} 条条款")
    parts += extra_lines(spec, KNOWN_AFTER_RECORD)
    return head + "：" + ("，".join(parts) if parts else "存在即可")


def describe_after_confirm(case: dict) -> dict:
    after = case.get("expected_after_confirm") or {}
    if not isinstance(after, dict):
        after = {}
    names = {a["index"]: a["name"] for a in describe_expected(case)["activities"]}
    points = []
    if "record_count" in after:
        points.append(_point(f"应入库 {count_text(after['record_count'], '条记录')}",
                             [r"^after_confirm\.record_count$"], "count"))
    points.append(_point("不采用的工作不应入库", [r"^after_confirm\.unadopted_not_saved$"], "leak"))
    if "review_status" in after:
        statuses = [review_status_label(s) for s in _as_list(after["review_status"])]
        points.append(_point(f"每条记录的核查状态应为{either(statuses)}，且没有已勾选的核查项",
                             [r"^after_confirm\.(review_status|nothing_checked)$"], "status"))
    for spec in _as_list(after.get("records")):
        if isinstance(spec, dict):
            points.append(_point(_record_spec_text(spec, names),
                                 [rf"^after_confirm\.records\[activity={re.escape(str(spec.get('activity')))}\]$"],
                                 "record"))
    for line in extra_lines(after, KNOWN_AFTER):
        points.append(_point(line, kind="extra"))
    return {"points": points}


def _which_record(value) -> str:
    if value == "all":
        return "每条记录"
    try:
        return f"第 {int(value) + 1} 条记录"
    except (TypeError, ValueError):
        return f"记录 {readable(value)}"


def _items_text(which) -> str:
    if which == "all":
        return "全部核查项"
    positions = [p for p in _as_list(which)]
    try:
        return "、".join(f"第 {int(p) + 1} 个" for p in positions) + "核查项"
    except (TypeError, ValueError):
        return f"核查项 {readable(which)}"


def _status_text(value) -> str:
    return either(review_status_label(s) for s in _as_list(value))


def describe_step(s: int, step: Any) -> dict:
    checks = [rf"^review_steps\[{s}\](\.|$)"]
    if not isinstance(step, dict):
        return _point(f"第 {s + 1} 步：{readable(step)}", checks, "extra", number=s + 1)
    known: set = set()
    if "export" in step:
        fmt = step["export"]
        text = f"导出项目使用说明（{EXPORT_LABELS.get(fmt, readable(fmt))}）"
        want = _as_list(step.get("expect_contains"))
        if want:
            text += f"，内容里必须包含{quoted(hans(w) for w in want)}"
        kind, known = "export", {"export", "expect_contains"}
    elif "patch_record" in step:
        fields = step.get("fields") or {}
        changes = "，".join(f"{field_label(k)}改为「{readable(v)}」" for k, v in fields.items()) \
            if isinstance(fields, dict) else readable(fields)
        text = f"修改{_which_record(step['patch_record'])}：{changes or '不改任何内容'}"
        if "expect_status" in step:
            reset = isinstance(fields, dict) and not set(fields) <= NON_RESETTING_FIELDS
            why = "改了会影响核查的内容，核查项应全部重置" if reset else "只改备注，不影响核查"
            text += f"；之后核查状态应为{_status_text(step['expect_status'])}（{why}）"
        kind, known = "patch", {"patch_record", "fields", "expect_status"}
    elif "check" in step or "uncheck" in step:
        verb = "勾选" if "check" in step else "取消勾选"
        which = step.get("check", step.get("uncheck"))
        text = f"{verb}{_which_record(step.get('record'))}的{_items_text(which)}"
        kind, known = "check" if "check" in step else "uncheck", {"record", "check", "uncheck"}
    elif "expect_status" in step:
        who = _which_record(step["record"]) if "record" in step else "所有记录"
        text = f"检查：{who}的核查状态应为{_status_text(step['expect_status'])}"
        kind, known = "status", {"record", "expect_status"}
    else:
        text, kind = "未知步骤", "extra"
    extra = extra_lines(step, known)
    if extra:
        text += "（" + "；".join(extra) + "）"
    return _point(text, checks, kind, number=s + 1,
                  graded=kind in ("export", "patch", "status"))


_ENUM_LABELS = {**{k: f"「{v}」" for k, v in MAPPING_STATUS_LABELS.items()},
                **{k: f"「{v}」" for k, v in WORK_TYPE_LABELS.items()},
                **{k: f"「{v}」" for k, v in REVIEW_STATUS.items()},
                **{k: f"「{v}」" for k, v in ADOPTION_EXTENT_LABELS.items()},
                **{k: f"「{v}」" for k, v in PROJECT_TYPE_LABELS.items() if k != "other"}}
_ENUM_TOKEN = re.compile(r" ?`?\b(" + "|".join(sorted(map(re.escape, _ENUM_LABELS), key=len, reverse=True))
                         + r")\b`? ?")
_PY_LIST = re.compile(r"\[((?:'[^']*'(?:,\s*)?)*)\]")


def humanize(text: Any) -> str:
    """Simplified text with enum codes (needs_context …) replaced by their Chinese labels
    and Python list reprs (['a', 'b']) shown as 「a」、「b」."""
    text = hans(text)
    text = _PY_LIST.sub(lambda m: "、".join(f"「{x}」" for x in re.findall(r"'([^']*)'", m.group(1)))
                        or "（无）", text)
    for key, label in (("work_type", "类别"), ("mapping_status", "匹配状态"), ("项目类型", "项目类别")):
        text = text.replace(key, label)
    text = _ENUM_TOKEN.sub(lambda m: hans(_ENUM_LABELS[m.group(1)]), text)
    return text.replace("「「", "「").replace("」」", "」")


def describe_case(case: Optional[dict]) -> Optional[dict]:
    if not isinstance(case, dict):
        return None
    return {
        "id": str(case.get("id", "")),
        "title": humanize(case.get("title", "")),
        "description": humanize(case.get("description", "")),
        "input": describe_input(case),
        "expected": describe_expected(case),
        "confirmation": describe_confirmation(case),
        "after_confirm": describe_after_confirm(case),
        "steps": [describe_step(s, step) for s, step in enumerate(_as_list(case.get("review_steps")))],
        "extra": extra_lines(case, KNOWN_TOP),
    }
