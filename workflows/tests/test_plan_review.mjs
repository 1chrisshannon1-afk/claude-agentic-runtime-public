// =============================================================================
// test_plan_review.mjs -- Node test harness for workflows/plan-review.js
// (GH #nnnn R4a). Run: node workflows/tests/test_plan_review.mjs
//
// Same AsyncFunction shim as test_issue_wheel_triage.mjs: the production file is
// a Workflow script body (leading `export const meta`, top-level `return`), so
// the meta block is stripped and parsed separately and the rest runs inside
// `new AsyncFunction(...)` with a stubbed agent(). A host identifier the script
// starts using that is not in INJECTABLE_IDENTIFIERS surfaces as a ReferenceError.
// =============================================================================

import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import path from 'node:path'
import assert from 'node:assert/strict'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const PRODUCTION_FILE = path.join(__dirname, '..', 'plan-review.js')
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor
const INJECTABLE_IDENTIFIERS = ['agent', 'args', 'log', 'parallel', 'phase']

function load() {
  const source = readFileSync(PRODUCTION_FILE, 'utf8')
  const m = source.match(/^export\s+const\s+meta\s*=\s*\{/)
  assert.ok(m, 'production file must open with export const meta = {')
  let depth = 0
  let end = -1
  for (let i = m[0].length - 1; i < source.length; i++) {
    if (source[i] === '{') depth++
    else if (source[i] === '}' && --depth === 0) { end = i; break }
  }
  assert.ok(end > 0, 'meta block must close')
  const meta = new Function(`return (${source.slice(m[0].length - 1, end + 1)})`)()
  const body = source.slice(source.indexOf('\n', end) + 1)
  assert.ok(!/^\s*export\s/m.test(body), 'no second export in the script body')
  const fn = new AsyncFunction(...INJECTABLE_IDENTIFIERS, body)
  return { meta, source, body, fn }
}

const LOADED = load()

// stub agent: replies is a function (prompt, opts, callIndex) -> result
async function run(args, replies) {
  const calls = []
  const agent = async (prompt, opts) => {
    calls.push({ prompt, opts })
    return replies(prompt, opts, calls.length - 1)
  }
  const result = await LOADED.fn(agent, args, () => {}, async (thunks) => Promise.all(thunks.map((t) => t())), () => {})
  return { result, calls }
}

const PLAN = '/plans/example/plan.md'
const results = []
async function test(name, fn) {
  try {
    await fn()
    results.push({ name, ok: true })
    console.log(`ok   ${name}`)
  } catch (e) {
    results.push({ name, ok: false })
    console.log(`FAIL ${name}\n     ${e.stack || e}`)
  }
}

const LONG = 'FINDING-' + 'x'.repeat(7000) + '-END'
const round1Blockers = {
  ledgerCount: 0,
  blockers: [{ id: 'B1', class: 'money', summary: 's1' }, { id: 'B2', class: 'other', summary: 's2' }, { id: 'B3', class: 'phi', summary: 's3' }],
  findings: 'full text',
}

// ---- shape -------------------------------------------------------------------
await test('meta names the workflow and its phases', () => {
  assert.equal(LOADED.meta.name, 'plan-review')
  assert.deepEqual(LOADED.meta.phases.map((p) => p.title), ['Round1', 'Round2', 'Targeted'])
})

await test('every agent() call site carries model and agentType plan-reviewer on the same options object', () => {
  const code = LOADED.body.split('\n').map((l) => l.replace(/\/\/.*$/, '').replace(/`[^`]*`/g, '``')).join('\n')
  const sites = code.match(/\bagent\(/g) || []
  assert.equal(sites.length, 1, 'exactly one agent() call site')
  assert.match(LOADED.body, /agent\(prompt, \{[^}]*model: 'opus'[^}]*\}\)/)
  assert.match(LOADED.body, /agentType: 'plan-reviewer'/)
})

await test('the script never slices or truncates findings', () => {
  assert.ok(!/\.slice\(\s*0\s*,\s*\d+\s*\)/.test(LOADED.body), 'no .slice(0, N) cap in the script')
  assert.ok(!/\b(cut|clip|trunc|truncate)\s*=/.test(LOADED.body), 'no cut/clip/trunc helper')
})

await test('missing planPath and missing priorReviews throw', async () => {
  await assert.rejects(run({ priorReviews: 0 }, () => null), /planPath is required/)
  await assert.rejects(run({ planPath: PLAN }, () => null), /priorReviews is required/)
})

await test('a JSON-stringified args object is accepted', async () => {
  const { result } = await run(JSON.stringify({ planPath: PLAN, priorReviews: 0 }), () => ({ ledgerCount: 0, blockers: [], findings: 'ok' }))
  assert.equal(result.status, 'clean')
})

// ---- round 1 -----------------------------------------------------------------
await test('a clean round 1 stops after one round (one agent call, status clean)', async () => {
  const { result, calls } = await run({ planPath: PLAN, priorReviews: 0 }, () => ({ ledgerCount: 0, blockers: [], findings: 'none' }))
  assert.equal(result.status, 'clean')
  assert.equal(calls.length, 1)
  assert.equal(calls[0].opts.model, 'opus')
  assert.equal(calls[0].opts.agentType, 'plan-reviewer')
  assert.match(calls[0].prompt, new RegExp('plan_reviews\\.jsonl'))
  assert.match(calls[0].prompt, /ledgerCount/)
  assert.ok(calls[0].prompt.includes(PLAN))
})

await test('round 1 with blockers returns revise with the blockers and full findings', async () => {
  const { result, calls } = await run({ planPath: PLAN, priorReviews: 0 }, () => ({ ...round1Blockers, findings: LONG }))
  assert.equal(result.status, 'revise')
  assert.equal(result.blockers.length, 3)
  assert.equal(result.findings, LONG, 'findings returned untouched')
  assert.equal(calls.length, 1)
})

await test('a stub ledgerCount above priorReviews wins (cap-exceeded after the fact, findings kept)', async () => {
  const { result } = await run({ planPath: PLAN, priorReviews: 0 }, () => ({ ...round1Blockers, ledgerCount: 2 }))
  assert.equal(result.priorReviewsEffective, 2)
  assert.equal(result.status, 'cap-exceeded')
  assert.equal(result.blockers.length, 3)
})

await test('priorReviews above a lower ledgerCount wins: max, not replacement', async () => {
  const { result } = await run({ planPath: PLAN, priorReviews: 1 }, () => ({ ...round1Blockers, ledgerCount: 0 }))
  assert.equal(result.priorReviewsEffective, 1)
  assert.equal(result.status, 'revise')
})

// ---- the cap -----------------------------------------------------------------
await test('2 recorded reviews and no thirdRoundReason: a full round is refused with zero agent calls', async () => {
  const { result, calls } = await run({ planPath: PLAN, priorReviews: 2 }, () => { throw new Error('must not be called') })
  assert.equal(result.status, 'refused')
  assert.equal(calls.length, 0)
})

await test('round 2 is refused at the cap too', async () => {
  const { result, calls } = await run({ planPath: PLAN, priorReviews: 2, round: 2, priorFindings: 'B1: x' }, () => { throw new Error('no') })
  assert.equal(result.status, 'refused')
  assert.equal(calls.length, 0)
})

for (const reason of ['', '   ', 'the plan wording is unclear', 'new:wording:W1', 'new:money', 'new:money:', 'new:money:has spaces here',
  'new:performance:P1', 'new:money:M1:extra', 'unresolved:', 'unresolved:fix the wording', 'unknown:B1', 'resolved:B1']) {
  await test(`invalid thirdRoundReason ${JSON.stringify(reason)} at the cap is refused with zero agent calls`, async () => {
    const { result, calls } = await run({ planPath: PLAN, priorReviews: 2, thirdRoundReason: reason, priorFindings: 'B1: x' }, () => { throw new Error('no') })
    assert.equal(result.status, 'refused')
    assert.equal(calls.length, 0)
  })
}

// ---- round 2 -----------------------------------------------------------------
await test('a prior-findings string over 6000 characters reaches the round-2 prompt byte-identical', async () => {
  assert.ok(LONG.length > 6000)
  const { calls } = await run({ planPath: PLAN, priorReviews: 1, round: 2, priorFindings: LONG },
    () => ({ ledgerCount: 1, items: [{ id: 'B1', status: 'resolved' }] }))
  assert.equal(calls.length, 1)
  assert.ok(calls[0].prompt.includes(LONG), 'full string present, unsliced')
  assert.equal(calls[0].opts.model, 'opus')
  assert.equal(calls[0].opts.agentType, 'plan-reviewer')
})

await test('an array of prior findings is relayed in full as JSON', async () => {
  const findings = Array.from({ length: 300 }, (_, i) => ({ id: `B${i}`, status: 'open', text: 'y'.repeat(40) }))
  const { result, calls } = await run({ planPath: PLAN, priorReviews: 1, round: 2, priorFindings: findings },
    () => ({ ledgerCount: 1, items: [] }))
  assert.ok(calls[0].prompt.includes(JSON.stringify(findings, null, 2)))
  // the checker returned no items: every open round-1 id stays open, never clean
  assert.equal(result.status, 'fix-and-recheck')
  assert.equal(result.unresolved.length, 300)
})

await test('round 2, array input: an omitted open id stays open (partial and empty item lists are never clean)', async () => {
  const FA = [{ id: 'B1', status: 'open', text: 'a' }, { id: 'B2', status: 'open', text: 'b' }, { id: 'B3', status: 'resolved', text: 'c' }]
  let r = await run({ planPath: PLAN, priorReviews: 1, round: 2, priorFindings: FA },
    () => ({ ledgerCount: 1, items: [{ id: 'B1', status: 'resolved' }] }))
  assert.equal(r.result.status, 'fix-and-recheck')
  assert.deepEqual(r.result.unresolved, ['B2'])
  r = await run({ planPath: PLAN, priorReviews: 1, round: 2, priorFindings: FA },
    () => ({ ledgerCount: 1, items: [{ id: 'B1', status: 'resolved' }, { id: 'B2', status: 'resolved' }] }))
  assert.equal(r.result.status, 'clean')
})

await test('round 2, string input: an empty items list is never clean; at least one item back is required', async () => {
  let r = await run({ planPath: PLAN, priorReviews: 1, round: 2, priorFindings: 'B1: x' }, () => ({ ledgerCount: 1, items: [] }))
  assert.equal(r.result.status, 'fix-and-recheck')
  assert.deepEqual(r.result.unresolved, ['(no items returned)'])
})

await test('round 2 with everything resolved is clean', async () => {
  const { result } = await run({ planPath: PLAN, priorReviews: 1, round: 2, priorFindings: 'B1: x' },
    () => ({ ledgerCount: 1, items: [{ id: 'B1', status: 'resolved' }] }))
  assert.equal(result.status, 'clean')
})

await test('a blocker open after round 2 returns fix-and-recheck, not escalate and not approval', async () => {
  const { result, calls } = await run({ planPath: PLAN, priorReviews: 1, round: 2, priorFindings: 'B1: x\nB2: y' },
    () => ({ ledgerCount: 1, items: [{ id: 'B1', status: 'resolved' }, { id: 'B2', status: 'open' }] }))
  assert.equal(result.status, 'fix-and-recheck')
  assert.deepEqual(result.unresolved, ['B2'])
  assert.notEqual(result.status, 'escalate')
  assert.notEqual(result.status, 'clean')
  assert.equal(calls.length, 1, 'no silent third round')
})

await test('round 2 without priorFindings is refused', async () => {
  const { result, calls } = await run({ planPath: PLAN, priorReviews: 1, round: 2 }, () => { throw new Error('no') })
  assert.equal(result.status, 'refused')
  assert.equal(calls.length, 0)
})

await test('round 2 where the ledger shows an earlier over-cap count reports cap-exceeded with the unresolved ids', async () => {
  const { result } = await run({ planPath: PLAN, priorReviews: 1, round: 2, priorFindings: 'B1: x' },
    () => ({ ledgerCount: 2, items: [{ id: 'B1', status: 'open' }] }))
  assert.equal(result.status, 'cap-exceeded')
  assert.deepEqual(result.unresolved, ['B1'])
})

// ---- thirdRoundReason: unresolved: -------------------------------------------
const FINDINGS_ARRAY = [
  { id: 'B1', status: 'open', text: 'money rounding in step 3' },
  { id: 'B2', status: 'open', text: 'unrelated naming issue' },
  { id: 'B3', status: 'open', text: 'phi in the log line' },
]

await test('unresolved:B1,B3 makes exactly ONE agent call whose prompt names only those ids and hunks', async () => {
  const { result, calls } = await run({
    planPath: PLAN, priorReviews: 2, thirdRoundReason: 'unresolved:B3,B1',
    priorFindings: FINDINGS_ARRAY, fixHunks: '@@ HUNK-FOR-B1-B3 @@',
  }, () => ({ ledgerCount: 2, items: [{ id: 'B1', status: 'resolved' }, { id: 'B3', status: 'resolved' }] }))
  assert.equal(calls.length, 1, 'exactly one agent call')
  const p = calls[0].prompt
  assert.ok(p.includes('B1') && p.includes('B3'))
  assert.ok(p.includes('money rounding in step 3') && p.includes('phi in the log line'))
  assert.ok(p.includes('@@ HUNK-FOR-B1-B3 @@'))
  assert.ok(!p.includes('B2') && !p.includes('unrelated naming issue'), 'B2 is not in the prompt')
  assert.equal(calls[0].opts.model, 'opus')
  assert.equal(calls[0].opts.agentType, 'plan-reviewer')
  assert.equal(result.status, 'clean')
})

await test('unresolved: with string priorFindings is refused (array of {id,status,text} required), zero agent calls', async () => {
  const { result, calls } = await run({
    planPath: PLAN, priorReviews: 2, thirdRoundReason: 'unresolved:B1',
    priorFindings: 'B1: money line\nB2: other line', fixHunks: 'h',
  }, () => { throw new Error('no') })
  assert.equal(result.status, 'refused')
  assert.match(result.reason, /array of \{id, status, text\}/)
  assert.equal(calls.length, 0)
})

await test('unresolved:B1 does not match B10 (exact id match)', async () => {
  const onlyB10 = [{ id: 'B10', status: 'open', text: 'ten' }]
  let r = await run({ planPath: PLAN, priorReviews: 2, thirdRoundReason: 'unresolved:B1', priorFindings: onlyB10 }, () => { throw new Error('no') })
  assert.equal(r.result.status, 'refused')
  assert.equal(r.calls.length, 0)
  const both = [{ id: 'B10', status: 'open', text: 'TEN-BODY' }, { id: 'B1', status: 'open', text: 'ONE-BODY' }]
  r = await run({ planPath: PLAN, priorReviews: 2, thirdRoundReason: 'unresolved:B1', priorFindings: both },
    () => ({ ledgerCount: 2, items: [{ id: 'B1', status: 'resolved' }] }))
  assert.ok(r.calls[0].prompt.includes('ONE-BODY') && !r.calls[0].prompt.includes('TEN-BODY'))
})

await test('unresolved: is refused unless a round 2 has run (priorReviews < 2), zero agent calls', async () => {
  for (const n of [0, 1]) {
    const { result, calls } = await run({ planPath: PLAN, priorReviews: n, thirdRoundReason: 'unresolved:B1', priorFindings: FINDINGS_ARRAY }, () => { throw new Error('no') })
    assert.equal(result.status, 'refused')
    assert.equal(calls.length, 0)
  }
})

await test('unresolved: still open -> escalate with the unresolved ids', async () => {
  const { result, calls } = await run({
    planPath: PLAN, priorReviews: 2, thirdRoundReason: 'unresolved:B1,B3', priorFindings: FINDINGS_ARRAY, fixHunks: 'h',
  }, () => ({ ledgerCount: 2, items: [{ id: 'B1', status: 'resolved' }, { id: 'B3', status: 'open' }] }))
  assert.equal(calls.length, 1)
  assert.equal(result.status, 'escalate')
  assert.deepEqual(result.unresolved, ['B3'])
})

await test('unresolved: an id the checker did not report on is treated as still open', async () => {
  const { result } = await run({
    planPath: PLAN, priorReviews: 2, thirdRoundReason: 'unresolved:B1,B3', priorFindings: FINDINGS_ARRAY, fixHunks: 'h',
  }, () => ({ ledgerCount: 2, items: [{ id: 'B1', status: 'resolved' }] }))
  assert.equal(result.status, 'escalate')
  assert.deepEqual(result.unresolved, ['B3'])
})

await test('a second unresolved: call for the same ids is refused with zero agent calls', async () => {
  const { result, calls } = await run({
    planPath: PLAN, priorReviews: 2, thirdRoundReason: 'unresolved:B1', priorFindings: FINDINGS_ARRAY, fixHunks: 'h',
    priorThirdRoundReasons: ['unresolved:B1,B3'],
  }, () => { throw new Error('no') })
  assert.equal(result.status, 'refused')
  assert.equal(calls.length, 0)
})

await test('a PARTIAL overlap with an earlier unresolved: check is refused, zero agent calls, overlapping ids named', async () => {
  const { result, calls } = await run({
    planPath: PLAN, priorReviews: 2, thirdRoundReason: 'unresolved:B1,B2', priorFindings: FINDINGS_ARRAY, fixHunks: 'h',
    priorThirdRoundReasons: ['unresolved:B1'],
  }, () => { throw new Error('no') })
  assert.equal(result.status, 'refused')
  assert.match(result.reason, /B1/)
  assert.ok(!/B2/.test(result.reason.split('; it may')[0].replace('unresolved:', '')), 'only the overlapping id is named')
  assert.equal(calls.length, 0)
})

await test('unresolved: with an id not in the prior findings is refused', async () => {
  const { result, calls } = await run({
    planPath: PLAN, priorReviews: 2, thirdRoundReason: 'unresolved:B9', priorFindings: FINDINGS_ARRAY,
  }, () => { throw new Error('no') })
  assert.equal(result.status, 'refused')
  assert.equal(calls.length, 0)
})

await test('unresolved: without priorFindings is refused', async () => {
  const { result, calls } = await run({ planPath: PLAN, priorReviews: 2, thirdRoundReason: 'unresolved:B1' }, () => { throw new Error('no') })
  assert.equal(result.status, 'refused')
  assert.equal(calls.length, 0)
})

// ---- thirdRoundReason: new: --------------------------------------------------
for (const klass of ['money', 'phi', 'tenancy', 'security']) {
  await test(`new:${klass}:N1 runs one targeted check of that blocker`, async () => {
    const { result, calls } = await run({
      planPath: PLAN, priorReviews: 2, thirdRoundReason: `new:${klass}:N1`, newBlockerDetail: 'DETAIL-TEXT',
    }, () => ({ ledgerCount: 2, items: [{ id: 'N1', status: 'resolved' }] }))
    assert.equal(calls.length, 1)
    assert.ok(calls[0].prompt.includes('N1') && calls[0].prompt.includes(klass) && calls[0].prompt.includes('DETAIL-TEXT'))
    assert.equal(calls[0].opts.model, 'opus')
    assert.equal(calls[0].opts.agentType, 'plan-reviewer')
    assert.equal(result.status, 'clean')
  })
}

await test('new: blocker confirmed open -> escalate, never an approval', async () => {
  const { result, calls } = await run({ planPath: PLAN, priorReviews: 2, thirdRoundReason: 'new:phi:N2' },
    () => ({ ledgerCount: 2, items: [{ id: 'N2', status: 'open' }] }))
  assert.equal(calls.length, 1)
  assert.equal(result.status, 'escalate')
  assert.deepEqual(result.unresolved, ['N2'])
})

await test('new: an omitted id is never clean (empty items and a different id both escalate)', async () => {
  let r = await run({ planPath: PLAN, priorReviews: 2, thirdRoundReason: 'new:money:N1' }, () => ({ ledgerCount: 2, items: [] }))
  assert.equal(r.result.status, 'escalate')
  assert.deepEqual(r.result.unresolved, ['N1'])
  r = await run({ planPath: PLAN, priorReviews: 2, thirdRoundReason: 'new:money:N1' }, () => ({ ledgerCount: 2, items: [{ id: 'N9', status: 'resolved' }] }))
  assert.equal(r.result.status, 'escalate')
})

await test('new: runs once per id per plan: a repeat new:<class>:<id> is refused with zero agent calls', async () => {
  const { result, calls } = await run({
    planPath: PLAN, priorReviews: 2, thirdRoundReason: 'new:phi:N1', priorThirdRoundReasons: ['new:money:N1'],
  }, () => { throw new Error('no') })
  assert.equal(result.status, 'refused')
  assert.equal(calls.length, 0)
  const ok = await run({ planPath: PLAN, priorReviews: 2, thirdRoundReason: 'new:phi:N2', priorThirdRoundReasons: ['new:money:N1'] },
    () => ({ ledgerCount: 2, items: [{ id: 'N2', status: 'resolved' }] }))
  assert.equal(ok.result.status, 'clean')
})

// ---- review_verdict (OtherApp #nnnn): every review schema carries the optional verdict field ----
function schemaBlock(file, name) {
  const src = readFileSync(path.join(__dirname, '..', file), 'utf8')
  const start = src.indexOf(`const ${name} = {`)
  assert.ok(start >= 0, `${file} defines ${name}`)
  let depth = 0
  for (let i = src.indexOf('{', start); i < src.length; i++) {
    if (src[i] === '{') depth++
    else if (src[i] === '}' && --depth === 0) {
      const text = src.slice(src.indexOf('{', start), i + 1)
      const refs = [...new Set(text.match(/\b[A-Z][A-Z0-9_]*_SCHEMA\b/g) || [])]
      return new Function(...refs, `return (${text})`)(...refs.map(() => ({})))
    }
  }
  throw new Error(`${name} does not close`)
}

for (const [file, name] of [
  ['deliver.js', 'VERIFY_SCHEMA'],
  ['deliver.js', 'PLAN_REVIEW_SCHEMA'],
  ['plan-review.js', 'ROUND1_SCHEMA'],
  ['plan-review.js', 'CHECK_SCHEMA'],
  ['issue-wheel-triage.js', 'VERIFY_SCHEMA'],
]) {
  await test(`${file} ${name}: review_verdict is an optional, described string`, () => {
    const schema = schemaBlock(file, name)
    const field = schema.properties.review_verdict
    assert.ok(field, 'review_verdict is in properties')
    assert.equal(field.type, 'string')
    assert.match(field.description, /REVIEW-VERDICT <key> clean/)
    assert.match(field.description, /blockers=<n>/)
    assert.ok(!schema.required.includes('review_verdict'), 'optional: a leg that cannot finish still returns')
  })
}

await test('the reviewer prompts tell a workflow reviewer to set review_verdict in its StructuredOutput call', async () => {
  const { calls } = await run({ planPath: PLAN, priorReviews: 0 }, () => ({ ledgerCount: 0, blockers: [], findings: 'none' }))
  assert.match(calls[0].prompt, /review_verdict/)
  assert.match(calls[0].prompt, /StructuredOutput/)
  assert.match(readFileSync(path.join(__dirname, '..', 'deliver.js'), 'utf8'), /set the review_verdict field of your StructuredOutput call/)
})

const failed = results.filter((r) => !r.ok)
console.log(`\n${results.length - failed.length} passed, ${failed.length} failed, ${results.length} total`)
if (failed.length) process.exit(1)
