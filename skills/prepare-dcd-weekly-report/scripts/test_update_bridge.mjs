// Real installed JS -> Python bridge, isolated UI fixture, no user browser.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createWeeklyExecutor } from './weekly_ui_executor.mjs';
const config = JSON.parse(readFileSync(process.argv[2], 'utf8'));
const executor = createWeeklyExecutor({statePath:config.state,
  continuationPath:config.continuation,python:config.python});
let sends = 0;
for (const step of config.steps) {
  let text = step.before.current_text, clipboard = '', cells = [];
  const binding = step.kind === 'prose'
    ? {outerEditorSelector:'[data-content-editable-root="true"]'} : {pasteIndex:7};
  const tab = {
    playwright:{locator:()=>({type:async payload=>{
      sends++;
      text = text.slice(0,step.before.selected_span_start) + payload + text.slice(step.before.selected_span_end);
    }})},
    clipboard:{writeText:async payload=>{clipboard=payload;},readText:async()=>clipboard},
    click:async index=>{assert.equal(index,7);sends++;cells=clipboard.trimEnd().split('\n').map(row=>row.split('\t'));},
  };
  const result = await executor.write({tab,taskKey:step.key,binding,
    observeBefore:async()=>({...step.before,ui_binding:binding,ui_binding_ref:'fixture://fresh-selected-target'}),
    observeAfter:async()=>({...step.after,...(step.kind==='prose' ? {observed_text:text} : {observed_values:cells})})});
  if (config.expectBlocked) {
    assert.equal(result.status,'BLOCKED');
    assert.equal(sends,0);
    break;
  }
  assert.equal(result.status,'DONE');
  if (step.kind==='prose') assert.equal(text,step.after.observed_text);
  else assert.deepEqual(cells,step.after.observed_values);
}
assert.equal(sends,config.expectBlocked ? 0 : config.steps.length);
const last = config.steps.at(-1);
const done = await executor.write({taskKey:last.key});
assert.equal(done.status,config.expectBlocked ? 'BLOCKED' : 'READY_FOR_FINAL_QA');
console.log(JSON.stringify({status:'PASS',sends,copy_operations:0,live_browser:false}));
