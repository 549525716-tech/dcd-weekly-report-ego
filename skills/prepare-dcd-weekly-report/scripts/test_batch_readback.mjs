import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdtempSync, writeFileSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { createWeeklyExecutor } from './weekly_ui_executor.mjs';

const OUTER = '[data-content-editable-root="true"]';
const binding = { outerEditorSelector: OUTER };
const url = 'https://example.invalid/report';
const hash = text => createHash('sha256').update(text).digest('hex');
const copy = value => JSON.parse(JSON.stringify(value));

function queueHarness({ count = 6, mutate = () => {}, send = async () => {}, recordStatus = 'DONE',
  stuck = false, clock = () => 0 } = {}) {
  const tasks = Array.from({ length: count }, (_, index) => ({ task_key: `cell-${index}`, stage: 'author',
    route_key: 'cua/native-cell/text', queue_status: 'ready', intent: {
      task_key: `cell-${index}`, recipe_id: 'prose_inline_v1',
      scope: { url, week: '2026-10-W5', anchor: `cell-${index}` },
      native_table_cell: { table_record: 'native-table' }, replacement_text: `new-${index}`,
    } }));
  mutate(tasks);
  const events = [], sent = [], done = [];
  let index = 0, phase = 'NEXT_TASK';
  const bridge = request => {
    events.push(request.command);
    const current = tasks[index];
    const action = current ? { kind: 'prose', payload: current.intent.replacement_text } : null;
    if (request.command === 'inspect') return { status: current ? phase : 'READY_FOR_FINAL_QA', ...(current ? { current, action } : {}) };
    if (request.command === 'begin') { phase = 'AUDIT_PENDING'; return { status: 'PREPARED', ticket: `ticket-${index}` }; }
    if (request.command === 'claim') return { status: 'DISPATCH_ONCE', current, action };
    if (request.command === 'incident') { phase = 'AUDIT_PENDING'; return { status: phase }; }
    if (request.command === 'record') {
      if (recordStatus !== 'DONE') return { status: recordStatus };
      done.push(current.task_key); if (!stuck) index += 1; phase = 'NEXT_TASK';
      return { status: 'DONE' };
    }
    throw new Error(request.command);
  };
  const tab = { id: 'tab-current', url: async () => url, playwright: {
    locator: selector => { assert.equal(selector, OUTER); return { type: async payload => {
      sent.push(payload); await send(payload, tasks);
    } }; },
  } };
  const executor = createWeeklyExecutor({ statePath: '/synthetic/state', continuationPath: '/synthetic/request', bridge, now: clock });
  const input = { tab, binding,
    observeBefore: async intent => ({ task_key: intent.task_key, observed_scope: copy(intent.scope),
      ui_binding: binding, ui_binding_ref: `synthetic://before/${intent.task_key}` }),
    observeAfter: async intent => ({ task_key: intent.task_key, observed_scope: copy(intent.scope),
      observed_text: `actual:${sent.at(-1)}`, observed_result_ref: `synthetic://after/${intent.task_key}` }),
  };
  return { tasks, executor, input, events, sent, done };
}

test('writeBatch caps each call at three tasks and resumes the durable next task without replay', async () => {
  const h = queueHarness({ count: 7 });
  const a = await h.executor.writeBatch(h.input);
  const b = await h.executor.writeBatch(h.input);
  const c = await h.executor.writeBatch(h.input);
  assert.equal(a.status, 'YIELD_WRITE_BATCH');
  assert.equal(a.completed_count, 3);
  assert.equal(b.completed_count, 3);
  assert.equal(c.completed_count, 1);
  assert.equal(c.status, 'READY_FOR_FINAL_QA');
  assert.equal(new Set(h.sent).size, 7);
  assert.equal(h.done.length, 7);
});

test('indexed sheet batch stages clipboard and resolves a new native AX item for every task', async () => {
  let i = 0, clipboard = '', phase = 'NEXT_TASK';
  const clicks = [], resolved = [], events = [];
  const tasks = [0, 1, 2].map(n => ({ task_key: `sheet-${n}`, stage: 'author', route_key: 'native/sheet', intent: {
    task_key: `sheet-${n}`, recipe_id: 'sheet_values_v1', scope: { url, week: 'W1', anchor: 'sheet' },
    target_table_id: 'sheet', target_range: `A${n + 1}`, source_file: '/synthetic/source' } }));
  const bridge = req => {
    const current = tasks[i], action = current && { kind: 'sheet', payload: String(i) };
    if (req.command === 'inspect') return { status: current ? phase : 'READY_FOR_FINAL_QA', ...(current ? { current, action } : {}) };
    if (req.command === 'begin') { events.push(['begin', i]); phase = 'AUDIT_PENDING'; return { status: 'PREPARED', ticket: `t${i}` }; }
    if (req.command === 'claim') return { status: 'DISPATCH_ONCE', current, action };
    if (req.command === 'record') { i++; phase = 'NEXT_TASK'; return { status: 'DONE' }; }
    throw new Error(req.command);
  };
  const tab = { id: 'tab', url: async () => url, clipboard: {
    writeText: async value => { clipboard = value; events.push(['clipboard', i]); }, readText: async () => clipboard },
    click: async index => clicks.push([index, clipboard]) };
  const executor = createWeeklyExecutor({ statePath: '/synthetic/state', continuationPath: '/synthetic/request', bridge });
  const result = await executor.writeBatch({ tab,
    observeBefore: async intent => ({ task_key: intent.task_key, observed_scope: intent.scope }),
    resolveBinding: async intent => {
      assert.equal(clipboard, String(i)); resolved.push(i); events.push(['resolve', i]);
      return { ui_binding: { pasteIndex: 653 + i }, ui_binding_ref: `fixture://AX-${i}`, observed_paste_control: {
        control_id: 'sheet-context-menu-paste', role: 'menuitem', text: '粘贴⌘+V', index: 653 + i,
        unique_count: 1, rect: { x: 1, y: 1, width: 232, height: 32 }, task_key: intent.task_key,
        observed_scope: intent.scope, target_table_id: 'sheet', target_range: intent.target_range,
        evidence_ref: `fixture://fresh-menu-selection-${i}` } };
    }, observeAfter: async intent => ({ task_key: intent.task_key, observed_scope: intent.scope,
      observed_values: [[clipboard]], observed_result_ref: `fixture://after-${i}` }) });
  assert.equal(result.completed_count, 3);
  assert.deepEqual(resolved, [0, 1, 2]);
  assert.deepEqual(clicks, [[653, '0'], [654, '1'], [655, '2']]);
  for (let n = 0; n < 3; n++) assert.ok(events.findIndex(e => e[0] === 'clipboard' && e[1] === n) < events.findIndex(e => e[0] === 'resolve' && e[1] === n));
});

test('writeBatch refuses mixed table, route, recipe, stage, owner, period, document or binding before second send', async () => {
  const mutations = [
    task => { task.intent.native_table_cell.table_record = 'different'; },
    task => { task.route_key = 'different'; },
    task => { task.intent.recipe_id = 'sheet_structure_v1'; },
    task => { task.stage = 'sync'; },
    task => { task.verified_target = { owner: 'Other' }; },
    task => { task.intent.scope.week = 'different'; },
    task => { task.intent.scope.url = 'https://example.invalid/history'; },
    task => { task.runtime_binding = { epoch: 2 }; },
  ];
  for (const change of mutations) {
    const h = queueHarness({ mutate: tasks => change(tasks[1]) });
    let result;
    try { result = await h.executor.writeBatch(h.input); }
    catch (error) { assert.equal(error.code, 'UNSUPPORTED_ACTION'); }
    if (result) assert.equal(result.status, 'WRITE_BATCH_BOUNDARY');
    assert.deepEqual(h.sent, ['new-0']);
    assert.equal(h.events.filter(event => event === 'begin').length, 1);
  }
});

test('unknown/failed record and ambiguous send stop before next inspect or observer and never retry', async () => {
  for (const options of [{ recordStatus: 'UNKNOWN' }, { recordStatus: 'BLOCKED' },
    { send: async () => { throw new Error('simulated host timeout'); } }]) {
    const h = queueHarness(options);
    const result = await h.executor.writeBatch(h.input);
    assert.equal(result.status, 'WRITE_BATCH_STOPPED');
    assert.equal(h.sent.length, 1);
    assert.equal(h.events.filter(event => event === 'inspect').length, 1);
    await h.executor.writeBatch(h.input);
    assert.equal(h.sent.length, 1);
  }
});

test('write batch uses one shared elapsed budget and stops before next estimated task', async () => {
  let time = 0;
  const h = queueHarness({ clock: () => time, send: async () => { time += 7000; } });
  const result = await h.executor.writeBatch(h.input);
  assert.equal(result.status, 'YIELD_WRITE_BATCH');
  assert.equal(result.completed_count, 1);
  assert.equal(result.elapsed_ms, 7000);
});

test('an invalid repeated DONE task from runtime cannot be resent to fill a batch', async () => {
  const h = queueHarness({ stuck: true });
  await assert.rejects(h.executor.writeBatch(h.input), { code: 'TASK_REPLAY_REFUSED' });
  assert.deepEqual(h.sent, ['new-0']);
});

test('changed actual tab document and indexed Paste cannot enter batch dispatch', async () => {
  const h = queueHarness();
  h.input.tab.url = async () => 'https://example.invalid/history';
  await assert.rejects(h.executor.writeBatch(h.input), { code: 'WRONG_DOCUMENT' });
  await assert.rejects(h.executor.writeBatch({ ...h.input, binding: { pasteIndex: 9 } }), { code: 'SINGLE_WRITE_REQUIRED' });
  assert.equal(h.sent.length, 0);
});

function readHarness({ count = 5, cellCount = 1, clock = () => 0 } = {}) {
  const root = mkdtempSync(join(tmpdir(), 'weekly-readback-test-'));
  const path = join(root, 'observed-checkpoint.json');
  const plan = { schema: 'weekly-readback-plan.v1', run_id: 'synthetic-only', artifact_revision: 'saved-reload-1',
    target: { url, owner: 'Synthetic Owner', period: '2026-10-W5' },
    binding: { epoch: 1, session_id: 'synthetic-session', tab_id: 'tab-current', document_url: url },
    items: Array.from({ length: count }, (_, index) => ({ key: `row-${index}`,
      locator: { table_record: 'native-table', row: index }, cell_count: cellCount })),
  };
  const live = copy(plan), reads = [], writes = [];
  let saved = null, observation = 0;
  const executor = createWeeklyExecutor({ statePath: '/synthetic/state', continuationPath: '/synthetic/request',
    now: clock, bridge: () => { throw new Error('Readback must not invoke queue writes'); } });
  const tab = { id: 'tab-current', url: async () => url };
  const input = { tab, plan,
    observeIdentity: async context => {
      assert.equal(context.tab, tab);
      return { status: 'OBSERVED', observed_binding: copy(live.binding), observed_target_identity: copy(live.target),
        artifact_revision: live.artifact_revision, binding_result_ref: `synthetic://binding/${++observation}`,
        target_identity_result_ref: `synthetic://target/${observation}`, revision_result_ref: `synthetic://reload/${observation}` };
    },
    readOne: async (item, context) => {
      assert.equal(context.tab, tab); assert.ok(Object.isFrozen(item)); reads.push(item.key);
      return { status: 'OBSERVED', item_key: item.key, observed_locator: copy(item.locator),
        observed_cell_count: item.cell_count, observed: { cells: Array.from({ length: item.cell_count }, () => `ACTUAL:${item.key}`) },
        observed_result_ref: `synthetic://actual/${item.key}` };
    },
    checkpoint: async (snapshot, context) => {
      writeFileSync(path, context.serialized);
      const bytes = readFileSync(path, 'utf8');
      saved = { snapshot: JSON.parse(bytes), sha256: hash(bytes), reference: path };
      assert.deepEqual(saved.snapshot, snapshot); writes.push(snapshot.entries.at(-1).key);
      return { durable: true, reference: path, sha256: saved.sha256 };
    },
  };
  return { input, executor, reads, writes, live, plan, resume: () => copy(saved),
    cleanup: () => rmSync(root, { recursive: true, force: true }) };
}

test('readBatch persists only actual observations and resumes after interrupted callback without rereading the durable prefix', async () => {
  const h = readHarness();
  try {
    const original = h.input.readOne;
    await assert.rejects(h.executor.readBatch({ ...h.input, readOne: async (...args) => {
      if (args[0].key === 'row-2') throw new Error('simulated interruption');
      return original(...args);
    } }), /simulated interruption/);
    assert.deepEqual(h.reads, ['row-0', 'row-1']);
    const result = await h.executor.readBatch({ ...h.input, resume: h.resume() });
    assert.equal(result.status, 'READ_BATCH_DONE');
    assert.equal(result.business_verified, false);
    assert.deepEqual(h.reads, ['row-0', 'row-1', 'row-2', 'row-3', 'row-4']);
    assert.match(JSON.stringify(h.resume()), /ACTUAL:row-4/);
    assert.equal(result.read_count, 3);
    assert.equal(Object.hasOwn(result, 'results'), false, 'Return compact evidence refs, not 702 cells in the host transcript');
  } finally { h.cleanup(); }
});

test('stale binding epoch, target, revision and changed plan invalidate resume before any additional read', async () => {
  for (const fault of ['epoch', 'target', 'revision', 'locator', 'plan-epoch']) {
    const h = readHarness();
    try {
      await h.executor.readBatch({ ...h.input, maxItems: 1 });
      const resume = h.resume();
      if (fault === 'epoch') h.live.binding.epoch += 1;
      if (fault === 'target') h.live.target.owner = 'Different Owner';
      if (fault === 'revision') h.live.artifact_revision = 'saved-reload-2';
      if (fault === 'locator') h.plan.items[1].locator.row = 999;
      if (fault === 'plan-epoch') { h.plan.binding.epoch += 1; h.live.binding.epoch += 1; }
      await assert.rejects(h.executor.readBatch({ ...h.input, resume }),
        { code: ['locator', 'plan-epoch'].includes(fault) ? 'STALE_READ_CHECKPOINT' : 'STALE_READ_IDENTITY' });
      assert.equal(h.reads.length, 1);
    } finally { h.cleanup(); }
  }
});

test('readback detects identity changes during read and after final persistence', async () => {
  for (const where of ['read', 'checkpoint']) {
    const h = readHarness({ count: 1 });
    try {
      const original = h.input[where === 'read' ? 'readOne' : 'checkpoint'];
      const input = { ...h.input, [where === 'read' ? 'readOne' : 'checkpoint']: async (...args) => {
        const value = await original(...args); h.live.binding.epoch += 1; return value;
      } };
      await assert.rejects(h.executor.readBatch(input), { code: 'STALE_READ_IDENTITY' });
      assert.equal(h.writes.length, where === 'read' ? 0 : 1);
    } finally { h.cleanup(); }
  }
});

test('read result unknown, incomplete, expected substitution or failed durable acknowledgement stops before next item', async () => {
  for (const fault of ['unknown', 'partial', 'missing-cells', 'expected', 'durable', 'hash']) {
    const h = readHarness();
    try {
      const readOne = async (...args) => {
        const result = await h.input.readOne(...args);
        if (fault === 'unknown') result.status = 'UNKNOWN';
        if (fault === 'partial') result.observed_cell_count = 0;
        if (fault === 'missing-cells') result.observed.cells = [];
        if (fault === 'expected') result.observed.expected_values = [['fabricated']];
        return result;
      };
      const checkpoint = async (...args) => {
        const result = await h.input.checkpoint(...args);
        if (fault === 'durable') result.durable = false;
        if (fault === 'hash') result.sha256 = 'f'.repeat(64);
        return result;
      };
      await assert.rejects(h.executor.readBatch({ ...h.input, readOne, checkpoint }));
      assert.equal(h.reads.length, 1);
    } finally { h.cleanup(); }
  }
});

test('duplicate plan keys and noncontiguous or tampered persisted prefixes are rejected', async () => {
  for (const fault of ['duplicate-plan', 'gap', 'duplicate-entry', 'hash']) {
    const h = readHarness();
    try {
      await h.executor.readBatch({ ...h.input, maxItems: 2 });
      const resume = h.resume();
      if (fault === 'duplicate-plan') h.plan.items[1].key = h.plan.items[0].key;
      if (fault === 'gap') resume.snapshot.entries[0].index = 1;
      if (fault === 'duplicate-entry') resume.snapshot.entries[1] = resume.snapshot.entries[0];
      // Rehash the structural attacks to verify prefix gates beyond SHA integrity.
      if (fault !== 'hash') resume.sha256 = hash(JSON.stringify(resume.snapshot));
      else resume.sha256 = '0'.repeat(64);
      await assert.rejects(h.executor.readBatch({ ...h.input, resume }));
      assert.equal(h.reads.length, 2);
    } finally { h.cleanup(); }
  }
});

test('read batching is bounded by cell count, item count, and measured duration', async () => {
  const cells = readHarness({ count: 5, cellCount: 64 });
  const items = readHarness({ count: 30 });
  let time = 0;
  const timed = readHarness({ clock: () => time });
  try {
    assert.equal((await cells.executor.readBatch(cells.input)).read_count, 2);
    assert.equal((await items.executor.readBatch(items.input)).read_count, 24);
    const original = timed.input.readOne;
    const result = await timed.executor.readBatch({ ...timed.input, readOne: async (...args) => {
      time += 7000; return original(...args);
    } });
    assert.equal(result.read_count, 1);
    assert.equal(result.status, 'YIELD_READ_BATCH');
  } finally { cells.cleanup(); items.cleanup(); timed.cleanup(); }
});

test('write/read batching uses the same exclusive controller guard', async () => {
  const h = queueHarness();
  let release, entered;
  const gate = new Promise(resolve => { release = resolve; });
  const waiting = new Promise(resolve => { entered = resolve; });
  const input = { ...h.input, observeBefore: async (...args) => { entered(); await gate; return h.input.observeBefore(...args); } };
  const first = h.executor.writeBatch(input);
  await waiting;
  await assert.rejects(h.executor.write(h.input), { code: 'EXECUTOR_BUSY' });
  await assert.rejects(h.executor.readBatch({}), { code: 'EXECUTOR_BUSY' });
  release(); await first;
});

test('local simulation: 62 safe cell sends use 21 host envelopes; 702 actual cells retain 702 read values', async t => {
  const writer = queueHarness({ count: 62 });
  let hostCalls = 0;
  while (writer.done.length < 62) { await writer.executor.writeBatch(writer.input); hostCalls += 1; }
  assert.equal(hostCalls, 21);
  assert.equal(writer.sent.length, 62);
  const reader = readHarness({ count: 117, cellCount: 6 });
  let readCalls = 0, result;
  try {
    do {
      result = await reader.executor.readBatch({ ...reader.input, resume: reader.resume() }); readCalls += 1;
    } while (result.status === 'YIELD_READ_BATCH');
    assert.equal(readCalls, 6);
    assert.equal(reader.resume().snapshot.entries.reduce((sum, entry) => sum + entry.result.observed.cells.length, 0), 702);
    t.diagnostic(`SYNTHETIC ONLY: write host envelopes=${hostCalls}, sends=62; read envelopes=${readCalls}, actual cells=702; no live speedup claimed`);
  } finally { reader.cleanup(); }
});

test('actual Python queue + installed JS batch sender preserves recovery, DONE receipts and protected cells', async () => {
  const root = mkdtempSync(join(tmpdir(), 'weekly-batch-python-'));
  const python = process.env.WEEKLY_TEST_PYTHON ?? 'python3';
  const scripts = fileURLToPath(new URL('.', import.meta.url));
  try {
    // Self-contained isolated fixture: no archived evidence and no real browser.
    const setup = JSON.parse(execFileSync(python, ['-c', `
import json, sys, time
sys.path.insert(0, sys.argv[1])
from test_native_resume_integration import NativeResumeFixture
import run_weekly_batch as batch
f = NativeResumeFixture(sys.argv[2])
f.now = time.time()
f.copied()
f.dispatch()
ticket = f.dispatch(ambiguous=True)
f.r.audit(ticket, 'fixture://settled-before-JS-batch', True)
f.r.rebind(f.review())
f.r.record(f.observation(f.r.inspect(), after=True))
state, rt = f.r.load()
observations = {}
for task in state['tasks'][1:]:
    current = batch._task_result(task)
    current['runtime_intent'] = f.r.effective_intent(task)
    observations[task['task_key']] = f.observation({'current': current})
print(json.dumps({'statePath': str(f.state), 'continuationPath': str(f.continuation),
    'binding': rt['binding'], 'observations': observations, 'live': f.live,
    'prior_done': state['tasks'][:3], 'sealed': {str(p): sha for p, sha in f.sealed_hashes.items()}}))
`, scripts, root], { encoding: 'utf8' }));
    const actual = copy(setup.live), sent = [];
    let selected = null;
    const tab = { id: setup.binding.tab_id, url: async () => setup.binding.document_url,
      playwright: { locator: selector => {
        assert.equal(selector, OUTER);
        return { type: async payload => {
          assert.ok(selected); sent.push(selected);
          const rid = setup.observations[selected].observed_native_table_cell.cell_textblock_record;
          actual[rid] = { text: payload, styles: [{ start: 0, end: payload.length, bold: false }] };
        } };
      } },
    };
    const observation = (intent, after) => {
      const initial = copy(setup.observations[intent.task_key]);
      const live = actual[initial.observed_native_table_cell.cell_textblock_record];
      if (!after) {
        selected = intent.task_key;
        return { ...initial, current_text: live.text, selected_span_text: live.text,
          selected_span_start: 0, selected_span_end: live.text.length,
          observed_before_inline_style_runs: copy(live.styles), ui_binding: binding,
          ui_binding_ref: `synthetic://fresh-selection/${selected}` };
      }
      for (const key of ['current_text', 'selected_span_text', 'selected_span_start', 'selected_span_end',
        'observed_before_inline_style_runs', 'observed_cell_selection', 'cell_selection_result_ref']) delete initial[key];
      return { ...initial, observed_text: live.text, observed_inline_style_runs: copy(live.styles),
        observed_result_ref: `synthetic://actual-model-after/${intent.task_key}` };
    };
    const executor = createWeeklyExecutor({ statePath: setup.statePath, continuationPath: setup.continuationPath, python });
    const result = await executor.writeBatch({ tab, binding, observedBinding: setup.binding,
      observeBefore: async intent => observation(intent, false), observeAfter: async intent => observation(intent, true) });
    assert.equal(result.status, 'READY_FOR_FINAL_QA', JSON.stringify(result));
    assert.deepEqual(sent, ['cell_2', 'cell_3']);
    const state = JSON.parse(readFileSync(setup.statePath, 'utf8'));
    assert.deepEqual(state.tasks.slice(0, 3), setup.prior_done, 'No replay or alteration of previous DONE/failure receipts');
    assert.ok(state.tasks.every(task => task.status === 'done' && task.attempts === 1));
    assert.equal(state.not_verified, true);
    for (const [rid, original] of Object.entries(setup.live)) {
      if (rid.startsWith('s-') || rid === 't-protected') assert.deepEqual(actual[rid], original);
    }
    for (const [path, original] of Object.entries(setup.sealed)) assert.equal(hash(readFileSync(path)), original);
    assert.ok(result.results.every(item => item.observed_result_ref.startsWith('synthetic://actual-model-after/')));
  } finally { rmSync(root, { recursive: true, force: true }); }
});
