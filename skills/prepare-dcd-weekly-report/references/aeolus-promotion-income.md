# Aeolus Promotion Income

Use this supporting workflow only when the copied weekly-report commercial section already needs promotion-income actuals/detail or the user explicitly asks for it. This dashboard is one data source, not the weekly-report template and not the main workflow shown by the second recording.

## Dashboard

- Title: `profile.dashboards.promotion_income.title`
- Route: `profile.dashboards.promotion_income.url`
- Tab: `profile.dashboards.promotion_income.tab`

The route is resolved from the authorized team registry into the recipient's runtime profile. Never fall back to a private URL captured from an original operator's recording or browser history.

Do not open the standalone `/aeolus/pages/dataQuery` route or follow `查看数据` / query-editor links for this weekly workflow. The recipient explicitly removed that repeatedly unauthorized branch; it is not a required source or a fallback. Read the authorized dashboard's rendered cards/detail tables and its normal download menu only. A visible query link is not an instruction to explore it. If a necessary field is unavailable there, retain that field as unresolved rather than retrying the denied branch, bypassing access controls, or substituting a different metric. This exclusion does not skip the required core, independent-paid or daily-vehicle dashboard data.

`promotion_income` is the core-total route, not an independent-paid alias. Resolve the independent-paid management route from the current authorized team registry/profile and verify its actual panel. If the current profile has no supported route, record the missing source instead of importing a personal evidence archive. Do not treat tolerance of an unknown profile key as implemented routing, overwrite the core route with an independent sheetId, or package private source links. If no verified recipient-owned independent entry exists, stop that source dependency.

## Extraction

1. Open the configured dashboard only in this task's new-and-retained Ego Lite TaskSpace, using the recipient's own login. Never use Chrome or user-existing tabs.
2. Use the frozen report month and cutoff from the current run contract. Select an explicit range from that month's first day through the report cutoff; a current `本月` preset is usable only if its visible end date exactly matches that cutoff. Only an ad hoc request with no fixed report cutoff may default to `本月` through T-1.
3. Apply the range, wait for the query to finish, then verify the actual displayed start and end dates against the authorized range. An edited input or a still-loading result is not applied-date evidence. Record the displayed end date as `promotion_cutoff_date`; do not infer it from today alone or substitute the current T-1 for a fixed weekly cutoff.
4. Match the report owner by selecting the `BD` filter when practical. If no BD filter is applied, use an owner card only when the visible name uniquely matches the report owner.
5. Extract these visible values:
   - `本月推广收入` or the matching owner card -> `promotion_actual_to_date`
   - `昨日营销包收入` -> `promotion_marketing_package_actual`
   - `昨日独立付费收入` -> core-tile reconciliation evidence only; not the independent-paid management source
   - `昨日推广币回收` -> `promotion_coin_recovery`
6. For `昨日...` tiles, establish the actual snapshot semantics from the visible source and selected range. The default `本月` workflow uses a T-1 month-to-date snapshot, not an isolated one-day amount; that label alone does not prove that a historical weekly cutoff has been applied. Stop if the source cannot provide the frozen cutoff.

When the user authorizes independent-paid actuals, read **独立付费管理** separately. Freeze its actual field, displayed month-to-date range, uniquely matched owner and evidence reference. The core page's independent-paid tile, marketing-package sales, and Excel `C2推广收入` do not substitute for that management-tab metric. Source availability alone does not authorize an otherwise deferred third section. However, when the current scoped policy is `required_source_backed` and the run's `required_fields` includes `independent_paid`, refresh its weekly dynamic fields from the fixed-cutoff source; an older deferred rule must not skip them. Preserve monthly targets. A narrower amendment follows its explicit `required_fields` without expanding into unrelated sections.

Independent-paid sources additionally require `date_evidence` from [source-backed-refresh.md](source-backed-refresh.md): retained raw applied UI snapshot, its actual SHA256, tool observation reference, an explicitly scoped result excerpt and `visible_result_capture` screenshot binding. Only current MTD may target the owner amount card; week/day/comparison must target the actual detail table, never an offscreen monthly card. Both `_source()` and `validate_promotion_sources()` read and check this evidence, not just author-declared dates. The current MTD role is strictly report-month day 1 through the report cutoff; week/day/comparison exports are separate roles. Only the day role accepts a single displayed date as start=end. Historical months cannot be relabelled current, and filename/author summary is not evidence when exports lack date columns. The observed dashboard-global Time range supplies the window; unrelated chart-local ranges do not override that scope. Screenshot bytes/hash validation is not visual or amount QA; an independent reviewer must inspect the actual visible result.

To reveal the export toolbar, use only an actually observed blank header area with no title/link/button ancestor, never the chart title, metric-definition link, or funnel (`FilterFillLegacy`). Locate Download through `svg.arco-icon-more` scoped to the uniquely identified detail card. Reading a card needs only a snapshot/scroll, not a click on its title. A verified recheck incident found that clicking that funnel detached the detail table from global filters while the BD card stayed correct, producing full-month WEEK/DAY exports; this is distinct from the earlier September-baseline-not-restored incident and must not be asserted as that earlier incident's cause. After exporting, reconcile the owner's total and several representative merchant IDs against the visible detail table for the same window; quarantine any mismatch and do not use it for report writes.

For paired total-promotion/independent-paid reporting, both sources must have the same verified owner, month start and cutoff. `scripts/commercial_formula_guard.py::validate_promotion_sources()` validates the frozen assertions (`source_kind: aeolus_core / aeolus_independent_paid`, `tab`, `owner`, `period_start`, `cutoff`, `field`, `value`, `dashboard_url`, `evidence_ref`). It does not fetch or certify source truth. Keep the two returned revenue metrics separate from C2 consumption unless the user explicitly authorizes a scoped composite display via `template-v2.md`'s `source_scope_override`. Preserving a separate C2 monthly actual applies only to the older `separate_source_unchanged` policy. When the current scoped authorization selects `base_plus_aeolus_all_consumers`, follow `template-v2.md`'s latest canonical rules: all formal upper/lower tables and prose consume the same `commercial_reporting`; raw C2 remains source evidence, not a second formal actual. Other recipients retain their existing default unless explicitly authorized. A value match or a small numerical residual is not proof that revenue and consumption are interchangeable; no per-merchant independent-paid target is introduced.

## Reconciliation

Calculate:

```text
component_total = promotion_marketing_package_actual
                + core_independent_paid_tile

promotion_component_reconciliation_delta = promotion_actual_to_date
                                         - component_total
```

- When promotion-coin recovery is zero, require the delta to be zero before publishing promotion detail.
- When recovery is non-zero or the delta is non-zero, retain every displayed raw value and stop before inferring a net formula.
- Keep the Aeolus cutoff separate from the Feishu overall-commercial cutoff. Never combine different-date components into an unlabeled same-day commercial total.

## Report and Planning Use

- Use `promotion_actual_to_date` against `promotion_month_target` and the Aeolus cutoff only when the existing copied commercial structure contains that comparison.
- Use marketing-package and independent-paid amounts only to fill compatible existing fields or explain existing wording. Do not create a new subsection or restyle the report around dashboard tiles.
- Use current merchant evidence to set the next marketing-package plan; do not derive merchant names from aggregate revenue cards.
- In `profile.documents.attainment_plan` -> `profile.documents.attainment_plan.promotion_sheet`, synchronize merchant count, total target, merchant names, and per-merchant amounts. Verify that the per-merchant amounts sum to the total target.

## Visible Verification

Before handoff, verify the visible month range, owner, four dashboard values, component reconciliation, planning-sheet total, and cloud-saved weekly report state.

After any historical comparison, restore the independent-paid page to the report's current MTD range and wait for settled results. Retain a new raw observation as final ledger `independent_paid_closeout_date_evidence`; its resolved file path and tool reference must both differ from acquisition evidence (identical bytes/hashes are valid for two unchanged captures). The final ledger guard rejects missing/reused acquisition observations and historical filters. Capture it before control release, never rebind solely to prove release. Local date validation is not amount QA, visibility proof or certification of undated export contents: retain visible source results/screenshots and independently reconcile amounts. An offscreen monthly TOP3 DOM node can remain cached after a week/day query; those roles must use the actually visible detail table, not that monthly card.


## Date controls

Explicit fixed-date fill (never dynamic「最近有数1天」): see [aeolus-date-controls.md](aeolus-date-controls.md).
