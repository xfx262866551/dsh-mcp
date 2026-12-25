"""Exercise both routes with identical synthetic jobs via MCP. No billable calls."""
import json
import os
from pathlib import Path
import shutil
import statistics
import sys
import tempfile
import time
from decimal import Decimal

import yaml

from ops.m0_probe import connect, ROOT

STUB = """
import json,sys,yaml
patch=yaml.safe_load(open(sys.argv[sys.argv.index("--patch")+1],encoding="utf8"))
model=next(v["config"]["model"] for v in patch if v.get("id")=="agent-default-model")
size=int(sys.stdin.read())
print(json.dumps(dict(type="status",phase="step_end",usage=dict(inputTokens=size,outputTokens=100))))
print(json.dumps(dict(type="final",reason=dict(kind="completed"),text=model)))
"""


def compare():
    with tempfile.TemporaryDirectory() as folder:
        base = Path(folder)
        home = base/"home"
        patch = home/"profiles/desktop/cordis.patch.yml"
        patch.parent.mkdir(parents=True)
        patch.write_text(yaml.safe_dump([
            dict(id="llm-pi-ai",config=dict(providers=dict(example=dict(
                models=[dict(id=x) for x in ("standard","light")])))),
            dict(id="agent-default-model",config=dict(provider="example",model="standard"))]))
        shutil.copyfile(ROOT/"examples/mcp-prices.json",home/"mcp-prices.json")
        stub = base/"fixture.py"
        stub.write_text(STUB)
        env = {k:v for k,v in os.environ.items() if not k.startswith("DSH_")}
        env.update(DSH_HOME=str(home),DSH_MCP_CLI_JS=str(stub),DSH_MCP_NODE=sys.executable)
        results = {"default":[],"economy":[]}
        with connect([sys.executable,"-m","dsh_mcp","serve"],ROOT,env) as rpc:
            for i,size in enumerate((1000,2000,3000,4000)):
                for mode in (list(results) if i%2==0 else reversed(results)):
                    args = dict(task=str(size),temporary=True,routing_mode=mode,
                                expected_input_tokens=size,expected_output_tokens=100)
                    started = time.monotonic()
                    reply = rpc("tools/call",dict(name="dsh_run",arguments=args),i+10)
                    job = json.loads(reply["content"][0]["text"])
                    elapsed = time.monotonic()-started
                    expected = "standard" if mode=="default" else "light"
                    if not job.get("ok") or job.get("text")!=expected:
                        raise AssertionError((mode,job.get("reason"),job.get("error")))
                    results[mode].append((elapsed,job["total_usage"]["totalTokens"],
                                          Decimal(job["routing"]["estimated_cost"])))
        return {mode:dict(completed=len(rows),tasks=4,median_ms=round(statistics.median(
            x[0] for x in rows)*1000),tokens=sum(x[1] for x in rows),
            simulated_usd=str(sum(x[2] for x in rows))) for mode,rows in results.items()}


if __name__=="__main__":
    print(json.dumps(compare()))

