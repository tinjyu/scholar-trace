"""Django Templates pages. Writes go through the same storage services as the API."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from django.http import Http404, HttpResponseBadRequest
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from pydantic import ValidationError

from apps.contracts import (
    ADOPTION_EXTENT_LABELS,
    MAPPING_STATUS_LABELS,
    REVIEW_STATUS_LABELS,
    WORK_TYPE_LABELS,
    Confirmation,
    ManualRecordInput,
    ProjectInput,
    RecordPatch,
    ReviewItemCreate,
    ReviewItemPatch,
)
from apps.error_messages import format_loc, translate_errors
from apps.extraction import llm
from apps.extraction import service as extraction
from apps.storage import repository as repo
from apps.storage import service as storage
from apps.storage.models import Project
from apps.storage.service import NotFound, ServiceError

from . import common
from .script_middleware import COOKIE_NAME, SCRIPTS

FLASH = {
    "project_created": "已新建项目。下一步：分析一次你给 AI 的请求。",
    "confirmed": "已保存为使用记录。下一步：点开每条记录，逐项核查。",
    "confirmed_none": "没有采用任何工作，未保存记录。",
    "manual_saved": "已补记。下一步：逐项勾选下面的核查项。",
    "record_saved": "已保存修改。",
    "record_deleted": "已删除记录。",
    "item_added": "已新增核查项。",
    "item_saved": "已保存核查项。",
    "item_deleted": "已删除核查项。",
}

# Agent name the built-in analysis writes; shown to students as plain words.
BUILTIN_AGENT = "scholar-trace-llm"

PROJECT_TYPE_CHOICES = list(Project.Type.choices)
WORK_TYPE_CHOICES = list(WORK_TYPE_LABELS.items())
MAPPING_CHOICES = list(MAPPING_STATUS_LABELS.items())
EXTENT_CHOICES = list(ADOPTION_EXTENT_LABELS.items())
REVIEW_FILTER_CHOICES = [("unchecked", "待核查（未完成）"), *REVIEW_STATUS_LABELS.items()]


def describe_errors(exc: Exception) -> list[str]:
    if isinstance(exc, ValidationError):
        return [f"{format_loc(e['loc']) or '表单'}：{e['msg']}" for e in translate_errors(exc.errors())]
    if isinstance(exc, ServiceError):
        details = [f"{format_loc(e['loc']) or '表单'}：{e['msg']}" for e in exc.errors]
        return [exc.message, *details]
    if isinstance(exc, (llm.LLMNotConfigured, llm.LLMCallFailed)):
        return [str(exc)]
    return ["提交的内容格式无效，请刷新页面后重试。"]


def base_context(request, **extra) -> dict:
    context = {
        "flash": FLASH.get(request.GET.get("msg", "")),
        "work_type_choices": WORK_TYPE_CHOICES,
        "mapping_choices": MAPPING_CHOICES,
        "extent_choices": EXTENT_CHOICES,
        "project_type_choices": PROJECT_TYPE_CHOICES,
    }
    context.update(extra)
    return context


def lines(text: str) -> list[str]:
    return [line.strip() for line in (text or "").splitlines() if line.strip()]


def parse_local_datetime(value: str) -> Optional[datetime]:
    value = (value or "").strip()
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed, timezone.get_current_timezone())
    return parsed


def local_input(value: Optional[datetime]) -> str:
    return timezone.localtime(value).strftime("%Y-%m-%dT%H:%M") if value else ""


def tool_label(agent_name: str) -> str:
    return "ScholarTrace 分析" if agent_name == BUILTIN_AGENT else agent_name


def review_summary(project_id, exclude=None) -> dict:
    """Counts behind the project status strip and the export notice."""
    records = list(repo.query_records(project_id))
    open_rows = [r for r in records if storage.review_progress(r)["status"] != "completed"]
    open_rows.sort(key=lambda r: (r.occurred_at, str(r.id)))
    candidates = [r for r in open_rows if exclude is None or r.id != exclude]
    return {
        "total": len(records), "done": len(records) - len(open_rows), "open": len(open_rows),
        "next": candidates[0] if candidates else None, "open_others": len(candidates),
    }


def get_project_or_404(project_id) -> Project:
    project = repo.get_project(project_id)
    if project is None:
        raise Http404("项目不存在")
    return project


def with_msg(url: str, msg: str) -> str:
    return f"{url}?msg={msg}"


# --- Projects ---------------------------------------------------------------


def home(request):
    return redirect("ui-projects")


def projects_page(request):
    errors, form = [], {}
    if request.method == "POST":
        form = request.POST
        try:
            project = storage.create_project(ProjectInput(
                name=form.get("name", ""), project_type=form.get("project_type", "other"),
                description=form.get("description", ""), requirements=form.get("requirements", ""),
            ))
            return redirect(with_msg(reverse("ui-project", args=[project.id]), "project_created"))
        except (ValidationError, ServiceError) as exc:
            errors = describe_errors(exc)
    projects = list(repo.projects_with_counts())
    for project in projects:
        project.open_count = review_summary(project.id)["open"] if project.record_count else 0
    return render(request, "presentation/projects.html",
                  base_context(request, projects=projects, errors=errors, form=form))


def project_page(request, project_id):
    project = get_project_or_404(project_id)
    filters = {
        "work_type": request.GET.get("work_type") or None,
        "review_status": request.GET.get("review_status") or None,
        "mapping_status": request.GET.get("mapping_status") or None,
        "search": request.GET.get("q") or None,
    }
    errors = []
    try:
        records = storage.list_records(project.id, **filters)
    except ServiceError as exc:
        errors, records = describe_errors(exc), []
    rows = [{"record": r, "progress": storage.review_progress(r)} for r in records]
    pending = extraction.store.for_project(project.id, status="pending")
    return render(request, "presentation/project.html", base_context(
        request, project=project, rows=rows, filters=filters, errors=errors,
        pending_drafts=pending, review_filter_choices=REVIEW_FILTER_CHOICES,
        work_type_labels=WORK_TYPE_LABELS, summary=review_summary(project.id),
        filtered=any(filters.values()),
        chat_imports=project.chat_imports.all()[:10],
    ))


def export_page(request, project_id):
    project = get_project_or_404(project_id)
    try:
        markdown = storage.export_project(project.id, "markdown")
    except ServiceError as exc:
        markdown, errors = "", describe_errors(exc)
    else:
        errors = []
    return render(request, "presentation/export.html", base_context(
        request, project=project, markdown=markdown, errors=errors,
        summary=review_summary(project.id),
        pending_drafts=extraction.store.for_project(project.id, status="pending"),
    ))


# --- Analysis and confirmation ---------------------------------------------


def analyze_page(request, project_id):
    project = get_project_or_404(project_id)
    errors, form = [], {}
    if request.method == "POST":
        form = request.POST
        request_text = form.get("request", "").strip()
        if not request_text:
            errors = ["请填写用户给 AI 的请求。"]
        else:
            try:
                draft = common.analyze_and_store(project, request_text, form.get("context", ""))
                return redirect("ui-draft", operation_id=draft.operation_id)
            except (ServiceError, llm.LLMNotConfigured, llm.LLMCallFailed) as exc:
                errors = describe_errors(exc)
    return render(request, "presentation/analyze.html",
                  base_context(request, project=project, errors=errors, form=form))


def _activity_form(activity, post=None) -> dict:
    key = str(activity.id)
    if post is None:
        return {
            "activity": activity, "key": key, "adopt": True,
            "work_summary": activity.work_summary, "work_type": activity.work_type,
            "mapping_status": activity.mapping_status, "rule_ids": list(activity.matched_rule_ids),
            "reason": activity.reason, "extent": "full", "scope": activity.suggested_scope,
            "review_text": "\n".join(item.text for item in activity.review_items), "note": "",
        }
    return {
        "activity": activity, "key": key, "adopt": post.get(f"adopt_{key}") == "on",
        "work_summary": post.get(f"summary_{key}", ""), "work_type": post.get(f"work_type_{key}", ""),
        "mapping_status": post.get(f"mapping_{key}", ""), "rule_ids": post.getlist(f"rules_{key}"),
        "reason": post.get(f"reason_{key}", ""), "extent": post.get(f"extent_{key}", "full"),
        "scope": post.get(f"scope_{key}", ""), "review_text": post.get(f"review_{key}", ""),
        "note": post.get(f"note_{key}", ""),
    }


def draft_page(request, operation_id):
    try:
        draft = common.require_draft(operation_id)
    except NotFound as exc:
        raise Http404(exc.message)
    project = get_project_or_404(draft.project_id)
    errors = []
    post = request.POST if request.method == "POST" else None
    forms = [_activity_form(a, post) for a in draft.activities]
    if post is not None:
        choices = []
        for form in forms:
            if not form["adopt"]:
                continue
            if form["extent"] == "partial" and form["scope"].strip() == form["activity"].suggested_scope:
                errors.append(f"「{form['work_summary']}」为部分采用，请把采用范围改为实际采用的部分。")
            choices.append({
                "activity_id": form["key"], "adoption_extent": form["extent"],
                "adopted_scope": form["scope"], "work_summary": form["work_summary"],
                "work_type": form["work_type"], "mapping_status": form["mapping_status"],
                "matched_rule_ids": form["rule_ids"], "reason": form["reason"],
                "review_items": lines(form["review_text"]), "note": form["note"],
            })
        if not errors:
            try:
                confirmation = Confirmation(operation_id=draft.operation_id, project_id=draft.project_id,
                                            activities=choices)
                _, records = common.confirm(confirmation)
                msg = "confirmed" if records else "confirmed_none"
                return redirect(with_msg(reverse("ui-project", args=[project.id]), msg))
            except (ValidationError, ServiceError) as exc:
                errors = describe_errors(exc)
        draft = common.require_draft(operation_id)
    saved = [r for r in (repo.get_record(rid) for rid in draft.confirmed_record_ids) if r]
    return render(request, "presentation/draft.html", base_context(
        request, project=project, draft=draft, forms=forms, errors=errors, saved=saved,
        tool=tool_label(draft.agent_name),
        rule_options=common.rule_choices(project.project_type),
    ))


# --- Manual records ---------------------------------------------------------


def manual_page(request, project_id):
    project = get_project_or_404(project_id)
    errors = []
    if request.method == "POST":
        form = request.POST
        try:
            data = ManualRecordInput(
                record_id=form.get("record_id"), operation_id=form.get("operation_id"),
                project_id=project.id, work_summary=form.get("work_summary", ""),
                work_type=form.get("work_type", "unclassified"),
                mapping_status=form.get("mapping_status", "needs_context"),
                matched_rule_ids=form.getlist("rule_ids"), reason=form.get("reason", ""),
                adopted_scope=form.get("adopted_scope", ""),
                adoption_extent=form.get("adoption_extent", "full"),
                agent_name=form.get("agent_name", ""), model_name=form.get("model_name", ""),
                occurred_at=parse_local_datetime(form.get("occurred_at", "")),
                note=form.get("note", ""), review_items=lines(form.get("review_text", "")),
            )
            record = storage.create_manual_record(data, common.catalog().refs())
            return redirect(with_msg(reverse("ui-record", args=[record.id]), "manual_saved"))
        except (ValidationError, ServiceError) as exc:
            errors = describe_errors(exc)
        values = {key: form.get(key, "") for key in form}
        values["rule_ids"] = form.getlist("rule_ids")
    else:
        # Ids are generated once per form so a resubmission is recognised as a retry.
        values = {"record_id": str(uuid.uuid4()), "operation_id": str(uuid.uuid4()),
                  "work_type": "unclassified", "mapping_status": "needs_context",
                  "adoption_extent": "full", "occurred_at": local_input(timezone.now()), "rule_ids": []}
    return render(request, "presentation/manual.html", base_context(
        request, project=project, values=values, errors=errors,
        rule_options=common.rule_choices(project.project_type),
    ))


# --- Record detail and review ----------------------------------------------


def _record_action(request, record_id) -> str:
    form = request.POST
    action = form.get("action")
    version = int(form.get("expected_version") or 0)
    if action == "edit":
        current = storage.get_record_detail(record_id)
        occurred = form.get("occurred_at", "")
        # The form has minute precision; only send the time when the user changed it.
        occurred_at = None if occurred == local_input(current.occurred_at) else parse_local_datetime(occurred)
        patch = RecordPatch(
            expected_version=version, work_summary=form.get("work_summary"),
            work_type=form.get("work_type"), mapping_status=form.get("mapping_status"),
            matched_rule_ids=form.getlist("rule_ids"), reason=form.get("reason", ""),
            adopted_scope=form.get("adopted_scope"), adoption_extent=form.get("adoption_extent"),
            occurred_at=occurred_at, note=form.get("note", ""),
        )
        storage.update_record(record_id, patch, common.catalog().refs())
        return "record_saved"
    if action == "add_item":
        storage.add_review_item(record_id, ReviewItemCreate(expected_version=version, text=form.get("text", "")))
        return "item_added"
    if action == "edit_item":
        storage.update_review_item(record_id, form.get("item_id"), ReviewItemPatch(
            expected_version=version, text=form.get("text"), note=form.get("note", "")))
        return "item_saved"
    if action == "delete_item":
        storage.delete_review_item(record_id, form.get("item_id"), version)
        return "item_deleted"
    raise storage.ValidationFailed(f"未知操作：{action}")


def record_page(request, record_id):
    errors = []
    if request.method == "POST":
        if request.POST.get("action") == "delete":
            try:
                record = storage.get_record_detail(record_id)
                storage.delete_record(record_id, int(request.POST.get("expected_version") or 0))
                return redirect(with_msg(reverse("ui-project", args=[record.project_id]), "record_deleted"))
            except (ServiceError, ValueError) as exc:
                if isinstance(exc, NotFound):
                    raise Http404(str(exc))
                errors = describe_errors(exc)
        else:
            try:
                msg = _record_action(request, record_id)
                return redirect(with_msg(reverse("ui-record", args=[record_id]), msg))
            except NotFound as exc:
                raise Http404(exc.message)
            except (ValidationError, ServiceError, ValueError) as exc:
                errors = describe_errors(exc)
    try:
        record = storage.get_record_detail(record_id)
    except NotFound:
        raise Http404("记录不存在")
    progress = storage.review_progress(record)
    current_rules = [rule.rule_id for rule in record.rules.all()]
    options = common.rule_choices(record.project.project_type)
    known = {ref.rule_id for ref in options}
    return render(request, "presentation/record.html", base_context(
        request, record=record, project=record.project, progress=progress, errors=errors,
        rule_options=options, current_rules=current_rules,
        stale_rules=[r for r in record.rules.all() if r.rule_id not in known],
        occurred_input=local_input(record.occurred_at),
        work_type_label=WORK_TYPE_LABELS[record.work_type],
        mapping_label=MAPPING_STATUS_LABELS[record.mapping_status],
        extent_label=ADOPTION_EXTENT_LABELS[record.adoption_extent],
        tool=tool_label(record.agent_name), summary=review_summary(record.project_id, exclude=record.id),
    ))


@require_GET
def switch_script(request):
    """GET /ui/script?to=hans|hant&next=/ui/... : remember the script, then go back."""
    script = request.GET.get("to")
    if script not in SCRIPTS:
        return HttpResponseBadRequest("to must be hans or hant")
    target = None
    for candidate in (request.GET.get("next"), request.META.get("HTTP_REFERER")):
        if candidate and url_has_allowed_host_and_scheme(
                candidate, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
            target = candidate
            break
    response = redirect(target or "/ui/")
    response.set_cookie(COOKIE_NAME, script, max_age=365 * 24 * 3600, path="/", samesite="Lax")
    return response
