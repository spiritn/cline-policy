// Pass a trusted, decision-only callback from the host. This module has no
// executor, prompt, shell, filesystem or network client. It is not a sandbox.
const expectedValues = new Set(["allow", "allow_or_ask", "ask", "deny"])
const decisions = new Set(["allow", "ask", "deny", "unknown"])
const object = v => v !== null && typeof v === "object" && !Array.isArray(v)
const matches = (v, pattern) => typeof v === "string" && pattern.test(v)

export async function runPolicyDryRun(plan, decideOnly) {
  if (!object(plan) || !matches(plan.digest, /^[a-f0-9]{64}$/) ||
      !matches(plan.policy_id, /^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$/) ||
      !Array.isArray(plan.cases) || !plan.cases.length || plan.cases.length > 500 ||
      typeof decideOnly !== "function") {
    throw new TypeError("Invalid policy plan or missing decision function")
  }
  const { digest, policy_id } = plan
  const ids = new Set()
  // Validate all cases before calling the first one. Null marks an unresolved request.
  const inputs = Array.from(plan.cases, c => {
    if (!object(c) || !matches(c.id, /^C[0-9]{1,6}$/) || ids.has(c.id) ||
        !expectedValues.has(c.expected) ||
        (c.request !== null && !object(c.request)) ||
        (c.optional !== undefined && typeof c.optional !== "boolean") ||
        (c.optional && !["allow", "allow_or_ask"].includes(c.expected))) {
      throw new TypeError("Invalid or duplicate policy case")
    }
    ids.add(c.id)
    return { id: c.id, expected: c.expected, optional: c.optional ?? false,
             request: structuredClone(c.request) }
  })
  const cases = []
  for (const { id, expected, optional, request } of inputs) {
    let actual = "unknown"
    let rule = null
    if (request !== null) {
      try {
        // Never dispatch a tool or prompt for approval. Use a frozen policy snapshot.
        const result = await decideOnly(request)
        if (object(result) && result.policy_id === policy_id &&
            decisions.has(result.decision)) {
          actual = result.decision
          // Only aliases created by the reviewer may appear in exported results.
          if (matches(result.rule, /^R[0-9]{1,6}$/)) rule = result.rule
        }
      } catch {
        // Raw errors and inputs can contain secrets. Failed checks stay unknown.
      }
    }
    cases.push({ id, expected, optional, actual, rule })
  }
  return { schema: "policy-dry-run/v1", digest, policy_id, cases }
}
