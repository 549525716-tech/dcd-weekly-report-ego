// Independent integration QA: production JS and Python CLI, no injected bridge.
// Only the browser boundary is simulated using archived DOM. This is not live UI.
import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync, spawnSync } from 'node:child_process';
import { readFileSync, writeFileSync, existsSync } from 'node:fs';
import { createHash } from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { createWeeklyExecutor } from './weekly_ui_executor.mjs';

const PYTHON = process.env.WEEKLY_TEST_PYTHON ?? 'python3';
const RUNTIME = fileURLToPath(new URL('./weekly_execution_runtime.py', import.meta.url));
const OUTER = '[data-content-editable-root="true"]';
const ARCHIVE_STATE = `${process.env.WEEKLY_REPLAY_FIXTURE ?? fileURLToPath(new URL('./private-replay-not-bundled', import.meta.url))}/execution-state.json`;
const qaTest = (name, fn) => test(name, { skip: !existsSync(ARCHIVE_STATE) && 'archived replay fixture not installed' }, fn);
const read = p => JSON.parse(readFileSync(p, 'utf8'));
const sha = p => createHash('sha256').update(readFileSync(p)).digest('hex');
const unescape = s => s.replaceAll('&amp;', '&').replaceAll('&lt;', '<').replaceAll('&gt;', '>')
  .replaceAll('&quot;', '"').replaceAll('&#39;', "'");
function cli(f, command, args = [], input) {
  const p = spawnSync(PYTHON, [RUNTIME, '--state', f.statePath, '--continuation', f.continuationPath,
    command, ...args], { encoding: 'utf8', input: input === undefined ? undefined : JSON.stringify(input) });
  assert.equal(p.error, undefined);
  return { code: p.status, ...JSON.parse(p.stdout) };
}
function fixture() {
  const f = JSON.parse(execFileSync(PYTHON, [fileURLToPath(new URL('./prepare_resume_sender_fixture.py', import.meta.url))],
    { encoding: 'utf8' }));
  const rebound = cli(f, 'rebind', ['--review', f.reviewPath]);
  assert.equal(rebound.status, 'REBIND_REVIEWED_NO_WRITE', JSON.stringify(rebound));
  f.initial = read(f.statePath);
  f.executor = createWeeklyExecutor({ ...f, python: PYTHON });
  f.writes = [];
  return f;
}
function observe(f, view) {
  const snapshot = read(f.snapshotPath);
  const block = snapshot.blocks.find(b => b.record === view.current.runtime_locator.record_id);
  assert.ok(block, 'stable record must be found in separate archived DOM source');
  let text = '';
  const runs = [];
  for (const m of block.html.matchAll(/<span\b([^>]*)>([^<]*)<\/span>/g)) {
    if (!/data-string="true"/.test(m[1]) || /data-enter="true"/.test(m[1])) continue;
    const value = unescape(m[2]);
    const bold = /font-weight\s*:\s*bold/.test(m[1]);
    const start = text.length;
    text += value;
    if (runs.length && runs.at(-1).bold === bold) runs.at(-1).end = text.length;
    else runs.push({ start, end: text.length, bold });
  }
  // Saved innerText includes the non-editable ordered-list marker; the real
  // paragraph selection addresses only data-string leaves.
  assert.equal(text, block.text.replaceAll('\u200b', '').replace(/^\d+\./, ''), 'parse editable leaf text independently');
  const current = view.current;
  const scope = { ...current.intent.scope, anchor: current.intent.scope.anchor.replace(/^(zone|data-block-id)=\S+/, `$1=${block.id}`) };
  assert.deepEqual(scope, current.runtime_intent.scope);
  return { task_key: current.task_key, observed_scope: scope,
    observed_text: text, observed_inline_style_runs: runs, observed_result_ref: 'fixture://independent-archived-readback',
    observed_binding: view.runtime.binding, binding_result_ref: 'fixture://QA-session-identity',
    observed_locator: current.runtime_locator, locator_result_ref: 'fixture://QA-parsed-stable-root' };
}
function auditObservation(f, v) {
  return { ...observe(f, v), write_call_settled: true, write_outcome_audited: true,
    additional_write_performed: false, reobservation_of_failure_evidence: v.current.failure_evidence,
    reobservation_audit_ref: 'fixture://independent-no-resend-audit' };
}
function tabFor(f, view, onSend) {
  return { id: view.runtime.binding.tab_id, url: async () => view.runtime.binding.document_url,
    playwright: { locator: selector => {
      assert.equal(selector, OUTER);
      return { type: async payload => {
        f.writes.push(payload);
        if (onSend) await onSend();
      } };
    } } };
}
function closeViaCli(f) {
  const v = cli(f, 'inspect');
  const result = cli(f, 'record', ['--observation', '-'], auditObservation(f, v));
  assert.equal(result.status, 'DONE', JSON.stringify(result));
}
function writeInput(f, onSend) {
  const v = cli(f, 'inspect');
  assert.equal(v.status, 'NEXT_TASK');
  const actual = observe(f, v);
  const offsets = v.current.intent.expected_selection_offsets;
  const pre = { ...actual, current_text: actual.observed_text,
    selected_span_start: offsets.start, selected_span_end: offsets.end,
    selected_span_text: actual.observed_text.slice(offsets.start, offsets.end),
    ui_binding: { outerEditorSelector: OUTER }, ui_binding_ref: 'fixture://QA-editor-root' };
  delete pre.observed_text;
  delete pre.observed_inline_style_runs;
  delete pre.observed_result_ref;
  return { view: v, input: { tab: tabFor(f, v, onSend), taskKey: v.current.task_key,
    binding: { outerEditorSelector: OUTER }, observedBinding: v.runtime.binding,
    observeBefore: async () => structuredClone(pre), observeAfter: async () => observe(f, v) } };
}

qaTest('real JS audit closes rebound settled REVOKED failure with no resend', async () => {
  const f = fixture();
  const v = cli(f, 'inspect');
  const result = await f.executor.audit({ tab: tabFor(f, v), taskKey: v.current.task_key,
    observedBinding: v.runtime.binding, evidence: 'fixture://new-independent-settled-audit',
    observeAfter: async () => auditObservation(f, v) });
  writeFileSync(`${f.root}/js-audit-result.json`, JSON.stringify(result, null, 2));
  assert.equal(result.status, 'DONE', JSON.stringify({ root: f.root, result }));
  assert.equal(f.writes.length, 0);
  assert.equal(read(f.statePath).tasks[11].attempts, 1);
  assert.equal(sha(ARCHIVE_STATE), f.archive_state_sha256);
});

qaTest('real JS sender uses claim --binding - stdin and only next unfinished item', async () => {
  const f = fixture();
  closeViaCli(f); // Separately isolate positive sender path from failed-ticket audit.
  const { view, input } = writeInput(f);
  const result = await f.executor.write(input);
  assert.equal(result.status, 'DONE', JSON.stringify({ root: f.root, result }));
  assert.deepEqual(f.writes, [view.current.intent.replacement_text]);
  assert.equal(result.writes, 1);
  assert.equal(cli(f, 'inspect').current.task_key, 'prose_commercial_analysis');
  const rt = read(`${f.statePath}.runtime.json`);
  const ticket = Object.entries(rt.tickets).find(([, t]) => t.task_key === view.current.task_key);
  assert.equal(ticket[1].status, 'DONE');
  assert.equal(cli(f, 'claim', ['--ticket', ticket[0], '--binding', '-'], view.runtime.binding).status, 'BLOCKED');
  assert.equal(read(f.statePath).tasks[0].attempts, f.initial.tasks[0].attempts);
  assert.equal(sha(ARCHIVE_STATE), f.archive_state_sha256);
});

qaTest('real gates reject stale observer and wrong tab before any begin/send', async () => {
  for (const fault of ['observer', 'tab']) {
    const f = fixture(); closeViaCli(f);
    const { input } = writeInput(f);
    if (fault === 'observer') {
      const before = input.observeBefore;
      input.observeBefore = async (...a) => ({ ...await before(...a), observed_binding: { ...input.observedBinding, epoch: 0 } });
    } else input.tab.id = 'pre-crash-tab';
    const beforeHash = sha(f.statePath);
    await assert.rejects(f.executor.write(input));
    assert.equal(f.writes.length, 0);
    assert.equal(sha(f.statePath), beforeHash);
  }
});

qaTest('real rebind refuses an in-flight JS send and original send settles normally', async () => {
  const f = fixture(); closeViaCli(f);
  let rejected;
  const { input } = writeInput(f, async () => {
    const view = cli(f, 'inspect');
    assert.equal(view.status, 'AUDIT_PENDING');
    const review = read(f.reviewPath);
    review.expected_state_sha256 = sha(f.statePath);
    review.previous_transition_sha256 = view.runtime.binding.transition_sha256;
    review.from_binding = view.runtime.binding;
    review.to_binding.session_id = 'second-epoch-simulated';
    const path = `${f.root}/in-flight-rebind.json`;
    writeFileSync(path, JSON.stringify(review));
    rejected = cli(f, 'rebind', ['--review', path]);
    assert.equal(rejected.status, 'BLOCKED');
    assert.match(rejected.error, /unsettled runtime ticket/);
  });
  const result = await f.executor.write(input);
  assert.equal(result.status, 'DONE', JSON.stringify(result));
  assert.equal(f.writes.length, 1);
  assert.equal(read(f.statePath).binding_chain.length, 1);
  assert.ok(rejected);
});
