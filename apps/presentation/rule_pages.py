"""Read-only browsing of the same rule catalogue used during analysis."""

from django.shortcuts import render
from django.views.decorators.http import require_GET

from apps.contracts import WORK_TYPE_LABELS
from apps.extraction.rules import load_catalog

from .pages import PROJECT_TYPE_CHOICES, base_context
from .script_middleware import converter


@require_GET
def catalogue(request):
    catalog = load_catalog()
    entries = list(catalog.entries.values())
    filters = {key: request.GET.get(key, "").strip()
               for key in ("q", "usage_level", "work_type", "project_type")}
    # Search both Chinese scripts, independently of the interface language.
    normalize = lambda text: converter("hans").convert(text).casefold()
    query = normalize(filters["q"])
    project_labels = dict(PROJECT_TYPE_CHOICES)
    rows = []
    for entry in entries:
        rule = entry.rule
        if filters["project_type"] and not rule.applies_to_project(filters["project_type"]):
            continue
        if (filters["work_type"] and rule.applies_to_work_types
                and filters["work_type"] not in rule.applies_to_work_types):
            continue
        if filters["usage_level"] and filters["usage_level"] != rule.usage_level:
            continue
        if query and query not in normalize("\n".join((
            rule.rule_id, rule.title, rule.text, rule.source_ref, rule.notes,
            rule.usage_level, entry.rule_set.source_title,
        ))):
            continue
        rows.append({
            "rule": rule, "source": entry.rule_set,
            "is_principle": rule.rule_id.startswith("principle."),
            "work_types": "、".join(WORK_TYPE_LABELS[value] for value in rule.applies_to_work_types),
            "project_types": "、".join(project_labels[value] for value in rule.applies_to_project_types),
        })
    levels = list(dict.fromkeys(entry.rule.usage_level for entry in entries))
    level_order = ("充分使用", "鼓励使用", "适度使用", "谨慎使用", "限制使用", "禁止使用")
    ordered_levels = [value for value in level_order if value in levels]
    ordered_levels.extend(value for value in levels if value and value not in level_order)
    level_choices = [(value, value) for value in ordered_levels]
    principle_count = sum(entry.rule.rule_id.startswith("principle.") for entry in entries)
    return render(request, "presentation/rules.html", base_context(
        request, rows=rows, filters=filters, filtered=any(filters.values()),
        rule_sets=catalog.rule_sets, total=len(entries), principle_count=principle_count,
        scenario_count=len(entries) - principle_count, level_choices=level_choices,
    ))
