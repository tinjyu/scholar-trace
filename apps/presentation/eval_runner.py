"""Start scripts/run_cases.py in a background process and follow its progress.

Only one evaluation runs at a time. The job description is kept in a small
state file (``data/evals/current.json``) and the child's stdout goes to a log
file next to it, so progress survives a runserver reload. Progress is parsed
from the lines run_cases.py already prints (``case01#1 PASS (8.4s)``) and the
final ``報告：... rollout_<stamp>.json`` line.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional

from django.conf import settings

from apps.extraction.llm import LLMConfig, LLMNotConfigured

from . import evals

EVAL_DB = "scholar_trace_c"
MAX_REPEAT = 10
MAX_CONCURRENCY = 16
PROGRESS_LINE = re.compile(r"^(case\d{2})#(\d+) (PASS|FAIL) \(([\d.]+)s\)\s*$")
REPORT_LINE = re.compile(r"報告：.*?(rollout_\d{8}_\d{6})\.json")

_lock = threading.Lock()
_children: dict[int, subprocess.Popen] = {}


class EvalError(Exception):
    pass


def state_dir() -> Path:
    return Path(getattr(settings, "SCHOLAR_TRACE_EVAL_STATE_DIR",
                        settings.BASE_DIR / "data" / "evals"))


def script_path() -> Path:
    return Path(settings.BASE_DIR) / "scripts" / "run_cases.py"


def llm_problem() -> Optional[str]:
    """None when the LLM environment variables are set, else a message."""
    try:
        LLMConfig.from_env()
    except LLMNotConfigured as exc:
        return (f"{exc}。请在启动服务前 source ~/.config/scholar_trace/env.sh"
                "（或设置这些环境变量）后重启 runserver；也可以改用 mock。")
    return None


def build_command(cases: list[str], repeat: int, mock: bool, concurrency: int) -> list[str]:
    cmd = [sys.executable, str(script_path()), "--db", EVAL_DB,
           "--repeat", str(repeat), "--concurrency", str(concurrency)]
    for case_id in cases:
        cmd += ["--case", case_id]
    if mock:
        cmd.append("--mock")
    return cmd


def _read_state() -> Optional[dict]:
    try:
        return json.loads((state_dir() / "current.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _pid_running(pid: int) -> bool:
    child = _children.get(pid)
    if child is not None:
        return child.poll() is None
    try:
        status = Path(f"/proc/{pid}/status").read_text()
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return False
    if b"run_cases.py" not in cmdline:
        return False  # pid reused by another process
    return "\nState:\tZ" not in status


def _parse_log(text: str) -> tuple[list[dict], Optional[str]]:
    results, report = [], None
    for line in text.splitlines():
        m = PROGRESS_LINE.match(line.strip())
        if m:
            results.append({"case_id": m[1], "run": int(m[2]), "passed": m[3] == "PASS",
                            "seconds": float(m[4])})
            continue
        r = REPORT_LINE.search(line)
        if r:
            report = r[1]
    return results, report


def status() -> Optional[dict]:
    state = _read_state()
    if state is None:
        return None
    try:
        log = (state_dir() / state["log"]).read_text(encoding="utf-8", errors="replace")
    except OSError:
        log = ""
    results, report = _parse_log(log)
    running = _pid_running(int(state["pid"]))
    child = _children.get(int(state["pid"]))
    exit_code = child.returncode if child is not None and not running else None
    failed = not running and report is None
    return {
        "job_id": state["job_id"], "started_at": state["started_at"],
        "cases": state["cases"], "repeat": state["repeat"], "mock": state["mock"],
        "concurrency": state["concurrency"], "total": len(state["cases"]) * state["repeat"],
        "done": len(results), "passed": sum(r["passed"] for r in results), "results": results,
        "running": running, "report": report if evals.valid_report_name(report or "") else None,
        "failed": failed, "exit_code": exit_code,
        "log_tail": evals.redact("\n".join(log.splitlines()[-30:])) if failed else "",
    }


def is_running() -> bool:
    current = status()
    return bool(current and current["running"])


def start(cases: list[str], repeat: int, mock: bool, concurrency: int) -> dict:
    known = [c["id"] for c in evals.load_cases()]
    unknown = [c for c in cases if c not in known]
    if not cases or unknown:
        raise EvalError(f"请选择有效的测例{('：未知 ' + '、'.join(unknown)) if unknown else ''}")
    if not 1 <= repeat <= MAX_REPEAT:
        raise EvalError(f"重复次数须在 1–{MAX_REPEAT} 之间")
    if not 1 <= concurrency <= MAX_CONCURRENCY:
        raise EvalError(f"同时运行数须在 1–{MAX_CONCURRENCY} 之间")
    if not mock:
        problem = llm_problem()
        if problem:
            raise EvalError(problem)
    cases = [c for c in known if c in cases]

    with _lock:
        if is_running():
            raise EvalError("已有评测在执行，请等它完成后再发起。")
        directory = state_dir()
        directory.mkdir(parents=True, exist_ok=True)
        job_id = uuid.uuid4().hex[:12]
        log_name = f"run_{job_id}.log"
        env = {**os.environ, "POSTGRES_DB": EVAL_DB, "PYTHONUNBUFFERED": "1"}
        with open(directory / log_name, "wb") as log:
            child = subprocess.Popen(
                build_command(cases, repeat, mock, concurrency), cwd=settings.BASE_DIR,
                env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                start_new_session=True)
        _children[child.pid] = child
        state = {"job_id": job_id, "pid": child.pid, "log": log_name, "cases": cases,
                 "repeat": repeat, "mock": mock, "concurrency": concurrency,
                 "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
        tmp = directory / "current.json.tmp"
        tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        tmp.replace(directory / "current.json")
    return state
