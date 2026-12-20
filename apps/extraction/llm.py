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
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

from apps.contracts import AnalysisResult

from .prompt import build_messages, correction_message
from .rules import RuleCatalog
from .validator import AnalysisError, validate_analysis


class LLMNotConfigured(RuntimeError):
    pass


class LLMCallFailed(RuntimeError):
    pass


class LLMConfigurationError(LLMCallFailed):
    """The provider rejected credentials or the selected model."""


def _provider_error(exc: Exception, config: LLMConfig) -> LLMCallFailed:
    # SDK messages can contain request data and fragments of credentials.
    status = getattr(exc, "status_code", None)
    body = getattr(exc, "body", None)
    details = body if isinstance(body, dict) else {}
    code = str(getattr(exc, "code", None) or details.get("code") or details.get("type") or "").lower()
    if status == 401 or (
        status in (400, 403) and code in ("invalid_api_key", "authentication_error")
    ):
        return LLMConfigurationError(
            f"模型服务认证失败（HTTP {status}），请检查 SCHOLAR_TRACE_LLM_API_KEY 是否有效，"
            "以及 SCHOLAR_TRACE_LLM_BASE_URL 是否对应同一服务商。"
        )
    if status in (400, 404):
        message = body if isinstance(body, str) else str(details.get("message", ""))
        if code in ("model_not_found", "model_not_exist", "invalid_model", "unknown_model") or (
            code in ("", str(status), "invalid_request_error", "not_found_error")
            and re.match(r"\s*(?:model not found\b|(?:the )?model(?: .+?)? does not exist\b)", message, re.I)
        ):
            hint = (
                f"模型不存在或当前账号无权使用（HTTP {status}）。请检查 SCHOLAR_TRACE_LLM_MODEL "
                "是否为 SCHOLAR_TRACE_LLM_BASE_URL 对应服务商提供的可用模型 ID。"
            )
            if config.model == "deepseek-chat" and urlsplit(config.base_url).hostname == "api.deepseek.com":
                hint += "使用 DeepSeek 官方接口时，请将 deepseek-chat 改为 deepseek-flash 并重启服务。"
            return LLMConfigurationError(hint)
    if isinstance(status, int):
        return LLMCallFailed(f"LLM 调用失败（HTTP {status}），请检查服务状态和请求参数。")
    return LLMCallFailed("LLM 调用失败，请检查网络连接和服务状态。")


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
            raise LLMNotConfigured("未设置 LLM 环境变量：" + ", ".join(missing))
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
        # GPT-6 models reject sampling parameters such as temperature.
        options = {} if self.config.model.startswith("gpt-6") else {"temperature": 0}
        try:
            response = self._client.chat.completions.create(
                model=self.config.model,
                messages=messages,
                response_format={"type": "json_object"},
                **options,
            )
        except Exception as exc:  # network / API errors from the SDK
            raise _provider_error(exc, self.config) from None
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
    on_event: Optional[Callable[[dict[str, Any]], None]] = None,
) -> AnalysisOutcome:
    """Ask the model for an analysis; retry once with validation errors.

    ``on_event`` (optional) receives the conversation as it happens, one dict
    per event, in order:

    - ``{"type": "message", "attempt": 0, "role": "system"|"user", "content"}``
      for the initial messages;
    - ``{"type": "response", "attempt": n, "content"}`` for each model reply;
    - ``{"type": "validation", "attempt": n, "ok", "errors"}`` after each reply;
    - ``{"type": "message", "attempt": n, "role": "user", "content",
      "correction": True}`` when validation errors are sent back for a retry.

    Events only carry message text, never client configuration (API key,
    base URL). Without ``on_event`` the behaviour is unchanged.
    """
    emit = on_event or (lambda event: None)
    if complete is None:
        client = LLMClient()
        complete, model_name = client.complete, client.model
    messages = build_messages(project, catalog, request_text, context)
    for message in messages:
        emit({"type": "message", "attempt": 0, "role": message["role"],
              "content": message["content"]})
    outcome = AnalysisOutcome(analysis=None, model_name=model_name)
    for attempt in range(1, max_attempts + 1):
        raw = complete(messages)
        outcome.raw_outputs.append(raw)
        emit({"type": "response", "attempt": attempt, "content": raw})
        try:
            outcome.analysis = validate_analysis(raw, catalog, project.project_type)
            emit({"type": "validation", "attempt": attempt, "ok": True, "errors": []})
            return outcome
        except AnalysisError as exc:
            outcome.errors.append(exc.errors)
            emit({"type": "validation", "attempt": attempt, "ok": False, "errors": exc.errors})
            if attempt == max_attempts:
                break
            correction = correction_message(exc.errors)
            emit({"type": "message", "attempt": attempt, "role": "user",
                  "content": correction, "correction": True})
            messages = [
                *messages,
                {"role": "assistant", "content": raw},
                {"role": "user", "content": correction},
            ]
    return outcome
