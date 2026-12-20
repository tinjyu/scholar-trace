"""Upload, inspect, analyse and confirm exported conversations."""

from collections import Counter

from django.core.paginator import Paginator
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods
from pydantic import ValidationError

from apps.contracts import Confirmation, DraftBatch, WORK_TYPE_LABELS
from apps.extraction import llm
from apps.importing import service
from apps.importing.parser import ImportFormatError, MAX_UPLOAD_BYTES
from apps.importing.format_guide import AGENT_EXPORT_PROMPT, COMMON_FORMATS, EXPORT_EXAMPLE_JSON
from apps.storage.models import ChatImport, ImportChunk
from apps.storage.service import ServiceError

from . import common, pages


def _batch(project_id, batch_id):
    return get_object_or_404(ChatImport.objects.select_related("project"), pk=batch_id, project_id=project_id)


def progress(batch):
    chunks = list(ImportChunk.objects.filter(conversation__batch=batch).values("status", "draft_data", "ignored_activity_ids"))
    counts = Counter(c["status"] for c in chunks)
    candidates = sum(len(c["draft_data"].get("activities", [])) for c in chunks)
    confirmed = sum(len(c["draft_data"].get("confirmed_record_ids", [])) for c in chunks)
    ignored = sum(len(c["ignored_activity_ids"]) for c in chunks)
    return {
        "total": len(chunks), "done": counts[ImportChunk.Status.DONE],
        "skipped": counts[ImportChunk.Status.SKIPPED], "paused": counts[ImportChunk.Status.PAUSED],
        "failed": counts[ImportChunk.Status.FAILED], "pending": counts[ImportChunk.Status.PENDING],
        "running": counts[ImportChunk.Status.RUNNING], "queued": counts[ImportChunk.Status.QUEUED],
        "active": bool(counts[ImportChunk.Status.RUNNING] + counts[ImportChunk.Status.QUEUED]),
        "candidates": candidates, "confirmed": confirmed, "ignored": ignored,
        "unconfirmed": max(0, candidates - confirmed - ignored),
    }


@require_http_methods(["GET", "POST"])
def upload(request, project_id):
    project = pages.get_project_or_404(project_id)
    if request.method == "GET" and request.GET.get("download") in ("instructions", "example"):
        instructions = request.GET["download"] == "instructions"
        response = HttpResponse(
            AGENT_EXPORT_PROMPT if instructions else EXPORT_EXAMPLE_JSON,
            content_type=("text/plain" if instructions else "application/json") + "; charset=utf-8",
        )
        filename = "scholar-trace-export-instructions.txt" if instructions else "scholar-trace-chat-example.json"
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response
    errors = []
    if request.method == "POST":
        uploaded = request.FILES.get("transcript")
        try:
            if uploaded is None:
                raise ImportFormatError("请选择聊天工具导出的文件。")
            if uploaded.size > MAX_UPLOAD_BYTES:
                raise ImportFormatError("单个上传文件不能超过 10 MiB。")
            batch, created = service.create_import(
                project, uploaded.name, uploaded.read(MAX_UPLOAD_BYTES + 1),
                context=request.POST.get("context", "").strip(),
                source_tool=request.POST.get("source_tool", "").strip()[:120],
                source_model=request.POST.get("source_model", "").strip()[:200],
            )
            url = reverse("ui-import", args=[project.id, batch.id])
            return redirect(url + ("?duplicate=1" if not created else ""))
        except ImportFormatError as exc:
            errors = [str(exc)]
    return render(request, "presentation/import_upload.html", pages.base_context(
        request, project=project, errors=errors, form=request.POST,
        common_formats=COMMON_FORMATS, agent_export_prompt=AGENT_EXPORT_PROMPT,
    ))


def _review(batch, post):
    ids = set(post.getlist("activity_ids"))
    if not ids:
        raise ImportFormatError("请先勾选需要采用或忽略的活动。")
    found, actions = set(), []
    for chunk in ImportChunk.objects.filter(conversation__batch=batch).exclude(draft_data={}):
        draft = DraftBatch.model_validate(chunk.draft_data)
        selected = [activity for activity in draft.activities if str(activity.id) in ids]
        if not selected:
            continue
        found.update(str(a.id) for a in selected)
        choices = []
        for activity in selected:
            aid = str(activity.id)
            if activity.id in draft.confirmed_record_ids:
                raise ImportFormatError("所选活动已保存，请到使用记录中修改。")
            if post.get("action") == "confirm":
                extent = post.get(f"extent_{aid}", "full")
                scope = post.get(f"scope_{aid}", "").strip()
                if not scope:
                    raise ImportFormatError(f"请填写「{activity.work_summary}」的实际采用范围。")
                if extent == "partial" and scope == activity.suggested_scope:
                    raise ImportFormatError("部分采用时，请把范围改为你实际使用的部分。")
                choices.append({"activity_id": activity.id, "adopted_scope": scope, "adoption_extent": extent})
        actions.append((chunk, draft, selected, Confirmation(
            project_id=batch.project_id, operation_id=draft.operation_id, activities=choices)))
    if found != ids:
        raise ImportFormatError("所选活动不属于这次导入，请刷新页面后重试。")
    with transaction.atomic():
        for chunk, draft, selected, confirmation in actions:
            if post.get("action") == "confirm":
                common.confirm(confirmation)
                remaining_ignored = [mid for mid in chunk.ignored_activity_ids if mid not in ids]
                ImportChunk.objects.filter(pk=chunk.id).update(ignored_activity_ids=remaining_ignored)
            else:
                # Lock the row so concurrent confirmation/ignore operations cannot lose each other's state.
                locked = ImportChunk.objects.select_for_update().get(pk=chunk.id)
                confirmed = set(locked.draft_data.get("confirmed_record_ids", []))
                ignored = set(locked.ignored_activity_ids)
                ignored.update(str(a.id) for a in selected if str(a.id) not in confirmed)
                locked.ignored_activity_ids = sorted(ignored)
                locked.save(update_fields=["ignored_activity_ids"])


@require_http_methods(["GET", "POST"])
def detail(request, project_id, batch_id):
    batch = _batch(project_id, batch_id)
    service.recover_interrupted(batch.id)
    errors, message = [], ""
    if request.method == "POST":
        try:
            action = request.POST.get("action")
            if action == "start":
                selected = request.POST.getlist("conversation_ids")
                allowed = {str(cid) for cid in batch.conversations.values_list("id", flat=True)}
                if not selected or not set(selected) <= allowed:
                    raise ImportFormatError("请选择这次导入中要分析的会话。")
                service.start_import(batch.id, conversation_ids=selected)
                return redirect(reverse("ui-import", args=[project_id, batch.id]))
            if action in ("confirm", "ignore"):
                _review(batch, request.POST)
                message = "已保存选中的活动，请到使用记录逐项核查。" if action == "confirm" else "已忽略选中的活动。"
            else:
                raise ImportFormatError("未知操作。")
        except (ImportFormatError, llm.LLMNotConfigured, ValidationError, ServiceError) as exc:
            errors = [str(exc)] if isinstance(exc, ImportFormatError) else pages.describe_errors(exc)
    chunks = ImportChunk.objects.filter(conversation__batch=batch).select_related("conversation")
    page_number = request.GET.get("page")
    if request.GET.get("chunk"):
        chunk_ids = [str(cid) for cid in chunks.values_list("id", flat=True)]
        if request.GET["chunk"] in chunk_ids:
            page_number = chunk_ids.index(request.GET["chunk"]) // 8 + 1
    page = Paginator(chunks, 8).get_page(page_number)
    rows = []
    for chunk in page:
        activities = []
        if chunk.draft_data:
            draft = DraftBatch.model_validate(chunk.draft_data)
            for activity in draft.activities:
                activities.append({
                    "activity": activity, "type_label": WORK_TYPE_LABELS[activity.work_type],
                    "saved": activity.id in draft.confirmed_record_ids,
                    "ignored": str(activity.id) in chunk.ignored_activity_ids,
                })
        rows.append({"chunk": chunk, "activities": activities})
    conversations = list(batch.conversations.all())
    return render(request, "presentation/import_detail.html", pages.base_context(
        request, project=batch.project, batch=batch, conversations=conversations,
        message_count=sum(len(c.messages) for c in conversations), errors=errors,
        message=message, rows=rows, pagination=page, progress=progress(batch),
        duplicate=request.GET.get("duplicate") == "1",
    ))


@require_GET
def status(request, project_id, batch_id):
    batch = _batch(project_id, batch_id)
    service.recover_interrupted(batch.id)
    return JsonResponse(progress(batch))
