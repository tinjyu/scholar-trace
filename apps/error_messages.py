"""Simplified Chinese wording for validation errors shown to users.

Pydantic reports errors in English. The helpers here turn each error into a
Chinese message while keeping ``loc`` unchanged, and render ``loc`` with
Chinese field labels for pages. Like ``apps.contracts`` this module does not
import Django.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

FIELD_LABELS = {
    # Projects
    "name": "项目名称",
    "project_type": "项目类别",
    "description": "项目说明",
    "requirements": "课程要求或额外限制",
    # Activities and records
    "activities": "工作",
    "activity_id": "候选工作",
    "analysis": "分析结果",
    "work_summary": "工作内容",
    "work_type": "工作类别",
    "mapping_status": "匹配状态",
    "matched_rule_ids": "匹配条款",
    "rule_ids": "匹配条款",
    "reason": "归类理由",
    "suggested_scope": "建议采用范围",
    "adopted_scope": "实际采用范围",
    "adoption_extent": "采用程度",
    "review_items": "核查项",
    "questions": "待确认问题",
    "note": "备注",
    "agent_name": "工具",
    "model_name": "模型",
    "occurred_at": "发生时间",
    "request_text": "请求内容",
    "record_id": "记录编号",
    "operation_id": "分析编号",
    "project_id": "所属项目",
    "expected_version": "记录版本",
    # Review items
    "text": "内容",
    "checked": "勾选状态",
    "item_id": "核查项编号",
    "review_status": "核查状态",
    "format": "导出格式",
}

_TEMPLATES = {
    "missing": "此项为必填",
    "extra_forbidden": "不支持此项",
    "string_too_short": "至少需要 {min_length} 个字符",
    "string_too_long": "最多 {max_length} 个字符",
    "too_short": "至少需要 {min_length} 项",
    "too_long": "最多 {max_length} 项",
    "string_type": "应为文字",
    "int_type": "应为整数",
    "int_parsing": "应为整数",
    "int_from_float": "应为整数",
    "float_type": "应为数字",
    "float_parsing": "应为数字",
    "bool_type": "应为是或否",
    "bool_parsing": "应为是或否",
    "greater_than": "须大于 {gt}",
    "greater_than_equal": "不能小于 {ge}",
    "less_than": "须小于 {lt}",
    "less_than_equal": "不能大于 {le}",
    "uuid_type": "编号格式无效",
    "uuid_parsing": "编号格式无效",
    "datetime_type": "时间格式无效",
    "datetime_parsing": "时间格式无效",
    "datetime_from_date_parsing": "时间格式无效",
    "date_type": "日期格式无效",
    "date_parsing": "日期格式无效",
    "list_type": "应为列表",
    "dict_type": "应为对象",
    "model_type": "应为对象",
    "model_attributes_type": "应为对象",
    "json_invalid": "不是有效的 JSON",
}
_FALLBACK = "取值无效"


def _choices(expected: str) -> str:
    values = re.findall(r"'([^']*)'", expected or "")
    return "、".join(values) if values else expected


def error_message(error: dict) -> str:
    """Chinese message for one entry of ``ValidationError.errors()``."""
    kind = error.get("type", "")
    ctx = error.get("ctx") or {}
    if kind in ("value_error", "assertion_error"):
        # Custom validators in apps.contracts already raise Chinese messages.
        return str(ctx.get("error", "")) or _FALLBACK
    if kind in ("literal_error", "enum"):
        return f"取值无效，应为以下之一：{_choices(str(ctx.get('expected', '')))}"
    template = _TEMPLATES.get(kind)
    if template is None:
        return _FALLBACK
    try:
        return template.format(**ctx)
    except (KeyError, IndexError):
        return _FALLBACK


def translate_errors(errors: Iterable[dict]) -> list[dict]:
    """``ValidationError.errors()`` to ``[{loc, msg}]`` with Chinese messages."""
    return [{"loc": list(e["loc"]), "msg": error_message(e)} for e in errors]


def format_loc(loc: Iterable[Any]) -> str:
    """Render an error location with Chinese labels, e.g. 第 1 项工作 · 匹配条款."""
    parts: list[str] = []
    items = list(loc)
    index = 0
    while index < len(items):
        part = items[index]
        following = items[index + 1] if index + 1 < len(items) else None
        if part == "activities" and isinstance(following, int):
            parts.append(f"第 {following + 1} 项工作")
            index += 2
            continue
        if isinstance(part, int):
            parts.append(f"第 {part + 1} 条")
        else:
            parts.append(FIELD_LABELS.get(str(part), str(part)))
        index += 1
    return " · ".join(parts)
