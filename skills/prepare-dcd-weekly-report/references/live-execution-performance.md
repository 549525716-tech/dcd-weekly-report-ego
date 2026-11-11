# Live Feishu Execution Performance and Recovery

> 历史实现参考，非当前现场执行入口。本文件记录旧 Chrome/CUA、原页复制或当时的运行约定；这些浏览器/复制/绑定/模型调度步骤在团队版中禁止直接执行。仅复用不冲突的数据冻结、原生格式、一次性发送、失败审计等通用门禁。当前唯一入口为 ../SKILL.md，独立副本协议与 browser-session-lifecycle.md 优先；旧本地测试或旧成功记录不证明 Ego 完整流程已适配。

Use this reference only for live Feishu weekly-report updates. Its purpose is to keep browser overhead visible, separate reasoning from execution, and stop unsafe retries before they damage the report.

## Role routing

The role policy is in `../config/model-routing.json`. All needed roles inherit the current communicating session's model and reasoning effort. Actual spawn calls omit `model` and `reasoning_effort`; `inherit` is a policy marker, never an ID. These are task roles, not an app-global or current-thread model change.

| Role | Model | Owns | Must not do |
| --- | --- | --- | --- |
| Decision / fault review | Inherit current session | Resolve scope, conflicting sources and formulas; approve the frozen replacement map; diagnose one captured failure and approve its bounded recovery | Operate the live editor or silently change approved targets |
| Executor | Inherit current session | Retrieve fixed sources once, run deterministic calculations/scripts, prepare payloads, perform approved UI writes and collect receipts continuously | Invent business definitions, recompute differently while editing, try unapproved key/paste combinations |
| Independent QA | Separate actor, inherit current session | Check evidence, calculations, saved/reloaded values, native format, exact rows, history and section 4; return pass or precise defects | Author the original decision, implement its own fix, edit the live document, or accept the executor's success claim without evidence |

These are eligible roles, not a mandatory roster. Apply `cost-aware-orchestration.md` and `plan_weekly_run.py` first. The current session may own a substantive Decision role; delegate only when the scope actually needs a separate business decision or fault assessment. Explicit approved amendments and deterministic arithmetic do not require another approval agent. Never claim that loading this Skill switched the current conversation's model.

At dispatch, use the plan's `spawn_args`, which omit model/effort under inheritance. Record the returned agent ID and actual dispatch reference; attach observed model/effort metadata when exposed. Otherwise record the inheritance request with unknown actual fields, not a guessed identity or a model inferred from the role name. Only legacy explicit fixed profiles require their exact runtime-available IDs/efforts. If the real spawn operation is unavailable, pause that dependency; do not silently override inheritance with another model. Loading policy never changes the current model.

Keep one persistent qualified, authorized UI controller for the entire serial run. If no holder exists, dispatch one inherited-session executor. An existing safe authorized holder does not need replacement solely because its model metadata is unknown or differs from an old fixed rule. Read `browser-session-lifecycle.md` before a real dispatch. The same executor normally prepares and writes; separate inherited-session data work is optional only when it overlaps useful work. Pass frozen paths and a bounded change envelope with `fork_turns: none`, not the whole conversation. Fault review/QA normally consumes raw source references and saved readbacks without taking the write lease, repeating source acquisition or rechecking successful local checks without a discrepancy.

Only one agent may hold the UI lease: record controller agent, browser/tab, current transaction and last confirmed state. Before transfer, finish or stop and audit the pending transaction, release the old controller, then let the new controller obtain fresh visible target evidence. QA may take a read-only lease only after execution releases it. Do not hand off halfway through an uncertain paste.

Use `run_weekly_batch.py` as the local dispatch entry and `write-primitives.md` for actual operation semantics. The runner calls the existing checker with frozen fields and persists task progress/failed routes; a follow-up cannot silently supply an empty ban list or replay a completed task. It does not invoke browser APIs or prove observations. The first representative action must visibly work before copying the same method across multiple tables. Neither an executor's completion sentence nor input-clipboard equality proves the output.

## Task envelope

Before browser mutation, give the executor:

- exact document URL and visible title;
- source template week and target week;
- immutable historical blocks and section 4 boundary;
- exact replacement map for sections 1-3;
- for every fixed point, its value class (`month_static`, `cutoff_dynamic`, `weekly_dynamic`, or `structural_cleanup`), visible anchor, copied value, action, and expected final value;
- expected table row counts and reconciliation checks;
- stop conditions and recovery target;
- stage time budgets.
- browser-session registry path, existing physical tab IDs and document identities, and the rule to retain report/planning tabs across phase and agent handoffs;
- frozen source hashes/entry selectors, operation recipe IDs and the shared blocked-route note; expected data and observed output are separate sources;
- a foreground-write token for every app-global paste: active Chrome title/URL, target document or sheet, exact caret/cell/range, payload fingerprint, expected effect, and forbidden destination.

If any item is unresolved, stay read-only.

## Foreground ownership and paste transactions

Browser tab identity and operating-system focus are separate states. A tab-scoped screenshot or locator can succeed while an app-global paste still goes to a different foreground tab. Never infer foreground ownership from a stored tab object.

For every app-global clipboard write or paste:

1. Bring the intended target to the foreground through a supported visible-UI path.
2. In the same interaction state, verify the active Chrome title and URL and the exact target anchor: main-editor block/caret for a document, or sheet tab plus selected cell/range for a sheet.
3. Record a short unique payload fingerprint. For tabular data, use first ID + last ID + row count or a run-specific note; for report prose, use section + final current value.
4. Paste once.
5. Immediately verify the expected target effect and check the known forbidden destination for zero occurrences of the fingerprint.

If the result is missing or uncertain, do not try alternate modifier keys, clipboard methods, or a second paste. Audit the intended target and the last foreground document first. A retry is allowed only when the fingerprint is absent everywhere, the target foreground state has been re-established, and the retry cannot duplicate rows or paragraphs.

Prefer one rectangular batch paste into a resolved cell/range over row-by-row typing. A name box is safe only after its exact visible identity and active focus are verified; never use a generic input selector or assume that filling it navigates instead of editing a cell. Otherwise use a freshly grounded cell selection and verify the resulting range. Do not append missing merchant rows unless separately authorized; the default drop-review workflow updates existing rows only.

## Feishu embedded-sheet numeric write path

Apply this narrowly to replacing numeric values in an existing embedded-sheet canvas. The full-week rich-block copy and WPS formatted merchant-table transfer remain separate workflows.

Observed failure modes: native paste sometimes supplied earlier clipboard content, direct typing appended to a cell's old value, and changes visible in an editing view were absent after reopening the same URL. These observations do not establish a server rollback or a specific clipboard race. Do not treat a local view change as persistence.

1. Freeze the exact rectangular values, dimensions and column display rules before editing. Resolve target URL, current-week block ID, embedded sheet and range together. Enter sheet mode, exit cell-text editing, and select the full range using the visible name box when available.
2. Use the target browser session's supported clipboard API. Write the frozen TSV and read it back for an exact preflight match. This read is input verification only.
3. Open the sheet's own context menu on a grounded cell in the selected destination; click its visible Paste item once. A previously observed selector such as `#sheet-context-menu-paste` may be reused only while it identifies that page menu. Do not use the OS Edit menu, native `App.paste`, OS select-all/copy/paste shortcuts, or `typeText` as an interchangeable fallback for this canvas.
4. Check the selected range and neighboring cells locally, then observe the sheet's saved-to-cloud/current signal. Do not press arbitrary extra commit keys to force a missing save.
5. Collect persisted readbacks in the artifact's final verification batch: reload the retained tab once after its writes are saved, relocate the target-week block/sheet, and read all changed ranges from visible cells or formula-bar values. Do not close/reopen or reload per range. A sheet-menu Copy is not independently reliable when the session clipboard can still contain the input; require matching visible read evidence. Never reuse the clipboard input as the readback. An unfamiliar component may receive one bounded save/reload test before bulk use; reuse that tab afterwards.
6. Record saved/reload/readback timestamps, target identity, actual matrix and an evidence reference. Run `scripts/validate_sheet_write_receipt.py --receipt <receipt.json>`. Explicit template rounding is allowed, appended digits, unit changes, extra columns and missing readbacks are not. This checker validates supplied evidence consistency; it cannot itself prove a browser action occurred.

One saved/reloaded commercial four-column row has been observed to pass this route. Do not generalize that evidence to merged cells, multiline tables, rich formatting, another browser backend or every report. Validate each new component/shape with a bounded transaction and its own saved readback.

On the first ambiguous canvas write, stop mutations and send the decision/fault-review role the target/range, frozen payload, visible selection, action and observed result. Do not spend the stage budget trying different keys or paste methods. A retry requires an audited no-duplicate state and an explicit recovery decision. Proof from a test block is not evidence that the formal report is complete.

For prose, keep the original inline emphasis and paragraph/list structure. Confirm the exact target and selection before replacement; whole-paragraph fill can inherit the initial bold style and is not acceptable when only the label was bold. Read text and style after the bounded replacement. Do not search the entire document for an ambiguous short number or globally replace it.

Do not guess document-end/paragraph-end keyboard semantics. For an append or short number replacement, use the rendered target block and a supported selection operation, then read the actual selection's block, offset and text before writing. A wrong caret location is a failed navigation, not permission to type. A virtualized block requires one grounded relocation, not repeated off-screen locator retries.

## Ordered live states

Use these states in order: `PREPARED -> COPIED -> AUTHORED -> SYNCED -> VERIFIED`.

- `PREPARED`: data and payloads are frozen; no UI calculation remains.
- `COPIED`: TOC order is `[target_week, source_week, next_historical_week]` and source history is intact.
- `AUTHORED`: target sections 1-3 pass localized checks before leaving the report.
- `SYNCED`: each supporting sheet passes its own range/fingerprint check and the report has zero cross-document residue.
- `VERIFIED`: after saved signals, reload each dirty document/sheet in its retained tab and check the full current-week structure, prose and inline style, numeric and rich tables, history/section 4 and supporting ranges from those refreshed views. Saved signals alone are insufficient. Use one final reload per dirty artifact revision followed by batched localized reads, not one reload per sentence. A specific repair invalidates only that artifact and its dependent checks.

Do not interleave phases. In particular, do not switch to supporting sheets while report authoring is still partial, and do not return to report data editing after sheet synchronization except to repair a specifically audited defect.

## Latency budgets

Track elapsed time by stage and report the first budget breach instead of silently waiting. Budgets are diagnostic targets, not evidence that a progressing operation failed; a time overrun does not authorize a fresh tab, repeat paste, or restart of completed work. Stop conditions involving missing/ambiguous effects still apply.

| Stage | Normal budget | Stop or switch when |
| --- | ---: | --- |
| Inventory and bind existing document tab | 20 seconds | 30 seconds without a readable page; audit before considering a new tab |
| Confirm editability | 10 seconds | 30 seconds or one browser-session reset |
| One full DOM/snapshot inspection | 15 seconds | Do not repeat unless the page structure materially changed |
| Native weekly-block copy/paste | 60 seconds | 90 seconds, missing rich payload, or focus loss |
| Batch section 1-3 text updates | 3 minutes | First ambiguous/wrong effect: stop the failing route before another field uses it |
| Two formatted vehicle tables | 2 minutes | Paste becomes screenshot/plain text or row counts cannot be verified |
| Observe saved/current signal | 30 seconds | No saved/current signal after 45 seconds; investigate without arbitrary commit keys |

One full-page snapshot is normally sufficient. After stable block identifiers or visible anchors are known, update only the approved fixed-point map and use localized reads, targeted screenshots, or the editor's current focus. Repeated full-page snapshots and broad searches for arbitrary short text are performance defects. Final verification time scales with actual changed ranges; do not restart that batch because it exceeds the save-signal budget.

Use one targeted verification after each write transaction, including values, affected structure and a template style sentinel. This is cheaper than delayed whole-document repair. For a successful tab-scoped sheet-menu paste, do not switch to and rescan the whole report after every range; check cross-document residue in the final batch. App-global or ambiguous writes still require the immediate intended/forbidden-destination audit above. Root should not repeat each successful check before independent QA; inspect live state only for an ambiguous result or a specific fault decision. When a format route has not yet worked, verify the first range before applying it to three more ranges.

## Edit-mode preflight

Before selecting or typing:

1. Verify the visible document title and current weekly headings.
2. Check whether the document is already in edit mode. A top-bar `编辑` control may open a mode menu whose selected item already indicates edit mode; do not click the selected item again merely to prove editability.
3. Use the cheapest localized signal available for the intended source block. Avoid repeated locator calls against off-screen virtualized Feishu blocks when they stall.
4. If the browser control session resets while confirming editability, inventory and rebind the same physical tab once, then use only the controller's supported visible-UI path: a fresh localized DOM read followed by one targeted click, or one screenshot followed by one coordinate click. Do not close/reopen for a lost handle, run another full-page scan, use page-script mutation, or switch to an unapproved controller. If the same stage resets twice, stop the live run in read-only state and report the browser-control blocker.

Do not begin data analysis again during this preflight.

## Native copy/paste gate

- Select the entire prior-week block while keeping focus inside the Feishu editor. After the initial content click, do not mix directory navigation, block-handle menus, and refocusing locator calls into the same selection.
- Copy only when the selection begins with the prior-week heading, ends with section 4, and excludes the next historical week.
- A successful full-week copy must expose a rich Feishu record payload (for example `docx/record`) plus HTML/plain fallbacks. A single-block payload, empty text, or plain text alone is not sufficient.
- Create exactly one insertion point above the source block and paste exactly once. Verify the duplicate's four sections and the untouched source before editing fields.
- Rename the duplicate heading first and require the TOC prefix `[target_week, source_week, next_historical_week]`. A visible duplicate inside or below the resolved source week is a failed copy, not a partial success.
- If selection, clipboard, or paste causes a browser-session reset, do not guess whether the action completed. Rebind the retained tab read-only and audit the visible document first; follow the lifecycle exception gate if the physical tab is genuinely unavailable.

## Recovery gate

Do not use repeated keyboard Undo after a malformed multi-block paste. Undo focus can move to another editor state and roll the live document back farther than intended.

For a malformed paste:

1. Stop all field updates and record the visible document state.
2. Audit Feishu version history read-only.
3. Identify the last version that visibly contains the expected current week, prior week, historical week, tables, and section 4.
4. Restoring a whole-document historical version overwrites later edits and requires action-time confirmation naming the exact version and effect.
5. Restore once, then verify the current/prior/historical blocks and saved state. Do not chain restores or keyboard undo.

For an ambiguous cross-document paste, first search both the intended target and the last foreground document for the payload fingerprint. If the fingerprint is present in a forbidden destination, stop retries and remove only the verified residue before any further mutation.

If further copy/paste experiments are necessary after a recovery, use a dedicated duplicate/test document or an explicitly authorized test block. Do not repeatedly experiment on the only live weekly report.

## Completion and performance handoff

Alongside the normal weekly-report handoff, include:

- elapsed time for connection, copy, field updates, tables, and save verification;
- any budget breach and its root cause;
- retries performed and why they were safe;
- paste transactions that were ambiguous, duplicated, or blocked, including the payload fingerprint and destination audit;
- tab creation, rebind, same-tab navigation/reload and close counts, each with a reason; identify any isolation fallback and confirmed tab loss separately;
- the result of `scripts/validate_browser_session_ledger.py` and any lifecycle policy violation; never omit actual churn to make the ledger pass;
- the result of `scripts/validate_live_run_ledger.py` for the final dynamic week code, TOC order, foreground paste transactions, duplicate/residue checks, section 4 boundary, and saved signal;
- final status (`completed` or `partial`) based on visible saved evidence, never on task duration alone.
