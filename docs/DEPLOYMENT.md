# 部署与运维方案（含更新韧性、风控处理、监控）

> 本文说明采集方式的选择、容量估算、长期运行和故障恢复。适用范围见 [采集方式与边界](../AGENTS.md#采集方式与边界)。

## 1. 交付形态

| 形态 | 用途 | 产物 |
| --- | --- | --- |
| 源码运行 | 开发与自用 | `.venv` + `python app.py --workbench --output data` |
| 现有便携打包 | 本地验证和维护备用 | `package_release.py` 打出的 ZIP（含 `CtripCollector.exe` 与 SHA256SUMS） |
| Windows 教师安装包 | 已有构建方法，待正式验收 | 一个 `CtripCollector-Setup-x64.exe`，包含工作台、可随包分发的依赖和桌面启动入口 |
| 输出目录 | 数据与安装文件分开保存 | 工作台中可查看和选择。数据库、CSV、报告和证据可整体备份 |

### Windows 交付入口

构建沿用现有 PyInstaller 目录包，外层用 Inno Setup 生成一个 Windows x64 安装文件。主程序按当前用户安装，桌面快捷方式用系统浏览器打开本机工作台。老师无需另装 Python 或配置命令行。OpenRefine 的 Windows 安装包内置 Java，并用现有浏览器访问本机工作台。EasySpider 提供解压即用的 Windows 包，适合参考便携备用形式。 [OpenRefine 安装说明](https://openrefine.org/docs/manual/installing) · [EasySpider 快速开始](https://github.com/NaiboWang/EasySpider/wiki/Quick-Start) · [PyInstaller 目录包](https://pyinstaller.org/en/stable/operating-mode.html#bundling-to-one-folder) · [Inno Setup 权限设置](https://jrsoftware.org/inno-setup/documentation/topic_setup_privilegesrequired.htm)

- 首次打开「App 采集」时检查 Android 环境、设备授权及携程安装状态。老师可连接已安装携程并授权的 Android 设备，也可使用经过交付验收的现有模拟器。开发与回归使用模拟器。若需提供模拟器安装向导，先验证虚拟化和所需磁盘空间，通过官方渠道提供缺失组件。连接后在电脑上选择对象、采集和导出。 [scrcpy 设备排查](https://github.com/Genymobile/scrcpy/blob/master/FAQ.md#adb-and-usb-issues) · [Android 模拟器加速条件](https://developer.android.com/studio/run/emulator-acceleration)
- 核对工作台资源、Android 运行资源，以及网页任务实际使用的浏览器。需要 Playwright 自带浏览器的任务随包提供已验证的对应 Chromium 版本，或在任务入口提前检查。已有用户运行 EXE 后才发现缺少设备读取所需的资源。 [UiAutomator2 打包反馈](https://github.com/openatx/uiautomator2/issues/1060) · [Playwright 打包说明](https://playwright.dev/python/docs/library#pyinstaller)
- 交付时附一个已验证的数据样例。App 对象目录、点评、AI 总结和媒体分别列出覆盖范围、页面展示数、实际采集数和停止原因，便于老师直接检查数据。

- 版本号 `major.minor`，每次交付打 tag；README 状态表与 ROADMAP 同步更新。
- 输出目录结构保持向后兼容：新版本必须能读旧目录（`coverage_audit` 与
  `workbench_preview` 对旧表只读，不改旧字段）。
- 正式版本发布到 GitHub Releases。首版通过重新运行新版安装包更新，升级前保存任务进度并备份数据库。保留上一版安装包和更新前的备份以便回退。

### 在工作台诊断模拟器

选择任一 App 采集方式，点击设备栏的「诊断模拟器」。工作台读取本机 Android Emulator 的硬件加速结果和虚拟设备数量，再显示对应步骤。若已有设备启动并进入携程，点击「检查连接」确认设备及 App 前台状态。

模拟器可从 Android SDK 环境变量、Windows 默认 SDK 目录或 PATH 找到。自定义安装可在启动工作台前设置用户环境变量 `CTRIP_EMULATOR_PATH`，填写 `emulator.exe` 的完整路径。虚拟设备保存在自定义目录时，可设置 `ANDROID_AVD_HOME` 指向包含设备 .ini 文件的目录。加速不可用且 Windows 组件有待重启的更改时，工作台提示手动重启后复查，不会自动重启。此提示不代表已确定加速失败原因。诊断结果不会返回本机路径、虚拟设备名称或工具日志。 [Android Emulator 硬件加速](https://developer.android.com/studio/run/emulator-acceleration?hl=zh-cn#vm-windows)

### 从源码构建 Windows 安装包

在 Windows x64 仓库根目录运行。开发环境准备包含可用 Tcl/Tk 的 Python 3.12、`requirements.txt` 中的依赖、Inno Setup 6.7.4 和同版本简体中文资源。将示例路径和版本号换成本次构建的值。 [Inno Setup 发布](https://github.com/jrsoftware/issrc/releases/tag/is-6_7_4) · [简体中文资源](https://github.com/jrsoftware/issrc/blob/is-6_7_4/Files/Languages/Unofficial/ChineseSimplified.isl)

```powershell
$installerVersion = '0.65.0'
$installerCompiler = 'C:\构建工具\Inno Setup 6\ISCC.exe'
$installerMessages = 'C:\构建工具\ChineseSimplified.isl'
.\.venv\Scripts\python.exe -m pip install pyinstaller==6.22.3
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm CtripCollector.spec
if ($LASTEXITCODE -ne 0) { throw 'Windows 程序构建失败' }
$installerRuntime = (Resolve-Path '.\dist\CtripCollector').Path
& $installerCompiler "/DCollectorVersion=$installerVersion" "/DCollectorBuildDir=$installerRuntime" "/DCollectorChineseMessages=$installerMessages" .\installer\CtripCollector.iss
if ($LASTEXITCODE -ne 0) { throw 'Windows 安装包构建失败' }
Get-FileHash -Algorithm SHA256 .\dist\installer\CtripCollector-Setup-x64.exe
```

如果 Inno Setup 在深层 Playwright 路径报告找不到文件，将完整的 PyInstaller 输出目录复制到较短位置，例如 `C:\Build\CtripCollector`，再将该目录传给 `CollectorBuildDir`。保留其中的目录结构。

桌面和开始菜单入口指向本次安装的版本，默认数据位于 `%LOCALAPPDATA%\CtripCollector\data`。安装程序将各版本运行文件放在独立目录，并在卸载时清理。用户数据在安装目录之外。工作台会识别已装在 PATH、Android SDK 配置目录或 Windows 默认 SDK 目录中的连接工具。找不到时，安装版使用内置的 Windows ADB。Android 模拟器和携程 App 从各自官方入口安装。

## 2. 备份与迁移

- `data/` 里 `*.sqlite3` 用 SQLite 在线备份（`VACUUM INTO`）而不是直接复制，
  避免拷到半个事务。
- 优先备份数据库、对象快照、采集报告和已保存媒体。可重建的导出依赖数据库和对应批次的证据仍在。
- 迁移到新机器时复制采集数据和报告，重新安装依赖。浏览器会话由使用者在新机器按平台流程建立。

## 3. 扛得住 App 更新

App 改版会让布局解析失效。现行对策分四层：

1. **拒绝未知布局**：解析器只认已验证结构；形状像但没验证过的结构必须显式
   计数（如点评图片的 `media_layout_unrecognized`），不能表现成「没有数据」。
2. **样本回归**：`tests/fixtures/` 放真实页面 dump；每次改解析先用样本跑回归，
   新增布局先补样本再改代码。
3. **失效可见**：`--audit` 的 `gap_reason` 会区分 `failed` / `unadapted` /
   `channel_capped`；App 改版后这些数字会先变，而不是静默少采。
   `channel_capped` 只表示这条通道翻到上限/末页（`capped=true`），没有同口径全部
   展示数证明采完，缺口仍计入 `reachable_missing`，并提示 `needs_other_channel`。
4. **结构指纹**：`layout_fingerprint.py` 对每类页面算稳定短哈希；手机点评任务
   （`runner.collect`）与网页点评任务（`network.collect_network`）的报告都带
   `layout: {family, fingerprint, expected, version, changed}`；与基线不一致时
   写 `layout_changed: true` 并在 `limitations` 说明，**不中断采集**（数据仍可能
   解析成功）。基线在 `tests/layout_baselines.json`，由 `tests/fixtures/` 里的真实
   样本重算；改版时样本、基线与 `FAMILIES[*].version` 一起升版本。

两类页面用的是两套**不可互换**的指纹：

- **手机点评页**（UI XML）：按先序遍历的节点序列，每个节点记
  `(深度, class, resource-id 冒号后的尾段, 是否有非空 text)`；正文和 bounds
  不参与计算，增删节点或改 class 会变，只改文字不变。
- **网页点评页**：网页是 HTML，但采集器不保留原始 HTML，只保留从 HTML 的
  `__NEXT_DATA__` 解析出的页面状态（JSON）。因此按页面状态里点评区
  （`comment_info`）的键名、层级、列表有无和标量类型取指纹，同样不算正文；
  列表按去重后的结构计算，点评条数变化不影响；没有独立点评区的页面
  （如酒店浏览器通道）退回整个页面状态。

待补：真实网页 HTML 的标签/class 指纹未做——仓库里没有真实 HTML 样本，
不拿臆造页面当基线；将来若有通道会保存原始 HTML，再补这一套。

## 4. 中断与恢复

| 场景 | 处理 |
| --- | --- |
| 响应变空 / `empty_page` | 停止无进展的续采，单独记录来源和停止原因。只有核对了末页或同口径的全部展示数，才可以确认该范围采完 |
| 网页限流、明确拒绝或验证提示 | `--drive` 保留原始状态码和对象结果，以 `reason=blocked` 停止整轮，命令行退出 1 |
| App 要求登录或人工验证 | 暂停当前任务，保留已写入的结果。用户按平台流程完成操作后，按工作台提示重新打开目标页面，或从已保存的队列继续 |
| 长时间大批量 | 每对象每轮限量（`--limit`，默认 200）+ 每轮对账，跑完就停 |
| 需要请协作者复现 | 记录公开页面入口、时间、错误类别和脱敏报告。恢复以平台允许的条件或授权为准 |

Windows 工作台和命令行使用系统互斥，按 Android 设备序列号共享占用状态，不依赖用户状态目录。设备占用时，等待运行中的任务结束，再从队列继续。不同设备各自运行，设备自检和状态显示可照常使用。升级时先结束旧版采集任务，并把同时运行的采集入口更新到同一版本。

`--drive` 现在每轮只在 `missing` 严格下降时继续，`no_progress` 自动停——
这本身就是「不硬刷」的机制。命中 403/429/432/511 或验证提示时更早：整轮以
`blocked` 结束，不再进入下一轮，也不请求队列里的后续对象。

连续两次 `empty_page` / `queue_exhausted` 记为 `gap_reason=channel_capped`
（`capped=true`）：只说明这条通道翻到上限/末页，**不**因此算采完——`missing`
与 `reachable_missing` 保留真实缺口，`needs_other_channel=true` 提示去手机等
其它通道；`--drive` / `--collect-gaps` 跳过该对象避免空转。

## 5. 异常与重试

- 对超时、连接重置和普通服务暂时不可用设置退避及重试上限。重复空页、页面结构变化、登录要求和平台拒绝各自记录，保留可执行的恢复条件。
- 单对象失败不中断整轮：`rounds[].processed[]` 保留 `reason` / `error` /
  `export_error`，绝不改写成成功。
- 队列断点使用原子替换。导出失败保留原始错误与已提交的数据库记录。

## 6. 日志与监控

- 现状：`logging` 输出到控制台；每次运行落 `report-*.json`、`batch-report.json`、
  `audit-*.json`，`--audit` 的 `summary` 就是健康指标。
- 建议的运维节奏：
  1. 每次运行后跑一次 `--audit`，记录 `summary.missing` 与 `reachable_missing`；
  2. 每日按相同对象范围、来源、筛选和展示总数比较；发现新对象或展示总量变化时另记范围变化。历史里的总缺口变化用于提醒，需对照这些条件才能判断采集是否退步；
  3. 出现 `failed` / `unadapted` 数上升 → 视为页面或接口变化信号，先查样本。
- 每次 `--audit` 会把本次 `summary` 追加一行到输出目录的 `audit-history.jsonl`
  （`captured_at`、`missing`、`reachable_missing`、`failed/unadapted/capped` 计数；
  旧的 `source_exhausted_count` 行仍可读，按同义计入 `capped_count`），
  只追加不覆盖，写失败只记警告、不影响对账结果；输出 JSON 的 `history` 字段回读最近
  20 行并给出 `trend`（与上一次的 `missing` 差值），缺口变大时 `warning` 会写明多出多少条。

## 7. 技术选型

按业务、字段和来源建立清单。列表、详情、点评、AI 总结和媒体可各自选择来源。标明原生界面、WebView 或公开网页，记录可确认的筛选条件、对象标识、分页方式、展示总数和取得的媒体版本。登录、付费或权限要求标为来源约束。

| 任务规模 | 优先评估 | 补充路径 |
| --- | --- | --- |
| 单对象、校验新布局 | 公开页面浏览器自动化或模拟器 UI 树 | 用浏览器开发者工具观察同一正常会话加载的可见字段，用截图文字识别补充可见文本 |
| 多对象、按周期新增 | 从网页或已授权接口发现对象，只为缺少的字段打开 App；按对象维护断点与预算 | 补充其他独立可访问并允许采集的来源，将结果与来源分别留档 |
| 跨地区、持续运行 | 评估开放平台、授权数据接口或批量交付，按可见范围和公开配额估算容量 | 分城市和业务安排可恢复窗口，分开发现、详情、点评和媒体队列 |

主、备通道各自验证。平台拒绝时暂停并记录，备用通道用于填补可独立取得的字段和布局缺口。跨来源只有在主键可靠对应时才合并计数。

## 8. 容量与配置

- **先测后扩。** 按业务和来源记录去重后的新增条数、运行时长、成功率、超时率、无进展次数、页面变更和磁盘增长。比较不同队列大小、并发度和断点复用的效果。缺口总量未知时在报告里保留未知。
- **区分短测和长期预算。** 短测吞吐用来定位瓶颈。长期日容量用稳定实测的去重新增速率乘允许的执行时间，再受官方配额、任务预算和可证实缺口约束。任一关键量未知时给条件估算，写清样本、日期和假设。
- **先解决实际瓶颈。** 目录不足时补对象发现；重复率高时优化主键和缓存；等待时间高时测量加载与解析；媒体占用过大时把下载和校验独立排队；可访问范围不足时评估授权接口。
- **调度参数按业务设定。** 可配置任务预算、对象级并发、可恢复错误的重试上限和退避。同一输出目录按现有锁与事务规则写入。参数变化后用同口径对账，超出预算、长期无进展或出现平台拒绝时暂停新任务。

每条路线的评估记录包含业务与来源、实测日期和时长、对象和字段范围、可核验总量、去重新增条数、有效页数、典型和较慢的页面耗时、失败与中断次数、媒体大小、允许配额及当前缺口。日容量取「稳定新增速率 × 允许的运行时长」、已知配额可取得的条数、任务预算和已核实缺口中的最低值。无法折算时保留原配额单位和未知项。

已有实测：两个网页对象的 2 路并发将用时从 13.8 秒降到 7.6 秒，两次均各取得 5 条。该结果用于比较这个小样本的调度性能。现有配额、重试和并发的实际保证见 [验收标准和实测记录](GOAL.md)。

## 9. 最终交付与升级验收

1. 在没有 Python、项目开发工具或预配环境变量的 Windows 普通用户环境安装并打开工作台，覆盖含中文和空格的路径，以及有第二盘符时的安装或数据目录。安装程序附运行组件版本和校验值。确需外部组件时显示官方安装入口和复查步骤。网页和公开接口的正常使用无需 Android 环境。 [EasySpider 启动故障反馈](https://github.com/NaiboWang/EasySpider/issues/872)
2. 从安装后的 Windows 工作台连接交付声明支持的 Android 环境，实际读取一条携程 App 数据并导出。核验断开、未授权和携程未安装时的提示。发布说明按实际验收结果列出 App 可用来源和字段覆盖范围。
3. 用一份新的输出目录走完发现、采集、导出和重新启动续跑。实测首次安装、覆盖升级和卸载，检查工作台只监听本机，核验升级和卸载后数据仍可访问。用上一版的备份数据验证新版本可读，再演练回退。交付附安装包校验值和使用指南。
4. App 升级后先用模拟器核对实际页面布局、筛选与样本导出。公开网页或 App 路径发生变化时，给该来源标注受影响字段，并记录已验证的备用来源。第三方客户端的保护变化属于兼容性信号，恢复依据平台的正常访问条件。
5. 用可控的本地故障测试分别核验超时后的退避、持续错误的熔断、限流或验证提示后的停止，以及中断后续跑。监控按来源和业务分开统计采集成功率、每小时去重新增、超时、连续失败、拒绝和磁盘占用。发布记录列出触发条件、日志或报告位置、恢复结果及尚未实测的场景。
