import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import yaml
from dsh_mcp import capabilities as c
from dsh_mcp.policy import Policy, Denied


class NativeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.profile = self.root/"profiles/headless"
        self.folder = self.profile/"node_modules/local-demo"
        self.folder.mkdir(parents=True)
        self.entry = self.folder/"index.js"
        self.entry.write_text("throw Error('must not run')")
        (self.folder/"package.json").write_text(json.dumps(dict(name="local-demo",version="1.0.0")))
        self.activation = self.profile/"cordis.patch.yml"
        self.activation.write_text("- insert:\n  - {name: local-demo, id: demo}\n")
        self.policy = Policy((self.root,), "danger-full-access", native=("local-demo@1.0.0",))

    def plan(self, mode="danger-full-access", required=("local-demo",), optional=()):
        return c.plan(self.root,self.policy,mode,required,optional)

    def test_default_denied_and_version_pin(self):
        with self.assertRaises(Denied):
            self.plan("read-only")
        self.assertEqual(self.plan()["plugins"],["local-demo"])
        self.policy = Policy((self.root,), "danger-full-access", native=("local-demo@2.0.0",))
        with self.assertRaises(Denied):
            self.plan()

    def test_disabled_and_optional(self):
        self.activation.write_text("- insert:\n  - {name: local-demo, id: demo, disabled: true}")
        with self.assertRaises(Denied):
            self.plan()
        self.assertEqual(self.plan(required=[],optional=["local-demo"])["skipped"],["local-demo"])

    def test_inventory_separates_profiles_and_evidence(self):
        desktop = self.root/"profiles/desktop"
        desktop.mkdir()
        (desktop/"package.json").write_text(json.dumps({"dependencies":{"local-demo":"*"}}))
        (desktop/"cordis.patch.yml").write_text(yaml.safe_dump([
            dict(id="llm-pi-ai",config=dict(providers=dict(example=dict(apiKey="not-for-output",
                models=[dict(id="model-a")])))),
            dict(id="agent-preset",config=dict(name="example-agent"))]))
        rows = c.inventory(self.root,self.policy)["items"]
        self.assertNotIn("not-for-output",str(rows))
        self.assertEqual({r["kind"] for r in rows},{"plugin","agent","provider","model"})
        plugins = {r["source"]:r for r in rows if r["kind"]=="plugin"}
        self.assertTrue(plugins["headless"]["multiple_sources"])
        self.assertIsNone(plugins["headless"]["verified"])
        self.assertIsNone(plugins["desktop"]["installed"])
        self.assertFalse(plugins["desktop"]["authorized"])
        digest = self.plan()["revision"]
        evidence = {(digest,"local-demo"):123}
        def observed():
            return [x for x in c.inventory(self.root,self.policy,evidence=evidence)["items"] if x["verified"]]
        self.assertEqual(len(observed()),1)
        self.entry.write_text("new")
        self.assertEqual(observed(),[])

    def test_skills_never_read_bodies_or_foreign_project(self):
        project = self.root/"project"
        for base in (self.root/"skills",project/".agents/skills"):
            path = base/"same"/"SKILL.md"
            path.parent.mkdir(parents=True)
            path.write_text("never-return-instructions")
        data = c.inventory(self.root,self.policy,str(project))
        self.assertNotIn("never-return",str(data))
        skills = [x for x in data["items"] if x["kind"]=="skill"]
        self.assertEqual(len(skills),2)
        self.assertTrue(all(x["multiple_sources"] for x in skills))
        limited = c.inventory(self.root,Policy((self.folder,)),str(project))
        self.assertEqual(len([x for x in limited["items"] if x["kind"]=="skill"]),1)

    def test_mcp_dedup_and_loop_filter(self):
        rows = [dict(name="@deepseek-ai/dsh-mcp-client",id=f"mcp-{i}",
                     config=dict(serverName=name,command=cmd)) for i,(name,cmd) in enumerate(
                     [("dsh","hidden"),("alias","dsh_mcp"),("local","cmd"),("local","cmd")])]
        self.activation.write_text(yaml.safe_dump([dict(insert=rows)]))
        data = c.inventory(self.root,self.policy)
        self.assertEqual([r["name"] for r in data["items"] if r["kind"]=="mcp"],["local"])
        with self.assertRaises(Denied):
            self.plan()

    def test_invalid_sources_fail_closed(self):
        for invalid in ("- {id: foo, name: !!js dangerous}", "- &x [*x]", "bad", "- {name: a, name: b}",
                        "- {id: demo, name: '../outside'}", "- {insert: [false]}"):
            self.activation.write_text(invalid)
            self.assertIn("headless",c.inventory(self.root,self.policy)["issues"])
            with self.assertRaises(Denied):
                self.plan()

    def test_declared_does_not_mean_active(self):
        self.activation.write_text("[]")
        (self.profile/"package.json").write_text(json.dumps(dict(dependencies={"local-demo":"1.0.0"})))
        with self.assertRaises(Denied):
            self.plan()
        with self.assertRaises(Denied):
            self.plan(required=["local-demo"],optional=["local-demo"])

    def test_queued_change_blocks_execution(self):
        from dsh_mcp import server
        job = dict(permission="danger-full-access",capabilities=self.plan())
        self.entry.write_text("updated")
        with patch.object(server,"DSH_HOME",self.root),patch.object(server,"POLICY",self.policy), \
             patch.object(server._LOCAL,"job",job,create=True),patch.object(server._RUNTIME,"check"):
            with self.assertRaises(Denied):
                server._preflight()

    def test_policy_requires_pins(self):
        import os
        config = self.root/"policy.json"
        with patch.dict(os.environ,DSH_MCP_POLICY=str(config)):
            for native in (["*"],["local-demo"],["local-demo@^1"],"local-demo@1.0.0"):
                config.write_text(json.dumps(dict(roots=[str(self.root)],native_plugins=native)))
                with self.assertRaises(Denied):
                    Policy.load(self.root)


    def test_credential_config_and_duplicate_plugins(self):
        for config in ({"apiKey":"fake"},{"nested":[{"token":"fake"}]}):
            self.activation.write_text(yaml.safe_dump([dict(insert=[dict(id="demo",name="local-demo",config=config)])]))
            with self.assertRaises(Denied):
                self.plan()
        self.activation.write_text("- insert:\n  - {name: local-demo, id: a}\n  - {name: local-demo, id: b}")
        with self.assertRaises(Denied):
            self.plan()

    def test_no_retry_or_silent_fallback(self):
        from dsh_mcp import server
        with patch.object(server,"_EXTENDED",True),patch.object(server,"DSH_HOME",self.root), \
             patch.object(server,"_STORE",self.root/"store"),patch.object(server,"POLICY",self.policy), \
             patch.object(server,"_preflight"),patch.object(server,"_execute_dsh",return_value={"ok":False,"reason":"timeout"}) as run:
            result = json.loads(server.dsh_run("test",cwd=str(self.root),permission_mode="danger-full-access",
                                             required_plugins=["local-demo"],optional_plugins=["absent"],temporary=True))
            self.assertFalse(result["ok"])
            self.assertEqual(run.call_count,1)
            self.assertFalse(run.call_args.kwargs["auto_fallback"])
            self.assertEqual(result["capabilities"]["skipped"],["absent"])
            self.assertEqual(result["unverified_plugins"],["local-demo"])

    def test_extension_disabled(self):
        from dsh_mcp import server
        with patch.object(server,"_EXTENDED",False),patch.object(server,"_preflight"),patch.object(server,"_journal") as journal:
            result = json.loads(server.dsh_run("test",required_plugins=["local-demo"]))
            self.assertEqual(result["reason"],"capability_denied")
            journal.assert_not_called()

    def test_yaml11_bool_like_mapping_keys_preserved(self):
        self.activation.write_text(
            "- insert:\n"
            "  - name: local-demo\n"
            "    id: demo\n"
            "    config:\n"
            "      enabled: true\n"
            "      reasoningEfforts:\n"
            "        off: null\n"
            "        low: low\n"
            "        high: high\n"
            "      labels:\n"
            "        on: null\n"
            "        yes: null\n"
            "        no: null\n"
            "        OFF: null\n"
            "        Yes: null\n"
            "        y: null\n"
            "        n: null\n")
        parsed = c.entries(self.activation.read_bytes())
        config = parsed[0]["config"]
        self.assertEqual(list(config["reasoningEfforts"]), ["off", "low", "high"])
        self.assertEqual(list(config["labels"]), ["on", "yes", "no", "OFF", "Yes", "y", "n"])
        self.assertIs(config["enabled"], True)
        data = c.inventory(self.root, self.policy)
        self.assertNotIn("headless", data["issues"])
        self.assertEqual(self.plan()["plugins"], ["local-demo"])

    def test_yaml_unsafe_keys_and_constructs_still_rejected(self):
        for invalid in ("123", "null"):
            self.activation.write_text(
                "- insert:\n"
                "  - name: local-demo\n"
                "    id: demo\n"
                "    config:\n"
                "      bad:\n"
                f"        {invalid}: value\n")
            self.assertIn("headless", c.inventory(self.root, self.policy)["issues"], invalid)
            with self.assertRaises(Denied):
                self.plan()
        for invalid in (
            "- insert:\n  - &anchor {name: local-demo, id: demo}\n  - *alias\n",
            "- insert:\n  - {name: local-demo, id: demo, config: {effort: !!js '1'}}\n",
        ):
            self.activation.write_text(invalid)
            self.assertIn("headless", c.inventory(self.root, self.policy)["issues"])
            with self.assertRaises(Denied):
                self.plan()
