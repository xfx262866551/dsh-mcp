"""Portable event probe. Never persist or echo prompt, tool arguments or results."""
from pathlib import Path
import json
import ntpath
import sys
if not (Path(__file__).parent / "dsh_mcp").is_dir():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from dsh_mcp.scope import scope_id


def handle(payload):
    event = payload.get("hook_event_name")
    if event not in ("UserPromptSubmit", "SessionStart", "PreToolUse", "PostToolUse"):
        return None
    tool_event = event in ("PreToolUse", "PostToolUse")
    if tool_event:
        # Portable PreToolUse cannot rewrite arguments. Never override permissions.
        if event == "PreToolUse":
            return None
        args = payload.get("tool_input")
        if not isinstance(args, dict):
            return None
        name = payload.get("tool_name")
        if not isinstance(name, str) or not name.endswith(("dsh_run", "dsh_start_task")):
            return None
        if not isinstance(args.get("task_id"), str) or not args["task_id"].strip():
            return {"additional_context": "DSH: inspect dsh_jobs before retrying. Select the task explicitly."}
        return None
    root, cwd = payload.get("session_id"), payload.get("cwd")
    if not (isinstance(root, str) and root.strip() and isinstance(cwd, str)
            and ntpath.isabs(cwd) and ntpath.splitdrive(cwd)[0]):
        return {"additional_context": "DSH: identity unavailable. Select an explicit task before continuing."}
    tag = scope_id(root, cwd)
    return {"additional_context": (
        f"DSH scope {tag}. Use this exact scope_id and current absolute cwd. "
        "For substantive project work, proactively consider local DSH without requiring the user to name it. "
        "Respect opt-outs, data boundaries and spending limits. If dsh_delegate exists, check dsh_ready, "
        "delegate concrete goals, use continue_from only for a clear follow-up, then dsh_follow until terminal. "
        "Inspect outputs and verify before reporting. Never repeat uncertain work or raise permissions. "
        "Otherwise use dsh-delegate skill and available scoped tools. Never guess a missing binding.")}


if __name__ == "__main__":
    try:
        obj = json.load(sys.stdin.buffer)
        reply = handle(obj) if isinstance(obj, dict) else None
        if reply:
            print(json.dumps(reply))
    except (ValueError, RecursionError):
        pass
