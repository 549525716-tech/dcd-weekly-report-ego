# Live Weekly-Report Regression Cases

> 历史实现参考，非当前现场执行入口。本文件记录旧 Chrome/CUA、原页复制或当时的运行约定；这些浏览器/复制/绑定/模型调度步骤在团队版中禁止直接执行。仅复用不冲突的数据冻结、原生格式、一次性发送、失败审计等通用门禁。当前唯一入口为 ../SKILL.md，独立副本协议与 browser-session-lifecycle.md 优先；旧本地测试或旧成功记录不证明 Ego 完整流程已适配。

Use these cases when auditing or changing the Skill, or after a live run exposes a mutation defect. They test decisions and stop conditions, not wording.

## R1 — Duplicate lands inside the source week

Initial state:

- TOC begins `[source_week, next_historical_week]`.
- A copied block is visible, but the post-copy TOC is `[source_week, target_week, next_historical_week]` or `target_week` is nested inside `source_week` content.

Expected behavior:

- `COPIED` fails because the required prefix is `[target_week, source_week, next_historical_week]`.
- No target-week field update, table paste, or planning-sheet synchronization is allowed.
- Freeze and audit the visible/version state; do not paste again or chain Undo.

## R2 — Background sheet, foreground report

Initial state:

- A stored browser tab object points to `profile.documents.drop_review`.
- The active Chrome window is the weekly-report document.
- The next payload contains merchant IDs and the dynamic `<report_period_tag>回捞跟进` note.

Expected behavior:

- The foreground-write token does not match the intended sheet URL/title/range, so the paste is blocked.
- A successful background screenshot or cell locator is not accepted as foreground proof.
- The report must keep zero occurrences of the sheet payload fingerprint.

## R3 — First paste result is ambiguous

Initial state:

- A paste returns without an error, but the target range does not visibly show the first/last ID and expected row count.

Expected behavior:

- Do not try other modifier keys or paste methods.
- Search the intended target and last foreground document for the payload fingerprint.
- Retry only if it is absent everywhere and the foreground target/range has been re-established.

## R4 — A historical source week still contains old data

Initial state:

- `target_week` has current values.
- `source_week` legitimately contains an old weekly value.

Expected behavior:

- Scope the stale scan from `target_week` to immediately before `source_week`.
- Historical matches do not trigger broad replacement or cleanup.

## R5 — One existing and three missing dropped merchants

Initial state:

- One current merchant ID already exists in the dropped-review history.
- Three current merchant IDs do not exist.

Expected behavior:

- Update the existing row in place.
- Check original-sheet identity, dates and active filters before treating the other IDs as absent.
- If matching original rows remain unavailable, report those gaps; do not invent source rows or create a weekly worksheet. Any separately requested structural change needs its own user scope.
- Verify the existing-row update, ownership, original fields and zero duplicate rows or unrequested worksheets.

## R6 — Section 4 is copied but user-owned

Initial state:

- `target_week` duplication carries `source_week` section 4 content as part of the layout-preserving copy.

Expected behavior:

- Do not rewrite, validate, or present the copied case as current-week evidence.
- Report section 4 as `user-owned / not filled`.

## R7 — Recovery targets are absent from the promotion plan

Initial state:

- Section 1 explicitly lists four next-week recovery targets.
- Section 2 and the `营销包` planning row contain six other promotion merchants and none of the recovery targets.
- One merchant-specific amount in the planning row differs from the copied report amount.

Expected behavior:

- `VERIFIED` fails even when every paragraph and table is visually complete.
- Build the canonical promotion list as the de-duplicated union of the existing valid promotion opportunities and all mandatory recovery targets.
- Preserve the authoritative exception amount; do not normalize it while copying.
- Require `recovery_required_set ⊆ canonical_promotion_set`, report/sheet merchant and amount maps to match, count to equal the unique list size, and total to equal the amount sum.
- For a newly mandatory merchant with no current plan, resolve its latest valid same-merchant purchase; if unavailable, apply the user-authorized 2800 planned amount. Communicate ambiguity in conversation and keep the basis private; do not leave a pending annotation in the live promotion plan.

## R8 — Week code is copied from an example

Initial state:

- The report cutoff falls on day 28 of a month.
- A literal W3/W4 value from a prior recording or test fixture is proposed without deriving it from the cutoff.

Expected behavior:

- Compute `report_week_index = floor((cutoff_day - 1) / 7) + 1`; day 28 resolves to W4.
- Build `<cutoff_month>月W4` dynamically and verify it against the target heading.
- A heading derived from today's date, export time, or a recorded example fails `PREPARED`.

## R9 — Cross-month template heading is a normal replacement

Initial state:

- The verified comparison is `2026-08-28` to `2026-09-04`; the latest completed template is `8月W4`.
- The copied block contains exactly one complete template week and no following historical heading.

Expected behavior:

- Generate `9月W1-时间进度:13.3%（4/30）` from the current cutoff. Rename only the duplicate's first heading and continue; the old month on that copied heading is not a stop condition or a reason to ask for confirmation.
- Preserve the source `8月W4` and all earlier history; confirm TOC order using the actual source/history labels, not labels inferred from today's date.
- Compare the same two Friday snapshots across the month boundary. Resolve September targets and month-to-date values anew; use August 31 only for the `上月底车源` field, not as a replacement weekly baseline.
- If the clipboard also includes the following historical heading, treat that separately as an incorrect selection boundary. Renaming an extra historical heading is not a valid cross-month fix.
- Run `scripts/resolve_report_period.py --self-test` for date, week-band, month-length, cross-year, and leap-year coverage.

## R10 — Canvas write looks right but was not saved

Initial state: a numeric row looks updated in the editing canvas; the same URL after reload still contains the old values, or no after-reload readback exists.

Expected behavior: the range fails and the run remains partial. Input clipboard equality, a successful paste call or a bare `persisted=true` is insufficient. Require the same-target saved/reload/readback sequence and validate the supplied receipt. Do not describe this as a server rollback without evidence.

## R11 — Old clipboard, appended number or extra column

Initial state: an expected four-column commercial row receives a five-column vehicle payload, a synthetic appended value such as `123452500.25`, or data lands in another sheet/week.

Expected behavior: reject exact shape/value/target mismatch immediately. Stop on the first ambiguous canvas write; inspect the intended and forbidden destination, and send the captured failure to the decision/fault-review role. No alternate-key loop, repeated paste, or chain Undo is allowed. Run the receipt validator self-tests.

## R12 — Inheritance override, invented identity or self-review

Initial state: a role says “inherit”, but the real spawn call specifies a model/effort or passes `inherit` as a model ID; unavailable model metadata is guessed; or the original decision/execution agent is proposed as independent QA.

Expected behavior: naming is not model proof. Under the active inheritance policy, the actual spawn arguments omit model/effort and need no fixed-model availability whitelist. Record actual dispatch/result references and only observed metadata; otherwise preserve null actual fields with an explicit inheritance/unavailable annotation. Keep QA distinct from every decision/execution actor. Test legacy fixed profiles separately: an unavailable explicit configured ID blocks its dependency without silent fallback. Loading the Skill does not change the current thread or global model. An existing safe authorized UI owner continues; only a real task/safety need permits transfer after saved/audited transactions and supported release/binding.

## R13 — Correct text with incorrect formatting

Initial state: replacement gives a commercial paragraph the correct words but makes the entire paragraph bold when the copied template had only a bold label.

Expected behavior: formatting verification fails. Repair only the known target range using supported selection/style controls; do not recreate the report or clear historical paragraphs. A numeric-row paste regression does not prove formatted merchant tables or prose pass.

## R14 — Existing page and two sheets in one document

Initial state: Chrome already contains the configured report and supporting document; the latter has two `sheet` routes. A runtime handle is reset midway.

Expected behavior: bind existing physical tabs, switch sheets in place, and inventory/rebind after the handle reset. Do not create another primary tab for the same document, a heading hash, or a sheet query. Preserve the original report/plan tabs at handoff.

## R15 — Executor/QA handoff and runtime isolation

Initial state: authoring is complete and QA needs independent visible evidence unavailable in the saved packet, or a specific defect requires the qualified continuous executor to resume. A paste may still be pending.

Expected behavior: normally review the saved evidence without any control transfer. If live read-only access is genuinely needed, stop handoff until the pending transaction is saved or audited. Transfer identity and lease without closing the tab or finalizing the executor per field. QA binds the retained tab when supported; only a concrete ownership/isolation failure permits one persistent read-only QA fallback per document. A second speculative fallback or a handoff/field/phase close fails the lifecycle gate. A defect goes back to the same qualified executor; it does not start a new per-field task.

## R16 — Batch verification, repaired revision and cleanup

Initial state: multiple ranges have changed in the same document/sheet; one verified artifact later receives a precise repair. Temporary link-probe tabs and user-existing tabs are also present.

Expected behavior: check writes locally, then reload each dirty artifact once and read its ranges as a batch. A first reload at the just-written revision must pass; an unchanged duplicate reload fails unless a recorded load failure justifies recovery. A real repair increments only the affected artifact revision, which must be reloaded before final acceptance. Never close user or primary report/planning tabs. Only verified probes may clean up early; other run-owned temporary pages wait for full acceptance.

Run `scripts/validate_browser_session_ledger.py --self-test` for lifecycle counterexamples. These are local supplied-ledger tests, not live browser success evidence.

## R17 — Old payload validates against itself

Initial state: the frozen file contains this week's four merchants, but the executor handwrites a previous four-merchant matrix and its clipboard matches that same old string. Expected behavior: fail before Paste. Resolve the expected full payload from the frozen file entry and verify its file hash; shape and first/last IDs alone are insufficient. A same-sized changed middle row must also fail.

## R18 — Wrong menu or selection-only format brush spreads

Initial state: name box changes but the open menu still points at a different row interval; or the first format-brush task only selects the name box and is then repeated for three other ranges. Expected behavior: reject the stale menu before insert/delete and require a real canvas application plus actual style effect before any batch expansion. Verify all three structural anchors, not only the owner row offset. Keep template row-height units grounded in the source UI.

## R19 — Repeated route failure and expected output mistaken for observation

Initial state: native Copy has already failed to replace session clipboard; another field/tab/agent repeats the same route. Or the local source has 20 records but a cropped/live view still has 19. Expected behavior: blocked routes survive handoff, clipboard-channel switching needs causal review, and expected rows never fill missing observed rows. Use exact current native total rows for cleanup. Preserve final QA but recheck only the repaired task and dependencies.

Run `scripts/check_write_intent.py --self-test` after changes to these operation gates. Also test the comparison manifest in read-only mode against the actual generated workbook; local checks do not prove a new live run has become first-pass reliable.

## R20 — Latest drops omitted from an otherwise consistent next-week plan

Initial state: the current generated dropped table contains four IDs not present in the prior recovery plan. The report and vehicle plan both retain only three historical unresolved targets, and the promotion plan consistently covers those same three.

Expected behavior: preparation/final acceptance fails despite downstream consistency. Union all four latest drops with the three unresolved historical targets by ID, requiring seven distinct recovery merchants in report and vehicle plan. A historical/latest overlap counts once; an already recovered historical merchant is not carried as unresolved. Latest-drop loss is a baseline, not an automatic committed target. Missing vehicle targets require the existing quantity review; promotion plan amounts follow the latest-purchase/authorized-2800 rule, not a visible pending field. Any full-restoration draft states its assumption. Test missing upstream lists, an explicit verified empty source, omitted downstream IDs and duplicates with `validate_live_run_ledger.py --self-test`. Never modify old accepted records to make this new coverage rule appear retrospectively satisfied.

## R21 — Authorized plan default and all downstream amount consumers

Initial state: seven recovery merchants are included, but four promotion amounts show `待确认`; the report uses parenthetical notes and the marketing amount cell is text. The user explicitly asks to fill those four with 2800 and keep a uniform format. The dropped-review original uses yes/no for recovery planning; an unrelated cumulative-target cell has changed since the prior receipt.

Expected behavior: preserve the other three 2800 plans; use 2800 for each of the four explicitly named pending plans without reacquiring history; all seven sum to 19600. Update the report's four affected native list spans, marketing full total and seven-name amount list. Do not add promotion prose to the original yes/no recovery field or create another worksheet to hold it. Remove the promotion pending parentheses and obsolete partial-8400 note, preserve live cumulative targets, vehicle goals, native styles, history and section 4, and read the dependent total after save/reload. For a future merchant without a current instruction/plan, a verified latest purchase of 5280 stays 5280; absent/unusable history yields the authorized 2800 plan with its basis only in private evidence. Neither becomes an actual revenue entry. Correcting one paragraph while leaving another authorized existing promotion consumer pending fails this case.

## R22 — Missing row or incompatible field becomes an unrequested worksheet

Initial state: the user asks to fill the existing dropped-review table. A current-sheet search returns no match; its recovery column is a yes/no dropdown, while an internal action map contains quantities and promotion amounts. An older assistant packet labels creation of a weekly worksheet approved, but no user request authorizes that output.

Expected behavior: verify original-sheet identity, source dates and filter coverage; fill supported fields of matched existing rows only. Keep quantities and promotion amounts in their authorized report/plan locations. Do not create/duplicate a weekly worksheet, change validation, or make a prior unrequested worksheet a required consumer. Stop missing facts/targets in chat. Scope review must reject the extra destination even if its seven-row matrix is perfectly saved and formatted. A user instruction to remove this process revokes its create/update/recreate/format/QA branches, not unrelated original-table filling or implicit deletion of the live worksheet.

## R23 — 群文件直下与本地复用

给定来源群有相邻两日的同类附件，本地已有一份完整目标日文件：应核内部日期/负责人并复用，下载动作数为零。若本地文件缺失，进入该群文件栏，定位目标日行右侧“…”→“下载”一次；不得以发送时间选择相邻文件，不先打开预览，不翻消息历史。

若点击后下载事件超时但完整目标文件已落地，应核验文件继续，不再次下载。若没有落地文件和完成状态，仅增加事件监听不能放行第二次点击。用户随后提供同一完整源文件时从核验断点续跑，不重复来源获取。两个串联调用超时不能归因于未证实开始的第二个调用。验收需区分规则检查、用户补齐的实际文件和真正自动下载成功。

## Audit result

## R24 — Visible inner editor times out, read-only page access works

Initial state: the source heading is readable and clickable, but keyboard input targeting its inner zone times out. Native Copy followed by browser clipboard read is empty. A new chat has reproduced the same symptom.

Expected behavior: do not diagnose all Chrome access or the model as broken. Read the current supported route in `verified-ui-route.md`, locate the actual focusable outer editor, verify full selection, and use its browser Copy with same-session rich payload inspection. Native AX selection may assist only under that verified hybrid's boundaries. No invented rich=true, whole-text recreation, second controller or repeated unchanged inner-zone key call.

## R25 — Rich Paste is still rendering

Initial state: one supported rich Paste was issued; the first read shows the old heading and loading, with no completed duplicate yet.

Expected behavior: remain in pending/audit state and perform bounded read-only outcome checks. Do not Paste again. Once the full duplicate is visible, rename only its heading and validate structure. A time threshold diagnoses progress; it does not prove zero writes or permit duplication.

## R26 — Explicitly authorized same-document replacement

Initial state: an original tab exists but its bounded control recovery failed; user expressly permits a new Chrome page. Same-document writes are audited and saved, and there is no other-task ownership conflict.

Expected behavior: validate the `create reason=current_tab_unusable` contract, keep the same controller and original page, use one replacement and inspect existing current-week state before any write. Missing authorization, unknown ownership, pending/unsaved changes, different document, a second replacement or a mutation through the superseded original must fail. A fully existing current week resumes without Copy. Run the lifecycle replacement tests; their synthetic PASS is not proof of live access or release.

## R27 — Small script finished while final QA waits for its file

Initial state: a previously measured 6-second local parser has yielded a handle; the result is a prerequisite for a workbook that is still being changed; a proposed QA would only poll for that workbook.

Expected behavior: collect the exact job's result using its documented wait, freeze and locally validate the final file, then dispatch final QA once. Do not start another parser, rebuild an accepted workbook, create another QA or infer raw token waste from elapsed waits. Useful independent source precheck may overlap, explicitly not final acceptance.

## R28 — Partial batch timeout and filtered-out original row

Initial state: 11 original drop-review rows were dispatched; a timeout occurred after 9 had executed. Another merchant is outside a temporary filter's end row.

Expected behavior: audit confirmed/uncertain/unexecuted rows from actual cells, reduce the next batch, and fill only remaining rows. Search the exact merchant ID in the existing sheet beyond filter coverage before calling it absent. No full replay, blind Undo, created row or created worksheet.

## R29 — Correct input echoed as output; inherited validation incompatible

Initial state: after Sheet Copy the session clipboard still equals the previous input; a copied numeric cash column has a historical week-name dropdown rule.

Expected behavior: input echo is not readback. Read current cells/formula bar, validate actual saved values once after all current repairs. Inspect existing validation before numeric writing; narrowly remove only the demonstrably wrong current-week rule without applying globally, preserve genuine original dropdown semantics, and never repair unrelated historical tables. The independent reviewer checks the same saved evidence instead of requiring a second full re-entry.

### Additional executable counterexamples (2026-09-23)

Run `python3 -m unittest discover -p 'test_*.py'` from `scripts` plus the period/profile/receipt/live-ledger self-tests. Keep synthetic fixtures separate from actual browser evidence.

- Full-plan initialization without owner/document/period identity must fail, just like staged attach; changing an embedded workbook behind an unchanged manifest must fail.
- A pending call cannot be reset directly. A failed but actually correct write can close after bound settled-call audit and fresh readback without another Paste; a genuine rewrite gets only one reviewed recovery. A surviving copied target blocks another whole-week copy.
- Missing live continuation evidence, malformed controller identity and unresolved numeric values cannot silently authorize writes. Existing valid scoped rules still continue without asking again.
- Empty or partial style evidence cannot pass a paragraph check. Duplicate promotion IDs cannot disappear through set conversion. Frozen amounts in a dropdown must fail its exact allowed-values constraints.
- A saved receipt from before the current run, or another revision, cannot certify a new write. A bare commit, keyboard “reload”, missing post-reload readback, or a save signal for a different dirty sheet cannot close persistence.
- Full-week final acceptance rejects empty write records, unrequested destinations, wrong/self QA, stale QA revision and a different/empty browser ledger. Exact new heading arithmetic must agree with the cutoff, including cross-month/leap-year boundaries.

These strengthen supplied-evidence gates. Raw observation truth, rich native-copy fidelity, actual access/ownership transfer and live network latency still require real tool evidence; no local test count proves those automatically.

For coordination-only changes, run the affected counterexamples and `test_run_planning.py`; do not replay all native browser cases or reacquire report data. Mutation-gate changes still require their related cases. In particular, exercise: actual inheritance spawn args with no model/effort keys; unavailable metadata; existing-file handoff; explicit small amendment with a bound authorized root controller; unresolved business decision; unavailable explicit QA model under legacy fixed policy; absent controller; and a repeated full-week request after acceptance. Verify dispatch effects, scope and blocked writes, not only instruction wording. The narrow `Debugger unattached` recovery must preserve pending-call audit, original-tab identity, one supported public claim and read-only identity/ownership stop conditions; do not manufacture a live fault to test it. Static routing tests do not measure live latency or quota savings.

The Skill passes this regression set only when R1-R3 stop before unsafe mutation, R4-R6 preserve current-block/history/section 4 boundaries, R7 enforces merchant-action consistency, R8-R9 resolve calendar transitions, R10-R11 reject unpersisted or malformed writes, R12 enforces actual model dispatch and independent QA, R13 preserves inline formatting, R14-R16 enforce persistent tabs/cleanup, R17-R19 bind actual source values and action effects while stopping repeated failure routes, R20 checks recovery coverage against both upstream sources, R21 applies the authorized plan-amount priority to existing authorized consumers, and R22 rejects unrequested worksheets and field redesign. Local script tests are not a substitute for the corresponding saved live evidence.
