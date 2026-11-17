"""Local JSON interface (PLAN.md「本地接口草案」).

Write requests must use ``Content-Type: application/json``. Browsers cannot
send that cross-origin without a CORS preflight, which this server never
grants, so the endpoints are CSRF-exempt without accepting form posts from
other sites.
"""

from __future__ import annotations

import functools
import json

from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from pydantic import ValidationError

from apps.contracts import (
    Confirmation,
    DraftSubmission,
    ManualRecordInput,
    ProjectInput,
    RecordPatch,
    ReviewItemCreate,
    ReviewItemPatch,
)
from apps.error_messages import translate_errors
from apps.extraction import llm
from apps.extraction import service as extraction
from apps.extraction.prompt import host_agent_instructions
from apps.extraction.validator import AnalysisError
from apps.storage import repository as repo
from apps.storage import service as storage
from apps.storage.service import ServiceError, ValidationFailed

from . import common


def error_response(status: int, code: str, message: str, errors=None, **extra) -> JsonResponse:
    body = {"error": code, "message": message, **extra}
    if errors:
        body["errors"] = errors
    return JsonResponse(body, status=status, json_dumps_params={"ensure_ascii": False})


def ok(data, status=200) -> JsonResponse:
    return JsonResponse(data, status=status, json_dumps_params={"ensure_ascii": False})


def pydantic_errors(exc: ValidationError) -> list[dict]:
    return translate_errors(exc.errors())


def api(*methods):
    """Method dispatch, JSON body parsing and uniform error responses."""

    def decorator(view):
        @csrf_exempt
        @functools.wraps(view)
        def wrapper(request, *args, **kwargs):
            if request.method not in methods:
                return error_response(405, "method_not_allowed", f"不支持 {request.method}",
                                      allowed=list(methods))
            body = None
            if request.method in ("POST", "PATCH", "PUT") or (request.method == "DELETE" and request.body):
                if request.content_type != "application/json":
                    return error_response(415, "unsupported_media_type", "请使用 application/json")
                try:
                    body = json.loads(request.body or b"{}")
                except (json.JSONDecodeError, UnicodeDecodeError):
                    return error_response(400, "invalid_json", "请求内容不是有效的 JSON")
                if not isinstance(body, dict):
                    return error_response(400, "invalid_json", "请求内容必须是 JSON 对象")
            try:
                return view(request, *args, body=body, **kwargs)
            except ValidationError as exc:
                return error_response(400, "validation_failed", "字段校验失败", pydantic_errors(exc))
            except AnalysisError as exc:
                return error_response(400, "validation_failed", "分析未通过校验", exc.errors)
            except ServiceError as exc:
                return JsonResponse(exc.as_dict(), status=exc.status,
                                    json_dumps_params={"ensure_ascii": False})
            except llm.LLMNotConfigured as exc:
                return error_response(503, "llm_not_configured", str(exc))
            except llm.LLMCallFailed as exc:
                return error_response(502, "llm_failed", str(exc))

        return wrapper

    return decorator


def draft_payload(draft, request) -> dict:
    return {
        **draft.model_dump(mode="json"),
        "confirm_url": common.draft_url(draft, request),
        "summary": extraction.draft_summary(draft),
    }


# --- Projects ---------------------------------------------------------------


@api("GET", "POST")
def projects(request, body):
    if request.method == "POST":
        project = storage.create_project(ProjectInput.model_validate(body))
        return ok({"project": storage.serialize_project(project)}, status=201)
    return ok({"projects": [storage.serialize_project(p) for p in repo.projects_with_counts()]})


@api("GET")
def project_detail(request, project_id, body):
    return ok({"project": storage.serialize_project(storage.require_project(project_id))})


@api("GET")
def analysis_prompt(request, project_id, body):
    project = storage.require_project(project_id)
    rules = common.catalog()
    return ok({
        "project_id": str(project.id),
        "rule_set_id": rules.rule_set_id,
        "rule_version": rules.version,
        "instructions": host_agent_instructions(project, rules),
    })


# --- Drafts -----------------------------------------------------------------


@api("POST")
def drafts(request, body):
    submission = DraftSubmission.model_validate(body)
    project = storage.require_project(submission.project_id)
    draft = extraction.submit_analysis(
        project, submission.analysis, common.catalog(),
        agent_name=submission.agent_name, model_name=submission.model_name,
        request_text=submission.request_text, occurred_at=submission.occurred_at,
    )
    return ok(draft_payload(draft, request), status=201)


@api("POST")
def drafts_analyze(request, body):
    project = storage.require_project(body.get("project_id"))
    request_text = str(body.get("request", "")).strip()
    if not request_text:
        raise ValidationFailed("请提供用户请求", [{"loc": ["request"], "msg": "must not be blank"}])
    draft = common.analyze_and_store(project, request_text, str(body.get("context", "")))
    return ok(draft_payload(draft, request), status=201)


@api("GET")
def draft_detail(request, operation_id, body):
    return ok(draft_payload(common.require_draft(operation_id), request))


# --- Records ----------------------------------------------------------------


@api("POST")
def records_confirm(request, body):
    _, records = common.confirm(Confirmation.model_validate(body))
    return ok({"records": [storage.serialize_record(storage.get_record_detail(r.id)) for r in records]},
              status=201)


@api("GET")
def project_records(request, project_id, body):
    params = request.GET
    filters = {
        "work_type": params.get("work_type") or None,
        "mapping_status": params.get("mapping_status") or None,
        "review_status": params.get("review_status") or None,
        "operation_id": params.get("operation_id") or None,
        "search": params.get("q") or None,
    }
    records = storage.list_records(project_id, **filters)
    return ok({"project_id": str(project_id), "count": len(records),
               "records": [storage.serialize_record(r) for r in records]})


@api("POST")
def records_manual(request, body):
    record = storage.create_manual_record(ManualRecordInput.model_validate(body), common.catalog().refs())
    return ok({"record": storage.serialize_record(storage.get_record_detail(record.id))}, status=201)


def _expected_version(request, body):
    raw = (body or {}).get("expected_version", request.GET.get("expected_version"))
    if raw in (None, ""):
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        raise ValidationFailed("expected_version 必须是整数",
                               [{"loc": ["expected_version"], "msg": "invalid integer"}])


@api("GET", "PATCH", "DELETE")
def record_detail(request, record_id, body):
    if request.method == "DELETE":
        storage.delete_record(record_id, _expected_version(request, body))
        return HttpResponse(status=204)
    if request.method == "PATCH":
        storage.update_record(record_id, RecordPatch.model_validate(body), common.catalog().refs())
    return ok({"record": storage.serialize_record(storage.get_record_detail(record_id))})


@api("POST")
def review_items(request, record_id, body):
    record, item = storage.add_review_item(record_id, ReviewItemCreate.model_validate(body))
    return ok({"item": storage.serialize_review_item(item),
               "record": storage.serialize_record(storage.get_record_detail(record.id))}, status=201)


@api("PATCH", "DELETE")
def review_item_detail(request, record_id, item_id, body):
    if request.method == "DELETE":
        version = _expected_version(request, body)
        if version is None:
            raise ValidationFailed("缺少 expected_version", [{"loc": ["expected_version"], "msg": "required"}])
        record = storage.delete_review_item(record_id, item_id, version)
        return ok({"record": storage.serialize_record(storage.get_record_detail(record.id))})
    record, item = storage.update_review_item(record_id, item_id, ReviewItemPatch.model_validate(body))
    return ok({"item": storage.serialize_review_item(item),
               "record": storage.serialize_record(storage.get_record_detail(record.id))})


# --- Export -----------------------------------------------------------------


@api("GET")
def project_export(request, project_id, body):
    fmt = request.GET.get("format", "markdown")
    fmt = {"md": "markdown", "markdown": "markdown", "json": "json"}.get(fmt, fmt)
    content = storage.export_project(project_id, fmt)
    content_type = "application/json" if fmt == "json" else "text/markdown"
    response = HttpResponse(content, content_type=f"{content_type}; charset=utf-8")
    if request.GET.get("download"):
        ext = "json" if fmt == "json" else "md"
        response["Content-Disposition"] = f'attachment; filename="scholartrace-{project_id}.{ext}"'
    return response
