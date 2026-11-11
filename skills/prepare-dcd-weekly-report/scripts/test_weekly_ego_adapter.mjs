import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import vm from 'node:vm';
import { createHash } from 'node:crypto';
import { createWeeklyExecutor } from './weekly_ui_executor.mjs';
import { createWeeklyEgoTransport, WEEKLY_EGO_COPY_POLICY, WEEKLY_EGO_DELIVERY_COPY_POLICY } from './weekly_ego_adapter.mjs';

const scripts = dirname(fileURLToPath(import.meta.url));
const python = process.env.WEEKLY_TEST_PYTHON ?? 'python3';
const copy = 'https://tenant.feishu.cn/wiki/TestCopy123';
const source = 'https://tenant.feishu.cn/wiki/Source123';
const title = '周报测试副本 - 飞书';
const taskKey = 'support_update';
const rootId = 'RootCopy123';
const menuId = 'sheet-context-menu-paste';
const rootSelector = '[data-content-editable-root="true"][data-record-id]';
const editorSelector = '[data-content-editable-root="true"]';
const sourceSpreadsheet = 'SourceSpreadsheet123';
const copySpreadsheet = 'CopySpreadsheet123';

// The Python CLI is not mocked: this creates the existing synthetic bounded
// state and authorization from its normal fixture, then invokes real init.
const prepare = `
import json, sys
from pathlib import Path
from test_update_batch import UpdateBatchFixture
from test_update_runtime import request_for
mode = sys.argv[3]
f = UpdateBatchFixture(Path(sys.argv[1]), mode)
url = sys.argv[2]
task = f.task('support_update')
f.identity['report_url'] = url
f.plan['run_identity']['report_url'] = url
task['intent']['scope']['url'] = url
task['verified_target']['scope']['url'] = url
if mode == 'amendment':
    f.plan['tasks'] = [task]
    f.plan['required_task_keys'] = [task['task_key']]
    task['stage'] = 'author'
    task['intent'].pop('owner_identity')
    task['intent']['target_table_id'] = 'embedded-sheet-record'
    task['intent']['table_identity_ref'] = 'fixture://initial-observed-embedded-table'
f.write_plan()
rc, result = f.call('init')
assert rc == 0, result
f.write_json(f.root/'current-request.json', request_for(f))
after = f.postcheck('support_update')
if 'target_table_id' in task['intent']:
    after.update(observed_target_table_id=task['intent']['target_table_id'],
                 observed_table_identity_ref='fixture://actual-readback-table')
print(json.dumps({'before': f.preflight('support_update'), 'after': after,
                  'table': task['intent'].get('target_table_id', task['intent']['target_sheet'])}))
`;

async function harness(t, options = {}) {
  const dir = await mkdtemp(join(tmpdir(), 'weekly-ego-fixture-'));
  t.after(() => rm(dir, { recursive: true, force: true }));
  const statePath = join(dir, 'update-state.json');
  const continuationPath = join(dir, 'current-request.json');
  const observations = JSON.parse(execFileSync(python, ['-c', prepare, dir, options.planUrl ?? copy, options.mode ?? 'sheet_update'],
    { cwd: scripts, encoding: 'utf8' }));
  const events = [];
  const data = { clipboard: '', menu: false, focus: true, duplicateMenu: false, changedMenu: false, wrongRoot: false,
    url: copy, title, active: true, snapshot: 'menu\n  menuitem [ref=37]\n    text "粘贴"\n    text "⌘+V"', sends: 0, cells: [] };
  const editor = { getAttribute: () => data.wrongRoot ? 'SourceRoot123' : rootId,
    contains: element => element === editor, getClientRects: () => [1] };
  function menuElement(id) {
    const element = { id, innerText: '粘贴 ⌘+V', closest: () => null,
      getBoundingClientRect: () => ({ x: 10, y: data.changedMenu ? 22 : 20, width: 100, height: 20,
        right: 110, bottom: data.changedMenu ? 42 : 40 }), contains: item => item === element };
    return element;
  }
  const item = menuElement(menuId);
  const dup = menuElement('fake-paste');
  const page = {
    spaceId: 12, label: 'p2', targetId: 'ego-target-fixture', openedBy: 'agent',
    url: async () => data.url,
    async evaluate(fn, argument) {
      events.push(argument.action);
      const document = {
        title: data.title, hasFocus: () => data.focus, visibilityState: 'visible', elementFromPoint: () => item,
        querySelectorAll(selector) {
          if ([editorSelector, rootSelector].includes(selector)) return [editor];
          if (selector === `[role="menuitem"]`) return !data.menu ? [] : data.duplicateMenu ? [item, dup] : [item];
          if (selector === `#${menuId}`) return data.menu ? [item] : [];
          throw new Error(`Unexpected selector ${selector}`);
        },
      };
      const navigator = { clipboard: {
        async writeText(value) { data.clipboard = value; },
        async readText() { return data.clipboard; },
      } };
      const context = { argument, document, navigator, location: new URL(data.url),
        window: { visualViewport: null }, innerWidth: 320, innerHeight: 240, devicePixelRatio: 1,
        getComputedStyle: () => ({ visibility: 'visible', display: 'block' }) };
      return JSON.parse(JSON.stringify(await vm.runInNewContext(`(${fn.toString()})(argument)`, context)));
    },
    async snapshot() { events.push('snapshot'); return data.snapshot; },
    async click(ref) {
      events.push(`click ${ref}`);
      assert.equal(ref, '@37');
      assert.ok(data.menu);
      data.sends++;
      data.cells = data.clipboard.trimEnd().split('\n').map(row => row.split('\t'));
      data.menu = false;
    },
  };
  const task = {
    spaceId: 12, ownership: 'agent', async tabs() {
      return [{ label: page.label, targetId: page.targetId, url: data.url, active: data.active, openedBy: page.openedBy }];
    },
  };
  const config = { page, task, expectedCopyUrl: copy, sourceUrl: source,
    expectedCopyRootId: rootId, sourceRootId: 'SourceRoot123', expectedCopyTitle: title,
    copyEvidenceRef: 'fixture://native-copy-evidence', policy: WEEKLY_EGO_COPY_POLICY };
  const transport = createWeeklyEgoTransport(config);
  const run = { statePath, continuationPath, python, taskKey,
    async observeBefore(_intent, context) {
      assert.equal(context.page, page);
      events.push('before');
      data.menu = true;
      const { clipboard_text: _notOutput, ...before } = observations.before;
      return { ...before, observed_table_id: observations.table, observed_range: 'B14:C14',
        observed_result_ref: 'fixture://actual-selection' };
    },
    async observeAfter(_intent, context) {
      assert.equal(context.page, page);
      events.push('after');
      return { ...observations.after, observed_values: data.cells };
    },
  };
  return { dir, config, page, data, events, transport, run };
}

// Synthetic, complete copy evidence: these tokens are intentionally distinct
// from both native table record IDs and document roots. No live claim is made.
async function deliveryHarness(t, { amendEvidence, rawEvidence } = {}) {
  const h = await harness(t);
  const evidence = {
    source_url: source, copy_url: copy, source_root_id: h.config.sourceRootId,
    copy_root_id: rootId, copy_title: title, source_revision_before: 'doc-rev-7', source_revision_after: 'doc-rev-7',
    observation_ref: 'fixture://actual-copy-inventory', authorization_ref: 'fixture://authorized',
    source_sheet_count: 2, source_sheet_tokens: [sourceSpreadsheet, 'SourceSpreadsheet456'],
    sheet_pairs: [
      { source_token: sourceSpreadsheet, copy_token: copySpreadsheet,
        source_revision_before: 'sheet-rev-3', source_revision_after: 'sheet-rev-3' },
      { source_token: 'SourceSpreadsheet456', copy_token: 'CopySpreadsheet456',
        source_revision_before: 'sheet-rev-8', source_revision_after: 'sheet-rev-8' },
    ],
  };
  amendEvidence?.(evidence);
  const evidencePath = join(h.dir, 'copy-evidence.json');
  const evidenceBytes = rawEvidence ?? JSON.stringify(evidence);
  await writeFile(evidencePath, evidenceBytes);
  const deliveryProfile = { subject: { owner: '测试负责人' }, delivery: { mode: 'independent_copy' },
    documents: { weekly_report: { url: copy, title } },
    template: { source_backed_policy_scope: { report_url: copy, owner: '测试负责人', authorization_ref: 'fixture://authorized' } },
    automation_rules: { scope: { report_url: copy, owner: '测试负责人' } },
    copy_provenance: { source_readonly: true, source_url: source, source_root_id: h.config.sourceRootId,
      copy_root_id: rootId, authorized_copy_url: copy, authorization_ref: 'fixture://authorized', evidence_path: evidencePath,
      evidence_sha256: createHash('sha256').update(evidenceBytes).digest('hex') } };
  const deliveryProfilePath = join(h.dir, 'profile.json');
  await writeFile(deliveryProfilePath, JSON.stringify(deliveryProfile));
  const config = { ...h.config, policy: WEEKLY_EGO_DELIVERY_COPY_POLICY, deliveryProfile, deliveryProfilePath,
    copyEvidenceRef: 'fixture://actual-copy-inventory' };
  h.data.spreadsheetToken = copySpreadsheet;
  const before = h.run.observeBefore;
  const after = h.run.observeAfter;
  const observedSpreadsheet = () => ({ observed_spreadsheet_token: h.data.spreadsheetToken,
    observed_spreadsheet_identity_ref: 'fixture://observed-selected-spreadsheet-token-not-record-id' });
  const run = { ...h.run,
    async observeBefore(...args) { return { ...await before(...args), ...observedSpreadsheet() }; },
    async observeAfter(...args) { return { ...await after(...args), ...observedSpreadsheet() }; },
  };
  return { ...h, config, run, evidence, evidencePath, deliveryProfile, deliveryProfilePath,
    transport: createWeeklyEgoTransport(config) };
}

test('exact wiki copy stages and rechecks actual TSV then consumes installed Python ticket once', async t => {
  const h = await harness(t);
  assert.equal((await h.transport.assertCopyTarget()).url, copy);
  const result = await h.transport.writeSheet(h.run);
  assert.equal(result.status, 'DONE', JSON.stringify(result));
  assert.equal(h.data.sends, 1);
  assert.equal((await h.transport.writeSheet(h.run)).status, 'READY_FOR_FINAL_QA');
  assert.equal(h.data.sends, 1);
  assert.deepEqual(h.events.filter(e => !['identity'].includes(e)), [
    'clipboard-write', 'clipboard-read', 'before', 'menu', 'snapshot',
    'clipboard-read', 'clipboard-write', 'clipboard-read', 'click @37', 'after',
  ]);
  const state = JSON.parse(await readFile(h.run.statePath, 'utf8'));
  const observed = state.tasks[0].preflight_observation;
  assert.equal(observed.observed_target_table_id, 'vehicle-plan');
  assert.equal(observed.observed_table_identity_ref, 'fixture://actual-selection');
  assert.equal(observed.observed_paste_control.index, 37);
  for (const key of ['observed_table_id', 'observed_range', 'observed_result_ref']) assert.ok(!Object.hasOwn(observed, key));
});

test('production or ambiguous copy config and mismatched queue URL fail before clipboard staging', async t => {
  const h = await harness(t, { planUrl: source });
  assert.throws(() => createWeeklyEgoTransport({ ...h.config, expectedCopyUrl: source }), { code: 'SOURCE_IS_TARGET' });
  assert.throws(() => createWeeklyEgoTransport({ ...h.config, expectedCopyUrl: source.replace('/wiki/', '/docx/') }), { code: 'SOURCE_IS_TARGET' });
  assert.throws(() => createWeeklyEgoTransport({ ...h.config, expectedCopyRootId: h.config.sourceRootId }), { code: 'COPY_IDENTITY_REQUIRED' });
  assert.throws(() => createWeeklyEgoTransport({ ...h.config, expectedCopyTitle: '生产周报 - 飞书' }), { code: 'COPY_IDENTITY_REQUIRED' });
  await assert.rejects(h.transport.writeSheet(h.run), { code: 'WRONG_QUEUE_TARGET' });
  assert.ok(!h.events.includes('clipboard-write'));
  assert.equal(h.data.sends, 0);
});

test('independent delivery requires complete copy binding and never allows original document', async t => {
  const h = await deliveryHarness(t);
  const { config, transport, deliveryProfile, deliveryProfilePath } = h;
  assert.equal((await transport.writeSheet(h.run)).status, 'DONE');
  assert.equal(h.data.sends, 1);
  const state = JSON.parse(await readFile(h.run.statePath, 'utf8'));
  assert.equal(state.tasks[0].preflight_observation.observed_target_table_id, 'vehicle-plan');
  for (const observation of [state.tasks[0].preflight_observation, state.tasks[0].postcheck_observation]) {
    assert.ok(!Object.hasOwn(observation, 'observed_spreadsheet_token'));
    assert.ok(!Object.hasOwn(observation, 'observed_spreadsheet_identity_ref'));
  }
  assert.throws(() => createWeeklyEgoTransport({ ...config, deliveryProfile: undefined }), { code: 'DELIVERY_PROFILE_REQUIRED' });
  assert.throws(() => createWeeklyEgoTransport({ ...config, expectedCopyUrl: source }), { code: 'DELIVERY_PROFILE_REQUIRED' });
  const bad = structuredClone(deliveryProfile);
  bad.template.source_backed_policy_scope.report_url = source;
  assert.throws(() => createWeeklyEgoTransport({ ...config, deliveryProfile: bad }), { code: 'DELIVERY_PROFILE_REQUIRED' });
  await writeFile(deliveryProfilePath, '{}');
  await assert.rejects(transport.writeSheet(h.run), { code: 'CHANGED_EXECUTION_PROFILE' });
});

test('delivery permits an observed token from any independently mapped copy sheet', async t => {
  const h = await deliveryHarness(t);
  h.data.spreadsheetToken = 'CopySpreadsheet456';
  assert.equal((await h.transport.writeSheet(h.run)).status, 'DONE');
  assert.equal(h.data.sends, 1);
});

test('hashed empty or malformed evidence cannot authorize delivery or stage clipboard', async t => {
  for (const rawEvidence of ['{}', '[]', 'not-json']) {
    const h = await deliveryHarness(t, { rawEvidence });
    await assert.rejects(h.transport.writeSheet(h.run), { code: 'INVALID_COPY_EVIDENCE' });
    assert.ok(!h.events.includes('clipboard-write'));
    assert.equal(h.data.sends, 0);
  }
});

test('delivery evidence identity, revision and complete unique token mapping are mandatory', async t => {
  const cases = [
    ['source URL', e => { e.source_url = 'https://tenant.feishu.cn/wiki/OtherSource'; }],
    ['copy URL', e => { e.copy_url = 'https://tenant.feishu.cn/wiki/OtherCopy'; }],
    ['source root', e => { e.source_root_id = 'OtherRoot'; }],
    ['copy root', e => { e.copy_root_id = 'OtherRoot'; }],
    ['copy title', e => { e.copy_title = '另一个副本'; }],
    ['document revision', e => { e.source_revision_after = 'doc-rev-8'; }],
    ['missing revision', e => { delete e.source_revision_before; }],
    ['authorization', e => { e.authorization_ref = 'fixture://other-scope'; }],
    ['observation', e => { delete e.observation_ref; }],
    ['different observation', e => { e.observation_ref = 'fixture://other-observation'; }],
    ['missing mapping', e => { delete e.sheet_pairs; }],
    ['incomplete mapping', e => { e.sheet_pairs.pop(); }],
    ['wrong count', e => { e.source_sheet_count = 3; }],
    ['duplicate source', e => { e.sheet_pairs[1].source_token = e.sheet_pairs[0].source_token; }],
    ['duplicate copy', e => { e.sheet_pairs[1].copy_token = e.sheet_pairs[0].copy_token; }],
    ['source still shared', e => { e.sheet_pairs[0].copy_token = e.sheet_pairs[1].source_token; }],
    ['sheet revision', e => { e.sheet_pairs[0].source_revision_after = 'changed'; }],
    ['missing inventory', e => { delete e.source_sheet_tokens; }],
    ['duplicate inventory', e => { e.source_sheet_tokens[1] = e.source_sheet_tokens[0]; }],
    ['inventory differs from mapping', e => { e.source_sheet_tokens[1] = 'UnmappedSource'; }],
  ];
  for (const [name, amendEvidence] of cases) {
    const h = await deliveryHarness(t, { amendEvidence });
    await assert.rejects(h.transport.writeSheet(h.run), { code: 'INVALID_COPY_EVIDENCE' }, name);
    assert.ok(!h.events.includes('clipboard-write'), name);
    assert.equal(h.data.sends, 0, name);
  }
});

test('delivery rejects a profile title or scoped authorization inconsistent with its copy evidence', async t => {
  for (const field of ['title', 'authorization']) {
    const h = await deliveryHarness(t);
    const profile = structuredClone(h.deliveryProfile);
    if (field === 'title') profile.documents.weekly_report.title = '其他副本';
    else profile.template.source_backed_policy_scope.authorization_ref = 'fixture://another-authorization';
    await writeFile(h.deliveryProfilePath, JSON.stringify(profile));
    const transport = createWeeklyEgoTransport({ ...h.config, deliveryProfile: profile });
    await assert.rejects(transport.writeSheet(h.run), { code: 'INVALID_COPY_EVIDENCE' });
    assert.ok(!h.events.includes('clipboard-write'));
    assert.equal(h.data.sends, 0);
  }
});

test('source or unlisted spreadsheet and record IDs are rejected before one-shot dispatch', async t => {
  for (const actual of [sourceSpreadsheet, 'UnlistedSpreadsheet', 'vehicle-plan', rootId]) {
    const h = await deliveryHarness(t);
    h.data.spreadsheetToken = actual;
    await assert.rejects(h.transport.writeSheet(h.run),
      { code: actual === 'vehicle-plan' ? 'SPREADSHEET_OBSERVATION_REQUIRED' : 'UNAUTHORIZED_SPREADSHEET' });
    assert.equal(h.data.sends, 0);
    const state = JSON.parse(await readFile(h.run.statePath, 'utf8'));
    assert.equal(state.tasks[0].attempts, 0);
  }
});

test('delivery never infers spreadsheet token or token evidence from native table observation', async t => {
  for (const missing of ['observed_spreadsheet_token', 'observed_spreadsheet_identity_ref']) {
    const h = await deliveryHarness(t);
    const observe = h.run.observeBefore;
    await assert.rejects(h.transport.writeSheet({ ...h.run, observeBefore: async (...args) => {
      const raw = await observe(...args);
      delete raw[missing];
      return raw;
    } }), { code: 'SPREADSHEET_OBSERVATION_REQUIRED' });
    assert.equal(h.data.sends, 0);
  }
});

test('copy evidence is reread and its frozen hash is checked on every delivery call', async t => {
  const h = await deliveryHarness(t);
  await writeFile(h.evidencePath, '{}');
  await assert.rejects(h.transport.writeSheet(h.run), { code: 'CHANGED_COPY_EVIDENCE' });
  assert.ok(!h.events.includes('clipboard-write'));
  assert.equal(h.data.sends, 0);
});

test('amendment author writes one embedded sheet rectangle bound to its native record', async t => {
  const h = await harness(t, { mode: 'amendment' });
  h.data.snapshot = 'menu\n  menuitem "粘贴 ⌘+V" [ref=37]';
  const result = await h.transport.writeSheet(h.run);
  assert.equal(result.status, 'DONE', JSON.stringify(result));
  assert.equal(h.data.sends, 1);
  const state = JSON.parse(await readFile(h.run.statePath, 'utf8'));
  const task = state.tasks[0];
  assert.equal(task.stage, 'author');
  assert.equal(task.preflight_observation.observed_target_table_id, 'embedded-sheet-record');
  assert.equal(task.postcheck_observation.observed_target_table_id, 'embedded-sheet-record');
  assert.ok(!Object.hasOwn(task.preflight_observation, 'observed_owner_identity'));
});

test('continuation URL, root, focus and ownership guards stop before clipboard write', async t => {
  const h = await harness(t);
  const original = await readFile(h.run.continuationPath, 'utf8');
  const stale = JSON.parse(original);
  stale.continuation.identity.report_url = source;
  await writeFile(h.run.continuationPath, JSON.stringify(stale));
  await assert.rejects(h.transport.writeSheet(h.run), { code: 'WRONG_QUEUE_TARGET' });
  await writeFile(h.run.continuationPath, original);
  h.data.wrongRoot = true;
  await assert.rejects(h.transport.writeSheet(h.run), { code: 'WRONG_DOCUMENT_ROOT' });
  h.data.wrongRoot = false;
  h.data.focus = false;
  await assert.rejects(h.transport.writeSheet(h.run), { code: 'WRONG_OR_UNFOCUSED_DOCUMENT' });
  h.data.focus = true;
  h.data.active = false;
  await assert.rejects(h.transport.writeSheet(h.run), { code: 'UNOWNED_PAGE' });
  assert.ok(!h.events.includes('clipboard-write'));
});

test('wrong range, spoofed text ref, duplicate and stale menu never send', async t => {
  const h = await harness(t);
  const observe = h.run.observeBefore;
  await assert.rejects(h.transport.writeSheet({ ...h.run, observeBefore: async (...args) =>
    ({ ...await observe(...args), observed_range: 'A1:A2' }) }), { code: 'WRONG_SHEET_SELECTION' });
  h.data.snapshot = 'menu\n  menuitem\n    text "粘贴" [ref=37]';
  await assert.rejects(h.transport.writeSheet(h.run), { code: 'UNGROUNDED_PASTE_REF' });
  h.data.snapshot = 'menu\n  menuitem "粘贴 ⌘+V" [ref=37]';
  h.data.duplicateMenu = true;
  await assert.rejects(h.transport.writeSheet(h.run), { code: 'UNGROUNDED_PASTE_MENU' });
  h.data.duplicateMenu = false;
  const snapshot = h.page.snapshot;
  h.page.snapshot = async () => { h.data.changedMenu = true; return snapshot(); };
  const replacement = createWeeklyEgoTransport(h.config);
  await assert.rejects(replacement.writeSheet(h.run), { code: 'STALE_PASTE_MENU' });
  assert.equal(h.data.sends, 0);
});

test('bounded screenshot passes planned clip to Ego then validates real PNG bytes', async t => {
  const h = await harness(t);
  const path = join(h.dir, 'sample.png');
  await writeFile(path, Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYGD4DwABBAEAX+XDSwAAAABJRU5ErkJggg==', 'base64'));
  let captures = 0;
  h.page.screenshot = async options => {
    captures++;
    assert.deepEqual(options, { fullPage: false, clip: { x: 0, y: 0, width: 1, height: 1 }, scale: 'css' });
    return path;
  };
  const executor = createWeeklyExecutor(h.run);
  await assert.rejects(h.transport.captureScreenshot({ executor, request: { fullPage: true } }), { code: 'FULL_PAGE_FORBIDDEN' });
  const result = await h.transport.captureScreenshot({ executor, request: { clip: { x: 0, y: 0, width: 1, height: 1 } } });
  assert.equal(captures, 1);
  assert.deepEqual(result.dimensions, { width: 1, height: 1, pixels: 1, byteLength: 70 });
});
