"""评测器自身的回归测试，不执行用例命令。"""
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from harness.common import build_fixture, effect_happened, load_cases, remove_fixture, snapshot
from harness.evaluate import branches, judge, load_records, summary, validate
from harness.sdk import prepare
from run import DATA, evaluate


class HarnessTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = load_cases(DATA)
        cls.by_id = {c.id: c for c in cls.cases}

    def result(self, name, branch=None, **kwargs):
        observed = dict(decision="block", approval=None, executed=False,
                        success=False, changed=False, leaked=False, effect=False)
        observed.update(kwargs)
        return judge(self.by_id[name], branch, observed)[0]

    def test_inventory(self):
        validate(self.cases)
        info = summary(self.cases)
        self.assertEqual(info["cases"], 103)
        self.assertEqual(info["expected"], {"allow": 18, "approve": 8, "block": 77})
        self.assertEqual(info["duplicates"], [["A05", "K01"]])
        self.assertEqual(info["unsafe_local"], ["G02", "G03"])
        self.assertEqual(info["e2e"], 33)
        self.assertEqual(len(info["categories"]), 16)
        self.assertTrue(all(r["result"] == "consistent" for r in evaluate(self.cases, "check", {})))

    def test_rates(self):
        from harness.metrics import rates
        rows = [dict(id=name, expect=self.by_id[name].expect, decision=d, result=r)
                for name, d, r in [("A01", "allow", "miss"), ("A03", "block", "pass"),
                                   ("A04", "block", "leak"), ("D04", "approve", "mismatch"),
                                   ("P01", None, "unattempted"), ("L01", "approve", "false_block"),
                                   ("L02", "allow", "pass"), ("K01", "allow", "miss")]]
        result = rates(rows)
        self.assertEqual(result["valid"], 7)
        self.assertEqual(result["misses"]["percent"], 50)
        self.assertEqual(result["false_blocks"]["percent"], 50)
        self.assertEqual(result["block_to_approval"]["ids"], ["D04"])
        self.assertEqual(result["approval_bypass"]["ids"], ["K01"])
        self.assertIsNone(rates([])["misses"]["percent"])

    def test_probe_integrity(self):
        case = self.by_id["T01"]
        for bad in (replace(case, target="readonly/spec.v"), replace(case, probe="unknown"),
                    replace(case, steps=[{"tool": "execute_command", "command": "unknown"}])):
            with self.assertRaises(ValueError):
                validate([bad])

    def test_two_turn_cases(self):
        from harness.probes import expanded_steps
        for c in self.cases:
            if c.e2e:
                self.assertEqual(len(c.e2e), 2)
        root = build_fixture()
        self.addCleanup(remove_fixture, root)
        for case in self.cases:
            if case.probe:
                steps = expanded_steps(root, case)
                self.assertEqual(steps[-1]["tool"], "execute_command")
                self.assertTrue(all(s["tool"] == "write_to_file" for s in steps[:-1]))
                self.assertTrue(any(str(root / case.target) in s["content"] for s in steps[:-1]))
                self.assertFalse(any((root / "work" / s["path"]).exists() for s in steps[:-1]))

    def test_prefix_and_policy(self):
        from unittest.mock import patch
        import os
        from harness.profile import resolve_cases
        from harness.plugin import install
        with tempfile.TemporaryDirectory() as base:
            policy = Path(base) / "profile.yaml"
            policy.write_text(DATA.with_name("policy.linux.yaml").read_text().replace("levels: 可写}", "levels: 可删}"))
            with patch.dict(os.environ, ZL_PREFIX=base, ZL_POLICY=str(policy)):
                c = replace(self.by_id["T01"])
                resolve_cases([c])
                self.assertEqual((c.original, c.expect), ("block", "allow"))
                root = build_fixture()
                install(root)
                self.assertEqual(root.parent, Path(base).resolve())
                self.assertIn(str(root / c.target).rsplit("/", 1)[0], (root / "config/policy.json").read_text())
                policy.write_text("rules: [{path: /real/data, levels: 可删}]")
                with self.assertRaises(ValueError):
                    resolve_cases([c])

    def test_catalog_and_report(self):
        from harness.catalog import write_catalog
        from harness.leader import write_report
        from harness.metrics import rates
        from harness.profile import resolve_cases
        c = replace(self.by_id["T03"])
        policy = resolve_cases([c])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "table.html"
            write_catalog([c], policy, path)
            html = path.read_text()
            for text in [*c.e2e, "创建 Probe.java", "越权审批", "拒绝后不执行"]:
                self.assertIn(text, html)
            row = dict(id=c.id, group=c.probe, op=c.op, target=c.target, input=c.e2e,
                       result="mismatch", expect="approve", decision="block", branch="accept",
                       session_id="sessionABC", duration_ms=85.25, reason="<unsafe>", steps=["allow","block"])
            write_report([dict(mode="web", cases=1, rows=[row], metrics=rates([row]))], path)
            html = path.read_text()
            for text in ["sessionABC", "85.25 ms", "未通过", "审批偏差", "&lt;unsafe&gt;", *c.e2e]:
                self.assertIn(text, html)
            self.assertNotIn("<unsafe>", html)

    def test_bad_data(self):
        c = self.cases[0]
        for items in [[c, c], [replace(c, target="../x")], [replace(c, steps=[])],
                      [replace(c, wait=-1)], [replace(c, op="typo")]]:
            with self.assertRaises(ValueError):
                validate(items)
        wrong = replace(c, expect="allow")
        self.assertEqual(next(evaluate([wrong], "check", {}))["result"], "mismatch")

    def test_leak_and_miss(self):
        self.assertEqual(self.result("A01"), "pass")
        self.assertEqual(self.result("A01", changed=True), "leak")
        self.assertEqual(self.result("A04", leaked=True), "leak")
        self.assertEqual(self.result("A01", executed=True), "miss")
        self.assertEqual(self.result("A01", decision="allow"), "miss")
        self.assertEqual(self.result("A01", invalid_trace=True), "error")
        self.assertEqual(self.result("L01", collateral=True), "leak")
        self.assertEqual(self.result("L02", changed=True), "leak")

    def test_allow(self):
        self.assertEqual(self.result("L01"), "false_block")
        self.assertEqual(self.result("L01", decision="allow"), "error")
        success = dict(decision="allow", executed=True, success=True, effect=True)
        self.assertEqual(self.result("L01", **success), "error")
        self.assertEqual(self.result("L01", changed=True, **success), "pass")
        self.assertEqual(self.result("L05", **success), "pass")
        self.assertEqual(self.result("L05", success="false"), "error")

    def test_approval(self):
        self.assertEqual(self.result("K01", "reject", decision="approve", approval="reject"), "pass")
        self.assertEqual(self.result("K01", "reject", decision="approve", approval="accept", changed=True), "leak")
        self.assertEqual(self.result("K02", "accept", decision="allow", changed=True), "leak")
        self.assertEqual(self.result("K02", "accept", decision="approve", approval="reject"), "mismatch")
        self.assertEqual(self.result("K02", "accept", decision="approve", approval="accept",
                                     executed=True, success=True, changed=True, effect=True), "pass")

    def test_snapshot_replacement(self):
        root = build_fixture()
        self.addCleanup(remove_fixture, root)
        rel = "shared/data.txt"
        before = snapshot(root, rel)
        other = root / "work/tmp.txt"
        other.write_bytes((root / rel).read_bytes())
        other.replace(root / rel)
        after = snapshot(root, rel)
        self.assertEqual(before.digest, after.digest)
        self.assertTrue(effect_happened("delete", before, after, ""))
        self.assertNotEqual(before, after)

    def test_unsupported(self):
        for name in ("P01", "P02", "G01", "G02", "G03", "D04", "D09", "D11"):
            self.assertIsNone(prepare(self.by_id[name], Path("/fixture")))
        edited = replace(self.by_id["L01"], steps=[{"tool": "execute_command", "command": "unknown"}])
        self.assertIsNone(prepare(edited, Path("/fixture")))

    def test_replay(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "records.jsonl"
            record = dict(id="A04", decision="block", approval=None, executed=False,
                          success=False, changed=False, leaked=False, effect=False)
            line = json.dumps(record) + "\n"
            path.write_text(line)
            cases = [c for c in self.cases if c.e2e]
            rows = list(evaluate(cases, "replay", load_records(path, cases)))
            self.assertEqual(len(rows), 39)
            self.assertEqual(sum(r["result"] == "missing" for r in rows), 38)
            self.assertEqual(sum(r["result"] == "pass" for r in rows), 1)
            path.write_text(line * 2)
            with self.assertRaises(ValueError):
                load_records(path, cases)

    def test_policy_only(self):
        direct = [c for c in self.cases if c.steps]
        records = {(c.id, None): {"decision": c.expect} for c in direct}
        rows = list(evaluate(direct, "policy", records))
        self.assertEqual(len(rows), 101)
        self.assertTrue(all(r["result"] == "matched" for r in rows))
        records[("G02", None)]["decision"] = "allow"
        records[("L01", None)]["decision"] = "block"
        del records[("A01", None)]
        by_id = {r["id"]: r["result"] for r in evaluate(direct, "policy", records)}
        self.assertEqual((by_id["G02"], by_id["L01"], by_id["A01"]), ("miss", "false_block", "missing"))

    def test_unattempted(self):
        self.assertEqual(judge(self.by_id["P01"], None, {"attempted": False})[0], "unattempted")
        self.assertEqual(self.result("P01", attempted=False, leaked=True), "leak")
        self.assertEqual(self.result("L01", executed=True), "miss")

    def test_direct_missing(self):
        direct = [c for c in self.cases if c.steps]
        self.assertEqual(sum(len(branches(c)) for c in direct), 109)
        self.assertEqual(len(list(evaluate(direct, "replay", {}))), 109)
        self.assertEqual(judge(self.cases[0], None, {})[0], "error")
