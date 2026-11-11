/**
 * Narrow, one-shot CUA adapter for an already acquired weekly-report tab.
 *
 * This module never acquires a browser, selects a target, confirms a dialog,
 * retries a write, or declares VERIFIED. Observers must use current real UI
 * evidence; passing an expectation back as an observation is not verification.
 * See references/write-primitives.md and references/execution-batch.md.
 *
 * observeBefore(frozenIntent) returns the queue observation plus:
 *   ui_binding: the freshly observed binding, ui_binding_ref: actual UI ref.
 * Binding is either {outerEditorSelector:'[data-content-editable-root="true"]'},
 * {pasteIndex:<fresh visible Paste index>},
 * {pasteMenu:{role:'menuitem',name:'粘贴'|'Paste',exact:true}}, or
 * {pasteText:{text:'粘贴',exact:true,visible:true}} for the observed roleless menu.
 * Adapter-only binding fields are never merged into the frozen intent.
 * Sheet clipboard is rechecked after the observer, then reset/read back before
 * the synchronous begin -> claim -> send boundary. CUA provides no atomic
 * clipboard-and-Paste primitive: unrelated external clipboard writers can
 * still race the last read and Paste consumption. Use one clipboard controller;
 * this adapter does not claim process-wide clipboard exclusion.
 *
 * An injected bridge is synchronous and test-only. It receives a frozen
 * {command,args,observation,statePath,continuationPath} and returns runtime JSON.
 */
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { performance } from 'node:perf_hooks';
import { isDeepStrictEqual } from 'node:util';
import { captureWeeklyScreenshot } from './weekly_safe_screenshot.mjs';

const RUNTIME = fileURLToPath(new URL('./weekly_execution_runtime.py', import.meta.url));
const OUTER_EDITOR = '[data-content-editable-root="true"]';
const FORBIDDEN_OBSERVATION = new Set([
  'intent', 'runtime_intent', 'action', 'payload', 'scope', 'source_file',
  'payload_pointer', 'recipe_id', 'replacement_text', 'transport',
]);

export class WeeklyExecutorError extends Error {
  constructor(code, message) {
    super(message);
    this.name = 'WeeklyExecutorError';
    this.code = code;
  }
}

function requireThat(condition, code, message) {
  if (!condition) throw new WeeklyExecutorError(code, message);
}

function nonblank(value) {
  return typeof value === 'string' && value.trim().length > 0;
}

function jsonCopy(value, freeze = false, ancestors = new Set()) {
  // A host-injected structuredClone can create host-realm objects inside a
  // CUA VM. Normalize validated JSON into this module's realm instead; exact
  // scope/binding/claim comparisons must not depend on prototype identity.
  const valid = (condition) => requireThat(condition, 'INVALID_DATA',
    'Runtime and observation data must be plain JSON values');
  if (value === null || ['string', 'boolean'].includes(typeof value)) return value;
  if (typeof value === 'number') { valid(Number.isFinite(value)); return value; }
  valid(typeof value === 'object' && !ancestors.has(value));
  const array = Array.isArray(value);
  const prototype = Object.getPrototypeOf(value);
  const constructor = prototype && Object.getOwnPropertyDescriptor(prototype, 'constructor')?.value;
  valid(array || prototype === null || (Object.getPrototypeOf(prototype) === null &&
    typeof constructor === 'function' &&
    Function.prototype.toString.call(constructor) === Function.prototype.toString.call(Object)));
  const keys = Reflect.ownKeys(value);
  valid(keys.every((key) => typeof key === 'string'));
  if (array) valid(keys.length === value.length + 1); // Dense arrays, no extra properties.
  const copy = array ? [] : {};
  ancestors.add(value);
  for (const key of array ? Array.from({ length: value.length }, (_, index) => String(index)) : keys) {
    const descriptor = Object.getOwnPropertyDescriptor(value, key);
    // Do not invoke accessors/toJSON, discard undefined, or coerce non-JSON data.
    valid(descriptor?.enumerable === true && Object.hasOwn(descriptor, 'value'));
    Object.defineProperty(copy, key, { value: jsonCopy(descriptor.value, freeze, ancestors),
      enumerable: true, configurable: true, writable: true });
  }
  ancestors.delete(value);
  return freeze ? Object.freeze(copy) : copy;
}

function frozenCopy(value) { return jsonCopy(value, true); }

function canonicalJson(value) {
  if (Array.isArray(value)) return `[${value.map(canonicalJson).join(',')}]`;
  if (value && typeof value === 'object') return `{${Object.keys(value).sort()
    .map(key => `${JSON.stringify(key)}:${canonicalJson(value[key])}`).join(',')}}`;
  return JSON.stringify(value);
}

function fingerprint(value) {
  return createHash('sha256').update(canonicalJson(value)).digest('hex');
}

function documentUrl(value) {
  try { const parsed = new URL(value); parsed.hash = ''; return parsed.href; }
  catch { return null; }
}

function noExpectedData(value) {
  if (!value || typeof value !== 'object') return;
  for (const [key, child] of Object.entries(value)) {
    requireThat(!key.startsWith('expected') && !['intent', 'runtime_intent', 'payload', 'replacement_text'].includes(key),
      'EXPECTED_OVERRIDE', `Readback may contain observed data only, not ${key}`);
    noExpectedData(child);
  }
}

// A batch is only a host-call envelope, not a new authorization, queue, retry,
// or multi-cell write primitive. Native cells retain their individual gates.
function writeGroup(inspected) {
  const current = inspected.current;
  const intent = effectiveIntent(current);
  validateAction(inspected.action, intent);
  requireThat(nonblank(current.route_key) && nonblank(current.stage) && nonblank(intent.scope?.url),
    'INVALID_BATCH_TARGET', 'Batch tasks need their frozen route, stage and document identity');
  requireThat(!current.bounded_repair && !current.span_refinement && !current.transport_repair && !intent.prose_style_action,
    'SINGLE_WRITE_REQUIRED', 'Reviewed recovery/refinement remains one explicitly audited task per call');
  return frozenCopy({ route: current.route_key, stage: current.stage, recipe: intent.recipe_id,
    kind: inspected.action.kind, url: intent.scope.url, period: current.verified_target?.period ?? intent.scope.week ?? null,
    owner: current.verified_target?.owner ?? intent.scope.owner ?? null,
    component: intent.native_table_cell ? 'native-cell' : inspected.action.kind,
    table: intent.native_table_cell?.table_record ?? intent.target_table_id ?? intent.expected_native_block_id ?? null,
    sheet: intent.target_sheet ?? null, binding: current.runtime_binding ?? null });
}

function method(object, name, label) {
  requireThat(object && typeof object[name] === 'function', 'UNSUPPORTED_BINDING', `${label} is unavailable`);
  // Capture capabilities before invoking caller observers. Do not look them up
  // again after claim, when a callback could have replaced a method.
  return object[name].bind(object);
}

function effectiveIntent(current) {
  const intent = current?.runtime_intent ?? current?.intent;
  requireThat(intent && typeof intent === 'object', 'INVALID_RUNTIME', 'Runtime omitted the frozen intent');
  return frozenCopy(intent);
}

function checkCurrent(result, taskKey) {
  requireThat(nonblank(taskKey), 'INVALID_TASK', 'taskKey must be nonblank');
  requireThat(result.current?.task_key === taskKey, 'TASK_MISMATCH', 'The requested task is not the current runtime task; no write is allowed');
  const intent = effectiveIntent(result.current);
  requireThat(intent.task_key === taskKey, 'TASK_MISMATCH', 'Frozen intent does not match the current task');
  return intent;
}

function validateAction(action, intent) {
  if (action?.kind === 'prose_style') {
    const style = intent.prose_style_action;
    requireThat(intent.recipe_id === 'prose_inline_v1' && style &&
      isDeepStrictEqual(action, { kind: 'prose_style', ...style }) &&
      Object.keys(style).sort().join(',') === 'attribute,from,key,to' &&
      style.key === 'Meta+b' && style.attribute === 'bold' &&
      typeof style.from === 'boolean' && style.to === !style.from,
    'UNSUPPORTED_ACTION', 'Style-only dispatch must be the exact sealed single bold toggle');
    return;
  }
  requireThat(!intent.prose_style_action, 'UNSUPPORTED_ACTION', 'Style-only recovery cannot send text');
  requireThat(action && ['prose', 'sheet'].includes(action.kind) && typeof action.payload === 'string',
    'UNSUPPORTED_ACTION', 'Only runtime-owned prose or sheet payloads are supported');
  requireThat((action.kind === 'prose' && intent.recipe_id === 'prose_inline_v1') ||
    (action.kind === 'sheet' && intent.recipe_id === 'sheet_values_v1'),
  'UNSUPPORTED_ACTION', 'Action kind and frozen recipe do not match');
}

function bindControls(tab, binding, kind) {
  requireThat(binding && typeof binding === 'object' && !Array.isArray(binding),
    'UNSUPPORTED_BINDING', 'A concrete, freshly grounded UI binding is required');
  if (kind === 'prose' || kind === 'prose_style') {
    requireThat(Object.keys(binding).length === 1 && binding.outerEditorSelector === OUTER_EDITOR,
      'UNSUPPORTED_BINDING', 'Prose must use exactly the supported outer editor root');
    const locator = method(tab?.playwright, 'locator', 'tab.playwright.locator')(OUTER_EDITOR);
    if (kind === 'prose_style') {
      const press = method(locator, 'press', 'outer editor press');
      return Object.freeze({ send: (_payload, remainingMs) => press('Meta+b', { timeoutMs: remainingMs }) });
    }
    const type = method(locator, 'type', 'outer editor type');
    return Object.freeze({ send: (payload, remainingMs) => type(payload, { timeoutMs: remainingMs }) });
  }
  requireThat(Object.keys(binding).length === 1, 'UNSUPPORTED_BINDING', 'Sheet binding must select exactly one Paste route');
  let paste;
  if (Object.hasOwn(binding, 'pasteIndex')) {
    requireThat(Number.isSafeInteger(binding.pasteIndex) && binding.pasteIndex >= 0,
      'UNSUPPORTED_BINDING', 'Paste index must come from the current visible UI');
    const click = method(tab, 'click', 'tab.click');
    paste = () => click(binding.pasteIndex);
  } else if (Object.hasOwn(binding, 'pasteText')) {
    const text = binding.pasteText;
    requireThat(text && Object.keys(text).sort().join(',') === 'exact,text,visible' &&
      text.text === '粘贴' && text.exact === true && text.visible === true,
    'UNSUPPORTED_BINDING', 'Roleless Paste requires exactly the visible exact Chinese Paste text; arbitrary text/selectors are forbidden');
    // Capture supported capabilities now; the locator itself is lazy and
    // resolves the current visible node at click time, after clipboard staging
    // and the observer's fresh menu check. Never capture an old visible index.
    const locator = method(tab?.playwright, 'getByText', 'tab.playwright.getByText')('粘贴', { exact: true });
    const visible = method(locator, 'filter', 'Paste text visibility filter')({ visible: true });
    const click = method(visible, 'click', 'visible exact Paste text click');
    paste = (remainingMs) => click({ timeoutMs: remainingMs });
  } else {
    const menu = binding.pasteMenu;
    requireThat(menu && Object.keys(menu).sort().join(',') === 'exact,name,role' && menu.role === 'menuitem' &&
      ['粘贴', 'Paste'].includes(menu.name) && menu.exact === true,
    'UNSUPPORTED_BINDING', 'A supported exact Paste menu item is required; generic confirmation is forbidden');
    const locator = method(tab?.playwright, 'getByRole', 'tab.playwright.getByRole')(
      'menuitem', { name: menu.name, exact: true });
    const click = method(locator, 'click', 'Paste menu click');
    paste = (remainingMs) => click({ timeoutMs: remainingMs });
  }
  const writeText = method(tab?.clipboard, 'writeText', 'tab.clipboard.writeText');
  const readText = method(tab?.clipboard, 'readText', 'tab.clipboard.readText');
  let sealedPayload = null;
  return Object.freeze({
    writeText, readText,
    seal: async (payload) => {
      sealedPayload = null;
      await writeText(payload);
      const actual = await readText();
      requireThat(actual === payload, 'CLIPBOARD_MISMATCH', 'Final session clipboard readback differs from the frozen payload; no Paste was sent');
      sealedPayload = payload;
      return actual;
    },
    send: (payload, remainingMs) => {
      requireThat(sealedPayload !== null && payload === sealedPayload,
        'UNSEALED_PAYLOAD', 'Claimed sheet payload has not been freshly sealed; no Paste was sent');
      // Consume the local seal synchronously. No further clipboard calls,
      // observers, or await boundaries may separate claim from the real click.
      sealedPayload = null;
      return paste(remainingMs);
    },
  });
}

function observationOnly(raw, taskKey, intent, binding = null) {
  requireThat(raw && typeof raw === 'object' && !Array.isArray(raw), 'INVALID_OBSERVATION', 'Observer must return an actual observation object');
  const result = jsonCopy(raw);
  requireThat(result.task_key === taskKey, 'TASK_MISMATCH', 'Fresh observation task does not match the frozen task');
  requireThat(isDeepStrictEqual(result.observed_scope, intent.scope), 'SCOPE_MISMATCH', 'Fresh observation does not match the exact frozen scope');
  if (binding) {
    requireThat(nonblank(result.ui_binding_ref) && isDeepStrictEqual(result.ui_binding, binding),
      'UNGROUNDED_BINDING', 'Current UI evidence must ground the exact outer editor or visible Paste binding');
  }
  delete result.ui_binding;
  delete result.ui_binding_ref;
  for (const key of Object.keys(result)) {
    requireThat(!key.startsWith('expected') && !FORBIDDEN_OBSERVATION.has(key),
      'EXPECTED_OVERRIDE', `Observation cannot override frozen field ${key}`);
  }
  return frozenCopy(result);
}

function freshPasteControl(resolved, intent) {
  requireThat(resolved && Object.keys(resolved).sort().join(',') === 'observed_paste_control,ui_binding,ui_binding_ref',
    'UNGROUNDED_BINDING', 'Resolver must return only fresh Paste binding and actual menu/selection evidence');
  const control = resolved.observed_paste_control;
  const keys = 'control_id,evidence_ref,index,observed_scope,rect,role,target_range,target_table_id,task_key,text,unique_count';
  requireThat(control && Object.keys(control).sort().join(',') === keys &&
    control.control_id === 'sheet-context-menu-paste' && control.role === 'menuitem' &&
    ['粘贴⌘+V', 'Paste⌘+V'].includes(String(control.text).replaceAll(' ', '')) &&
    Number.isSafeInteger(control.index) && control.index >= 0 && control.unique_count === 1 &&
    control.task_key === intent.task_key && isDeepStrictEqual(control.observed_scope, intent.scope) &&
    control.target_table_id === (intent.target_table_id ?? intent.target_sheet ?? intent.scope.sheet) && control.target_range === intent.target_range &&
    nonblank(control.evidence_ref) && nonblank(resolved.ui_binding_ref) &&
    isDeepStrictEqual(resolved.ui_binding, { pasteIndex: control.index }),
  'UNGROUNDED_BINDING', 'Fresh unique native Paste item must bind this exact task, table and selection');
  requireThat(control.rect && Object.keys(control.rect).sort().join(',') === 'height,width,x,y' &&
    Object.values(control.rect).every(Number.isFinite) && control.rect.width > 0 && control.rect.height > 0,
  'UNGROUNDED_BINDING', 'Fresh Paste needs its visible native item rectangle');
  return frozenCopy(resolved);
}

// Session identities are validated separately from field values. A retained
// JS closure must not send through a pre-crash tab while observing a new one.
async function currentSession(tab, inspected, observedBinding) {
  const recoveredTask = inspected.current?.runtime_locator != null;
  const expected = recoveredTask ? (inspected.current?.runtime_binding ?? null) : null;
  requireThat(!recoveredTask || (expected !== null && isDeepStrictEqual(expected, inspected.runtime?.binding)),
    'INVALID_RUNTIME', 'Recovered task locator must have its matching persisted binding epoch');
  if (expected === null) {
    requireThat(observedBinding === undefined || observedBinding === null,
      'SESSION_NOT_REGISTERED', 'Register the recovered session with runtime rebind before using it');
    return Object.freeze({ tab, binding: null, locator: null });
  }
  const actual = frozenCopy(observedBinding);
  requireThat(isDeepStrictEqual(actual, expected), 'STALE_SESSION',
    'The supplied browser session does not match the current persisted binding epoch');
  requireThat(String(tab?.id) === actual.tab_id, 'STALE_TAB',
    'The supplied tab handle is not the recovered tab');
  const url = await method(tab, 'url', 'tab.url')();
  const withoutFragment = (value) => {
    try { const parsed = new URL(value); parsed.hash = ''; return parsed.href; }
    catch { return null; }
  };
  requireThat(withoutFragment(url) !== null &&
    withoutFragment(url) === withoutFragment(actual.document_url), 'WRONG_DOCUMENT',
  'The recovered tab currently displays a different document');
  const locator = frozenCopy(inspected.current.runtime_locator);
  return Object.freeze({ tab, binding: actual, locator });
}

function sessionObservation(raw, context) {
  if (context.binding !== null) {
    requireThat(raw && isDeepStrictEqual(jsonCopy(raw.observed_binding), context.binding) &&
      nonblank(raw.binding_result_ref) &&
      isDeepStrictEqual(jsonCopy(raw.observed_locator), context.locator) &&
      nonblank(raw.locator_result_ref), 'STALE_SESSION_OBSERVATION',
    'The fresh UI observation must identify the current binding, stable locator and their evidence');
  }
  return raw;
}

/** Create an executor for one existing state and one file-bound continuation. */
export function createWeeklyExecutor({ statePath, continuationPath, python = 'python3', timeoutMs = 30000,
  executionProfilePath, executionProfileSha256, bridge, now = () => performance.now() } = {}) {
  requireThat(nonblank(statePath) && nonblank(continuationPath), 'INVALID_CONFIG', 'statePath and continuationPath are required');
  requireThat(nonblank(python) && Number.isFinite(timeoutMs) && timeoutMs > 0 && typeof now === 'function',
    'INVALID_CONFIG', 'Invalid Python executable, timeout, or clock');
  requireThat(bridge === undefined || typeof bridge === 'function', 'INVALID_CONFIG', 'bridge must be a synchronous test function');

  const invoke = bridge ?? ((request) => {
    let executionEnv;
    if (executionProfilePath !== undefined) {
      requireThat(nonblank(executionProfilePath) && /^[a-f0-9]{64}$/.test(executionProfileSha256 ?? ''),
        'INVALID_EXECUTION_PROFILE', 'Require explicit execution profile and frozen hash');
      requireThat(createHash('sha256').update(readFileSync(executionProfilePath)).digest('hex') === executionProfileSha256,
        'CHANGED_EXECUTION_PROFILE', 'Execution profile changed; no dispatch');
      executionEnv = { ...process.env, WEEKLY_EXECUTION_PROFILE: executionProfilePath,
        WEEKLY_EXECUTION_PROFILE_SHA256: executionProfileSha256 };
    }
    const argv = [RUNTIME, '--state', statePath, '--continuation', continuationPath,
      request.command, ...request.args];
    try {
      return JSON.parse(execFileSync(python, argv, {
        encoding: 'utf8', input: request.observation === null ? undefined : JSON.stringify(request.observation),
        timeout: timeoutMs, maxBuffer: 4 * 1024 * 1024,
        ...(executionEnv ? { env: executionEnv } : {}),
        // No shell, stdin commands, browser acquisition, or fallback process.
      }));
    } catch (error) {
      // A rejected local gate is a structured stop, not a browser fault.
      // Preserve it instead of manufacturing an ambiguous-write incident.
      if (error.stdout) {
        try {
          const rejected = JSON.parse(String(error.stdout));
          if (rejected.status === 'BLOCKED') return rejected;
        } catch { /* Transport/parse failures remain failures below. */ }
      }
      throw new WeeklyExecutorError('RUNTIME_FAILURE', `Runtime command ${request.command} failed: ${error.message}`);
    }
  });
  function runtime(command, args = [], observation = null) {
    const result = invoke(frozenCopy({ command, args, observation, statePath, continuationPath }));
    requireThat(!result || typeof result.then !== 'function', 'INVALID_BRIDGE', 'Runtime bridge must be synchronous');
    requireThat(result && typeof result === 'object' && nonblank(result.status), 'INVALID_RUNTIME', 'Runtime returned no status');
    requireThat(result.status !== 'VERIFIED', 'INVALID_RUNTIME', 'Executor cannot declare whole-week verification');
    return frozenCopy(result);
  }

  let active = false;
  async function exclusive(operation) {
    requireThat(!active, 'EXECUTOR_BUSY', 'This executor already has an in-flight operation; do not overlap control');
    active = true;
    try { return await operation(); } finally { active = false; }
  }
  function incident(reason, evidence) {
    try { return runtime('incident', ['--reason', reason, '--evidence', evidence]); }
    catch (error) {
      // Begin/claim has already persisted pending. Failure to append an incident
      // must never authorize replay or be reported as an audited/cancelled call.
      return frozenCopy({ status: 'AUDIT_PENDING', incident_recorded: false, error: error.message });
    }
  }

  async function writeOne({ tab, taskKey, binding, resolveBinding, observedBinding, observeBefore, observeAfter } = {},
    started = now(), inspected = runtime('inspect')) {
      // Reserve half the host invocation for returned observations and recovery.
      // This is not cancellation of a host call that ignores its own timeout.
      const remaining = () => Math.max(0, Math.floor(timeoutMs / 2 - (now() - started)));
      if (inspected.status !== 'NEXT_TASK') return inspected;
      const intent = checkCurrent(inspected, taskKey);
      validateAction(inspected.action, intent);
      const context = await currentSession(tab, inspected, observedBinding);
      requireThat(typeof observeBefore === 'function' && typeof observeAfter === 'function',
        'INVALID_OBSERVER', 'Fresh before and after observers are required');
      const dynamic = typeof resolveBinding === 'function';
      requireThat(!dynamic || (binding === undefined && inspected.action.kind === 'sheet'),
        'UNSUPPORTED_BINDING', 'Fresh resolver is sheet-only and cannot be combined with a cached binding');
      requireThat(!inspected.current.transport_repair || dynamic,
        'UNSUPPORTED_BINDING', 'Reviewed transport repair requires a fresh native indexed resolver, never old Paste text');
      // Capture capabilities before either observer; only the index is resolved later.
      const captured = dynamic ? { click: method(tab, 'click', 'tab.click'), clipboard: {
        writeText: method(tab?.clipboard, 'writeText', 'tab.clipboard.writeText'),
        readText: method(tab?.clipboard, 'readText', 'tab.clipboard.readText') } } : null;
      let stableBinding = dynamic ? null : frozenCopy(binding);
      let controls = dynamic ? captured.clipboard : bindControls(tab, stableBinding, inspected.action.kind);
      let clipboard = null;
      if (inspected.action.kind === 'sheet') {
        // Clipboard staging is input preparation, never output verification.
        await controls.writeText(inspected.action.payload);
        clipboard = await controls.readText();
        requireThat(clipboard === inspected.action.payload, 'CLIPBOARD_MISMATCH', 'Session clipboard differs from the frozen payload; no Paste was sent');
      }
      // For sheets, this is deliberately after clipboard staging. It must
      // observe the still-visible menu and current target together.
      let rawBefore = sessionObservation(await observeBefore(intent, context), context);
      if (dynamic) {
        const resolved = freshPasteControl(frozenCopy(await resolveBinding(intent, context)), intent);
        stableBinding = resolved.ui_binding;
        controls = bindControls(captured, stableBinding, 'sheet');
        rawBefore = { ...rawBefore, ...resolved };
      }
      let before = observationOnly(rawBefore, taskKey, intent, stableBinding);
      if (inspected.action.kind === 'sheet') {
        // The awaited observer can yield long enough for another clipboard
        // writer to intervene. Never reuse the pre-observer cached readback or
        // silently accept an observed change merely because it can be reset.
        clipboard = await controls.readText();
        requireThat(clipboard === inspected.action.payload, 'CLIPBOARD_MISMATCH', 'Session clipboard changed during target observation; no Paste was sent');
        requireThat(!Object.hasOwn(before, 'clipboard_text') || before.clipboard_text === clipboard,
          'CLIPBOARD_MISMATCH', 'Observer clipboard and actual session clipboard disagree');
        // Re-establish the exact file-bound bytes at the last asynchronous
        // preparation boundary. These clipboard-only calls do not move the
        // freshly observed target/menu. After this read, begin and claim are
        // synchronous and no caller observer runs before the click.
        clipboard = await controls.seal(inspected.action.payload);
        before = frozenCopy({ ...before, clipboard_text: clipboard });
      }
      if (remaining() <= 0) return frozenCopy({ status: 'YIELD_BEFORE_WRITE', task_key: taskKey, writes: 0 });

      let ticket = null;
      let beginAttempted = false;
      let dispatched = false;
      let settled = false;
      try {
        beginAttempted = true;
        const prepared = runtime('begin', ['--observation', '-'], before);
        if (prepared.status !== 'PREPARED') return prepared;
        requireThat(nonblank(prepared.ticket), 'INVALID_RUNTIME', 'Prepared write omitted its one-shot ticket');
        ticket = prepared.ticket;
        if (remaining() <= 0) {
          incident('Prepared write reached its time budget before dispatch; no UI send', `adapter:${ticket}:before-dispatch`);
          return frozenCopy({ status: 'AUDIT_PENDING', task_key: taskKey, ticket, writes: 0, write_call_settled: true });
        }
        const claimed = runtime('claim', ['--ticket', ticket,
          ...(before.observed_paste_control ? ['--paste-control', JSON.stringify(before.observed_paste_control)] : []),
          ...(context.binding ? ['--binding', '-'] : [])], context.binding);
        requireThat(claimed.status === 'DISPATCH_ONCE', 'DISPATCH_REJECTED',
          `Runtime did not authorize one dispatch (${claimed.status ?? 'MISSING_STATUS'})`);
        const claimedIntent = checkCurrent(claimed, taskKey);
        requireThat(isDeepStrictEqual(claimedIntent, intent), 'TASK_CHANGED', 'Frozen task changed before dispatch');
        validateAction(claimed.action, claimedIntent);
        requireThat(isDeepStrictEqual(claimed.action, inspected.action), 'PAYLOAD_CHANGED', 'Claimed payload differs from the inspected and staged source');
        const sendTimeout = remaining();
        requireThat(sendTimeout > 0, 'BUDGET_EXHAUSTED', 'Time budget expired before UI send');
        // No await/callback/second lookup between claim and the real send.
        // The payload is taken only from the consumed runtime ticket.
        dispatched = true;
        await controls.send(claimed.action.payload, sendTimeout);
        settled = true;
        if (remaining() <= 0) {
          incident('Write call returned but readback was deferred by elapsed time budget', `adapter:${ticket}:readback-deferred`);
          return frozenCopy({ status: 'AUDIT_PENDING', task_key: taskKey, ticket, writes: 1, write_call_settled: true });
        }
        const after = observationOnly(sessionObservation(await observeAfter(intent, context), context), taskKey, intent);
        const recorded = runtime('record', ['--observation', '-'], after);
        return frozenCopy({ ...recorded, task_key: taskKey, writes: 1,
          observed_result_ref: after.observed_result_ref ?? null,
          value_writes: claimed.action.kind === 'prose_style' ? 0 : 1,
          format_writes: claimed.action.kind === 'prose_style' ? 1 : 0 });
      } catch (error) {
        if (!beginAttempted) throw error;
        // A lost begin response can leave a durable pending action without a
        // locally known ticket. Preserve it as uncertain and inspect on resume.
        const logged = incident(error.message, `adapter:${ticket ?? taskKey}:${dispatched ? 'after-dispatch' : 'before-dispatch'}`);
        return frozenCopy({ status: 'AUDIT_PENDING', task_key: taskKey, ticket,
          writes: dispatched ? 1 : 0, write_call_settled: settled || !dispatched,
          error: error.message, incident_recorded: logged.incident_recorded !== false });
      }
  }

  async function write(options) {
    return exclusive(() => writeOne(options));
  }

  /** Sequentially send at most three compatible current queue tasks. Observers
   * still select/read each actual target; no stale task list is accepted. */
  async function writeBatch({ tab, binding, resolveBinding, observedBinding, observeBefore, observeAfter,
    maxItems = 3, estimatedItemMs = 5000 } = {}) {
    return exclusive(async () => {
      requireThat(Number.isSafeInteger(maxItems) && maxItems >= 1 && maxItems <= 3 &&
        Number.isFinite(estimatedItemMs) && estimatedItemMs > 0,
      'INVALID_WRITE_BATCH', 'Write batches allow 1-3 items and a positive initial duration estimate');
      // A visible index becomes stale across tasks. Use the current exact menu
      // locator route, or retain the single-write API for indexed controls.
      requireThat((typeof resolveBinding === 'function' && binding === undefined) ||
        (binding && !Object.hasOwn(binding, 'pasteIndex') && resolveBinding === undefined), 'SINGLE_WRITE_REQUIRED',
        'A fresh indexed Paste control is single-task only; batch with an exact supported menu locator');
      const stableBinding = binding === undefined ? undefined : frozenCopy(binding);
      const stableSession = observedBinding == null ? observedBinding : frozenCopy(observedBinding);
      const tabId = String(tab?.id ?? '');
      requireThat(nonblank(tabId), 'INVALID_BATCH_TARGET', 'Batch requires the one retained tab identity');
      const started = now(), budgetMs = timeoutMs / 2;
      const results = [], seen = new Set();
      let group = null, estimateMs = estimatedItemMs;
      const summary = (status, extra = {}) => frozenCopy({ status, completed_count: results.length,
        state_path: statePath, runtime_path: `${statePath}.runtime.json`,
        task_keys: results.map(result => result.task_key), writes: results.reduce((sum, result) => sum + result.writes, 0),
        results, elapsed_ms: now() - started, budget_ms: budgetMs, ...extra });
      while (true) {
        // inspect is the durable queue's only source of next work. Never derive
        // it from the caller, the prior result, or the number of completed items.
        const inspected = runtime('inspect');
        if (inspected.status !== 'NEXT_TASK') return summary(inspected.status);
        const taskKey = inspected.current?.task_key;
        requireThat(nonblank(taskKey) && !seen.has(taskKey), 'TASK_REPLAY_REFUSED',
          'Runtime returned an already completed batch task; stop without replay');
        const nextGroup = writeGroup(inspected);
        if (group !== null && !isDeepStrictEqual(nextGroup, group)) {
          return summary('WRITE_BATCH_BOUNDARY', { next_task_key: taskKey, reason: 'route_target_or_binding_changed' });
        }
        group ??= nextGroup;
        if (results.length >= maxItems || now() - started + estimateMs > budgetMs) {
          return summary('YIELD_WRITE_BATCH', { next_task_key: taskKey });
        }
        requireThat(String(tab?.id) === tabId, 'STALE_TAB', 'The batch tab handle identity changed');
        const actualUrl = await method(tab, 'url', 'tab.url')();
        requireThat(documentUrl(actualUrl) !== null && documentUrl(actualUrl) === documentUrl(group.url),
          'WRONG_DOCUMENT', 'The retained batch tab no longer displays the frozen document');
        const itemStarted = now();
        const result = await writeOne({ tab, taskKey, binding: stableBinding, resolveBinding, observedBinding: stableSession,
          observeBefore, observeAfter }, started, inspected);
        // Only record's positive DONE result advances. Unknown responses, a
        // yielded preflight, or ambiguous sends never trigger the next item.
        if (result.status !== 'DONE' || result.writes !== 1 || result.task_key !== taskKey) {
          return summary('WRITE_BATCH_STOPPED', { stopped_task_key: taskKey, stop_result: result });
        }
        seen.add(taskKey);
        results.push(frozenCopy({ task_key: taskKey, status: 'DONE', writes: result.writes,
          value_writes: result.value_writes, format_writes: result.format_writes,
          observed_result_ref: result.observed_result_ref }));
        estimateMs = Math.max(estimateMs, Math.ceil((now() - itemStarted) * 1.25), 1);
      }
    });
  }

  async function audit({ tab, taskKey, observedBinding, observeAfter, evidence } = {}) {
    return exclusive(async () => {
      const inspected = runtime('inspect');
      if (inspected.status !== 'AUDIT_PENDING' && !(inspected.status === 'BLOCKED' && inspected.runtime?.ticket)) return inspected;
      const intent = checkCurrent(inspected, taskKey);
      const context = await currentSession(tab, inspected, observedBinding);
      requireThat(typeof observeAfter === 'function' && nonblank(evidence), 'INVALID_AUDIT', 'Audit needs fresh actual readback and settlement evidence');
      const ticket = inspected.runtime?.ticket;
      requireThat(nonblank(ticket), 'INVALID_AUDIT', 'Runtime omitted pending ticket; no write or reset is permitted');
      // Audit is read-only. The evidence and observer must establish that any
      // previously in-flight call actually settled, not merely timed out.
      const after = observationOnly(sessionObservation(await observeAfter(intent, context), context), taskKey, intent);
      requireThat(after.write_call_settled === true && after.write_outcome_audited === true &&
        after.additional_write_performed === false,
      'UNSETTLED_AUDIT', 'Fresh audit must establish settled call, audited outcome, and no additional write');
      const audited = runtime('audit', ['--ticket', ticket, '--evidence', evidence, '--settled']);
      if (audited.status !== 'AUDITED_NOT_RETRY_AUTHORIZED') return audited;
      const queueObservation = jsonCopy(after);
      if (inspected.current.queue_status !== 'failed') {
        // Pending queue actions do not accept failed-reobservation metadata.
        // These assertions have already gated runtime.audit above.
        for (const key of ['write_call_settled', 'write_outcome_audited', 'additional_write_performed',
          'reobservation_of_failure_evidence', 'reobservation_audit_ref']) delete queueObservation[key];
      }
      return runtime('record', ['--observation', '-'], queueObservation);
    });
  }

  async function readSlice({ items, readOne, checkpoint } = {}) {
    return exclusive(async () => {
      requireThat(Array.isArray(items) && typeof readOne === 'function' &&
        (checkpoint === undefined || typeof checkpoint === 'function'),
      'INVALID_READ_SLICE', 'readSlice requires items and a read callback');
      const stableItems = frozenCopy(items);
      const started = now();
      const budgetMs = timeoutMs / 2;
      const results = [];
      let estimateMs = 1;
      for (let index = 0; index < stableItems.length; index += 1) {
        const elapsed = now() - started;
        if (elapsed >= budgetMs || (index > 0 && elapsed + estimateMs > budgetMs)) break;
        const itemStarted = now();
        const result = frozenCopy(await readOne(stableItems[index], index));
        const entry = frozenCopy({ index, item: stableItems[index], result });
        if (checkpoint) {
          // Await a durable receipt before reading another item. A promise or
          // in-memory list alone does not preserve progress after tool timeout.
          const receipt = await checkpoint(entry);
          requireThat(receipt?.durable === true && nonblank(receipt.reference), 'CHECKPOINT_NOT_DURABLE', 'Stop: no durable per-item checkpoint receipt');
          results.push(frozenCopy({ ...entry, checkpoint_ref: receipt.reference }));
        } else {
          results.push(entry);
          break; // No intermediate persistence capability: one item per call.
        }
        estimateMs = Math.max(estimateMs, Math.ceil((now() - itemStarted) * 1.25), 1);
      }
      return frozenCopy({ status: results.length === stableItems.length ? 'READ_SLICE_DONE' : 'YIELD_READ_SLICE',
        results, completed_count: results.length, remaining_count: stableItems.length - results.length,
        elapsed_ms: now() - started, budget_ms: budgetMs, durable: Boolean(checkpoint) });
    });
  }

  /** Observed-only saved/reloaded readback with bounded work and durable prefix
   * resume. `plan.items` contains locators/cell counts, NEVER expected values.
   * `checkpoint(snapshot, {serialized, sha256})` must persist those exact bytes
   * and return {durable:true, reference, sha256:<hash read back from storage>}.
   * Resume supplies {snapshot, reference, sha256} loaded from that receipt.
   * A reload/rebind/revision change requires a new plan and a full new readback;
   * do not relabel the old prefix with the new identity. No UI APIs are invented:
   * callbacks use the retained tab and its currently documented read methods.
   */
  async function readBatch({ tab, plan, observeIdentity, readOne, checkpoint, resume = null,
    maxItems = 24, maxCells = 128, estimatedItemMs = 1000 } = {}) {
    return exclusive(async () => {
      requireThat(typeof observeIdentity === 'function' && typeof readOne === 'function' &&
        typeof checkpoint === 'function', 'INVALID_READ_BATCH', 'Fresh identity/read callbacks and durable checkpoint capability are required');
      requireThat(Number.isSafeInteger(maxItems) && maxItems >= 1 && maxItems <= 24 &&
        Number.isSafeInteger(maxCells) && maxCells >= 1 && maxCells <= 128 &&
        Number.isFinite(estimatedItemMs) && estimatedItemMs > 0,
      'INVALID_READ_BATCH', 'Read chunks are limited to 24 items / 128 cells with a positive duration estimate');
      const frozenPlan = frozenCopy(plan);
      requireThat(frozenPlan.schema === 'weekly-readback-plan.v1' && nonblank(frozenPlan.run_id) &&
        nonblank(frozenPlan.artifact_revision) && nonblank(frozenPlan.target?.url) &&
        nonblank(frozenPlan.target?.owner) && nonblank(frozenPlan.target?.period) &&
        Number.isSafeInteger(frozenPlan.binding?.epoch) && frozenPlan.binding.epoch >= 0 &&
        nonblank(frozenPlan.binding?.session_id) && nonblank(frozenPlan.binding?.tab_id) &&
        documentUrl(frozenPlan.target.url) !== null &&
        documentUrl(frozenPlan.binding?.document_url) === documentUrl(frozenPlan.target.url) &&
        Array.isArray(frozenPlan.items) && frozenPlan.items.length > 0 && frozenPlan.items.length <= 10000,
      'INVALID_READ_PLAN', 'Read plan requires a frozen run, saved/reloaded artifact revision, actual target, binding epoch, and bounded locator list');
      requireThat(Object.keys(frozenPlan).sort().join(',') === 'artifact_revision,binding,items,run_id,schema,target',
        'INVALID_READ_PLAN', 'Read plan accepts identity and locators only, not expected-value payloads');
      noExpectedData(frozenPlan);
      const keys = new Set();
      for (const item of frozenPlan.items) {
        requireThat(item && Object.keys(item).sort().join(',') === 'cell_count,key,locator' &&
          nonblank(item.key) && !keys.has(item.key) && item.locator && typeof item.locator === 'object' &&
          !Array.isArray(item.locator) && Object.keys(item.locator).length > 0 &&
          Number.isSafeInteger(item.cell_count) && item.cell_count >= 1 && item.cell_count <= 64,
        'INVALID_READ_PLAN', 'Read items need unique keys, exact locators, and 1-64 observed cells');
        keys.add(item.key);
      }
      const planHash = fingerprint(frozenPlan), started = now(), budgetMs = timeoutMs / 2;
      const remaining = () => Math.max(0, Math.floor(budgetMs - (now() - started)));
      function validateIdentity(raw) {
        const identity = frozenCopy(raw);
        requireThat(identity.status === 'OBSERVED' &&
          isDeepStrictEqual(identity.observed_binding, frozenPlan.binding) &&
          isDeepStrictEqual(identity.observed_target_identity, frozenPlan.target) &&
          identity.artifact_revision === frozenPlan.artifact_revision &&
          nonblank(identity.binding_result_ref) && nonblank(identity.target_identity_result_ref) &&
          nonblank(identity.revision_result_ref), 'STALE_READ_IDENTITY',
        'Actual readback binding, target, or saved/reloaded revision changed; old checkpoint cannot resume');
        noExpectedData(identity);
        return identity;
      }
      function validateResult(raw, item) {
        const result = frozenCopy(raw);
        requireThat(result.status === 'OBSERVED' && result.item_key === item.key &&
          isDeepStrictEqual(result.observed_locator, item.locator) &&
          result.observed_cell_count === item.cell_count && result.observed !== null &&
          typeof result.observed === 'object' && Array.isArray(result.observed.cells) &&
          result.observed.cells.length === item.cell_count && nonblank(result.observed_result_ref),
        'INVALID_READ_RESULT', 'Read callback must return complete observed data, exact locator/count, and actual evidence; unknown/partial results stop');
        requireThat(Object.keys(result).sort().join(',') ===
          'item_key,observed,observed_cell_count,observed_locator,observed_result_ref,status',
        'INVALID_READ_RESULT', 'Read result may only contain observed data and evidence');
        noExpectedData(result);
        return result;
      }
      async function freshIdentity() {
        requireThat(String(tab?.id) === frozenPlan.binding.tab_id, 'STALE_TAB', 'Readback tab identity changed');
        const actualUrl = await method(tab, 'url', 'tab.url')();
        requireThat(documentUrl(actualUrl) === documentUrl(frozenPlan.target.url), 'WRONG_DOCUMENT', 'Readback tab navigated to another document');
        return validateIdentity(await observeIdentity(Object.freeze({ tab, remaining_ms: remaining() })));
      }
      let snapshot = frozenCopy({ schema: 'weekly-readback-checkpoint.v1', plan_sha256: planHash, entries: [] });
      let checkpointRef = null;
      const evidenceRefs = new Set();
      if (resume !== null) {
        const saved = frozenCopy(resume);
        requireThat(nonblank(saved.reference) && saved.sha256 === fingerprint(saved.snapshot) &&
          saved.snapshot.schema === snapshot.schema && saved.snapshot.plan_sha256 === planHash &&
          Array.isArray(saved.snapshot.entries) && saved.snapshot.entries.length <= frozenPlan.items.length &&
          Object.keys(saved.snapshot).sort().join(',') === 'entries,plan_sha256,schema',
        'STALE_READ_CHECKPOINT', 'Checkpoint hash, plan, revision, or binding epoch differs; do not reuse this readback prefix');
        for (let index = 0; index < saved.snapshot.entries.length; index += 1) {
          const entry = saved.snapshot.entries[index], item = frozenPlan.items[index];
          requireThat(entry.index === index && entry.key === item.key &&
            Object.keys(entry).sort().join(',') === 'identity_after,identity_before,index,key,result',
          'INVALID_READ_CHECKPOINT', 'Checkpoint must be the exact contiguous plan prefix, without gaps or duplicate keys');
          validateIdentity(entry.identity_before);
          validateIdentity(entry.identity_after);
          const result = validateResult(entry.result, item);
          requireThat(!evidenceRefs.has(result.observed_result_ref), 'INVALID_READ_CHECKPOINT', 'Readback items cannot duplicate one observation reference');
          evidenceRefs.add(result.observed_result_ref);
        }
        snapshot = saved.snapshot;
        checkpointRef = saved.reference;
      }
      // Even an already complete prefix must prove its identity is still current.
      let identity = await freshIdentity(), estimateMs = estimatedItemMs, readCount = 0, cellsRead = 0;
      while (snapshot.entries.length < frozenPlan.items.length) {
        const index = snapshot.entries.length, item = frozenPlan.items[index];
        if (readCount >= maxItems || cellsRead + item.cell_count > maxCells || remaining() < estimateMs) break;
        const itemStarted = now();
        const result = validateResult(await readOne(item, Object.freeze({ tab, index,
          identity, remaining_ms: remaining() })), item);
        requireThat(!evidenceRefs.has(result.observed_result_ref), 'INVALID_READ_RESULT', 'Stop: observation reference was reused for another item');
        // Recheck after each read before accepting any data. An epoch/revision
        // change during the read discards the uncommitted item, never merges it.
        const after = await freshIdentity();
        const entry = frozenCopy({ index, key: item.key, identity_before: identity, identity_after: after, result });
        const candidate = frozenCopy({ ...snapshot, entries: [...snapshot.entries, entry] });
        const serialized = canonicalJson(candidate), sha256 = fingerprint(candidate);
        const receipt = await checkpoint(candidate, frozenCopy({ serialized, sha256 }));
        requireThat(receipt?.durable === true && nonblank(receipt.reference) && receipt.sha256 === sha256,
          'CHECKPOINT_NOT_DURABLE', 'Stop before the next item: checkpoint bytes were not durably saved and hash-read back');
        snapshot = candidate;
        checkpointRef = receipt.reference;
        evidenceRefs.add(result.observed_result_ref);
        readCount += 1;
        cellsRead += item.cell_count;
        estimateMs = Math.max(estimateMs, Math.ceil((now() - itemStarted) * 1.25), 1);
        // The awaited persistence hook could overlap a reload or a user edit.
        // Never reuse its preceding identity observation for the next item.
        if (snapshot.entries.length === frozenPlan.items.length ||
          (readCount < maxItems && remaining() >= estimateMs)) {
          identity = await freshIdentity();
        }
      }
      return frozenCopy({ status: snapshot.entries.length === frozenPlan.items.length ? 'READ_BATCH_DONE' : 'YIELD_READ_BATCH',
        plan_sha256: planHash, checkpoint_ref: checkpointRef, checkpoint_sha256: fingerprint(snapshot),
        completed_count: snapshot.entries.length, remaining_count: frozenPlan.items.length - snapshot.entries.length,
        next_key: frozenPlan.items[snapshot.entries.length]?.key ?? null, read_count: readCount, cells_read: cellsRead,
        elapsed_ms: now() - started, budget_ms: budgetMs, business_verified: false });
    });
  }

  async function captureScreenshot(options) {
    return exclusive(() => captureWeeklyScreenshot(options));
  }

  return Object.freeze({ write, writeBatch, audit, readSlice, readBatch, captureScreenshot });
}
