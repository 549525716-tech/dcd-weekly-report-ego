# Bounded screenshot and crash-resume implementation

> 历史实现参考，非当前现场执行入口。本文件记录旧 Chrome/CUA、原页复制或当时的运行约定；这些浏览器/复制/绑定/模型调度步骤在团队版中禁止直接执行。仅复用不冲突的数据冻结、原生格式、一次性发送、失败审计等通用门禁。当前唯一入口为 ../SKILL.md，独立副本协议与 browser-session-lifecycle.md 优先；旧本地测试或旧成功记录不证明 Ego 完整流程已适配。

Use only for screenshot capture or recovery of the same authorized report run.
These guards do not fix Chrome internals, grant permission, release controllers,
or prove an entire report is saved and accepted.

## Screenshot

Use `executor.captureScreenshot({tab, request:{clip:{x:0,y:0,width:1200,height:800}}})`
through the installed sender. The tab must already be owned by the sole controller.
The helper performs one read-only **function** evaluate (not a source-string
function) to observe layout viewport, visual viewport and DPR, then at most one
documented `tab.screenshot({fullPage:false,clip})`. No `getScreenshot` fallback,
full page, resize, zoom, reload, retry loop or timeout race.

- Request cap: each output pixel edge <=4096; total <=10,000,000 pixels.
- Reject unknown, nonfinite, huge CSS viewport, unsupported DPR, visual pinch/pan,
  out-of-bounds clip, or full-page requests **before** screenshot dispatch.
- Default capture shrinks the rectangle to the cap; it does not resize the image.
  `cropped:true` means the image is not evidence for excluded page edges.
- Returned PNG/JPEG dimensions must match either the exact CSS rectangle or the
  same rectangle at observed DPR (uniform discrete modes, not an arbitrary range);
  encoded bytes and dimensions are capped. Use the returned MIME type for extension.
- A returned oversized image is detectable only after capture; these limits
  cannot prevent a malfunctioning host from ignoring the requested rectangle.
- Unsupported output/read results are errors, not permission for another route.

## Rebind the original queue, not the business plan

`weekly_execution_runtime.py --state <original-state> --continuation <current-request>
rebind --review <review.json>` is an explicit no-write migration.

1. Stop dispatch. Audit the previous call's settled state and actual effect;
   quiesce the old controller and resolve ownership. Do not revoke an in-flight write.
2. Find the existing document and original copied target week with current supported
   UI APIs. Read full target/source boundaries and stable `data-record-id`, fresh
   `data-block-id`/`data-zone-id`, actual text/style and current owner/session/tab.
3. Preserve the original copy-result DOM and native `docx/record` clipboard evidence.
   Fresh snapshots are separately saved, timestamped within 120 seconds and hashed.
   Never replace old evidence with a new page snapshot or overwrite an earlier epoch.
4. Build `weekly-binding-rebase.v1` with exact state SHA, previous transition hash,
   decision/audit/provenance references, hashed baseline target/source and fresh
   snapshot, from/to binding, and settled/no-extra-write/no-conflict facts. Schema
   and executable examples are in `test_resume_binding.py`; don't invent fields.
5. The command matches original records one-to-one, requires unique ordered target
   and source headings, preserves original source/history content and maps locators.
   Missing/duplicate week, changed history, stale snapshot/hash or active prior
   span/style repair rejects the migration. V1 supports original report-block
   full/bootstrap queues with a real DONE copy receipt, not arbitrary sync ranges
   or bounded-update queues.
6. Success appends a hashed binding epoch, changes only effective runtime locators,
   and revokes old non-DONE tickets. Original intent/source/final values, DONE tasks,
   attempts and failure history remain. Rebind never re-arms a write or replays Copy.
7. Recreate observers around the **current** tab, not a stale closure. Pass the
   inspected sealed binding to sender `write/audit`, with fresh binding and locator
   observation evidence. Claim checks the epoch again via `--binding -` stdin.
   If the old effect is already correct, audit/record closes it with zero writes;
   otherwise use the existing bounded repair gate, not a second blind send.

Run `verify_execution_release.py --output <new-test-report.json>` after changes.

The maintained native fixture now covers copy → write → uncertain effect →
settled audit → rebind → next dual-zone cell → final queue validation, plus a
second rebind and completion-time rebind. DONE tasks retain the epoch of their
actual receipts. A fresh postcheck never borrows an old session's selection
endpoints. When queue record succeeded but the companion save was interrupted,
the runtime only reconciles the exact durable attempt/preflight/payload/receipt;
it never re-sends or creates a fresh state. At all-DONE, fresh source and target
headings can establish the read-only binding without a fictitious current task.
Missing archived resume fixtures/other skipped required tests are not a release PASS.
Automated fault injection and a bounded live screenshot are not a live crash/restart
write acceptance. Never intentionally crash Chrome or alter a historical week to
manufacture a positive test.
