# 携程点评采集器

![tests](https://github.com/harbinresearcher/ctrip-collector/actions/workflows/tests.yml/badge.svg)

当前版本 **0.71.0**。Windows 电脑上的本地采集工作台，读取携程网页和已连接 Android 设备上可见的 App 资料，保存到本地目录。可以按对象或城市创建任务、试采点评、查看历史并导出 CSV、JSON 或适用的 ZIP。

## 在 Windows 启动

维护者可按 [安装包构建说明](docs/DEPLOYMENT.md#从源码构建-windows-安装包) 构建中文 Windows x64 安装程序，或用 Python 3.12 在仓库目录运行源码。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py --desktop --output data
```

默认打开独立的 Qt 桌面窗口。可从任务报告和历史记录导出点评研究包、正文、AI 总结和列表详情表格。采集任务支持 App 列表与详情、批量读取酒店详情、页面文字和标签提取。按 Ctrl+, 调整纸张风格、暗色和减少动态效果。四类 App 点评离线重读可核对展开入口，详见[工作台说明](docs/WORKBENCH_USAGE.md)。左侧切换数据概览、采集任务、点评数据、任务历史和任务报告。使用 Ctrl+F 搜索本地 App 点评正文、对象名称或编号，回车查看结果。F9 启动，F5 刷新。App 点评、酒店 AI 总结和图集需要已连接的 Android 设备。离线重读可直接使用原数据目录。旧版批量、目录和诊断工具仍可通过 `python app.py --workbench --output data` 打开。

```powershell
adb devices
.\.venv\Scripts\python.exe app.py --desktop --output data --adb adb --adb-serial emulator-5554
```

按 `adb devices` 的结果替换设备编号。酒店的部分网页任务会在独立的浏览器资料目录中打开 Edge 或 Chrome，并提示手动登录。详细操作见 [工作台使用指南](docs/WORKBENCH_USAGE.md)。

## 已接入工作台

| 入口 | 可读取和导出的内容 |
| --- | --- |
| 网页点评与公开资料 | 酒店、景点、餐饮和购物的资料或点评，按入口和页面实际返回保存 |
| 对象发现 | 城市与多地区目录、周边推荐、逐层发现景点、按已保存的多地区队列继续 |
| Android 列表与详情 | 酒店搜索、房型、可见套餐与预订条件、优惠和设施政策入口，景点详情与指南、景点当前屏可见公告入口、门票入口、天气和游览产品、城市美食与购物列表、餐厅与购物地点详情、购物相册与点评入口、推荐菜清单与 App 可见说明和「新品」标签，以及购物地点可见优惠券、领取资格和领取量展示 |
| Android 搜索建议 | 核对当前搜索词，读取带价卡片的标题、展示价和可见可订提示。列表可滚动时按屏保存，重开工作台后可从覆盖报告下载已保存的结果 |
| Android 酒店搜索结果 CSV | 保存卡片起价、同排参考价、评分描述、卖点、标签和榜单。逐屏导出卡片顺序、入住与离店展示日期、房间人数、搜索条件及采集证据 |
| Android 酒店详情批次 | 在同一搜索列表逐家核对并打开已选酒店。保存详情与房型，支持断点续采及批次报价 CSV |
| Android 酒店报价 CSV | 按屏导出酒店与房型起价、套餐报价、可见预订条件、采集时间与页面校验值。可从已有报告离线导出 |
| Android 景点门票和游览产品 | 可从本地目录选择景点并核对 App 地址，或读取已打开的预订页。按屏保存可见的门票、游览产品、展示价、预订条件和采集证据，支持从覆盖报告重新下载 CSV |
| Android 景点门票批次 | 依次核对并读取最多 20 个本地景点。自动保存已核对的报告，支持继续待采景点及导出合并 CSV |
| Android 点评 | 支持从本地目录选择酒店、景点、餐厅和购物地点，导出本次样本、累计 CSV 或单次研究 ZIP。景点可从携程首页自动搜索并打开点评。酒店可试用从已核对的详情打开点评，并在同一任务展开首屏 AI 总结。四类点评均可导出可核对的媒体格裁图，餐厅保存可见消费与有用计数。四类点评可尝试展开同屏长评，景点和餐饮为试用功能 |
| Android 景点点评队列 | 从本地记录读取 App 点评补采建议，或手动选景点。逐项保存点评、可选 AI 总结和点评媒体裁图，经过可核对的详情页时同时保存详情。可补采长评与图集并下载研究 ZIP |
| 餐厅点评图集 | 支持从本地目录选择餐厅，下载 App 保存版图片，ZIP 清单按页码和点评 CSV 关联 |
| App AI 总结和图集 | 酒店与景点的可见总结。酒店保留展开前后关联点评展示数及证据，AI 优选图集可从已核对照片自动分批采集到显示末页。合并 ZIP 包含主图画面、同页可见点评资料、来源批次和缺页范围。景点保留跨屏总结的来源和停止原因。景点用户实拍图集可分批连续采集、离线恢复与下载裁图 ZIP |
| App 景点图片和视频目录 | 打开景点的「图片/视频」页签，保存当前屏可辨认的媒体类别、照片筛选和条目数，可选保存无遮挡的照片区域。文件类型及总量以 App 实际展示为准 |
| App 页面文字和字段 | 可按标签提取字段，也可逐屏导出公开页面的可读文字、坐标和页面校验值。支持离线分批重读已保存的页面，截图另有选区文字识别 |
| App 点评离线重读 | 从当前数据目录的历史 App 页面补提酒店、景点、餐饮与购物点评字段，导出独立 CSV，记录证据路径和缺失原因 |
| 本地覆盖概览 | 按采集来源、对象和字段查看已有记录，工具会报告停止原因及显示数 |

实测范围包括东方明珠的展开总结与图集续采、上海美食与购物列表、餐厅和购物点评样本，以及 Mercato 和 PHENIX 的推荐菜清单、Mercato 两条点评的 2 页和 15 页图集。App 任务显示的总数、页面核对结果和实际读到的记录分别写入报告。平台全量、所有 App 字段和媒体原文件仍待验证，详见 [路线图](ROADMAP.md)。

长期运行、App 更新韧性、风控处理与日志监控的约定见 [部署与运维方案](docs/DEPLOYMENT.md)；验收标准见 [docs/GOAL.md](docs/GOAL.md)。

在「高级设置 → 整理已有数据」选择「重读已保存的 App 点评」，勾选要重读的类型。程序只读取当前目录中能与已入库点评关联的原始页面。酒店原始点评页缺少标题时，根据历史采集记录及点评正文匹配并标记 `matched_archive_run`。重读无需设备，可在原始页面仍保留的情况下再次执行。

四类 App 点评的单次研究 ZIP 可在任务结果中下载，也可以先「检查本地字段覆盖」，再展开「已保存的 App 点评任务」。包内清单记录任务范围、停止原因、可核对的筛选和排序、点评行数与文件校验值。原始样本通过任务成员校验后原样保留。恢复时只取该次已写入的点评，字段取本地数据库导出时的值。研究包会一并导出能匹配本次 CSV 的图片裁图和同次采集的酒店首屏 AI 总结。清单标明缺失的资料、恢复来源及无法确认的总数。

## 景点研究批次

从景点点评队列下载「研究批次（ZIP）」，可取得该检查点对应的原始点评样本 CSV、已保存的 AI 总结、景点详情和 `manifest.json`。清单按队列顺序保留每个景点、任务编号、可取得的筛选排序信息、缺失原因和各文件的 SHA-256。没有原始 CSV 的中断样本会标明已入库数量。单独的样本恢复入口仍可读取这类已入库数据。点评媒体裁图按景点和任务保存在 `review-images/`，清单逐张关联点评键。使用「补采景点图集」绑定的图集也进入研究 ZIP，清单逐段记录页码和校验值。图集为 App 大图界面的显示裁图。App 版本未知时留空。

在 ZIP 内打开 `review-coverage.csv` 可逐景点核对点评。表中按样本所属任务列出观察到的去重点评数、导出时仍在本地数据库的条数，以及压缩包里实际附带的条数，同时保留任务预算、筛选、排序和停止原因。只有同一次已结束的运行明确选中「全部」且观察到一致的精确计数时，才填写 App 展示数与差额。`matches_display_count` 仅表示本次去重数与展示标签一致。`unknown` 的具体原因另列，缺少证据的数值留空。

重试后请对照样本编号 `run_id` 和队列最近一次尝试编号 `attempt_run_id`。`same_run` 表示同一轮，`awaiting_queue_checkpoint` 表示新尝试尚待队列确认，`not_selected_as_sample` 表示另一次尝试未选为样本，`run_unavailable` 表示无法核对尝试记录。末尾的 `attempt_*` 列单独列出最近尝试的停止原因、观察数和在库数。旧队列没有尝试编号时留空。两组条数不能直接相加。

## 覆盖台账与缺口续采

三条只读/自动命令回答「还差多少」并自己补采。验收标准见 [docs/GOAL.md](docs/GOAL.md)。

```powershell
# 1. 对账：平台总数 vs 已发现对象 vs 每个对象已采数
.\.venv\Scripts\python.exe app.py --audit --output data

# 2. 缺口续采：按缺口从大到小，每个对象本次再补 10 条（最多处理 5 个对象）
.\.venv\Scripts\python.exe app.py --collect-gaps --output data --limit 10 --gap-limit 5

# 3. 无人值守循环：首轮发现 → 逐轮续采 → 每轮重新对账，直到轮数或缺口不再下降
.\.venv\Scripts\python.exe app.py --drive --output data `
  --city-list https://you.ctrip.com/sight/fusong2479/s0-p1.html `
  --rounds 5 --discovery-pages 2 --max-objects 20 --limit 20 --gap-limit 5
```

`--limit` 表示「每个对象本次最多再补多少条」，实际目标 = `min(已有 + N, 平台总数)`。
网页对象和总体缺口使用网页证据。取不到网页目标数时标 `target_unknown`。`collected_by_source` 保留各数据库的原始计数。
`app_all_run` 单独报告已确认「全部」筛选的 App 任务及当前仍在库中的本次点评。筛选或本次记录无法核对时，这一项为空。
`--drive` 只在首轮执行目录发现，自动续采景点、餐饮和购物的网页点评。酒店需在独立浏览器登录。报告整体的 `complete` 保持为 `false`。

被平台限流或要求验证时不会继续跑：对象结果标 `blocked` 并带原始状态码（HTTP 403 / 429 / 432 / 511，或验证码、人机校验提示），整轮立即停止且不再请求后续对象，报告 `reason=blocked`。命令行为此只打印一句当天停跑的提示并退出 1；`--audit` 的对象行也带 `blocked`，不把它算成可续采的 `missing`。

手机侧还有两条只读命令：

```powershell
# 4. 手机侧缺口队列：列出下一步该在手机上采哪个对象，并给出可直接复制的命令
.\.venv\Scripts\python.exe app.py --phone-queue --output data --max-objects 20

# 5. 身份补核验队列：只列「最近报告没有记录身份证据」的对象（不等于核验失败）
.\.venv\Scripts\python.exe app.py --phone-queue --reverify-identity --output data
```

`--reverify-identity` 只挑最近一份手机报告里没有 `identity_verification` 字段的对象，
采数是否到位不影响入队——它要补的是「采的是哪个对象」这条页面证据。

迁移或备份输出目录时用这两条，不要把 SQLite 直接复制：

```powershell
# 6. 备份：数据库逐个 VACUUM INTO，其余证据原样复制，并写摘要清单
.\.venv\Scripts\python.exe app.py --backup <备份目录> --output data

# 7. 按清单复核文件摘要与表行数
.\.venv\Scripts\python.exe app.py --verify-backup <备份目录>
```

## 开发和测试

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

`app.py` 保留原图形窗口和 CLI。`workbench_server.py` 提供本机服务，`workbench.html` 提供浏览器界面。`runner.py` 读取模拟器页面。`network.py` 和 `hotel_browser.py` 提供网页采集。`CtripCollector.spec` 用于构建 Windows 程序。

[MIT 许可证](LICENSE)
