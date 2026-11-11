# Weekly Report Data Contract

> 团队版优先条款：本文仅复用业务计算、来源追溯、商户ID/行动清单和字段级保护。浏览器与写入拓扑以主 Skill、independent-copy-protocol.md、browser-session-lifecycle.md 为准：母版只读，所有写入到独立副本；旧同页 toc_prefix 不能伪造套用。商业化采用本次团队授权的基础＋推广全消费者统一口径；第四节允许仅写“待{本人姓名}补充”占位，不填写案例；旧 section_four_written=false 指禁止业务案例，不否定占位。原生 sheet 必须独立，不用 WPS/TSV 重建样式。模型调度按当前用户规则，不把下面历史 inheritance 字段当当前实际模型分配。

Build this temporary evidence map before changing the live report. Do not use values in this file as business data.

## Template-version override

For `profile.template.id=weekly-2026-10-v2`, read `template-v2.md` and `config/weekly-template-v2.json` first. They define the new vehicle 7-column table, inventory-decline/annual sub-sections, separate next-week anchor, 8-column consumption table, user-owned targets and deferred daily-vehicle/independent-paid areas. The old third-section unpromoted duties below are **not required** for that version. The top-level post-link protection remains in force. No screenshot value is a verified business input.

The old deferred default is overridden by the current recipient's scoped `required_source_backed` policy. Read `source-backed-refresh.md`: source dates/window/basis, final ID-keyed plan with user exclusions, and actual required-slot readbacks are acceptance gates. A stale skip record cannot substitute for current sources. Current deliberate merchant removals win over historical frozen totals; never restore them to force an old sum.

## Source priority

1. Use the previous and current weekly vehicle source workbooks to generate a fresh `zhoubao_YYYYMMDD.xlsx` with the locked local builder. This generated comparison is authoritative for vehicle net change, recovery/new-sign, dropped merchants, and inventory decline.
2. Use the immediately previous Feishu weekly block as the formatting and wording template. It is not evidence for a current metric.
3. Use the current controlled Feishu commercial sheet for monthly targets, same-metric C2 actuals and planning rows. Preserve targets. The V2 consumption inputs require their separately verified consumption basis, not promotion-package purchase revenue.
4. When the existing template needs total promotion-revenue actuals, use Aeolus **核心指标** with the visible month-to-date range and owner verified. Authorized independent-paid actuals come from **独立付费管理**, not a core-page tile or Excel `C2推广收入`; paired metrics must share owner and cutoff. Follow `aeolus-promotion-income.md`. Do not silently mix these revenue metrics into C2 consumption or infer an independent-paid target. A user's explicit same-owner/period composite-display instruction may use the scoped override in `template-v2.md`, while the separate C2 monthly actual remains unchanged.
5. Use weekly attainment and dropped-merchant planning sheets for targets, merchant actions, ownership, and follow-up state. They do not override generated vehicle counts.
6. Do not source or write the post-link excellent-case section by default.

When sources conflict, do not average or silently choose. Prefer the later authoritative source for the same metric and cutoff, document the conflict, and stop live publication if it would change the conclusion.

## Reporting pair

- `previous_source_file`
- `previous_snapshot_date`
- `current_source_file`
- `current_snapshot_date`
- `comparison_owner`
- `generated_comparison_file`
- `generated_source_labels_verified`

Require the same owner and compatible field semantics in both source workbooks. The two files must represent the intended previous and current weekly snapshots even when their export timestamps are T-1. Generate the comparison fresh for every run.

## Period fields

- `report_owner`
- `report_year`
- `report_month`
- `report_week_index`
- `report_period_key` (year-month-W; internal identity, not a new visible format)
- `target_heading`
- `cutoff_date`
- `elapsed_calendar_days`
- `days_in_month`
- `time_progress_pct = elapsed_calendar_days / days_in_month * 100`
- `next_checkpoint_date`
- `next_checkpoint_day`

Derive the reporting code from `cutoff_date`:

```text
report_week_index = floor((day(cutoff_date) - 1) / 7) + 1
report_period_tag = month(cutoff_date) + "月W" + report_week_index
```

Days 1-7 map to W1, 8-14 to W2, 15-21 to W3, 22-28 to W4, and 29-month-end to W5. W3/W4 in examples are placeholders, never fixed labels. Use the report cutoff rather than today's date or the source-file export timestamp.

Use the copied block's rounding and formula-display convention for data fields. Generate the week heading with `resolve_report_period.py`; its time progress defaults to one decimal percent with trailing `.0` omitted, as specified by the cross-month rule in `SKILL.md`.

## Fixed-point update policy

The copied weekly block has a stable set of update locations. Build an explicit replacement map before live editing instead of treating every matching number or sentence as replaceable text.

### `month_static` — normally keep within the same month

- Approved monthly vehicle target and member/owner target.
- Approved monthly commercial target and promotion target.
- Table headers, section labels, fixed wording, heading hierarchy, list style, and callout/table positions.

Recheck these fields against the controlled monthly source, but do not rewrite them merely because a new weekly report is being created. Replace them only when the report month changes or the authoritative source records a real target correction. Never paste a current value into a header or label cell.

### `cutoff_dynamic` — replace every weekly run

- Current week label, cutoff date, elapsed days, time-progress percentage, and next checkpoint.
- Current actual-to-date values.
- Expected-to-date values, attainment, gap, and ahead/behind variance derived from the cutoff.
- Any displayed current vehicle total, monthly gap, or attainment that depends on the current snapshot.

### `weekly_dynamic` — replace every weekly run

- Vehicle net change and the four driver conclusions supported by the generated workbook.
- Highlight, shortfall, recovery/new-sign table, dropped table, next-week vehicle target, and merchant actions.
- Current promotion-package actions and current unpromoted-merchant count/goal.

### `structural_cleanup` — delete after replacement

- Surplus table rows inherited from last week.
- Cleared but still visible blank rows.
- Prior-week merchant rows not present in the current generated table.
- Duplicate current-week sentences or list items created by a paste.
- Rows pasted outside the established native table or with broken/mismatched formatting.

The executor task envelope must contain one row per fixed point:

```text
visible_anchor | class | copied_value | action | final_value | source | verification
```

Allowed actions are `keep`, `replace`, and `delete_surplus`. The executor must not decide new metrics or perform a broad search-and-replace while controlling the live document.

## Vehicle field mapping

### `汇总对比`

- `vehicle_previous_total`: `车源总数` -> 上周
- `vehicle_current_total`: `车源总数` -> 本周
- `vehicle_net_change`: `车源总数` -> 变化值
- `recovery_new_vehicle_increase`: `回捞及新签发车`
- `recovery_new_merchant_count`: `回捞及新签商家数`
- `dropped_vehicle_impact`: absolute impact of `掉签归零流失`
- `dropped_merchant_count`: `掉签及沉睡商家数`
- `existing_decline_merchant_count`: `下降≥3台商户数`
- `existing_decline_vehicle_impact`: absolute value of `下降≥3台总下降车源数`
- `vehicle_breakdown_check`: `车源变化拆解校验`

### Detail sheets

- `回捞及新签`: source for the recovery/new-sign conclusion and its full formatted table pasted into Feishu; some outputs expose it as `RecoveryMerchantTable`.
- `掉签及沉睡`: source for the dropped conclusion and its full formatted table pasted into Feishu; some outputs expose it as `RiskMerchantTable`.
- `库存下滑≥3`: source for the material existing-stock decline conclusion and, in V2, its complete formatted table under `一、车源进度 / 存量下降分析`. This is retained stock >0 in both periods and decline ≥3, not the dropped-to-zero list.
- `存量商户增发`: optional support for the next-week stock-growth action list.

For each pasted vehicle table, the expected visible shape is deterministic:

```text
visible_table_rows = 1 header row + current generated detail-row count
blank_data_rows = 0
prior_week_data_rows = 0
native_table_objects_at_anchor = 1
```

If the copied Feishu table has more rows than the generated table, delete the surplus rows; do not merely clear their cells. If the generated table has more rows, paste the full formatted WPS range or expand the same native table while preserving the established row formatting. Appending loose/plain rows beneath the original table fails the layout contract.

The generated `回捞及新签` classification is combined. Do not manufacture separate recovery and new-sign counts. Split only when a current, verified row-level source classifies every listed merchant without overlap.

Use the builder's signed values in working notes. Convert negative impacts to positive magnitudes only where the copied prose says `影响/下降 X 台`; retain the direction in the wording.

## Commercial fields

These legacy revenue/progress fields remain distinct from V2's consumption matrix. For V2 consumption use the definitions/formulas in `template-v2.md`; do not substitute promotion-package purchase income for consumption. V2 targets remain user-owned. All three `还需日增长消耗` rows subtract **month-to-date daily average**, never the cutoff-day number.

Calculated values are independent-check expectations, not permission to overwrite native formulas. Preserve source formula definitions and relative references; freeze input-only ranges using the original native table guard in `template-v2.md`. Saved readback must verify formulas as well as numbers. Do not normalize formula metadata away or claim a text-literal formatting repair preserved formulas.

- `commercial_month_target`
- `commercial_actual_to_date`
- `commercial_expected_to_date = commercial_month_target / days_in_month * elapsed_calendar_days`
- `commercial_variance = commercial_actual_to_date - commercial_expected_to_date`
- `commercial_next_expected = commercial_month_target / days_in_month * next_checkpoint_day`
- `promotion_month_target`
- `promotion_actual_to_date`
- `promotion_cutoff_date`
- `promotion_marketing_package_actual`
- `promotion_independent_paid_actual`
- `promotion_coin_recovery`
- `promotion_expected_to_date = promotion_month_target / days_in_month * elapsed_calendar_days`
- `promotion_next_expected = promotion_month_target / days_in_month * next_checkpoint_day`

Use `超过/领先` only for a positive variance and `落后` only for a negative variance. Do not merge overall-commercial and promotion figures from different cutoffs into an unlabeled total. Only place fields that already exist in the copied commercial structure unless the user explicitly requests a structural change.

## Planning fields

- `recovery_action_merchants[]`
- `existing_stock_action_merchants[]`
- `promotion_action_merchants[]`
- `promotion_action_amount_by_merchant{}`
- `promotion_action_merchant_count`
- `promotion_action_total`
- `promotion_amount_basis_by_merchant{}` (private evidence: explicit user plan, verified current plan, last purchase, or authorized default)
- `unpromoted_eligible_count`
- `unpromoted_next_week_goal`
- `owner_by_merchant{}` when tracked

Require:

```text
promotion_action_merchant_count = count(promotion_action_merchants)
promotion_action_total = sum(promotion_action_amount_by_merchant)
```

### Existing dropped-review destination only

Dropped-review synchronization means filling the user-designated existing worksheet, not publishing the local merchant-action map as a new weekly worksheet. Do not create or duplicate a worksheet, add columns, rewrite source date headers, or change dropdown validation to fit a prepared payload. Cross-month reporting, a missing record, a field mismatch, and a failed write do not grant that authority.

Resolve the existing document, sheet identity, source dates, owner filter and exact merchant IDs before freezing targets. A zero-result search in a filtered or different-period sheet does not prove the merchant is absent. If no matching original row is safely identified, report the gap in conversation and stop that part; do not synthesize source rows or a replacement table.

Preserve original field semantics: a yes/no next-week-recovery dropdown receives only a supported plan decision; the loss-cause field receives a source-backed cause or an explicit, still-applicable user classification. Resolve the current request and same-owner/document `automation_rules.values.drop_cause_classification` before asking. Preserve a conflicting existing factual cause for internal review; do not overwrite it with a generic rule. If using a user classification, record that basis privately, not as a claim of a new merchant investigation. Vehicle quantities remain in the report/vehicle plan and promotion amounts in the report/commercial plan. With neither a cause nor an applicable classification, perform one bounded source lookup, then raise the real information gap in chat; no guessed cause or placeholder.

An internal action map is an intermediate data structure, not authorization for another external output. An earlier assistant-created table, an old receipt marked approved, or a correct saved matrix does not make an unrequested worksheet part of the workflow. Do not maintain, recreate, style-repair or require acceptance of such a table. Adding a new worksheet is a separate user-requested scope change, never a fallback; removing this workflow step alone does not authorize deleting an existing online worksheet.

Before dispatch and final acceptance, compare this run's proposed and actual write/output destinations against the user's request, not every worksheet that already exists online. An unrequested output from this run fails scope acceptance even if all values and formatting are correct; an old extra worksheet is not thereby an instruction to delete or maintain it. Honor a run-local `run-scope-overrides.json` when a user revokes an earlier step; preserve old records as history rather than rewriting them as approved.

For an existing weekly-attainment workbook request, inspect its configured vehicle and marketing sheets before narrowing scope. A `sheet=` link selects the initial view; the user's words determine whether one sheet or the workbook's planning workflow is requested. Excluding report prose, score tables, or post-link work does not exclude the marketing sheet. Record each applicable deliverable as required, explicitly excluded, or already verified with an evidence reference. Final QA checks this request-derived list, not only the executor's self-selected changed range. When only a single sheet is explicitly requested, keep that narrower scope. Missing prose is not a dependency for promotion plans: derive those from current recovery actions, valid current plans, and authorized amount rules; never infer actual revenue from those plans.

### Promotion plan amount resolution and clean display

When the current user instruction or matching recipient profile authorizes the 2800-yuan fallback, use it for unknown **planned** promotion-package amounts. A portable profile with null rules does not inherit another owner's authorization. This is not a fallback for purchased amounts, paid revenue, actual progress, loss causes, or merchant commitments. Resolve each merchant once by ID before writing, in this priority order:

1. Apply the user's explicit amount for this run and scope. An explicit instruction to replace the currently pending amounts with 2800 takes precedence over looking up history for those amounts; do not delay that correction to search again.
2. Otherwise preserve the valid current merchant-specific plan, including non-2800 exceptions.
3. Otherwise use that exact merchant's most recent verified valid promotion-package purchase amount, from purchase history with an identifiable date no later than the planning evidence cutoff. Do not substitute a same-name merchant, an invalid/refunded purchase, aggregate spending, independent-paid consumption, or actual month-to-date revenue. If the latest record cannot be resolved safely, do not invent its amount or claim it was verified.
4. If no usable current plan or latest purchase amount is available and the matching user rule authorizes it, use 2800 as the planning default and continue. Without an applicable rule, resolve that genuine planning gap rather than importing another owner's default. Keep its basis in private run evidence, not as a claim of an actual purchase. Communicate material ambiguity in the conversation; for an authorized fallback, repeated confirmation is unnecessary.

Render report list items and plan merchant strings uniformly as `商家简称2800` (or the resolved special amount). Keep the existing native numbering and separators. This does not introduce a promotion-note field into the dropped-review table or change its yes/no dropdown. Do not append `（推广金额待确认）`, `（默认）`, `（按历史）`, `已明确小计…另N家待确认`, or other uncertainty/basis annotations to live report or planning cells. The amount column contains the full numeric sum, never `待确认`, a partial sum, or zero standing in for missing merchants. This display rule removes promotion-plan uncertainty notes only; it does not authorize filling unrelated unknown facts with 2800 or rewriting history.

Every amount revision must update the authorized existing current-period consumers: report commercial action/buying-visit list, marketing plan count/amount/list, and genuinely dependent totals. Another existing free-text amount field is in scope only when the user has included it; do not create a consumer or include an unrequested assistant-created worksheet to satisfy cross-location consistency. Recompute count and total from the same full merchant map, and verify any live summary formula after writing. Preserve monthly and cumulative-target columns, vehicle quantities, other owners and old periods even when their values differ from prior receipts. Scope the final pending-note scan to current promotion-plan contexts, not global document replacement.

## Cross-section merchant-action contract

### Next-week recovery coverage and target basis

Do not derive next-week recovery only by filtering the previous plan. Independently read the complete current generated `掉签及沉睡` table and the current follow-up state of historical targets, then union by merchant ID. Here `sheet_recovery_ids` means the authorized existing vehicle-plan merchant IDs, not the dropped-review table or an additional worksheet:

```text
latest_dropped_ids = all IDs in the current owner's generated 掉签及沉睡 detail
historical_recovery_open_ids = prior recovery targets verified still unresolved
mandatory_recovery_ids = latest_dropped_ids union historical_recovery_open_ids
mandatory_recovery_ids subset_of recovery_required_ids
recovery_required_ids subset_of report_recovery_ids
recovery_required_ids subset_of sheet_recovery_ids
```

Latest drops must be listed in next-week recovery actions even when absent from every earlier plan. Historical merchants already recovered belong to actual results or qualified existing-stock actions, not unfinished recovery. Do not silently omit recent drops due to low stock, no prior plan, no marketing amount, or a list-length preference. Any requested exclusion needs explicit evidence and a reviewed change of scope; default coverage is complete. The ledger's four upstream/destination ID arrays above are mandatory, including explicit empty lists after checking the source. Keep source filename, cutoff, owner and full row-count evidence; supplied lists alone do not prove source completeness.

Set quantities per merchant, then sum—not by retaining the copied total or forcing a monthly gap:

- Prefer a current verified follow-up/operating target, with its source and date. Preserve still-valid historical targets.
- Previous stock and the absolute current drop are recovery baselines, not merchant commitments or guaranteed next-week results. If no verified target exists and the current user or scoped `automation_rules.values.recovery_quantity_fallback` authorizes `pre_drop_stock_as_plan_not_commitment`, use the pre-drop stock as a **planned** restoration quantity, retain that basis in private evidence, and continue without asking again for each merchant or week. The visible field remains a next-week target, not a commitment or achieved result. Without that scoped rule, keep the merchant required and the quantity unresolved; a draft restoration estimate must be labelled as an assumption. Do not invent a blanket recovery rule for other recipients or arbitrary 5/10-unit rounding.
- Deduplicate the historical/latest intersection before summing. A merchant cannot simultaneously contribute the same stock to recovery and existing-stock growth.
- Recalculate recovery count/units and total next-week count/units in both the report and vehicle plan from the same list. `next_week_vehicle_target = new_sign_target + recovery_target + existing_stock_growth_target`; any missing quantity makes the final numerical total unconfirmed, not zero.
- Inclusion in vehicle recovery does not prove an actual purchase or authorize copying an unrelated merchant's amount. Resolve its planned promotion amount by the user-authorized priority above, including the 2800 fallback where applicable.

This coverage check belongs in preparation and final acceptance. Correct copying and equality between two identically incomplete plans are not enough.

Build one action graph keyed by exact merchant ID. Use the visible merchant name only as a display field and fallback match when no ID is available.

```text
merchant_id
visible_name
vehicle_action_type in {recovery, new_sign, existing_stock_growth, risk_followup, none}
promotion_required
promotion_amount
promotion_amount_source
report_vehicle_anchor
report_promotion_anchor
planning_sheet_row
```

For the next-week plan:

```text
recovery_required_set = latest_dropped_ids union historical_recovery_open_ids union other explicitly verified recovery targets
canonical_promotion_set = unique merchants in the promotion execution plan

recovery_required_set subset_of canonical_promotion_set
report_promotion_set = canonical_promotion_set
planning_sheet_promotion_set = canonical_promotion_set
promotion_action_merchant_count = count(canonical_promotion_set)
promotion_action_total = sum(promotion_action_amount_by_merchant)
```

The subset is intentional: the promotion plan may include additional independently qualified opportunities. Do not force unrelated existing-stock-growth merchants into promotion merely to make the lists equal.

Preserve authoritative merchant-specific amounts unless the current user instruction explicitly overrides them. A missing verified purchase amount does not block a plan when the authorized 2800 fallback applies: record the default basis privately, use the resolved numeric amount consistently, and do not publish pending annotations. Unresolved source conflicts affecting actual facts still follow the source-priority stop rule; never recast an estimated plan as verified revenue.

Create a reconciliation row per merchant:

```text
merchant_id | visible_name | upstream_action | mandatory_in_promotion | amount | amount_source | report_status | sheet_status
```

The weekly run cannot reach `VERIFIED` while a mandatory merchant is absent, duplicated, renamed ambiguously, assigned conflicting amounts, or present in only one destination.

Normalize whitespace for matching, preserve visible source spelling in the report, and do not merge similar merchant names without a stable ID or unambiguous evidence.

## Layout and mutation fields

- `target_document_url`
- `target_document_title`
- `source_week_heading`
- `target_week_heading`
- `next_historical_week_heading`
- `toc_prefix_before`
- `toc_prefix_after`
- `prior_block_heading`
- `current_block_heading`
- `section_order_matches`
- `heading_hierarchy_matches`
- `callout_count_matches`
- `embedded_table_positions_match`
- `numbered_list_structure_matches`
- `links_preserved`
- `prior_block_intact`
- `section_four_written = false`
- `support_payload_fingerprints_absent_from_report = true`

The copy gate requires the following for the resolved `report_period_key`. Count only headings identified with this period using the cutoff/year and adjacent source-block context, not same-text headings from prior years; more than one copy of this current period still fails.

```text
toc_prefix_before = [source_week_heading, next_historical_week_heading]
toc_prefix_after  = [target_week_heading, source_week_heading, next_historical_week_heading]
target_week_heading_count = 1
source_week_unchanged = true
```

Do not treat a duplicated block's mere existence as proof that it was inserted in the newest-first position.

Live completion requires every layout check above to be verified. A correct data calculation pasted as an unformatted text block is not a completed weekly report.

Current-week stale checks must be isolated to the content from `target_week_heading` up to but excluding `source_week_heading`. Historical matches below that boundary are expected and must not trigger broad replacement.

## Evidence ledger

For every field written in sections 1-3 or a planning sheet, retain:

- Source title or filename.
- Business date or period.
- Sheet/tab/section.
- Raw value.
- Transformation or formula, if any.
- Final displayed value.
- Verification status: `verified`, `conflicting`, `missing`, or `stale`.
- Value class and action: `month_static/keep`, `cutoff_dynamic/replace`, `weekly_dynamic/replace`, or `structural_cleanup/delete_surplus`.
- For every clipboard transaction: active target title/URL, exact anchor/range, unique payload fingerprint, expected effect, forbidden destination, and post-paste verification result.

Do not create evidence entries for section 4 unless the user explicitly includes it in a later request.

### Final ledger completeness and independence

New full-week final ledgers require a nonempty actual `paste_transactions` list; a no-write audit is not a completed full-week ledger. Every transaction has nonblank foreground/target identity. Reject duplicate or invalid merchant IDs in every upstream, recovery and promotion list before set comparison; never hide duplicate displayed merchants with set conversion.

Record `scope_review: {authorization_ref, authorized_destinations, actual_destinations, actual_created_worksheets}` using exact destination URLs and the actual created sheet identities (normally an empty list). Actual destinations and every transaction target must fall inside user-authorized destinations. A separately requested new worksheet needs both `authorized_new_worksheets` and `new_worksheet_user_request_ref`; an assistant-created artifact or internal receipt is not that authorization.

Record `execution_actors: {executor_ids, decision_ids}`, the current `run_id` / `scope_revision`, and `independent_qa: {agent_id, model_policy, spawn_args, model, reasoning_effort, model_metadata_status, status, dispatch_ref, evidence_ref, scope_revision}`. Final QA is a distinct actor inheriting the current session, with PASS for this revision and actual dispatch/result references. Its recorded actual `spawn_args` must omit `model` and `reasoning_effort`; `inherit` is never an actual model ID. If runtime metadata is exposed, record the observed fields and `model_metadata_ref` with `model_metadata_status: observed`; unavailable fields remain null. If neither field is exposed, use `model_metadata_status: unavailable`, both fields null, and explicitly report the inheritance request rather than guessing. Legacy explicit fixed policies still require their configured model/effort, but are not the active default. Do not retrofit new fields into historical acceptance. The browser ledger must carry the identical run/revision and verified mutations for the written documents. These are recorded-evidence checks, not automatic model switching or verification of reference truth.

Current final CLI acceptance requires `--browser-session-ledger`; the explicit `--legacy-check` is field diagnosis only, never a current completion claim. Do not fabricate new fields in old accepted ledgers to retrofit compliance.
