import inspect
import uuid
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import yaml

from dsh_mcp import server as bridge, pricing
from dsh_mcp.policy import Policy, Denied


class Economy(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.file = self.root/"mcp-prices.json"
        self.rates = json.loads((Path(__file__).resolve().parents[1]/"examples/mcp-prices.json").read_text(encoding="utf8"))
        self.rates["models"].append(dict(provider="foreign",model="free",input_per_million=0,output_per_million=0))
        self.file.write_text(json.dumps(self.rates))
        config = self.root/"desktop.yml"
        config.write_text(yaml.safe_dump([
            dict(id="agent-default-model",config=dict(provider="example",model="standard")),
            dict(id="llm-pi-ai",config=dict(providers=dict(example=dict(models=[
                 dict(id="standard"),dict(id="light"),dict(id="unknown")]),foreign=dict(models=[dict(id="free")]))))]))
        for name,value in dict(DSH_HOME=self.root,POLICY=Policy((self.root,)),_STORE=self.root/"store",
                               DSH_CLI_JS=Path(__file__),DESKTOP_PATCH=config,_COOLDOWN={},
                               FALLBACKS_FILE=self.root/"absent").items():
            self.enterContext(patch.object(bridge,name,value))
        self.enterContext(patch.object(bridge,"_preflight"))
        self.success = dict(ok=True,usage=dict(inputTokens=1000,outputTokens=100))
        self.run_once = self.enterContext(patch.object(bridge,"_run_once",return_value=self.success))

    def job(self,**kwargs):
        args = dict(cwd=str(self.root),temporary=True,routing_mode="economy",
                    expected_input_tokens=1000,expected_output_tokens=100)
        return json.loads(bridge.dsh_run("offline",**(args|kwargs)))

    def test_cheapest_local_and_explicit(self):
        result=self.job(auto_fallback=False)
        self.assertEqual(result["attempts"][0]["model"],"light")
        self.assertEqual(result["routing"]["estimated_cost"],"0.0014")
        self.assertEqual(self.job(model="standard")["attempts"][0]["model"],"standard")
        self.assertEqual(self.job(routing_mode="default")["attempts"][0]["model"],"standard")
        self.assertFalse(self.job(provider="foreign")["ok"])

    def test_mix_changes_winner_and_no_foreign_switch(self):
        self.rates["models"][1]["output_per_million"]="40"
        self.file.write_text(json.dumps(self.rates))
        with patch.object(bridge,"POLICY",Policy((self.root,),providers=("example","foreign"))):
            self.assertEqual(self.job(expected_output_tokens=1)["attempts"][0]["model"],"light")
            self.assertEqual(self.job(expected_output_tokens=1000)["attempts"][0]["model"],"standard")

    def test_unknown_or_invalid_prices(self):
        self.file.unlink()
        result=self.job()
        self.assertEqual(result["attempts"][0]["model"],"standard")
        self.assertIsNone(result["routing"]["estimated_cost"])
        self.file.write_text('{"currency":"USD","currency":"EUR","models":[]}')
        self.assertEqual(self.job()["reason"],"configuration")
        self.assertTrue(self.job(routing_mode="default")["ok"])
        for value in (-1,True,"NaN",None):
            self.rates["models"][0]["input_per_million"]=value
            self.file.write_text(json.dumps(self.rates))
            with self.assertRaises(Denied):
                pricing.load(self.root)

    def test_missing_metrics(self):
        for usage in (dict(totalTokens=5),dict(inputTokens=1,outputTokens=2,cacheReadTokens=3),
                      dict(inputTokens=1,outputTokens=2,totalTokens=5)):
            self.run_once.return_value=dict(ok=True,usage=usage)
            self.assertIsNone(self.job()["routing"]["estimated_cost"])
        mixed=bridge._parse_dsh_jsonl("\n".join(json.dumps(dict(type="status",phase="step_end",usage=q))
                    for q in [dict(totalTokens=3),dict(inputTokens=1,outputTokens=1)]))
        self.assertTrue(mixed["usage_incomplete"])

    def test_retry_total_and_cooldown(self):
        self.run_once.side_effect=[dict(self.success,ok=False,error="HTTP 503"),self.success]
        output=self.job()
        self.assertEqual(output["routing"]["estimated_cost"],"0.0056")
        self.assertEqual([x["model"] for x in output["attempts"]],["light","standard"])
        self.run_once.side_effect=None
        self.assertEqual(self.job()["attempts"][0]["model"],"standard")

    def test_delegation_retry_never_crosses_provider_or_replays_side_effects(self):
        failed=dict(self.success,ok=False,error="HTTP 503")
        with patch.object(bridge._LOCAL,"job",{"delegation":{"index":0}},create=True), \
                patch.object(bridge,"POLICY",Policy((self.root,),providers=("example","foreign"))):
            choices,_=bridge._build_candidates("","","",True,1)
            self.assertEqual([c["provider"] for c in choices],["example","example"])
            def delegated():
                opts=inspect.signature(bridge.dsh_start_task).bind("test",cwd=str(self.root),temporary=True,
                            routing_mode="economy",expected_input_tokens=1000,expected_output_tokens=100)
                opts.apply_defaults()
                return bridge._submit(opts.arguments,False,delegation=dict(run_id=uuid.uuid4().hex,
                                       fingerprint="test",index=0,count=1))
            self.run_once.side_effect=[dict(failed,tools_used=["read"]),self.success]
            self.assertEqual(len(delegated()["attempts"]),1)
            self.run_once.side_effect=[dict(failed,session_id="",tools_used=[]),self.success]
            self.assertEqual(len(delegated()["attempts"]),2)

    def test_partial_retry_no_estimate(self):
        self.run_once.side_effect=[dict(ok=False,error="HTTP 503"),self.success]
        output=self.job()
        self.assertIsNone(output["routing"]["estimated_cost"])
        self.assertEqual(output["routing"]["priced_attempts"],1)

    def test_invalid_input_no_job(self):
        self.assertFalse(self.job(expected_output_tokens=0)["ok"])
        self.assertFalse(self.job(routing_mode="random")["ok"])
        self.run_once.assert_not_called()

