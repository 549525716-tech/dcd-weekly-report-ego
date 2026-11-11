// Actual Python queue + actual JS sender, with an isolated in-memory UI fixture.
// Does not acquire or mutate a user's browser.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createWeeklyExecutor } from './weekly_ui_executor.mjs';

const [statePath, continuationPath, python, scenario] = process.argv.slice(2);
const e = createWeeklyExecutor({ statePath, continuationPath, python });
let visibleText = '本周：旧', sends = 0, clipboard = '', cellWrites = 0;
const binding = { outerEditorSelector: '[data-content-editable-root="true"]' };
const scope = { url: 'https://example.invalid/report', week: '9月W1', anchor: 'report_prose' };
const tab = {
  playwright: { locator: () => ({ type: async (payload) => {
    sends++; assert.equal(payload, '新'); visibleText = '本周：' + payload;
  } }) },
  clipboard: { writeText: async value => { clipboard = value; }, readText: async () => clipboard },
  click: async index => { assert.equal(index, 7); cellWrites++; },
};
const before = async () => ({ task_key: 'report_prose', observed_scope: scope,
  current_text: visibleText, selected_span_text: visibleText.slice(3),
  selected_span_start: 3, selected_span_end: 4, ui_binding: binding,
  ui_binding_ref: 'fixture://current-real-selection' });
const after = async () => ({ task_key: 'report_prose', observed_scope: scope,
  observed_text: visibleText, observed_inline_style_runs: [{ start: 0, end: 4, bold: false }],
  observed_result_ref: 'fixture://current-after-sender' });

if (scenario === 'stale') {
  await assert.rejects(e.write({tab, taskKey:'previous_analysis_176',binding,observeBefore:before,observeAfter:after}), /current runtime task/);
  assert.equal(sends, 0);
} else {
  const result = await e.write({tab,taskKey:'report_prose',binding,observeBefore:before,
    observeAfter: scenario === 'lost-readback' ? async () => { throw Error('injected readback reset'); } : after});
  if (scenario === 'lost-readback') {
    assert.equal(result.status, 'AUDIT_PENDING');
    // A new executor instance still sees the persisted pending ticket.
    const resumed = createWeeklyExecutor({ statePath, continuationPath, python });
    assert.equal((await resumed.write({tab,taskKey:'report_prose',binding,observeBefore:before,observeAfter:after})).status,'AUDIT_PENDING');
    await resumed.audit({taskKey:'report_prose',evidence:'fixture://write-returned-and-new-readback',
      observeAfter:async () => ({...await after(),write_call_settled:true,write_outcome_audited:true,additional_write_performed:false})});
  } else {
    assert.equal(result.status, 'DONE');
  }
  assert.equal(sends, 1);
  const sheetBinding = {pasteIndex:7};
  const sheetScope = {...scope,anchor:'report_values'};
  const sheetWrite = () => e.write({tab,taskKey:'report_values',binding:sheetBinding,
    observeBefore:async () => {
      if (scenario === 'clipboard-race') clipboard = 'OLD\tPAYLOAD';
      return {task_key:'report_values',observed_scope:sheetScope,
        ui_binding:sheetBinding,ui_binding_ref:'fixture://selected-A1:B2-and-menu'};
    },
    observeAfter:async () => ({task_key:'report_values',observed_scope:sheetScope,
      observed_values:[['id','value'],['001','100']],observed_result_ref:'fixture://sheet-visible-matrix'})});
  if (scenario === 'clipboard-race') {
    await assert.rejects(sheetWrite(), error => error.code === 'CLIPBOARD_MISMATCH');
    assert.equal(cellWrites, 0);
    const untouched = JSON.parse(readFileSync(statePath,'utf8')).tasks[2];
    assert.equal(untouched.attempts, 0);
    assert.equal(untouched.status, 'outstanding');
  } else {
  const sheet = await sheetWrite();
  assert.equal(sheet.status,'DONE');
  assert.equal(clipboard,'id\tvalue\n001\t100\n');
  assert.equal(cellWrites,1);
  const done = await e.write({tab,taskKey:'report_values',binding:sheetBinding,observeBefore:before,observeAfter:after});
  assert.equal(done.status,'READY_FOR_FINAL_QA');
  assert.equal(cellWrites,1);
  }
}
const state = JSON.parse(readFileSync(statePath,'utf8'));
assert.equal(state.tasks[0].attempts,1); // preserved copy, never repeated
console.log(JSON.stringify({status:'PASS',scenario,sends,cellWrites,live_browser:false}));
