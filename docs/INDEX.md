# 文档索引

按用途列出仓库里的文档，标出哪些是现行的、哪些只是历史记录。

## 现行文档

| 文档 | 用途 | 什么时候看 |
| --- | --- | --- |
| [README](../README.md) | 项目概览、快速开始、命令速查、采集边界 | 第一次接触这个项目 |
| [工作台使用指南](WORKBENCH_USAGE.md) | 每个入口的界面操作、导出格式、常见问题 | 用工作台采集或导出时 |
| [覆盖台账说明](COVERAGE_USAGE.md) | `--audit` / `--coverage` 的字段口径 | 看对账数字、判断缺口时 |
| [部署与运维方案](DEPLOYMENT.md) | 打包、长期运行、App 更新韧性、风控处理、日志 | 发布安装包或长时间运行时 |
| [验收标准](GOAL.md) | 各通道的验收口径与实测记录 | 判断「算不算做完」时 |
| [路线图](../ROADMAP.md) | 已完成与未完成主线 | 规划下一个功能时 |
| [交接说明](HANDOFF.md) | 当前状态、已知问题、接续点 | 换人接手或隔一段时间回来时 |
| [开发约定](../AGENTS.md) | 提交格式、测试方式、版本与不提交清单 | 动手改代码之前 |

## 历史记录

放在 [archive/](archive/)，只作参考，**不是**当前实现的依据：

| 文档 | 说明 |
| --- | --- |
| [PLAN.md](archive/PLAN.md) 等 PLAN_*.md | 早期阶段计划，已被 GOAL.md 与 ROADMAP.md 取代 |
| [CAPTURE_PLAN.md](archive/CAPTURE_PLAN.md) | 抓包通道的早期设计记录 |
| [GALLERY_USAGE.md](archive/GALLERY_USAGE.md) | 图集功能的早期说明，内容已并入使用指南 |
| [REGION_RESUME.md](archive/REGION_RESUME.md) | 多地区续跑的早期说明 |

需要回看历史决策时从 archive 里翻，不要在实现里引用它们。