"""Real DSH plugin activation, with only a loopback model and disposable profiles."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import uuid
from http.server import HTTPServer

import yaml
from dsh_mcp.discovery import discover
from ops.m0_local import Model
from ops.m0_probe import connect, TOOLS, hook_scope
from ops.m0_package import build

NAME = "m22-local-witness"


def trial():
    snap = discover()
    if not snap.ready or not os.getenv("DSH_MCP_NODE") or not (os.getenv("DSH_MCP_ROOT") or os.getenv("DSH_MCP_CLI_JS")):
        raise RuntimeError("Specify trusted DSH and Node paths")
    with tempfile.TemporaryDirectory() as folder, HTTPServer(("127.0.0.1",0),Model) as http:
        threading.Thread(target=http.serve_forever,daemon=True).start()
        root = Path(folder).resolve()
        home = root/"home"
        profile = home/"profiles/headless"
        package = profile/"node_modules"/NAME
        package.mkdir(parents=True)
        marker = root/"marker"
        nonce = uuid.uuid4().hex
        manifest = dict(name=NAME,version="1.0.0",main="index.js",type="module")
        (package/"package.json").write_text(json.dumps(manifest))
        (package/"index.js").write_text(
            'import {appendFileSync} from "node:fs";\n'
            'export const name = "'+NAME+'";\n'
            'export function apply(){if(process.env.DSH_MCP_RECEIPT) process.stderr.write("DSH-MCP-READY "+process.env.DSH_MCP_RECEIPT+" "+name+"\\n");'
            'appendFileSync('+json.dumps(str(marker))+','+json.dumps(nonce+"\n")+');}\n')
        config = profile/"cordis.patch.yml"
        config.write_text(yaml.safe_dump([dict(insert=[dict(id=NAME,name=NAME)])]))
        provider = dict(displayName="test",apiKeyEnv="MOCK_DSH_LOCAL",api="openai-completions",
                        baseURL=f"http://127.0.0.1:{http.server_port}/v1",
                        models=[dict(id="local",name="local",contextWindow=128000,input=["text"])])
        desktop = home/"profiles/desktop/cordis.patch.yml"
        desktop.parent.mkdir()
        desktop.write_text(yaml.safe_dump([
            dict(id="llm-pi-ai",config=dict(providers=dict(local=provider))),
            dict(id="agent-default-model",config=dict(provider="local",model="local"))]))
        env = {k:v for k,v in os.environ.items() if k in
               ("SYSTEMROOT","WINDIR","PATH","PATHEXT","COMSPEC","TEMP","TMP","USERPROFILE","APPDATA","LOCALAPPDATA")}
        env.update(DSH_HOME=str(home),MOCK_DSH_LOCAL="offline",DSH_MCP_NODE=str(snap.node),
                   DSH_MCP_CLI_JS=str(snap.cli),PYTHONPATH=str(Path(__file__).resolve().parents[1]))
        native = subprocess.run([snap.node,snap.cli,"--profile","headless","--patch",desktop,"--json","-"],
                                cwd=root,env=env,input=b"hello",capture_output=True,timeout=45)
        if native.returncode or not marker.exists() or marker.read_text().splitlines()!=[nonce]:
            raise AssertionError((native.returncode,native.stderr[-1400:],native.stdout[-500:]))
        print("native OK",flush=True)
        policy = home/"mcp-bridge-policy.json"
        policy.write_text(json.dumps(dict(roots=[str(root)],max_permission="danger-full-access",
                                          native_plugins=[NAME+"@1.0.0"])))
        command = [sys.executable,"-m","dsh_mcp","serve"]
        def call(rpc,name,**args):
            reply = rpc("tools/call",dict(name=name,arguments=args),4)
            return json.loads(reply["content"][0]["text"])
        opts = dict(task="test",task_id="native",permission_mode="danger-full-access",
                    required_plugins=[NAME],provider="local",model="local",timeout_sec=35)
        protected = {p:p.read_bytes() for p in (desktop,config,package/"index.js",package/"package.json",policy)}
        extended = dict(env,DSH_MCP_CAPABILITIES="1")
        with connect(command,root,extended) as rpc:
            extra = {"dsh_doctor","dsh_capabilities","dsh_list_plugins","dsh_list_skills","dsh_refresh"}
            assert {t["name"] for t in rpc("tools/list",{},2)["tools"]} == TOOLS|extra
            for name in extra:
                answer = call(rpc,name)
                if name=="dsh_list_plugins":
                    assert any(r["name"]==NAME and r["authorized"] for r in answer["items"]),answer
            assert not call(rpc,"dsh_run",**(opts|dict(permission_mode="read-only")))["ok"]
            assert not call(rpc,"dsh_run",**(opts|dict(required_plugins=["missing"])))["ok"]
            assert not call(rpc,"dsh_jobs")["jobs"]
            assert marker.read_text().splitlines()==[nonce]
            single = call(rpc,"dsh_run",**(opts|dict(temporary=True,task_id="")))
            assert single["ok"] and single["plugin_receipts"]==[NAME],single.get("reason")
            assert marker.read_text().splitlines()==[nonce]*2
        plugin = root/"plugin"
        assert build(plugin,root/"no-config")=="bundled"
        manual = root/"manual.json"
        manual.write_text(json.dumps(dict(mcpServers=dict(dsh=dict(command="python")))))
        assert build(root/"companion",manual)=="skills-only"
        assert not (root/"companion/mcp.json").exists()
        tag = hook_scope(plugin,root,"m22")
        scope = dict(scope_id=tag,cwd=str(root))
        opts.update(scope)
        with connect([sys.executable,str(plugin/"serve.py")],root,extended) as rpc:
            for turn in range(3):
                opts["intent"]="new" if turn==0 else "continue"
                result = call(rpc,"dsh_run",**opts)
                if not result.get("ok") or result.get("text","").strip()!="M0_LOCAL_OK":
                    raise AssertionError((result.get("reason"),result.get("error")))
                if not turn:
                    session = result["session_id"]
                assert session == result["session_id"]
                assert marker.read_text().splitlines()==[nonce]*(turn+3)
                assert result["plugin_receipts"]==[NAME]
            assert len(call(rpc,"dsh_sessions",**scope)["tasks"])==1
            assert any(r["verified"] for r in call(rpc,"dsh_list_plugins")["items"] if r["name"]==NAME)
        assert all(p.read_bytes()==expected for p,expected in protected.items())
        config.write_text(yaml.safe_dump([dict(insert=[dict(id=NAME,name=NAME,disabled=True)])]))
        with connect(command,root,extended) as rpc:
            assert not call(rpc,"dsh_run",**opts)["ok"]
            assert len(call(rpc,"dsh_jobs",**scope)["jobs"])==3
            assert call(rpc,"dsh_run",**(opts|dict(required_plugins=[])))["reason"]=="conflict"
            assert marker.read_text().splitlines()==[nonce]*5
        config.write_bytes(protected[config])
        with connect(command,root,env) as rpc:
            assert {t["name"] for t in rpc("tools/list",{},2)["tools"]}==TOOLS
            assert call(rpc,"dsh_sessions",**scope)["tasks"][0]["session_id"]==session
        print("M22_OK native=1 standalone=1 plugin=3 sessions=1 denied_before_jobs=3 tools=11->6")
        http.shutdown()


if __name__ == "__main__":
    trial()
