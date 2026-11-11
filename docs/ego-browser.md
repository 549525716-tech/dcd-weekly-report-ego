# Ego Lite 使用小教程

本项目仅支持 macOS：Python 3.11+、Node.js 22+，队列使用 POSIX `fcntl`。Ego Lite 浏览器可以有其他平台版本，但这不表示本项目已适配 Windows。

私有仓库邀请、Code → Download ZIP 和项目 `.venv` 依赖安装见 [README 首次准备](../README.md#首次准备)。Ego 安装与 Python 项目依赖是两件事；不要把 `pip` 安装到全局环境来修浏览器连接。

## 1. 安装与检查

从 [Ego Lite 官网](https://lite.ego.app/) 安装；按 [Codex 接入指南](https://lite.ego.app/document/zh/docs/codex) 连接 Agent。工具用法见 [官方 Ego Browser 文档](https://lite.ego.app/document/zh/docs/ego-browser)。

安装后在项目根目录运行：

```bash
python3 tools/weekly.py doctor
ego-browser skill
```

`doctor` 只检查本地依赖，不安装软件、不登录、不接管浏览器；它的 LOCAL_READY 不是飞书权限或网页联通验收。依赖缺失按检查结果处理；不要自动升级或修改全局配置。

`ego-browser skill` 必须完整读到 end of guide。以下按 v2.2.0 的 TaskSpace/Page API 说明，安装版本有变化时以当前 guide 为准，不照抄旧接口。

## 2. 给 Agent 的沟通方式

“只用 Ego Lite，为本次任务新建独立空间；姓名和本人周报链接使用当前个人配置。后续复用同一个空间，不操作我原来的页。需要我登录/扫码时交还控制并说明，等我确认后继续。”

首次登录必须本人完成，不把密码、Cookie、Token、浏览器 profile 或他人的会话复制给项目。一个新任务对应一个新 Space；不是每一轮对话、每一张表都新建 Space。

## 3. Agent 的最小只读示例

以下不会由本文自动执行，只有用户授权浏览器任务时才运行。唯一名称由当次运行生成，不要把示例名称用于重复恢复：

```bash
ego-browser nodejs -e '
const task = await taskSpace("weekly-unique-run-name");
const page = task.page("p1");
console.log({ spaceId: task.spaceId, page: page.label });
console.log(await page.snapshot());
'
```

记录返回的 spaceId。下一轮使用 `taskSpace(已记录的数字ID)` 恢复，不能又用新名字创建空间。Page 标签跨轮次保留，JavaScript 变量不保留。浏览器脚本不继承 shell cwd/env，读写文件使用实际绝对路径。

在本任务 p1 上导航已配置链接，不绑定用户原标签。选择器取当前 snapshot；接口不是 Playwright，不猜 `locator()` 或 `context()`。业务写入另外受独立副本协议约束，这个示例不赋予写入许可。

## 4. 登录、扫码或手动选择

需要本人处理时 Agent 调用 `await task.handOff()`，结束调用并说明动作。用户完成后说“已登录，继续”，Agent 按当前 guide 使用 `takeOverTaskSpace(真实ID)` 恢复同一空间。用户正在操作时不抢回控制；不以另建 Space 或切浏览器绕过提示。

## 5. 下载必须当轮保存

Agent 先监听下载，再点当前观察到的唯一下载入口，在同一个脚本中执行 `saveAs`：

```javascript
const waiting = page.waitForEvent("download", { timeout: 30000 });
await page.click("来自当前snapshot的唯一下载选择器");
const download = await waiting;
await download.saveAs("/当前项目绝对路径/.inputs/本次文件.xlsx");
```

选择器和路径是占位，执行前按本轮实际信息替换。`download.path()` 返回的临时文件会随 SDK 轮次清理，不能只记录临时路径就结束脚本。保存后核文件字节、工作表、内部业务日期和本人字段，不只看“下载完成”。

## 6. 完成与暂停不同

正常成功：先保存/读回/独立验收，再调用一次 `await task.finish({keep:[]})`；必须等待返回，之后不再操作 Page。交付结果必须留在浏览器时，只 keep 必要的实际结果 Page。不要逐个关用户页，也不要退出浏览器。

等待用户或错误暂停：不调用 finish 冒充成功；先审计在途写入，按 guide handOff，保留检查点并明确缺口。

收尾同时报告业务与控制两项。finish/handOff 的实际回执与可用的非重接管观察构成证据；没有完整观察时写“控制收尾未验证”。不能重新绑定已结束空间“再看一眼”，不能用页面关闭、横幅消失或 Agent 结束替代全部控制释放证明。
