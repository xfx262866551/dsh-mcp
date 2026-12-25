"""Optional offline integration test using a real DSH CLI and loopback model."""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
import yaml
from ops.m0_probe import connect, PLUGIN_TOOLS, hook_scope


class Model(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(200)
        self.send_header("Content-Type","text/event-stream")
        self.end_headers()
        for delta,finish in [({"role":"assistant","content":"M0_LOCAL_OK"},None),({},"stop")]:
            data=dict(id="offline",model="local",created=1,object="chat.completion.chunk",
                      choices=[dict(index=0,delta=delta,finish_reason=finish)])
            self.wfile.write(("data: "+json.dumps(data)+"\n\n").encode())
        self.wfile.write(b"data: [DONE]\n\n")


def run(plugin):
    plugin=plugin.resolve()
    spec=json.loads((plugin/"mcp.json").read_text(encoding="utf8"))["mcpServers"]["dsh"]
    cmd=[spec["command"]]+[s.replace("${PLUGIN_ROOT}",str(plugin)) for s in spec["args"]]
    with HTTPServer(("127.0.0.1",0),Model) as http, tempfile.TemporaryDirectory() as folder:
        threading.Thread(target=http.serve_forever,daemon=True).start()
        root=Path(folder)
        home=root/"home"
        cfg=home/"profiles"/"desktop"/"cordis.patch.yml"
        cfg.parent.mkdir(parents=True)
        provider=dict(displayName="test",apiKeyEnv="MOCK_DSH_LOCAL",api="openai-completions",
                      baseURL=f"http://127.0.0.1:{http.server_port}/v1",
                      models=[dict(id="local",name="local",contextWindow=128000,input=["text"])])
        cfg.write_text(yaml.safe_dump([
            dict(id="llm-pi-ai",config=dict(providers=dict(local=provider))),
            dict(id="agent-default-model",config=dict(provider="local",model="local"))]))
        env=dict({k:v for k,v in os.environ.items() if k!="DSH_MCP_POLICY"},DSH_HOME=str(home),MOCK_DSH_LOCAL="offline",PLUGIN_ROOT=str(plugin),
                 DSH_MCP_FALLBACKS=str(root/"none"),PYTHONDONTWRITEBYTECODE="1")
        with connect(cmd,root,env) as rpc:
            if {t["name"] for t in rpc("tools/list",{},2)["tools"]}!=PLUGIN_TOOLS:
                raise AssertionError("tool mismatch")
            def call(name,seq,**options):
                reply=rpc("tools/call",dict(name=name,arguments=dict(cwd=folder,scope_id=hook_scope(plugin,root,"m0"),**options)),seq)
                return json.loads(reply["content"][0]["text"])
            job=call("dsh_run",3,intent="new",task="M0 local sample",task_id="m0-local",permission_mode="read-only",
                     provider="local",model="local",auto_fallback=False,enable_plugin_manager=False,timeout_sec=30)
            jobs=call("dsh_jobs",4)["jobs"]
            sessions=call("dsh_sessions",5)["tasks"]
            if not job.get("ok") or job.get("text","").strip()!="M0_LOCAL_OK":
                raise AssertionError("No local completion")
            if len(jobs)!=1 or jobs[0]["job_id"]!=job["job_id"] or len(sessions)!=1 or sessions[0]["session_id"]!=job["session_id"]:
                raise AssertionError("Unexpected jobs or sessions")
            print("DSH_LOCAL_OK tools=9 jobs=1 sessions=1")
        http.shutdown()


if __name__=="__main__":
    run(Path(sys.argv[1]))
