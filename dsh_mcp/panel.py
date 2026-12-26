"""Antigravity MCP Apps bindings. Views never serialize execution records verbatim."""
import inspect
import json
from pathlib import Path
import re
import secrets
import threading
import time

from mcp.server.apps import Apps, client_supports_apps
from mcp.server.mcpserver import MCPServer, Context
from mcp.types import CallToolResult, TextContent

from . import __version__, dashboard, history, policy, runtime_config, scope, updates, version_info
from .panel_ui import render

BOARD = "ui://dsh/dashboard.html"
CARD = "ui://dsh/progress.html"
TOOLS = {"dsh_panel", "dsh_progress", "dsh_view", "dsh_control", "dsh_runtime_config"}


class PluginServer(MCPServer):
    async def _handle_list_tools(self, ctx, params):
        result = await super()._handle_list_tools(ctx, params)
        if not client_supports_apps(ctx):
            result.tools = [t for t in result.tools if t.name not in TOOLS]
        return result


def actions(row):
    if row["status"] in ("queued", "running"):
        return ["cancel"]
    if (row.get("temporary") or row.get("worktree") or row.get("recovered_by")
            or row.get("desktop") or row.get("permission") != "read-only"
            or row.get("approval") != "never" or not row.get("session_id")
            or row.get("capabilities", {}).get("plugins")):
        return []
    if row["status"] == "completed":
        return ["continue"]
    if row["status"] in ("interrupted", "failed", "cancelled"):
        return ["retry"]
    return []


class Views:
    def __init__(self, bridge):
        self.bridge = bridge
        self.keys = {}
        self.lock = threading.RLock()

    def check(self):
        b = self.bridge
        b._preflight(policy_only=True)

    def create(self, cwd, tag, task, job=""):
        self.check()
        rules = self.bridge.POLICY
        if not rules.contains(cwd, tag) or not scope.valid(tag, cwd):
            raise ValueError("scope")
        if (rules.memory_isolation == "strict" or job) and not task:
            raise ValueError("task")
        if task:
            scope.key(tag, task)
        code = secrets.token_hex(10)
        with self.lock:
            if len(self.keys) >= 128:
                self.keys.pop(next(iter(self.keys)))
            self.keys[code] = (time.monotonic()+3600, Path(cwd).resolve(), tag, task, job)
        return code

    def lookup(self, code):
        self.check()
        with self.lock:
            until, folder, tag, task, job = self.keys[code]
        if time.monotonic() >= until:
            raise ValueError("expired")
        return folder, tag, task, job

    def read(self, code, page=0):
        folder, tag, task, job = self.lookup(code)
        b = self.bridge
        return dashboard.snapshot(b._STORE, b.POLICY, task, folder, tag,
                                  plugin=True, job=job, controls=actions, view=code,
                                  temporary_summary=getattr(b, "_temporary_summary", None),
                                  page=0 if job else page, home=getattr(b, "DSH_HOME", None))

    def history_change(self, code, body):
        self.check()
        b = self.bridge
        if not code:
            return history.apply(b._STORE, b.POLICY, body)
        folder, tag, task, job = self.lookup(code)
        if job or not b.POLICY.contains(str(folder), tag) or not scope.valid(tag, str(folder)):
            raise ValueError("scope")
        return history.apply(b._STORE, b.POLICY, body, task=task, folder=folder, tag=tag,
                             plugin=True, view=code)

    def control(self, code, job_id, action, instructions, confirmed):
        if not confirmed or not job_id:
            raise ValueError("confirmation")
        b = self.bridge
        with self.lock:
            folder, tag, task, selected = self.lookup(code)
            if selected and selected != job_id:
                raise ValueError("selection")
            with b._journal() as db:
                row = b._read(db, job_id)
            if (not row or row.get("scope_id") != tag or Path(row["cwd"]).resolve() != folder
                    or not b.POLICY.accepts_row(row) or action not in actions(row)):
                raise ValueError("denied")
            plain = b._plain_task_id(row)
            if (task and task != plain) or row["task_id"] != scope.key(tag, plain):
                raise ValueError("task")
            if action == "cancel":
                res = json.loads(b.dsh_get_task(job_id, cancel=True, scope_id=tag, task_id=plain))
                return dict(ok=res.get("status") in ("cancelling","cancelled"), status=res.get("status"))
            if not 1 <= len(instructions.strip()) <= 4000:
                raise ValueError("instructions")
            selector = (dict(intent="continue",task_id=plain) if action == "continue"
                        else dict(intent="resume",resume_job_id=job_id))
            bound = inspect.signature(b.dsh_start_task).bind(task=instructions.strip(), cwd=str(folder), scope_id=tag,
                auto_fallback=False, token_budget=row.get("budget") or 0, **selector)
            bound.apply_defaults()
            res = b._submit(dict(bound.arguments), True, expected_job=job_id)
            if not res.get("job_id"):
                return dict(ok=False,reason=res.get("reason","denied"))
            return dict(ok=True,job_id=res["job_id"],status=res["status"])


def _error_json(code, message):
    return json.dumps({"ok": False, "error": code, "message": message}, ensure_ascii=False)


def _safe_error(exc):
    if isinstance(exc, policy.Denied):
        return "denied", "Not allowed by local policy."
    if isinstance(exc, KeyError):
        return "expired", "View code is invalid or expired."
    if isinstance(exc, OSError):
        return "unavailable", "Local file operation failed."
    if isinstance(exc, ValueError):
        raw = str(exc.args[0]) if exc.args else str(exc)
        raw = raw.strip()
        code = raw if re.fullmatch(r"[a-z][a-z0-9_]{0,40}", raw or "") else "invalid"
        text = policy.scrub(raw or "invalid")
        text = re.sub(r"(?i)[a-z]:\\[^\s]+", "<path>", text)
        text = re.sub(r"/(?:[^\s/]+/){2,}[^\s]+", "<path>", text)
        text = text.replace("\r", " ").replace("\n", " ").strip()
        return code, (text[:140] or "Invalid request.")
    return "unavailable", "Request failed."


def _runtime_status_snapshot(bridge, rules):
    try:
        cfg, status, error, warning = runtime_config.load_report(bridge.DSH_HOME, rules)
        read_budget = cfg.get("read_token_budget", runtime_config.DEFAULT_READ_TOKEN_BUDGET)
        write_budget = cfg.get("write_token_budget", runtime_config.DEFAULT_WRITE_TOKEN_BUDGET)
        autonomous = (read_budget == runtime_config.AUTO_TOKEN_BUDGET
                      and write_budget == runtime_config.AUTO_TOKEN_BUDGET)
        return dict(status=status, error=error, warning=warning,
                    budget_mode="autonomous" if autonomous else "limited")
    except Exception:
        return dict(status="invalid", error="Runtime config status is unavailable",
                    warning=runtime_config.INVALID_WARNING, budget_mode="limited")


def _version_info_snapshot(bridge):
    cli = getattr(bridge, "DSH_CLI_JS", None)
    if cli is None:
        active = getattr(bridge, "_ACTIVE_ENV", None)
        cli = getattr(active, "cli", None)
    return version_info.collect_version_info(home=getattr(bridge, "DSH_HOME", None), cli=cli)


def _update_cache_path(bridge):
    store = getattr(bridge, "_STORE", None)
    if store:
        return Path(store) / updates.CACHE_FILENAME
    return updates.default_cache_path(getattr(bridge, "DSH_HOME", None))


def extension(bridge):
    apps = Apps()
    views = Views(bridge)
    for uri in (BOARD,CARD):
        apps.add_html_resource(uri, render(uri == CARD), name=uri.rsplit("/",1)[1])

    def launch(ctx, cwd, scope_id, task_id, job_id=""):
        def result(text, **meta):
            return CallToolResult(content=[TextContent(type="text",text=text)], _meta=meta)
        if not client_supports_apps(ctx):
            return result("Use dsh_jobs and dsh_get_task.")
        if not any((cwd,scope_id,task_id,job_id)):
            return result("Connect a view from an active DSH conversation.")
        try:
            code = views.create(cwd,scope_id,task_id,job_id)
            return result("DSH view ready.", viewCode=code)
        except Exception:
            return result("Check current scope, project and task.", denied=True)

    @apps.tool(resource_uri=BOARD, meta={"com.google.antigravity/ui":{"entrypoints":[
        {"type":"aux_pane","title":"DSH 任务面板"},{"type":"global","title":"DSH 控制台"}]}})
    def dsh_panel(ctx: Context, cwd: str="", scope_id: str="", task_id: str="") -> CallToolResult:
        """Open DSH panel with current absolute cwd and hook scope_id. Strict mode requires task_id."""
        return launch(ctx,cwd,scope_id,task_id)

    @apps.tool(resource_uri=CARD)
    def dsh_progress(ctx: Context, cwd: str, scope_id: str, task_id: str, job_id: str) -> CallToolResult:
        """Show a live inline progress card for one submitted DSH job."""
        if not job_id or not task_id:
            return CallToolResult(content=[TextContent(type="text",text="Select a job and task.")],isError=True)
        return launch(ctx,cwd,scope_id,task_id,job_id)

    @apps.tool(resource_uri=BOARD, visibility=["app"])
    def dsh_view(ctx: Context, code: str="", page: int=0) -> str:
        """Read an ephemeral scoped view, or all local compat records from the global console."""
        try:
            if not client_supports_apps(ctx):
                return _error_json("unsupported", "Host does not support MCP Apps views.")
            if code:
                return json.dumps(views.read(code,page),ensure_ascii=False)
            b = bridge
            b._preflight(policy_only=True)
            if b.POLICY.memory_isolation != "strict":
                return json.dumps(dashboard.snapshot(b._STORE, b.POLICY, page=page,
                                                      temporary_summary=getattr(b, "_temporary_summary", None),
                                                      home=getattr(b, "DSH_HOME", None)),
                                  ensure_ascii=False)
            return _error_json("strict_requires_view", "Open a scoped task view in strict mode.")
        except Exception as exc:
            code_name, message = _safe_error(exc)
            return _error_json(code_name, message)

    @apps.tool(resource_uri=BOARD, visibility=["app"])
    def dsh_control(ctx: Context, code: str, job_id: str, action: str,
                    instructions: str="", confirmed: bool=False) -> str:
        """Apply a confirmed action to a job inside a scoped view."""
        try:
            if not client_supports_apps(ctx):
                return _error_json("unsupported", "Host does not support MCP Apps views.")
            if action == "history" and confirmed and not job_id:
                body = json.loads(instructions)
                if not isinstance(body, dict):
                    raise ValueError("invalid request")
                return json.dumps(views.history_change(code, body))
            return json.dumps(views.control(code,job_id,action,instructions,confirmed))
        except Exception as exc:
            code_name, message = _safe_error(exc)
            return _error_json(code_name, message)

    @apps.tool(resource_uri=BOARD, visibility=["app"])
    def dsh_runtime_config(ctx: Context, action: str="get", config: dict | None=None) -> str:
        """Read or save live runtime configuration directly inside the Antigravity DSH console."""
        try:
            if not client_supports_apps(ctx):
                return _error_json("unsupported", "Host does not support MCP Apps views.")
            b = bridge
            if action == "check_update":
                rules = policy.Policy.load(b.DSH_HOME)
                result = updates.check_for_updates(__version__, _update_cache_path(b), force=True)
                payload = {
                    "ok": True,
                    **result,
                    "version_info": version_info.summary(_version_info_snapshot(b)),
                    "runtime_status": _runtime_status_snapshot(b, rules),
                }
                return json.dumps(payload, ensure_ascii=False)
            rules = policy.Policy.load(b.DSH_HOME)
            providers, default_cfg = dashboard._discover_desktop_models(b.DSH_HOME)
            if action == "probe":
                payload = dashboard.probe_channels(home=b.DSH_HOME, rules=rules)
                return json.dumps({"ok": True, **payload}, ensure_ascii=False)
            if action == "save":
                if not isinstance(config, dict):
                    return _error_json("invalid_config", "Config must be a JSON object.")
                body = dict(config)
                runtime_config.validate({k: v for k, v in body.items() if k != "roots"}, rules)
                if "roots" in body:
                    dashboard._save_policy_roots(b.DSH_HOME, body.pop("roots"))
                    rules = policy.Policy.load(b.DSH_HOME)
                runtime_config.save(b.DSH_HOME, body, rules)
            elif action != "get":
                return _error_json("invalid_action", "Unsupported runtime config action.")
            snap = runtime_config.snapshot(b.DSH_HOME, rules, providers, default_cfg)
            snap["policy_roots"] = [str(r) for r in rules.roots]
            info = _version_info_snapshot(b)
            snap["version_info"] = version_info.summary(info)
            snap["runtime_status"] = _runtime_status_snapshot(b, rules)
            snap["health_7d"] = dashboard.health_7d(getattr(b, "_STORE", None))
            return json.dumps({"ok": True, **snap}, ensure_ascii=False)
        except ValueError as exc:
            code_name, message = _safe_error(exc)
            if action == "save" and code_name == "invalid":
                code_name = "invalid_config"
            return _error_json(code_name, message)
        except Exception as exc:
            code_name, message = _safe_error(exc)
            return _error_json(code_name, message)

    return apps
