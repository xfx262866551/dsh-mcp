"""Explicit local trial with synthetic user directories, a real CLI and loopback only."""
import json
import os
from pathlib import Path
import subprocess
import sys
import site
import tempfile
from unittest.mock import patch

from dsh_mcp.discovery import KEYS, discover
from dsh_mcp.scope import scope_id
from ops.m0_package import build
from ops.m0_local import run
from ops.m0_probe import connect


def doctor(env, *args):
    p = subprocess.run([sys.executable, "-m", "dsh_mcp", "doctor", "--json", *args],
                       env=env, capture_output=True, timeout=70)
    return json.loads(p.stdout)


def trial():
    if not os.environ.get("DSH_MCP_NODE") or not any(os.environ.get(k) for k in ("DSH_MCP_ROOT","DSH_MCP_CLI_JS")):
        raise ValueError("Provide trusted CLI and Node paths explicitly")
    with tempfile.TemporaryDirectory() as folder:
        base = Path(folder)
        plugin = base/"plugin"
        build(plugin, base/"absent")
        env = {k:v for k,v in os.environ.items() if k in
               ("SystemRoot","SYSTEMROOT","WINDIR","PATH","PATHEXT","COMSPEC","TEMP","TMP",
                "PROGRAMFILES","PROGRAMFILES(X86)","PROGRAMW6432",*KEYS[:4])}
        env["PYTHONUSERBASE"] = site.getuserbase()
        identities = set()
        for label in ("alpha", "beta"):
            user = base/label
            user.mkdir()
            home = user/"数据 目录"
            scoped = dict(env, USERPROFILE=str(user), HOME=str(user), LOCALAPPDATA=str(user),
                          APPDATA=str(user), DSH_HOME=str(home))
            if discover(scoped).home_source!="environment" or (user/".dsh-mcp").exists():
                raise AssertionError("unexpected profile")
            result = doctor(scoped, "--save", "--probe")
            if result.get("probe") != "passed":
                raise AssertionError(result)
            clean = {k:v for k,v in scoped.items() if k not in KEYS}
            snapshot = discover(clean)
            if snapshot.home != home or not snapshot.ready or not doctor(clean)["ready"] or home.exists():
                raise AssertionError("selection or diagnostic side effect")
            identities.add(snapshot.namespace())
            with connect([sys.executable,str(plugin/"serve.py")],user,clean) as rpc:
                for i,(name,key) in enumerate([("dsh_jobs","jobs"),("dsh_sessions","tasks")],2):
                    args=dict(scope_id=scope_id("test",str(user)),cwd=str(user))
                    reply=rpc("tools/call", dict(name=name,arguments=args),i)
                    if json.loads(reply["content"][0]["text"])[key] != []:
                        raise AssertionError("non-empty history")
            with patch.dict(os.environ,clean,clear=True):
                run(plugin)
        if len(identities)!=2:
            raise AssertionError("cross-profile namespace")
        print("M21_OK synthetic_profiles=2 doctor_jobs=0 doctor_sessions=0 real_cli_loopback=2")


if __name__ == "__main__":
    trial()
