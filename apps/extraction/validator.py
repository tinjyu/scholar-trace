"""Turn raw Agent / LLM output into a validated AnalysisResult."""

from __future__ import annotations

import json
import re
from typing import Any, Optional, Union

from pydantic import ValidationError

from apps.contracts import AnalysisResult
from apps.error_messages import error_message

from .rules import RuleCatalog

# Stray tokens observed in some OpenAI-compatible relays, e.g. <byte>, </byte>.
_JUNK_TAGS = re.compile(r"</?\s*byte\s*/?>", re.IGNORECASE)
_FENCE = re.compile(r"```(?:json|JSON)?\s*\n?(.*?)```", re.DOTALL)


class AnalysisError(ValueError):
    def __init__(self, errors: list[dict]):
        self.errors = errors
        super().__init__("; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in errors))


def clean_model_output(text: str) -> str:
    text = _JUNK_TAGS.sub("", text)
    fenced = _FENCE.search(text)
    if fenced:
        text = fenced.group(1)
    return text.strip()


def extract_json_object(text: str) -> dict:
    """Return the first JSON object found in text."""
    text = clean_model_output(text)
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", text):
        try:
            value, _ = decoder.raw_decode(text, match.start())
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    raise AnalysisError([{"loc": [], "msg": "输出中找不到有效的 JSON 对象"}])


def _coerce_questions(data: Any) -> Any:
    """Models often mirror review_items and return questions as {"text": ...}."""
    if not isinstance(data, dict) or not isinstance(data.get("activities"), list):
        return data
    data = {**data, "activities": [dict(a) if isinstance(a, dict) else a
                                   for a in data["activities"]]}
    for activity in data["activities"]:
        questions = activity.get("questions") if isinstance(activity, dict) else None
        if not isinstance(questions, list):
            continue
        coerced = []
        for question in questions:
            if isinstance(question, dict):
                values = [question.get(k) for k in ("text", "question")]
                text = next((v for v in values if isinstance(v, str)), None)
                if text is None and len(question) == 1:
                    text = next(iter(question.values()))
                question = text if isinstance(text, str) else question
            coerced.append(question)
        activity["questions"] = coerced
    return data


def _pydantic_errors(exc: ValidationError) -> list[dict]:
    errors = []
    for error in exc.errors():
        msg = error_message(error)
        if error["type"] == "literal_error":
            msg = f"{msg}（收到 {error.get('input')!r}）"
        errors.append({"loc": list(error["loc"]), "msg": msg})
    return errors


def validate_analysis(
    raw: Union[str, dict, Any],
    catalog: RuleCatalog,
    project_type: Optional[str] = None,
) -> AnalysisResult:
    """Parse and validate. Raise AnalysisError with field-level errors."""
    data = extract_json_object(raw) if isinstance(raw, str) else raw
    if isinstance(data, list):
        data = {"activities": data}
    data = _coerce_questions(data)
    try:
        result = AnalysisResult.model_validate(data)
    except ValidationError as exc:
        raise AnalysisError(_pydantic_errors(exc)) from exc

    errors = []
    for index, activity in enumerate(result.activities):
        for rule_index, rule_id in enumerate(activity.matched_rule_ids):
            entry = catalog.get(rule_id)
            loc = ["activities", index, "matched_rule_ids", rule_index]
            if entry is None:
                errors.append({"loc": loc, "msg": f"条款 ID 不存在于规则库：{rule_id}"})
            elif project_type and not entry.rule.applies_to_project(project_type):
                errors.append({"loc": loc, "msg": f"条款 {rule_id} 不适用于项目类别 {project_type}"})
    if errors:
        raise AnalysisError(errors)
    return result
