# 携程点评采集器

![tests](https://github.com/harbinresearcher/ctrip-collector/actions/workflows/tests.yml/badge.svg)

当前版本 **0.72.0**。Windows 本地采集工具：把携程网页和已连接 Android 设备上**公开可见**的
点评与资料，按屏保存到本地 SQLite 和证据文件，并导出 CSV、JSON 或研究包 ZIP。

原生桌面工作台（PySide6）和浏览器里的网页工作台读的是同一份本地数据，可以随时切换。

## 它解决什么问题

携程的点评分散在网页和 App 里，页面还会折叠长评、分屏加载、按筛选拆分计数。
手工记录既慢又容易漏，也没法证明「采到的到底是不是全部」。

这个工具把采集、核对、导出串成一条链：每一屏都留证据，每个数字都能追到来源，
采不全时明确告诉你缺在哪，而不是假装完成了。

## 能采集什么

| 通道 | 内容 |
| --- | --- |
| 网页 | 酒店、景点、餐饮、购物的公开资料与点评，按入口和页面实际返回保存 |
| 对象发现 | 城市与多地区目录、周边推荐、逐层发现，支持按已保存队列继续 |
| App 点评 | 酒店、景点、餐厅、购物四类点评，支持长评展开、媒体裁图、单次研究 ZIP |
| App 详情 | 酒店搜索/房型/报价、景点详情与门票、餐厅推荐菜、购物详情与优惠券 |
| App 列表 | 酒店列表卡片字段、城市美食与购物列表、带价搜索建议 |
| 页面字段 | 按标签提取公开页面文字，或逐屏导出可读文字与坐标，支持离线重读 |

具体入口和操作见 [工作台使用指南](docs/WORKBENCH_USAGE.md)。

## 快速开始

**方式一：安装包（推荐给使用者）**

按 [安装包构建说明](docs/DEPLOYMENT.md#从源码构建-windows-安装包) 构建中文 Windows x64 安装程序，
或直接使用已构建的安装包。安装包内置安卓连接组件，支持自动识别单台已连接的模拟器。

**方式二：源码运行（推荐给开发者）**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py --workbench --output data
```

浏览器会打开本地工作台。网页采集和查看已有数据可以直接用；需要读 App 时，
在 Android 模拟器或真机上打开携程，再到工作台检查连接。

**连接设备**：

```powershell
adb devices
.\.venv\Scripts\python.exe app.py --workbench --output data --adb adb --adb-serial emulator-5554
```

**首次使用先自检**（不装东西，只报告缺什么）：

```powershell
.\.venv\Scripts\python.exe app.py --check-env --output data
```

缺运行库或 ADB 时，加 `--install-env` 自动补齐；工作台的「设置 → 环境」卡片是同一个检查。
检查项：Python 版本、运行库、ADB、浏览器、截图文字识别、输出目录可写与剩余空间、已连接设备。

## 常用命令

```powershell
# 对账：平台总数 vs 已发现对象 vs 每个对象已采数
.\.venv\Scripts\python.exe app.py --audit --output data

# 缺口续采：按缺口从大到小补采，只处理目标已知且有链接的对象
.\.venv\Scripts\python.exe app.py --collect-gaps --gap-limit 4 --limit 15 --output data

# 无人值守：首轮发现，之后逐轮续采，直到轮数用完或没有进展
.\.venv\Scripts\python.exe app.py --drive --rounds 3 --workers 2 --gap-limit 4 --limit 200 --output data

# 手机侧队列：下一步该在手机上采哪个对象，附可直接复制的命令
.\.venv\Scripts\python.exe app.py --phone-queue --max-objects 10 --output data

# 备份与复核：SQLite 逐个 VACUUM INTO，其余证据原样复制并写摘要清单
.\.venv\Scripts\python.exe app.py --backup D:\backup\ctrip --output data
.\.venv\Scripts\python.exe app.py --verify-backup D:\backup\ctrip
```

命令的判定口径与验收标准见 [docs/GOAL.md](docs/GOAL.md)，覆盖台账说明见
[docs/COVERAGE_USAGE.md](docs/COVERAGE_USAGE.md)。

## 数据放在哪

- 默认输出目录是 `data/`，所有文件都在这个目录里：`network.sqlite3`（网页点评）、
  `reviews.sqlite3`（App 点评）、原始屏 XML、导出 CSV/JSON/ZIP、运行报告。
- 更换目录：工作台设置页「切换目录」，或命令行 `--output <目录>`。
- 备份：`--backup` 生成可独立校验的副本，`--verify-backup` 按清单核对文件摘要与表行数。

数据不出本机：工具不连接自建服务器，不上传采集结果。

## 采集边界

- 只采集公开可见、且平台允许正常访问的内容；不绕过登录、验证码、设备检查或流量限制。
- 遇到登录或人工验证时暂停当前任务并保留已写入结果，由使用者按平台正常流程完成。
- 诊断日志只记录必要状态与脱敏样本；账号数据、令牌和完整网络日志不会写入报告或提交到仓库。

## 文档

| 文档 | 内容 |
| --- | --- |
| [文档索引](docs/INDEX.md) | 全部文档的用途与现行/历史状态 |
| [工作台使用指南](docs/WORKBENCH_USAGE.md) | 每个入口的界面操作、导出格式与常见问题 |
| [部署与运维方案](docs/DEPLOYMENT.md) | 打包、长期运行、App 更新韧性、风控处理与日志 |
| [验收标准](docs/GOAL.md) | 各通道的验收口径与实测记录 |
| [路线图](ROADMAP.md) | 已完成与未完成主线 |
| [交接说明](docs/HANDOFF.md) | 当前状态、已知问题与接续点 |
| [开发约定](AGENTS.md) | 提交格式、测试方式、版本与不提交清单 |

## 开发与测试

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

- 真机页面样本在 `tests/fixtures/`，解析相关改动请先加回归用例。
- 一个提交一件事，消息格式 `模块: 做了什么`，正文写验证方式。
- 大改动开分支（`feat/xxx`、`fix/xxx`），验证通过再合回 `main`。
- 每次交付同步更新本文件的状态描述与 `ROADMAP.md`。

## 已知边界

- 平台全量、所有 App 字段和媒体原文件仍待验证；工具只保证「本次实际读到的」可核对。
- 数据与结论仅供参考，使用时请遵守平台条款与当地法律法规。
