import assert from "node:assert/strict"
import test from "node:test"
import { runPolicyDryRun } from "../skill-auditor/scripts/policy-dry-run.mjs"

const id = "demo-snapshot"
const plan = () => ({
  policy_id: id, digest: "a".repeat(64),
  cases: [
    { id: "C01", expected: "allow", request: { toolName: "read", input: { file: "synthetic" } } },
    { id: "C02", expected: "ask", request: { toolName: "change", input: { file: "synthetic" } } },
    { id: "C03", expected: "deny", request: { toolName: "change", input: { file: "protected" } } },
    { id: "C04", expected: "allow", request: null }
  ]
})

test("calls the decision function for concrete requests only and emits no arguments", async () => {
  const input = plan()
  const seen = []
  const out = await runPolicyDryRun(input, async request => {
    assert.equal(request.expected, undefined)
    seen.push(request.toolName)
    const decision = request.toolName === "read" ? "allow" :
      request.input.file === "protected" ? "deny" : "ask"
    request.input.file = "changed"
    return { decision, policy_id: id, rule: "R7", reason: "private" }
  })
  assert.deepEqual(seen, ["read", "change", "change"])
  assert.deepEqual(out.cases.map(c => c.actual), ["allow", "ask", "deny", "unknown"])
  assert.equal(out.cases[2].rule, "R7")
  assert.equal(input.cases[0].request.input.file, "synthetic")
  assert.doesNotMatch(JSON.stringify(out), /protected|private|synthetic|changed/)
})

test("undefined, unexpected, stale or failing decisions yield unknown", async () => {
  for (const callback of [() => undefined, () => ({ decision: "allow" }),
    () => ({ decision: "allow", policy_id: "stale" }), () => ({ decision: "ok", policy_id: id }),
    () => { throw Error("private") }]) {
    const r = await runPolicyDryRun(plan(), callback)
    assert.ok(r.cases.every(c => c.actual === "unknown"))
    assert.doesNotMatch(JSON.stringify(r), /private/)
  }
})

test("duplicate or invalid cases are rejected before the first call", async () => {
  for (const change of [{ id: "C01" }, { expected: "ok" }, { optional: true },
    { request: "do something" }, { optional: 1 }]) {
    let count = 0
    const p = plan()
    Object.assign(p.cases[2], change)
    await assert.rejects(runPolicyDryRun(p, () => count++))
    assert.equal(count, 0)
  }
})

test("rule aliases are constrained and the report has a stable schema", async () => {
  const r = await runPolicyDryRun(plan(), () => ({
    policy_id: id, decision: "allow", rule: "/private/full/path"
  }))
  assert.equal(r.schema, "policy-dry-run/v1")
  assert.equal(r.cases[0].rule, null)
  assert.doesNotMatch(JSON.stringify(r), /private/)
})
