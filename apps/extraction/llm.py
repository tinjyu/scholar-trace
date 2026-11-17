"""OpenAI-compatible client that stands in for the host Agent.

Used by ``POST /drafts/analyze`` for demos and by ``scripts/run_cases.py`` for
rollouts. Configuration is read only from environment variables:

- SCHOLAR_TRACE_LLM_BASE_URL
- SCHOLAR_TRACE_LLM_API_KEY
- SCHOLAR_TRACE_LLM_MODEL
- SCHOLAR_TRACE_LLM_TIMEOUT (seconds, optional)
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Callable, Optional

from apps.contracts import AnalysisResult

from .prompt import build_messages, correction_message
from .rules import RuleCatalog
from .validator import AnalysisError, validate_analysis


class LLMNotConfigured(RuntimeError):
    pass


class LLMCallFailed(RuntimeError):
    pass


@dataclass
class LLMConfig:
    base_url: str
    api_key: str
    model: str
    timeout: float = 120.0

    @classmethod
    def from_env(cls) -> "LLMConfig":
        values = {name: os.environ.get(f"SCHOLAR_TRACE_LLM_{name.upper()}", "").strip()
                  for name in ("base_url", "api_key", "model")}
        missing = [f"SCHOLAR_TRACE_LLM_{k.upper()}" for k, v in values.items() if not v]
        if missing:
            raise LLMNotConfigured("未設定 LLM 環境變數：" + ", ".join(missing))
        timeout = float(os.environ.get("SCHOLAR_TRACE_LLM_TIMEOUT", "120"))
        return cls(timeout=timeout, **values)


class LLMClient:
    def __init__(self, config: Optional[LLMConfig] = None):
        from openai import OpenAI

        self.config = config or LLMConfig.from_env()
        self._client = OpenAI(
            base_url=self.config.base_url, api_key=self.config.api_key,
            timeout=self.config.timeout, max_retries=2,
        )

    @property
    def model(self) -> str:
        return self.config.model

    def complete(self, messages: list[dict]) -> str:
        try:
            response = self._client.chat.completions.create(
                model=self.config.model,
                messages=messages,
                response_format={"type": "json_object"},
                temperature=0,
            )
        except Exception as exc:  # network / API errors from the SDK
            raise LLMCallFailed(f"LLM 呼叫失敗：{exc}") from exc
        return response.choices[0].message.content or ""


@dataclass
class AnalysisOutcome:
    analysis: Optional[AnalysisResult]
    model_name: str
    raw_outputs: list[str] = field(default_factory=list)
    errors: list[list[dict]] = field(default_factory=list)

    @property
    def attempts(self) -> int:
        return len(self.raw_outputs)


def analyze(
    project,
    catalog: RuleCatalog,
    request_text: str,
    context: str = "",
    *,
    complete: Optional[Callable[[list[dict]], str]] = None,
    model_name: str = "",
    max_attempts: int = 2,
) -> AnalysisOutcome:
    """Ask the model for an analysis; retry once with validation errors."""
    if complete is None:
        client = LLMClient()
        complete, model_name = client.complete, client.model
    messages = build_messages(project, catalog, request_text, context)
    outcome = AnalysisOutcome(analysis=None, model_name=model_name)
    for _ in range(max_attempts):
        raw = complete(messages)
        outcome.raw_outputs.append(raw)
        try:
            outcome.analysis = validate_analysis(raw, catalog, project.project_type)
            return outcome
        except AnalysisError as exc:
            outcome.errors.append(exc.errors)
            messages = [
                *messages,
                {"role": "assistant", "content": raw},
                {"role": "user", "content": correction_message(exc.errors)},
            ]
    return outcome
