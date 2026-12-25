"""Process lifecycle and decoding of DSH events."""
import json
import os
import subprocess
from typing import Any

from . import policy as guard
from . import context as context_guard

def _parse_dsh_jsonl(stdout: str) -> dict[str, Any]:
    session_id = ""
    reason = "unknown"
    error_msg = ""
    final_text = ""
    text_chunks: list[str] = []
    incomplete = False
    measured = guard.progress()
    tool_events: list[str] = []

    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        etype = ev.get("type")
        if etype == "session":
            session_id = ev.get("sessionId") or session_id
        elif etype == "text":
            t = ev.get("text")
            if isinstance(t, str):
                text_chunks.append(t)
        elif etype == "status":
            if ev.get("phase") == "step_end":
                raw_usage = ev.get("usage")
                sample = guard.usage_sample(raw_usage)
                incomplete |= not {"inputTokens","outputTokens"} <= sample.keys()
                guard.add_usage(measured,sample)
                context_guard.update_context(
                    measured["context"],
                    context_guard.context_sample(raw_usage if isinstance(raw_usage,dict) else sample),
                    measured["steps"], 1)
            if ev.get("phase") == "turn_end" and isinstance(ev.get("reason"), dict):
                r = ev["reason"]
                reason = r.get("kind") or reason
                if r.get("kind") == "error" and isinstance(r.get("error"), dict):
                    error_msg = r["error"].get("message") or str(r["error"])
        elif etype in ("tool_call", "tool_start", "tool_use"):
            name = ev.get("name") or ev.get("tool") or ev.get("toolName")
            if name:
                tool_events.append(str(name))
        elif etype == "final":
            session_id = ev.get("sessionId") or session_id
            r = ev.get("reason")
            if isinstance(r, dict):
                reason = r.get("kind") or reason
                if r.get("kind") == "error" and isinstance(r.get("error"), dict):
                    error_msg = r["error"].get("message") or str(r["error"])
            if isinstance(ev.get("text"), str):
                final_text = ev["text"]

    return {
        "session_id": session_id,
        "reason": reason,
        "error": error_msg,
        "text": final_text if final_text else "".join(text_chunks),
        "usage": measured["usage"],
        "usage_incomplete": incomplete or not measured["steps"],
        "context": measured["context"],
        "tools_used": tool_events,
    }


def _kill_process_tree(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            killed = subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
            )
            if killed.returncode and proc.poll() is None:
                proc.kill()
        else:
            proc.terminate()
            proc.wait(timeout=5)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def _classify_provider_error(res: dict[str, Any]) -> tuple[bool, int, bool]:
    """Return (should_failover, cooldown_seconds, whole_provider)."""
    if res.get("ok") or res.get("reason") in ("timeout","cancelled","token_budget","stream_error","pipe_timeout"):
        return False, 0, False
    haystack = f"{res.get('error', '')}\n{res.get('diagnostics', '')}".lower()
    if not haystack.strip():
        return False, 0, False

    # Auth / billing / exhausted quota -> longer provider-wide cooldown.
    if any(
        tok in haystack
        for tok in (
            "invalid api key",
            "authentication",
            "unauthorized",
            "status\":401",
            "http 401",
            " 401",
            "403",
            "insufficient_quota", "insufficient quota", "insufficient funds", "insufficient credits",
            "balance",
            "quota",
            "credit",
            "no adapter",
            "no_adapter",
        )
    ):
        return True, 600, True

    # Rate limit (429) -> 2 minute provider-wide cooldown (avoid hitting sibling models on same key).
    if any(
        tok in haystack
        for tok in (
            "429",
            "rate limit",
            "rate_limit",
            "too many requests",
            "throttl",
            "overloaded",
            "capacity",
        )
    ):
        return True, 120, True

    # Transient upstream / network failures -> 60s model-level cooldown.
    if any(
        tok in haystack
        for tok in (
            "502",
            "503",
            "504",
            "bad gateway",
            "service unavailable",
            "gateway timeout",
            "econnrefused",
            "econnreset",
            "etimedout",
            "fetch failed",
            "socket hang up",
            "network error",
        )
    ):
        return True, 60, False

    return False, 0, False
