"""Real local CLI against a loopback model, in a disposable Git repository."""
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import tempfile
import threading

import yaml
from dsh_mcp.discovery import discover
from dsh_mcp.worktrees import git
from ops.m0_local import Model
from ops.m0_probe import connect, ROOT


def trial():
    snap = discover()
    if not snap.ready or not os.getenv("DSH_MCP_NODE") or not (os.getenv("DSH_MCP_CLI_JS") or os.getenv("DSH_MCP_ROOT")):
        raise RuntimeError("Specify trusted DSH and Node paths")
    with tempfile.TemporaryDirectory() as folder, ThreadingHTTPServer(("127.0.0.1",0),Model) as http:
        threading.Thread(target=http.serve_forever,daemon=True).start()
        base = Path(folder).resolve()
        home,repo,pool = base/"home",base/"repo",base/"trees"
        repo.mkdir()
        pool.mkdir()
        git(repo,"init","-q")
        (repo/"base.txt").write_text("initial")
        git(repo,"add","base.txt")
        git(repo,"-c","user.name=trial","-c","user.email=trial@example.invalid",
            "-c","commit.gpgsign=false","commit","-qm","initial")
        (repo/"base.txt").write_text("dirty main checkout")
        patch = home/"profiles/desktop/cordis.patch.yml"
        patch.parent.mkdir(parents=True)
        provider = dict(displayName="test",apiKeyEnv="MOCK_DSH_LOCAL",api="openai-completions",
                        baseURL=f"http://127.0.0.1:{http.server_port}/v1",
                        models=[dict(id="local",name="local",contextWindow=128000,input=["text"])])
        patch.write_text(yaml.safe_dump([
            dict(id="llm-pi-ai",config=dict(providers=dict(local=provider))),
            dict(id="agent-default-model",config=dict(provider="local",model="local"))]))
        (home/"mcp-bridge-policy.json").write_text(json.dumps(dict(roots=[str(repo)],
            max_permission="workspace-write",worktree_root=str(pool))))
        env={k:v for k,v in os.environ.items() if not k.startswith(("DSH_","GIT_"))}
        env.update(DSH_HOME=str(home),DSH_MCP_NODE=str(snap.node),DSH_MCP_CLI_JS=str(snap.cli),
                   MOCK_DSH_LOCAL="offline")
        def run(key):
            with connect([sys.executable,"-m","dsh_mcp","serve"], ROOT, env) as rpc:
                args = dict(task="offline",task_id=key,cwd=str(repo),worktree=True,
                            provider="local",model="local",permission_mode="workspace-write",
                            verify_files=["base.txt"],auto_fallback=False,timeout_sec=30)
                reply=rpc("tools/call",dict(name="dsh_run",arguments=args),2)
                result=json.loads(reply["content"][0]["text"])
                if not result.get("ok") or result.get("text","").strip()!="M0_LOCAL_OK":
                    raise AssertionError((result.get("reason"),result.get("error")))
                path=Path(result["worktree"]["path"])
                if path.parent!=pool or Path(result["cwd"])!=path or (path/"base.txt").read_text()!="initial":
                    raise AssertionError("unexpected checkout")
                return path,result["session_id"]
        with ThreadPoolExecutor(2) as workers:
            first,second = list(workers.map(run,["a","b"]))
        if first[0]==second[0] or first[1]==second[1] or (repo/"base.txt").read_text()!="dirty main checkout":
            raise AssertionError("isolation failed")
        http.shutdown()
        print("M5_OK real_cli=2 worktrees=2 sessions=2 primary_changes_preserved")


if __name__=="__main__":
    trial()
