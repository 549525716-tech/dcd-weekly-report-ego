# 懂车帝团队周报 · Ego Lite

把上一期飞书周报的原生版式复制为**独立副本**，用本人数据更新，再核验保存结果。团队共享相同数据来源、计算口径与模板；每位同事只需提供**姓名＋本人母版周报链接**完成初始化。

本项目供获授权的团队成员在私有仓库内使用。它是 Agent 工作流、离线计算与安全校验工具，不是无需登录、无需权限的一键云服务，也不代表完整线上流程已经实测通过。

## 直接复制给 Agent 的启动词

首次使用，在本项目目录中开始对话，把下面两处替换为本人信息：

> 请使用本项目的 prepare-dcd-weekly-report Skill，为我执行完整周报流程。姓名：张三；本人母版周报链接：https://你的租户.feishu.cn/wiki/你的文档。先初始化个人配置并检查环境，继承本仓库的团队共享来源和新版格式。浏览器只用 Ego Lite，为本任务新建一个独立 Space，后续复用同一 Space，不碰我的原窗口或标签。我的母版及其嵌入表只读；先生成文档和嵌入表 token 均独立的副本，再写本期数据，保留公式、样式、封面和标题结构。按本人姓名取数，商业化统一为基础＋推广；填写车源下周目标、商业化下周目标公式句和商家金额清单，第四节标“待本人补充”。配套表仅更新授权范围内的本人既有行。缺登录、权限或当月任务来源时说明具体缺口。交付前保存读回并由独立 QA 验收；业务状态与控制收尾状态分开报告。

后续周只需说：“按当前个人配置执行本周完整周报”。截止日、负责人、源文件业务日期仍需核对，不能把今天默认当周五。

## 首次准备

1. 让仓库管理员邀请你的 GitHub 账号，登录该账号并接受邀请后打开本私有仓库。浏览仓库首页，点击 **Code → Download ZIP**，解压到自己的工作目录，再在 Agent 中打开解压后的项目根目录；也可使用有权限的账号克隆。遇到 404/无权限先核账号与邀请，不索取他人 Token。ZIP 是当时版本的快照，后续更新需重新下载或通过 Git 同步，不覆盖自己的私有配置和数据。
2. 从 [Ego Lite 官网](https://lite.ego.app/) 安装浏览器；按 [Codex 接入指南](https://lite.ego.app/document/zh/docs/codex) 配置。浏览器 API 以安装版本的 `ego-browser skill` 为准，参见 [Ego Browser 文档](https://lite.ego.app/document/zh/docs/ego-browser)。
3. 当前项目支持 macOS；准备 Python 3.11+、Node.js 22+ 和项目所需依赖；运行 `doctor` 查看缺项。使用本人飞书和内部看板权限，扫码、登录或授权由本人完成，不复制他人的 Cookie 或浏览器配置。
4. 在项目根目录创建本地虚拟环境并安装依赖，不修改全局 Python 环境：

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

后续打开新终端时先进入项目根目录，再运行 `source .venv/bin/activate`。Agent 调用 Python 时也应使用本项目 `.venv/bin/python`，不要回退到缺少依赖的系统解释器。

5. 两字段初始化：

```bash
python3 tools/weekly.py init --owner '张三' --weekly-report-url 'https://你的租户.feishu.cn/wiki/你的文档'
python3 tools/weekly.py doctor
```

已有个人配置不能无提示覆盖。团队来源放在共享注册表，个人姓名、文档、证据和下载均留本地。姓名必须能在来源的负责人字段中唯一匹配；同名、别名或转区域需要核实，不能猜。

## 运行与验收

流程是“准备来源 → 只读母版 → 独立复制 → 按本人/期间计算 → 副本输入格改数 → 保存读回 → 独立验收”。复制后若任何目标嵌入表仍引用母版 token，立即停止写入。

`tools/weekly.py` 提供 `init / doctor / plan / compare / bind-copy / engine / verify / package`。查看各命令 `--help` 获取实际参数。`plan` 是离线计划，`compare` 是本地报表计算，`verify` 是本地发布检查；它们不操作飞书、不创建浏览器，不证明线上已完成。

Agent 在取得真实复制证据后，用 `bind-copy` 生成私有的 `execution.json`。调用底层队列、运行时或最终验收器时使用下面的显式绑定入口（将占位项替换为本次实际文件与参数）：

```text
python3 tools/weekly.py engine --profile <execution.json> <run_weekly_batch.py|weekly_execution_runtime.py|validate_live_run_ledger.py> [原脚本参数...]
```

`engine` 向子进程传入执行配置的绝对路径和 SHA256，最终验收器自动追加同一 `--profile`，不依赖当前工作目录寻找配置。不得将只读母版 `report-profile.json` 当执行配置；底层队列识别到未绑定独立副本时会拒绝派发。

两个输入只解决**个人初始化**，不替代平台权限、当前业务数据和每月变化的任务链接。共享注册表已配置当月链接时自动继承；跨月若缺新月链接，只就这个缺失来源询问一次，不沿用上月目标。源数据缺失不等于零。

## 数据保护

- 不提交 `report-profile.json`、`.inputs/`、`.runs/`、个人下载、商户明细、截图、标签归档、原始流水和登录信息。
- 发布仅包含 `config/release-files.json` 审查名单中的源码；新增文件未入名单会阻止打包。不要为通过检查把业务文件加入发布名单。
- 共享配置只放获本次授权的团队数据入口和通用规则，不放个人周报地址、个人执行记录或秘密凭证。私有仓库也不等于可以上传业务明细。
- 不修改原母版及其嵌入表；不新建未经要求的复盘工作表、不改他人行、不发送消息。
- 保留封面图片与原生样式；只更新副本的本人、报告期和相应动态内容。不得把上一期标题一字不改当“保真”，也不得重绘新格式冒充复制。

## 能力与已知边界

- `weekly_ego_adapter.mjs` 保留测试副本策略，并新增 `feishu_independent_delivery_copy`：须同时传入通过 `bind-copy` 生成的 `deliveryProfile` 与其绝对路径 `deliveryProfilePath`。每笔读盘核对配置及复制证据哈希，再由 UI executor 把配置绑定传入 Python，才允许嵌入表受控发送。新策略只有本地合成验证，不是完整线上驱动；不负责取数、整篇复制、正文编辑和通用控制收尾。不得删除校验或把测试策略伪装成生产支持。
- 原 Chrome/CUA 路线只作为历史故障与通用门禁的参考，禁止执行；当前入口以本仓库主 Skill 和 Ego 生命周期参考为准。
- 完整原生复制、公式、封面、当前页面权限和保存读回必须在每次授权运行中取得真实证据。本地测试 PASS 不能替代这些证据。
- 正常完成时按当前 Ego 官方 guide 调用本任务的 `finish`；需要用户登录时用 `handOff`，不是强行 finish。不得使用关闭应用、全局取消调试或重新连接来冒充控制已释放。

Windows 可安装 Ego 浏览器，但本项目队列依赖 POSIX `fcntl`，Windows 尚未支持。浏览器安装成功不代表整套项目可运行。安装、交接和下载示例见 [Ego 使用小教程](docs/ego-browser.md)。

详细规则：[Skill 入口](skills/prepare-dcd-weekly-report/SKILL.md)、[新版复制与交付](docs/周报1比1复制改数流程.md)、[团队配置和跨月](skills/prepare-dcd-weekly-report/references/profile-contract.md)、[Ego 生命周期](skills/prepare-dcd-weekly-report/references/browser-session-lifecycle.md)。
