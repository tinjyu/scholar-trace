"""Helpers shared by the JSON API and the HTML pages."""

from __future__ import annotations

from typing import Optional

from django.urls import reverse

from apps.contracts import Confirmation, DraftBatch
from apps.extraction import llm
from apps.extraction import service as extraction
from apps.extraction.rules import load_catalog
from apps.storage import service as storage
from apps.storage.service import NotFound, ValidationFailed
from apps.importing.service import save_confirmation, source_note, stored_draft


def catalog():
    return load_catalog()


def require_draft(operation_id) -> DraftBatch:
    draft, _ = stored_draft(operation_id)
    draft = draft or extraction.store.get(operation_id)
    if draft is None:
        raise NotFound("草稿不存在或服务已重启；请重新提交分析或手动补记。")
    return draft


def confirm(confirmation: Confirmation):
    draft = require_draft(confirmation.operation_id)
    _, chunk = stored_draft(confirmation.operation_id)
    if chunk:
        choices = []
        for choice in confirmation.activities:
            try:
                activity = draft.activity(choice.activity_id)
            except KeyError as exc:
                raise ValidationFailed("候选活动不存在或不属于此草稿。") from exc
            note = source_note(chunk, activity)
            choices.append(choice.model_copy(update={"note": choice.note if note in choice.note else
                                                     "\n".join(filter(None, [choice.note, note]))}))
        confirmation = confirmation.model_copy(update={"activities": choices})
    records = storage.confirm_draft(draft, confirmation, catalog().refs(),
                                   **({"source": "import", "import_chunk_id": chunk.id} if chunk else {}))
    extraction.store.mark_confirmed(draft.operation_id, [r.id for r in records])
    if chunk:
        save_confirmation(draft.operation_id, [r.id for r in records])
    return draft, records


def analyze_and_store(project, request_text: str, context: str = "",
                      *, complete=None, model_name: str = "") -> DraftBatch:
    """Run the LLM stand-in for the host Agent and keep the resulting draft."""
    rules = catalog()
    outcome = llm.analyze(project, rules, request_text, context,
                          complete=complete, model_name=model_name)
    if outcome.analysis is None:
        raise ValidationFailed("模型输出两次均未通过校验", outcome.errors[-1])
    draft = extraction.build_draft(
        project, outcome.analysis, rules, agent_name="scholar-trace-llm",
        model_name=outcome.model_name, request_text=request_text,
    )
    return extraction.store.put(draft)


def draft_url(draft: DraftBatch, request=None) -> str:
    url = reverse("ui-draft", args=[draft.operation_id])
    return request.build_absolute_uri(url) if request is not None else url


def rule_choices(project_type: Optional[str]):
    return [entry.ref() for entry in catalog().for_project(project_type)]
