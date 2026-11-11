// Installed JS -> real Python companion, isolated native-control fixture only.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createWeeklyExecutor } from './weekly_ui_executor.mjs';

const config = JSON.parse(readFileSync(process.argv[2], 'utf8'));
const binding = { outerEditorSelector: '[data-content-editable-root="true"]' };
const sends = [];
const tab = { playwright: { locator(selector) {
  assert.equal(selector, binding.outerEditorSelector);
  return {
    press: async (keys) => sends.push(keys),
    type: async () => { throw new Error('Style-only repair must not type any value'); },
  };
} } };
const executor = createWeeklyExecutor({ statePath: config.state,
  continuationPath: config.continuation, python: config.python });
const args = { tab, taskKey: config.before.task_key, binding,
  observeBefore: async () => ({ ...config.before, ui_binding: binding, ui_binding_ref: 'ui://fixture-native-selection' }),
  observeAfter: async () => config.after };
const result = await executor.write(args);
assert.equal(result.status, 'DONE');
assert.equal(result.value_writes, 0);
assert.equal(result.format_writes, 1);
assert.deepEqual(sends, ['Meta+b']);
assert.equal((await executor.write(args)).status, 'READY_FOR_FINAL_QA');
assert.deepEqual(sends, ['Meta+b']);
process.stdout.write(JSON.stringify(result));
