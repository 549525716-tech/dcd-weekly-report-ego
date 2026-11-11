/** Restore only an already open, uniquely identified Chrome report tab.
 * No navigation, business input, page-body inspection, queue or ticket writes.
 * Call immediately before the existing preflight observer, never between claim
 * and business dispatch. The caller owns its existing nativeChrome handle.
 */

export class WeeklyFocusError extends Error {
  constructor(code, message, evidence = []) {
    super(message); this.name = 'WeeklyFocusError'; this.code = code;
    this.evidence = evidence;
  }
}

const FORMAT_MARKS = /[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]/g;
const MEMORY_SUFFIX = / - 内存用量高 - \d+(?:\.\d+)? [KMGT]B$/;
const CHROME_CHANGED_STATE = "The user changed '/Applications/Google Chrome.app'. Re-query the latest state with `get_app_state` before sending more actions.";
const TAB_FLAGS = new Set(['selected', 'settable', 'boolean']);
const titleText = value => value.replace(FORMAT_MARKS, '').trim();

function documentUrl(value) {
  if (typeof value !== 'string' || !value.trim()) throw new WeeklyFocusError('INVALID_URL', 'An exact report URL is required');
  const url = new URL(value.includes('://') ? value : 'https://' + value);
  if (url.protocol !== 'https:' || url.username || url.password) throw new WeeklyFocusError('INVALID_URL', 'Only the original HTTPS document identity is supported');
  url.hash = ''; // Native report block anchors do not change the document.
  return url.href;
}

function targetIdentity(target) {
  if (!target || typeof target.title !== 'string' || !titleText(target.title)) {
    throw new WeeklyFocusError('INVALID_TARGET', 'The complete original report title is required');
  }
  return { title: titleText(target.title), url: documentUrl(target.url) };
}

function foregroundUrl(lines, headerUrl) {
  const addresses = [];
  let toolbarCount = 0;
  for (let i = 2; i < lines.length; i++) {
    if (!/^\t{3}\d+ 工具栏$/.test(lines[i])) continue;
    toolbarCount++;
    let container = false;
    for (let j = i + 1; j < lines.length && lines[j].startsWith('\t'.repeat(4)); j++) {
      const line = lines[j];
      if (/^\t{4}[^\t]/.test(line)) container = /^\t{4}\d+ container$/.test(line);
      if (!/^\t{5}\d+ 文本栏(?:\s|$)/.test(line)) continue;
      // Only the actual Chrome toolbar/container address control, never a page
      // textbox or a URL in page body. Unknown toolbar text fields fail closed.
      const address = /^\t{5}\d+ 文本栏 \(settable\) 地址和搜索栏, Value: (.*?)(?:, Placeholder: .*|$)$/.exec(line);
      if (!container || !address) throw new WeeklyFocusError('INVALID_ADDRESS_BAR', 'Native Chrome address control is unsupported or ambiguous');
      addresses.push(documentUrl(address[1]));
    }
  }
  if (toolbarCount > 1 || addresses.length > 1) {
    throw new WeeklyFocusError('AMBIGUOUS_ADDRESS_BAR', 'Exactly one native Chrome address bar may supply the foreground URL');
  }
  // The literal ellipsis is an observed AX omission, not a navigable URL.
  if (headerUrl === '…') {
    if (addresses.length !== 1) throw new WeeklyFocusError('MISSING_FOREGROUND_URL', 'Omitted window URL requires its same-snapshot unique native address bar');
    return addresses[0];
  }
  const header = documentUrl(headerUrl);
  if (addresses.length && addresses[0] !== header) {
    throw new WeeklyFocusError('FOREGROUND_URL_CONFLICT', 'Window URL and same-snapshot native address bar disagree');
  }
  return header;
}

/** Parse Chrome chrome only. Body text is never searched for target titles.
 * Supported shape is the actually observed native macOS Chinese AX tree:
 * top standard window + tab-search button / container / tab-group / tab rows.
 */
export function inspectChromeFocus(raw, target) {
  const expected = targetIdentity(target);
  if (typeof raw !== 'string') throw new WeeklyFocusError('INVALID_AX', 'Native getAXState must return its actual text snapshot');
  const lines = raw.split('\n');
  const window = /^Window: "(.*)", App: Google Chrome\.$/.exec(lines[0] ?? '');
  if (!window) {
    throw new WeeklyFocusError('WRONG_APP', 'The native snapshot is not the retained Chrome application');
  }
  const header = /^0 标准窗口 (.*) - Google Chrome, URL: (.*?)(?:, Secondary Actions: .*|$)$/.exec(lines[1] ?? '');
  if (!header) throw new WeeklyFocusError('INVALID_AX', 'The actual foreground Chrome window URL/title is missing');
  const foreground = { title: titleText(header[1]).replace(MEMORY_SUFFIX, ''), url: foregroundUrl(lines, header[2]) };
  if (titleText(window[1]).replace(MEMORY_SUFFIX, '') !== foreground.title) {
    throw new WeeklyFocusError('INVALID_AX', 'Native window header titles disagree');
  }
  // Only the browser's native tab-strip block can nominate a numeric click.
  const starts = [];
  for (let i = 2; i < lines.length; i++) {
    if (/^\t{3}\d+ 弹出式按钮 标签页搜索$/.test(lines[i]) &&
        /^\t{3}\d+ container$/.test(lines[i + 1] ?? '') &&
        /^\t{4}\d+ 标签组$/.test(lines[i + 2] ?? '')) starts.push(i + 3);
  }
  if (starts.length !== 1) throw new WeeklyFocusError('AMBIGUOUS_TAB_STRIP', 'A unique actual Chrome tab strip is required');
  const matches = []; let selectedCount = 0;
  for (let i = starts[0]; i < lines.length; i++) {
    const line = lines[i];
    if (!line.startsWith('\t'.repeat(5))) break;
    if (/^\t{6,}\d+ \S/.test(line)) continue; // Actual deeper nested native controls only.
    const tab = /^\t{5}(\d+) 标签 \(([^)]+)\) (.*), Value: (on|off)$/.exec(line);
    if (!tab) throw new WeeklyFocusError('INVALID_TAB_STATE', 'An unsupported native tab row cannot be ignored');
    const flags = tab[2].split(',').map(x => x.trim());
    const selected = flags.includes('selected');
    if (new Set(flags).size !== flags.length || flags.some(flag => !TAB_FLAGS.has(flag)) ||
        !flags.includes('settable') || !flags.includes('boolean') || selected !== (tab[4] === 'on')) {
      throw new WeeklyFocusError('INVALID_TAB_STATE', 'Native tab selection evidence is inconsistent');
    }
    if (selected) selectedCount++;
    if (titleText(tab[3]).replace(MEMORY_SUFFIX, '') === expected.title) {
      const index = Number(tab[1]);
      if (!Number.isSafeInteger(index)) throw new WeeklyFocusError('INVALID_TAB_INDEX', 'Fresh native tab index is invalid');
      matches.push({ index, selected, title: expected.title });
    }
  }
  if (selectedCount !== 1) throw new WeeklyFocusError('INVALID_TAB_STATE', 'Exactly one foreground tab must be selected');
  if (matches.length !== 1) throw new WeeklyFocusError('TARGET_NOT_UNIQUE', 'The original report tab is absent or its exact title is duplicated');
  const tab = matches[0];
  const identityMatches = foreground.url === expected.url && foreground.title === expected.title;
  if (tab.selected && !identityMatches) {
    throw new WeeklyFocusError('TARGET_IDENTITY_MISMATCH', 'The selected exact-title tab does not show the original report URL/title');
  }
  return Object.freeze({ foreground: Object.freeze(foreground), targetTab: Object.freeze(tab),
    focused: tab.selected && identityMatches });
}

/** At most two fresh native tab clicks; returns only after actual identity readback.
 * Throws on ambiguity/unknown outcome. A rejected promise must stop the caller's
 * business preflight; this helper never accepts or invokes a business callback.
 */
export async function restoreWeeklyFocus({ nativeChrome, target, maxAttempts = 2 } = {}) {
  if (!nativeChrome || typeof nativeChrome.getAXState !== 'function' || typeof nativeChrome.click !== 'function' ||
      !Number.isInteger(maxAttempts) || maxAttempts < 1 || maxAttempts > 2) {
    throw new WeeklyFocusError('INVALID_CONFIG', 'Provide the retained native Chrome getAXState/click methods and a maximum of one or two attempts');
  }
  const expected = targetIdentity(target);
  const getAXState = nativeChrome.getAXState.bind(nativeChrome);
  const click = nativeChrome.click.bind(nativeChrome);
  const evidence = [];
  let clicks = 0;
  let changedStateAudits = 0;
  const acceptChangedState = error => {
    const message = typeof error === 'string' ? error : error?.message;
    if (message !== CHROME_CHANGED_STATE || changedStateAudits !== 0) throw error;
    changedStateAudits++;
  };
  const observe = async () => {
    let raw;
    try {
      raw = await getAXState({ emit: false, disableDiffing: true });
    } catch (error) {
      acceptChangedState(error);
      // Only this exact supported changed-state notice permits one fresh audit.
      // A repeated exception escapes; no click or old index is replayed here.
      raw = await getAXState({ emit: false, disableDiffing: true });
    }
    const current = inspectChromeFocus(raw, expected);
    evidence.push(current);
    return current;
  };
  try {
    let current = await observe();
    while (!current.focused && clicks < maxAttempts) {
      // No other asynchronous operation between this fresh AX result and click.
      clicks++;
      try {
        await click(current.targetTab.index);
      } catch (error) {
        acceptChangedState(error);
      }
      current = await observe();
    }
    if (!current.focused) throw new WeeklyFocusError('FOCUS_NOT_RESTORED', 'Original report focus was not restored within the bounded native attempts');
    return Object.freeze({ status: clicks ? 'FOCUS_RESTORED' : 'ALREADY_FOCUSED', focus_clicks: clicks,
      changed_state_audits: changedStateAudits, verified: current, evidence: Object.freeze(evidence) });
  } catch (error) {
    if (error instanceof WeeklyFocusError) { error.evidence = evidence; throw error; }
    throw new WeeklyFocusError('FOCUS_OBSERVATION_OR_CLICK_FAILED', 'Native focus call did not complete reliably; no business input is authorized', evidence);
  }
}
