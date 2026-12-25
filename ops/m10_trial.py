"""Real DSH CLI + isolated SSE loopback. No personal model account or deployment."""
import os
from pathlib import Path
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer

from dsh_mcp.discovery import discover
from ops.m0_package import build
from ops.m0_probe import connect, hook_scope
from ops.m7_trial import Model, make_home, env_for, caller, LOW, need


def trial():
    snap = discover()
    if not snap.ready or not os.getenv("DSH_MCP_NODE") or not (
            os.getenv("DSH_MCP_ROOT") or os.getenv("DSH_MCP_CLI_JS")):
        raise RuntimeError("Select a trusted CLI and Node")
    with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1",0),Model) as http:
        base=Path(tmp).resolve()
        repo=base/"repo"
        repo.mkdir()
        (repo/"sample.py").write_text("print(123)")
        plugin=base/"plugin"
        build(plugin,base/"empty.json")
        home=make_home(base,"trial",repo,http.server_port,dict(memory_isolation="strict"))
        env=env_for(home,snap)
        env.update(DSH_MCP_DELEGATION="1",DSH_MCP_CAPABILITIES="1")
        http.cfg=dict(usage=LOW,text="local review complete")
        http.calls=http.titles=http.summaries=0
        http.prompt_texts=[]
        threading.Thread(target=http.serve_forever,daemon=True).start()
        try:
            tag=hook_scope(plugin,repo,"trial")
            opts=dict(cwd=str(repo),scope_id=tag)
            with connect([sys.executable,str(plugin/"serve.py")],repo,env) as rpc:
                call=caller(rpc)
                info=call("dsh_ready",**opts)
                need(info.get("ok"),info)
                def finish(res):
                    for _ in range(3):
                        if not res.get("pending"):
                            break
                        res=call("dsh_follow",scope_id=tag,run_id=res["run_id"],wait_seconds=8)
                    if res.get("outcome") != "completed":
                        for job in res.get("jobs",[]):
                            snap_job=call("dsh_get_task",scope_id=tag,job_id=job["job_id"],task_id=job["task_id"])
                            print("trial job",job["status"],snap_job.get("result",{}).get("error",""))
                    need(res.get("outcome")=="completed",res)
                    return res
                plan=dict(goal="检查示例程序的行为",parallel_goals=["分析测试缺口"],**opts)
                first=finish(call("dsh_delegate",**plan,wait_seconds=0))
                need(len(first["jobs"])==2 and http.calls==2,first)
                replay=finish(call("dsh_delegate",**plan))
                need(replay["run_id"]==first["run_id"] and http.calls==2,replay)
                job=first["jobs"][0]
                last=finish(call("dsh_delegate",**opts,goal="再检查一下语法",
                    continue_from=job["job_id"],verify_files=["sample.py"]))["jobs"][0]
                need(last["turns"]==2 and last["verification"]=="passed" and http.calls==3,last)
                foreign=call("dsh_follow",scope_id=hook_scope(plugin,repo,"other"),run_id=first["run_id"])
                need(foreign.get("reason")=="unknown_run",foreign)
                print("M10_OK parallel=2 calls=3 replay=0 turns=2 verification=passed scope=isolated")
        finally:
            http.shutdown()


if __name__=="__main__":
    trial()
