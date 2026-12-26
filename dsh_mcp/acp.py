"""Optional, experimental ACP JSON-RPC 2.0 stdio adapter (disabled by default).

Pure standard-library transport plus injectable message transport. This module
is never imported by the default headless execution path; callers must explicitly
opt in with allow_unverified=True via backends.select_backend("acp", ...).
"""
from __future__ import annotations

import itertools
import json
import queue
from pathlib import Path
import subprocess
import threading
import time

from . import backends, events, interactions, sessions

PROTOCOL_VERSION = 1
_EOF = object()


class ACPError(Exception):
    """JSON-RPC or lifecycle error raised by the ACP client."""

    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


class _SubprocessTransport:
    """Line-delimited JSON transport over a child process's stdin/stdout pipes."""

    def __init__(self, proc, own_process=False):
        self.proc = proc
        self.own_process = own_process
        self._queue = queue.Queue()
        self._write_lock = threading.Lock()
        self._closed = False
        self._reader = threading.Thread(target=self._pump, daemon=True)
        self._reader.start()

    def _pump(self):
        try:
            while True:
                raw = self.proc.stdout.readline()
                if not raw:
                    break
                if isinstance(raw, bytes):
                    raw = raw.decode("utf-8", errors="replace")
                line = raw.strip()
                if not line:
                    continue
                try:
                    self._queue.put(json.loads(line))
                except ValueError:
                    continue
        finally:
            self._queue.put(_EOF)

    def send(self, message):
        data = json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n"
        with self._write_lock:
            self.proc.stdin.write(data)
            self.proc.stdin.flush()

    def recv(self, timeout=None):
        try:
            item = self._queue.get(timeout=timeout)
        except queue.Empty:
            return None
        if item is _EOF:
            return None
        return item

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            self.proc.stdin.close()
        except Exception:
            pass
        if self.own_process and self.proc.poll() is None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=3)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
        try:
            self.proc.stdout.close()
        except Exception:
            pass


class ACPClient:
    """Minimal ACP client bridging permission requests and session updates.

    An injected transport only needs send(dict) and recv(timeout)->dict|None.
    Without an injected transport/proc, command spawns a child process on start().
    """

    def __init__(self, command=None, *, transport=None, proc=None, cwd="",
                 scope_id="", job_id="", task_id="", run_id="", store=None,
                 on_permission=None, permission_timeout=30.0, timeout=30.0,
                 allow_unverified=False, mcp_servers=None, env=None, poll_interval=0.05):
        self.command = command
        self.transport = transport
        self.proc = proc
        self.own_process = False
        self.cwd = str(cwd or "")
        self.scope_id = str(scope_id or "")
        self.job_id = str(job_id or "")
        self.task_id = str(task_id or "")
        self.run_id = str(run_id or "")
        self.store = store
        self.on_permission = on_permission
        self.permission_timeout = max(0.05, float(permission_timeout))
        self.timeout = float(timeout)
        self.allow_unverified = bool(allow_unverified)
        self.mcp_servers = list(mcp_servers or [])
        self.env = env
        self.poll_interval = max(0.01, float(poll_interval))
        self.session_id = ""
        self._ids = itertools.count(1)
        self._responses = {}
        self._started = False
        self._closed = False

    def start(self):
        """Gate on allow_unverified and attach/spawn the stdio transport."""
        selection = backends.select_backend(
            "acp", acp_available=True, allow_unverified=self.allow_unverified)
        if not selection["ok"]:
            return dict(ok=False, reason=selection["reason"], backend="acp",
                        detail=selection["detail"])
        if self._started:
            return dict(ok=True, backend="acp", experimental=True, session_id=self.session_id)
        if self.transport is None:
            if self.proc is not None:
                self.transport = _SubprocessTransport(self.proc, own_process=False)
            elif self.command:
                proc = subprocess.Popen(
                    list(self.command) if isinstance(self.command, (list, tuple)) else self.command,
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL, cwd=self.cwd or None, env=self.env)
                self.proc = proc
                self.own_process = True
                self.transport = _SubprocessTransport(proc, own_process=True)
            else:
                return dict(ok=False, reason="transport_required", backend="acp")
        self._started = True
        return dict(ok=True, backend="acp", experimental=True, session_id=self.session_id)

    def _require_started(self):
        if not self._started:
            state = self.start()
            if not state.get("ok"):
                raise ACPError("ACP backend is not enabled: " + str(state.get("reason")),
                               code=state.get("reason"))

    def request(self, method, params=None, timeout=None):
        """Send a JSON-RPC request and serve interleaved server callbacks."""
        self._require_started()
        req_id = next(self._ids)
        self.transport.send({"jsonrpc": "2.0", "id": req_id, "method": method,
                             "params": params or {}})
        budget = self.timeout if timeout is None else float(timeout)
        deadline = time.monotonic() + max(0.01, budget)
        while True:
            if req_id in self._responses:
                return self._unwrap(self._responses.pop(req_id))
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"ACP request {method} timed out")
            message = self.transport.recv(timeout=min(remaining, 0.25))
            if message is None:
                continue
            self._handle_message(message)

    @staticmethod
    def _unwrap(message):
        if "error" in message and message["error"] is not None:
            error = message["error"] or {}
            raise ACPError(str(error.get("message", "ACP RPC error")), code=error.get("code"))
        return message.get("result") or {}

    def _handle_message(self, message):
        if not isinstance(message, dict):
            return
        method = message.get("method")
        if method is None:
            if "id" in message:
                self._responses[message["id"]] = message
            return
        params = message.get("params") or {}
        result = None
        if method == "session/requestPermission":
            result = self._handle_permission(params)
        elif method == "session/update":
            self._handle_update(params)
            result = {}
        elif "id" in message:
            result = {}
        if "id" in message and method != "session/update":
            self.transport.send({"jsonrpc": "2.0", "id": message["id"], "result": result})

    def initialize(self, protocol_version=PROTOCOL_VERSION, client_capabilities=None):
        return self.request("initialize", {
            "protocolVersion": protocol_version,
            "clientCapabilities": client_capabilities or {
                "fs": {"readTextFile": False, "writeTextFile": False},
                "terminal": False,
            },
            "clientInfo": {"name": "dsh-mcp-acp", "version": "experimental"},
        })

    def session_new(self, cwd=None, mcp_servers=None):
        folder = str(cwd or self.cwd or "")
        if not folder:
            raise ValueError("ACP session/new requires cwd")
        result = self.request("session/new", {
            "cwd": folder,
            "mcpServers": list(self.mcp_servers if mcp_servers is None else mcp_servers),
        })
        self.session_id = str(result.get("sessionId") or result.get("session_id") or "")
        return result

    def session_prompt(self, prompt, session_id=None, timeout=None):
        sid = str(session_id or self.session_id or "")
        if not sid:
            raise ValueError("ACP session/prompt requires session_id")
        blocks = prompt if isinstance(prompt, list) else [{"type": "text", "text": str(prompt)}]
        return self.request("session/prompt", {"sessionId": sid, "prompt": blocks},
                            timeout=timeout)

    def _read_interaction_status(self, iid):
        try:
            with sessions.index(Path(self.store)) as db:
                row = db.execute("SELECT status FROM interactions WHERE interaction_id=?",
                                 (iid,)).fetchone()
            return row[0] if row else ""
        except Exception:
            return ""

    @staticmethod
    def _option_id(options, kinds, fallback):
        for option in options or []:
            if isinstance(option, dict) and option.get("kind") in kinds and option.get("optionId"):
                return option["optionId"]
        for option in options or []:
            if isinstance(option, dict):
                oid = str(option.get("optionId") or option.get("id") or "")
                if oid and any(k.split("_")[0] in oid.lower() for k in kinds):
                    return oid
        return fallback

    def _permission_outcome(self, decision, options):
        text = str(decision or "deny").strip().lower()
        if text in ("allow", "approve", "approved", "allow_once"):
            return {"outcome": {"outcome": "selected",
                                "optionId": self._option_id(options, ("allow_once", "allow_always"), "allow_once")}}
        if text in ("cancel", "cancelled", "timeout", "expired"):
            return {"outcome": {"outcome": "cancelled"}}
        return {"outcome": {"outcome": "selected",
                            "optionId": self._option_id(options, ("reject_once", "reject_always"), "reject_once")}}

    def _handle_permission(self, params):
        """Bridge session/requestPermission; never auto-allow without a decision."""
        options = params.get("options") or []
        tool_call = params.get("toolCall") or params.get("tool_call") or {}
        kind_label = tool_call.get("kind") or "tool"
        title = tool_call.get("title") or tool_call.get("name") or "Permission request"
        job_id = self.job_id or "acp-permission"
        interaction = None
        iid = ""
        if self.store and self.cwd:
            created = interactions.create_interaction(
                self.store, "approval", self.scope_id, self.cwd, job_id,
                self.task_id or "acp-task", f"{kind_label}: {title}",
                ttl_sec=self.permission_timeout, options=options, run_id=self.run_id)
            if created.get("ok"):
                interaction = created
                iid = created["interaction_id"]

        decision = None
        if self.on_permission is not None:
            decision = self.on_permission(dict(interaction=interaction, params=params, client=self))
            if isinstance(decision, dict):
                if isinstance(decision.get("outcome"), dict):
                    return decision
                if decision.get("outcome") in ("selected", "cancelled"):
                    inner = {"outcome": decision["outcome"]}
                    if "optionId" in decision:
                        inner["optionId"] = decision["optionId"]
                    return {"outcome": inner}
                decision = decision.get("decision")
            if decision in (None, "") and interaction is not None:
                decision = self._wait_interaction(iid)
        else:
            decision = self._wait_interaction(iid) if interaction is not None else "deny"

        text = str(decision or "deny").strip().lower()
        if interaction is not None and text in ("allow", "approve", "approved", "deny", "reject", "denied"):
            mapped = "approve" if text in ("allow", "approve", "approved") else "deny"
            interactions.respond_interaction(
                self.store, iid, self.scope_id, self.cwd, mapped, job_id=job_id)
        return self._permission_outcome(text, options)

    def _wait_interaction(self, iid):
        deadline = time.monotonic() + self.permission_timeout
        while time.monotonic() < deadline:
            status = self._read_interaction_status(iid)
            if status == "approved":
                return "allow"
            if status == "denied":
                return "deny"
            if status in ("cancelled", "expired"):
                return "timeout"
            time.sleep(min(self.poll_interval, max(0.0, deadline - time.monotonic())))
        if self.store and self.cwd:
            try:
                interactions.list_pending(self.store, self.scope_id, cwd=self.cwd)
            except Exception:
                pass
        return "timeout"

    def _handle_update(self, params):
        if self.store is None:
            return
        try:
            events.append_event(
                self.store, kind="session_update", scope_id=self.scope_id,
                run_id=self.run_id, job_id=self.job_id, task_id=self.task_id,
                payload={"session_id": params.get("sessionId", self.session_id),
                         "update": params.get("update", params)})
        except Exception as exc:
            events._note(f"{type(exc).__name__}: {exc}")

    def close(self):
        if self._closed:
            return
        self._closed = True
        transport = self.transport
        if transport is not None and hasattr(transport, "close"):
            try:
                transport.close()
            except Exception:
                pass


def run_acp_turn(prompt="", command=None, *, allow_unverified=False, transport=None,
                 proc=None, cwd="", scope_id="", job_id="", task_id="", run_id="",
                 store=None, on_permission=None, timeout=60.0, permission_timeout=30.0,
                 mcp_servers=None, env=None):
    """Run one optional ACP turn end-to-end, returning a structured result dict."""
    selection = backends.select_backend(
        "acp", acp_available=True, allow_unverified=allow_unverified)
    if not selection["ok"]:
        return dict(ok=False, reason=selection["reason"], backend="acp",
                    detail=selection["detail"])
    client = ACPClient(
        command, transport=transport, proc=proc, cwd=cwd, scope_id=scope_id,
        job_id=job_id, task_id=task_id, run_id=run_id, store=store,
        on_permission=on_permission, permission_timeout=permission_timeout,
        timeout=timeout, allow_unverified=allow_unverified, mcp_servers=mcp_servers, env=env)
    try:
        started = client.start()
        if not started.get("ok"):
            return started
        init = client.initialize()
        session = client.session_new(cwd=cwd)
        turn = client.session_prompt(prompt, timeout=timeout)
        return dict(ok=True, backend="acp", experimental=True,
                    session_id=client.session_id, stop_reason=turn.get("stopReason"),
                    turn=turn, protocol_version=init.get("protocolVersion"),
                    session=session)
    except TimeoutError as exc:
        return dict(ok=False, reason="acp_timeout", error=str(exc), backend="acp")
    except ACPError as exc:
        return dict(ok=False, reason="acp_rpc_error", error=str(exc), code=exc.code, backend="acp")
    except Exception as exc:
        return dict(ok=False, reason="acp_error", error=f"{type(exc).__name__}: {exc}", backend="acp")
    finally:
        client.close()
