"""Real DSH and MCP subprocesses with an isolated desktop profile and a loopback model."""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer
import yaml
from ops.m0_local import Model
from ops.m0_probe import connect, hook_scope
from io import BytesIO


class AuditModel(Model):
    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        messages = json.dumps(json.loads(raw)["messages"])
        self.server.samples.append({mark for mark in ("MARK_A_71", "MARK_B_72", "MARK_C_73") if mark in messages})
        self.rfile = BytesIO(raw)
        super().do_POST()


def run(plugin):
    plugin=plugin.resolve()
    spec=json.loads((plugin/"mcp.json").read_text())["mcpServers"]["dsh"]
    cmd=[spec["command"]]+[s.replace("${PLUGIN_ROOT}",str(plugin)) for s in spec["args"]]
    with ThreadingHTTPServer(("127.0.0.1",0), AuditModel) as http, tempfile.TemporaryDirectory() as folder:
        http.samples=[]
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
        a,b,c="MARK_A_71","MARK_B_72","MARK_C_73"
        scenarios=[("main","api",a,a),("main","api","follow up",a),("main","api","third",a),
                   ("main","web",b,b),("other","api",c,c),("main","web","follow up",b),
                   ("other","api","follow up",c)]
        scenarios.extend([("main","","one off",None)]*10)
        seen={}
        for i,(chat,key,text,expected) in enumerate(scenarios):
            scope=hook_scope(plugin,root,chat)
            prior=seen.get((scope,key))
            selection=dict(task_id=key,intent="continue" if prior else "new") if key else dict(temporary=True)
            http.samples.clear()
            with connect(cmd,root,env) as rpc:
                def call(name,n,**args):
                    response=rpc("tools/call",dict(name=name,arguments=dict(cwd=folder,scope_id=scope,**args)),n)
                    return json.loads(response["content"][0]["text"])
                job=call("dsh_run",2,task=text,permission_mode="read-only",provider="local",model="local",
                         auto_fallback=False,enable_plugin_manager=False,timeout_sec=35,**selection)
                if not job.get("ok") or job.get("text","").strip()!="M0_LOCAL_OK":
                    raise AssertionError(("local execution",i,job.get("reason")))
                if not http.samples or any(sample-{expected} for sample in http.samples):
                    raise AssertionError(("foreign history",i))
                if key:
                    if not any(expected in sample for sample in http.samples):
                        raise AssertionError(("missing prior marker",i))
                    if prior and job["session_id"]!=prior:
                        raise AssertionError("lost session")
                    seen[scope,key]=job["session_id"]
                elif job.get("session_id"):
                    raise AssertionError("temporary session leaked")
                rows=call("dsh_sessions",3)["tasks"]
                if {item["task_id"] for item in rows}!={k for s,k in seen if s==scope}:
                    raise AssertionError("scope visibility")
                if i==2 and (len(rows)!=1 or len(call("dsh_jobs",4)["jobs"])!=3 or rows[0]["turns"]!=3):
                    raise AssertionError("three-turn count")
                if i in (2,6,16):
                    print("accepted submissions",i+1,"unique sessions",len(set(seen.values())),flush=True)
        if len(set(seen.values()))!=3 or len(list((home/"mcp-bridge-dev").glob("*/sessions/**/session.v*.jsonl*")))!=3:
            raise AssertionError("persistent file count")
        http.shutdown()
        print("AC1 AC2 AC3 PASS")


if __name__=="__main__":
    run(Path(sys.argv[1]))
