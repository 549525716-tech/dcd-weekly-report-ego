import test from 'node:test';
import assert from 'node:assert/strict';
import { inspectChromeFocus, restoreWeeklyFocus } from './weekly_ui_focus.mjs';

const target = { title: '测试周报 - 飞书云文档', url: 'https://example.invalid/wiki/report' };
const changedState = "The user changed '/Applications/Google Chrome.app'. Re-query the latest state with `get_app_state` before sending more actions.";
function ax({ focused = false, index = 543, url, title, duplicate = false, omit = false, body = 'do not read this body' } = {}) {
  const name = title ?? (focused ? target.title : '其他应用');
  const address = url ?? (focused ? 'example.invalid/wiki/report' : 'example.invalid/other');
  return `Window: "${name}", App: Google Chrome.\n0 标准窗口 ${name} - Google Chrome, URL: ${address}, Secondary Actions: Raise\n\t1 container\n\t\t2 container\n\t\t\t3 HTML 内容 ${body}\n\t\t\t\t4 文本 ${target.title}\n\t\t\t538 弹出式按钮 标签页搜索\n\t\t\t539 container\n\t\t\t\t540 标签组\n${omit ? '' : `\t\t\t\t\t${index} 标签 (${focused ? 'selected, ' : ''}settable, boolean) ⁡⁤${target.title} - 内存用量高 - 1.4 GB, Value: ${focused ? 'on' : 'off'}\n`}${duplicate ? `\t\t\t\t\t999 标签 (settable, boolean) ${target.title}, Value: off\n` : ''}\t\t\t\t\t553 标签 (${focused ? '' : 'selected, '}settable, boolean) 其他应用, Value: ${focused ? 'off' : 'on'}\n\t\t\t\t\t\t554 按钮 关闭\n\t\t\t556 按钮 新标签页`;
}
function mock(states, click = async () => {}) {
  const calls = [];
  let n = 0;
  return { calls, nativeChrome: { getAXState: async options => {
    calls.push(['ax', options]);
    const state = states[Math.min(n++, states.length - 1)];
    if (state instanceof Error) throw state;
    return state;
  }, click: async index => { calls.push(['click', index]); await click(index); } } };
}

// Chrome-only shape retained from the actual annual fullscreen AX evidence:
// header URL is a literal ellipsis; node9 is in toolbar3/container7, not HTML.
function addressAx({ headerUrl = '…', address = 'example.invalid/wiki/report', duplicate = false,
                     focused = true, omit = false, flags = 'settable' } = {}) {
  const addressRow = `\t\t\t\t\t9 文本栏 (${flags}) 地址和搜索栏, Value: ${address}, Placeholder: 在 百度 中搜索，或输入网址`;
  const toolbar = `\t\t\t3 工具栏\n\t\t\t\t4 按钮 (disabled) 返回\n\t\t\t\t5 按钮 前进\n\t\t\t\t6 按钮 重新加载\n\t\t\t\t7 container\n\t\t\t\t\t8 弹出式按钮 查看网站信息\n${omit ? '' : addressRow + '\n'}${duplicate ? addressRow.replace('9 文本栏', '99 文本栏') + '\n' : ''}\t\t\t\t\t10 按钮 为此标签页修改书签\n`;
  return ax({ focused }).replace(/, URL: .*?, Secondary Actions:/, `, URL: ${headerUrl}, Secondary Actions:`)
    .replace('\t\t\t3 HTML', toolbar + '\t\t\t38 HTML');
}

test('already focused verifies exact foreground URL/title and performs zero clicks', async () => {
  const m = mock([ax({ focused: true })]);
  const result = await restoreWeeklyFocus({ ...m, target });
  assert.equal(result.status, 'ALREADY_FOCUSED'); assert.equal(result.focus_clicks, 0);
  assert.deepEqual(m.calls, [['ax', { emit: false, disableDiffing: true }]]);
});

test('actual Chrome memory metadata can differ between foreground window and tab without altering report title', async () => {
  const state = ax({ focused: true }).replace(`${target.title} - Google Chrome, URL:`, `${target.title} - 内存用量高 - 1.3 GB - Google Chrome, URL:`);
  const m = mock([state]);
  assert.equal((await restoreWeeklyFocus({ ...m, target })).status, 'ALREADY_FOCUSED');
  assert.equal(m.calls.filter(c => c[0] === 'click').length, 0);
});

test('restores native original tab then verifies a fresh foreground observation', async () => {
  const m = mock([ax(), ax({ focused: true })]);
  const result = await restoreWeeklyFocus({ ...m, target });
  assert.equal(result.status, 'FOCUS_RESTORED'); assert.equal(result.focus_clicks, 1);
  assert.deepEqual(m.calls.map(c => c[0]), ['ax', 'click', 'ax']); assert.equal(m.calls[1][1], 543);
  assert.ok(!JSON.stringify(result).includes('do not read'));
});

test('a second recovery uses only the new AX index and never exceeds two clicks', async () => {
  const m = mock([ax({ index: 543 }), ax({ index: 20543 }), ax({ focused: true, index: 20543 })]);
  assert.equal((await restoreWeeklyFocus({ ...m, target })).focus_clicks, 2);
  assert.deepEqual(m.calls.filter(c => c[0] === 'click'), [['click', 543], ['click', 20543]]);
  const bad = mock([ax()]);
  await assert.rejects(restoreWeeklyFocus({ ...bad, target }), e => e.code === 'FOCUS_NOT_RESTORED');
  assert.equal(bad.calls.filter(c => c[0] === 'click').length, 2);
});

test('duplicate or missing exact target never falls back to a body link or partial title', async () => {
  for (const state of [ax({ duplicate: true }), ax({ omit: true }), ax().replace(target.title + ' - 内存用量高', target.title + ' 副本 - 内存用量高')]) {
    const m = mock([state]);
    await assert.rejects(restoreWeeklyFocus({ ...m, target }), e => e.code === 'TARGET_NOT_UNIQUE');
    assert.equal(m.calls.filter(c => c[0] === 'click').length, 0);
  }
});

test('selected same-title wrong URL, query, scheme or mismatched foreground title fail closed', async () => {
  for (const data of [{ url: 'example.invalid/wiki/wrong' }, { url: 'example.invalid/wiki/report?other=1' },
    { url: 'http://example.invalid/wiki/report' }, { title: '错误标题' }]) {
    const m = mock([ax({ focused: true, ...data })]);
    await assert.rejects(restoreWeeklyFocus({ ...m, target }));
    assert.equal(m.calls.filter(c => c[0] === 'click').length, 0);
  }
  assert.equal(inspectChromeFocus(ax({ focused: true, url: 'https://example.invalid/wiki/report#same-document-block' }), target).focused, true);
});

test('failed click/unknown AX stops immediately without an automatic click retry', async () => {
  const m = mock([ax()], async () => { throw new Error('ambiguous native click'); });
  await assert.rejects(restoreWeeklyFocus({ ...m, target }), e => e.code === 'FOCUS_OBSERVATION_OR_CLICK_FAILED');
  assert.equal(m.calls.filter(c => c[0] === 'click').length, 1);
  const broken = mock([ax(), null]);
  await assert.rejects(restoreWeeklyFocus({ ...broken, target }), e => e.code === 'INVALID_AX');
  assert.equal(broken.calls.filter(c => c[0] === 'click').length, 1);
});

test('invalid limits, contradictory selection and fake additional tab strips reject', async () => {
  for (const maxAttempts of [0, 3, 1.5, true]) {
    const m = mock([ax()]); await assert.rejects(restoreWeeklyFocus({ ...m, target, maxAttempts })); assert.equal(m.calls.length, 0);
  }
  for (const state of [ax().replace('Value: off', 'Value: on'),
    ax() + '\n\t\t\t600 弹出式按钮 标签页搜索\n\t\t\t601 container\n\t\t\t\t602 标签组',
    ax().replace('App: Google Chrome.', 'App: Other.')]) {
    const m = mock([state]); await assert.rejects(restoreWeeklyFocus({ ...m, target })); assert.equal(m.calls.filter(c => c[0] === 'click').length, 0);
  }
});

test('exact changed-state notice permits one fresh audit with no duplicate click when already restored', async () => {
  const m = mock([ax(), ax({ focused: true })], async () => { throw new Error(changedState); });
  const result = await restoreWeeklyFocus({ ...m, target });
  assert.equal(result.focus_clicks, 1); assert.equal(result.changed_state_audits, 1);
  assert.deepEqual(m.calls.map(c => c[0]), ['ax', 'click', 'ax']);
  const firstRead = mock([new Error(changedState), ax({ focused: true })]);
  const checked = await restoreWeeklyFocus({ ...firstRead, target });
  assert.equal(checked.focus_clicks, 0); assert.equal(checked.changed_state_audits, 1);
  const afterClick = mock([ax(), new Error(changedState), ax({ focused: true })]);
  assert.equal((await restoreWeeklyFocus({ ...afterClick, target })).focus_clicks, 1);
  assert.deepEqual(afterClick.calls.map(c => c[0]), ['ax', 'click', 'ax', 'ax']);
});

test('changed-state recovery only uses newly observed index within the two-click total', async () => {
  let n = 0;
  const m = mock([ax({ index: 51 }), ax({ index: 91 }), ax({ focused: true, index: 91 })], async () => {
    if (n++ === 0) throw new Error(changedState);
  });
  const result = await restoreWeeklyFocus({ ...m, target });
  assert.equal(result.focus_clicks, 2); assert.equal(result.changed_state_audits, 1);
  assert.deepEqual(m.calls.filter(c => c[0] === 'click'), [['click', 51], ['click', 91]]);
  const bounded = mock([ax(), ax({ index: 999 })], async () => { throw new Error(changedState); });
  await assert.rejects(restoreWeeklyFocus({ ...bounded, target, maxAttempts: 1 }), e => e.code === 'FOCUS_NOT_RESTORED');
  assert.equal(bounded.calls.filter(c => c[0] === 'click').length, 1);
});

test('repeated changed-state notices, changed messages and failed audit never authorize more actions', async () => {
  const repeated = mock([ax(), ax({ index: 999 })], async () => { throw new Error(changedState); });
  await assert.rejects(restoreWeeklyFocus({ ...repeated, target }));
  assert.deepEqual(repeated.calls.map(c => c[0]), ['ax', 'click', 'ax', 'click']);
  const auditFailed = mock([ax(), new Error(changedState)], async () => { throw new Error(changedState); });
  await assert.rejects(restoreWeeklyFocus({ ...auditFailed, target }));
  assert.equal(auditFailed.calls.filter(c => c[0] === 'click').length, 1);
  const twiceRead = mock([new Error(changedState), new Error(changedState)]);
  await assert.rejects(restoreWeeklyFocus({ ...twiceRead, target }));
  assert.deepEqual(twiceRead.calls.map(c => c[0]), ['ax', 'ax']);
  for (const message of [changedState + ' extra', changedState.replace('Google Chrome.app', 'Other.app'), 'unknown error']) {
    const wrong = mock([ax()], async () => { throw new Error(message); });
    await assert.rejects(restoreWeeklyFocus({ ...wrong, target }));
    assert.deepEqual(wrong.calls.map(c => c[0]), ['ax', 'click']);
  }
});

test('unknown top-level native tab values or malformed rows cannot hide a duplicate target', async () => {
  for (const unknown of ['unknown', '', 'true']) {
    const state = ax({ focused: true, duplicate: true }).replace(`${target.title}, Value: off`, `${target.title}, Value: ${unknown}`);
    const m = mock([state]);
    await assert.rejects(restoreWeeklyFocus({ ...m, target }), e => e.code === 'INVALID_TAB_STATE');
    assert.equal(m.calls.filter(c => c[0] === 'click').length, 0);
  }
  const malformed = mock([ax({ focused: true }).replace('553 标签 (', '553 未知控件 (')]);
  await assert.rejects(restoreWeeklyFocus({ ...malformed, target }), e => e.code === 'INVALID_TAB_STATE');
});

test('disabled, unknown, duplicated or missing native flags fail closed for every top-level tab', async () => {
  for (const flags of ['selected, disabled, settable, boolean', 'selected, enabled, settable, boolean',
    'selected, mystery, settable, boolean', 'selected, selected, settable, boolean', 'selected, boolean']) {
    const m = mock([ax({ focused: true }).replace('selected, settable, boolean', flags)]);
    await assert.rejects(restoreWeeklyFocus({ ...m, target }), e => e.code === 'INVALID_TAB_STATE');
    assert.equal(m.calls.filter(c => c[0] === 'click').length, 0);
  }
  const other = mock([ax({ focused: true }).replace('553 标签 (settable, boolean)', '553 标签 (disabled, settable, boolean)')]);
  await assert.rejects(restoreWeeklyFocus({ ...other, target }), e => e.code === 'INVALID_TAB_STATE');
});

test('actual fullscreen ellipsis uses the same-snapshot native address bar with selected-title verification', async () => {
  const m = mock([addressAx()]);
  const result = await restoreWeeklyFocus({ ...m, target });
  assert.equal(result.status, 'ALREADY_FOCUSED'); assert.equal(result.focus_clicks, 0);
  assert.equal(result.verified.foreground.url, target.url);
  assert.equal(inspectChromeFocus(addressAx({ headerUrl: target.url }), target).focused, true);
  assert.equal(inspectChromeFocus(addressAx({ headerUrl: target.url + '#block1', address: target.url + '#block2' }), target).focused, true);
});

test('complete header/address conflict, duplicate or malformed address controls fail closed', async () => {
  const states = [addressAx({ headerUrl: 'example.invalid/other' }),
    addressAx({ headerUrl: target.url, address: target.url + '?other=1' }),
    addressAx({ duplicate: true }), addressAx({ headerUrl: target.url, duplicate: true }),
    addressAx({ address: '…' }), addressAx({ address: 'http://example.invalid/wiki/report' }),
    addressAx({ flags: 'focused, settable' }), addressAx({ flags: 'disabled, settable' })];
  for (const state of states) {
    const m = mock([state]); await assert.rejects(restoreWeeklyFocus({ ...m, target }));
    assert.equal(m.calls.filter(c => c[0] === 'click').length, 0);
  }
});

test('omitted header never falls back to page text, another snapshot or an unproven selected tab', async () => {
  const bodyControl = '\t\t\t\t\t\t9 文本栏 (settable) 地址和搜索栏, Value: example.invalid/wiki/report';
  const wrongParent = addressAx().replace('\t\t\t\t7 container', '\t\t\t\t7 HTML 内容');
  const noSelected = addressAx().replace('(selected, settable, boolean)', '(settable, boolean)').replace('Value: on', 'Value: off');
  for (const state of [addressAx({ omit: true }), addressAx({ omit: true }) + '\n' + bodyControl,
    wrongParent, noSelected, addressAx().replace('9 文本栏 (settable) 地址和搜索栏', '9 文本栏 (settable) 页面地址')]) {
    const m = mock([state]); await assert.rejects(restoreWeeklyFocus({ ...m, target }));
    assert.equal(m.calls.filter(c => c[0] === 'click').length, 0);
  }
  const m = mock([addressAx({ focused: false, address: 'example.invalid/other' }), addressAx({ omit: true })]);
  await assert.rejects(restoreWeeklyFocus({ ...m, target }), e => e.code === 'MISSING_FOREGROUND_URL');
  assert.equal(m.calls.filter(c => c[0] === 'click').length, 1);
});
