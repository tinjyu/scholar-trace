"""Exercise SDK requests and analysis validation without network access."""

import json
from pathlib import Path
from unittest import mock

import httpx2 as httpx
from django.test import SimpleTestCase
from openai import OpenAI

from apps.extraction import llm, rules
from tests.extraction.test_extraction import FakeProject


FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


class LLMClientCompatibilityTests(SimpleTestCase):
    def test_provider_errors_are_classified_and_redacted(self):
        secret = "test-secret-key"
        model = "SCHOLAR_TRACE_LLM_MODEL"
        key = "SCHOLAR_TRACE_LLM_API_KEY"
        cases = [
            (400, "model not found: deepseek-chat", model),
            (400, {"type": "invalid_request_error", "message": "model not found: deepseek-chat"}, model),
            (400, {"code": 400, "message": "model not found: deepseek-chat"}, model),
            (400, {"code": "model_not_found"}, model),
            (404, {"code": "model_not_found"}, model),
            (404, {"message": "The model `custom` does not exist"}, model),
            (401, "Unauthorized", key),
            (403, {"code": "invalid_api_key"}, key),
            (403, "Forbidden", None),
            (400, {"code": "context_length_exceeded", "message": "model not found"}, None),
            (400, "Unsupported parameter: temperature", None),
            (404, "Not Found", None),
            (429, {"code": "model_not_found"}, None),
            (503, "model not found: custom", None),
            (None, "timeout", None),
        ]
        config = llm.LLMConfig("https://example.invalid/v1", secret, "deepseek-chat")
        for status, body, setting in cases:
            with self.subTest(status=status, body=body):
                def respond(request):
                    if status is None:
                        raise httpx.ReadTimeout(secret, request=request)
                    if isinstance(body, str):
                        return httpx.Response(status, text=f"{body} {secret}")
                    return httpx.Response(status, json={"error": {**body, "detail": secret}})

                with OpenAI(base_url=config.base_url, api_key=secret, max_retries=0,
                            http_client=httpx.Client(transport=httpx.MockTransport(respond))) as sdk:
                    with mock.patch("openai.OpenAI", return_value=sdk):
                        client = llm.LLMClient(config)
                    with self.assertRaises(llm.LLMCallFailed) as caught:
                        client.complete([{"role": "user", "content": "test"}])
                error = caught.exception
                self.assertNotIn(secret, str(error))
                self.assertNotIn("deepseek-flash", str(error))
                if setting:
                    self.assertIsInstance(error, llm.LLMConfigurationError)
                    self.assertIn(setting, str(error))
                else:
                    self.assertNotIsInstance(error, llm.LLMConfigurationError)

    def test_old_deepseek_model_has_an_actionable_hint_on_official_endpoint(self):
        def respond(request):
            self.assertEqual(request.url.path, "/chat/completions")
            self.assertEqual(json.loads(request.content)["model"], "deepseek-chat")
            return httpx.Response(400, json={"error": {
                "message": "model not found: deepseek-chat", "type": "invalid_request_error",
                "code": "invalid_request_error",
            }})

        config = llm.LLMConfig("https://api.deepseek.com", "test-key", "deepseek-chat")
        with OpenAI(base_url=config.base_url, api_key=config.api_key,
                    http_client=httpx.Client(transport=httpx.MockTransport(respond))) as sdk:
            with mock.patch("openai.OpenAI", return_value=sdk):
                client = llm.LLMClient(config)
            with self.assertRaisesRegex(llm.LLMConfigurationError, "deepseek-chat 改为 deepseek-flash"):
                client.complete([{"role": "user", "content": "test"}])

    def test_json_analysis_through_the_sdk_for_gpt6_and_existing_providers(self):
        output = (FIXTURES / "analysis" / "compound.json").read_text(encoding="utf-8")
        catalog = rules.load_catalog(FIXTURES / "rules")
        models = {
            "gpt-6-sol": None,
            "gpt-6-luna": None,
            "gpt-6.1-sol": None,
            "gpt-6.2-sol": None,
            "gpt-6.2-astra": None,
            "gpt-4o-mini": 0,
            "deepseek-flash": 0,
            "qwen2.5:14b": 0,
        }
        for model, temperature in models.items():
            with self.subTest(model=model):
                requests = []

                def respond(request):
                    requests.append(request)
                    body = json.loads(request.content)
                    self.assertEqual(request.url.path, "/v1/chat/completions")
                    self.assertEqual(body["model"], model)
                    self.assertEqual(body["response_format"], {"type": "json_object"})
                    self.assertEqual([m["role"] for m in body["messages"]], ["system", "user"])
                    if temperature is None and "temperature" in body:
                        return httpx.Response(400, json={"error": {
                            "message": "Unsupported parameter: temperature",
                            "type": "invalid_request_error", "param": "temperature",
                            "code": "unsupported_parameter",
                        }})
                    if temperature is not None:
                        self.assertEqual(body["temperature"], temperature)
                    return httpx.Response(200, json={
                        "id": "test-completion", "object": "chat.completion",
                        "created": 0, "model": model,
                        "choices": [{"index": 0, "finish_reason": "stop",
                                     "message": {"role": "assistant", "content": output}}],
                    })

                transport = httpx.MockTransport(respond)
                with OpenAI(base_url="https://example.invalid/v1", api_key="test-key",
                            http_client=httpx.Client(transport=transport)) as sdk:
                    with mock.patch("openai.OpenAI", return_value=sdk):
                        client = llm.LLMClient(llm.LLMConfig(
                            base_url="https://example.invalid/v1", api_key="test-key", model=model,
                        ))
                    outcome = llm.analyze(FakeProject(), catalog, "整理文獻並潤色第 2 節",
                                          complete=client.complete, model_name=client.model)
                self.assertEqual(len(requests), 1)
                self.assertEqual(outcome.model_name, model)
                self.assertEqual(len(outcome.analysis.activities), 2)
                self.assertEqual(outcome.attempts, 1)
