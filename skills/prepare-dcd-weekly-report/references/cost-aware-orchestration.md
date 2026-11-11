# Quality-first, low-handoff weekly orchestration

> 历史实现参考，非当前现场执行入口。本文件记录旧 Chrome/CUA、原页复制或当时的运行约定；这些浏览器/复制/绑定/模型调度步骤在团队版中禁止直接执行。仅复用不冲突的数据冻结、原生格式、一次性发送、失败审计等通用门禁。当前唯一入口为 ../SKILL.md，独立副本协议与 browser-session-lifecycle.md 优先；旧本地测试或旧成功记录不证明 Ego 完整流程已适配。

Use for dispatch and bounded amendments. Do not load historical transcripts into every agent. This reference changes coordination, not business scope or write safety.

Priority: solve the problem with verified quality first, end-to-end efficiency second, then token cost. All needed weekly roles inherit the model and reasoning effort of the current communicating session. Omit `model` and `reasoning_effort` in actual `spawn_agent` calls; `inherit` in policy/plan output is not a callable model ID. Keep QA a distinct actor even with the same model. Inheritance does not repair runtime ownership or guarantee fewer errors; measure the next actual run. No app-global or current-thread configuration changes are authorized.

## Minimal run request

Run `python3 <skill>/scripts/plan_weekly_run.py --request <file.json>` once per new scope revision. Example fields (runtime values, not an executable example):

```json
{
  "mode": "amendment",
  "has_verified_period": true,
  "scope_resolved": true,
  "current_model": null,
  "current_reasoning_effort": null,
  "available_models": [],
  "ui_holder": {"agent": "executor", "authorized": true, "binding_verified": true, "model": null, "reasoning_effort": null},
  "changed_artifacts": ["report", "vehicle_plan"],
  "independent_local_work": false
}
```

`current_model` / `current_reasoning_effort` contain only observed runtime metadata; unavailable fields stay null and must not be guessed or filled with `inherit`. Inheritance does not need an available-model whitelist. `available_models`, when supplied for a legacy explicit fixed policy, must come from the actual runtime; the planner still blocks unavailable explicit models rather than silently substituting. `scope_resolved` means current explicit user instructions plus grounded sources determine the operation without a new substantive decision; do not set it merely to suppress a decision gate. A failed/uncertain write still invokes the existing fault gate. The plan is advisory: it neither enforces tool execution nor caps billed tokens.

The current session can perform an unresolved decision under inheritance, without inventing its model ID. Set `decision_requires_separate_actor: true` only when a genuinely separate decision task is useful; it still inherits and cannot independently QA its own decision. Each dispatch item separates advisory selectors from `spawn_args`; send only `spawn_args` plus the actual task name/message to the spawn tool, never the entire item containing `model: "inherit"`. Preserve any known `ui_holder.agent` even after a lost binding; `binding_verified: false` means audit/recover the existing holder or explicitly release it, not absence of ownership. Only report no holder after actual inventory/lease evidence establishes that state.

## Dispatch and stop rules

### Continuous authorization, not repeated confirmation

The full-workflow request authorizes normal in-scope copy, existing-row updates, supported clipboard inspection, save/readback and final QA. These steps do not require another "start/continue/allow?". Actual tool instructions and platform permission prompts remain binding; this rule does not grant a missing OS/browser capability. An unavailable clipboard route is a technical fault: inspect supported alternatives once, use the established safe route if available, and preserve the checkpoint if none exists. A generic user "yes" cannot make an unsupported operation supported.

Resolve decisions once, in this order: current explicit instruction → latest same-scope override/acceptance → scoped local-profile standing rule → current authoritative source. Acceptance proves its recorded completed revision, not a new period's numbers. A source-backed fact and a planning/classification rule have different semantics; neither silently overrides conflicting current evidence. An old `user-decision-needed.json` or source payload marked waiting/partial is only historical context, not an instruction to stop again. Preserve it rather than rewriting history.

Live-mode run requests require a `continuation` object, evaluated by `resolve_continuation.py` through the planner. Omission blocks UI dispatch; resolve the existing user authorization and standing rules locally, not by asking for another generic confirmation. Audit/file-delivery modes do not need this object:

```json
{
  "identity": {"owner": "<resolved owner>", "report_url": "<configured URL>", "period": "<year-month-W>"},
  "workflow_authorized": true,
  "authorization_ref": "<actual full-workflow user request>",
  "issues": [{
    "id": "promotion_amount",
    "kind": "planned_amount",
    "resolution": {
      "source": "standing_user_rule",
      "scope": {"owner": "<same owner>", "report_url": "<same URL>"},
      "evidence_ref": "<applicable user-rule reference>",
      "value": 2800,
      "basis": "plan"
    }
  }]
}
```

This is a schema illustration, not evidence to copy. `issues: []` means the current scope was actually checked and has no unresolved issues. Resolved planned amounts/quantities are nonnegative finite numbers (zero is explicit, not missing); blank strings, containers, booleans or a fallback rule name are not resolved numeric values. Source/basis rules are checked, evidence truth is still the orchestrator's responsibility. Current instruction/source evidence includes the exact period. Standing rules can span periods only when not period-restricted and resolved owner/document match.

| Current issue | Route |
| --- | --- |
| `routine_step` within the authorized full workflow | Continue, no user question |
| `configuration` / `planned_quantity` / `planned_amount` / `dropdown_classification` already resolved by a same-scope rule or source | Continue with evidence; basis is respectively `configuration`, `plan`, `plan`, `user_classification` |
| `actual_fact` | Requires current `observed_source` with `observed_fact` basis; a confirmation or planned fallback cannot prove it |
| Unresolved data/config | One bounded lookup first (`INTERNAL_REVIEW`); only a genuinely exhausted gap (`bounded_lookup_exhausted: true`) requires input |
| `technical_fault` (focus, route, readback, ownership) | Internal diagnosis and bounded recovery; no user approval just to resume supported in-scope work |
| `authentication`, `platform_permission`, `scope_expansion`, `destructive_restore` | Keep the real boundary; never auto-answer a platform prompt or restore the whole document based on blanket approval |

`INTERNAL_REVIEW` pauses the affected write, not the entire task or a request for a user "yes". Continue independent local work. The checker is advisory, not an agent dispatcher or approval bypass. Recheck only changed decisions after new evidence. No per-field question, duplicated question, repeated phase-ending final answer, or temporary wait file should be the normal continuation mechanism. Finish all authorized outputs and independent acceptance before the final response; a true blocker still requires an honest partial result.

### Overlap local data with a single UI lane

After profile, dates, source template boundary and current-week absence are grounded, start the deterministic comparison build/manifest in a local process while the retained UI controller copies the source block once. If model judgment is needed for independent data preparation, dispatch one bounded inherited-session actor with file-only access. Do not add an actor just to wait for a script. Data workers must not acquire the browser/clipboard; source downloads that need the shared UI are completed before the overlap.

Use the staged bootstrap/attach contract in `execution-batch.md`. Freeze copy-specific identity and template evidence first; freeze numeric author/sync data when ready. Join before any numeric writes, retain the same copy receipt and state, and never treat a copied old-data template as complete. If the data lane fails, preserve the verified copy checkpoint; if the UI lane fails, finish the local workbook without pretending that the online report is complete. The controller continues author→sync→saved readback without a new dispatch per phase.

- Keep the existing qualified, authorized and actually bound single controller. Record observed model/effort, or label them unavailable; missing metadata alone does not block an otherwise safe existing owner or justify a model handoff. Change actors only for a real task or safety need, after saved/audited transactions and one supported verified handoff with a compact checkpoint. A successful actual bind verifies access; an ownership rejection stops transfer. Retention marks and actor completion alone do not prove release. If the necessary route is unsupported, report the limitation; never bypass ownership. A local policy edit does not switch a running agent.
- When starting without a controller, the orchestrator should inventory surfaces without first acquiring the report tab. Let the selected inherited-session executor bind it once. Do not let root pre-bind the tab and then discover that the executor cannot acquire that same runtime-owned page.
- Keep the same executor through source retrieval, deterministic script calls, payload preparation, copy, all approved writes and saved readbacks. Known phases and explicitly approved amendments do not trigger model handoffs. Fault review returns one recovery decision to this executor; QA reviews the evidence packet without requesting the write lease. Actual read-only evidence gaps follow the existing lifecycle exception, not automatic page takeover. Never rerun completed steps after a model upgrade.
- No full-history forks. Send a bounded task, exact source selectors/hashes, current change set, output path, stop condition and evidence locations. Target at most 6000 prompt characters; references replace repeated explanations, not necessary facts.
- Data processing uses existing deterministic scripts first, normally within the same execution task. Spawn a separate inherited-session actor only when an independent preparation/audit job can overlap useful work. Do not spawn a data agent merely to add four numbers, deliver an existing file, or copy a final JSON recap.
- Decision review is on demand, not a mandatory second approval of explicit user choices. The decision actor cannot also independently QA its own decision. Reuse its captured fault assessment; do not start a new debate for each field.
- One independent inherited-session QA actor per complete revision. Full-week QA covers the whole new week; an amendment covers changed fields and true dependent totals, styles and scope boundaries. It does not recrawl sources, recheck all unchanged rows, or redesign the task.
- Completed agents require `followup_task` to start new work; `send_message` only communicates with a running agent. Do not wait for an idle agent after sending a message.
- Wait for completion events in 30–60-second intervals, respecting user-update requirements; no 10-second polling loop or repeated `list_agents`/file-existence probes. An explicit PASS with a persisted result is terminal; no second prose report, duplicate acceptance JSON or optional administrative task may delay delivery.
- Budget breaches trigger a concise status and a change of plan, never a second concurrent executor, repeated Paste, skipped evidence, or a false PASS. Targets: full week 30 minutes, bounded amendment 8 minutes, independent QA 3 minutes. These are future performance targets, not measured promises or safety timeouts.

## Skill routing: stop loading unrelated workflows

Normal live reporting uses this skill and its selected operation references. Record & Replay is only for recording workflows; Skill Creator only for requested maintenance; OpenAI Docs only for actual product/model/usage questions. Do not load image, PDF, Word, presentation, website or post-link submission workflows for ordinary weekly reporting. Section 4 remains user-owned.

For an already verified XLSX handoff, do not invoke authoring/render/export dependencies. If a higher-priority rule requires the spreadsheet entrypoint, follow it, but do not read artifact-authoring/API/style references for a no-op file delivery. Actual Excel creation/analysis still follows the applicable spreadsheet skill. No global skill/plugin removal or global configuration change is authorized by this routing rule.

Use the applicable AGENTS role rules directly; do not dispatch an extra generic PM/architecture agent solely to repeat the weekly workflow. Platform-provided instruction/tool context may still be present and is not under this skill's control.

## Evidence packet and context limits

### 2026-10-07 measured bottlenecks to avoid

These change the next run's scheduling; they are not a claim of measured future savings.

- **Short local jobs finish synchronously.** The observed extraction/build commands each took about 4–7 seconds, but three completed results were collected 4–6 minutes later. For a comparable small local command, use the supported initial wait around 10 seconds and consume its result immediately. If it genuinely yields a session/cell ID, register that exact ID and use its documented wait/poll after useful parallel work; do not spend minutes rewriting plans while its result is the next dependency. A returned launch acknowledgement is not completion. Never use a background job merely to wait for a short deterministic calculation.
- **Reuse the existing builder, not a new exporter per run.** First inspect the existing CLI and source/header compatibility. Reuse a verified artifact without rebuild; `--manifest-only` when only the manifest is missing. If a real source-schema defect needs a code fix, diagnose one fixture and persist the reusable fix, rather than inventing another run-local exporter and rendering all sheets repeatedly. A new month's data requires a new comparison, not a new implementation.
- **Finish the evidence dependency before dispatching QA.** Source files, final workbook and hashes must be stable before Excel QA; final saved readbacks before live QA. Parallelize useful source arithmetic checks only as an explicitly bounded precheck, not a final QA actor polling for a file still being rewritten. The observed early QA wait calls overlapped execution; do not add them to total wall time or label them pure review work.
- **Freeze complete author inputs before entering values.** Resolve missing price columns, period labels, cash-balance source, dropdown semantics and exact owner/merchant rows during preparation, once. Use the same ID-keyed map for all consumers. Include authorized supporting tasks in the full batch or an explicitly linked bounded record; a 29-item author queue cannot alone prove the entire scope is complete. Check this coverage before writing, not during final delivery.
- **One reusable gate, not manual schema discovery per field.** Resolve each recipe's actual observation fields once from `write-primitives.md`; use `run_weekly_batch` directly. Group adjacent same-range values, keep value/structure/style separately auditable, and keep small UI invocation batches. Do not build a new `ui_gate.py`, manually recreate dozens of expected/observed JSON files, or duplicate standalone validation after every successful runner call just to shorten its display. If an adapter is genuinely missing, fix/test a reusable implementation in maintenance, not mid-live-write.
- **Move deterministic defects earlier, preserve final verification.** Before write, check shape, native row count, number precision and inherited dropdown applicability. After write check the affected range once; after all changes one reload/readback per dirty artifact. Read only values the matrix/screenshot cannot actually establish. Final independent QA consumes this same evidence and does not request a second full owner review. Required checks remain mandatory; optional report formatting is not a completion dependency.
- **A technical stop must name the failed layer.** Distinguish selection, focus, clipboard, Paste, rendering and save. A 3-second inner-editor keyboard timeout plus a working read is not proof that all Chrome control failed. Follow the proven outer-editor route; reuse the same controller. An explicitly authorized single replacement tab follows the narrow lifecycle exception, not a new chat or new document. Unknown first-response latency remains unknown, not a model-performance diagnosis.

At closeout report stage windows and overlapping activity windows separately. Use actual call/result timestamps, not filesystem mtimes. Keep the established 30-minute full-week target as a target only; a new live run is required to measure whether these changes improve it.

- One run-local machine-readable state, one evidence index and one QA decision. Preserve historical acceptance as history and give new amendments a clear latest pointer; do not generate multiple equivalent narratives/ledgers by hand.
- Capture raw tool result references while executing, including actual call ID/time, target revision, before/after selection, saved signal, reload and readback. Save full evidence to files; pass paths plus compact matrices/IDs to QA. Never feed image base64 or hundreds of MB of transcript text into model context.
- For a known component, read its bound block/range or relevant AX lines, not the whole page after every action. Take full snapshots only for new layout/navigation recovery. Do not truncate away a necessary value to meet a size target; put complete evidence in the packet and request the precise missing part.
- If recovering old logs is actually necessary, use a single streaming pass restricted to the run's time/byte window and exact call IDs. Tool images may be nested in JSON inside a text content block; parse these recursively in code. A byte/character count is not a token count.
- Do not turn evidence housekeeping into a prerequisite for already-complete user deliverables. The result file must be written before announcing PASS; missing required readback is a real blocker, optional formatting of that proof is not.

## QA output (one small file, then finish)

Return `status`, `scope_revision`, `checked_artifacts`, `source_hashes`, `arithmetic_result`, `saved_readback_refs`, `blocking_findings`, `nonblocking_notes`. Keep this closeout around 1–2 KB unless real findings require more. Report what was actually reviewed; fresh evidence, not the executor's success claim, determines PASS. No open-loop request to generate a second long report after PASS.

## Usage accounting

Record per-agent model/effort, actual token events and timestamps when available. Separate input, cached-input subset, output and reasoning-output subset. Never add subset fields twice or sum repeated cumulative snapshots. Distinguish total wall-clock window, active-agent spans and overlapping tool/wait intervals. Account allowance percentage is shared and is not a directly attributable raw-token counter. Missing telemetry remains unknown; report actual improvement only after a comparable later live run.
