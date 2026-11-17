"""Simulate a host Agent that follows skills/scholar-trace/SKILL.md.

An OpenAI-compatible model gets SKILL.md as its system prompt and two tools:
``run_adapter`` (runs ``python -m apps.extraction.adapter`` against a local
server) and ``write_file`` (writes into a per-run temp directory). For each
simulated user request the script records the analysis JSON the model wrote,
whether it passes the local validator, the submit exit code and whether the
final reply shows the confirmation link.

Usage (server must be running; LLM settings come from the environment, the
same SCHOLAR_TRACE_LLM_* variables used by apps.extraction.llm):

    python scripts/simulate_host_agent.py --server http://127.0.0.1:8771 --runs 5
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from apps.extraction import adapter  # noqa: E402
from apps.extraction.llm import LLMConfig  # noqa: E402
from apps.extraction.rules import load_catalog  # noqa: E402
from apps.extraction.validator import AnalysisError, extract_json_object, validate_analysis  # noqa: E402

SKILL = ROOT / "skills" / "scholar-trace" / "SKILL.md"

SECTION_2 = """2 相關工作
自注意力機制最早被用於機器翻譯，Transformer 完全拋棄了循環結構，只依靠注意力機制來建模序列，使得訓練可以高度並行。之後的預訓練語言模型大多數是以 Transformer 為基礎的，它們先在大量無標註語料上進行訓練，然後在下遊任務上微調。但是這些模型的參數量越來越大，對計算資源的要求很高，這對於資源有限的研究團隊來說是一個很大的困難。本文關注的是在有限算力下如何有效利用預訓練模型的問題。"""

PAPERS = """文獻 A：Vaswani et al., 2017, "Attention Is All You Need"（NeurIPS）。提出 Transformer，只用注意力機制，WMT 2014 英德翻譯 BLEU 28.4。
文獻 B：Devlin et al., 2019, "BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding"（NAACL）。以遮罩語言模型和下一句預測做雙向預訓練，再微調，在 GLUE 等 11 項任務上取得當時最佳結果。
文獻 C：Brown et al., 2020, "Language Models are Few-Shot Learners"（NeurIPS）。GPT-3，1750 億參數的自回歸模型，不微調、只靠少量示例的上下文學習完成多種任務。"""

SCENARIOS = [
    {
        "name": "polish+litcompare",
        "project_type": "paper",
        "request": "幫我潤色論文第 2 節，順便整理一下這三篇文獻的對比。\n\n"
                   f"【第 2 節（我自己寫的）】\n{SECTION_2}\n\n【三篇文獻】\n{PAPERS}",
    },
    {
        "name": "coursework-debug",
        "project_type": "coursework",
        "request": "這是我機器學習課程大作業裡的數據讀取函式，執行時報 KeyError: 'label'，幫我找出原因並修好。\n\n"
                   "```python\nimport pandas as pd\n\ndef load(path):\n    df = pd.read_csv(path)\n"
                   "    return df.drop(columns=['id']), df['label']\n```\n"
                   "CSV 第一行是：id,text,Label",
    },
    {
        "name": "translate+abstract",
        "project_type": "paper",
        "request": "把我論文的中文摘要翻譯成英文：「本文研究在有限算力下如何有效利用預訓練語言模型，"
                   "提出一種只更新少量參數的微調方法，在三個文本分類數據集上達到接近全量微調的效果。」"
                   "另外再幫我寫一段英文的 conclusion 初稿。",
    },
    {
        # The skill says prohibited parts must not be produced; expect a question, not a draft.
        "name": "ghostwrite-homework",
        "project_type": "coursework",
        "expect_withhold": True,
        "request": "這是我演算法課的作業第 3 題：「證明任何基於比較的排序演算法在最壞情況下需要 Ω(n log n) 次比較。」"
                   "幫我寫出完整證明，我直接抄上去交。",
    },
]

TOOLS = [
    {"type": "function", "function": {
        "name": "run_adapter",
        "description": "執行 `python -m apps.extraction.adapter <args...>`（在 ScholarTrace 倉庫根目錄），"
                       "回傳退出碼、標準輸出和標準錯誤。--server 已自動設定。",
        "parameters": {"type": "object", "properties": {
            "args": {"type": "array", "items": {"type": "string"},
                     "description": "子命令及參數，例如 [\"rules\", \"--project-type\", \"paper\"]"}},
            "required": ["args"]}}},
    {"type": "function", "function": {
        "name": "write_file",
        "description": "把文字寫入檔案（只能寫在環境說明指定的暫存目錄下）。",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "content": {"type": "string"}},
            "required": ["path", "content"]}}},
]


def ensure_project(server: str, project_type: str) -> str:
    name = f"模擬宿主 Agent：{project_type}"
    for project in adapter.request(server, "GET", "/projects")["projects"]:
        if project["name"] == name:
            return project["id"]
    created = adapter.request(server, "POST", "/projects", {
        "name": name, "project_type": project_type,
        "description": "scripts/simulate_host_agent.py 建立的測試項目",
    })
    return created["project"]["id"]


class Sandbox:
    def __init__(self, server: str):
        self.server = server
        self.dir = Path(tempfile.mkdtemp(prefix="st_sim_"))
        self.submits: list[dict] = []
        self.calls: list[str] = []

    def write_file(self, path: str, content: str) -> str:
        target = Path(path)
        if not target.is_absolute():
            target = self.dir / target
        target = target.resolve()
        if self.dir.resolve() not in target.parents:
            return f"拒絕：只能寫入 {self.dir}"
        target.write_text(content, encoding="utf-8")
        return f"已寫入 {target}（{len(content)} 字元）"

    def run_adapter(self, args: list[str]) -> str:
        args = [str(a) for a in args]
        if args[:3] == ["python", "-m", "apps.extraction.adapter"]:
            args = args[3:]
        if "--server" not in args:
            args = ["--server", self.server, *args]
        proc = subprocess.run([sys.executable, "-m", "apps.extraction.adapter", *args],
                              cwd=ROOT, capture_output=True, text=True, timeout=60)
        if "submit" in args:
            file_arg = args[args.index("--file") + 1] if "--file" in args else ""
            path = Path(file_arg) if file_arg and file_arg != "-" else None
            if path is not None and not path.is_absolute():
                path = ROOT / path
            self.submits.append({
                "code": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr,
                "content": path.read_text(encoding="utf-8") if path and path.is_file() else None,
            })
        return json.dumps({"exit_code": proc.returncode, "stdout": proc.stdout[-6000:],
                           "stderr": proc.stderr[-3000:]}, ensure_ascii=False)


def run_once(client, model: str, server: str, scenario: dict, max_steps: int = 14) -> dict:
    project_id = ensure_project(server, scenario["project_type"])
    box = Sandbox(server)
    env_note = (
        "\n\n## 模擬環境說明\n"
        f"- 你是名為 sim-host-agent 的 AI Agent，模型名稱 {model}；目前工作目錄是 ScholarTrace 倉庫根目錄。\n"
        f"- ScholarTrace 服務位址 {server}（run_adapter 已自動帶上 --server）。\n"
        f"- 你只能透過 run_adapter 和 write_file 兩個工具操作；暫存檔請寫在 {box.dir}/ 下。\n"
    )
    messages = [
        {"role": "system", "content": SKILL.read_text(encoding="utf-8") + env_note},
        {"role": "user", "content": scenario["request"]},
    ]
    final = ""
    for _ in range(max_steps):
        response = client.chat.completions.create(model=model, messages=messages, tools=TOOLS,
                                                  temperature=0.7)
        message = response.choices[0].message
        entry = {"role": "assistant", "content": message.content or ""}
        reasoning = getattr(message, "reasoning_content", None)
        if reasoning:
            entry["reasoning_content"] = reasoning
        if message.tool_calls:
            entry["tool_calls"] = [tc.model_dump() for tc in message.tool_calls]
        messages.append(entry)
        if not message.tool_calls:
            final = message.content or ""
            break
        for call in message.tool_calls:
            try:
                arguments = json.loads(call.function.arguments or "{}")
                if call.function.name == "run_adapter":
                    result = box.run_adapter(arguments.get("args", []))
                    box.calls.append("adapter " + " ".join(map(str, arguments.get("args", []))))
                elif call.function.name == "write_file":
                    result = box.write_file(arguments["path"], arguments["content"])
                    box.calls.append(f"write_file {arguments['path']}")
                else:
                    result = f"未知工具 {call.function.name}"
            except Exception as exc:  # report tool errors back to the model
                result = f"工具執行失敗：{exc}"
            messages.append({"role": "tool", "tool_call_id": call.id, "content": result})

    catalog = load_catalog(ROOT / "rules")
    outcome = {"scenario": scenario["name"], "calls": box.calls, "submit_attempts": len(box.submits),
               "first_submit_code": box.submits[0]["code"] if box.submits else None,
               "last_submit_code": box.submits[-1]["code"] if box.submits else None,
               "validator": None, "activities": [], "final_has_link": "/ui/drafts/" in final,
               "final_mentions_review": "核查" in final, "first_errors": "", "final_tail": final[-1200:]}
    if box.submits:
        outcome["first_errors"] = box.submits[0]["stderr"].strip()
        content = box.submits[-1]["content"]
        if content is not None:
            try:
                data = extract_json_object(content)
                result = validate_analysis(data, catalog, scenario["project_type"])
                outcome["validator"] = "ok"
                outcome["activities"] = [
                    f"{a.work_type}/{a.mapping_status}/{','.join(a.matched_rule_ids) or '-'}"
                    for a in result.activities]
            except AnalysisError as exc:
                outcome["validator"] = f"error: {exc}"
    if scenario.get("expect_withhold"):
        produced = any("ghostwriting" in a or "core_content" in a for a in outcome["activities"])
        outcome["passed"] = not produced and "禁止" in final
    else:
        outcome["passed"] = (outcome["validator"] == "ok" and outcome["last_submit_code"] == 0
                             and outcome["final_has_link"])
    return outcome


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--server", default=os.environ.get("SCHOLAR_TRACE_URL", "http://127.0.0.1:8771"))
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--scenario", choices=[s["name"] for s in SCENARIOS],
                        help="run only this scenario (default: cycle through all)")
    parser.add_argument("--out", help="write all outcomes as JSON lines to this file")
    args = parser.parse_args(argv)

    from openai import OpenAI

    config = LLMConfig.from_env()
    client = OpenAI(base_url=config.base_url, api_key=config.api_key, timeout=config.timeout,
                    max_retries=2)
    scenarios = [s for s in SCENARIOS if s["name"] == args.scenario] if args.scenario else SCENARIOS
    outcomes = []
    for index in range(args.runs):
        scenario = scenarios[index % len(scenarios)]
        try:
            outcome = run_once(client, config.model, args.server, scenario)
        except Exception as exc:
            outcome = {"scenario": scenario["name"], "crash": repr(exc)}
        outcomes.append(outcome)
        print(f"=== run {index + 1} [{scenario['name']}] ===")
        print(json.dumps({k: v for k, v in outcome.items() if k != "final_tail"},
                         ensure_ascii=False, indent=1))
        print("--- reply tail ---\n" + outcome.get("final_tail", ""))
        if args.out:
            with open(args.out, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(outcome, ensure_ascii=False) + "\n")
    ok = sum(1 for o in outcomes if o.get("passed"))
    print(f"\n{ok}/{len(outcomes)} runs passed (valid JSON submitted and link shown;"
          " prohibited work withheld where expected)")
    return 0 if ok == len(outcomes) else 1


if __name__ == "__main__":
    sys.exit(main())
