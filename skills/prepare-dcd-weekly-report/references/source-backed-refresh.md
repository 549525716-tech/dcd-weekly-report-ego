# 来源、行动清单与标签继承契约

> 团队版优先条款：本文来源与动态槽门禁继续有效。本人、源母版和独立副本显式映射，运行有效 scope 必须绑定副本；不能因换成副本 URL 导致门禁失效。个人标签索引及真实归档不进仓库、不跨人继承。浏览器只用本任务 Ego Space，旧页面控制描述不授权使用 Chrome。

用于启用 `required_source_backed` 的接收方，以及明确要求修正计划/留底人工标签的运行。当前用户授权优先；本文件不是对其他接收方的额外写入授权。

## 一份当前范围契约

`scripts/weekly_business_contract.py` 的 `weekly-business-contract.v1` 接入实际 `plan_weekly_run`、`run_weekly_batch` 初始化/完整性/最终QA、`check_write_intent` 和最终 ledger。不要只运行纯函数后绕过队列。主执行从配置所在项目目录调用 runner；planner CLI 读取当前 `report-profile.json`，或明确的 `profile_path`。

冻结 manifest 顶层放 `owner`、`cutoff`、`weekly_business_contract` 与实际表/正文载荷。调度请求也带同一个 contract。contract 字段：

```text
schema = weekly-business-contract.v1
mode = full_week | existing_draft | amendment | sheet_update
owner, report_url, period（实际scope.week）, period_key（YYYY-MM-Wn）
cutoff, previous_cutoff（YYYY-MM-DD）, authorization_ref
policies = {daily_vehicle: required_source_backed, independent_paid: required_source_backed}
required_fields = 本次实际授权的 daily_vehicle / independent_paid / action_plan 数组
daily_vehicle = {source, target（观察到的原目标，只读）}
independent_paid = 同负责人/本月1日到截止日的实际来源
action_plan = build_action_plan(...) 的完整输出（需要计划时）
protected_targets[] = {scope,cell（A1格式）,value（观察到的原目标）,evidence_ref}
slots[] = {slot_id,metric,action:write,task_key,recipe_id,scope,target_range,payload_pointer,binding}
```

局部日均 amendment 的 required_fields 只有 `daily_vehicle`，不因未涉及的独立付费来源缺失而阻断；full_week/existing_draft 必须覆盖 profile 要求的日均与独立付费。不能通过把模式改名或复制旧 defer/keep 规避当前任务范围。required输入slot需实际发送、局部读回、最终保存刷新读回；原生公式派生slot用下述formula_readback路径，刷新输入后读回原公式与结果，不直接写数字。目标不放进写入槽，后链路完全不变。

`binding` 为 `{cell:[零基行,零基列],precision:显示小数位,scale:1}`，或正文 `{prefix, suffix, precision, scale:1}`；仅已定义为比率的 `daily_vehicle.attainment` 允许 scale=100 显示百分数，其余指标只能1，不允许0、负数或任意缩放。矩阵绑定值使用数值文本而不是带 `%` 的文本。`payload_pointer` 指向完整对象（含 `values_tsv` 或 `final_body`），与真实 intent 完全一致。冻结值和实际读回都从该位置提取比较，不接收“我已经核对”的布尔值替代。

月目标保护覆盖同batch所有实际值写入，不只声明的slot或同manifest任务。anchor改名不能规避。不同原生表可能都有A4：有实际表身份时，protected_targets记录 `table_id`，intent冻结 `target_table_id/table_identity_ref`；写前写后必须提供真实 `observed_target_table_id/observed_table_identity_ref`。缺可区分原生表身份时同文档/期间交叠范围保守阻断，不能猜成另一张表。只读目标的最终原值仍需保存后读回核验。

full_week的contract.previous_cutoff必须精确等于实际run_identity.source_cutoff；旧周基线不能仅靠目标截止日一致通过。无source_cutoff的amendment保持本次明确对比范围，不虚构全周复制身份。

最终 ledger 包含 `weekly_business_manifest` 和 `weekly_business_readbacks`（以task_key为键，真实 observed_scope / observed_result_ref / observed_values 或 observed_text）。当前期的来源、日期、所有必填槽覆盖、派生合计和实际读回都通过才可验收；本地 checker PASS 不是现场完成证明。

## 日均车源：完整历史逐日窗口

调用 `calculate_daily_vehicle(owner=..., cutoff=..., previous_cutoff=..., source=..., target=...)`。

source 字段：`kind:daily_vehicle_series`、owner、url、panel、metric、evidence_ref、`metric_basis:daily_snapshot_total`、window_start、window_end、`rows:[{date,value}]`。需要覆盖本月1日至本期截止、上期所在月1日至上期截止、上月完整自然月；函数要求从这些窗口最早日期到本期截止的逐日记录完整且唯一。空缺不等于0，不插值；实际0可保留。不得拿当前滚动均值、两张周快照或累计车源除天数替代。

六个动态 metric：`daily_vehicle.current_mean / attainment / gap / previous_mean / week_growth / previous_month_mean`。其中 week_growth=本期月内日均−上期月内日均，previous_month_mean=上月全月日均。目标原样只读；缺目标时比例/GAP依赖不得编造或当0通过。示例本期10/23、上期10/16需要9/1..10/23全部每日值；这是该报告期的窗口，不是固定以后日期。

### 原生公式派生槽：只写输入，不覆写公式

若当前母版观察到C4=`=B4/A4`、D4=`=A4-B4`、F4=`=B4-E4`，冻结 `daily_vehicle.cells:{target:A4,current_mean:B4,attainment:C4,gap:D4,previous_mean:E4,week_growth:F4,previous_month_mean:G4}`（其他行按真实位置变更）。B/E/G使用各自单格write任务，binding.cell均为[0,0]；A只读，C/D/F不能变成数值写任务。输入保留足够计算精度，显示格式另外保留，不因原表显示整数先把源均值截断。

每个派生slot使用 `{slot_id,metric,action:formula_readback,task_key:最后输入任务,trigger_task_keys:[三个真实输入task_key],recipe_id:sheet_values_v1,scope,cell,original_formula,formula_source_ref,binding:{precision,scale}}`，不带payload_pointer/target_range。原公式必须与已观察语义单元格完全相符；未知表达式停止，不改造公式。最后输入任务的真实postcheck附 `observed_formula_cells:{C4:{formula:"=B4/A4",value:实际显示数字},D4:{...},F4:{...}}`；公式栏/原生属性和数值都要观察，不把预计公式/计算值抄成读回。sender透传此观察，runner保留并校验。缺公式、公式被数字替代、提前于最后输入的派生读回或结果不符，都不能通过。最终保存刷新再提供同样真实读回给QA。

## 独立付费：本期实际与目标分开

只使用已授权仪表盘内的可见明细和原生下载菜单。用户已移除无权限的 `/aeolus/pages/dataQuery` / “查看数据” / 查询编辑器支路，不打开、不重试、不作为必需取数或兜底步骤；缺字段只记录真实缺口，不能因此绕权限或取消整个独立付费更新。

source.panel必须是实际观察到的 `独立付费管理`，metric必须明确表示独立付费（含“独立付费”或规范键`independent_paid`），不接受核心指标、总推广、营销包、推广包或C2语义。kind自报不能替代这两项约束；未知原始字段先核实，不能靠重命名错误来源通过。

从当前 profile 的独立付费管理取得同负责人、同截止日来源；不得拿核心推广总额或原始C2代替。源为 `kind:aeolus_independent_paid, owner, window_start:当月1日, window_end:截止日, url, panel, metric, evidence_ref, field_inventory`。field_inventory完整记录当前模板所有目标/动态字段：`[{field_id,kind:target|dynamic,metric（动态字段名）,value,evidence_ref}]`。每个dynamic自动生成 `independent_paid.<metric>` 并必须有真实刷新槽；缺值阻断，不只更新一格冒称整节。派生值的evidence_ref须追溯原始来源和独立计算，不能自行填预期数。用户目标只读，不代填，不把固定20元/天、历史示例或推测写成公司规则。无法验证的动态项保留partial，不能以旧数据展示为已更新。

existing_draft 当前证据可带 `source_backed_fields:[daily_vehicle,independent_paid]`，protected_snapshot只保留实际未修改的区域及全部月目标/后链路。第三节任务必须绑定上述来源契约中的独立付费slot，不能仅改section_index绕过旧保护。

### 独立付费日期证据闸门

`window_start/window_end` 是待核断言，不是日期证据。源导出没有日期列时，不得以文件名、作者摘要、preflight的自述或相似金额证明窗口。上述source及 `validate_promotion_sources` 的独立付费源都必须含：

```json
{"date_evidence":{"schema":"aeolus-date-evidence.v1","role":"current_mtd","raw_ui_path":"/absolute/run/paid-mtd-ui.txt","raw_ui_sha256":"<actual 64-hex SHA256>","observation_ref":"<actual tool observation reference>","result_scope":"independent_paid_detail","result_excerpt":"- generic: 车商独立付费明细","visible_result_capture":{"path":"/absolute/run/paid-mtd-detail.png","sha256":"<actual screenshot SHA256>","observation_ref":"<actual screenshot tool reference>"}}}
```

保存未经改写的实际 DOM snapshot；`result_scope`为`independent_paid_detail`时`result_excerpt`逐字摘取唯一明细表标题；只有current_mtd还可用`owner_amount_card`与原始负责人/独立付费金额/金额三行。`scripts/aeolus_date_evidence.py` 只读原始文件并复算SHA256，读取已观察格式中的唯一全局 `generic: 时间` 后实际范围、selected `独立付费管理`及对应结果位置，拒绝查询中/加载中及未关闭日期输入框。day允许全局只显示一个日期，严格等价start=end；不把该表示放宽到MTD。局部副图的“本月”不替代全局金额窗口；不支持的页面结构应停止核实，不能改写raw为检查器期望的文本。

`visible_result_capture`必须引用当次实际可见结果的PNG/JPEG截图、实际SHA256和工具ref；程序仅核文件/摘要/图片签名，独立QA必须看图核可见源位置、日期、金额及表的刷新语义。哈希只证明引用字节一致，不能证明图中内容或来源真实性；返回`raw_capture_checked_requires_visual_and_amount_qa`不等于金额或现场验收通过。

角色只能为 `current_mtd / week / day / comparison`；本期入口只收current_mtd且严格业务月初..cutoff，不接受历史、未来一天或T-1替代。周/日/环比另存来源，历史月只能comparison，不重标为本期。完成历史查询后恢复本期日期并等查询结束；最终ledger另带 `independent_paid_closeout_date_evidence`，同schema、current_mtd、不同于取数时的真实observation_ref，以及resolve后不同的独立原始文件路径；两次稳定UI相同可以具有相同SHA，但不能只给同文件换ref或使用路径别名。`validate_live_run_ledger`实际消费此证据，缺失或仍在历史窗口不能通过；完成该观察后再释放控制，不为补验证重新绑定。

日期闸门不是金额QA：DOM中仍存在的离屏月度卡可能是缓存，不能证明当前周/日明细已刷新。本期金额与明细也必须保留实际可见源结果/截图；取周、日或环比时定位当次可见明细表及其汇总，不拿月度TOP3卡当结果。金额、导出逐行内容与实际可见表的对应须由源复算和独立QA核实，不凭date guard PASS交付。

唤出导出工具条只点击已观察的空白表头，绝不点击漏斗图标（`FilterFillLegacy`）；通过唯一明细卡片下的 `svg.arco-icon-more` 定位下载。现场复核已确认一次误点该漏斗导致明细取消全局筛选关联、BD卡仍正确，进而把WEEK/DAY导出成全月；这与此前9月基线未恢复是不同事件，不得反推上次也是误点导致。导出后按负责人将总额及数个代表商家ID与同窗口可见明细核对，不一致的文件隔离，不得用于周报写入。

## 一个按ID解析的最终行动清单

`build_action_plan(owner,cutoff,candidates,exclusions,quantity_overrides)`：candidates 每商户ID唯一，含 owner/cutoff/source_ref/action/quantity，可含 promotion_amount；action为 new_sign/recovery/existing_stock_growth。冲突的重复ID先对齐真实来源，不默默取最后一行。exclusions 和 quantity_overrides 每项含 merchant_id/owner/cutoff/authorization_ref，后者还有 quantity。当前明确删除优先，绝不从旧名单恢复；但不把缺数据误认作用户删除。

所有正文和配套合计取输出 entries/totals，不保护历史冻结总数。总量=新签+回捞+存量，排除先执行再求和，覆盖修改后重算。计划不是成交/承诺。最终 ledger 的 action_reconciliation 可附 `canonical_action_plan` 与同一 `vehicle_totals`；被明确排除的ID从强制覆盖集合扣除，不能在目标计划复活。当前用户不要求修订的历史计划保持原样。

## 完整留底人工标签；下周仅原生复用

下周准备标签时，先检查 `<project>/outputs/weekly-merchant-tags/index.json`（本项目私有发现入口，不是全局配置）。存在时优先读取索引，核对 owner、list_type、source_period、captured_at 与 `archive_file`，计算完整归档文件的 SHA256 并与 `archive_sha256` 一致后，再读取全档、校验 `merchant-tag-archive.v1`。索引只定位证据，不保存或代替逐商户标签，不能把 `complete_owner_scope` 自述当成全档验证。路径缺失、哈希不符或归档身份冲突时停止该继承项并核实，不用旧默认标签顶替；索引不存在不等于没有历史标签，应核对当前已授权的归档来源。按下述 owner+merchant_id+list_type 规则选择最新人工值，保留 source_period 审计；不按行号、商户同名或索引摘要复用。索引及其引用的私有归档仅留当前项目，不写全局记忆，也不随 Skill/他人的 portable 包交付；已有有效索引/归档直接复用，不为发现路径重复生成。

档案为 `merchant-tag-archive.v1`，records 每行保存 owner、merchant_id、稳定 list_type（掉签与存量下滑分开）、source_period、带时区captured_at、source:{url,sheet_id,range,evidence_ref}、fields。每个原生字段含显式 value（`""`/null/是/否/多选数组都原样）、cell_type、cell_ref，及实际可见的 options/颜色/样式/validation 等元数据。没有观察到隐藏 validation 就不编。类型未知写 `unknown`，可归档但禁止原生复用。不遗漏空白，不把“否”当作未填。档案只进入本项目私有运行目录，不写全局记忆、不进入便携包。

`inherit_native_tags` 按 owner+ID+list_type 找 cutoff前最新 captured_at，保留其 source_period 审计。最新明确空白也覆盖更早非空标签，不能被默认值填回；没有归档记录才报告 NO_ARCHIVED_LABEL。最新冲突、未知类型、目标选项不兼容都停止该字段，不按商家同名猜。下周目标仍需实际观察原生下拉类型和选项；继承结果 action=native_option_selection_only，不能直接作为纯文本/TSV发送。现有TSV发送器不实现原生选项选择，`native_dropdown_bindings` 会被写入门禁拒绝；实际支持的原生选择路线必须另有真实UI操作与保存后原生属性读回。档案成功不等于标签在线写入完成。

写入manifest可带 `merchant_tag_archive` 和 `native_dropdown_bindings:[{task_key,owner,merchant_id,list_type,target_fields,before,resolved}]`，resolved必须严格等于继承函数输出；batch与实际write-intent会复核，不信任作者自己填写的默认标签。仅该task_key的原生绑定禁止TSV，不阻断同manifest中无关的日均数字任务。
