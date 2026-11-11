import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { performance } from 'node:perf_hooks';
import { isDeepStrictEqual } from 'node:util';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { createWeeklyExecutor } from './weekly_ui_executor.mjs';
import { captureWeeklyScreenshot } from './weekly_safe_screenshot.mjs';

const OUTER = '[data-content-editable-root="true"]';
const proseBinding = { outerEditorSelector: OUTER };
const sheetBinding = { pasteIndex: 7 };

function harness({ kind = 'prose', clock = () => 0, timeoutMs = 30000,
  readbackFails = false, onSend, onClipboard, claimPayload, claimStatus = 'DISPATCH_ONCE', status = 'NEXT_TASK',
  factory = createWeeklyExecutor } = {}) {
  const events = [];
  const scope = kind === 'prose'
    ? { url: 'https://example.invalid/report', week: '2026-10 W2', anchor: 'paragraph-1' }
    : { sheet: 'existing-owner-sheet', range: 'B4:C4' };
  const intent = { task_key: 'task-1', recipe_id: kind === 'prose' ? 'prose_inline_v1' : 'sheet_values_v1', scope,
    expected_old_text: 'Owner: old value.', expected_selected_span: 'old', replacement_text: 'new',
    source_file: '/frozen/source.json', expected_source_sha256: 'f'.repeat(64) };
  const action = { kind, payload: kind === 'prose' ? 'new' : 'A\tB' };
  const current = { task_key: 'task-1', intent };
  let phase = status;
  let used = false;
  let clipboard = '';
  const bridge = (request) => {
    events.push(['runtime', request.command, request]);
    assert.ok(Object.isFrozen(request));
    switch (request.command) {
      case 'inspect': return { status: phase, current, action, runtime: { ticket: used ? 'ticket-1' : null } };
      case 'begin':
        assert.equal(phase, 'NEXT_TASK');
        assert.deepEqual(JSON.parse(JSON.stringify(request.observation.observed_scope)), scope);
        assert.equal(request.observation.ui_binding, undefined);
        phase = 'AUDIT_PENDING';
        return { status: 'PREPARED', ticket: 'ticket-1' };
      case 'claim':
        assert.equal(used, false, 'ticket cannot be reused');
        if (claimStatus !== 'DISPATCH_ONCE') return { status: claimStatus };
        used = true;
        return { status: 'DISPATCH_ONCE', current, action: action.kind === 'prose_style'
          ? { ...action } : { ...action, payload: claimPayload ?? action.payload } };
      case 'record':
        if (readbackFails) throw new Error('Actual postcheck failed');
        phase = 'READY_FOR_FINAL_QA';
        return { status: phase };
      case 'incident': phase = 'AUDIT_PENDING'; return { status: 'AUDIT_PENDING' };
      case 'audit': return { status: 'AUDITED_NOT_RETRY_AUTHORIZED' };
      default: throw new Error(`Unexpected runtime command ${request.command}`);
    }
  };
  const tab = {
    playwright: {
      locator(selector) {
        events.push(['locator', selector]);
        return { press: async (keys, options) => {
          events.push(['press', keys, options]);
          if (onSend) await onSend();
        }, type: async (payload, options) => {
          events.push(['type', payload, options]);
          if (onSend) await onSend();
        } };
      },
      getByRole(role, options) {
        events.push(['role', role, options]);
        return { click: async (options) => { events.push(['menu-click', options]); if (onSend) await onSend(); } };
      },
    },
    clipboard: {
      writeText: async (payload) => { events.push(['clipboard-write', payload]); clipboard = payload; },
      readText: async () => { events.push(['clipboard-read']); return onClipboard ? onClipboard(clipboard) : clipboard; },
    },
    click: async (index) => { events.push(['click', index]); if (onSend) await onSend(); },
    accept: () => { throw new Error('Auto-confirm must never be called'); },
    confirm: () => { throw new Error('Auto-confirm must never be called'); },
  };
  const binding = kind === 'prose' ? proseBinding : sheetBinding;
  const before = async (frozenIntent) => {
    events.push(['observe-before']);
    assert.ok(Object.isFrozen(frozenIntent));
    assert.ok(Object.isFrozen(frozenIntent.scope));
    return { task_key: 'task-1', observed_scope: structuredClone(scope),
      ...(kind === 'prose' ? { current_text: 'Owner: old value.', selected_span_text: 'old', selected_span_start: 7, selected_span_end: 10 } : {}),
      ui_binding: structuredClone(binding), ui_binding_ref: 'ui://fresh/current-binding' };
  };
  const after = async () => {
    events.push(['observe-after']);
    return { task_key: 'task-1', observed_scope: structuredClone(scope), observed_result_ref: 'ui://actual/after',
      ...(kind === 'prose' ? { observed_text: 'Owner: new value.', observed_inline_style_runs: [{ start: 0, end: 17, bold: false }] }
        : { observed_values: [['A', 'B']] }) };
  };
  const executor = factory({ statePath: '/state.json', continuationPath: '/continuation.json',
    bridge, timeoutMs, now: clock });
  const input = { tab, taskKey: 'task-1', binding, observeBefore: before, observeAfter: after };
  return { executor, input, events, before, after, bridge, action, current,
    setClipboard(value) { clipboard = value; },
    allowReadback() { readbackFails = false; } };
}

function uiWrites(h) {
  return h.events.filter((entry) => ['type', 'press', 'click', 'menu-click'].includes(entry[0]));
}

function indexedResolver(h, mutate = () => {}) {
  delete h.input.binding;
  Object.assign(h.current.intent, { target_range: 'B4:C4', target_table_id: 'native-sheet' });
  h.input.resolveBinding = async intent => {
    h.events.push(['resolve-binding']);
    const value = { ui_binding: { pasteIndex: 653 }, ui_binding_ref: 'fixture://fresh-AX', observed_paste_control: {
      control_id: 'sheet-context-menu-paste', role: 'menuitem', text: '粘贴⌘+V', index: 653, unique_count: 1,
      rect: { x: 661, y: 225, width: 232, height: 32 }, task_key: intent.task_key,
      observed_scope: structuredClone(intent.scope), target_table_id: 'native-sheet', target_range: 'B4:C4',
      evidence_ref: 'fixture://fresh-menu-and-selected-range' } };
    mutate(value);
    return value;
  };
}

test('fresh native AX resolver runs after clipboard and target observation and binds claim in both realms', async () => {
  for (const factory of [createWeeklyExecutor, vmExecutorFactory()]) {
    const h = harness({ kind: 'sheet', factory });
    indexedResolver(h);
    h.current.transport_repair = { review_sha256: 'reviewed' };
    await h.executor.write(h.input);
    assert.deepEqual(uiWrites(h).map(e => e.slice(0, 2)), [['click', 653]]);
    const events = h.events.map(e => e[0]);
    assert.ok(events.indexOf('resolve-binding') > events.indexOf('clipboard-write'));
    assert.ok(events.indexOf('resolve-binding') > events.indexOf('observe-before'));
    const pre = h.events.find(e => e[1] === 'begin')[2].observation.observed_paste_control;
    const claim = h.events.find(e => e[1] === 'claim')[2];
    assert.deepEqual(JSON.parse(claim.args[claim.args.indexOf('--paste-control') + 1]), JSON.parse(JSON.stringify(pre)));
    await h.executor.write(h.input);
    assert.equal(uiWrites(h).length, 1);
  }
});

test('fresh resolver refuses duplicate, span, wrong target or cached binding before begin', async () => {
  for (const change of [v => v.observed_paste_control.unique_count = 2,
    v => v.observed_paste_control.role = 'text', v => v.observed_paste_control.target_range = 'A1',
    v => v.observed_paste_control.target_table_id = 'old', v => v.ui_binding.pasteIndex = 654,
    v => v.observed_paste_control.rect.width = 0]) {
    const h = harness({ kind: 'sheet' }); indexedResolver(h, change);
    await assert.rejects(h.executor.write(h.input));
    assert.equal(uiWrites(h).length, 0);
    assert.equal(h.events.some(e => e[1] === 'begin'), false);
  }
  const h = harness({ kind: 'sheet' });
  h.current.transport_repair = { review_sha256: 'reviewed' };
  await assert.rejects(h.executor.write(h.input));
  assert.equal(uiWrites(h).length, 0);
});

test('resolver cannot swap captured click capability or conceal clipboard change', async () => {
  const h = harness({ kind: 'sheet' }); indexedResolver(h, () => {
    h.input.tab.click = () => { throw new Error('replaced capability'); };
  });
  await h.executor.write(h.input);
  assert.equal(uiWrites(h).length, 1);
  const bad = harness({ kind: 'sheet' }); indexedResolver(bad, () => bad.setClipboard('unrelated'));
  await assert.rejects(bad.executor.write(bad.input));
  assert.equal(uiWrites(bad).length, 0);
});

function styleHarness(options) {
  const h = harness(options);
  const style = { key: 'Meta+b', attribute: 'bold', from: true, to: false };
  h.current.intent.prose_style_action = style;
  delete h.action.payload;
  Object.assign(h.action, { kind: 'prose_style', ...style });
  return h;
}

test('style-only action sends one native bold shortcut and no text or clipboard in either realm', async () => {
  for (const factory of [createWeeklyExecutor, vmExecutorFactory()]) {
    const h = styleHarness({ factory });
    const result = await h.executor.write(h.input);
    assert.equal(result.value_writes, 0);
    assert.equal(result.format_writes, 1);
    assert.deepEqual(uiWrites(h).map(e => e.slice(0, 2)), [['press', 'Meta+b']]);
    assert.equal(h.events.some(e => e[0].startsWith('clipboard')), false);
    await h.executor.write(h.input);
    assert.equal(uiWrites(h).length, 1);
  }
});

test('style-only action rejects arbitrary shortcuts, text fallback, and extra payload', async () => {
  for (const change of ['key', 'text', 'payload', 'target']) {
    const h = styleHarness();
    if (change === 'key') h.action.key = 'Meta+a';
    if (change === 'text') Object.assign(h.action, { kind: 'prose', payload: 'new' });
    if (change === 'payload') h.action.payload = 'new';
    if (change === 'target') h.current.intent.prose_style_action.to = true;
    await assert.rejects(h.executor.write(h.input));
    assert.equal(uiWrites(h).length, 0, change);
    assert.equal(h.events.some(e => e[1] === 'begin'), false, change);
  }
});

function vmExecutorFactory() {
  // Evaluate the actual module body in a separate VM while injecting the host
  // structuredClone, matching the reproduced CUA realm boundary. These simple
  // import/export substitutions only supply the module's real builtin imports.
  const url = new URL('./weekly_ui_executor.mjs', import.meta.url);
  const body = readFileSync(url, 'utf8').replace(/^import .*;$/gm, '')
    .replaceAll('import.meta.url', JSON.stringify(url.href)).replace(/^export /gm, '');
  return vm.runInNewContext(`${body}\ncreateWeeklyExecutor`, {
    URL, structuredClone, fileURLToPath, performance, isDeepStrictEqual, execFileSync, createHash, captureWeeklyScreenshot,
  });
}

function reboundHarness() {
  let identity = { epoch: 1, actor_id: 'controller', session_id: 'session-new',
    tab_id: 'tab-new', document_url: 'https://example.invalid/report', transition_sha256: 'a'.repeat(64) };
  const h = harness({ factory: (config) => createWeeklyExecutor({ ...config, bridge(request) {
    if (request.command === 'claim') {
      const index = request.args.indexOf('--binding');
      if (index < 0 || request.args[index + 1] !== '-' || !isDeepStrictEqual(request.observation, identity)) {
        return { status: 'BLOCKED' };
      }
    }
    const result = config.bridge(request);
    return { ...result, ...(result.current ? { current: { ...result.current, runtime_binding: { ...identity }, runtime_locator: { record_id: 'stable-record', zone_id: '200' } } } : {}),
      runtime: { ...result.runtime, binding: { ...identity } } };
  } }) });
  h.input.tab.id = 'tab-new';
  h.input.tab.url = async () => 'https://example.invalid/report';
  h.input.observedBinding = { ...identity };
  h.input.observeBefore = async (intent, context) => {
    assert.equal(context.tab, h.input.tab);
    return { ...await h.before(intent), observed_binding: { ...identity }, binding_result_ref: 'ui://fresh/binding',
      observed_locator: { record_id: 'stable-record', zone_id: '200' }, locator_result_ref: 'ui://fresh/record' };
  };
  h.input.observeAfter = async (intent, context) => {
    assert.equal(context.tab, h.input.tab);
    return { ...await h.after(intent), observed_binding: { ...identity }, binding_result_ref: 'ui://fresh/after-binding',
      observed_locator: { record_id: 'stable-record', zone_id: '200' }, locator_result_ref: 'ui://fresh/after-record' };
  };
  h.changeEpoch = () => { identity = { ...identity, epoch: identity.epoch + 1 }; };
  return h;
}

test('recovered session sends through the current tab and passes its sealed epoch to claim', async () => {
  const h = reboundHarness();
  const result = await h.executor.write(h.input);
  assert.equal(result.status, 'READY_FOR_FINAL_QA', JSON.stringify(result));
  assert.equal(uiWrites(h).length, 1);
  assert.ok(h.events.find(e => e[1] === 'claim')[2].args.includes('--binding'));
});

test('unrebound support task does not inherit the report recovery session or claim binding', async () => {
  for (const factory of [createWeeklyExecutor, vmExecutorFactory()]) {
    const report = { epoch: 1, actor_id: 'controller', session_id: 'report-session',
      tab_id: 'report-tab', document_url: 'https://example.invalid/report', transition_sha256: 'a'.repeat(64) };
    const h = harness({ kind: 'sheet', factory: config => factory({ ...config, bridge(request) {
      if (request.command === 'claim') {
        assert.equal(request.args.includes('--binding'), false);
        assert.equal(request.observation, null);
      }
      const result = config.bridge(request);
      return { ...result, runtime: { ...result.runtime, binding: report } };
    } }) });
    h.input.tab.id = 'support-tab';
    h.input.tab.url = async () => 'https://example.invalid/support';
    const before = h.input.observeBefore;
    h.input.observeBefore = async (intent, context) => {
      assert.equal(context.binding, null);
      assert.equal(context.locator, null);
      return before(intent);
    };
    const result = await h.executor.write(h.input);
    assert.equal(result.status, 'READY_FOR_FINAL_QA');
    assert.equal(uiWrites(h).length, 1);
    assert.equal(h.current.runtime_locator, undefined);
  }
});

test('pre-crash handle, old epoch, wrong document and stale observer each send nothing', async () => {
  for (const fault of ['tab', 'epoch', 'document', 'observer', 'locator']) {
    const h = reboundHarness();
    if (fault === 'tab') h.input.tab.id = 'tab-old';
    if (fault === 'epoch') h.input.observedBinding.epoch = 0;
    if (fault === 'document') h.input.tab.url = async () => 'https://example.invalid/history';
    if (fault === 'observer') h.input.observeBefore = h.before;
    if (fault === 'locator') {
      const original = h.input.observeBefore;
      h.input.observeBefore = async (...args) => ({ ...await original(...args),
        observed_locator: { record_id: 'historical-wrong-record', zone_id: '200' } });
    }
    await assert.rejects(h.executor.write(h.input));
    assert.equal(uiWrites(h).length, 0, fault);
    assert.equal(h.events.some(e => e[1] === 'begin'), false, fault);
  }
});

test('binding epoch changed during observer cannot consume an old-session claim', async () => {
  const h = reboundHarness();
  const original = h.input.observeBefore;
  h.input.observeBefore = async (...args) => { const result = await original(...args); h.changeEpoch(); return result; };
  const result = await h.executor.write(h.input);
  assert.equal(result.status, 'AUDIT_PENDING');
  assert.equal(uiWrites(h).length, 0);
});

test('CUA VM host structuredClone boundary accepts JSON and completes prose and sheet once', async () => {
  const factory = vmExecutorFactory();
  for (const kind of ['prose', 'sheet']) {
    const h = harness({ factory, kind });
    const result = await h.executor.write(h.input);
    assert.equal(result.status, 'READY_FOR_FINAL_QA', kind);
    assert.equal(uiWrites(h).length, 1, kind);
    assert.deepEqual(h.events.filter((entry) => entry[0] === 'runtime').map((entry) => entry[1]),
      ['inspect', 'begin', 'claim', 'record']);
    for (const [, , request] of h.events.filter((entry) => entry[0] === 'runtime')) {
      assert.ok(Object.isFrozen(request));
      if (request.observation) assert.ok(Object.isFrozen(request.observation.observed_scope));
    }
  }
});

test('cross-realm observation scope and binding still require exact JSON equality', async () => {
  const factory = vmExecutorFactory();
  for (const change of ['scope-value', 'scope-extra-key', 'binding-extra-key']) {
    const h = harness({ factory });
    await assert.rejects(h.executor.write({ ...h.input, observeBefore: async (intent) => {
      const observation = await h.before(intent);
      if (change === 'scope-value') observation.observed_scope.week = 'wrong-period';
      if (change === 'scope-extra-key') observation.observed_scope.extra = true;
      if (change === 'binding-extra-key') observation.ui_binding.extra = true;
      return observation;
    } }), { code: change.startsWith('scope') ? 'SCOPE_MISMATCH' : 'UNGROUNDED_BINDING' });
    assert.equal(uiWrites(h).length, 0);
    assert.equal(h.events.some((entry) => entry[1] === 'begin'), false);
  }
});

test('cross-realm changed claim intent remains blocked without a send', async () => {
  const h = harness({ factory: vmExecutorFactory() });
  const result = await h.executor.write({ ...h.input, observeBefore: async (intent) => {
    const observation = await h.before(intent);
    h.current.intent = { ...h.current.intent, scope: { ...h.current.intent.scope, week: 'changed-after-inspect' } };
    return observation;
  } });
  assert.equal(result.status, 'AUDIT_PENDING');
  assert.match(result.error, /Frozen task changed/);
  assert.equal(uiWrites(h).length, 0);
});

test('JSON normalization rejects non-JSON types, cycles, accessors and sparse arrays', async () => {
  let getterCalls = 0;
  const accessor = Object.defineProperty({}, 'value', { enumerable: true, get() { getterCalls++; return 1; } });
  const cyclic = {}; cyclic.self = cyclic;
  const symbolKey = { [Symbol('hidden')]: 1 };
  const extraArrayKey = [1]; extraArrayKey.extra = 2;
  const invalid = [undefined, NaN, Infinity, 1n, () => 1, new Date(), new Map(),
    new (class Data { constructor() { this.value = 1; } })(), cyclic, accessor,
    new Array(1), extraArrayKey, symbolKey];
  for (const factory of [createWeeklyExecutor, vmExecutorFactory()]) {
    for (const extra of invalid) {
      const executor = factory({ statePath: '/state', continuationPath: '/request',
        bridge: () => ({ status: 'BLOCKED', extra }) });
      await assert.rejects(executor.write(), { code: 'INVALID_DATA' });
    }
  }
  assert.equal(getterCalls, 0);
});

test('stale requested task performs zero UI or clipboard writes', async () => {
  const h = harness({ kind: 'sheet' });
  await assert.rejects(h.executor.write({ ...h.input, taskKey: 'old-task' }), { code: 'TASK_MISMATCH' });
  assert.equal(uiWrites(h).length, 0);
  assert.equal(h.events.some((entry) => entry[0] === 'clipboard-write'), false);
});

test('exact claimed prose payload reaches only the supported outer editor once', async () => {
  const h = harness();
  const result = await h.executor.write(h.input);
  assert.equal(result.status, 'READY_FOR_FINAL_QA');
  assert.equal(result.writes, 1);
  assert.deepEqual(uiWrites(h), [['type', 'new', { timeoutMs: 15000 }]]);
  assert.deepEqual(h.events.find((entry) => entry[0] === 'locator'), ['locator', OUTER]);
  assert.deepEqual(h.events.filter((entry) => entry[0] === 'runtime').map((entry) => entry[1]), ['inspect', 'begin', 'claim', 'record']);
  assert.ok(Object.isFrozen(h.executor));
});

test('sheet validates actual clipboard then freshly observes before claiming and clicking', async () => {
  const h = harness({ kind: 'sheet' });
  const result = await h.executor.write(h.input);
  assert.equal(result.status, 'READY_FOR_FINAL_QA');
  assert.deepEqual(uiWrites(h), [['click', 7]]);
  const names = h.events.map((entry) => entry[0] === 'runtime' ? entry[1] : entry[0]);
  assert.deepEqual(names, ['inspect', 'clipboard-write', 'clipboard-read', 'observe-before',
    'clipboard-read', 'clipboard-write', 'clipboard-read', 'begin', 'claim', 'click', 'observe-after', 'record']);
  assert.equal(h.events.find((entry) => entry[1] === 'begin')[2].observation.clipboard_text, 'A\tB');
});

test('QA-1: clipboard changed during awaited target observer is rejected before begin or Paste', async () => {
  const h = harness({ kind: 'sheet' });
  await assert.rejects(h.executor.write({ ...h.input, observeBefore: async (intent) => {
    h.setClipboard('OLD\tPAYLOAD');
    return h.before(intent); // Target and menu evidence remain truthful.
  } }), { code: 'CLIPBOARD_MISMATCH' });
  assert.equal(uiWrites(h).length, 0);
  assert.equal(h.events.some((entry) => entry[1] === 'begin'), false);
  assert.equal(h.events.filter((entry) => entry[0] === 'clipboard-write').length, 1,
    'Do not silently reset an already detected clipboard race and then Paste');
});

test('final clipboard seal rewrites exact frozen bytes and supplies the actual Paste payload', async () => {
  const h = harness({ kind: 'sheet' });
  let clipboard = '';
  let reads = 0;
  const staged = [];
  const pasted = [];
  h.input.tab.clipboard.writeText = async (payload) => { staged.push(payload); clipboard = payload; };
  h.input.tab.clipboard.readText = async () => {
    reads += 1;
    const snapshot = clipboard;
    // The verified read can be followed by another writer before its promise
    // returns. The final reset must still supply the frozen payload.
    if (reads === 2) clipboard = 'OLD\tPAYLOAD';
    return snapshot;
  };
  h.input.tab.click = async () => { pasted.push(clipboard); };
  const result = await h.executor.write(h.input);
  assert.equal(result.status, 'READY_FOR_FINAL_QA');
  assert.deepEqual(staged, ['A\tB', 'A\tB']);
  assert.equal(reads, 3);
  assert.deepEqual(pasted, ['A\tB']);
});

test('mismatched final clipboard seal never claims or clicks', async () => {
  let reads = 0;
  const h = harness({ kind: 'sheet', onClipboard: (actual) => (++reads === 3 ? 'OLD\tPAYLOAD' : actual) });
  await assert.rejects(h.executor.write(h.input), { code: 'CLIPBOARD_MISMATCH' });
  assert.equal(uiWrites(h).length, 0);
  assert.equal(h.events.some((entry) => ['begin', 'claim'].includes(entry[1])), false);
  assert.equal(h.events.filter((entry) => entry[0] === 'clipboard-write').length, 2);
});

test('clipboard recheck, reseal write, and final read exceptions all stop before Paste', async () => {
  for (const failurePoint of ['recheck', 'rewrite', 'final-read']) {
    const h = harness({ kind: 'sheet' });
    let clipboard = '';
    let reads = 0;
    let writes = 0;
    h.input.tab.clipboard.writeText = async (payload) => {
      writes += 1;
      if (failurePoint === 'rewrite' && writes === 2) throw new Error('clipboard reset timed out');
      clipboard = payload;
    };
    h.input.tab.clipboard.readText = async () => {
      reads += 1;
      if ((failurePoint === 'recheck' && reads === 2) || (failurePoint === 'final-read' && reads === 3)) {
        throw new Error('clipboard read timed out');
      }
      return clipboard;
    };
    await assert.rejects(h.executor.write(h.input), /clipboard .* timed out/);
    assert.equal(uiWrites(h).length, 0, failurePoint);
    assert.equal(h.events.some((entry) => ['begin', 'claim'].includes(entry[1])), false, failurePoint);
  }
});

test('elapsed half-budget consumed by clipboard sealing yields without begin or Paste', async () => {
  let time = 0;
  let reads = 0;
  const h = harness({ kind: 'sheet', timeoutMs: 100, clock: () => time,
    onClipboard: (actual) => { if (++reads === 3) time = 50; return actual; } });
  const result = await h.executor.write(h.input);
  assert.equal(result.status, 'YIELD_BEFORE_WRITE');
  assert.equal(result.writes, 0);
  assert.equal(uiWrites(h).length, 0);
  assert.equal(h.events.some((entry) => entry[1] === 'begin'), false);
});

test('readback exception leaves audit pending and a second write never duplicates', async () => {
  const h = harness();
  const result = await h.executor.write({ ...h.input, observeAfter: async () => { throw new Error('readback timed out'); } });
  assert.equal(result.status, 'AUDIT_PENDING');
  assert.equal(result.write_call_settled, true);
  await h.executor.write(h.input);
  assert.equal(uiWrites(h).length, 1);
  const audited = await h.executor.audit({ taskKey: 'task-1', evidence: 'ui://settled/audit', observeAfter: async (intent) => ({
    ...await h.after(intent), write_call_settled: true, write_outcome_audited: true, additional_write_performed: false,
  }) });
  assert.equal(audited.status, 'READY_FOR_FINAL_QA');
  assert.equal(uiWrites(h).length, 1);
});

test('claim refusal preserves its concrete status and proves no sender was invoked', async () => {
  for (const claimStatus of ['DIAGNOSE', 'STOP_NO_PROGRESS', 'NEEDS_USER_ACTION']) {
    const h = harness({ claimStatus });
    const result = await h.executor.write(h.input);
    assert.equal(result.status, 'AUDIT_PENDING');
    assert.equal(result.writes, 0);
    assert.equal(result.write_call_settled, true);
    assert.ok(result.error.includes(`(${claimStatus})`));
    assert.equal(uiWrites(h).length, 0);
    assert.equal(h.events.some(entry => entry[0] === 'observe-after'), false);
    await h.executor.write(h.input);
    assert.equal(uiWrites(h).length, 0, 'Refusal never rearms the pending ticket');
  }
});

test('postcheck gate failure does not repeat the real write', async () => {
  const h = harness({ readbackFails: true });
  assert.equal((await h.executor.write(h.input)).status, 'AUDIT_PENDING');
  assert.equal((await h.executor.write(h.input)).status, 'AUDIT_PENDING');
  assert.equal(uiWrites(h).length, 1);
});

test('a failing or timed-out UI send is uncertain, not cancelled or retried', async () => {
  const h = harness({ onSend: async () => { throw new Error('send timeout: effects unknown'); } });
  const result = await h.executor.write(h.input);
  assert.equal(result.status, 'AUDIT_PENDING');
  assert.equal(result.write_call_settled, false);
  await h.executor.write(h.input);
  assert.equal(uiWrites(h).length, 1);
  assert.equal(h.events.some((entry) => entry[0] === 'observe-after'), false);
});

test('no readback starts when the settled send consumed the time budget', async () => {
  let time = 0;
  const h = harness({ clock: () => time, timeoutMs: 100, onSend: async () => { time = 100; } });
  const result = await h.executor.write(h.input);
  assert.equal(result.status, 'AUDIT_PENDING');
  assert.equal(h.events.some((entry) => entry[0] === 'observe-after'), false);
  assert.equal(uiWrites(h).length, 1);
});

test('mismatched clipboard never clicks Paste or begins the transaction', async () => {
  const h = harness({ kind: 'sheet', onClipboard: () => 'stale previous input' });
  await assert.rejects(h.executor.write(h.input), { code: 'CLIPBOARD_MISMATCH' });
  assert.equal(uiWrites(h).length, 0);
  assert.equal(h.events.some((entry) => entry[1] === 'begin'), false);
});

test('missing menu and wrong editor selector are rejected without writes', async () => {
  for (const [kind, binding] of [['sheet', {}], ['prose', { outerEditorSelector: '[data-zone-id="inner"]' }]]) {
    const h = harness({ kind });
    await assert.rejects(h.executor.write({ ...h.input, binding }), { code: 'UNSUPPORTED_BINDING' });
    assert.equal(uiWrites(h).length, 0);
    assert.equal(h.events.some((entry) => entry[0] === 'clipboard-write'), false);
  }
});

test('semantic route permits exact Paste, never generic confirmation', async () => {
  const h = harness({ kind: 'sheet' });
  const binding = { pasteMenu: { role: 'menuitem', name: '粘贴', exact: true } };
  await h.executor.write({ ...h.input, binding,
    observeBefore: async (intent) => ({ ...await h.before(intent), ui_binding: binding }) });
  assert.equal(uiWrites(h).length, 1);
  assert.equal(uiWrites(h)[0][0], 'menu-click');
  const h2 = harness({ kind: 'sheet' });
  await assert.rejects(h2.executor.write({ ...h2.input,
    binding: { pasteMenu: { role: 'button', name: 'Confirm', exact: true } } }), { code: 'UNSUPPORTED_BINDING' });
  assert.equal(uiWrites(h2).length, 0);
});

test('pasteText lazily clicks exact visible Chinese Paste after staging and fresh menu observation', async () => {
  const h = harness({ kind: 'sheet' });
  const binding = { pasteText: { text: '粘贴', exact: true, visible: true } };
  let visible = false;
  let menuEpoch = 0;
  let writes = 0;
  const clipboardWrite = h.input.tab.clipboard.writeText;
  h.input.tab.clipboard.writeText = async (value) => {
    writes++;
    if (writes === 1) visible = false; // Simulated initial staging loses old menu.
    await clipboardWrite(value);
  };
  h.input.tab.playwright.getByText = (text, options) => {
    assert.equal(text, '粘贴');
    assert.deepEqual(options, { exact: true });
    return { filter: (filter) => {
      assert.deepEqual(filter, { visible: true });
      return { click: async (options) => {
        assert.equal(visible, true);
        assert.equal(menuEpoch, 1, 'Locator must resolve the menu reopened after staging');
        assert.equal(h.events.at(-1)[1], 'claim', 'No observer/awaited lookup intervenes after claim');
        h.events.push(['menu-click', options]);
      } };
    } };
  };
  const result = await h.executor.write({ ...h.input, binding, observeBefore: async (intent) => {
    assert.equal(writes, 1);
    visible = true;
    menuEpoch++;
    return { ...await h.before(intent), ui_binding: binding };
  } });
  assert.equal(result.status, 'READY_FOR_FINAL_QA');
  assert.equal(writes, 2, 'Keep final payload reseal');
  assert.equal(uiWrites(h).length, 1);
  assert.equal(h.events.some(e => e[0] === 'role'), false, 'No role/index fallback');
});

test('pasteText rejects broad text, visibility/exact opt-outs and extra selectors before clipboard or begin', async () => {
  for (const pasteText of [
    { text: 'Paste', exact: true, visible: true },
    { text: '确认', exact: true, visible: true },
    { text: '粘贴', exact: false, visible: true },
    { text: '粘贴', exact: true, visible: false },
    { text: '粘贴', exact: true },
    { text: '粘贴', exact: true, visible: true, selector: 'span' },
  ]) {
    const h = harness({ kind: 'sheet' });
    await assert.rejects(h.executor.write({ ...h.input, binding: { pasteText } }), { code: 'UNSUPPORTED_BINDING' });
    assert.equal(uiWrites(h).length, 0);
    assert.equal(h.events.some(e => e[0] === 'clipboard-write' || e[1] === 'begin'), false);
  }
});

test('pasteText missing visibility capability fails before staging without alternate route', async () => {
  const h = harness({ kind: 'sheet' });
  h.input.tab.playwright.getByText = () => ({ click: async () => { throw new Error('must not use unfiltered text'); } });
  await assert.rejects(h.executor.write({ ...h.input,
    binding: { pasteText: { text: '粘贴', exact: true, visible: true } } }), { code: 'UNSUPPORTED_BINDING' });
  assert.equal(h.events.some(e => e[0] === 'clipboard-write'), false);
});

test('pasteText cannot replay if final reseal removes the freshly observed menu', async () => {
  const h = harness({ kind: 'sheet' });
  const binding = { pasteText: { text: '粘贴', exact: true, visible: true } };
  let visible = false;
  let attempts = 0;
  const clipboardWrite = h.input.tab.clipboard.writeText;
  h.input.tab.clipboard.writeText = async value => { visible = false; await clipboardWrite(value); };
  h.input.tab.playwright.getByText = () => ({ filter: () => ({ click: async () => {
    attempts++;
    if (!visible) throw new Error('fresh exact visible Paste menu is absent after final seal');
    h.events.push(['menu-click']);
  } }) });
  const input = { ...h.input, binding, observeBefore: async intent => {
    visible = true;
    return { ...await h.before(intent), ui_binding: binding };
  } };
  const result = await h.executor.write(input);
  assert.equal(result.status, 'AUDIT_PENDING');
  assert.match(result.error, /absent after final seal/);
  assert.equal(attempts, 1);
  assert.equal(uiWrites(h).length, 0);
  assert.equal((await h.executor.write(input)).status, 'AUDIT_PENDING');
  assert.equal(attempts, 1, 'Never retry click or reopen menu after a consumed claim');
});

test('observations cannot substitute expected fields or an ungrounded binding', async () => {
  const h = harness();
  await assert.rejects(h.executor.write({ ...h.input,
    observeBefore: async (intent) => ({ ...await h.before(intent), replacement_text: 'injected' }) }), { code: 'EXPECTED_OVERRIDE' });
  assert.equal(uiWrites(h).length, 0);
  await assert.rejects(h.executor.write({ ...h.input,
    observeBefore: async (intent) => ({ ...await h.before(intent), ui_binding_ref: '' }) }), { code: 'UNGROUNDED_BINDING' });
});

test('changed source payload at claim cannot be sent through an earlier binding', async () => {
  const h = harness({ claimPayload: 'replacement not staged' });
  const result = await h.executor.write(h.input);
  assert.equal(result.status, 'AUDIT_PENDING');
  assert.equal(uiWrites(h).length, 0);
});

test('immutable captured controls cannot be replaced by an observer', async () => {
  const h = harness({ kind: 'sheet' });
  await h.executor.write({ ...h.input, observeBefore: async (intent) => {
    h.input.tab.click = () => { throw new Error('replacement called'); };
    return h.before(intent);
  } });
  assert.deepEqual(uiWrites(h), [['click', 7]]);
});

test('readSlice checkpoints each item and yields before the next estimated item exceeds half timeout', async () => {
  let time = 0;
  const h = harness({ clock: () => time, timeoutMs: 100 });
  const order = [];
  const result = await h.executor.readSlice({ items: [1, 2, 3, 4],
    readOne: async (item) => { order.push(`read:${item}`); time += 18; return { visible: item }; },
    checkpoint: async (entry) => { order.push(`save:${entry.item}`); time += 2; return { durable: true, reference: `file://checkpoint/${entry.item}` }; },
  });
  assert.equal(result.status, 'YIELD_READ_SLICE');
  assert.equal(result.completed_count, 2);
  assert.equal(result.remaining_count, 2);
  assert.equal(result.elapsed_ms, 40);
  assert.deepEqual(order, ['read:1', 'save:1', 'read:2', 'save:2']);
});

test('no checkpoint capability means exactly one item per readSlice', async () => {
  const h = harness();
  let calls = 0;
  const result = await h.executor.readSlice({ items: [1, 2, 3], readOne: async (item) => { calls += 1; return item; } });
  assert.equal(calls, 1);
  assert.equal(result.durable, false);
  assert.equal(result.remaining_count, 2);
});

test('failed checkpoint acknowledgement stops before the next item', async () => {
  const h = harness();
  let calls = 0;
  await assert.rejects(h.executor.readSlice({ items: [1, 2], readOne: async (item) => { calls += 1; return item; },
    checkpoint: async () => ({ durable: false }) }), { code: 'CHECKPOINT_NOT_DURABLE' });
  assert.equal(calls, 1);
});

test('overlapping write is rejected without pretending the in-flight send was cancelled', async () => {
  let release;
  let entered;
  const inSend = new Promise((resolve) => { entered = resolve; });
  const waiting = new Promise((resolve) => { release = resolve; });
  const h = harness({ onSend: async () => { entered(); await waiting; } });
  const first = h.executor.write(h.input);
  await inSend;
  await assert.rejects(h.executor.write(h.input), { code: 'EXECUTOR_BUSY' });
  release();
  await first;
  assert.equal(uiWrites(h).length, 1);
});
