"""Readable evaluation results: failure explanations and the run "conversation".

* ``explain`` turns one failed grading check into a plain-language sentence,
  using the case description (``case_describe``) for names and expectations.
* ``transcript`` lays a run out as turns (系统指令 → 用户请求 → 模型回复 → 校验 →
  模拟用户 → 系统 …). New reports carry a ``transcript`` list written by
  ``scripts/run_cases.py``; older ones are reconstructed from the analysis,
  raw outputs, records, exports and checks. Missing pieces are skipped, never
  an error.
"""

from __future__ import annotations

import json
import re
from typing import Any, Optional

from . import case_describe as cd
from .evals import review_texts

RULE_ID = re.compile(r"\b(?:principle|course|project|exam|research|theory|experiment|writing|"
                     r"presentation|rebuttal|review)\.[a-z_]+\b")

ROLES = {
    "system": ("系统指令", "monitor"),
    "user": ("用户", "message"),
    "assistant": ("模型", "sparkles"),
    "validator": ("系统校验", "shield"),
    "sim_user": ("模拟用户", "pen"),
    "app": ("系统", "layers"),
}
KIND_TITLES = {
    "prompt": "给模型的指令", "request": "项目背景与请求", "response": "模型回复",
    "validation": "格式校验", "confirm": "确认采用", "records": "入库记录",
    "review": "核查操作", "export": "导出使用说明",
}


def _ids_to_titles(text: str) -> str:
    return RULE_ID.sub(lambda m: cd.rule_title(m.group(0)), text)


def _detail(check: dict) -> str:
    return cd.humanize(_ids_to_titles(str(check.get("detail") or "")))


def _rule_list(detail: str, first_only: bool = True) -> list[str]:
    lists = re.findall(r"\[([^\]]*)\]", str(detail))
    if not lists:
        return []
    ids = re.findall(r"'([^']*)'", lists[0] if first_only else " ".join(lists))
    return [cd.rule_title(i) for i in ids]


# --- Explanations -------------------------------------------------------------------


def _activity_label(desc: Optional[dict], i: int) -> str:
    acts = desc["expected"]["activities"] if desc else []
    if 0 <= i < len(acts):
        return f"第 {i + 1} 项「{acts[i]['name']}」"
    return f"第 {i + 1} 项"


def explain(check: dict, desc: Optional[dict]) -> str:
    """One failed check as a sentence a non-technical reader can follow."""
    name = str(check.get("name", ""))
    raw = str(check.get("detail") or "")
    detail = _detail(check)
    m = re.match(r"^activity\[(\d+)\](?:->(\d+))?\.(\w+)(?:\[(\d+)\])?$", name)
    if m:
        i, field = int(m.group(1)), m.group(3)
        label = _activity_label(desc, i)
        acts = desc["expected"]["activities"] if desc else []
        exp = acts[i] if i < len(acts) else None
        if raw.strip() in ("漏項", "漏项") or field in ("found", "rules"):
            return f"漏掉了{label}：模型没有拆出这项工作"
        actual = raw.split("，")[0].strip()
        if field == "work_type":
            want = cd.either(exp["work_types"]) if exp else ""
            return f"{label}的类别应为{want}，模型判成了「{cd.work_type_label(actual)}」"
        if field == "mapping_status":
            want = cd.either(exp["statuses"]) if exp else ""
            return f"{label}应判为{want}，模型判成了「{cd.mapping_status_label(actual)}」"
        if field == "forbidden_rules":
            return f"{label}引用了不能引用的条款{cd.quoted(_rule_list(raw))}"
        if field == "wrong_rules":
            return f"{label}多引用了不相关的条款{cd.quoted(_rule_list(raw))}"
        if field == "required_rules":
            return f"{label}漏引了必须引用的条款{cd.quoted(_rule_list(raw))}"
        if field == "must_mention":
            g = int(m.group(4) or 0)
            words = []
            if exp:
                mentions = [p for p in exp["points"] if p["kind"] == "mention"]
                if g < len(mentions):
                    words = re.findall(r"「([^」]*)」", mentions[g]["text"])
            return f"{label}的理由和核查项里都没提到{cd.quoted(words, ' / ') if words else '应提醒的内容'}"
    if name == "activity_count":
        got = re.search(r"(\d+)", raw)
        want = desc["expected"]["count"]["text"] if desc else ""
        return f"拆分数量不对：模型拆成了 {got.group(1) if got else '?'} 项，{want}"
    if name == "analysis.valid":
        return "模型的输出两次都没通过格式校验"
    if name == "confirm.adopt":
        return "用户要采用的工作模型没有拆出来，无法确认，后面的步骤都没有执行"
    if name == "confirm.saved":
        return f"确认入库失败：{detail}"
    if name == "after_confirm.record_count":
        return f"入库记录数不对（{detail}）"
    if name == "after_confirm.unadopted_not_saved":
        return "用户没采用的工作也被入库了"
    if name == "after_confirm.review_status":
        return f"确认后的核查状态不对（实际 {detail}）"
    if name == "after_confirm.nothing_checked":
        return "刚确认就已经有核查项被勾选"
    if re.match(r"^after_confirm\.adopt\[\d+\]", name):
        return f"采用范围或采用程度没有按用户的选择保存（实际 {detail}）"
    m = re.match(r"^after_confirm\.records\[activity=(\d+)\]$", name)
    if m:
        return f"{_activity_label(desc, int(m.group(1)))}的记录不对：{detail}"
    m = re.match(r"^review_steps\[(\d+)\](?:\.(\w+))?$", name)
    if m:
        s = int(m.group(1))
        step = desc["steps"][s]["text"] if desc and s < len(desc["steps"]) else ""
        head = f"核查第 {s + 1} 步（{step}）" if step else f"核查第 {s + 1} 步"
        if (m.group(2) or "").startswith("export"):
            return f"{head}没通过：{detail}"
        actual = detail.split("，期望")[0].strip()
        return f"{head}没通过，实际是{actual}" if actual else f"{head}没通过"
    if name == "runner.exception":
        return "运行出错：" + (raw.strip().splitlines() or [""])[-1][:200]
    return f"{cd.humanize(name)}：{detail}" if detail else cd.humanize(name)


def first_failure(result: dict, desc: Optional[dict]) -> str:
    for c in result.get("checks", []):
        if not c.get("ok") and c.get("name") != "traceback":
            return explain(c, desc)
    if result.get("error"):
        return "运行出错"
    return ""


def failures(result: dict, desc: Optional[dict]) -> list[str]:
    return [explain(c, desc) for c in result.get("checks", [])
            if not c.get("ok") and c.get("name") != "traceback"]


# --- Turns --------------------------------------------------------------------------


def _pretty(text: Any) -> str:
    if not isinstance(text, str):
        try:
            return json.dumps(text, ensure_ascii=False, indent=2)
        except (TypeError, ValueError):
            return str(text)
    try:
        return json.dumps(json.loads(text), ensure_ascii=False, indent=2)
    except (TypeError, ValueError):
        return text


def _parse_activities(raw: Any) -> Optional[list[dict]]:
    """Activities from a raw model output (JSON, possibly wrapped in text)."""
    data = raw
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except ValueError:
            start, end = raw.find("{"), raw.rfind("}")
            if start < 0 or end <= start:
                return None
            try:
                data = json.loads(raw[start:end + 1])
            except ValueError:
                return None
    if isinstance(data, dict):
        data = data.get("activities")
    if isinstance(data, list) and all(isinstance(a, dict) for a in data):
        return data
    return None


def _judge(checks: list[dict], pattern: str) -> Optional[bool]:
    hits = [c for c in checks if re.search(pattern, str(c.get("name", "")))]
    return None if not hits else all(c.get("ok") for c in hits)


def _activity_cards(activities: list[dict], result: dict, desc: Optional[dict],
                    graded: bool) -> list[dict]:
    checks = result.get("checks", [])
    aligned: dict[int, int] = {}
    for i, js in (result.get("alignment") or {}).items():
        for j in js:
            aligned[int(j)] = int(i)
    specs = (desc or {}).get("_specs") or []
    cards = []
    for j, a in enumerate(activities):
        i = aligned.get(j) if graded else None
        spec = specs[i] if i is not None and i < len(specs) else None
        tag = rf"^activity\[{i}\]->{j}\." if i is not None else None
        exp_tag = rf"^activity\[{i}\]\." if i is not None else None
        rules = []
        for rid in a.get("matched_rule_ids") or []:
            bad = None
            if spec is not None:
                bad = rid in (spec.get("forbidden_rule_ids") or []) or rid not in (
                    set(spec.get("required_rule_ids") or []) | set(spec.get("acceptable_rule_ids") or []))
            rules.append({"title": cd.rule_title(rid), "bad": bad,
                          "required": spec is not None and rid in (spec.get("required_rule_ids") or [])})
        marks = {}
        if tag:
            marks = {
                "work_type": _judge(checks, tag + r"work_type$"),
                "mapping_status": _judge(checks, tag + r"mapping_status$"),
                "rules": _judge(checks, tag + r"(forbidden_rules|wrong_rules)$|" + exp_tag + r"required_rules$"),
                "mention": _judge(checks, exp_tag + r"must_mention"),
            }
        exp_name = None
        if i is not None and desc and i < len(desc["expected"]["activities"]):
            exp_name = f"第 {i + 1} 项「{desc['expected']['activities'][i]['name']}」"
        cards.append({
            "number": j + 1, "summary": cd.hans(a.get("work_summary", "")),
            "work_type": cd.work_type_label(a.get("work_type")),
            "mapping_status": a.get("mapping_status", ""),
            "mapping_status_label": cd.mapping_status_label(a.get("mapping_status")),
            "rules": rules, "reason": cd.hans(a.get("reason", "")),
            "scope": cd.hans(a.get("suggested_scope", "")),
            "review_texts": [cd.hans(t) for t in review_texts(a)],
            "questions": [cd.hans(q.get("text", q) if isinstance(q, dict) else q)
                          for q in a.get("questions") or []],
            "marks": marks, "aligned_to": exp_name, "graded": graded,
            "extra": graded and i is None,
        })
    return cards


def _record_cards(records: list[dict]) -> list[dict]:
    cards = []
    for r in records:
        if not isinstance(r, dict):
            continue
        progress = r.get("review_progress") or {
            "status": r.get("review_status", ""), "checked": r.get("review_checked", 0),
            "total": r.get("review_items", 0) if isinstance(r.get("review_items"), int) else 0}
        rules = r.get("rules") if r.get("rules") is not None else r.get("rule_ids")
        cards.append({
            "summary": cd.hans(r.get("work_summary", "")),
            "work_type": cd.work_type_label(r.get("work_type")),
            "mapping_status": r.get("mapping_status", ""),
            "mapping_status_label": cd.mapping_status_label(r.get("mapping_status")),
            "scope": cd.hans(r.get("adopted_scope", "")),
            "extent": cd.extent_label(r.get("adoption_extent")),
            "rules": [cd.hans(x.get("title") or cd.rule_title(x.get("rule_id", "")))
                      if isinstance(x, dict) else cd.rule_title(str(x)) for x in rules or []],
            "note": cd.hans(r.get("note", "")),
            "review_status": progress.get("status", ""),
            "review_status_label": cd.review_status_label(progress.get("status")),
            "checked": progress.get("checked", 0), "total": progress.get("total", 0),
            "review_items": [{"text": cd.hans(x.get("text", "")), "checked": bool(x.get("checked"))}
                             for x in (r.get("review_items") if isinstance(r.get("review_items"), list) else [])
                             if isinstance(x, dict)],
        })
    return cards


def _turn(role: str, kind: str, **kw) -> dict:
    label, icon = ROLES.get(role, (cd.hans(role), "info"))
    turn = {"role": role, "role_label": label, "icon": icon, "kind": kind,
            "title": KIND_TITLES.get(kind, cd.hans(kind)), "text": "", "lines": [],
            "activities": [], "records": [], "raw": "", "export": "", "reply": "",
            "ok": None, "fails": [], "ts": "", "collapse": False, "patterns": []}
    turn.update(kw)
    return turn


def _grade_turn(turn: dict, result: dict, desc: Optional[dict]) -> dict:
    """Fill ok/fails from the checks matching the turn's patterns (if ok is unset)."""
    patterns = turn.pop("patterns", [])
    names = turn.pop("check_names", None) or []
    hits = [c for c in result.get("checks", []) if c.get("name") != "traceback" and (
        c.get("name") in names or any(re.search(p, str(c.get("name", ""))) for p in patterns))]
    if hits and turn["ok"] is None:
        turn["ok"] = all(c.get("ok") for c in hits)
    turn["fails"] = [explain(c, desc) for c in hits if not c.get("ok")]
    if turn["ok"] is False and not turn["fails"] and names:
        turn["fails"] = [cd.humanize(n) for n in names]
    return turn


def _request_text(case: dict) -> list[tuple[str, str]]:
    inp = cd.describe_input(case)
    lines = [("项目", f"{inp['project_name']}（{inp['project_type']}）")]
    if inp["requirements"]:
        lines.append(("课程或导师要求", inp["requirements"]))
    if inp["context"]:
        lines.append(("背景", inp["context"]))
    lines.append(("用户原话", inp["request"]))
    return lines


def _step_reply(step: dict, s: int, result: dict) -> str:
    checks = [c for c in result.get("checks", [])
              if re.match(rf"^review_steps\[{s}\](\.|$)", str(c.get("name", "")))]
    skipped = any(str(c.get("name", "")).endswith(".skipped") for c in checks)
    failed = [c for c in checks if not c.get("ok")]
    kind = step.get("kind")
    if kind in ("check", "uncheck"):
        if failed:
            return "操作失败"
        if skipped:
            return "这条记录没有核查项，跳过"
        return "已勾选" if kind == "check" else "已取消勾选"
    statuses = re.findall(r"「([^」]*)」", step["text"].split("应为")[-1]) if "应为" in step["text"] else []
    if kind == "export":
        return "导出内容缺少要求的文字" if failed else "已导出，包含要求的文字"
    if failed:
        return "实际状态：" + "；".join(_detail(c) for c in failed)
    if kind == "patch":
        return "已修改" + (f"，状态变为「{statuses[0]}」" if len(statuses) == 1 else "")
    if kind == "status":
        return f"状态为「{statuses[0]}」" if len(statuses) == 1 else "状态符合"
    return ""


def _reconstruct(case: Optional[dict], result: dict, desc: Optional[dict]) -> list[dict]:
    turns = []
    if case:
        turns.append(_turn("user", "request", lines=_request_text(case)))
    raws = list(result.get("raw_outputs") or [])
    errors = list(result.get("validation_errors") or [])
    valid = any(c.get("name") == "analysis.valid" and c.get("ok") for c in result.get("checks", []))
    for k, raw in enumerate(raws):
        final = k == len(raws) - 1 and valid
        acts = result.get("activities") if final else _parse_activities(raw)
        turn = _turn("assistant", "response", raw=_pretty(raw),
                     title="模型回复" + (f"（第 {k + 1} 次）" if len(raws) > 1 else ""),
                     activities=_activity_cards(acts or [], result, desc, graded=final),
                     patterns=[r"^activity_count$", r"^activity\[", r"^unaligned_activities$"] if final else [])
        if not acts:
            turn["text"] = "（无法解析成工作列表，见原始输出）"
        turns.append(turn)
        if k < len(errors) and not final:
            turns.append(_turn("validator", "validation", ok=False, title="格式校验未通过，要求模型重新输出",
                               lines=[("错误", _validation_line(e)) for e in _as_list(errors[k])]))
    if valid:
        turns.append(_turn("validator", "validation", ok=True, title="格式校验通过",
                           text="输出符合格式，引用的条款都存在。", patterns=[r"^analysis\."]))
    elif raws:
        turns.append(_turn("validator", "validation", ok=False, title="格式校验未通过",
                           text="重试后仍未通过，流程到此结束。", patterns=[r"^analysis\."]))
    if not valid:
        return turns

    confirm_checks = [c for c in result.get("checks", []) if str(c.get("name", "")).startswith("confirm.")]
    if desc and (desc["confirmation"]["adopts"] or desc["confirmation"]["rejects"]):
        turns.append(_turn("sim_user", "confirm", text=desc["confirmation"]["summary"] + "。",
                           patterns=[r"^confirm\."]))
    if not any(c.get("ok") and c.get("name") == "confirm.saved" for c in confirm_checks):
        return turns
    turns.append(_turn("app", "records", records=_record_cards(result.get("records") or []),
                       text=f"入库 {len(result.get('records') or [])} 条记录（下面是全部步骤结束后的最终状态）。",
                       patterns=[r"^after_confirm\."]))
    exports = dict(result.get("exports") or {})
    for s, step in enumerate(desc["steps"] if desc else []):
        export = next((v for k, v in exports.items() if k.split(":")[0] == str(s)), "")
        turns.append(_turn("sim_user", "export" if step["kind"] == "export" else "review",
                           title=f"核查步骤 {s + 1}", text=step["text"], export=export,
                           reply=_step_reply(step, s, result),
                           patterns=[rf"^review_steps\[{s}\](\.|$)"]))
    return turns


def _validation_line(error: Any) -> str:
    if isinstance(error, dict):
        loc = ".".join(str(p) for p in error.get("loc", []) or [])
        return cd.hans(f"{loc}：{error.get('msg', '')}" if loc else error.get("msg", ""))
    return cd.hans(error)


def _as_list(value) -> list:
    return list(value) if isinstance(value, (list, tuple)) else [value]


def _from_transcript(entries: list, case: Optional[dict], result: dict, desc: Optional[dict]) -> list[dict]:
    """Turns from a recorded transcript; a review action and the app's answer form one turn."""
    entries = [e for e in entries if isinstance(e, dict)]
    responses = [n for n, e in enumerate(entries) if e.get("kind") == "response"]
    valid = any(c.get("name") == "analysis.valid" and c.get("ok") for c in result.get("checks", []))
    steps = desc["steps"] if desc else []
    turns: list[dict] = []
    for n, e in enumerate(entries):
        role, kind = str(e.get("role", "")), str(e.get("kind", ""))
        content, data = e.get("content"), e.get("data")
        data_d = data if isinstance(data, dict) else {}
        ok = e.get("ok") if isinstance(e.get("ok"), bool) else None
        names = [str(x) for x in e.get("check_names") or []]
        text = cd.hans(content) if isinstance(content, str) else ""
        prev = turns[-1] if turns else None

        # The app's answer to a review action is shown inside the action's turn.
        if role == "app" and kind in ("review", "export") and prev is not None \
                and prev["role"] == "sim_user" and prev.get("_step") == data_d.get("review_step", prev.get("_step")):
            prev["check_names"] = prev.get("check_names", []) + names
            if ok is not None:
                prev["ok"] = ok if prev["ok"] is None else (prev["ok"] and ok)
            if kind == "export":
                prev["export"] = content if isinstance(content, str) else ""
                missing = data_d.get("missing") or []
                prev["reply"] = (f"导出内容缺少{cd.quoted(cd.hans(m) for m in missing)}" if missing
                                 else "已导出，包含要求的文字")
            else:
                prev["reply"] = cd.humanize(text)
            prev["ts"] = prev["ts"] or _time(e.get("ts"))
            continue

        turn = _turn(role, kind, ok=ok, ts=_time(e.get("ts")), check_names=names)
        if kind == "prompt":
            turn.update(text=text, collapse=True)
        elif kind == "request" and data_d.get("correction"):
            turn.update(role="app", role_label="系统", icon="shield",
                        title=f"校验错误已回传，要求重试（第 {data_d.get('attempt', '?')} 次）",
                        text=cd.humanize(text), collapse=True)
        elif kind == "request":
            turn["lines"] = _request_text(case) if case is not None else []
            turn["text"] = "" if turn["lines"] else text
        elif kind == "response":
            final = bool(valid and responses and n == responses[-1])
            acts = result.get("activities") if final and result.get("activities") else \
                _parse_activities(data if data is not None else content)
            turn["raw"] = _pretty(content if content not in (None, "") else data)
            turn["activities"] = _activity_cards(acts or [], result, desc, graded=final)
            if len(responses) > 1:
                turn["title"] = f"模型回复（第 {responses.index(n) + 1} 次）"
            if not acts:
                turn["text"] = "（无法解析成工作列表，见原始 JSON）"
        elif kind == "validation":
            errors = data_d.get("errors") or []
            turn["title"] = "格式校验通过" if ok or (ok is None and not errors) else "格式校验未通过"
            turn["text"] = cd.humanize(text)
            turn["lines"] = [("错误", _validation_line(x)) for x in _as_list(errors) if x]
        elif kind == "confirm":
            missing = data_d.get("missing_expected") or []
            use_desc = desc is not None and not missing
            turn["text"] = desc["confirmation"]["summary"] + "。" if use_desc else cd.humanize(text)
        elif kind == "records":
            records = data_d.get("records") if isinstance(data_d.get("records"), list) else data
            if isinstance(records, list) and records and isinstance(records[0], dict):
                turn["records"] = _record_cards(records)
                turn["text"] = f"已入库 {len(records)} 条记录。"
            else:
                turn["text"] = cd.humanize(text)
        elif kind == "review" and role == "sim_user":
            s = data_d.get("review_step")
            turn["_step"] = s
            turn["title"] = f"核查步骤 {int(s) + 1}" if isinstance(s, int) else "核查操作"
            if isinstance(s, int) and 0 <= s < len(steps):
                turn["text"] = steps[s]["text"]
                if steps[s]["kind"] == "export":
                    turn["kind"] = "export"
            else:
                turn["text"] = cd.humanize(text)
        elif kind == "export":
            turn["export"] = content if isinstance(content, str) else _pretty(data)
        else:
            turn["text"] = cd.humanize(text)
            if not text and data is not None:
                turn["raw"] = _pretty(data)
        turns.append(turn)
    for t in turns:
        t.pop("_step", None)
    return turns


def _time(ts: Any) -> str:
    m = re.search(r"T?(\d{2}:\d{2}:\d{2})", str(ts or ""))
    return m.group(1) if m else ""


def transcript(case: Optional[dict], result: dict) -> list[dict]:
    """The run as numbered turns with ✓/✗ (``ok``) and plain-language failures."""
    desc = cd.describe_case(case)
    if desc is not None:
        desc["_specs"] = (case.get("expected") or {}).get("activities") or [] \
            if isinstance(case.get("expected"), dict) else []
    entries = result.get("transcript")
    if isinstance(entries, list) and entries:
        turns = _from_transcript(entries, case, result, desc)
    else:
        turns = _reconstruct(case, result, desc)
    turns = [_grade_turn(t, result, desc) for t in turns]
    if result.get("error"):
        turns.append(_turn("app", "error", title="运行出错", ok=False,
                           text=cd.hans(str(result["error"]).strip().splitlines()[-1])))
        turns[-1].pop("patterns", None)
    for n, t in enumerate(turns, 1):
        t["number"] = n
        t.pop("patterns", None)
        t.pop("check_names", None)
    return turns


def first_failed_turn(turns: list[dict]) -> Optional[dict]:
    return next((t for t in turns if t["ok"] is False), None)
