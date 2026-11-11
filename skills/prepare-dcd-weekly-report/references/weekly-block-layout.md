# Feishu Weekly Block Layout Contract

> 历史实现参考，非当前现场执行入口。本文件记录旧 Chrome/CUA、原页复制或当时的运行约定；这些浏览器/复制/绑定/模型调度步骤在团队版中禁止直接执行。仅复用不冲突的数据冻结、原生格式、一次性发送、失败审计等通用门禁。当前唯一入口为 ../SKILL.md，独立副本协议与 browser-session-lifecycle.md 优先；旧本地测试或旧成功记录不证明 Ego 完整流程已适配。

Use the latest user-approved template version as the layout authority, normally the immediately previous completed weekly block. If it is `weekly-2026-10-v2`, read `template-v2.md` and use `config/weekly-template-v2.json`; an older completed block cannot override the user's new format. Preserve native copy/paste; do not imitate it with newly typed Markdown or plain text. User screenshots record semantic positions, not persistent live block IDs.

## Block boundary

Select from the previous week heading (for example, `8月W1-时间进度...`) through the end of `四、后链路优秀商家案例分享`, stopping immediately before the next historical week heading.

The selection must include:

- Week heading and time-progress text.
- The four top-level sections for the selected version. Legacy uses `三、今年未推广商家运营规划`; V2 uses `三、独立付费专项` (updated or deferred according to the current scoped profile and authorized run). V2's `4.存量下降分析 / 5.年度掉签回捞 / 6.下周目标规划` are sub-sections of vehicle, not top-level section 4.
- Bold labels and heading levels.
- Callout or quote-style analysis blocks.
- Recovery/new-sign and dropped-merchant embedded tables or their established positions.
- Numbered/bulleted lists, links, blank lines, and separators.

## Copy and update sequence

Treat duplication as an atomic copy transaction:

Resolve week identity with `report_period_key` (including year), the verified cutoff, and the adjacent source-block position. All target-existence/count checks below refer to that resolved period, not every same-text heading across the document's past years. Multiple copies of the actual current period still fail; a prior-year same-text heading must remain untouched.

1. From the TOC and main editor, record `source_week`, `target_week`, and `next_historical_week`. Before copying, the local TOC sequence must begin `[source_week, next_historical_week]`, and `target_week` must not already exist unless the run is explicitly resuming an audited partial block.
2. Select the complete source block in the main editor. Do not use the same heading text in the TOC/sidebar as the selection start.
3. Copy it and verify one rich Feishu record payload whose text begins with `source_week` and ends before `next_historical_week`.
4. Place one insertion point immediately before the main-editor `source_week` heading. The caret must be outside the source heading's text and outside its section 4 content.
5. Paste once.
6. Rename the duplicate heading to `target_week` immediately, before changing any other field.
7. Require the TOC prefix `[target_week, source_week, next_historical_week]`; exactly one target heading; the original source heading and source block still intact; and one set of sections 1-4 within the duplicate.
8. Compare callout/table/list counts with the selected-version source block. Only then replace its required fields. V2 daily-vehicle and section 3 follow the current scoped profile: `required_source_backed` full-week runs refresh their non-target dynamic fields through `source-backed-refresh.md`; an amendment refreshes only its authorized `required_fields`. Preserve them only when currently deferred or outside that amendment, never because an old run skipped them. Monthly targets remain protected.
9. Leave section 4 for the user.

Existence is not a position check. A duplicate that appears inside or below the dynamically resolved source week fails even if all copied content is visible. On failure, freeze the state and use the recovery gate; do not edit fields, paste again, or use repeated Undo.

The copy preserves last week's structure, not last week's dynamic content. After current values are inserted, remove structural residue that no longer belongs to the current week: surplus table rows, visible blank rows, prior-week merchant rows, and duplicate pasted sentences. Preserve intentional spacing between sections, but do not confuse table placeholder rows with required document spacing.

Do not delete the duplicated block and paste a newly generated text report. Do not convert callouts or tables into paragraphs. Do not reorder or rename sections.

## Formatted vehicle tables

Use the freshly generated `zhoubao_YYYYMMDD.xlsx`:

Resolve source ranges from the builder's `table-source.json`, not a remembered table start. The generated output may have a title and blank line above the header. Inspect current native total rows separately from payload detail rows. Use the relevant operation in `write-primitives.md`; do not try a failed clipboard/format route again on the next table.

Choose one route before writing; do not alternate between them during an ambiguous paste:

- When the duplicated block already has the correct native table and the current component supports the verified values route, retain its header, widths, links and native styling. Replace the complete detail matrix from the frozen source in one range, then adjust the exact surplus/missing rows and check the resulting uniform native format. This is the previously accepted in-place route, not a substitute plain-text table.
- When no suitable native table exists or faithful formatting cannot be retained by range update, open the current comparison in WPS, select the complete formatted `RecoveryMerchantTable` or `RiskMerchantTable` (or actual manifest range), and transfer that full rich table to its existing anchor. Verify the rich channel before Paste; do not assume it populated a different session clipboard.

Zero current rows means one preserved native header and no old detail rows; do not attempt an empty clipboard paste. If the chosen route is unavailable, stop before mutation and get a bounded alternative reviewed. Do not invent another HTML converter while live writing.

For full rich transfer, paste each source as one complete formatted range, including the header and every current detail row. For in-place update, write every current detail value and retain the original header. Both routes must result in one continuous native Feishu table at the existing anchor; do not append new rows as plain text or a second differently styled table.

Do not paste a screenshot. Preserve selectable table content. Verify headers, number of data rows, merchant names, owner, and signed change columns after each paste. Then reconcile the visible row count to exactly `1 + current detail rows`. Delete surplus inherited rows through the table row operation; do not leave them as empty colored rows. If new rows do not inherit the previous table's formatting, replace the whole table from the formatted WPS range or normalize those rows before continuing.

## Section 4 boundary

The block copy may carry the previous case because it preserves the full layout. The skill must not edit or validate that copied case as current data. Leave it for the user and report it as `user-owned / not filled`. If the user has already changed the current-week section 4, do not overwrite it.

## Visual completion gate

Compare the current block with the previous block and verify:

- Same four-section order.
- Same heading hierarchy.
- Same callout positions.
- Same embedded-table positions and presentation.
- Same list style, links, separators, and spacing.
- No missing or duplicated section.
- No stale copied value at required cutoff-dynamic or weekly-dynamic points; unchanged verified month-static targets are allowed. Explicitly deferred/user-owned areas are preserved, excluded from completion claims and broad stale-value cleanup.
- Recovery/new-sign and dropped tables each contain one header plus the exact current detail rows, with no blank rows, old merchant rows, loose rows, or style break.
- V2 additionally checks inventory-decline and annual-unrecovered tables independently by section path even when their headers are identical; next-week plan occurs only at vehicle sub-section 6. User-owned targets remain unchanged. For daily-vehicle/independent-paid fields currently required by the scoped profile and run, verify current source periods and every refreshed dynamic slot after save/reload; missing sources or stale values fail completion. Only currently deferred or amendment-excluded areas remain unchanged, without a refresh claim.
- Historical week remains intact.
- The current-block boundaries are `target_week` through immediately before `source_week`; stale scans and row/signature checks run only inside those boundaries.
- No unique payload fingerprint from a supporting sheet (for example its first/last merchant IDs plus follow-up note) appears as loose report text.

Fail the layout gate if the result is only a newly written text block, even when its numbers are correct.
