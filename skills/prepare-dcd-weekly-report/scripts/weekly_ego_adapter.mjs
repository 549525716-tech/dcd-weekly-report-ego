/** Ego Lite transport for a separately authorized Feishu copy.
 * No acquisition, navigation, copy creation, raw write API, or source mutation.
 * Rich DOCX clipboard copy/paste is intentionally not a TSV operation.
 */
import { open, readFile } from 'node:fs/promises';
import { isAbsolute } from 'node:path';
import { isDeepStrictEqual } from 'node:util';
import { createHash } from 'node:crypto';
import { WEEKLY_SCREENSHOT_LIMITS, readWeeklyViewportMetricsInPage } from './weekly_safe_screenshot.mjs';
import { createWeeklyExecutor } from './weekly_ui_executor.mjs';

export const WEEKLY_EGO_COPY_POLICY = 'feishu_test_copy_only';
export const WEEKLY_EGO_DELIVERY_COPY_POLICY = 'feishu_independent_delivery_copy';
const menuId = 'sheet-context-menu-paste';
const defaultRootSelector = '[data-content-editable-root="true"][data-record-id]';
const token = /^[A-Za-z0-9]+$/;
const pasteCaption = /^(?:粘贴|Paste)⌘\+V$/;
const copyTitle = /(?:副本|sandbox|test[ _-]*copy)/i;
const nonblank = value => typeof value === 'string' && value.trim().length > 0;

function requireEgo(condition, code, message) {
  if (condition) return;
  throw Object.assign(new Error(message), { name: 'WeeklyEgoAdapterError', code });
}

function canonicalDocument(value, route) {
  let url;
  try { url = new URL(value); } catch { /* invalid target */ }
  const path = url?.pathname.match(/^\/(docx|wiki)\/([A-Za-z0-9]+)$/);
  requireEgo(url?.protocol === 'https:' && /^(?:[a-z0-9-]+\.)*feishu\.cn$/.test(url.hostname) &&
    !url.username && !url.password && !url.port && !url.search && !url.hash && path &&
    (route === undefined || path[1] === route) && value === `${url.origin}${url.pathname}`,
  'INVALID_DOCUMENT', 'Require an exact canonical Feishu HTTPS document URL');
  return { url: value, id: path[2], origin: url.origin };
}

function deliveryCopyEvidence(bytes, profile, expected) {
  let evidence;
  try { evidence = JSON.parse(bytes.toString('utf8')); } catch { /* fail closed below */ }
  const proof = profile.copy_provenance;
  requireEgo(evidence && typeof evidence === 'object' && !Array.isArray(evidence) &&
    evidence.source_url === expected.sourceUrl && evidence.copy_url === expected.copyUrl &&
    evidence.source_root_id === expected.sourceRootId && evidence.copy_root_id === expected.copyRootId &&
    evidence.copy_title === expected.copyTitle &&
    profile.documents.weekly_report.title === evidence.copy_title &&
    nonblank(evidence.source_revision_before) &&
    evidence.source_revision_before === evidence.source_revision_after &&
    nonblank(evidence.observation_ref) && evidence.observation_ref === expected.observationRef &&
    nonblank(evidence.authorization_ref) &&
    evidence.authorization_ref === proof.authorization_ref &&
    profile.template.source_backed_policy_scope.authorization_ref === evidence.authorization_ref,
  'INVALID_COPY_EVIDENCE', 'Require actual source/copy identity, unchanged source revision and matching scoped authorization');
  const pairs = evidence.sheet_pairs;
  const inventory = evidence.source_sheet_tokens;
  requireEgo(Number.isSafeInteger(evidence.source_sheet_count) && evidence.source_sheet_count > 0 &&
    Array.isArray(pairs) && pairs.length === evidence.source_sheet_count &&
    Array.isArray(inventory) && inventory.length === evidence.source_sheet_count &&
    inventory.every(value => typeof value === 'string' && token.test(value)) &&
    new Set(inventory).size === inventory.length,
  'INVALID_COPY_EVIDENCE', 'Require the complete observed source sheet count and independent sheet mapping');
  const sourceTokens = new Set();
  const copyTokens = new Set();
  for (const pair of pairs) {
    requireEgo(pair && typeof pair === 'object' && !Array.isArray(pair) &&
      typeof pair.source_token === 'string' && token.test(pair.source_token) &&
      typeof pair.copy_token === 'string' && token.test(pair.copy_token) &&
      nonblank(pair.source_revision_before) && pair.source_revision_before === pair.source_revision_after &&
      !sourceTokens.has(pair.source_token) && !copyTokens.has(pair.copy_token),
    'INVALID_COPY_EVIDENCE', 'Require unique source/copy spreadsheet tokens and unchanged source sheet revisions');
    sourceTokens.add(pair.source_token);
    copyTokens.add(pair.copy_token);
  }
  requireEgo([...copyTokens].every(value => !sourceTokens.has(value)),
    'INVALID_COPY_EVIDENCE', 'Delivery spreadsheet tokens must be disjoint from every source spreadsheet token');
  requireEgo(inventory.every(value => sourceTokens.has(value)),
    'INVALID_COPY_EVIDENCE', 'Every observed source spreadsheet must occur exactly once in the copy mapping');
  return { sourceTokens, copyTokens };
}

function observedDeliverySpreadsheet(raw, authorized, expectedToken) {
  // These are explicit transport observations, NOT table/record IDs or the
  // runtime session's observedBinding. Never infer a spreadsheet token from
  // observed_target_table_id, a document root, a menu, or a frozen expectation.
  const actual = raw?.observed_spreadsheet_token;
  requireEgo(typeof actual === 'string' && token.test(actual) &&
    nonblank(raw?.observed_spreadsheet_identity_ref), 'SPREADSHEET_OBSERVATION_REQUIRED',
  'Require a freshly observed spreadsheet token and its independent identity evidence');
  requireEgo(authorized.copyTokens.has(actual) && !authorized.sourceTokens.has(actual) &&
    (expectedToken === undefined || actual === expectedToken), 'UNAUTHORIZED_SPREADSHEET',
  'The actually observed spreadsheet must be the authorized independent copy, never a source or unlisted sheet');
  return actual;
}

function copyPageOperation({ policy, action, payload, expectedMenu }) {
  // Serialized by Ego. Keep this browser-side function self-contained.
  const fail = (code) => ({ ok: false, code });
  if (location.origin + location.pathname !== policy.url || location.search ||
    document.title !== policy.title || !document.hasFocus() || document.visibilityState !== 'visible') {
    return fail('WRONG_OR_UNFOCUSED_DOCUMENT');
  }
  const editors = [...document.querySelectorAll('[data-content-editable-root="true"]')];
  const roots = [...document.querySelectorAll(policy.rootSelector)];
  if (editors.length !== 1 || roots.length !== 1 ||
    roots[0].getAttribute(policy.rootAttribute) !== policy.rootId ||
    !roots[0].contains(editors[0]) || !editors[0].getClientRects().length) {
    return fail('WRONG_DOCUMENT_ROOT');
  }
  function menu() {
    const items = [...document.querySelectorAll('[role="menuitem"]')];
    const result = [];
    for (const element of items) {
      const rect = element.getBoundingClientRect();
      const style = getComputedStyle(element);
      if (rect.width <= 0 || rect.height <= 0 || style.visibility !== 'visible' ||
        style.display === 'none' || element.closest('[aria-hidden="true"],[aria-disabled="true"],[inert]') ||
        rect.x < 0 || rect.y < 0 || rect.right > innerWidth || rect.bottom > innerHeight) continue;
      const text = (element.innerText ?? '').replace(/\s+/g, '');
      if (!/^(?:粘贴|Paste)(?:⌘\+V)?$/.test(text)) continue;
      result.push({ id: element.id, text, rect: { x: rect.x, y: rect.y, width: rect.width, height: rect.height },
        hit: element.contains(document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2)) });
    }
    if (result.length !== 1 || !result[0].hit || result[0].id !== 'sheet-context-menu-paste' ||
      document.querySelectorAll('#sheet-context-menu-paste').length !== 1 ||
      !/^(?:粘贴|Paste)⌘\+V$/.test(result[0].text)) return null;
    return result[0];
  }
  const currentMenu = expectedMenu || action === 'menu' ? menu() : null;
  if (expectedMenu && (!currentMenu || currentMenu.id !== expectedMenu.id || currentMenu.text !== expectedMenu.text ||
    Object.keys(expectedMenu.rect).some(key => currentMenu.rect[key] !== expectedMenu.rect[key]))) {
    return fail('STALE_PASTE_MENU');
  }
  if (action === 'menu') return currentMenu ? { ok: true, value: currentMenu } : fail('UNGROUNDED_PASTE_MENU');
  if (action === 'identity') return { ok: true, value: { url: location.origin + location.pathname, rootId: policy.rootId, title: document.title } };
  if (action === 'metrics') {
    const visual = window.visualViewport;
    return { ok: true, value: { viewport: { width: innerWidth, height: innerHeight },
      devicePixelRatio, visualViewport: visual == null ? null : {
        width: visual.width, height: visual.height, scale: visual.scale,
        offsetLeft: visual.offsetLeft, offsetTop: visual.offsetTop,
      } } };
  }
  if (action === 'clipboard-write') {
    return navigator.clipboard.writeText(payload).then(() => ({ ok: true }), () => fail('CLIPBOARD_WRITE_UNAVAILABLE'));
  }
  if (action === 'clipboard-read') {
    return navigator.clipboard.readText().then(value => ({ ok: true, value }), () => fail('CLIPBOARD_READ_UNAVAILABLE'));
  }
  return fail('UNSUPPORTED_OPERATION');
}

function pasteRef(snapshot, menu) {
  requireEgo(typeof snapshot === 'string', 'INVALID_SNAPSHOT', 'Expected Ego viewport snapshot text');
  const expected = menu.text.startsWith('Paste') ? 'Paste' : '粘贴';
  const caption = value => [expected, `${expected}⌘+V`].includes(value.replace(/\s+/g, ''));
  const matches = [];
  const lines = snapshot.split('\n');
  for (let i = 0; i < lines.length; i++) {
    const match = lines[i].match(/^(\s*)(?:-\s*)?menuitem(?:\s+"([^"]+)")?(?:\s+\[[^\]]+\])*\s*$/);
    if (!match) continue;
    let isPaste = match[2] !== undefined && caption(match[2]);
    if (match[2] === undefined) {
      const labels = [];
      let nestedItem = false;
      for (let j = i + 1; j < lines.length; j++) {
        if (!lines[j].trim()) continue;
        const descendant = lines[j].match(/^(\s*)(?:-\s*)?(.*)$/);
        if (descendant[1].length <= match[1].length) break;
        if (/^menuitem\b/.test(descendant[2])) { nestedItem = true; break; }
        const child = descendant[2].match(/^text\s+"([^"]+)"(?:\s+\[[^\]]+\])*\s*$/);
        if (child && caption(child[1])) labels.push(child[1]);
      }
      isPaste = !nestedItem && labels.length === 1;
    }
    if (isPaste) matches.push([...lines[i].matchAll(/\[ref=(\d+)\]/g)]);
  }
  requireEgo(matches.length === 1 && matches[0].length === 1,
    'UNGROUNDED_PASTE_REF', 'Expected one actual Ego snapshot ref for the visible native Paste menu item');
  const index = Number(matches[0][0][1]);
  requireEgo(Number.isSafeInteger(index) && index > 0, 'INVALID_PASTE_REF', 'Invalid Ego snapshot ref');
  return index;
}

/** Only the caller's existing TaskSpace and Page are used. Callbacks must make
 * actual UI observations; the adapter does not manufacture range/value proofs.
 * The ref is round-local and is clicked directly, never cached across writes.
 * Delivery observeBefore/observeAfter must separately supply the actual
 * observed_spreadsheet_token and observed_spreadsheet_identity_ref. The latter
 * identifies real token evidence for the same selected table/range; it is not
 * derived from a block/record ID. These transport fields are checked here and
 * removed before forwarding the existing Python observation schema.
 */
export function createWeeklyEgoTransport({ task, page, expectedCopyUrl, sourceUrl,
  sourceDocxUrl, sourceRootId, expectedCopyRootId, expectedCopyTitle,
  copyIdentitySelector = defaultRootSelector, copyIdentityAttribute = 'data-record-id',
  policy, copyEvidenceRef, deliveryProfile, deliveryProfilePath } = {}) {
  requireEgo([WEEKLY_EGO_COPY_POLICY, WEEKLY_EGO_DELIVERY_COPY_POLICY].includes(policy) && nonblank(copyEvidenceRef),
    'COPY_AUTHORIZATION_REQUIRED', 'Require explicit test-copy-only policy and actual copy evidence');
  if (policy === WEEKLY_EGO_DELIVERY_COPY_POLICY) {
    deliveryProfile = structuredClone(deliveryProfile);
    const proof = deliveryProfile?.copy_provenance;
    const owner = deliveryProfile?.subject?.owner;
    requireEgo(nonblank(deliveryProfilePath) && isAbsolute(deliveryProfilePath) &&
      nonblank(owner) && proof?.source_readonly === true && proof?.source_url === sourceUrl &&
      proof?.source_root_id === sourceRootId && proof?.copy_root_id === expectedCopyRootId &&
      proof?.authorized_copy_url === expectedCopyUrl && nonblank(proof?.authorization_ref) &&
      nonblank(proof?.evidence_path) && isAbsolute(proof.evidence_path) &&
      /^[a-f0-9]{64}$/.test(proof?.evidence_sha256 ?? '') &&
      deliveryProfile?.documents?.weekly_report?.url === expectedCopyUrl &&
      deliveryProfile?.template?.source_backed_policy_scope?.report_url === expectedCopyUrl &&
      deliveryProfile?.template?.source_backed_policy_scope?.owner === owner &&
      deliveryProfile?.automation_rules?.scope?.report_url === expectedCopyUrl &&
      deliveryProfile?.automation_rules?.scope?.owner === owner,
    'DELIVERY_PROFILE_REQUIRED', 'Require a verified independently copied and fully rebound execution profile');
  }
  const copy = canonicalDocument(expectedCopyUrl);
  const source = canonicalDocument(sourceUrl);
  const backing = sourceDocxUrl === undefined ? null : canonicalDocument(sourceDocxUrl, 'docx');
  requireEgo(copy.origin === source.origin && copy.id !== source.id &&
    (!backing || (copy.origin === backing.origin && copy.id !== backing.id)),
  'SOURCE_IS_TARGET', 'Production source and independently created test copy must differ on the same tenant');
  requireEgo(typeof sourceRootId === 'string' && typeof expectedCopyRootId === 'string' &&
    token.test(sourceRootId) && token.test(expectedCopyRootId) && sourceRootId !== expectedCopyRootId &&
    sourceRootId !== copy.id && expectedCopyRootId !== source.id && expectedCopyRootId !== backing?.id &&
    nonblank(expectedCopyTitle) && copyTitle.test(expectedCopyTitle) && nonblank(copyIdentitySelector) &&
    copyIdentitySelector.length <= 250 && /^data-[a-z0-9-]+$/.test(copyIdentityAttribute),
  'COPY_IDENTITY_REQUIRED', 'Require distinct observed source/copy roots, copy title and a document root marker');
  const guard = Object.freeze({ url: copy.url, title: expectedCopyTitle, rootId: expectedCopyRootId,
    rootSelector: copyIdentitySelector, rootAttribute: copyIdentityAttribute });
  requireEgo(task && page && Number.isSafeInteger(task.spaceId) && task.spaceId === page.spaceId &&
    /^p[1-9][0-9]*$/.test(page.label) && nonblank(page.targetId) &&
    task.ownership === 'agent' && page.openedBy === 'agent' &&
    ['evaluate', 'snapshot', 'click', 'url'].every(name => typeof page[name] === 'function') &&
    typeof task.tabs === 'function', 'UNOWNED_PAGE', 'Use the active agent-created test copy Page in the existing TaskSpace');
  const { label, targetId } = page;
  const listTabs = task.tabs.bind(task);
  const evaluate = page.evaluate.bind(page);
  const snapshot = page.snapshot.bind(page);
  const click = page.click.bind(page);
  let pending = false;

  async function assertOwned() {
    const tabs = await listTabs();
    const matches = Array.isArray(tabs) ? tabs.filter(item => item.label === label) : [];
    requireEgo(task.ownership === 'agent' && page.openedBy === 'agent' && page.targetId === targetId &&
      matches.length === 1 && matches[0].targetId === targetId && matches[0].openedBy === 'agent' &&
      matches[0].active === true, 'UNOWNED_PAGE', 'The exact test-copy Page is not the active agent-created target');
    requireEgo(typeof matches[0].url === 'string' && matches[0].url.split('#', 1)[0] === copy.url,
      'WRONG_OR_UNFOCUSED_DOCUMENT', 'The active Ego tab is not the exact copy document');
  }

  async function operation(action, payload, expectedMenu) {
    const result = await evaluate(copyPageOperation, { policy: guard, action, payload, expectedMenu });
    requireEgo(result?.ok === true, result?.code ?? 'EGO_EVALUATION_FAILED',
      `Ego test-copy guard stopped ${action}; no alternate input route is allowed`);
    return result.value;
  }

  async function assertCopyTarget() {
    await assertOwned();
    return operation('identity');
  }

  async function exclusive(run) {
    requireEgo(!pending, 'EGO_ADAPTER_BUSY', 'Another operation on this test-copy adapter is still pending');
    pending = true;
    try { return await run(); } finally { pending = false; }
  }

  async function assertQueueTarget(statePath, continuationPath, taskKey) {
    const [state, request] = await Promise.all([statePath, continuationPath].map(async path =>
      JSON.parse(await readFile(path, 'utf8'))));
    const tasks = Array.isArray(state?.tasks) ? state.tasks.filter(item => item?.task_key === taskKey) : [];
    const task = tasks[0];
    if (policy === WEEKLY_EGO_DELIVERY_COPY_POLICY) {
      requireEgo(state.run_identity?.owner === deliveryProfile.subject.owner &&
        (request?.continuation ?? request)?.identity?.owner === deliveryProfile.subject.owner,
      'WRONG_QUEUE_OWNER', 'Delivery profile, queue and current authorization must have the same owner');
    }
    requireEgo(state?.schema === 'weekly-batch-state.v1' && state.run_identity?.report_url === copy.url &&
      (request?.continuation ?? request)?.identity?.report_url === copy.url &&
      tasks.length === 1 && task?.intent?.task_key === taskKey &&
      task.intent.recipe_id === 'sheet_values_v1' && task.intent.scope?.url === copy.url &&
      (!task.verified_target || task.verified_target.scope?.url === copy.url) &&
      (!task.runtime_locator || task.runtime_locator.scope?.url === copy.url),
    'WRONG_QUEUE_TARGET', 'The sealed sheet task and continuation must both target this exact copy before any clipboard stage');
  }

  async function writeSheet({ statePath, continuationPath, python, timeoutMs, taskKey,
    observedBinding, observeBefore, observeAfter } = {}) {
    return exclusive(async () => {
      requireEgo(nonblank(statePath) && isAbsolute(statePath) && nonblank(continuationPath) && isAbsolute(continuationPath) && nonblank(taskKey) &&
        typeof observeBefore === 'function' && typeof observeAfter === 'function',
      'INVALID_SHEET_RUN', 'Require the sealed test state, current continuation, task key and fresh observers');
      await assertQueueTarget(statePath, continuationPath, taskKey);
      await assertCopyTarget();
      let executionBinding = {};
      let authorizedSpreadsheets;
      if (policy === WEEKLY_EGO_DELIVERY_COPY_POLICY) {
        const bytes = await readFile(deliveryProfilePath);
        requireEgo(isDeepStrictEqual(JSON.parse(bytes.toString('utf8')), deliveryProfile),
          'CHANGED_EXECUTION_PROFILE', 'Saved execution profile differs from the supplied copy binding');
        const proofBytes = await readFile(deliveryProfile.copy_provenance.evidence_path);
        requireEgo(createHash('sha256').update(proofBytes).digest('hex') === deliveryProfile.copy_provenance.evidence_sha256,
          'CHANGED_COPY_EVIDENCE', 'Independent copy evidence changed');
        authorizedSpreadsheets = deliveryCopyEvidence(proofBytes, deliveryProfile, {
          sourceUrl: source.url, copyUrl: copy.url, sourceRootId, copyRootId: expectedCopyRootId,
          copyTitle: expectedCopyTitle, observationRef: copyEvidenceRef,
        });
        executionBinding = { executionProfilePath: deliveryProfilePath,
          executionProfileSha256: createHash('sha256').update(bytes).digest('hex') };
      }
      const executor = createWeeklyExecutor({ statePath, continuationPath, python, timeoutMs, ...executionBinding });
      let selection;
      let control;
      let lastWrite = false;
      let ready = false;
      const tab = Object.freeze({
        id: label, url: page.url.bind(page),
        clipboard: Object.freeze({
          async writeText(value) {
            ready = false;
            requireEgo(typeof value === 'string', 'INVALID_TSV', 'The executor must supply text for clipboard staging');
            if (!control) await assertQueueTarget(statePath, continuationPath, taskKey);
            await operation('clipboard-write', value, control?.menu);
            lastWrite = true;
          },
          async readText() {
            if (control && lastWrite) await assertOwned();
            const actual = await operation('clipboard-read', undefined, control?.menu);
            requireEgo(typeof actual === 'string', 'CLIPBOARD_READ_UNAVAILABLE', 'Clipboard readback must be actual text');
            ready = Boolean(control && lastWrite);
            lastWrite = false;
            return actual;
          },
        }),
        click(index) {
          requireEgo(ready && control && index === control.index && task.ownership === 'agent' &&
            page.targetId === targetId && page.openedBy === 'agent',
          'UNSEALED_PASTE_CONTROL', 'No currently sealed native Paste ref for the exact copy');
          // Use the fresh Ego ref, not a CSS/text fallback that could retarget a
          // new document. No awaited action is inserted between claim and send.
          ready = false;
          return click(`@${index}`, { label: '粘贴到周报测试副本' });
        },
      });
      const contextWithPage = context => Object.freeze({ ...context, page });
      return executor.write({ tab, taskKey, observedBinding,
        observeBefore: async (intent, context) => {
          requireEgo(intent?.recipe_id === 'sheet_values_v1' &&
            (intent.text_format === undefined || intent.text_format === 'tsv') &&
            intent.scope?.url === copy.url,
          'UNSUPPORTED_RECIPE', 'Only the installed file-bound TSV sheet recipe in this copy is supported');
          const raw = await observeBefore(intent, contextWithPage(context));
          const target = intent.target_table_id ?? intent.target_sheet ?? intent.scope?.sheet;
          const tableId = raw?.observed_table_id ?? raw?.observed_target_table_id;
          const tableRef = raw?.observed_table_identity_ref ?? raw?.observed_result_ref;
          const selectionRef = raw?.observed_result_ref ?? raw?.observed_table_identity_ref;
          requireEgo(raw && raw.task_key === taskKey && isDeepStrictEqual(raw.observed_scope, intent.scope) &&
            nonblank(target) && tableId === target &&
            (!Object.hasOwn(raw, 'observed_target_table_id') || raw.observed_target_table_id === tableId) &&
            nonblank(intent.target_range) && raw.observed_range === intent.target_range &&
            nonblank(tableRef) && nonblank(selectionRef), 'WRONG_SHEET_SELECTION', 'Require independently observed table and exact range evidence');
          const spreadsheetToken = authorizedSpreadsheets
            ? observedDeliverySpreadsheet(raw, authorizedSpreadsheets) : undefined;
          selection = { scope: structuredClone(raw.observed_scope), table: tableId,
            range: raw.observed_range, ref: selectionRef, spreadsheetToken };
          // These transport aliases are not Python preflight fields.
          // Forward the independently observed identity in the runner schema.
          const { observed_table_id, observed_range, observed_result_ref,
            observed_spreadsheet_token, observed_spreadsheet_identity_ref, ...preflight } = raw;
          return { ...preflight, observed_target_table_id: tableId, observed_table_identity_ref: tableRef };
        },
        resolveBinding: async () => {
          requireEgo(selection, 'WRONG_SHEET_SELECTION', 'No fresh sheet/range observation');
          const menu = await operation('menu');
          requireEgo(menu?.id === menuId && pasteCaption.test(menu.text) && menu.hit,
            'UNGROUNDED_PASTE_MENU', 'No visible exact native Paste menu item');
          const index = pasteRef(await snapshot(), menu);
          control = { menu, index };
          const bindingRef = `${selection.ref}#ego-${label}-ref-${index}`;
          return { ui_binding: { pasteIndex: index }, ui_binding_ref: bindingRef, observed_paste_control: {
            control_id: menu.id, role: 'menuitem', text: menu.text, index, unique_count: 1,
            rect: menu.rect, task_key: taskKey, observed_scope: selection.scope,
            target_table_id: selection.table, target_range: selection.range, evidence_ref: bindingRef,
          } };
        },
        observeAfter: async (intent, context) => {
          await assertCopyTarget();
          const raw = await observeAfter(intent, contextWithPage(context));
          if (authorizedSpreadsheets) observedDeliverySpreadsheet(raw, authorizedSpreadsheets, selection.spreadsheetToken);
          const { observed_spreadsheet_token, observed_spreadsheet_identity_ref, ...postcheck } = raw;
          return postcheck;
        },
      });
    });
  }

  async function captureScreenshot({ executor, request } = {}) {
    return exclusive(async () => {
      requireEgo(typeof executor?.captureScreenshot === 'function' && typeof page.screenshot === 'function',
        'UNSUPPORTED_SCREENSHOT', 'Use the installed bounded screenshot guard with Ego screenshot');
      await assertCopyTarget();
      const screenshot = page.screenshot.bind(page);
      return executor.captureScreenshot({ request: request ?? {}, tab: Object.freeze({
        playwright: Object.freeze({ evaluate(fn) {
          requireEgo(fn === readWeeklyViewportMetricsInPage, 'UNSUPPORTED_SCREENSHOT', 'Only the bounded viewport metrics reader is supported');
          return operation('metrics');
        } }),
        async screenshot(options) {
          requireEgo(options.fullPage === false && options.clip, 'UNBOUNDED_SCREENSHOT', 'Require the planned bounded clip');
          const path = await screenshot({ fullPage: false, clip: options.clip, scale: 'css' });
          requireEgo(typeof path === 'string' && isAbsolute(path), 'INVALID_SCREENSHOT_PATH', 'Ego must return an absolute screenshot path');
          const file = await open(path, 'r');
          try {
            const stat = await file.stat();
            requireEgo(stat.isFile() && stat.size > 0 && stat.size <= WEEKLY_SCREENSHOT_LIMITS.maxImageBytes,
              'SCREENSHOT_BYTE_LIMIT', 'Screenshot file exceeded the byte bound');
            const bytes = new Uint8Array(stat.size);
            const result = await file.read(bytes, 0, stat.size, 0);
            requireEgo(result.bytesRead === bytes.length && (await file.stat()).size === bytes.length,
              'INVALID_SCREENSHOT_FILE', 'Screenshot bytes changed during bounded read');
            return bytes;
          } finally { await file.close(); }
        },
      }) });
    });
  }

  return Object.freeze({ assertCopyTarget, writeSheet, captureScreenshot });
}
