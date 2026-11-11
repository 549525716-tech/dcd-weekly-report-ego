# Executable dispatch and bounded recovery

> 历史实现参考，非当前现场执行入口。本文件记录旧 Chrome/CUA、原页复制或当时的运行约定；这些浏览器/复制/绑定/模型调度步骤在团队版中禁止直接执行。仅复用不冲突的数据冻结、原生格式、一次性发送、失败审计等通用门禁。当前唯一入口为 ../SKILL.md，独立副本协议与 browser-session-lifecycle.md 优先；旧本地测试或旧成功记录不证明 Ego 完整流程已适配。

Use this entry for every `prose_inline_v1` / `sheet_values_v1` write after the
existing frozen batch is initialized. Do not create a per-run `writeProse`
closure, manually retype its payload, or call `begin` and then an unrelated
sender. Copy, row-structure and general style operations retain their existing
gated native procedures. The sole automated style exception is the reviewed
single-span boolean-bold recovery below.

Full runs use the existing full/bootstrap queue. Bounded `amendment` and
`sheet_update` use `weekly-update-batch.v1` with this same runner and sender;
the exact schema and extra actual target-identity observations are in
execution-batch.md. Never fabricate a copy checkpoint to enter the adapter.

## One installed sender, one state

For the user-authorized `base_plus_aeolus_all_consumers` policy, freeze the
`commercial_reporting` contract and complete `commercial_consumer_map` before
initializing the batch. The three actual-total roles (upper/monthly/prose)
are mandatory; verified weekly and variance data additionally require their
weekly, prose-variance and attribution-variance roles (all six apply to this
amendment). Required roles must bind to their exact task,
scope/range/payload, or an evidenced keep value. The installed runner validates
coverage at init/integrity and compares actual postchecks before
`READY_FOR_FINAL_QA`; missing/unknown roles and stale dependent values block.
Raw operating C2 remains source evidence, not a second formal actual total.
See `template-v2.md`; this does not authorize formula/target overwrite.

An explicitly authorized commercial `formula_restore` entry uses this same
`sheet_values_v1` TSV sender. Its original native formula snapshot, exact A1
expressions, approved date transition, protected targets and formula-bar
postcheck are gated by `template-v2.md`; it is not permission to send arbitrary
formulas. Formula cells use text column specs and actual complete `=...`
formula-bar observations. Ordinary subsequent updates remain input-only;
saved/reloaded acceptance additionally checks formula metadata and calculated
display values. No additional browser sender is needed or implied.

Load `scripts/weekly_ui_executor.mjs` in the supported CUA REPL (normal module
import), passing the existing state, scoped continuation JSON and available
Python 3.10+ executable. No browser acquisition occurs in the module. Reuse the
one retained `tab`. It uses only documented outer-editor `type`, session
clipboard, visible Paste actions, and `press('Meta+b')` for the sealed style-only
recovery. Check current CUA documentation before
binding. If the host cannot import/execute the module, report that capability
gap; do not silently replace it with an unguarded ad-hoc sender.

```javascript
const weekly = await import('/absolute/skill/scripts/weekly_ui_executor.mjs');
const executor = weekly.createWeeklyExecutor({
  statePath: '/absolute/run/execution-state.json',
  continuationPath: '/absolute/run/run-request.json',
  python: '/observed/path/to/python3', timeoutMs: 30000
});
await executor.write({tab, taskKey, binding, observeBefore, observeAfter});
```

截图调用同一执行器的 `captureScreenshot({tab, request:{clip:{x,y,width,height}}})`；
禁止直接使用无边界截图包装。崩溃后已审计的身份迁移使用
`screenshot-and-resume.md` 中的 `runtime rebind`，不重建批次。
重绑定后向 `write/audit` 传入本次实际核验的 `observedBinding`；观察器签名为
`observeBefore(intent, context)` / `observeAfter(intent, context)`，只使用
`context.tab` 当前句柄采集新证据，禁止闭包保留崩溃前 tab。
新观察须附 `observed_binding/binding_result_ref` 以及
`observed_locator/locator_result_ref`，分别证明当前会话和稳定目标。

`run-request.json` contains the existing `continuation` contract, or may itself
be that packet. Its owner/report URL and `identity.period` must equal the batch's
owner/report URL and exact `run_identity.target_period`. Current user scope
changes require updating this packet with real evidence; an old wait file is
not current authorization. No host approval or permission is auto-answered.

Bounded updates require the complete **current** request envelope, not the simple
packet: mode, scope_revision, target_cutoff must match the frozen update plan,
and continuation.authorization_ref must match its authorization_ref. Include
authorized_tasks in exact task order: each {task_key,recipe_id,scope,owner}, plus
sheet/range for values and owner_cell for sync. This list is compiled from the
current user-authorized points and dependencies; never copy an obsolete plan
into a new authorization file to force a match. A legacy verified_target, if
also present, must agree with the single authorized target. Current target,
revision or authorization changes block inspect/begin/claim before any send;
amend the plan through a genuinely new scoped change, not a stale resume.

The observers receive a detached frozen effective intent, **not** editable
expected data. They must read fresh actual UI and return the normal recipe
observation fields from `write-primitives.md`. Do not echo frozen expected
values into observations. Before additionally returns `ui_binding` and a real
`ui_binding_ref`, stripped before queue validation. Allowed binding shapes:

- Prose: `{outerEditorSelector:'[data-content-editable-root="true"]'}`. Observe
  actual document/week/zone, full paragraph and exact Selection text/offsets.
  For a frozen `native_table_cell` intent, also return the single-cell ancestry,
  exact range/caret endpoints and before-style evidence defined in
  `write-primitives.md`; after returns the same cell identity plus complete
  saved text/styles. The existing outer-editor sender/runtime carries these
  observations; do not bypass it or use a separate whole-cell typing path.
- Sheet: `{pasteIndex: CURRENT_VISIBLE_INDEX}` or
  `{pasteMenu:{role:'menuitem',name:'粘贴',exact:true}}`. Observe actual sheet,
  owner/merchant row, range and still-open Paste menu together. For sheets the
  before observer runs **after** clipboard staging. Name-box text alone is not
  real selection evidence.
- A verified roleless sheet menu may instead use exactly
  `{pasteText:{text:'粘贴',exact:true,visible:true}}`: the installed sender uses
  exact visible text with no selector/index/role fallback. Open and observe the
  current menu after staging; keep the final clipboard seal unchanged. Zero or
  multiple matches must fail, not choose a guessed item. After updating the
  module, reload its current version without reinitializing the existing state.

After the awaited before-observer, the adapter reads the actual clipboard again;
any intervening change stops before begin/claim/Paste. It then resets and reads
back the frozen payload, consumes the local seal exactly once, and makes no
awaited callback between claim and send. The final ticket claim uses the same
queue-state lock as queue mutations (lock order: runtime companion, then queue).
These guards prevent the reproduced observer/queue races. They do not provide
an OS-wide clipboard lock: an unrelated external writer can still race the last
read and native Paste consumption because CUA has no atomic clipboard+Paste API.

`weekly_execution_runtime.py` validates the sealed queue/source, resolves
continuation, runs the original preflight, persists a one-use ticket, rechecks
the current pending task/attempt/source and returns its payload. The JS sender
consumes this response directly in the same call. Old task IDs, expired
preflights, changed sources and duplicate tickets cannot send. A crash after
claim stays pending even if its UI effect is unknown. This guards calls using
the adapter; it is not a platform-wide CUA interceptor.

## Timeout, readback and questions

- A write/read slice budgets half the host timeout. No `Promise.race` abandons a
  live mutation. If the host blocks anyway, its result remains uncertain.
- For the observed 30-second native-table-cell route, group at most 3 queued
  items per host tool call, not 5. Each item still independently completes the
  existing fresh selection/preflight, one-use send and saved local readback;
  stop earlier when the remaining budget is insufficient. Resume only from
  persisted next-task state, never replay earlier items to refill a batch.
- `readSlice({items,readOne,checkpoint})` checks elapsed time before the next
  item, uses observed durations, and awaits each durable checkpoint. Without a
  checkpoint it reads only one item. Resume from persisted results, not index 0.
- After an ambiguous send, use `executor.audit` with a fresh postcheck and
  evidence that the call has settled, outcome was audited and no additional
  write occurred. The runtime persists the pending ticket across process reset.
  A correct result closes with no second send. A wrong result needs the existing
  failure review and a bounded recovery, not another `write` call.
- 120 seconds without effective progress returns `DIAGNOSE`; 300 seconds without
  new incident evidence returns `STOP_NO_PROGRESS`. These are checked on actual
  runtime entry, not only emitted by a planner. An outstanding write is still
  `AUDIT_PENDING` and never replayed. There is no background host watchdog.
- `diagnostic --evidence REF --finding TEXT` records a genuinely new source/UI
  finding, not a repeated screenshot or status message. It does not reset a
  pending task or authorize retry. Reused references are rejected.
- Context compaction or a model pause can itself cause `DIAGNOSE`; this is not
  proof of a browser fault. Do not blindly retry, alter the clock or reinitialize
  state. Check that no write is in flight, read the actual last-DONE and current
  targets against the persisted queue, and save fresh identity/text evidence.
  Only when the last-DONE result persists and the current task has attempt 0
  with its old text unchanged may `diagnostic` record that new finding and
  resume the current task. Any pending/uncertain attempt follows audit instead;
  never resend DONE tasks to recover from a context pause.
- Only continuation `user_action` items appear in `questions`; technical faults
  stay internal. After an actual necessary question tool call, record
  `question-sent --issue-id ID --evidence CALL_REF`. Identical questions are
  suppressed, not automatically answered. Missing facts get bounded lookup
  before user intervention; current business facts cannot use planned defaults.

Runtime CLI arguments precede the subcommand:
`python weekly_execution_runtime.py --state STATE --continuation REQUEST inspect`.
It writes one companion `STATE.runtime.json`, not per-field handwritten ledgers.
Observations and final saved/reloaded independent QA remain mandatory.

## Direct repair instead of rollback then rewrite

### Bounded installed batching

For a known stable route use `executor.writeBatch({tab,binding,observedBinding,
observeBefore,observeAfter,maxItems:3,estimatedItemMs:5000})`. It obtains the next
task from the real runtime, never a supplied task list. Each item retains the
one-shot write gates. A route/component/document/owner/period/binding boundary,
recovery task, unknown outcome or failed postcheck stops the batch. It uses half
the host budget and never cancels/retries a pending write. `writes` in this
batch summary counts completed sends only; inspect `stop_result.writes` for an
ambiguous additional send and audit it, never infer zero attempts from the total.

Final reads use `executor.readBatch({tab,plan,observeIdentity,readOne,checkpoint,
resume,maxItems:24,maxCells:128})`. The exact read plan contains schema
`weekly-readback-plan.v1`, `run_id`, an observed `artifact_revision`, `target`
with url/owner/period, the current `binding`, and items `{key,locator,cell_count}`.
It contains locators only, never expected values. `observeIdentity` returns actual
`OBSERVED` binding/target/revision plus their result refs. `readOne` returns
`OBSERVED`, item_key, observed_locator, observed_cell_count, observed.cells and
observed_result_ref; cells must cover the complete item. The durable checkpoint
callback saves the supplied serialized snapshot, rereads it and returns
`{durable:true,reference,sha256}`. Resume only from that saved snapshot/ref/hash.
Changed plan/epoch/revision, missing cells or noncontiguous prefix are rejected.
Plan item keys should map directly to the delivery inventory or its documented
subranges. Group visible cells from the same stable component in one bounded
item; no ad-hoc global DOM/runtime reads. See `test_batch_readback.mjs` for
synthetic API examples, not evidence to copy into a real run.

These APIs reduce model/host round trips, not required reads or UI writes. Their
simulated batch counts are not measured Feishu wall-clock savings.

For the current failed prose task only:
`python run_weekly_batch.py bounded-repair --state STATE --review REVIEW`.
The review uses schema `weekly-prose-bounded-repair.v1`, normal recovery fields
(`task_key`, `cause_changed`, `decision_ref`, `audit_ref`, `failed_route_key`,
`failure_evidence`, `safe_state_ref`, true `write_call_settled` and
`write_outcome_audited`) plus `safe_prose_observation` containing actual task,
scope, complete current text, selected span/start/end, full inline styles and
an `observed_result_ref`.

The current damaged span must preserve the original exact prefix/suffix and
style contract. Original final text, source, target and failure history remain
sealed. A new begin rechecks the audited preimage; the sender takes the original
final replacement. This shares the existing one-recovery limit. Already-correct
text and styles require readback only. Correct text with inverted single-span
bold may use the separate style-only review below. Changed surrounding user text, unknown styles or
mixed styles inside the replacement are rejected, not guessed.

## Style-only recovery and same-value span refinement

These are local review commands, not permission to use stale UI identity. If a
browser restart/reload changes the native target/zone, first use the separate
reviewed `runtime rebind` route in `screenshot-and-resume.md`. These style/span
commands themselves do not rebind or rewrite the old plan/state to make it pass.
The original scope, source/hash, final paragraph/styles and failure history stay
unchanged. Reviews are evidence assertions and require independent review of
actual UI evidence, not copied expectations. Never use these to convert a
partial/failed live run into a claimed full success.

For a current **failed** author/prose task whose entire text already equals its
frozen final text, approve one formatting-only recovery:

```bash
python3 '<skill-root>/scripts/run_weekly_batch.py' style-repair --state '<existing-state.json>' --review '<actual-style-review.json>'
```

Exact review schema (synthetic example; substitute actual evidence and scope):

```json
{
  "schema": "weekly-prose-style-repair.v1",
  "task_key": "report_prose",
  "cause_changed": "The precise final span has inherited bold; correct format only",
  "decision_ref": "review://independent-style-only-approval",
  "audit_ref": "audit://settled-original-send",
  "failed_route_key": "<exact frozen route_key>",
  "failure_evidence": "<exact latest failure.evidence>",
  "safe_state_ref": "ui://fresh-safe-target",
  "write_call_settled": true,
  "write_outcome_audited": true,
  "safe_prose_observation": {
    "task_key": "report_prose",
    "observed_scope": {"url": "https://example.invalid/report", "week": "9月W1", "anchor": "report_prose"},
    "current_text": "Label: body.",
    "selected_span_text": "body.",
    "selected_span_start": 7,
    "selected_span_end": 12,
    "observed_inline_style_runs": [{"start": 0, "end": 12, "bold": true}],
    "observed_result_ref": "ui://actual-current-text-selection-and-full-styles"
  }
}
```

This requires the exact original final span from the persisted original
preflight. Its expected style must be uniform with an explicit boolean `bold`;
only that span's bold may be inverted, with all other attributes and outside
styles unchanged. Empty spans, whole-paragraph replacement spans, mixed styles,
wrong text, changed scope and already-correct style are rejected. It shares the
one-recovery cap with other recovery types.

After approval, call the installed `executor.write` normally, with a fresh
precise selection and the same full observation fields as the safe observation
(plus the normal adapter-only UI binding). Do **not** manually call `begin`.
The companion returns `kind: "prose_style"` with the sole sealed `Meta+b`
action; the sender performs one `press`, no `type`, no clipboard, and returns
`value_writes: 0, format_writes: 1`. The runtime records action kind and the
actual full-paragraph final text/style evidence. A timeout is audited, never
replayed. A second failure cannot receive another recovery.

For the current **unattempted** same-value author/prose task, a separate review
can retain the first nonbold character and move only the start offset by +1:

```bash
python3 '<skill-root>/scripts/run_weekly_batch.py' span-refinement --state '<existing-state.json>' --review '<actual-span-review.json>'
```

Exact top-level fields are `schema: "weekly-prose-span-refinement.v1"`,
`task_key`, nonblank `cause_changed`, `decision_ref`, `audit_ref`,
`safe_state_ref`, `original_span`, `refined_span`, `safe_prose_observation`.
For the synthetic paragraph above, the two spans are exactly
`{"start":7,"end":12,"text":"body."}` and
`{"start":8,"end":12,"text":"ody."}`. The safe observation uses the same
fields as above, but actual selection is `[8,12)` / `"ody."` and actual full
styles must equal the frozen expected styles, here
`[{"start":0,"end":7,"bold":true},{"start":7,"end":12,"bold":false}]`.
For a bounded-update task, both review observations additionally retain the
normal `observed_target_identity` and `target_identity_result_ref` fields.

Only a frozen original `expected_selection_offsets` and a uniformly nonbold
original span qualify; old text must equal final text and original payload must
equal that selected text. Approval seals original/new span and evidence without
changing the original intent. Runtime-only offsets/selection/payload become the
shortened identical-text span. Fresh begin rechecks all text/style/scope and
selection; final postcheck still requires the entire original final paragraph
and styles. Approve/run/read back one current task before considering the next.
No future-task batch approval, repeated refinement, or stacked recovery after
refinement is supported. Failure stops for a separate diagnosis.

## Same-run settled failure isolation and repaired Paste transport

Use `run_weekly_batch.py approve-dependencies --state <existing-state> --review <review>` only with a current `weekly-dependency-review.v1`: exact state SHA, frozen task digest, same-run user repair authorization, complete dependency graph, and actual settled/no-additional-write failure audits. The graph must retain every required task, copy/structure barriers and same-component order. Pending, unknown or unaudited effects still block; an audited failed item may hold only its real dependents while disjoint work continues. A failed required item never becomes DONE/optional and the queue cannot report READY until all required tasks are DONE. Preserve existing receipts and attempt history.

For an exhausted sheet Paste failure after a real code repair, `transport-repair --state <same-state> --review <review>` allows one separately accounted dispatch, not a retry-counter reset. `weekly-transport-repair.v1` binds the latest failure, unchanged actual target preimage, current five-code hash set (`weekly_resume_guards.code_hashes()`), independent `PASS_LOCAL_REPAIR_CANDIDATE` evidence and current authorization. The supported replacement is a fresh actual native Paste menu item (`sheet-context-menu-paste`, role menuitem) resolved after clipboard staging via `resolveBinding(intent, context)`, returning the numeric current `pasteIndex` plus exact current menu/selection evidence. Never reuse a past index, text-span Paste binding or expired menu. Ordinary batch items resolve their own binding each time; the transport repair itself is single-write only. A changed helper hash invalidates the approval.

After reload, `native_copy_projection` may receive `completed_structure_receipts` keyed by an original DONE native structural task. Only the exact frozen deleted rows proven by that task's hash-bound actual postcheck are projected out of the old target tree. Missing unrelated records, changed source history, reordered children or absent receipts remain errors. This avoids treating legitimate completed cleanup as corruption without redoing it or weakening the history boundary.

Resume acceptance must exercise the complete real-state `Runtime.rebind` path on a read-only clone, not only a projection helper or synthetic receipt. Keep raw native payloads and actual rich HTML unchanged. A serializer's omitted empty/default fields may be treated as equivalent only by the installed narrow adapter with matching native structure and rich-HTML semantics; never globally trim text, erase optional attributes, or rewrite fresh evidence to look old. Preserve real blank lines from observed native DOM lines and parse timezone-qualified UTC `Z` timestamps as UTC, not local time. Receipt field aliases are schema compatibility, not permission to invent missing identities.

### Already-correct native cells: verify without rewriting

Before attempting selection on the current frozen native-cell task, check whether `expected_old_text == expected_text`. If so, obtain a fresh complete actual postcheck (including exact cell/record/zone, text, all styles and current controller binding). Only a fully matching, outstanding task with zero attempts, no failure/repair history and no unsettled runtime operation may use `run_weekly_batch.py reconcile-existing --state <same-state> --review <review.json>`. The `weekly-reconcile-existing.v1` review binds current state SHA/task digest, same-run authorization, task key, frozen source SHA, exact current controller binding, hashed actual observation and explicit readonly authority. The receipt says `completion_mode: verified_existing`, keeps attempts at zero and creates no selection, ticket or dispatch evidence. Final completeness and later integrity checks still include this task. A matching visible number alone, stale observation, mismatched style/identity, changed value, prior failed send or unresolved operation cannot use this path. Never mark the seven similar-looking cells DONE from one sample.

### Automatic focus restoration before preflight

With the user's scoped authorization, the caller may invoke `restoreWeeklyFocus` from `scripts/weekly_ui_focus.mjs` before business preflight. It uses the retained native Chrome handle and original full title/URL, fresh native tab indices and bounded identity readback; it does not navigate, close tabs, alter queues or perform business input. Only the exact recoverable Chrome changed-state instruction permits one fresh re-observation; total focus clicks remain at most two, and an already restored page gets no extra click. Ambiguous tabs, disabled/unknown states, wrong URL or other errors stop business input. Never insert this recovery between a claimed ticket and its business dispatch.

Chrome fullscreen may expose a literal ellipsis in the window URL while the same fresh native AX contains a complete address bar. The helper accepts only the unique address bar in Chrome's primary toolbar, together with the exact selected target tab/title; complete conflicting header/address URLs still reject. Page-body text or a background tab's `url()` is never foreground evidence. A successful archived AX parse is a parser regression, not proof of a new live focus restoration.

### Supplemental native tags after a completed main batch

An `existing_draft` supplemental plan containing only previously unqueued, disjoint native-tag rectangles may reference `weekly-parent-completion.v1` through `parent_completion`. Use the installed `weekly_parent_completion.py` validation via the normal batch runner; do not remove the profile, fake refreshed fields, reset the completed queue, or treat the parent as whole-delivery acceptance. The descriptor pins the parent state/runtime and actual native snapshot hashes plus scope revision. Validation checks the completed source-backed coverage, every required receipt, matching owner/document/cutoff/period, quiet and internally consistent event/ticket ledger, stable record identity, observed per-cell native validation and non-overlap. The child still needs its own current preflight, one-use writes, saved/reloaded native readback and final acceptance. Keep the parent bytes unchanged. An incomplete supporting consumer or unverified control release remains separately disclosed; inherited field coverage does not hide it.

## Release test

Run `scripts/verify_execution_release.py --output <new-report.json>` using the
available Python. It executes historical validators, Python queue/runtime
tests, actual Python-to-JS bridge integration, and mocked CUA sender failure
injections. It reports hashes and measured test durations. These tests prove
code behavior against fixtures, not real Feishu layout, network latency or
browser/controller release. Test real-host behavior only in a safe isolated
fixture or the next naturally authorized run; never inject faults into a formal
weekly report.
