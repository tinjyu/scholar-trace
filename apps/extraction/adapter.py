"""Local tool for the host Agent: fetch instructions and submit analyses.

Usage (server must be running, default http://127.0.0.1:8000):

    python -m apps.extraction.adapter projects
    python -m apps.extraction.adapter prompt --project <project_id>
    python -m apps.extraction.adapter submit --project <project_id> --file analysis.json \\
        [--agent-name NAME] [--model-name MODEL] [--request-text TEXT]

``submit`` posts to ``POST /drafts`` and prints the analysis summary plus the
confirmation page link. Exit code 2 means the analysis failed validation; the
field errors are printed so the Agent can fix the JSON and resubmit.

This module only uses the standard library and does not configure Django.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from typing import Optional

DEFAULT_SERVER = "http://127.0.0.1:8000"


class AdapterError(RuntimeError):
    def __init__(self, message: str, status: int = 0, payload: Optional[dict] = None):
        super().__init__(message)
        self.status = status
        self.payload = payload or {}


def request(server: str, method: str, path: str, body: Optional[dict] = None, timeout: float = 30):
    url = server.rstrip("/") + path
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json",
                                          "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            raw = response.read().decode("utf-8")
            content_type = response.headers.get("Content-Type", "")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = {"message": raw}
        raise AdapterError(payload.get("message", str(exc)), exc.code, payload) from exc
    except urllib.error.URLError as exc:
        raise AdapterError(f"無法連接 ScholarTrace 服務 {url}：{exc.reason}") from exc
    if "json" in content_type:
        return json.loads(raw)
    return raw


def read_analysis(path: str):
    text = sys.stdin.read() if path == "-" else open(path, encoding="utf-8").read()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # Let the server clean up fences or stray tokens and report errors.
        return text


def submit(server: str, project_id: str, analysis, *, agent_name: str = "", model_name: str = "",
           request_text: str = "") -> dict:
    return request(server, "POST", "/drafts", {
        "project_id": project_id,
        "analysis": analysis,
        "agent_name": agent_name,
        "model_name": model_name,
        "request_text": request_text,
    })


def _format_errors(payload: dict) -> str:
    lines = [payload.get("message", "提交失敗")]
    for error in payload.get("errors", []):
        loc = ".".join(str(p) for p in error.get("loc", [])) or "(root)"
        lines.append(f"  - {loc}: {error.get('msg')}")
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m apps.extraction.adapter",
                                     description="ScholarTrace Agent adapter")
    parser.add_argument("--server", default=os.environ.get("SCHOLAR_TRACE_URL", DEFAULT_SERVER))
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("projects", help="list projects")
    prompt = sub.add_parser("prompt", help="print analysis instructions for a project")
    prompt.add_argument("--project", required=True)
    send = sub.add_parser("submit", help="submit an analysis JSON file")
    send.add_argument("--project", required=True)
    send.add_argument("--file", required=True, help="analysis JSON file, or - for stdin")
    send.add_argument("--agent-name", default=os.environ.get("SCHOLAR_TRACE_AGENT_NAME", ""))
    send.add_argument("--model-name", default=os.environ.get("SCHOLAR_TRACE_MODEL_NAME", ""))
    send.add_argument("--request-text", default="")
    send.add_argument("--json", action="store_true", help="print the full JSON response")
    args = parser.parse_args(argv)

    try:
        if args.command == "projects":
            for project in request(args.server, "GET", "/projects")["projects"]:
                print(f"{project['id']}\t{project['project_type']}\t{project['name']}")
        elif args.command == "prompt":
            data = request(args.server, "GET", f"/projects/{args.project}/analysis-prompt")
            print(data["instructions"])
        else:
            result = submit(args.server, args.project, read_analysis(args.file),
                            agent_name=args.agent_name, model_name=args.model_name,
                            request_text=args.request_text)
            if args.json:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            else:
                print(result["summary"])
                print(f"請開啟確認頁，勾選實際採用的工作：{result['confirm_url']}")
    except AdapterError as exc:
        print(_format_errors(exc.payload) if exc.payload else str(exc), file=sys.stderr)
        return 2 if exc.status in (400, 422) else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
