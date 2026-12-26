"""Exercise a staged or installed plugin via stdio without a model account."""
import contextlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading

ROOT = Path(__file__).resolve().parents[1]
TOOLS = {"dsh_run","dsh_start_task","dsh_jobs","dsh_get_task","dsh_list_models","dsh_sessions"}


PLUGIN_TOOLS = TOOLS | {"dsh_ready","dsh_delegate","dsh_follow",
                        "dsh_list_pending_interactions","dsh_respond_interaction","dsh_read_events"}

@contextlib.contextmanager
def connect(command, cwd, env, capabilities=None):
    proc = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
    def stop():
        if proc.poll() is None:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
    timer = threading.Timer(45, stop)
    timer.start()
    def request(method, params, seq=1):
        data=dict(jsonrpc="2.0", method=method, params=params)
        if seq:
            data["id"]=seq
        print(json.dumps(data),file=proc.stdin,flush=True)
        if seq:
            for line in proc.stdout:
                response=json.loads(line)
                if response.get("id")==seq:
                    if "error" in response:
                        raise RuntimeError(f"{method} failed")
                    return response["result"]
            raise RuntimeError("MCP closed or timed out")
    try:
        request("initialize",dict(protocolVersion="2025-06-18",capabilities=capabilities or {},
                                  clientInfo=dict(name="m0",version="1")))
        request("notifications/initialized",{},0)
        request.process = proc
        yield request
    finally:
        proc.stdin.close()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            stop()
            proc.wait(timeout=5)
        proc.stdout.close()
        timer.cancel()


def hook_scope(plugin, cwd, root_id):
    event=dict(hook_event_name="UserPromptSubmit",session_id=root_id,cwd=str(cwd))
    reply=subprocess.run([sys.executable,str(plugin/"context.py")],input=json.dumps(event),
                         text=True,capture_output=True,check=True,timeout=10)
    return json.loads(reply.stdout)["additional_context"].split()[2].rstrip(".")


def probe(plugin):
    plugin=plugin.resolve()
    cfg=json.loads((plugin/"mcp.json").read_text(encoding="utf-8"))["mcpServers"]
    if list(cfg)!=["dsh"]:
        raise ValueError("Expected exactly one plugin DSH registration")
    server=cfg["dsh"]
    command=[server["command"]]+[a.replace("${PLUGIN_ROOT}",str(plugin)) for a in server["args"]]
    with tempfile.TemporaryDirectory() as tmp:
        base=Path(tmp)
        stub=base/"offline.py"
        stub.write_text("""import json,sys
from pathlib import Path
sys.stdin.read()
with Path('invocations').open('a') as log:
    log.write('run\\n')
print(json.dumps(dict(type='session',sessionId='offline-test')))
print(json.dumps(dict(type='final',reason=dict(kind='completed'),text='ok',sessionId='offline-test')))
""",encoding="utf8")
        env=dict(os.environ,DSH_HOME=str(base/"home"),DSH_MCP_CLI_JS=str(stub),
                 DSH_MCP_NODE=sys.executable,DSH_MCP_FALLBACKS=str(base/"empty.json"),
                 PLUGIN_ROOT=str(plugin),PYTHONDONTWRITEBYTECODE="1")
        policy=base/"policy.json"
        policy.write_text(json.dumps({"roots":[str(base)]}),encoding="utf8")
        env["DSH_MCP_POLICY"]=str(policy)
        scope=hook_scope(plugin,base,"m0")
        for mode,cmd,cwd in [("plugin",command,base),("standalone",[sys.executable,"-m","dsh_mcp","serve"],ROOT)]:
            with connect(cmd,cwd,env) as rpc:
                tools=rpc("tools/list",{},2)["tools"]
                if {x["name"] for x in tools}!=(PLUGIN_TOOLS if mode=="plugin" else TOOLS):
                    raise AssertionError("Unexpected MCP tools")
                if mode=="plugin":
                    call=rpc("tools/call",dict(name="dsh_run",arguments=dict(
                        scope_id=scope,intent="new",task="offline M0",task_id="isolated-test",cwd=tmp,permission_mode="read-only",
                        auto_fallback=False,enable_plugin_manager=False)),3)
                    result=json.loads(call["content"][0]["text"])
                    if not result.get("ok"):
                        raise AssertionError("Offline invocation failed")
                state=rpc("tools/call",dict(name="dsh_jobs",arguments={"cwd":tmp,"scope_id":scope}),4)
                jobs=json.loads(state["content"][0]["text"])["jobs"]
                if len(jobs)!=1 or jobs[0]["job_id"]!=result["job_id"] or jobs[0]["status"]!="completed":
                    raise AssertionError("Expected one completed job across both entry points")
        if (base/"invocations").read_text().splitlines()!=["run"]:
            raise AssertionError("Expected exactly one execution")
    return dict(plugin_tools=len(PLUGIN_TOOLS),standalone_tools=6,submissions=1,jobs=1,executions=1)


if __name__=="__main__":
    print(json.dumps(probe(Path(sys.argv[1]))))


