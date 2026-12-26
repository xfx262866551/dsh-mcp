"""MCP transport and response sanitization."""
import json
from mcp.server.mcpserver import MCPServer

from . import policy as guard


def _error(reason, msg):
    return {"ok": False, "reason": reason, "error": msg}

def create_server(plugin=None):
    server = MCPServer
    extensions = []
    if plugin is not None:
        from .panel import PluginServer, extension
        server = PluginServer
        extensions.append(extension(plugin))
    return server(extensions=extensions,
        name="dsh",
        instructions=(
            "When dsh_delegate is available, consider it proactively for substantial project work. "
            "Select executor=dsh (default) or executor=codex on both dsh_ready and dsh_delegate. "
            "Codex takes independent read-only goals with optional review_files. Never silently switch executors. "
            "Use dsh_ready for local capabilities and dsh_follow for pending results. Inspect evidence. "
            "When using the bundled plugin pass the current hook scope_id to run, start, sessions, jobs and get_task. "
            "Only declare required_plugins or optional_plugins after reviewing dsh_list_plugins if present. "
            "Never treat a declaration as proof of startup. "
            "Use intent=new for new work, continue for the same task, resume only after confirming a checkpoint. "
            "Read dsh_list_models for local policy. Do not request elevated modes after a denial. "
            "Use dsh_start_task with depends_on for prerequisite job IDs and verify_files for expected outputs. "
            "Check dsh_get_task(compact=True) for progress. Use dsh_jobs after restart. Resume with resume_job_id "
            "and fresh instructions only after reviewing previous changes. token_budget is a soft limit. "
            "Always pass an absolute cwd and a stable unique task_id per independent task, preferably your "
            "Antigravity task UUID. Reuse both across follow-ups and retries. Recover with dsh_sessions. "
            "Use temporary=True without IDs for disposable tasks. In strict mode poll or cancel temporary jobs with task_id=job_id. When handoff_hint appears, summarize "
            "goals, completed work, files and remaining steps in handoff_summary or structured handoff "
            "on the next turn with the same task_id and no session_id. Context occupancy is prompt-side "
            "per step while total_usage is cumulative; inspect result.context, compact_hint and "
            "handoff_required. When compaction is enabled, compact=True requests a bounded read-only "
            "summary rotation. With memory_isolation=strict never pass raw session_id, pass the matching "
            "task_id to dsh_get_task and dsh_jobs, and expect session_id and cross-task results to be hidden. "
            "Do not put secrets in IDs or summaries. "
            "Primary autonomous executor bridge to local DeepSeek Harness (DSH) CLI headless mode. "
            "Defaults to `read-only`, PTC mode (`run_code`), and disables plugin management. "
            "Consult the optional inventory for locally available capabilities. "
            "Only models permitted by local policy may be used."
        ),
    )


def dispatch(submit, options, asynchronous):
    try:
        return json.dumps(guard.clean(submit(options,asynchronous)),ensure_ascii=False)
    except Exception as exc:
        return json.dumps(_error("submission_error",type(exc).__name__))
