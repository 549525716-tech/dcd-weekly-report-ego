# Ego Lite：单任务空间、交接、下载与收尾

唯一浏览器为 Ego Lite。每次浏览器工作前读取已安装 Ego Skill，再完整读取 `ego-browser skill`；本文件示例依据 v2.2.0，若安装版不同，以当前 guide 的真实 API 为准。禁止 Chrome、旧 CUA 或另起 Playwright 浏览器。

## 新任务新 Space，整轮复用

首次为本任务生成唯一名称，不使用已有用户空间；`taskSpace(name)` 可能恢复同名自有空间，所以名称应包含本次独有标记。保存返回的 spaceId 和 Page label。

```javascript
const task = await taskSpace("weekly-unique-run-name");
const page = task.page("p1");
console.log({ spaceId: task.spaceId, page: page.label });
// 此后仅导航本任务的 p1；目标 URL 来自当前有效配置。
```

后续轮次使用已记录的 ID，不能另建空间“恢复”：

```javascript
const task = await taskSpace(实际已记录的数字ID);
const page = task.page("p1");
```

上面的“实际已记录的数字ID”是说明占位，执行前换成真实数字。每个 `ego-browser nodejs` 调用是新 Node 进程，变量不跨轮次，Space/Page 标签跨轮次。脚本不继承 shell cwd/env，本地文件一律绝对路径。不要持久化 targetId 作为跨轮次身份。

复用 p1/已管理 Page；确需并存来源与副本再 newPage，不为每个字段开新页。refs 来自当前真实 snapshot，页面变动后重取；不用旧截图坐标或 Playwright locator API 猜接口。

## 本人登录与人工操作

需扫码、登录、权限提示、手动选择时先审计任何在途写入，然后：

```javascript
await task.handOff();
```

结束当前浏览器调用并说明用户需要完成什么。用户确认后，以当前 guide 的 `takeOverTaskSpace(真实ID)` 恢复同一空间，必要时仅 adopt 本任务的 unmanaged Page。不检查/切换浏览器 profile，不清 Cookie，不访问用户其他空间。

用户主动接管、空间 inactive/unassigned 时停止，不循环抢回控制。等待用户或错误暂停不能当成功调用 finish。

## 下载在同轮 saveAs

```javascript
const pending = page.waitForEvent("download", { timeout: 30000 });
await page.click("来自当前snapshot的唯一下载选择器");
const download = await pending;
await download.saveAs("/当前项目绝对路径/.inputs/已核验文件名.xlsx");
```

选择器和路径均须由本轮实际配置/观察替换。先监听再触发，`saveAs` 必须在同一脚本结束前完成；`download.path()` 的临时文件不是可交付文件。不能通过 raw CDP 改浏览器全局下载目录。保存后核实际字节、工作表、日期和本人字段，下载提示不等于文件有效。

## 取数与写入

取数使用页面已授权可见内容、原生下载和当前 guide 支持的方法；不进已移除的无权限查询编辑器。写入必须先通过独立副本协议和冻结载荷门禁，焦点/文档/原生表/选区均来自真实观察。

截图使用有界视口，禁止无尺寸限制全页截图。既有 screenshot guard 可复用，但本地 guard 测试不保证浏览器宿主稳定。

一次不明写入先审计保存与真实状态；不可重发、换快捷键或换空间试错。最多进行有新证据且符合当前 guide 的定向恢复；没有能力时停相应依赖。

## 正常完成

先保存、读回、完成独立验收，停止本任务执行者和所有待执行写入。记录需要用户继续查看的最终结果 Page，来源与中间页不保留。

```javascript
await task.finish({ keep: [] });
```

只调用一次并等待返回，放在最终浏览器轮次最后；finish 之后不得再操作 Page、重新绑定或重新打开来“验证释放”。若交付必须留在浏览器，仅 keep 实际结果 Page，例如 `keep:["p2"]`；该 Space 将交给用户，不把保留页冒称仍由 Agent 管理。

当前 guide 保护用户创建和未知来源标签；不手动逐个关闭这些页，不退出应用，不关闭用户原窗口。关闭本任务空间和结束控制分别记录。

## 错误、暂停与控制证据

错误/人工接管暂停不使用 finish，先审计在途状态并按 guide handOff；保留私有检查点，明确业务 partial/blocked。无法 handOff 或观察释放时报告限制，不保持不必要的自动重试。

保留业务验收状态与控制收尾状态两项。finish/handOff 回执说明真实调用结果；若虚拟鼠标或控制状态没有可用且不重接管的观察证据，写“控制收尾未验证”，不能仅凭横幅消失、代理结束或关闭页声称全部释放。不得猜不存在的 detach/disconnect API，不能全局取消其他任务。
