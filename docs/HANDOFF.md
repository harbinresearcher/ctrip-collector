# 交接说明（当前状态 / 已验证范围 / 待办）

> 面向接手的人：这份文件只写**结论、证据和下一步**。口径定义见 [GOAL.md](GOAL.md)、
> 部署细节见 [DEPLOYMENT.md](DEPLOYMENT.md)、变更历史见 [ROADMAP.md](../ROADMAP.md)。
> 最后更新：2026-12-21，代码版本 0.72.0，以下打包和采集统计沿用 0.48.0 的验收记录。

## 1. 一句话状态

「采到多少、还差多少、差在哪一类」这条链已经可用；**手机侧还有 34 个对象一条数据都没采到**，
补它们（含身份证据）需要能连 Android 设备的环境。已采数据的身份归属都有依据。

## 2. 当前数字（`app.py --audit --output <采集目录>`）

| 指标 | 数值 |
| --- | --- |
| 已发现对象 | 127（抚松城市目录，翻到第 31 页开始重复才停） |
| 网页 | 已采 **1897** / 目标 4510（通道可达 1898） |
| 手机 | 已采 **1826** / 目标 7070（62 个对象有手机目标） |
| 双通道都有的对象 | 52 个，其中 49 个两边数字完全相同、52 个在 ±3 以内 |

手机侧状态分布（127 个对象，没有「未扫」）：

`no_review_entry 61 / source_capped 20 / target_reached 19 / stalled_unverified 11 /
target_scanned 9 / arrival_failed 4 / screen_budget_reached 2 / search_not_found 1`

**两个数字容易混**：`--audit` 是 127 个（目录发现的全部对象），`--coverage` 是 93 个
（其中有 `*-object.json` 对象快照的那些）。两者不是矛盾：没有快照的对象只出现在对账里。
两条命令的**评论行数一致**——2026-12-08 实测都是 1897。

身份证据分布：`name_verified_only 52 / identity_snapshot_title_only 41 /
identity_not_recorded 34 / identity_unverified 0 / id_verified 0 / identity_gap_with_data 0`。

三类要分清：**52** 是报告里写了「页面标题=目标名称」；**41** 是报告没写字段、但同目录有
该对象的详情页快照（解析器要求标题相等才产快照）；**34** 是真正没有任何身份痕迹的——
这 34 个对象手机侧**采集数都是 0**，所以不影响任何已采数据的归属（`identity_gap_with_data` 就是为了盯这一点，当前 0）。
用 `app.py --phone-queue --reverify-identity --output <目录>` 列出这 34 个和重扫命令。

## 3. 已验证（有命令输出或计数）

- 对账：`--audit` 输出网页/手机/可达/跨通道/身份/目录六段；`--coverage` 统计字段覆盖。
- 缺口驱动：`--drive --rounds 2` 实测 `missing 2622 → 2617 → 2616`，停止原因 `round_budget_reached`。
- 长跑保护：`--daily-quota 2` → `reason=daily_quota_reached`、`rounds_used=0`。
- 并发：`--workers 2` 实测 4 个对象 9 秒、每个对象单独记结果。
- 备份迁移：`--backup` / `--verify-backup` 对 1318 个文件 + 3 个库通过，备份目录 `--audit` 与原目录一致。
- 打包：PyInstaller 目录包 173 MB，`--audit` 与源码同口径；`--workbench` 返回 HTTP 200。
- 交付自检（2026-12-21）：全量 1438 项通过 1433、5 跳过；`SHA256SUMS.json` + `verify_release.py` 对 1355 个文件全部匹配（改 1 字节即报「摘要不符」）；Inno 安装包编译成功（89.3 MB，需另备 `ChineseSimplified.isl`）；真实样本 52 个景点 scope、1826 条点评用当前代码重导，条数与库内一致。
- 更名（2026-12-21）：项目整体改为 **open-datamine（数据挖掘工作台）**——仓库 `harbinresearcher/open-datamine`、可执行 `OpenDatamine.exe`、安装包 `OpenDatamine-Setup-x64.exe`、默认数据 `%LOCALAPPDATA%\OpenDatamine\data`、设备锁 `Global\OpenDatamine.AndroidDevice.*`、QSettings `OpenDatamine/Desktop`。`docs/GOAL.md` 是历史验收记录，保留旧名原文。
- 修复（2026-12-21，CI 发现）：`sight_gallery_checkpoint.open_pending` 旧写法要求 `path.resolve() == path`，在 GitHub runner 的 8.3 短名临时目录下把所有中断图集库拒掉（6 项 ERROR）。改为只拒绝末级链接与「解析后父目录/文件名变了」。新增 `AliasPathTests`（junction 别名）回归。
- 安装包：Inno Setup 6.7.3 编译成功，`OpenDatamine-Setup-x64.exe` 68.5 MB（SHA256 见 GOAL.md）。
- 首次运行：空目录下工作台可用（`/api/state` 等均 200），数据目录在开始任务时才创建。
- 酒店 AI 图集：Windows Chrome 用历史第 4 至 7 页回放连续采集，模拟到达末页和截图重复。重复时回到已核对的第 6 页继续。跨批次 ZIP 可离线下载，内含缺页范围。
- 点评研究包：Windows Chrome 回放酒店与购物点评，核对 CSV、各 3 张裁图和酒店同次采集的 3 段 AI 总结。通过历史任务下载可复现同一 ZIP。
- 景点点评队列裁图：Windows Chrome 回放云冈石窟、长白山西景区。重开后只继续未完成的景点，两个景点的裁图按点评键与 CSV 同包导出。
- 工作台任务流：`POST /api/start` → `finished` → `/api/export` 返回 4xx 万字节级文件。

## 4. 未验证（要在有设备/干净机器上补）

1. **实时 Android 采集**（含打包版）。本机支持硬件虚拟化，Windows 的 `HypervisorPlatform` 未启用，官方模拟器加速检查返回 6。启用 Windows 虚拟机监控程序平台后，先确认模拟器 ADB 在线，再跑 1 个对象小样和 `--phone-queue --reverify-identity` 的 34 条。
2. **安装包双击安装**：自动化会话里 setup 进程会被拦截（数秒消失、不建目录不留日志），
   必须在普通桌面会话里双击，核对安装目录、桌面/开始菜单入口、卸载项。
3. **干净 Windows 演练**：按 DEPLOYMENT.md 装一遍，跑「配置 → 建任务 → 下载结果」。
   同时确认机器上有 Edge 或 Chrome（浏览器走系统通道，包里不带 Chromium）。
4. 4 个 `arrival_failed` 对象的落地页是演出/票务页，不是景点详情；需要人工判断该不该计入景点口径。

## 5. 已知陷阱（验证时会踩）

- **系统 TEMP 不可写**会让 Python 回退到当前目录，SQLite 排序时报
  `unable to open database file`。这不是产品问题，把 `TEMP/TMP/SQLITE_TMPDIR` 指到可写目录即可。
- `--collect` 是手机模式，与 `--url` 互斥；网页采集只传 `--url`。
- `--audit` 要求输出目录已存在（不存在就报错退出 1），避免凭空建空目录让人误以为采了 0 条。
- 同一输出目录不能同时跑两个采集任务：`FileLockBusy 此资源正在被另一个进程使用`。
- 手机侧 4.3w 这类近似计数按「目标未知」处理，不当分母。

## 6. 下一步（按优先级）

1. 在支持硬件加速的模拟器上做实时小样，优先核验酒店 AI 图集续采及缺少手机端身份证据的 34 个对象。
2. 双击安装包 → 记一条安装验收（装到哪、入口在哪、能否卸载）。
3. 干净机演练 → 出一份「教师视角」的验收记录，附一份已验证的数据样例。
4. 交付归档：安装包 + SHA256 + 数据样例 + 本文件。
