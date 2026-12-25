"""Exercise real DSH turns; the loopback fixture supplies usage and the repaired file."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import tempfile
import threading

import yaml
from dsh_mcp.discovery import discover
from dsh_mcp.worktrees import git
from ops.m0_probe import connect, hook_scope
from ops.m0_package import build


class Model(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_POST(self):
        messages=json.loads(self.rfile.read(int(self.headers["Content-Length"])))["messages"]
        self.server.calls+=1
        if "Continue the same task" in json.dumps(messages):
            self.server.repairs+=1
            tree,=self.server.pool.iterdir()
            (tree/"result.json").write_text('{"value":42}')
        self.send_response(200)
        self.send_header("Content-Type","text/event-stream")
        self.end_headers()
        for delta,finish in [({"role":"assistant","content":"offline"},None),({},"stop")]:
            event=dict(id="offline",model="local",created=1,object="chat.completion.chunk",
                       choices=[dict(index=0,delta=delta,finish_reason=finish)])
            if finish:
                event["usage"]=dict(prompt_tokens=60,completion_tokens=40,total_tokens=100)
            self.wfile.write(("data: "+json.dumps(event)+"\n\n").encode())
        self.wfile.write(b"data: [DONE]\n\n")


def trial():
    snap=discover()
    if not snap.ready or not os.getenv("DSH_MCP_NODE") or not (os.getenv("DSH_MCP_ROOT") or os.getenv("DSH_MCP_CLI_JS")):
        raise RuntimeError("Select a trusted CLI and Node")
    with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1",0),Model) as http:
        base=Path(tmp).resolve()
        home,repo,plugin,pool=base/"home",base/"repo",base/"plugin",base/"trees"
        repo.mkdir()
        pool.mkdir()
        http.pool=pool
        http.calls=http.repairs=0
        threading.Thread(target=http.serve_forever,daemon=True).start()
        git(repo,"init","-q")
        git(repo,"-c","user.name=trial","-c","user.email=trial@example.invalid",
            "-c","commit.gpgsign=false","commit","--allow-empty","-qm","start")
        build(plugin,base/"none")
        tag=hook_scope(plugin,repo,"trial")
        patch=home/"profiles/desktop/cordis.patch.yml"
        patch.parent.mkdir(parents=True)
        provider=dict(displayName="test",apiKeyEnv="MOCK_DSH_LOCAL",api="openai-completions",
                      baseURL=f"http://127.0.0.1:{http.server_port}/v1",
                      models=[dict(id="local",name="local",contextWindow=128000,input=["text"])])
        patch.write_text(yaml.safe_dump([
            dict(id="llm-pi-ai",config=dict(providers=dict(local=provider))),
            dict(id="agent-default-model",config=dict(provider="local",model="local"))]))
        (home/"mcp-bridge-policy.json").write_text(json.dumps(dict(roots=[str(repo)],max_repairs=2,
            max_permission="workspace-write",worktree_root=str(pool))))
        env={k:v for k,v in os.environ.items() if not k.startswith(("DSH_","GIT_"))}
        env.update(DSH_HOME=str(home),DSH_MCP_NODE=str(snap.node),DSH_MCP_CLI_JS=str(snap.cli),
                   MOCK_DSH_LOCAL="offline")
        cmd=[sys.executable,str(plugin/"serve.py")]
        def call(rpc,name,**args):
            data=rpc("tools/call",dict(name=name,arguments=dict(scope_id=tag,**args)),2)
            return json.loads(data["content"][0]["text"])
        with connect(cmd,repo,env) as rpc:
            result=call(rpc,"dsh_run",task="Prepare result.json",cwd=str(repo),task_id="fix",
                        intent="new",worktree=True,max_repairs=2,token_budget=1000,timeout_sec=40,
                        permission_mode="workspace-write",verify_files=["result.json"])
            if not result.get("ok") or http.repairs<1 or result["repair"]["attempts"]!=1:
                http.shutdown()
                raise AssertionError((http.calls,result.get("reason"),result.get("repair"),result.get("total_usage")))
            assert not (repo/"result.json").exists()
        with connect(cmd,repo,env) as rpc:
            assert len(call(rpc,"dsh_sessions",cwd=str(repo))["tasks"])==1
            saved=call(rpc,"dsh_get_task",job_id=result["job_id"])
            assert saved["repair"]["stop"]=="passed" and saved["verification_ok"]
        print("M6_OK turns=2 sessions=1 repairs=1 worktrees=1 restart=passed",http.calls,"HTTP requests",result["total_usage"])
        http.shutdown()


if __name__=="__main__":
    trial()
