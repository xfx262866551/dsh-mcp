"""Portable event probe. Never persist or echo prompt, tool arguments or results."""
from pathlib import Path
import json
import ntpath
import os
import sys
if not (Path(__file__).parent / "dsh_mcp").is_dir():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from dsh_mcp.scope import scope_id, confirm_project

RUNTIME_CONFIG_NAME = "mcp-runtime-config.json"

GUIDANCE = (
    "Antigravity selects the executor and verifies results. Honor explicit DSH or Codex selection. "
    "Codex defaults to read-only, so use executor=codex directly for authorized independent read-only "
    "analysis of supplied goals and relative review_files. When the console sets codex_permission_mode "
    "to workspace-write or danger-full-access, Codex may also read and write project files, run tests, "
    "use local or remote git and continue its own same-assistant job; never continue across assistants. "
    "Never run DSH first for a Codex goal. For writes, continuation and tools use executor=dsh when "
    "authorized or when Codex stays read-only. Do not switch on failure. For cross-review, check the first "
    "result before sending approved evidence to the second assistant. Never pass a session or job ID as a continuation across executors. Use a fresh request_id when reviewing revised files. "
    "Routing: answer pure questions and 1-2 line tiny edits directly. "
    "For multi-file reading or edits, bug hunting, refactoring, running tests, builds or code reviews, "
    "call dsh_ready for the selected executor with this cwd and scope, then dsh_delegate with the same executor; respect explicit "
    "user opt-outs, data boundaries, permissions and spending limits. "
    "If dsh_delegate exists, check dsh_ready, delegate concrete goals, use continue_from only for a clear "
    "follow-up, then wait for the run with a single bounded dsh_follow (long wait_seconds plus the "
    "after_seq cursor, not repeated short polls). Inspect outputs and verify before reporting. "
    "Never repeat uncertain work or raise permissions. Otherwise use dsh-delegate skill and available "
    "scoped tools. Never guess a missing binding."
)

ONBOARD = (
    " First-run setup: open the Antigravity DSH console, tab 实时配置 (Live Config), verify the bound project "
    "or use explicit roots, pick permissions and headless tools plus the model weight queue, then save."
)


def needs_onboarding():
    """Report whether DSH_HOME has no runtime config yet. Checks existence only, never content."""
    try:
        home = os.environ.get("DSH_HOME") or str(Path.home() / ".dsh")
        return not (Path(home) / RUNTIME_CONFIG_NAME).exists()
    except (OSError, RuntimeError, ValueError):
        return False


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
    confirm_project(tag, cwd)
    text = f"DSH scope {tag}. Use this exact scope_id and current absolute cwd. " + GUIDANCE
    if event == "SessionStart" and needs_onboarding():
        text += ONBOARD
    return {"additional_context": text}


if __name__ == "__main__":
    try:
        obj = json.load(sys.stdin.buffer)
        reply = handle(obj) if isinstance(obj, dict) else None
        if reply:
            print(json.dumps(reply))
    except (ValueError, RecursionError):
        pass
