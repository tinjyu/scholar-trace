"""Local tool for the host Agent: fetch instructions and submit analyses.

Usage (server must be running, default http://127.0.0.1:8000):

    python -m apps.extraction.adapter projects
    python -m apps.extraction.adapter prompt --project <project_id>
    python -m apps.extraction.adapter rules [--project-type TYPE] [--full]
    python -m apps.extraction.adapter submit --project <project_id> --file analysis.json \\
        [--agent-name NAME] [--model-name MODEL] [--request-text TEXT]

``rules`` reads the local rules directory (no server needed) and lists the
rule ids an analysis may cite. ``submit`` posts to ``POST /drafts`` and prints the analysis summary plus the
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
from pathlib import Path
from typing import Optional

DEFAULT_SERVER = "http://127.0.0.1:8000"
DEFAULT_RULES_DIR = Path(__file__).resolve().parents[2] / "rules"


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


def list_rules(directory, project_type: str = "") -> list[tuple[dict, dict]]:
    """Return (rule_set, rule) pairs from rules/*.json applicable to project_type."""
    pairs = []
    for path in sorted(Path(directory).glob("*.json")):
        rule_set = json.loads(path.read_text(encoding="utf-8"))
        for rule in rule_set.get("rules", []):
            types = rule.get("applies_to_project_types") or []
            if not project_type or not types or project_type in types:
                pairs.append((rule_set, rule))
    return pairs


def _print_rules(pairs, full: bool) -> None:
    versions = dict.fromkeys(f"{s['rule_set_id']}@{s['version']}" for s, _ in pairs)
    print("# 規則集：" + ("；".join(versions) or "（無）"))
    print("# rule_id\t使用等級\t標題\t適用工作類別\t適用項目類型")
    for _, rule in pairs:
        print("\t".join([
            rule["rule_id"], rule.get("usage_level") or "-", rule["title"],
            ",".join(rule.get("applies_to_work_types") or []) or "-",
            ",".join(rule.get("applies_to_project_types") or []) or "全部",
        ]))
        if full:
            print(f"    原文位置：{rule.get('source_ref', '')}")
            print(f"    條款內容：{rule.get('text', '')}")
            if rule.get("notes"):
                print(f"    備註：{rule['notes']}")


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
    rules = sub.add_parser("rules", help="list citable rules from the local rules directory")
    rules.add_argument("--project-type", default="",
                       help="coursework, paper, thesis or other; omit to list all")
    rules.add_argument("--rules-dir",
                       default=os.environ.get("SCHOLAR_TRACE_RULES_DIR", str(DEFAULT_RULES_DIR)))
    rules.add_argument("--full", action="store_true", help="also print source and rule text")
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
        elif args.command == "rules":
            _print_rules(list_rules(args.rules_dir, args.project_type), args.full)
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
