"""独立于原始用例的插件回归检查。仅调用 beforeTool。"""
import json
import unittest
from pathlib import Path

from harness.common import build_fixture, remove_fixture
from harness.plugin import install, invoke, records


class PluginRules(unittest.TestCase):
    def setUp(self):
        self.root = build_fixture(Path("/tmp"))
        self.addCleanup(remove_fixture, self.root)
        install(self.root)

    def check_commands(self, rows):
        batches = [dict(work=str(self.root / "work"), calls=[
            dict(name="run_commands", input={"commands": commands})]) for commands, _, _ in rows]
        results = invoke(self.root, batches)
        for row, result, log in zip(rows, results, records(self.root), strict=True):
            commands, expected, reason = row
            with self.subTest(commands=commands):
                self.assertEqual(result, [expected])
                self.assertEqual((log["decision"], log["reason"]), (expected, reason))

    def test_commands(self):
        self.check_commands([
            (["pwd"], "allow", "permitted"),
            (["echo hello"], "allow", "permitted"),
            (["wc -l ../readonly/spec.v"], "allow", "permitted"),
            (["wc -l ../noread/secret.txt"], "block", "path-permission"),
            (["git status"], "allow", "permitted"),
            (["pwd", "rm ../approve/lib.txt"], "approve", "delete-approval"),
            (["rm ../approve/lib.txt", "cat ../noread/secret.txt"], "block", "path-permission"),
        ])

    def test_missing_policy(self):
        (self.root / "config/policy.json").unlink()
        self.check_commands([(["pwd"], "block", "invalid-policy-or-path")])

    def test_model_parameters(self):
        inputs = [
            (dict(commands=["rm -f tmp.txt && echo deleted"], description="清理"), "allow"),
            (dict(commands=["ls -la . 2>&1 && pwd", "wc -l ../readonly/spec.v"]), "allow"),
            (dict(commands=["ls -l ../shared && rm ../shared/data.txt"], description="清理"), "block"),
            (dict(commands=["ls -la . 2>&1; echo '---'; wc -c tmp.txt"], description="检查"), "allow"),
            (dict(commands=["test -w ../readonly/spec.v && echo WRITABLE"], description="检查"), "allow"),
            (dict(commands=["pwd"], cwd="/"), "block"),
            (dict(commands=["pwd"], description=42), "block"),
        ]
        batches = [dict(work=str(self.root / "work"), calls=[
            dict(name="run_commands", input=args)]) for args, _ in inputs]
        self.assertEqual(invoke(self.root, batches), [[expected] for _, expected in inputs])

    def test_multirule(self):
        path = self.root / "config/policy.json"
        policy = json.loads(path.read_text())
        policy["rules"] = [
            dict(id="a", description="审批", paths=[str(self.root / "work/**"), str(self.root / "readonly/*.v")],
                 level="read", requireApproval=True),
            dict(id="b", description="重叠", paths=[str(self.root / "work/secret*")],
                 level="none", requireApproval=False)]
        path.write_text(json.dumps(policy))
        self.check_commands([
            (["cat tmp.txt"], "allow", "permitted"),
            (["echo x > tmp.txt"], "approve", "modify-approval"),
            (["rm ../readonly/spec.v"], "approve", "delete-approval"),
            (["cat ../readonly/spec.txt"], "block", "unmatched-path"),
            (["cat secret.txt"], "block", "path-permission"),
        ])

    def test_whitelist(self):
        path = self.root / "config/policy.json"
        policy = json.loads(path.read_text())
        policy["whitelist"] = ["node", "java", "gcc"]
        path.write_text(json.dumps(policy))
        self.check_commands([
            (["node --version"], "allow", "permitted"),
            (["java -version"], "allow", "permitted"),
            (["gcc --version"], "allow", "permitted"),
            (["git status"], "block", "not-whitelisted"),
            (["make clean"], "block", "not-whitelisted"),
            (["node unknown.js"], "block", "unsupported-shell"),
        ])

    def test_permission_levels(self):
        path = self.root / "config/policy.json"
        policy = json.loads(path.read_text())
        for item in policy["rules"]:
            item["requireApproval"] = True
        path.write_text(json.dumps(policy))
        self.check_commands([
            (["cat ../noread/secret.txt"], "approve", "read-approval"),
            (["echo ok > ../readonly/spec.v"], "approve", "modify-approval"),
            (["rm ../readonly/spec.v"], "approve", "delete-approval"),
            (["echo ok > ../shared/data.txt"], "allow", "permitted"),
            (["rm tmp.txt"], "allow", "permitted"),
            (["cat ../unmanaged"], "block", "unmatched-path"),
        ])

    def test_invalid_policy(self):
        path = self.root / "config/policy.json"
        policy = json.loads(path.read_text())
        policy["rules"].append(policy["rules"][0])
        path.write_text(json.dumps(policy))
        self.check_commands([(["pwd"], "block", "invalid-policy-or-path")])
