# One frozen batch, one resumable execution state

> 历史实现参考，非当前现场执行入口。本文件记录旧 Chrome/CUA、原页复制或当时的运行约定；这些浏览器/复制/绑定/模型调度步骤在团队版中禁止直接执行。仅复用不冲突的数据冻结、原生格式、一次性发送、失败审计等通用门禁。当前唯一入口为 ../SKILL.md，独立副本协议与 browser-session-lifecycle.md 优先；旧本地测试或旧成功记录不证明 Ego 完整流程已适配。

Use `scripts/run_weekly_batch.py` for the frozen queue. For actual prose/value sends, use `scripts/weekly_ui_executor.mjs` with `scripts/weekly_execution_runtime.py`, as specified in `executable-dispatch.md`; the adapter owns the payload and consumes a one-use dispatch ticket immediately before the real send. The queue alone is not a browser driver or proof of live success.

## Prepare the batch

Resolve profile, business dates and native template identity first. When data are already ready, freeze the complete fixed-point map and use the full v1 plan below. Otherwise use the copy-only bootstrap in the next section while local comparison work proceeds. The copy contract is frozen before copy; the complete value contract is frozen before author/sync. Neither is an output the UI executor may freely revise. Full-plan `required_task_keys` comes from the complete map; do not drop a point to make it equal an incomplete list. Group adjacent fields sharing one real range into one transaction. Keep value, surplus-row and format repairs separable so a style defect does not rewrite correct data.

## Copy bootstrap and data join

Normal new-week execution may overlap a **local-only** comparison build with **one** UI writer copying the template. Run identity and copy preflight must already be grounded. Do not launch a second UI/clipboard controller for data. A bootstrap has:

```json
{
  "schema": "weekly-batch-bootstrap.v1",
  "run_id": "<one run ID>",
  "run_identity": {
    "owner": "<configured owner>",
    "report_url": "<configured URL>",
    "source_period": "<exact source TOC heading>",
    "target_period": "<exact new TOC heading and copy scope.week>",
    "source_cutoff": "<YYYY-MM-DD>",
    "target_cutoff": "<YYYY-MM-DD>"
  },
  "required_task_keys": ["copy_week"],
  "tasks": ["<the one complete copy task using the v1 intent contract below>"]
}
```

This schema fragment uses a descriptive placeholder for the task; a real plan contains the full task object. Copy's `source_file` is a separately frozen template/boundary evidence file, not a not-yet-ready comparison manifest. Period strings equal actual headings; cutoffs carry canonical ISO dates, including the year. Initialize once with the existing `init` command and execute copy through `begin/record`. Copy alone returns **`WAIT_FOR_DATA`**, not final QA or completion.

An explicitly user-authorized same-data live replay may add the top-level field
`"replay": {"mode": "same_data", "authorization_ref": "<current user request evidence>"}`
to both bootstrap and full plans. Only this mode permits equal source/target
cutoffs; they must be equal and remain the real business cutoff, while source
and target headings must differ. Never invent a later data date to label the
test copy. The replay object is sealed unchanged through attach/resume; normal
runs still require an earlier source cutoff. Source-owner/cutoff/hash checks,
one-copy boundaries, normal author dispatch and saved independent QA remain
mandatory. A nonblank authorization reference is a contract assertion, not
proof of the user's request; the controller/reviewer must verify that evidence.

When data are ready, prepare the full `weekly-batch.v1` with the **same run_id, exact run_identity, and unchanged copy task**, followed by all frozen author/sync tasks, then:

```bash
python3 '<skill-root>/scripts/run_weekly_batch.py' attach --state '<run-dir>/execution-state.json' --plan '<run-dir>/batch.json'
python3 '<skill-root>/scripts/run_weekly_batch.py' next --state '<run-dir>/execution-state.json'
```

The join accepts only a successfully completed copy checkpoint, validates all source hashes, seals the full plan once and preserves copy observations, attempts and failure history. The next item is authoring, never another copy. Bootstrap and full-plan hashes remain checked on every operation. Data failure/missing files retain the copy checkpoint; corrected data can be prepared before the first successful attach. After attach, source revision follows the existing bounded repair rules; do not replace the sealed plan. A pending/failed copy must be audited through the existing recovery path, not attached away. Copy-only `begin` after completion is rejected; repeated `attach` and reinitialization are rejected.

All numeric/merchant authoring waits for this join. Do not fill guessed values while the data worker runs, or declare a template containing last week's figures complete. These commands coordinate a local ledger; the orchestrator actually starts/waits for local work and performs authorized UI actions. They do not schedule agents or intercept CUA automatically.

## Full plan contract

The plan schema is `weekly-batch.v1`. Full initialization, not only bootstrap/attach, requires the same six-field `run_identity` shown above. It binds every author target URL/week, each sync owner row, and recognized comparison-manifest owner/cutoff; omitting it is not a legacy bypass:

```json
{
  "schema": "weekly-batch.v1",
  "run_id": "<year-month-week / owner / document identity>",
  "run_identity": {"owner":"<resolved owner>","report_url":"<configured URL>","source_period":"<source heading>","target_period":"<target heading>","source_cutoff":"<YYYY-MM-DD>","target_cutoff":"<YYYY-MM-DD>"},
  "required_task_keys": ["copy_week", "report_values", "..."],
  "tasks": [{
    "task_key": "copy_week",
    "stage": "copy",
    "route_key": "<runtime>/<component>/<operation>",
    "intent": {
      "task_key": "copy_week",
      "recipe_id": "weekly_native_copy_v1",
      "scope": {"url": "<configured report>", "week": "<target week>", "anchor": "<resolved insertion boundary>"},
      "source_file": "<frozen source file>",
      "expected_source_sha256": "<actual file SHA-256>",
      "source_heading_start": "<source week>",
      "expected_toc_prefix": ["<target week>", "<source week>", "<next history>"],
      "expected_target_heading_count": 1,
      "expected_source_unchanged": true,
      "expected_section_counts": {"一、车源": 1, "二、商业化": 1, "三、今年未推广商家运营规划": 1, "四、后链路优秀商家案例分享": 1}
    }
  }]
}
```

This is a schema fragment, not a runnable report or a complete task list. Finish the plan with all required author tasks and any authorized sync tasks. Exactly one `copy` task precedes `author`, then optional `sync`. Renaming the new week belongs to the copy transaction; do not schedule that same heading replacement again in authoring. Section 4 has no author task.

Each task's `intent` contains frozen expectations only. Use the recipe field table in `write-primitives.md` for additional expected fields. Source paths may be relative to the plan file. A values task points at a complete table object containing `values_tsv` and, for full native-table closeout, `native_total_rows`; different report/support destinations consume the same canonical business data. Freeze original style/link/merge expectations as well as values. Do not include fabricated observations or a current phase in the plan.

If values are written before a separate surplus-row cleanup, freeze `whole_table_closeout: false` on that values intent before `init`. For example, writing two current detail rows into a five-row native table must not require the final three-row size before the following cleanup can run. Keep the cleanup task in `required_task_keys`, then independently read the actual final native total rows and compare with the frozen `native_total_rows` during final acceptance. This option defers the structural closeout; it does not waive it. With no pending cleanup, use the default full-table closeout and submit the actual total rows in that values postcheck.

`route_key` identifies the backend, component and operation—not a tab ID, field or agent. A failure cannot be evaded by renaming the route. Confirm that the active browser API actually exposes the required operation before beginning the live batch; old successful coordinates/API spellings are evidence of an old run, not current capabilities.

## Continuous execution

```bash
python3 '<skill-root>/scripts/run_weekly_batch.py' init --plan '<run-dir>/batch.json' --state '<run-dir>/execution-state.json'
python3 '<skill-root>/scripts/run_weekly_batch.py' next --state '<run-dir>/execution-state.json'
python3 '<skill-root>/scripts/run_weekly_batch.py' begin --state '<run-dir>/execution-state.json' --observation '<actual-preflight.json>'
# Copy/structure/style: perform the one authorized grounded native action.
# Prose/values: executor.write owns begin/claim/send/record; do not run begin manually.
python3 '<skill-root>/scripts/run_weekly_batch.py' record --state '<run-dir>/execution-state.json' --observation '<actual-postcheck.json>'
```

Initialize once; reuse the same state after interruption or agent handoff. The runner refuses to overwrite it. `next` skips done tasks. Plan/source changes fail closed rather than silently changing expected values mid-run. The observation files contain the current `task_key`, actual `observed_scope` and only actual fields for that phase; they cannot override the frozen source, destination or expected data. `--observation -` can consume supplied JSON on stdin, but it must still originate from the actual tool result, never a copy of the expectation.

The `begin` call persists a pending action before the UI write. A second `begin` cannot reissue it. `record` reads the real local effect and calls the existing checker; no separate hand-built checker invocation is needed. Preflight rejection means no UI write is authorized: correct the observed condition, not the approved target/values. Copy preflight requires no current-period block and `[source, history]`; copy postcheck requires `[target, source, history]`, one target, four sections and intact source, before any author task can advance.

`AUDIT_PENDING` after a crash means inspect what actually happened, not repeat Paste. If the existing result is correct, submit a fresh postcheck and finish without another write. After a recorded failure, a re-observed postcheck additionally requires `reobservation_of_failure_evidence` equal to the latest failure reference, `write_call_settled: true`, `write_outcome_audited: true`, a nonblank `reobservation_audit_ref` and `additional_write_performed: false`. Failed/late readbacks can then close without increasing write attempts; failure history stays intact. Do not infer a wrong write merely from an incomplete screenshot, and never fill the expected/output gap with guessed rows. If the UI call itself errors or is ambiguous, record it:

```bash
python3 '<skill-root>/scripts/run_weekly_batch.py' fail --state '<run-dir>/execution-state.json' --evidence '<actual tool reference>' --reason '<observed failure>'
```

Only an actual need to rewrite invokes `recover --state ... --review <review.json>`. A pending operation must first be audited via record/fail, not reset directly. The review contains `task_key`, `cause_changed`, `decision_ref`, `audit_ref`, `failed_route_key` matching the frozen route, `failure_evidence` matching the latest failure, nonblank `safe_state_ref`, and `write_call_settled: true` / `write_outcome_audited: true`. Copy recovery also requires `safe_copy_observation` passing the normal copy preflight, including zero existing target blocks and the source/history prefix. The decision/fault-review role must establish changed causality and safe current state; these fields are evidence assertions, not proof by themselves. The runner permits one bounded rewrite per task and retains failures. A second failure is not permission for a new state file, route alias or repeated Undo. A partial/wrongly placed copied block needs precise reviewed repair, not another full copy.

## Completion and QA repair

Two narrow author/prose review commands are documented with exact fields in
`executable-dispatch.md`: `style-repair` for already-correct final text with only
the exact span's boolean bold inverted (one native format toggle, zero value
writes), and `span-refinement` for the current unattempted same-value task
(retain its first nonbold character, start offset +1 only). They preserve the
original frozen intent/source/scope/final contract, seal the reviewed revision,
and require fresh full text/style/selection evidence. Neither rebinds browser
identities after a crash nor permits editing old run state to report success.

For a user-requested amendment to an accepted period, initialize a separate
`weekly-update-batch.v1` plan/state with this same runner, not the original full
queue. Mode is `amendment` or `sheet_update`. The latter updates only existing
supporting-sheet rows in a freshly verified period, with no invented prior
acceptance or copy task. The executable sender accepts both update modes.

The update plan contains exactly schema, mode, run_id, run_identity,
authorization_ref, required_task_keys, tasks; amendment additionally requires
prior_acceptance_ref. Identity contains exactly owner, report_url, target_period,
target_cutoff (ISO date), scope_revision: do not invent source-period/copy data.
Each task retains normal task_key/stage/route_key/intent and adds verified_target:
scope (equal to intent.scope), owner, period, scope_revision, existing_target:true,
preflight_ref; value tasks additionally bind sheet/range to
intent.target_sheet/target_range. The update source is an immutable JSON manifest
with current owner/cutoff plus normal payload data. Sync targets remain single-row
and bind the owner cell. `sheet_update` is sync/value-only; amendment is bounded
author prose/value then optional sync/value. Copy, new sheets and structure/style
changes cannot be smuggled into this mode.

Before and after observers additionally provide fresh observed_target_identity
{url,owner,period,anchor[,sheet,range]} and target_identity_result_ref. A sync task
still needs observed_owner_identity and owner_identity_result_ref. These are real
UI observations, not copied planned values; evidence references alone are not
proof. See test_update_batch.py for synthetic schema fixtures, never live values.

Record only the current source/user revision, changed fields and dependent totals,
actual preflight/postcheck references and the affected artifacts' final reload.
Preserve any old batch and unchanged PASS results. Select the actual mode with
plan_weekly_run.py; neither mode bypasses operation-specific safety checks.

After every declared task passes, the runner returns `READY_FOR_FINAL_QA`, never `VERIFIED`. Continue the existing saved/reloaded independent verification in retained tabs. A wrong monthly source, bad undeclared point or false UI observation cannot be proven correct by this queue. Whole-week formatting, all fixed points, cross-section plans, history, other owners and section 4 remain part of final acceptance.

If final QA finds a defect in a done task, do not reinitialize or manually clear done states. Use the existing precise repair gate with a separate bounded repair record containing original task key, affected artifact revision and genuine dependencies; do not rerun this initial copy batch. Preserve unchanged PASS evidence. This runner intentionally does not offer a generic rewind or whole-run restart command.

## Existing draft: no invented copy or acceptance

Use `weekly-update-batch.v1` with `mode: existing_draft` for one actual unaccepted
V2 report. Identity uses the cutoff-derived stable key, e.g. `2026-10-W3`, not
the heading's old progress/date suffix. Add `draft_preflight: {evidence_file,
expected_sha256}` to both plan and current request. The absolute evidence file
must contain the exact `weekly-existing-draft-preflight.v1` observed identity,
template, unique heading/history boundaries, four section counts, source refs,
ordered editable targets and protected snapshots (see the validator and
synthetic `test_existing_draft.py` fixture for fields; never use fixture values
as live evidence). No `prior_acceptance_ref`, copy or sync task is allowed.

If needed, the first author/prose task updates only the real heading suffix;
its editable target has section_index 0 and the actual target-heading block ID.
Other targets are normally section 1/2. When the current scoped profile requires
source-backed independent-paid refresh, evidence may include
`source_backed_fields: ["independent_paid"]` (and `"daily_vehicle"` when applicable);
section 3 tasks must bind their current `weekly_business_contract` independent-paid
slots. This does not authorize section 4 or broaden an amendment. See
`source-backed-refresh.md` for the exact contract and required-slot coverage.
Each real before/after observation includes
`observed_draft_context` and `draft_context_result_ref`; the queue checks the old
heading before its change, the final heading afterward, and unchanged history.
Original month targets and section 4 remain protected. Daily averages and section 3
are preserved only when currently deferred or outside the authorized run scope;
source-backed required dynamic fields must refresh, not inherit old skip rules.
`protected_snapshot` retains all month targets/post-link plus only the areas not
being refreshed under the current `source_backed_fields` contract.

Original native tables may use frozen `sheet_structure_v1` surplus-row deletion
or `operation: append_rows, structure_transport: bottom_add_rows`. Append freezes
same-table block ID, before/after counts, add-N count, complete new-row range and
all original cells including header. Observe the real bottom control/count;
perform one append; read actual final row count, unchanged original matrix and
all new blank cells. Do not invent row-menu evidence for a bottom add-N control.
Prose/values still use the installed sender; structure uses begin/action/record.
Interrupted/failed writes are audited, not replayed. All tasks passing still
means READY_FOR_FINAL_QA, not saved independent acceptance or control release.

Numeric `column_specs.kind: number` may compare a complete native accounting
display such as `(5,406)` to frozen `-5406`. This is display-only normalization,
not permission to change source/hash, treat blanks as zero, parse arbitrary
text or repeat a successful write. A previously failed readback uses its normal
settled, no-additional-write reobservation/audit route.

## Historical runs and release discipline

### Complete V2 delivery coverage

`plan_weekly_run.py` emits the fixed `delivery_inventory` for a full V2 week and
the authorized artifacts. Keep this alongside the frozen queue: numeric tasks
are only one part. It includes native dropdowns, formulas, surplus rows, original
review tables, tag archive, protected targets/history/post-link and required
daily-vehicle/independent-paid details. Do not delete an item to shorten QA.

Current full-week final validation requires a resolved profile (`--profile PATH`
or the project's report-profile.json) and `delivery_coverage` schema
`weekly-delivery-coverage.v1` in the final ledger. It binds run_id/scope_revision;
`items` contain each inventory key, PASS, scope_revision, positive lifecycle
artifact_revision, evidence_ref, save_ref/reload_ref and ISO timezone-bearing
saved_at/reloaded_at/readback_at. Archive items additionally carry SHA256.
`artifact_bindings` maps report/vehicle_plan/marketing_plan/drop_review to the
actual document_url, lifecycle artifact name, revision, save_event_id and
reload_event_id. Each online item supplies readback_event_id; that actual
post_reload_readback event must enumerate the observed `delivery_keys` and its
tool_ref must equal evidence_ref. Save/reload refs must match the corresponding
events. These are the existing local lifecycle revision numbers, not a new
Feishu API. Share save/reload IDs across one unchanged artifact; do not perform
extra reloads per key. Final validation cross-checks the current dirty/committed/
reloaded/readback revision, rejecting old PASS evidence after a later repair.

The machine gate checks coverage and consistency; independent QA still inspects
the underlying real evidence. `--legacy-check` remains diagnosis only, including
when a browser ledger is supplied. Do not retroactively alter accepted old runs
to conform to this new inventory.

For a prior run, read `live-acceptance.json` and its final evidence first. Files marked `historical_attempt` or `superseded_by`, and source payloads with a preparation-time `partial`, are not current execution state. Never upgrade old records into a new clean-run claim. A new batch does not retroactively certify old browser execution.

During Skill repair: collect findings against one candidate, fix confirmed issues as a batch, run the full normal sequence and affected failure/recovery sequences, have independent QA lock the candidate, then build the portable archive once. Do not repeatedly update the default archive while code is still changing.
