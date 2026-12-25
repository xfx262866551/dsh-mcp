"""Exercise M7 against a real local DSH CLI and a loopback model without paid quota."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading

import yaml
from dsh_mcp import context as context_guard
from dsh_mcp.discovery import discover
from ops.m0_probe import ROOT, connect

MAIN_TEXT = "M7_MAIN"
LOW = dict(prompt_tokens=100, completion_tokens=50, total_tokens=150)
HIGH = dict(prompt_tokens=1200, completion_tokens=100, total_tokens=1300)
SUMMARY = dict(prompt_tokens=60, completion_tokens=20, total_tokens=80)
VALID_HANDOFF = dict(goal="carry on", completed=["step"], files=[], next_steps=["finish"])
TITLE_HINT = "Create a concise title for an AI coding-assistant session"


class Model(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        messages = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["messages"]
        text = json.dumps(messages)
        cfg = self.server.cfg
        if TITLE_HINT in text:
            # The real CLI asks the model for a session title on every new session.
            self.server.titles += 1
            usage = None
            content = "Offline session"
        else:
            self.server.calls += 1
            self.server.prompt_texts.append(text)
            if "JSON handoff" in text:
                self.server.summaries += 1
                usage = cfg.get("summary_usage", SUMMARY)
                content = cfg.get("summary_text", json.dumps(VALID_HANDOFF))
            else:
                usage = cfg.get("usage", LOW)
                content = cfg.get("text", MAIN_TEXT)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for delta, finish in [({"role": "assistant", "content": content}, None), ({}, "stop")]:
            event = dict(id="offline", model="local", created=1, object="chat.completion.chunk",
                         choices=[dict(index=0, delta=delta, finish_reason=finish)])
            if finish and usage is not None:
                event["usage"] = usage
            self.wfile.write(("data: " + json.dumps(event) + "\n\n").encode())
        self.wfile.write(b"data: [DONE]\n\n")


def need(condition, *info):
    if not condition:
        raise AssertionError(info)


def make_home(base, name, repo, port, policy):
    home = base / name
    patch = home / "profiles/desktop/cordis.patch.yml"
    patch.parent.mkdir(parents=True)
    provider = dict(displayName="test", apiKeyEnv="MOCK_DSH_LOCAL", api="openai-completions",
                    baseURL=f"http://127.0.0.1:{port}/v1",
                    models=[dict(id="local", name="local", contextWindow=128000, input=["text"])])
    patch.write_text(yaml.safe_dump([
        dict(id="llm-pi-ai", config=dict(providers=dict(local=provider))),
        dict(id="agent-default-model", config=dict(provider="local", model="local"))]))
    (home / "mcp-bridge-policy.json").write_text(
        json.dumps(dict(roots=[str(repo)], max_permission="read-only", **policy)))
    return home


def env_for(home, snap):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("DSH_", "GIT_"))}
    env.update(DSH_HOME=str(home), DSH_MCP_NODE=str(snap.node), DSH_MCP_CLI_JS=str(snap.cli),
               MOCK_DSH_LOCAL="offline", PYTHONDONTWRITEBYTECODE="1")
    return env


def caller(rpc):
    seq = [20]

    def call(name, **args):
        seq[0] += 1
        reply = rpc("tools/call", dict(name=name, arguments=args), seq[0])
        return json.loads(reply["content"][0]["text"])
    return call


def run(call, repo, **args):
    base = dict(task="offline task", cwd=str(repo), permission_mode="read-only",
                provider="local", model="local", auto_fallback=False, timeout_sec=40)
    base.update(args)
    return call("dsh_run", **base)


def scenario_hint(base, repo, http, snap):
    home = make_home(base, "hint", repo, http.server_port,
                     dict(context_compact_mode="hint", context_compact_tokens=1024))
    http.cfg = dict(usage=HIGH, text=MAIN_TEXT)
    with connect([sys.executable, "-m", "dsh_mcp", "serve"], ROOT, env_for(home, snap)) as rpc:
        call = caller(rpc)
        first = run(call, repo, task="first", task_id="hint")
        need(first.get("ok"), first.get("reason"), first.get("context"))
        need(first["context"]["tokens"] == 1200, first["context"])
        need(first["context"]["status"] in ("reported", "partial"), first["context"])
        need(first["context_threshold_tokens"] == 1024, first.get("context_threshold_tokens"))
        need(first.get("compact_hint"), "missing compact_hint")
        need(first["total_usage"]["totalTokens"] == 1300, first["total_usage"])
        http.cfg = dict(usage=LOW, text=MAIN_TEXT)
        before = http.calls
        second = run(call, repo, task="second", task_id="hint")
        need(second.get("ok"), second.get("reason"), second.get("context"))
        need(second["context"]["tokens"] == 100, second["context"])
        need(second["context"]["peak_tokens"] == 1200, second["context"])
        need(second["total_usage"]["totalTokens"] == 150, second["total_usage"])
        need(second["turns"] == 2, second.get("turns"))
        need(http.calls == before + 1, http.calls, before)
    return "hint=ok"


def scenario_require(base, repo, http, snap):
    home = make_home(base, "require", repo, http.server_port,
                     dict(context_compact_mode="require", context_compact_tokens=1024))
    http.cfg = dict(usage=HIGH, text=MAIN_TEXT)
    with connect([sys.executable, "-m", "dsh_mcp", "serve"], ROOT, env_for(home, snap)) as rpc:
        call = caller(rpc)
        first = run(call, repo, task="initial", task_id="req")
        need(first.get("ok"), first.get("reason"))
        need(first["context"]["tokens"] == 1200, first["context"])
        before = http.calls
        blocked = run(call, repo, task="next", task_id="req")
        need(blocked.get("ok") is False and blocked.get("reason") == "handoff_required", blocked)
        need(blocked["context"]["tokens"] == 1200, blocked.get("context"))
        need(blocked["context_threshold_tokens"] == 1024, blocked.get("context_threshold_tokens"))
        need(http.calls == before, "handoff_required executed a model call")
        http.cfg = dict(usage=LOW, text=MAIN_TEXT)
        handoff = dict(goal="Finish M7", completed=["initial"], files=["a.py"],
                       next_steps=["verify"], constraints=["read-only"], risks=[])
        prompts_before = len(http.prompt_texts)
        rotated = run(call, repo, task="next", task_id="req", handoff=handoff)
        need(rotated.get("ok"), rotated.get("reason"), rotated.get("compaction"))
        need(rotated["compaction"]["trigger"] == "handoff", rotated.get("compaction"))
        need(rotated["compaction"]["rotated"] is True, rotated.get("compaction"))
        need(rotated["turns"] == 1, rotated.get("turns"))
        need(rotated["context"]["tokens"] == 100, rotated.get("context"))
        need(rotated["total_usage"]["totalTokens"] == 150, rotated.get("total_usage"))
        need(rotated["session_id"] != first["session_id"], "handoff did not rotate session")
        need("previous_task_id" in rotated, rotated)
        need(any("Task handoff context" in p and "Finish M7" in p
                 for p in http.prompt_texts[prompts_before:]), "structured handoff missing")
        need(http.calls == before + 1, http.calls, before)
        archived = call("dsh_sessions", cwd=str(repo), action="archived")
        need(any(t["task_id"] == rotated["previous_task_id"] for t in archived["tasks"]), archived)
        http.cfg = dict(usage=None, text=MAIN_TEXT)
        unknown = run(call, repo, task="unknown usage", task_id="unk")
        need(unknown.get("ok"), unknown.get("reason"), unknown.get("context"))
        need(unknown["context"]["status"] == "unknown", unknown.get("context"))
        need(unknown["context"]["tokens"] is None, unknown.get("context"))
        http.cfg = dict(usage=LOW, text=MAIN_TEXT)
        again = run(call, repo, task="again", task_id="unk")
        need(again.get("ok") and again.get("reason") != "handoff_required", again)
    return "require=ok"


def scenario_auto(base, repo, http, snap):
    home = make_home(base, "auto", repo, http.server_port,
                     dict(context_compact_mode="auto", context_compact_tokens=1024))
    http.cfg = dict(usage=HIGH, text=MAIN_TEXT)
    with connect([sys.executable, "-m", "dsh_mcp", "serve"], ROOT, env_for(home, snap)) as rpc:
        call = caller(rpc)
        first = run(call, repo, task="initial", task_id="auto")
        need(first.get("ok"), first.get("reason"))
        need(first["context"]["tokens"] == 1200, first["context"])
        http.cfg = dict(usage=LOW, text=MAIN_TEXT, summary_usage=SUMMARY,
                        summary_text=json.dumps(VALID_HANDOFF))
        before, summaries_before = http.calls, http.summaries
        rotated = run(call, repo, task="second", task_id="auto")
        need(rotated.get("ok"), rotated.get("reason"), rotated.get("compaction"))
        need(rotated["compaction"]["trigger"] == "auto", rotated.get("compaction"))
        need(rotated["compaction"]["rotated"] is True, rotated.get("compaction"))
        need(rotated["compaction"]["status"] == "rotated", rotated.get("compaction"))
        need(rotated["turns"] == 1, rotated.get("turns"))
        need(rotated["context"]["tokens"] == 100, rotated.get("context"))
        need(rotated["total_usage"]["totalTokens"] == 230, rotated.get("total_usage"))
        need(http.calls == before + 2, http.calls, before)
        need(http.summaries == summaries_before + 1, http.summaries, summaries_before)
        need(rotated["session_id"] != first["session_id"], "auto did not rotate session")
        need("previous_task_id" in rotated, rotated)
        http.cfg = dict(usage=HIGH, text=MAIN_TEXT)
        bad_first = run(call, repo, task="bad initial", task_id="auto-bad")
        need(bad_first.get("ok"), bad_first.get("reason"))
        need(bad_first["context"]["tokens"] == 1200, bad_first["context"])
        http.cfg = dict(usage=HIGH, text=MAIN_TEXT, summary_usage=SUMMARY,
                        summary_text="not json at all")
        before = http.calls
        failed = run(call, repo, task="bad second", task_id="auto-bad")
        need(failed.get("ok") is False and failed.get("reason") == "compaction_failed", failed)
        need(failed["compaction"]["rotated"] is False, failed.get("compaction"))
        need(failed["compaction"]["status"] == "compaction_failed", failed.get("compaction"))
        need(failed.get("retained_session_id") == bad_first["session_id"], failed)
        need("previous_task_id" not in failed, failed)
        need(http.calls == before + 1, http.calls, before)
        active = call("dsh_sessions", cwd=str(repo))["tasks"]
        match = next(t for t in active if t["task_id"] == "auto-bad")
        need(match["session_id"] == bad_first["session_id"], match)
    return "auto=ok"


def scenario_strict(base, repo, http, snap):
    home = make_home(base, "strict", repo, http.server_port,
                     dict(memory_isolation="strict"))
    http.cfg = dict(usage=LOW, text=MAIN_TEXT)
    with connect([sys.executable, "-m", "dsh_mcp", "serve"], ROOT, env_for(home, snap)) as rpc:
        call = caller(rpc)
        one = run(call, repo, task="task a", task_id="a")
        two = run(call, repo, task="task b", task_id="b")
        need(one.get("ok") and two.get("ok"), one.get("reason"), two.get("reason"))
        need(one["memory_isolation"] == "strict", one.get("memory_isolation"))
        need(one["isolation_inherited"] is False, one.get("isolation_inherited"))
        need("session_id" not in json.dumps(one), "strict leaked session_id")
        need("session_id" not in json.dumps(two), "strict leaked session_id")
        before = http.calls
        raw = run(call, repo, task="raw", task_id="raw", session_id="external-raw")
        need(raw.get("reason") == "memory_isolation_denied", raw)
        need(http.calls == before, "raw session_id executed a model call")
        missing = call("dsh_get_task", job_id=one["job_id"])
        need(missing.get("reason") == "memory_isolation_denied", missing)
        mismatch = call("dsh_get_task", job_id=one["job_id"], task_id="b")
        need(mismatch.get("reason") == "memory_isolation_denied", mismatch)
        matched = call("dsh_get_task", job_id=one["job_id"], task_id="a")
        need(matched["status"] == "completed" and matched["result"]["ok"], matched)
        need("session_id" not in json.dumps(matched), "strict leaked task result")
        unscoped = call("dsh_jobs", cwd=str(repo))
        need(unscoped.get("reason") == "memory_isolation_denied", unscoped)
        jobs = call("dsh_jobs", cwd=str(repo), task_id="a")
        need(jobs["jobs"] and all(j["task_id"] == "a" for j in jobs["jobs"]), jobs)
        need("session_id" not in json.dumps(jobs), "strict leaked job list")
        sessions = call("dsh_sessions", cwd=str(repo))
        by_id = {t["task_id"]: t for t in sessions["tasks"]}
        need(set(by_id) == {"a", "b"}, by_id)
        need("session_id" not in json.dumps(sessions), "strict leaked task list")
        for item in by_id.values():
            need(item["context"]["tokens"] == 100, item.get("context"))
            need(item["context"]["status"] in ("reported", "partial"), item.get("context"))
    stores = list((home / "mcp-bridge-dev").glob("*/tasks.sqlite"))
    need(len(stores) == 1, stores)
    store_dir = stores[0].parent
    sessions_dir = store_dir / "sessions"
    roots = [p for p in sessions_dir.iterdir() if p.is_dir()]
    need(len(roots) == 2, roots)
    db = sqlite3.connect(store_dir / "tasks.sqlite")
    try:
        rows = db.execute("SELECT task_id,session_root FROM tasks WHERE archived=0").fetchall()
    finally:
        db.close()
    stored = {row[0]: row[1] for row in rows}
    need(set(stored) == {"a", "b"}, stored)
    need(len(set(stored.values())) == 2, stored)
    expected = {tid: str(context_guard.task_session_root(store_dir, str(repo), tid))
                for tid in ("a", "b")}
    need(set(stored.values()) == set(expected.values()), stored, expected)
    need(all(Path(root).is_dir() and any(Path(root).rglob("*")) for root in stored.values()),
         "task session roots are empty", stored)
    default_sessions = home / "sessions"
    need(not default_sessions.exists() or not any(p.is_file() for p in default_sessions.rglob("*")),
         "DSH_HOME/sessions is not empty")
    return "strict=ok"


def trial():
    snap = discover()
    if not snap.ready or not os.getenv("DSH_MCP_NODE") or not (
            os.getenv("DSH_MCP_ROOT") or os.getenv("DSH_MCP_CLI_JS")):
        raise RuntimeError("Select a trusted CLI and Node")
    with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1", 0), Model) as http:
        base = Path(tmp).resolve()
        repo = base / "repo"
        repo.mkdir()
        http.cfg = {}
        http.calls = 0
        http.summaries = 0
        http.titles = 0
        http.prompt_texts = []
        threading.Thread(target=http.serve_forever, daemon=True).start()
        results = [
            scenario_hint(base, repo, http, snap),
            scenario_require(base, repo, http, snap),
            scenario_auto(base, repo, http, snap),
            scenario_strict(base, repo, http, snap),
        ]
        http.shutdown()
        print("M7_OK", " ".join(results),
              f"http_calls={http.calls} summaries={http.summaries} titles={http.titles}")


if __name__ == "__main__":
    trial()
