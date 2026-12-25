"""Check the installed wheel outside the source tree, without a DSH account."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from ops.m0_probe import connect, TOOLS


def smoke(python):
    python = python.absolute()
    command = python.parent/"dsh-mcp.exe"
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        env = {k:v for k,v in os.environ.items() if not k.startswith(("DSH_","PYTHON"))}
        env.update(USERPROFILE=str(root),HOME=str(root),DSH_HOME=str(root/"home"),
                   DSH_MCP_NODE=str(python),DSH_MCP_CLI_JS=str(root/"stub.py"))
        (root/"stub.py").write_text('import sys,json\nsys.stdin.read()\nprint(json.dumps(dict(type="final",text="wheel-ok",reason=dict(kind="completed"))))')
        subprocess.run([python,"-I","-c","import sys,dsh_mcp,pathlib; assert pathlib.Path(dsh_mcp.__file__).is_relative_to(sys.prefix)"],
                       cwd=root,env=env,check=True)
        probe = subprocess.run([command,"doctor","--json"],cwd=root,env=env,capture_output=True,check=True)
        if not json.loads(probe.stdout)["ready"]:
            raise AssertionError("doctor failed")
        for extra in ("0","1"):
            env["DSH_MCP_CAPABILITIES"]=extra
            with connect([str(command),"serve"],root,env) as rpc:
                names={row["name"] for row in rpc("tools/list",{},2)["tools"]}
                if not TOOLS.issubset(names) or len(names)!=(6 if extra=="0" else 11):
                    raise AssertionError("unexpected tools")
                call = rpc("tools/call",dict(name="dsh_run",arguments=dict(task="offline",temporary=True)),3)
                result = json.loads(call["content"][0]["text"])
                if not result.get("ok") or result.get("text")!="wheel-ok":
                    raise AssertionError("wheel job failed")
        print("INSTALLED_OK doctor tools=6/11 jobs=2")


if __name__=="__main__":
    smoke(Path(sys.argv[1]))

