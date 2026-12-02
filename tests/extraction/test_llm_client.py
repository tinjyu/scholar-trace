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
            "deepseek-chat": 0,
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
