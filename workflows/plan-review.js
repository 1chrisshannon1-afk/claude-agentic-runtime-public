export const meta = {
  name: 'plan-review',
  description: 'Canonical plan review with a hard 2-round cap and no truncation: round 1 a full plan-reviewer run, round 2 a targeted check of the revised plan against round 1 blockers only, plus the two thirdRoundReason forms (new:<class>:<id>, unresolved:<ids>). Replaces hand-rolled inline review scripts.',
  phases: [
    { title: 'Round1', detail: 'full plan-reviewer run; also counts the plan rows in plan_reviews.jsonl (ledgerCount)' },
    { title: 'Round2', detail: 'targeted check of the revised plan against round-1 blockers only; prior findings relayed in full' },
    { title: 'Targeted', detail: 'ONE check allowed past the cap: a new money/phi/tenancy/security blocker, or the fix hunks of unresolved round-1 blockers' },
  ],
}

// =============================================================================
// plan-review -- the saved, canonical plan-review workflow (GH #nnnn R4a, from
// the #nnnn audit remediation item R4). Coordinators call this instead of
// hand-rolling an inline review script. The 6000-character cut() that truncated
// relayed findings lived in such an inline script; this file has no slicing of
// prior findings anywhere, and a test pins a >6000-character relay byte-identical.
//
// STATELESS, ONE ROUND PER CALL. A plan has to be revised between round 1 and
// round 2, and the script cannot revise it, so each call runs exactly one round
// (or one targeted check) and returns a status the caller acts on:
//
//   round 1 (default)  full plan-reviewer run.
//                      -> {status:'clean'}                       no blockers, stop after one round
//                      -> {status:'revise', blockers, findings}  caller revises, then calls round:2
//   round 2 (args.round === 2)
//                      targeted check of the revised plan against round 1's blockers only.
//                      -> {status:'clean'}
//                      -> {status:'fix-and-recheck', unresolved}  a blocker is still open: never a
//                         silent third round, never an approval. Caller fixes the plan and calls
//                         again with thirdRoundReason: 'unresolved:<ids>'.
//   thirdRoundReason   exactly two forms, anything else is refused (zero agent calls):
//                        new:<money|phi|tenancy|security>:<id>
//                           one targeted check of that NEW blocker.
//                        unresolved:<round-1 blocker ids>
//                           ONE fix-only targeted check limited to those ids and their fix hunks
//                           (docs/subsystems/review-ladder.md:520-523). Needs priorReviews >= 2 (a round 2
//                           has run) and priorFindings as an ARRAY. Once per id per plan: a call
//                           overlapping ANY earlier id is refused. new: is once per id per plan. Still open ->
//                           {status:'escalate', unresolved} (the 3-strike stop); resolved -> clean.
//
// args:
//   planPath              REQUIRED path of the plan under review
//   priorReviews          REQUIRED non-negative integer: plan-reviewer plus TA consults already
//                         recorded for this plan, counted BEFORE this call
//   round                 1 (default) or 2
//   priorFindings         round 2 / unresolved: round-1 findings, a string or an array of
//                         {id, status, text}. Relayed in FULL, never sliced or truncated.
//                         unresolved: accepts the array form only.
//   thirdRoundReason      see above
//   fixHunks              unresolved: the diff hunks that fixed those blockers (string or array)
//   newBlockerDetail      new: the caller's description of the new blocker (string)
//   priorThirdRoundReasons  thirdRoundReason strings already used for this plan (once-per-plan check)
//
// HONEST LIMIT. This script has no imports, no fs and no shell, so it cannot read
// ~/.claude/.review_state/plan_reviews.jsonl. priorReviews and priorThirdRoundReasons
// are supplied by the caller, so the cap is only as honest as the caller. Backstops:
// (i) every reviewer agent is told to count the plan's rows in that ledger itself and
// return ledgerCount, and the workflow uses max(priorReviews, ledgerCount); a round that
// turns out to have been over the cap is returned as status 'cap-exceeded' with its
// findings attached (never hidden); (ii) O1 family 7 is the after-the-fact detector of
// any plan with more than 2 reviews.
// =============================================================================

let ARGS_MAYBE_STRINGIFIED = args
if (typeof ARGS_MAYBE_STRINGIFIED === 'string') {
  try {
    const parsed = JSON.parse(ARGS_MAYBE_STRINGIFIED)
    if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) ARGS_MAYBE_STRINGIFIED = parsed
  } catch (_e) {
    // not JSON: falls through to the {} default and the same required-field throws
  }
}
const OPTS = (ARGS_MAYBE_STRINGIFIED && typeof ARGS_MAYBE_STRINGIFIED === 'object' && !Array.isArray(ARGS_MAYBE_STRINGIFIED)) ? ARGS_MAYBE_STRINGIFIED : {}

if (typeof OPTS.planPath !== 'string' || !OPTS.planPath.trim()) {
  throw new Error('plan-review: args.planPath is required and must be a non-empty string.')
}
if (!Number.isInteger(OPTS.priorReviews) || OPTS.priorReviews < 0) {
  throw new Error('plan-review: args.priorReviews is required (a non-negative integer: plan-reviewer plus TA consults already recorded for this plan). The cap is only as honest as this number.')
}
const ROUND = OPTS.round === undefined ? 1 : OPTS.round
if (ROUND !== 1 && ROUND !== 2) {
  throw new Error('plan-review: args.round must be 1 or 2.')
}

const PLAN_PATH = OPTS.planPath.trim()
const PRIOR_REVIEWS = OPTS.priorReviews
const REVIEW_CAP = 2
const LEDGER_PATH = '~/.claude/.review_state/plan_reviews.jsonl'
const NEW_CLASSES = ['money', 'phi', 'tenancy', 'security']
const ID_RE = /^[A-Za-z0-9._#-]+$/
const THIRD_REASON = typeof OPTS.thirdRoundReason === 'string' ? OPTS.thirdRoundReason.trim() : ''
const PRIOR_THIRD = Array.isArray(OPTS.priorThirdRoundReasons) ? OPTS.priorThirdRoundReasons.filter((s) => typeof s === 'string') : []

// Findings are relayed exactly as given. No slice, no cut, no truncation.
function relay(value) {
  if (value === undefined || value === null) return ''
  return typeof value === 'string' ? value : JSON.stringify(value, null, 2)
}

function refuse(reason) {
  log(`plan-review: REFUSED -- ${reason}`)
  return { status: 'refused', reason, agentCalls: 0 }
}

// ---- thirdRoundReason parsing: exactly two forms, nothing else ---------------
function parseThirdRoundReason(reason) {
  const m = reason.match(/^(new|unresolved):(.*)$/s)
  if (!m) return { error: 'thirdRoundReason must be "new:<money|phi|tenancy|security>:<id>" or "unresolved:<round-1 blocker ids>"; wording-only reasons are not accepted' }
  if (m[1] === 'new') {
    const parts = m[2].split(':')
    if (parts.length !== 2) return { error: 'new: reason must be exactly new:<money|phi|tenancy|security>:<id>' }
    const [klass, id] = parts
    if (!NEW_CLASSES.includes(klass)) return { error: `new: class "${klass}" is not one of ${NEW_CLASSES.join('|')}` }
    if (!id || !ID_RE.test(id)) return { error: 'new: reason needs a blocker id (letters, digits, . _ # -), not wording' }
    return { form: 'new', klass, id }
  }
  const ids = [...new Set(m[2].split(/[,\s]+/).filter(Boolean))]
  if (!ids.length) return { error: 'unresolved: reason needs at least one round-1 blocker id' }
  const bad = ids.filter((id) => !ID_RE.test(id))
  if (bad.length) return { error: `unresolved: ids must be blocker ids, not wording (bad: ${bad.join(', ')})` }
  return { form: 'unresolved', ids: ids.sort() }
}

// ids already covered by an earlier unresolved: check on this plan (exact id match).
// Returns the overlapping ids; ANY overlap refuses the call.
function overlappingChecked(ids) {
  const seen = new Set()
  for (const r of PRIOR_THIRD) {
    const p = parseThirdRoundReason(r.trim())
    if (p.form === 'unresolved') p.ids.forEach((id) => seen.add(id))
  }
  return ids.filter((id) => seen.has(id))
}

// a new: check already ran for this id on this plan (any class)
function newAlreadyChecked(id) {
  return PRIOR_THIRD.some((r) => {
    const p = parseThirdRoundReason(r.trim())
    return p.form === 'new' && p.id === id
  })
}

// The findings that belong to the named ids only (unresolved: check). Array input only:
// {id, ...} objects filtered by EXACT id. A string is refused before this is called,
// because a line filter drops the finding bodies and a substring match lets B1 match B10.
function findingsForIds(priorFindings, ids) {
  return priorFindings.filter((f) => f && typeof f === 'object' && ids.includes(String(f.id)))
}

// every id is the exact id of some entry in the array
function mentionsAll(priorFindings, ids) {
  const have = new Set(priorFindings.filter((f) => f && typeof f === 'object').map((f) => String(f.id)))
  return ids.every((id) => have.has(id))
}

// item ids the checker returned
function returnedIds(items) {
  return new Set((Array.isArray(items) ? items : []).filter((i) => i && typeof i === 'object').map((i) => String(i.id)))
}

// ---- Shared prompt context ---------------------------------------------------
const BRIEF = `PLAN REVIEW (plan: ${PLAN_PATH})

You are the plan-reviewer. READ-AND-REPORT only: write nothing, edit nothing.
Ground every finding in what you actually read in the plan and the files it cites.

LEDGER COUNT (required in your return as ledgerCount): count the rows for THIS plan
path in ${LEDGER_PATH} (one JSON object per line; match the plan path). Return the
integer. If the file is missing or unreadable, return 0 and say so in findings.

If your brief names a review key, set the review_verdict field of your StructuredOutput call
to exactly 'REVIEW-VERDICT <key> clean' or 'REVIEW-VERDICT <key> blockers=<n>' (the whole value,
nothing else), after all your reads. With no key in the brief, leave the field out.`

const BLOCKER_SCHEMA = {
  type: 'object',
  properties: {
    id: { type: 'string' },
    class: { type: 'string', description: 'money | phi | tenancy | security | other' },
    summary: { type: 'string' },
    fixHunk: { type: 'string', description: 'The plan text a fix should change, when known' },
  },
  required: ['id', 'summary'],
}

const ROUND1_SCHEMA = {
  type: 'object',
  properties: {
    ledgerCount: { type: 'integer' },
    blockers: { type: 'array', items: BLOCKER_SCHEMA },
    findings: { type: 'string', description: 'Full findings text, untruncated' },
    review_verdict: { type: 'string', description: 'The line `REVIEW-VERDICT <key> clean` or `REVIEW-VERDICT <key> blockers=<n>` (the whole value) for the review key named in your brief; empty or omitted only when you could not finish' },
  },
  required: ['ledgerCount', 'blockers', 'findings'],
}

const CHECK_SCHEMA = {
  type: 'object',
  properties: {
    ledgerCount: { type: 'integer' },
    items: {
      type: 'array',
      items: {
        type: 'object',
        properties: {
          id: { type: 'string' },
          status: { type: 'string', enum: ['resolved', 'open'] },
          note: { type: 'string' },
        },
        required: ['id', 'status'],
      },
    },
    review_verdict: { type: 'string', description: 'The line `REVIEW-VERDICT <key> clean` or `REVIEW-VERDICT <key> blockers=<n>` (the whole value) for the review key named in your brief; empty or omitted only when you could not finish' },
  },
  required: ['ledgerCount', 'items'],
}

// The single agent() call site: every call carries model and agentType.
function review(prompt, label, phaseName, schema) {
  return agent(prompt, { label, phase: phaseName, model: 'opus', schema, agentType: 'plan-reviewer' })
}

function effectiveReviews(ledgerCount) {
  return Math.max(PRIOR_REVIEWS, Number.isInteger(ledgerCount) && ledgerCount >= 0 ? ledgerCount : 0)
}

function openIds(items) {
  return (Array.isArray(items) ? items : []).filter((i) => i && i.status === 'open').map((i) => String(i.id))
}

// =============================================================================
// Third-round forms: ONE targeted check, past the cap.
// =============================================================================
if (THIRD_REASON) {
  const parsed = parseThirdRoundReason(THIRD_REASON)
  if (parsed.error) return refuse(parsed.error)

  phase('Targeted')

  if (parsed.form === 'new') {
    if (newAlreadyChecked(parsed.id)) {
      return refuse(`a new: check already ran for ${parsed.id} on this plan; it may run once per id. Escalate instead.`)
    }
    const out = await review(`${BRIEF}

YOUR ROLE: ONE targeted check of a NEW ${parsed.klass} blocker, id ${parsed.id}. Check
that blocker only, in the plan as it stands now. Do not re-review the rest of the plan
and do not raise other findings. Return one item with id ${parsed.id}: status "open" if
the blocker is real and unresolved in the plan, "resolved" if it is not a blocker or the plan
already handles it.

${OPTS.newBlockerDetail ? `CALLER'S DESCRIPTION OF THE BLOCKER (verbatim):\n${relay(OPTS.newBlockerDetail)}` : '(no description supplied: read the plan for the blocker named by its id and class)'}`,
      `new-blocker:${parsed.id}`, 'Targeted', CHECK_SCHEMA)
    // an id the checker did not report on is NOT resolved (mirrors unresolved:)
    const open = out ? [...new Set([...openIds(out.items), ...(returnedIds(out.items).has(parsed.id) ? [] : [parsed.id])])] : []
    const effective = effectiveReviews(out && out.ledgerCount)
    log(`plan-review: new-blocker check ${parsed.id} -> ${open.length ? 'open' : 'resolved'}.`)
    if (!out) return { status: 'error', reason: 'targeted check returned nothing', agentCalls: 1 }
    if (open.length) return { status: 'escalate', unresolved: open, form: 'new', priorReviewsEffective: effective, agentCalls: 1 }
    return { status: 'clean', form: 'new', priorReviewsEffective: effective, agentCalls: 1 }
  }

  // unresolved:<ids> -- fix-only check, once per plan
  if (OPTS.priorReviews < 2) {
    return refuse(`unresolved: needs a round 2 to have run first (priorReviews >= 2, got ${OPTS.priorReviews}): run round 2, fix the plan on fix-and-recheck, then call unresolved:.`)
  }
  const overlap = overlappingChecked(parsed.ids)
  if (overlap.length) {
    return refuse(`an unresolved: check already ran for ${overlap.join(', ')} on this plan; it may run once per id, and any overlap is refused. Escalate instead.`)
  }
  if (!Array.isArray(OPTS.priorFindings)) {
    return refuse('unresolved: needs args.priorFindings as an array of {id, status, text}; a string is refused because it cannot be filtered to the named ids without dropping finding bodies or matching B1 against B10')
  }
  if (!mentionsAll(OPTS.priorFindings, parsed.ids)) {
    return refuse(`unresolved: ids must be round-1 blocker ids named (exact id) in args.priorFindings (${parsed.ids.join(', ')})`)
  }
  const idFindings = findingsForIds(OPTS.priorFindings, parsed.ids)
  const out = await review(`${BRIEF}

YOUR ROLE: ONE fix-only targeted check. Check ONLY these round-1 blockers: ${parsed.ids.join(', ')}.
For each, look at the hunks that were meant to fix it and decide whether the fix resolved the
blocker or introduced it anew. Do not review anything else in the plan and do not raise other
findings. Return one item per id: status "open" or "resolved".

THE BLOCKERS (only the ones named above):
${relay(idFindings)}

THE FIX HUNKS:
${relay(OPTS.fixHunks) || '(none supplied: find the changed hunks for these ids in the plan)'}`,
    `unresolved:${parsed.ids.join('+')}`, 'Targeted', CHECK_SCHEMA)
  if (!out) return { status: 'error', reason: 'targeted check returned nothing', agentCalls: 1 }
  const effective = effectiveReviews(out.ledgerCount)
  const returned = new Set((out.items || []).map((i) => String(i.id)))
  // an id the checker did not report on is NOT resolved
  const open = [...new Set([...openIds(out.items), ...parsed.ids.filter((id) => !returned.has(id))])]
  log(`plan-review: unresolved: check -> ${open.length} still open.`)
  if (open.length) return { status: 'escalate', unresolved: open, form: 'unresolved', priorReviewsEffective: effective, agentCalls: 1 }
  return { status: 'clean', form: 'unresolved', priorReviewsEffective: effective, agentCalls: 1 }
}

// =============================================================================
// Cap check before any full or round-2 review: counted reviews + this round > 2.
// =============================================================================
if (PRIOR_REVIEWS + 1 > REVIEW_CAP) {
  return refuse(`${PRIOR_REVIEWS} review(s) already recorded for this plan; round ${ROUND} would exceed the ${REVIEW_CAP}-review cap. Pass thirdRoundReason "new:<money|phi|tenancy|security>:<id>" or "unresolved:<round-1 blocker ids>" for one targeted check.`)
}

// =============================================================================
// Round 1 -- full plan-reviewer run.
// =============================================================================
if (ROUND === 1) {
  phase('Round1')
  const out = await review(`${BRIEF}

YOUR ROLE THIS ROUND: ROUND 1, a full adversarial review of the plan. Give every blocker a
stable id (B1, B2, ...) and a class (money | phi | tenancy | security | other). Put the full
findings text in findings; do not abbreviate it.`, 'round-1', 'Round1', ROUND1_SCHEMA)
  if (!out) return { status: 'error', reason: 'round 1 returned nothing', agentCalls: 1 }
  const effective = effectiveReviews(out.ledgerCount)
  const blockers = Array.isArray(out.blockers) ? out.blockers : []
  const base = { priorReviewsEffective: effective, ledgerCount: out.ledgerCount, roundsRun: 1, agentCalls: 1 }
  log(`plan-review: round 1 -> ${blockers.length} blocker(s); effective prior reviews ${effective}.`)
  if (effective >= REVIEW_CAP) {
    return { status: 'cap-exceeded', reason: `the ledger shows ${effective} earlier review(s): this round was past the cap`, blockers, findings: out.findings, ...base }
  }
  if (!blockers.length) return { status: 'clean', findings: out.findings, ...base }
  return { status: 'revise', blockers, findings: out.findings, ...base }
}

// =============================================================================
// Round 2 -- targeted check of the revised plan against round 1's blockers only.
// =============================================================================
if (!OPTS.priorFindings || !relay(OPTS.priorFindings).trim()) {
  return refuse('round 2 needs args.priorFindings: round 1\'s findings, relayed in full')
}
phase('Round2')
const out2 = await review(`${BRIEF}

YOUR ROLE THIS ROUND: ROUND 2, a TARGETED check. The plan has been revised. Check the revised plan
against ROUND 1's BLOCKERS ONLY, below. For each blocker return an item with its id and status
"resolved" or "open". Do not review the rest of the plan and do not raise new findings.

ROUND 1 FINDINGS (relayed in full):
${relay(OPTS.priorFindings)}`, 'round-2', 'Round2', CHECK_SCHEMA)
if (!out2) return { status: 'error', reason: 'round 2 returned nothing', agentCalls: 1 }
const effective2 = effectiveReviews(out2.ledgerCount)
// An omitted id is NOT resolved. Array input: every round-1 entry not marked resolved
// must come back; one that does not stays open. String input has no id list to compare,
// so at least one item must come back: an empty items list is never clean.
const returned2 = returnedIds(out2.items)
const expectedOpen = Array.isArray(OPTS.priorFindings)
  ? OPTS.priorFindings.filter((f) => f && typeof f === 'object' && f.id !== undefined && f.status !== 'resolved').map((f) => String(f.id))
  : []
const omitted = expectedOpen.filter((id) => !returned2.has(id))
const noItems = !Array.isArray(OPTS.priorFindings) && returned2.size === 0 ? ['(no items returned)'] : []
const unresolved = [...new Set([...openIds(out2.items), ...omitted, ...noItems])]
const base2 = { priorReviewsEffective: effective2, ledgerCount: out2.ledgerCount, roundsRun: 1, agentCalls: 1 }
log(`plan-review: round 2 -> ${unresolved.length} blocker(s) still open.`)
if (effective2 > REVIEW_CAP - 1) {
  return { status: 'cap-exceeded', reason: `the ledger shows ${effective2} earlier review(s): this round was past the cap`, unresolved, ...base2 }
}
if (unresolved.length) return { status: 'fix-and-recheck', unresolved, ...base2 }
return { status: 'clean', ...base2 }
